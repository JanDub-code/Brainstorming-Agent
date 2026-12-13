"""Podklady živého studia. Do prohlížeče neposíláme celé odpovědi API ani metadata účastníka."""
from math import isfinite

import mapa
from experimenty import control_inputs
from guards import ActionKind, Verdict
from loop import ModelTurn, run_turn
from prezentace import slides
from render import coverage
from state import IntentState, Status
from vizualizace import timeline_points


ACTIONS = {ActionKind.ASK: "Otázka", ActionKind.OFFER: "Nabídka možností",
           ActionKind.SUMMARIZE: "Shrnutí", ActionKind.FINISH: "Konec"}
VERDICTS = {Verdict.OK: "Schváleno", Verdict.RETRY: "Vráceno k opravě", Verdict.FORCED: "Krok nahrazen"}


def trace(turn, simulated=False):
    """Oddělujeme skutečný návrh od rozhodnutí. Kód může celé znění kroku nahradit."""
    result = turn["result"]
    attempts = []
    calls = turn["calls"]
    for i in range(max(len(calls), len(result.attempts))):
        decision = result.attempts[i] if i < len(result.attempts) else None
        call = calls[i] if i < len(calls) else {}
        response = call.get("response")
        proposed = response.get("action") if isinstance(response, dict) else None
        action = proposed if isinstance(proposed, dict) else {}
        kind = str(action.get("kind", ""))
        status = call.get("status")
        failed = status is not None and status != "ok"
        attempts.append({
            "proposal": ACTIONS.get(kind, "Návrh není v záznamu") if not failed else "Volání selhalo",
            "text": str(action.get("text") or "") if not failed else str(status),
            "verdict": VERDICTS[decision.verdict] if decision else "Kontrola není v záznamu",
            "reasons": decision.reasons if decision else [],
            "issue": failed or bool(decision and decision.verdict != Verdict.OK),
            "simulated": simulated,
        })
    return {"attempts": attempts, "violations": result.violations,
            "final": VERDICTS[result.verdict], "reasons": result.reasons,
            "intervention": bool(result.violations or result.verdict != Verdict.OK
                                 or any(a.verdict != Verdict.OK for a in result.attempts))}


def snapshot(state, kinds):
    levels = coverage(state)
    items = {item.id: item for item in state.items}
    # Zodpovězení otevřené otázky používá také replaced_by, ale nejde o změnu názoru.
    replacements = sum(item.status == Status.REPLACED and item.replaced_by in items
                       and items[item.replaced_by].answers != item.id for item in state.items)
    return {
        "nodes": mapa.nodes(state, kinds),
        "areas": [[name, level] for _, name, level in levels],
        "coverage": round(100 * sum(level == "potvrzeno" for _, _, level in levels) / len(levels)),
        "confirmed": len(state.with_status(Status.CONFIRMED)), "open": len(state.askable()),
        "replacements": replacements,
    }


def frames(state, turns, kinds, simulated=False):
    """Součty přes dokončené tahy. Chybějící historický stav zůstane mezerou i v grafu."""
    points = {p.turn: p.state for p in timeline_points(turns, state)[1:]}
    output = []
    num_calls = timed_turns = interventions = failed = 0
    elapsed = 0.0
    for i, slide in enumerate(slides("C", state, turns)):
        panel = i == len(turns)
        current = points.get(None if panel else i)
        review = None
        if not panel:
            turn = turns[i]
            review = trace(turn, simulated)
            interventions += int(review["intervention"])
            calls = [] if simulated else turn["calls"]
            num_calls += len(calls)
            failed += sum(c["status"] != "ok" for c in calls)
            if calls:
                times = [float(c["elapsed_seconds"]) for c in calls]
                if all(isfinite(t) and t >= 0 for t in times):
                    timed_turns += 1
                    elapsed += sum(times)
        output.append({
            **{k: slide[k] for k in ("title", "user", "answer", "action", "options", "why", "changes", "note")
               if k in slide},
            "review": review, "state": snapshot(current, kinds) if current is not None else None,
            "usage": {"count": num_calls, "failed": failed, "interventions": interventions,
                      "average": round(elapsed / timed_turns, 2) if timed_turns else None},
        })
    return output


def control_demo():
    """Připravené vstupy projdou běžnou smyčkou i kontrolami, bez sítě a umělých časů."""
    state = IntentState()
    (message, proposals), = control_inputs()
    calls = []

    def next_proposal(*_):
        proposal = proposals.pop(0)
        calls.append({"status": "ok", "response": proposal})
        return ModelTurn.model_validate(proposal)

    result = run_turn(state, message, next_proposal)
    return state, [{"calls": calls, "result": result, "items_after": state.model_dump(mode="json")["items"]}]
