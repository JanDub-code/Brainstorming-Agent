"""Prezentace jen pro čtení. Prohlížeč dostane jen data potřebná pro snímky."""
from guards import ActionKind
from state import IntentState, Status
from vizualizace import classified_changes, timeline_points, turn_checks


_ACTIONS = {
    ActionKind.ASK: "Otázka", ActionKind.OFFER: "Nabídka možností",
    ActionKind.SUMMARIZE: "Shrnutí", ActionKind.FINISH: "Závěrečný přehled",
}


def _snapshot(previous: IntentState | None, current: IntentState) -> dict:
    counts = [len(current.with_status(status)) for status in (Status.CONFIRMED, Status.PROPOSED, Status.OPEN)]
    if previous is None:
        return {"counts": counts, "note": "Chybí předchozí snímek. Změny nelze určit."}
    changes = [[kind, label, text] for kind, _, label, text in classified_changes(previous, current)]
    return {"counts": counts, "changes": changes}


def slides(mode: str, state: IntentState, turns: list[dict]) -> list[dict]:
    """Jeden snímek na odpověď, případně navíc úpravy po poslední odpovědi."""
    snapshots = {}
    if mode == "C":
        snapshots = {p.turn: p.state for p in timeline_points(turns, state) if p.turn is not None}
    previous = IntentState()
    frames = []
    user = ""
    for message in state.messages:
        if message.role == "user":
            user = message.content
            continue
        index = len(frames)
        turn = turns[index]
        frame = {"title": f"Tah {index + 1}", "user": user, "answer": message.content,
                 "options": message.options, "action": "Odpověď agenta"}
        if any(call["status"] != "ok" for call in turn["calls"]):
            frame["warning"] = "Volání modelu selhalo. Zobrazená odpověď může být náhradní."
        if mode == "C":
            result = turn["result"]
            frame.update(action=_ACTIONS[result.action.kind], why=result.action.what_changes,
                         checks=turn_checks(result))
            current = snapshots.get(index)
            if current is None:
                frame["note"] = "Tento tah nemá platný snímek bodů."
            else:
                frame.update(_snapshot(previous, current))
            previous = current
        frames.append(frame)
        user = ""
    if mode == "C" and frames and (previous is None or previous.items != state.items):
        frames.append({"title": "Poslední stav", "action": "Potvrzené body",
                       "answer": "\n".join(f"• {item.text}" for item in state.with_status(Status.CONFIRMED))
                                 or "Zatím nic potvrzeno.", **_snapshot(previous, state)})
    return frames
