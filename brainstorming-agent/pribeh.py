"""Příběh nápadu. Kapitoly vznikají pouze z uložených zpráv, bodů a vazeb."""
from state import Kind, Status, STOP_COMMAND, normalize
from guards import ActionKind
from vizualizace import timeline_points


def chapters(mode, state, turns, *, branches=(), active=None):
    """Jeden zdroj obsahu pro přehrávání i tisk. Návrhy nejsou rozhodnutí."""
    if not turns:
        raise ValueError("Příběh začne po první odpovědi agenta.")
    story = []

    def section(title, rows, icon):
        if rows:
            story.append({"title": title, "rows": rows, "icon": icon})

    if mode == "B":
        # Režim B nemá ověřené body. Zůstáváme u skutečných replik.
        for n, message in enumerate(state.messages, 1):
            last = state.finished and n == len(state.messages)
            section("Závěrečný přehled" if last else "Rozhovor bez panelu",
                    [("Uživatel" if message.role == "user" else "Model", message.content)],
                    "finish" if last else "ask")
        return story

    messages = [m.content for m in state.messages if m.role == "user" and normalize(m.content) != STOP_COMMAND]
    section("Výchozí nápad", [("První zpráva", messages[0] if messages else "Ukončeno bez zadání.")], "start")
    snapshots = timeline_points(turns, state)[1:]
    labels = {p.turn: p.label for p in snapshots}
    proposals, questions, decisions = [], [], []
    seen = set()
    for point in snapshots:
        when = point.label if point.turn is not None else "Poslední stav"
        for item in point.state.items:
            if item.id not in seen and item.status == Status.PROPOSED:
                proposals.append((when, item.text))
            seen.add(item.id)
    for i, turn in enumerate(turns):
        action = turn["result"].action
        if action.kind == ActionKind.ASK:
            questions.append((f"Tah {i+1}", action.text))
            if action.what_changes:
                questions.append(("Proč se agent ptal", action.what_changes))
        elif action.kind == ActionKind.OFFER and i not in labels:
            # Staré exporty nemusí mít snímky. V nich známe jen nabídku v odpovědi.
            proposals.extend((f"Tah {i+1}", option) for option in action.options)
    section("Návrhy v průběhu", list(dict.fromkeys(proposals)), "paths")
    section("Důležité otázky", questions, "ask")
    items = {item.id: item for item in state.items}
    for item in state.items:
        if item.status == Status.REPLACED:
            new = items.get(item.replaced_by)
            if new and new.answers == item.id:
                decisions.extend([("Otázka", item.text), ("Odpověď", new.text)])
            elif new:
                decisions.extend([("Původně", item.text), ("Náhrada", new.text)])
            else:
                decisions.append(("Nahrazeno", item.text))
        elif item.status == Status.REJECTED:
            decisions.append(("Odmítnuto", item.text))
        elif item.status == Status.OPEN and item.skipped:
            decisions.append(("Přeskočeno", item.text))
    for event in state.log:
        if event.op == Status.CONFIRMED and event.detail.startswith("upraveno z: "):
            decisions.append(("Před úpravou", event.detail.removeprefix("upraveno z: ")))
    replies = [(f"Zpráva {i}", m) for i, m in enumerate(messages[1:], 2)]
    section("Slovy uživatele", replies, "ask")
    section("Co se změnilo", decisions, "change")
    for branch in branches:
        section("Alternativní cesty", branch, "paths")
    section("Čeká na potvrzení", [("Návrh", i.text) for i in state.with_status(Status.PROPOSED)], "paths")
    confirmed = state.with_status(Status.CONFIRMED)
    categories = {Kind.INTENT: "Záměr", Kind.DIRECTION: "Směr", Kind.CONSTRAINT: "Omezení",
                  Kind.SUCCESS: "Kritérium úspěchu", Kind.STEP: "Další krok", Kind.OTHER: "Potvrzeno"}
    final = [(categories[i.kind], i.text) for i in confirmed]
    section("Výsledný záměr" if state.finished else "Zatím potvrzeno",
            ([("Vybraná cesta", active)] if active else []) +
            (final or [("Stav", "Zatím není potvrzen žádný bod.")]), "finish")
    next_steps = [("Dohodnutý krok", i.text) for i in confirmed if i.kind == Kind.STEP]
    next_steps.extend(("K vyjasnění", i.text) for i in state.askable())
    if not next_steps and state.with_status(Status.PROPOSED):
        next_steps.append(("Doporučení", "Projít zbývající návrhy a rozhodnout, které mají být součástí záměru."))
    section("Co dál", next_steps or [("Stav", "V záznamu nejsou uvedené další kroky ani otevřené otázky.")], "next")
    return story


def branch_summary(paths, routes, names, winner, active):
    """Přehled variant se záměrně drží mimo seznam rozhodnutí aktivní cesty."""
    branches = []
    for i in routes:
        status = ["Aktivní" if i == active else "Alternativa"]
        if i == winner:
            status.append("vítěz")
        if i:
            edge = routes[i]
            origin = f"Z cesty {names[edge['parent']]} po tahu {edge['after_turn']}"
        else:
            origin = "Začátek rozhovoru"
        rows = [(" · ".join(status), names[i]), ("Původ", origin)]
        rows += [("Potvrzeno v této cestě", x.text) for x in paths[i].with_status(Status.CONFIRMED)]
        branches.append(rows)
    return branches
