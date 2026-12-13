"""Odbočení v režimu C. Záznam tahu je neměnný, zprávy a log se pouze prodlužují."""
from copy import deepcopy
import hashlib
import json

from guards import ActionKind
from state import IntentState


def _digest(state, call_count):
    raw = json.dumps([state.model_dump(mode="json"), call_count], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def checkpoint(state: IntentState, call_count: int) -> dict:
    """Body už jsou v items_after. Zprávy, log a všechna volání stačí oříznout na tehdejší délku."""
    return {
        "flow": state.model_dump(mode="json", exclude={"messages", "items", "log"}),
        "messages": len(state.messages), "log": len(state.log), "calls": call_count,
        "sha256": _digest(state, call_count),
    }


def fork(state: IntentState, turns: list[dict], calls: list[dict], number: int):
    """Vrátí nezávislou kopii po daném tahu (číslováno od 1). Neúplný stav neodhadujeme."""
    if not 1 <= number <= len(turns):
        raise ValueError("Neznámý tah.")
    turn = turns[number - 1]
    point = turn.get("checkpoint")
    if not isinstance(point, dict):
        raise ValueError("U tohoto tahu chybí údaje pro odbočení.")
    try:
        log, messages, count = point["log"], point["messages"], point["calls"]
        for size, source in ((log, state.log), (messages, state.messages), (count, calls)):
            if type(size) is not int or not 0 <= size <= len(source):
                raise ValueError("Neplatná délka historie.")
        data = state.model_dump(mode="json", include={"messages", "log"})
        restored = IntentState.model_validate({
            **point["flow"], "items": turn["items_after"],
            "messages": data["messages"][:messages], "log": data["log"][:log],
        })
        if (restored.turn != number or not restored.messages or restored.messages[-1].role != "assistant"
                or sum(m.role == "assistant" for m in restored.messages) != number
                or restored.finished or restored.stop_requested or turn["result"].action.kind == ActionKind.FINISH
                or _digest(restored, count) != point["sha256"]):
            raise ValueError("Nesouhlasí snímek.")
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError("Snímek není úplný nebo je rozhovor v tomto tahu ukončený.") from error
    return restored, deepcopy(turns[:number]), deepcopy(calls[:count])


def label(number: int) -> str:
    return f"Varianta {number}" if number else "Originál"


def diagram(parent: int, child: int, after: int, left: int, right: int) -> str:
    """Rozcestník do porovnání. Všechny popisky jsou interní čísla a pevné názvy."""
    lanes = []
    for number, total, y, color in [(parent, left, 36, "#67dfbf"), (child, right, 100, "#bfafff")]:
        lanes.append(f"""
          <path d="M206 68 C272 68 244 {y} 324 {y} H503" stroke="{color}" stroke-width="3" fill="none"/>
          <circle cx="503" cy="{y}" r="6" fill="{color}"/>
          <text x="524" y="{y+6}" fill="{color}" font-weight="600">{label(number)}</text>
          <text x="855" y="{y+6}" fill="#f3f5ff" text-anchor="end">Další tahy: {total-after}</text>""")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="880" height="136" viewBox="0 0 880 136">
      <rect width="880" height="136" rx="18" fill="#141a28"/>
      <g font-family="Segoe UI, sans-serif" font-size="18">
        <text x="24" y="74" fill="#f3f5ff">Po tahu {after}</text>
        <path d="M146 68 H206" stroke="#8591ad" stroke-width="3"/>
        {''.join(lanes)}
        <circle cx="206" cy="68" r="13" fill="#6d5bdc" stroke="#e1dcff" stroke-width="3"/>
      </g></svg>"""
