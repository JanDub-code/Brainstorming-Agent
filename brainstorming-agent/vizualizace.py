"""Mapa záměru (Graphviz DOT) a historie změn bodů; obojí čistě ze stavu, bez Streamlitu a bez modelu."""
from __future__ import annotations

import textwrap
from dataclasses import dataclass

from render import _KIND_HEADINGS
from state import Focus, IntentState, Item, Kind, Status
from ui_theme import KIND_COLORS

WRAP = 26  # znaků na řádek uzlu, aby mapa zůstala úzká i v panelu


def strategy_label(state: IntentState, action) -> str:
    if action.kind == "otazka":
        point = state.find(action.target)
        return {Focus.EXPLORE: "Porozumění záměru", Focus.CHALLENGE: "Prověření předpokladu",
                Focus.REFINE: "Upřesnění rozhodnutí"}.get(point.focus if point else None, "Otázka")
    return {"moznosti": "Hledání možností", "shrnuti": "Kontrola mezer a shrnutí",
            "konec": "Výsledný záměr"}[action.kind]


def _dot(text: str) -> str:
    """Text do uvozeného řetězce DOT: zpětné lomítko a uvozovky escapované, vlastní zalomení."""
    lines = textwrap.wrap(" ".join(text.split()), WRAP) or [""]
    # \\ zabrání sekvencím Graphvizu jako \N nebo \G (jméno uzlu, grafu) z textu uživatele.
    return "\\n".join(line.replace("\\", "\\\\").replace('"', '\\"') for line in lines)


def _tint(color: str, amount: float = 0.82) -> str:
    """Světlá varianta barvy druhu: tmavý text na ní je čitelný ve světlém i tmavém tématu."""
    rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(c + (255 - c) * amount):02x}" for c in rgb)


def _item_node(name: str, item: Item) -> str:
    color = KIND_COLORS[item.kind]
    if item.status == Status.CONFIRMED:
        style = f'style="rounded,filled" fillcolor="{_tint(color)}" color="{color}" penwidth=1.6'
        label = _dot(item.text)
    elif item.status == Status.PROPOSED:
        style = f'style="rounded,dashed,filled" fillcolor="#ffffff" color="{color}"'
        label = _dot(item.text)
    else:
        style = f'style="rounded,dotted,filled" fillcolor="#ffffff" color="{color}"'
        label = _dot("? " + item.text)
    return f'"{name}" [label="{label}" {style}]'


def intent_map_dot(state: IntentState) -> str:
    """Záměr uprostřed, oblasti kolem něj. Odmítnuté, nahrazené a přeskočené body se nekreslí."""
    shown = [item for item in state.items if item.status in (Status.CONFIRMED, Status.PROPOSED)
             or item.status == Status.OPEN and not item.skipped]
    # Jména uzlů z pořadí, ne z id: id z nahraného záznamu nesmí rozbít zápis DOT.
    names = {item.id: f"n{index}" for index, item in enumerate(shown)}
    intents = [item for item in shown if item.kind == Kind.INTENT and item.status == Status.CONFIRMED]
    intent_color = KIND_COLORS[Kind.INTENT]
    root = _dot(" · ".join(item.text for item in intents)) if intents else "Záměr zatím\\nnepotvrzený"
    lines = [
        "digraph zamer {",
        '  graph [rankdir=LR bgcolor="transparent" pad=0.2 nodesep=0.22 ranksep=0.45];',
        '  node [shape=box fontname="Helvetica" fontsize=11 fontcolor="#1e293b" margin="0.14,0.07"];',
        '  edge [color="#94a3b8" arrowhead=none penwidth=1.2];',
        f'  "root" [label="{root}" style="rounded,filled" fillcolor="{intent_color}" color="{intent_color}" '
        'fontcolor="#ffffff" fontsize=13 penwidth=2];',
    ]
    for item in shown:
        if item.kind == Kind.INTENT and item.status != Status.CONFIRMED:
            lines += [f"  {_item_node(names[item.id], item)};", f'  "root" -> "{names[item.id]}";']
    for kind, heading in _KIND_HEADINGS:
        if kind == Kind.INTENT:
            continue
        items = [item for item in shown if item.kind is kind]
        if kind == Kind.OTHER and not items:
            continue
        color, hub = KIND_COLORS[kind], f"hub_{kind.value}"
        if items:
            lines.append(f'  "{hub}" [label="{heading}" style="rounded,filled" fillcolor="{color}" '
                         f'color="{color}" fontcolor="#ffffff"];')
        else:  # oblast, o které přehled mlčí (kontrola mezer)
            lines.append(f'  "{hub}" [label="{heading}\\n(chybí)" style="rounded,dashed" color="{color}" '
                         f'fontcolor="{color}"];')
        lines.append(f'  "root" -> "{hub}";')
        for item in items:
            lines += [f"  {_item_node(names[item.id], item)};", f'  "{hub}" -> "{names[item.id]}";']
    # Zodpovězenou otázku na mapě zastupuje její potvrzená odpověď.
    names.update({i.id: "root" for i in intents})
    names.update({key: names[answer.id] for key, answer in state.decisions().items()})
    for point in state.items:
        end = names.get(point.id)
        for key in point.depends_on:
            start = names.get(key)
            if start and end and start != end:
                lines.append(f'  "{start}" -> "{end}" [arrowhead=normal color="#6d5efc" constraint=false];')
    lines.append("}")
    return "\n".join(lines)


