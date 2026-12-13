"""Podklady interaktivní mapy. Každý snímek používá jen vazby a citace dostupné v daném okamžiku."""
from state import IntentState, Status
from vizualizace import timeline_points


STATUS = {
    Status.CONFIRMED: "Potvrzeno", Status.PROPOSED: "Návrh", Status.OPEN: "Otázka",
    Status.REPLACED: "Nahrazeno", Status.REJECTED: "Odmítnuto",
}


def nodes(state: IntentState, kinds: dict) -> list[dict]:
    items = {item.id: item for item in state.items}
    if len(items) != len(state.items) or "" in items:
        raise ValueError("Body musí mít jedinečné neprázdné identifikátory.")
    result = []
    for item in state.items:
        skipped = item.skipped and item.status == Status.OPEN
        node = {"id": item.id, "text": item.text, "kind": kinds[item.kind], "category": item.kind.value,
                "status": "preskoceno" if skipped else item.status.value,
                "label": "Přeskočeno" if skipped else STATUS[item.status],
                "quote": item.quote, "links": []}
        # U zodpovězené otázky existují oba odkazy. Hrana má být jen jedna.
        if item.answers in items:
            node["links"].append([item.answers, "Odpovídá na", "Odpověď"])
        if item.replaced_by in items and items[item.replaced_by].answers != item.id:
            node["links"].append([item.replaced_by, "Nahrazeno bodem", "Nahrazuje"])
        if item.replaces in items and item.status == Status.PROPOSED:
            node["links"].append([item.replaces, "Navrhuje nahradit", "Návrh náhrady"])
        result.append(node)
    return result


def map_frames(state: IntentState, turns: list[dict], kinds: dict) -> list[dict]:
    points = timeline_points(turns, state)
    frames = []
    for point in points[1:]:
        if point.turn is None and frames and point.state.items == points[-2].state.items:
            continue
        label = "Poslední stav" if point.turn is None else point.label
        frames.append({"label": label, "nodes": nodes(point.state, kinds)})
    return frames
