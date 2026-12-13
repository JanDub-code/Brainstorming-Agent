"""Společná časová osa B a C z hotových záznamů. Bez volání modelu."""
import json
from itertools import zip_longest
from pathlib import Path

from loop import TurnResult
from prezentace import slides
from state import STOP_COMMAND, IntentState, Message


PILOTS = Path(__file__).resolve().parent / "pilot-codex"
FILES = {"B": "2026-11-28-rezim-b-pilot-2.json", "C": "2026-11-28-pilot-3.json"}
SCENARIOS = {
    "Změna názoru": "zmena_nazoru",
    "Když uživatel neví": "nevim",
    "Kdy rozhovor ukončit": "staci",
}


def pilot(mode: str, scenario: str) -> dict:
    """Převede vybraný pilot z listopadu na stejné části jako při načtení exportu UI."""
    record = json.loads((PILOTS / FILES[mode]).read_text(encoding="utf-8"))
    case = next((s for s in record["scenarios"] if s["name"] == scenario), None)
    if record["mode"] != mode or not case or not case["turns"]:
        raise ValueError("Chybí scénář nebo nesouhlasí režim pilotu.")
    turns = []
    if mode == "B":
        state = IntentState()
        for turn in case["turns"]:
            state.messages.extend([Message(role="user", content=turn["user_message"]),
                                   Message(role="assistant", content=turn["reply"])])
            turns.append({"calls": turn["calls"], "result": None})
        state.finished = case["turns"][-1]["user_message"] == STOP_COMMAND
    else:
        state = IntentState.model_validate(case["turns"][-1]["state_after"])
        for turn in case["turns"]:
            turns.append({"calls": turn["calls"], "result": TurnResult.model_validate(turn["result"]),
                          "items_after": turn["state_after"]["items"]})
    return {"mode": mode, "state": state, "turns": turns, "model": record["model_requested"]}


def _frames(record: dict):
    state, turns = record["state"], record["turns"]
    if not turns or len(turns) != sum(m.role == "assistant" for m in state.messages):
        raise ValueError("Pro oba režimy je potřeba alespoň jeden úplný tah.")
    frames = slides(record["mode"], state, turns)
    for frame, turn in zip(frames, turns):
        frame["calls"] = len(turn["calls"])
    # Úpravy v panelu po odpovědi nejsou další tah modelu.
    panel = frames.pop() if len(frames) > len(turns) else None
    final = frames.pop() if state.finished else None
    if final and "warning" not in final:
        final["action"] = "Přehled vytvořený modelem" if final["calls"] else "Přehled sestavený ze stavu"
    return frames, final, panel


def compare(b: dict, c: dict) -> list[dict]:
    """Běžné tahy podle pořadí, závěrečné přehledy spolu i při různém počtu tahů."""
    if b["mode"] != "B" or c["mode"] != "C":
        raise ValueError("Očekávám záznam B vlevo a C vpravo.")
    left, end_b, _ = _frames(b)
    right, end_c, panel = _frames(c)
    pairs = [{"title": f"Tah {n}", "b": x, "c": y}
             for n, (x, y) in enumerate(zip_longest(left, right), 1)]
    if end_b or end_c:
        pairs.append({"title": "Závěrečný přehled", "b": end_b, "c": end_c})
    if panel:
        pairs.append({"title": "Poslední stav bodů", "b": None, "c": panel})
    return pairs
