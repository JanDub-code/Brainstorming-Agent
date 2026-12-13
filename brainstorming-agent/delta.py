"""Změna stavu navržená modelem a její kontrola.

Tady leží hranice důvěry. Model může tvrdit, že uživatel něco řekl, potvrdil
nebo odmítl, ale každé takové tvrzení musí nést doslovnou citaci. Citaci, která
ve zprávě uživatele není, kód nepřijme: tvrzení se sníží na návrh k potvrzení.

Kontrola je doslovná, ne významová. Ověří, že slova zazněla, ne že je model
správně pochopil; krátká citace typu „jo“ projde, pokud ve zprávě je.
Citace se hledá jen jako souvislý úsek celých slov: v češtině je zápor součástí
slova, takže „chci“ nesmí projít uvnitř „nechci“. Jednoslovná citace stačí jen
tehdy, když je to celá zpráva; „ano“ vytržené z „ano, ale…“ neprojde. Potvrzení
textem navíc neprojde, když za citací následuje výhrada („ale“, „jenže“…):
bod zůstane návrhem a uživatel ho může potvrdit kliknutím.
"""
from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

from state import Focus, IntentState, InvalidTransition, Kind, Status, normalize

MIN_QUOTE_LEN = 2
MIN_QUOTE_WORDS = 2  # kratší citace jen tehdy, když je to celá zpráva
QUOTE_RULE = "doslovný úsek celých slov, aspoň dvě slova, nebo celá zpráva"
_QUOTE_TRIM = " \"'„“”‚‘’«».,!?;:…"
_WORD_CHAR = re.compile(r"\w")
_RESERVATION = re.compile(r"(?<!\w)(?:ale|jenže|akorát|ovšem|však|avšak)(?!\w)")


class _ModelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")  # model nemůže propašovat např. pole status


class Fact(_ModelInput):
    """Něco, co uživatel v poslední zprávě výslovně řekl."""
    text: str
    quote: str
    kind: Kind = Kind.OTHER
    replaces: str | None = None  # bod, který tím uživatel mění nebo zodpovídá
    ref: str | None = None


class TextDecision(_ModelInput):
    """Uživatel slovy přijal nebo odmítl existující bod."""
    item_id: str
    quote: str


class Proposal(_ModelInput):
    text: str
    kind: Kind = Kind.OTHER
    answers: str | None = None  # id nebo ref otevřeného bodu
    replaces: str | None = None  # id potvrzeného bodu nebo návrhu; ne současně s answers


class OpenPoint(_ModelInput):
    text: str
    kind: Kind = Kind.OTHER
    ref: str | None = None  # dočasné jméno, na které se může odkázat akce ve stejném tahu
    focus: Focus | None = None
    depends_on: list[str] = Field(default_factory=list)


class StateDelta(_ModelInput):
    facts: list[Fact] = Field(default_factory=list)
    confirmations: list[TextDecision] = Field(default_factory=list)
    rejections: list[TextDecision] = Field(default_factory=list)
    open_points: list[OpenPoint] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)
    dont_know: list[str] = Field(default_factory=list)


class ApplyReport(BaseModel):
    violations: list[str] = Field(default_factory=list)
    refs: dict[str, str] = Field(default_factory=dict)  # ref z delty -> skutečné id bodu


def _find_quote(quote: str, message: str) -> re.Match[str] | None:
    wanted = normalize(quote).strip(_QUOTE_TRIM)
    if len(wanted) < MIN_QUOTE_LEN:
        return None
    text = normalize(message)
    if len(wanted.split()) < MIN_QUOTE_WORDS and wanted != text.strip(_QUOTE_TRIM):
        return None
    # Hranice slova hlídáme jen tam, kde citace začíná či končí písmenem nebo číslicí.
    start = r"(?<!\w)" if _WORD_CHAR.match(wanted[0]) else ""
    end = r"(?!\w)" if _WORD_CHAR.match(wanted[-1]) else ""
    return re.search(start + re.escape(wanted) + end, text)


def quote_in_message(quote: str, message: str) -> bool:
    return _find_quote(quote, message) is not None


def apply_delta(state: IntentState, delta: StateDelta, user_message: str) -> ApplyReport:
    """Zapíše do stavu jen to, co projde pravidly. Zbytek vrátí jako porušení."""
    report = ApplyReport()
    bad = report.violations.append

    def check_ref(ref: str | None) -> None:
        if ref and (ref in report.refs or re.fullmatch(r"b\d+", ref)):
            raise InvalidTransition(f"Ref {ref!r} musí být jedinečný a nesmí vypadat jako id bodu.")

    for fact in delta.facts:
        try:
            check_ref(fact.ref)
            if quote_in_message(fact.quote, user_message):
                item = state.add_confirmed(fact.text, fact.kind, quote=fact.quote, replaces=fact.replaces)
                if fact.ref:
                    report.refs[fact.ref] = item.id
            else:
                bad(f"Tvrzení „{fact.text}“ nemá platnou citaci ze zprávy uživatele ({QUOTE_RULE}); "
                    "vedu ho jako návrh.")
                target = state.find(fact.replaces)
                answers = target.id if target and target.status is Status.OPEN else None
                state.add_proposal(fact.text, fact.kind, answers=answers,
                                   replaces=None if answers is not None else fact.replaces)
        except InvalidTransition as error:
            bad(str(error))

    for decisions, act, label, check_reservation in ((delta.confirmations, state.confirm, "Potvrzení", True),
                                                     (delta.rejections, state.reject, "Odmítnutí", False)):
        for decision in decisions:
            match = _find_quote(decision.quote, user_message)
            if match is None:
                bad(f"{label} bodu {decision.item_id} nemá platnou citaci ze zprávy uživatele ({QUOTE_RULE}).")
                continue
            if check_reservation and _RESERVATION.search(normalize(user_message), match.start()):
                bad(f"Potvrzení bodu {decision.item_id} má ve zprávě výhradu („ale“, „jenže“…); "
                    "bod zůstává návrhem k potvrzení.")
                continue
            try:
                act(decision.item_id, quote=decision.quote)
            except InvalidTransition as error:
                bad(str(error))

    for point in delta.open_points:
        try:
            check_ref(point.ref)
            parents = [report.refs.get(key, key) for key in point.depends_on]
            item = state.add_open(point.text, point.kind, focus=point.focus, depends_on=parents)
        except InvalidTransition as error:
            bad(str(error))
            continue
        if point.ref:
            report.refs[point.ref] = item.id

    # Až po založení otevřených bodů: „nevím“ často míří na bod z téže zprávy a model na něj
    # odkáže jeho ref, stejně jako v proposals a action.target.
    for item_id in delta.dont_know:
        try:
            state.mark_dont_know(report.refs.get(item_id, item_id))
        except InvalidTransition as error:
            bad(str(error))

    for proposal in delta.proposals:
        answers = report.refs.get(proposal.answers, proposal.answers) if proposal.answers else None
        try:
            state.add_proposal(proposal.text, proposal.kind, answers=answers, replaces=proposal.replaces)
        except InvalidTransition as error:
            bad(str(error))

    return report
