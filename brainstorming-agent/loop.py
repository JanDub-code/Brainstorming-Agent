"""Jeden tah rozhovoru: pozorování -> změna stavu -> kontrola -> krok.

Volání modelu je předané jako funkce, takže smyčku lze testovat bez modelu.
"""
from __future__ import annotations

from typing import Callable

from pydantic import BaseModel, ConfigDict, Field

from delta import StateDelta, apply_delta
from guards import ActionKind, Decision, ProposedAction, Verdict, commit, decide, forced_summary
from state import STOP_COMMAND, IntentState, Message, normalize


class ModelTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delta: StateDelta = Field(default_factory=StateDelta)
    action: ProposedAction


# Stav obsahuje historii dokončených tahů; aktuální zpráva se předává zvlášť.
ModelFn = Callable[[IntentState, str, list[str]], ModelTurn]


class TurnResult(BaseModel):
    message: str
    action: ProposedAction
    verdict: Verdict
    reasons: list[str] = Field(default_factory=list)      # proč kód krok změnil nebo vrátil
    violations: list[str] = Field(default_factory=list)   # co neprošlo ze změny stavu
    model_calls: int = 0
    attempts: list[Decision] = Field(default_factory=list)  # jedna kontrola na každé volání model_fn


def run_turn(state: IntentState, user_message: str, model_fn: ModelFn, max_retries: int = 1) -> TurnResult:
    if state.finished:
        raise RuntimeError("Rozhovor už skončil.")

    if not state.stop_requested and normalize(user_message) == STOP_COMMAND:
        state.request_stop()
    if state.stop_requested:  # tlačítko „Stačí“ nebo samostatný příkaz; bez modelu
        decision = decide(state, ProposedAction(kind=ActionKind.FINISH))
        return _close(state, decision, [], user_message, [])

    proposal = model_fn(state, user_message, [])
    report = apply_delta(state, proposal.delta, user_message)
    state.register_progress()

    decision = decide(state, proposal.action, report.refs)
    attempts = [decision.model_copy(deep=True)]
    while decision.verdict is Verdict.RETRY and len(attempts) <= max_retries:
        state._event("oprava_kroku", detail="; ".join(decision.reasons))
        # Změna stavu už je zapsaná; z opravy se bere jen nový krok.
        proposal = model_fn(state, user_message, decision.reasons)
        decision = decide(state, proposal.action, report.refs)
        attempts.append(decision.model_copy(deep=True))
    if decision.verdict is Verdict.RETRY:
        decision = forced_summary(state, decision.reasons)

    return _close(state, decision, report.violations, user_message, attempts)


def _close(state: IntentState, decision: Decision, violations: list[str], user_message: str,
           attempts: list[Decision]) -> TurnResult:
    commit(state, decision)
    if user_message:  # stisk tlačítka bez textu není další zpráva uživatele
        state.messages.append(Message(role="user", content=user_message))
    state.messages.append(Message(role="assistant", content=decision.action.text,
                                  options=decision.action.options, recommendation=decision.action.recommendation))
    return TurnResult(message=decision.action.text, action=decision.action, verdict=decision.verdict,
                      reasons=decision.reasons, violations=violations,
                      model_calls=len(attempts), attempts=attempts)