@dataclass
class Entry:
    turn: int
    icon: str       # material ikona Streamlitu, konstanta kódu
    label: str      # popis události, konstanta kódu
    text: str = ""  # text bodu nebo podrobnost; může pocházet od uživatele či modelu, vypisovat přes st.text


_LABELS = {
    "pridano:navrh": (":material/lightbulb:", "Agent navrhl"),
    "pridano:otevrene": (":material/help:", "Agent otevřel otázku"),
    "navrh": (":material/replay:", "Vráceno k potvrzení"),
    "odmitnuto": (":material/cancel:", "Odmítnuto"),
    "nahrazeno": (":material/swap_horiz:", "Nahrazeno"),
    "otevrene": (":material/replay:", "Otázka znovu otevřena"),
    "preskoceno": (":material/skip_next:", "Přeskočeno"),
    "nevim": (":material/psychology_alt:", "Odpověď „nevím“"),
    "krok:otazka": (":material/forum:", "Agent se zeptal"),
    "krok:moznosti": (":material/list:", "Agent nabídl možnosti"),
    "krok:shrnuti": (":material/summarize:", "Průběžné shrnutí"),
    "krok:konec": (":material/flag:", "Rozhovor ukončen"),
    "oprava_kroku": (":material/shield:", "Kontrola v kódu vrátila krok modelu k opravě"),
    "hloubka": (":material/tune:", "Změna hloubky vedení"),
    "obnoveno_ze_zaznamu": (":material/upload_file:", "Relace obnovena ze záznamu"),
    "vraceno": (":material/undo:", "Vrácena poslední akce"),
    "odbocka": (":material/alt_route:", "Vytvořena varianta"),
}
_SKIPPED = {"navazano", "stop"}  # vnitřní vazby a duplicitní značka konce
# U těchto událostí je podrobnost užitečná (důvod opravy, hloubka, původní znění, soubor).
_WITH_DETAIL = {"oprava_kroku", "hloubka", "vraceno", "obnoveno_ze_zaznamu", "potvrzeno", "odbocka", "navrh"}


def history(state: IntentState) -> list[Entry]:
    """Srozumitelná historie z logu, od nejnovější. Neznámé události ukáže pod jejich kódem."""
    entries = []
    for event in state.log:
        if event.op in _SKIPPED:
            continue
        item = state.find(event.item_id)
        subject = f"{item.id}: {item.text}" if item is not None else ""
        if event.op == "pridano:potvrzeno":
            icon, label = ":material/format_quote:", "Potvrzeno citací uživatele"
        elif event.op == "potvrzeno":
            edited = event.detail.startswith("upraveno z:")
            icon, label = (":material/edit:", "Upraveno a potvrzeno") if edited else (
                ":material/check_circle:", "Potvrzeno v panelu")
        elif event.op in _LABELS:
            icon, label = _LABELS[event.op]
        else:  # kód události může pocházet z nahraného záznamu: do textu, ne do Markdownu popisku
            icon, label = ":material/info:", "Jiná událost"
            subject = " ".join(part for part in (event.op, subject) if part)
        # krok:* nese důvody jen tehdy, když kód krok změnil (např. vynucené shrnutí)
        detail = event.detail if event.op in _WITH_DETAIL or event.op.startswith("krok:") else ""
        text = "\n".join(part for part in (subject, detail) if part)
        entries.append(Entry(turn=event.turn, icon=icon, label=label, text=text))
    return entries[::-1]


def provenance(item: Item) -> tuple[str, str, str]:
    """Odkud bod pochází: (popisek, material ikona, barva štítku). Vše konstanty kódu."""
    if item.status == Status.CONFIRMED:
        if item.quote:
            return "Doloženo citací", ":material/format_quote:", "green"
        return "Potvrzeno tebou v panelu", ":material/how_to_reg:", "blue"
    if item.status == Status.PROPOSED:
        if item.review:
            return "Po změně znovu k potvrzení", ":material/replay:", "orange"
        return "Návrh agenta · čeká na tebe", ":material/lightbulb:", "orange"
    if item.status == Status.OPEN:
        return "Otevřená otázka", ":material/help:", "gray"
    return "Neaktivní", ":material/block:", "gray"


