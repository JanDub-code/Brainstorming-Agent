"""Shrnutí a závěrečný přehled skládá kód přímo ze stavu.

Model je nepíše, aby nemohl nepotvrzený návrh vydávat za dohodnutou věc.
"""
from __future__ import annotations

from state import STOP_COMMAND, IntentState, Item, Kind, Status

SUMMARY_HINT = (f"Chceš-li skončit, napiš samostatně {STOP_COMMAND} nebo použij tlačítko „Stačí“. "
                "Jinak můžeš pokračovat v chatu.")

_KIND_HEADINGS = (
    (Kind.INTENT, "Záměr"),
    (Kind.DIRECTION, "Zvolený směr"),
    (Kind.CONSTRAINT, "Omezení"),
    (Kind.SUCCESS, "Kritéria úspěchu"),
    (Kind.STEP, "Další kroky"),
    (Kind.OTHER, "Další potvrzené body"),
)


# Kontrola mezer před koncem (edge case detector, L2 s. 24): pevný seznam oblastí, které má
# dobře definovaný záměr pokrýt (L3 s. 36). Nápověda říká, na co se oblast ptá.
GAP_HINTS = {
    Kind.INTENT: "co má vzniknout nebo se vyřešit",
    Kind.DIRECTION: "jaké řešení nebo přístup",
    Kind.CONSTRAINT: "čas, rozpočet, technologie",
    Kind.SUCCESS: "podle čeho poznáš, že se to povedlo",
    Kind.STEP: "co udělat jako první",
}


def missing_categories(state: IntentState) -> list[str]:
    """Oblasti, o kterých přehled mlčí: žádný potvrzený bod, návrh ani otevřený bod jejich druhu.

    Přeskočený otevřený bod se počítá jako pokrytý; uživatel o něm už rozhodl.
    Odmítnutý ani nahrazený bod oblast nepokrývá.
    """
    covered = {item.kind for item in state.with_status(Status.CONFIRMED, Status.PROPOSED, Status.OPEN)}
    return [f"{heading.lower()} ({GAP_HINTS[kind]})"
            for kind, heading in _KIND_HEADINGS if kind in GAP_HINTS and kind not in covered]


def coverage(state: IntentState) -> list[tuple[Kind, str, str]]:
    """Pokrytí oblastí z kontroly mezer: potvrzeno, rozpracováno (návrh či otevřený bod), chybí."""
    confirmed = {item.kind for item in state.with_status(Status.CONFIRMED)}
    started = {item.kind for item in state.with_status(Status.PROPOSED, Status.OPEN)}
    return [(kind, heading, "potvrzeno" if kind in confirmed else "rozpracovano" if kind in started else "chybi")
            for kind, heading in _KIND_HEADINGS if kind in GAP_HINTS]


def render_gaps(state: IntentState) -> str | None:
    """Jeden řádek bez odrážek, aby nemohl vypadat jako dohodnutý bod ani sekce přehledu."""
    missing = missing_categories(state)
    if not missing:
        return None
    return f"O čem přehled zatím mlčí: {', '.join(missing)}. Nic z toho není dohodnuté; můžeš to doplnit."


def _section(heading: str, items: list[Item]) -> list[str]:
    if not items:
        return []
    # Obsah bodu nesmí zalomením řádku vytvořit další odrážku či sekci dohody.
    return [f"{heading}:", *(f"- {' '.join(item.text.split())}" for item in items), ""]


def _unconfirmed(state: IntentState) -> list[str]:
    return [
        *_section("Návrhy čekající na tvé potvrzení", state.with_status(Status.PROPOSED)),
        *_section("Otevřené body", state.askable()),
    ]


def render_summary(state: IntentState) -> str:
    lines = _section("Na čem jsme se shodli", state.with_status(Status.CONFIRMED))
    if not lines:
        lines = ["Zatím nemáme nic potvrzeného.", ""]
    gaps = render_gaps(state)
    # Mezery jdou jen do průběžného shrnutí před koncem; závěrečný přehled zůstává stejný
    # jako dřív, aby ho slepé hodnocení (hodnoceni.py) nerozlišilo od režimu B.
    return "\n".join([*lines, *_unconfirmed(state), *([gaps, ""] if gaps else []), SUMMARY_HINT])


def render_evidence(state: IntentState) -> str:
    """Přehled s doložením (Markdown): u každého potvrzeného bodu citace, nebo že ho potvrdil v panelu.

    Samostatný export pro zprávu; závěrečný přehled v chatu (a tím slepé hodnocení) se nemění.
    """
    def flat(text: str) -> str:
        return " ".join(text.split())

    lines = ["# Přehled záměru s doložením", ""]
    confirmed = state.with_status(Status.CONFIRMED)
    for kind, heading in _KIND_HEADINGS:
        items = [item for item in confirmed if item.kind is kind]
        if not items:
            continue
        lines += [f"## {heading}", ""]
        for item in items:
            source = f"citace: „{flat(item.quote)}“" if item.quote else "potvrzeno nebo upraveno v panelu"
            lines += [f"- {flat(item.text)}", f"  - {source}"]
        lines.append("")
    if not confirmed:
        lines += ["Nic nebylo potvrzeno.", ""]
    for heading, items in (("Návrhy bez potvrzení", state.with_status(Status.PROPOSED)),
                           ("Otevřené body", state.askable())):
        if items:
            lines += [f"## {heading}", "", *(f"- {flat(item.text)}" for item in items), ""]
    gaps = missing_categories(state)
    if gaps:
        lines += ["## O čem přehled mlčí", "", *(f"- {gap}" for gap in gaps), ""]
    return "\n".join(lines).rstrip() + "\n"


def render_overview(state: IntentState) -> str:
    confirmed = state.with_status(Status.CONFIRMED)
    lines = ["Přehled záměru", ""]
    for kind, heading in _KIND_HEADINGS:
        lines += _section(heading, [item for item in confirmed if item.kind is kind])
    if not confirmed:
        lines += ["Nic nebylo potvrzeno.", ""]
    rest = _unconfirmed(state)
    if rest:
        lines += ["Následující body nejsou součástí potvrzeného záměru.", "", *rest]
    return "\n".join(lines).rstrip()
