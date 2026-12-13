"""Podmínky smyčky: model další krok navrhne, kód rozhodne, jestli smí proběhnout.

Tři možné výsledky:
  ok        navržený krok projde,
  oprava    krok porušuje pravidlo, které model může napravit (jedna šance),
  vynuceno  kód krok nahradí shrnutím nebo ukončením, která složí sám ze stavu.
"""
from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from render import render_overview, render_summary
from state import QUESTIONS_BEFORE_SUMMARY, STALL_LIMIT, IntentState, Status, normalize

MIN_WHAT_CHANGES = 10
MIN_OPTIONS, MAX_OPTIONS = 2, 3


class ActionKind(StrEnum):
    ASK = "otazka"
    OFFER = "moznosti"
    SUMMARIZE = "shrnuti"
    FINISH = "konec"


class ProposedAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ActionKind
    text: str = ""
    target: str | None = None       # id otevřeného bodu, nebo ref z delty téhož tahu
    what_changes: str = ""          # u otázky: co se podle odpovědi změní
    options: list[str] = Field(default_factory=list)
    recommendation: str | None = Field(default=None, exclude_if=lambda v: v is None)


class Verdict(StrEnum):
    OK = "ok"
    RETRY = "oprava"
    FORCED = "vynuceno"


class Decision(BaseModel):
    verdict: Verdict
    action: ProposedAction
    reasons: list[str] = Field(default_factory=list)


def summary_due(state: IntentState) -> str | None:
    if state.stalled_turns >= STALL_LIMIT:
        return f"{STALL_LIMIT} tahy po sobě nepřinesly od uživatele žádnou změnu."
    if state.turns_since_summary > QUESTIONS_BEFORE_SUMMARY[state.depth]:
        return "Je čas na průběžné shrnutí."
    return None


def forced_summary(state: IntentState, reasons: list[str]) -> Decision:
    action = ProposedAction(kind=ActionKind.SUMMARIZE, text=render_summary(state))
    return Decision(verdict=Verdict.FORCED, action=action, reasons=reasons)


def decide(state: IntentState, proposed: ProposedAction, refs: dict[str, str] | None = None) -> Decision:
    if state.stop_requested:
        verdict = Verdict.OK if proposed.kind is ActionKind.FINISH else Verdict.FORCED
        action = ProposedAction(kind=ActionKind.FINISH, text=render_overview(state))
        return Decision(verdict=verdict, action=action, reasons=["Uživatel chce skončit."])

    if proposed.kind is ActionKind.FINISH:
        return forced_summary(state, ["Rozhovor smí ukončit jen uživatel; místo konce nabízím shrnutí."])

    if proposed.kind is ActionKind.SUMMARIZE:
        action = ProposedAction(kind=ActionKind.SUMMARIZE, text=render_summary(state))
        return Decision(verdict=Verdict.OK, action=action)

    due = summary_due(state)
    if due:
        return forced_summary(state, [due])

    target = (refs or {}).get(proposed.target, proposed.target) if proposed.target else None
    action = proposed.model_copy(update={"target": target})
    check = _check_ask if action.kind is ActionKind.ASK else _check_offer
    problems = check(state, action)
    advice = action.recommendation or ""
    if action.text.count("?") > 1:
        problems.append("Polož jednu otázku, ne dotazník.")
    if "?" in advice or "?" in action.what_changes:
        problems.append("Do důvodu ani doporučení nepatří další otázka.")
    if advice and state.find_by_text(advice, Status.REJECTED):
        problems.append("Nedoporučuj odmítnutý bod.")
    if problems:
        return Decision(verdict=Verdict.RETRY, action=action, reasons=problems)
    return Decision(verdict=Verdict.OK, action=action)


def _check_target(state: IntentState, target: str) -> list[str]:
    item = state.find(target)
    if item is None:
        return [f"Bod {target!r} neexistuje."]
    if item.status is not Status.OPEN:
        return [f"Bod {target} už není otevřený ({item.status.value})."]
    if item.skipped:
        return [f"Bod {target} uživatel přeskočil; nevracej se k němu."]
    blockers = state.blockers(item)
    if blockers:
        return [f"Bod {target} čeká na rozhodnutí: {', '.join(blockers)}. Nejdřív vyřeš předpoklad nebo shrň."]
    return []


def _check_ask(state: IntentState, action: ProposedAction) -> list[str]:
    problems = []
    if not action.text.strip():
        problems.append("Otázka nemá text.")
    if action.options:
        problems.append("Možnosti patří do nabídky, ne do otázky.")
    if len(action.what_changes.strip()) < MIN_WHAT_CHANGES:
        problems.append("Uveď, co se podle odpovědi změní. Pokud nic, neptej se.")
    if action.target is None:
        problems.append("Otázka musí mířit na konkrétní otevřený bod.")
        return problems
    problems += _check_target(state, action.target)
    if problems:
        return problems
    item = state.get(action.target)
    if item.dont_know:
        problems.append(f"Na bod {item.id} uživatel odpověděl „nevím“; nabídni možnosti nebo zvol jiný bod.")
    elif item.asked:
        problems.append(f"Na bod {item.id} už otázka padla; nabídni možnosti nebo zvol jiný bod.")
    return problems


def _check_offer(state: IntentState, action: ProposedAction) -> list[str]:
    problems = []
    if not action.text.strip():
        problems.append("Nabídka nemá úvodní text.")
    options = [normalize(option) for option in action.options]
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        problems.append(f"Nabídni {MIN_OPTIONS} až {MAX_OPTIONS} možnosti.")
    if "" in options or len(set(options)) != len(options):
        problems.append("Možnosti musí být neprázdné a navzájem různé.")
    for option in action.options:
        if state.find_by_text(option, Status.REJECTED) is not None:
            problems.append(f"Možnost „{option.strip()}“ už uživatel odmítl.")
    if action.target is None:
        problems.append("Nabídka musí mířit na konkrétní otevřený bod.")
        return problems
    target_problems = _check_target(state, action.target)
    problems += target_problems
    if not target_problems:
        item = state.get(action.target)
        if item.offered:
            problems.append(f"K bodu {item.id} už možnosti zazněly; nech ho otevřený.")
        if item.unknown_assumption:
            problems.append("Volba postupu neověří předpoklad. Cílem má být samostatný krok, jinak shrň.")
    return problems


def commit(state: IntentState, decision: Decision) -> None:
    """Zapíše důsledky povoleného kroku a uzavře tah."""
    action = decision.action
    target = state.find(action.target)
    if action.kind is ActionKind.ASK:
        target.asked += 1
    elif action.kind is ActionKind.OFFER:
        target.offered += 1
        for option in action.options:
            state.add_proposal(option, target.kind, answers=target.id)
    elif action.kind is ActionKind.SUMMARIZE:
        state.turns_since_summary = 0
        state.stalled_turns = 0
    elif action.kind is ActionKind.FINISH:
        state.finished = True
    state._event(f"krok:{action.kind.value}", target, "; ".join(decision.reasons))
    state.turn += 1