def turn_checks(result) -> list[tuple[str, list[str]]]:
    """Zásahy kontrol v kódu v jednom tahu: (popisek, podrobnosti). Prázdné, když vše prošlo bez zásahu.

    Popisky jsou konstanty; podrobnosti mohou obsahovat text modelu či uživatele (vypisovat přes st.text).
    """
    checks = []
    if result.violations:
        # Citace bez doložení (zůstane návrhem), neplatný odkaz na bod, výhrada v souhlasu…
        checks.append(("Kód odmítl část změny navržené modelem", list(result.violations)))
    if len(result.attempts) > 1:
        checks.append(("Kód vrátil krok modelu k opravě", list(result.attempts[0].reasons)))
    if result.verdict == "vynuceno" and result.reasons:
        checks.append(("Další krok určil kód, ne model", list(result.reasons)))
    return checks


# --- Vývoj záměru: přehrávač po tazích --------------------------------------------------------------

@dataclass
class Point:
    label: str               # „Začátek“, „Tah 3“, „Konec“, „Teď“ (konstanty kódu)
    state: IntentState       # body v tom okamžiku
    turn: int | None = None  # index do seznamu tahů, nebo None pro začátek a současnost


def timeline_points(turns: list[dict], current: IntentState) -> list[Point]:
    """Začátek, stav bodů po každém tahu a současnost (zahrnuje i pozdější akce v panelu).

    Tahy bez snímku (záznam ze starší verze) nebo s neplatným snímkem se přeskočí, nic se nedomýšlí.
    """
    points = [Point("Začátek", IntentState())]
    for index, turn in enumerate(turns):
        items = turn.get("items_after")
        if not isinstance(items, list):
            continue
        try:
            snapshot = IntentState(items=[Item.model_validate(item) for item in items])
        except ValueError:  # ValidationError je podtřída ValueError
            continue
        result = turn.get("result")
        finished = result is not None and getattr(result.action, "kind", None) == "konec"
        points.append(Point("Konec" if finished else f"Tah {index + 1}", snapshot, index))
    points.append(Point("Teď", current))
    return points


_STATUS_CHANGES = {
    Status.CONFIRMED: (":material/check_circle:", "Potvrzeno"),
    Status.REJECTED: (":material/cancel:", "Odmítnuto"),
    Status.OPEN: (":material/replay:", "Otázka znovu otevřena"),
    Status.PROPOSED: (":material/undo:", "Vráceno mezi návrhy"),
}
_NEW_ITEMS = {
    Status.PROPOSED: (":material/lightbulb:", "Agent navrhl"),
    Status.OPEN: (":material/help:", "Agent otevřel otázku"),
    Status.REJECTED: (":material/cancel:", "Přidáno a odmítnuto"),
    Status.REPLACED: (":material/swap_horiz:", "Přidáno a nahrazeno"),
}


# Porovnání přes == (hodnoty StrEnum), ne `is`: po hot reloadu mají snímek a stav různé verze tříd.
def diff_states(before: IntentState, after: IntentState) -> list[tuple[str, str, str]]:
    """Co se mezi dvěma okamžiky změnilo: (ikona, popisek, text bodu). Popisky a ikony jsou konstanty."""
    return [(icon, label, text) for _, icon, label, text in classified_changes(before, after)]


def classified_changes(before: IntentState, after: IntentState) -> list[tuple[str, str, str, str]]:
    """Stejné změny s rozlišením nových a upravených bodů podle ID (pro prezentaci)."""
    old = {item.id: item for item in before.items}
    changes = []
    for item in after.items:
        subject = f"{item.id}: {item.text}"
        previous = old.get(item.id)
        if previous is None:
            if item.status == Status.CONFIRMED:
                icon, label = (":material/format_quote:", "Potvrzeno citací") if item.quote else (
                    ":material/check_circle:", "Přidáno jako potvrzené")
            else:
                icon, label = _NEW_ITEMS[item.status]
            changes.append(("new", icon, label, subject))
        elif previous.status != item.status:
            if item.status == Status.REPLACED:
                icon, label = ((":material/task_alt:", "Otázka zodpovězena") if previous.status == Status.OPEN
                               else (":material/swap_horiz:", "Nahrazeno"))
            else:
                icon, label = _STATUS_CHANGES[item.status]
            changes.append(("changed", icon, label, subject))
        elif previous.text != item.text:
            changes.append(("changed", ":material/edit:", "Upraveno", subject))
        if item.dont_know and not (previous and previous.dont_know):
            changes.append(("changed", ":material/psychology_alt:", "Odpověď „nevím“", subject))
        if item.skipped and not (previous and previous.skipped):
            changes.append(("changed", ":material/skip_next:", "Přeskočeno", subject))
    return changes
