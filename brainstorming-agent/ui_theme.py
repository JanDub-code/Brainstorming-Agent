"""Vzhled Streamlit UI: statické CSS a HTML z konstant kódu.

Do HTML se nikdy nevkládá text uživatele ani modelu; ten dál vypisuje `st.text`.
Barvy jsou poloprůhledné, aby fungovaly ve světlém i tmavém tématu Streamlitu
(vlastní [theme] v config.toml by přepínání podle systému vypnulo).

Systém: jeden akcent bez přechodů, škála písma (titulek, nadpis výzvy, popisky sekcí, text),
zaoblení 10 px u ovládání a 12 px u karet, barva druhu bodu jen jako tenký pruh a tečka.
"""
from __future__ import annotations

from html import escape

from state import Kind

# Barva druhu bodu: pruh karty, štítek pokrytí, mapa. Pořadí odpovídá přehledu.
KIND_COLORS = {
    Kind.INTENT: "#6d5efc",
    Kind.DIRECTION: "#3b82f6",
    Kind.CONSTRAINT: "#f59e0b",
    Kind.SUCCESS: "#10b981",
    Kind.STEP: "#06b6d4",
    Kind.OTHER: "#94a3b8",
}

LEVEL_LABELS = {"potvrzeno": "potvrzeno", "rozpracovano": "rozpracováno", "chybi": "chybí"}

_KIND_RULES = "\n".join(
    f'[class*="st-key-card-{kind.value}-"] {{ --kind: {color}; }}' for kind, color in KIND_COLORS.items()
)

CSS = """
<style>
:root {
  --accent: #6d5efc;
  --line: color-mix(in srgb, currentColor 12%, transparent);
  --muted: color-mix(in srgb, currentColor 58%, transparent);
  --r-control: 10px; --r-card: 12px;
}

/* Rozvržení: na širokém monitoru se obsah neroztahuje donekonečna */
/* Horní lišta s navigací má 60 px a překrývá obsah; odsazení s rezervou. */
.block-container { padding-top: 5rem !important; max-width: 1320px; }
[data-testid="stHeaderActionElements"] { display: none; }  /* kotvy u nadpisů jen ruší */

/* Typografie */
h1 { font-size: 1.45rem !important; font-weight: 700 !important; letter-spacing: -0.01em; padding: 0 !important;
     display: flex; align-items: center; gap: 0.55rem; }
h1::before { content: ""; width: 0.95rem; height: 0.95rem; border-radius: 4px; background: var(--accent);
             box-shadow: 5px 5px 0 color-mix(in srgb, var(--accent) 35%, transparent); flex: none; }
h3 { font-size: 1.3rem !important; font-weight: 650 !important; letter-spacing: -0.01em; }
h4 { font-size: 0.72rem !important; font-weight: 650 !important; text-transform: uppercase; letter-spacing: 0.08em;
     color: var(--muted) !important; padding: 0.9rem 0 0.15rem !important; }

/* Ovládání: jeden akcent, žádné přechody */
button, [data-testid="stExpander"] details { border-radius: var(--r-control) !important; }
[data-testid="stBaseButton-primary"]:not(:disabled) {
  background: var(--accent) !important; border-color: var(--accent) !important; color: #fff !important;
}
[data-testid="stBaseButton-primary"]:hover:not(:disabled) { filter: brightness(1.07); }
[data-testid="stProgressBarTrack"] { height: 6px !important; border-radius: 99px; }
[data-testid="stProgressBarTrack"] > div { background: var(--accent) !important; border-radius: 99px; }
[data-testid="stRadioOption"][data-selected="true"]:not([data-disabled="true"]) > div > div:first-child {
  background-color: var(--accent) !important;
}
[data-testid="stTab"] { border-radius: 8px 8px 0 0; padding-left: 0.7rem !important; padding-right: 0.7rem !important; }
[data-testid="stTab"][aria-selected="true"] { background: color-mix(in srgb, var(--accent) 9%, transparent); }
[data-testid="stTab"][aria-selected="true"],
[data-testid="stTab"][aria-selected="true"] * { color: var(--accent) !important; }
[data-testid="stTab"] .react-aria-SelectionIndicator { background-color: var(--accent) !important; }

/* Krokovač přehrávače vývoje (segmented control): vybraný krok plným akcentem */
button[data-variant="segmented_control"] { font-size: 0.85rem; }
button[data-variant="segmented_control"][aria-checked="true"] {
  background: var(--accent) !important; border-color: var(--accent) !important; color: #fff !important;
}
button[data-variant="segmented_control"][aria-checked="true"] * { color: #fff !important; }

/* Upozornění, co by při ukončení zůstalo mimo dohodu */
[class*="st-key-stop-hint"] p { font-size: 0.82rem; }
[class*="st-key-stop-hint"] p::before { content: "● "; color: #f59e0b; }

/* Prázdný stav chatu: jedna výzva a náměty jako karty */
[class*="st-key-empty-state"] {
  border: 1px dashed var(--line); border-radius: 16px; padding: 1.4rem 1.4rem 1rem;
}
[class*="st-key-starter_"] button {
  min-height: 6.2rem; align-items: flex-start; justify-content: flex-start; text-align: left;
  padding: 0.85rem 0.9rem !important; border: 1px solid var(--line) !important; border-radius: var(--r-card) !important;
  transition: border-color 0.15s ease, transform 0.15s ease;
}
[class*="st-key-starter_"] button:hover:not(:disabled) { border-color: var(--accent) !important; transform: translateY(-1px); }
[class*="st-key-starter_"] button .stMarkdownEllipsis,
[class*="st-key-starter_"] button p { white-space: normal !important; overflow: visible !important;
  text-overflow: clip !important; font-size: 0.9rem; line-height: 1.35; }

/* Chat: uživatel v jemné bublině, agent bez pozadí */
[data-testid="stChatMessage"] { border-radius: 14px; padding: 0.65rem 0.9rem; }
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
  background: color-mix(in srgb, var(--accent) 7%, transparent);
}
[class*="st-key-why-"], [class*="st-key-guard-"] {
  border-left: 2px solid var(--note); padding: 0.2rem 0 0.2rem 0.7rem; border-radius: 0 8px 8px 0;
  background: color-mix(in srgb, var(--note) 7%, transparent);
}
[class*="st-key-why-"] { --note: #0ea5e9; }
[class*="st-key-guard-"] { --note: #f59e0b; }
[class*="st-key-why-"] p, [class*="st-key-guard-"] p { font-size: 0.88rem; }

/* Výběr možnosti přímo v chatu a rychlé odpovědi: kompaktní „pilulky“ */
[class*="st-key-pick_"] button, [class*="st-key-quick_"] button {
  min-height: 0; padding: 0.2rem 0.8rem !important; border-radius: 99px !important; font-size: 0.85rem;
}
[class*="st-key-pick_"] button:hover:not(:disabled), [class*="st-key-quick_"] button:hover:not(:disabled) {
  border-color: var(--accent) !important; color: var(--accent) !important;
}

/* Karty bodů: tenký pruh podle druhu; návrh čárkovaně; otevřená otázka bez výplně */
[class*="st-key-card-"] {
  --kind: #94a3b8;
  border: 1px solid var(--line) !important; border-left: 3px solid var(--kind) !important;
  border-radius: var(--r-card) !important; padding: 0.75rem 0.9rem !important; gap: 0.45rem !important;
  background: color-mix(in srgb, var(--kind) 4%, transparent);
  transition: box-shadow 0.15s ease;
}
[class*="st-key-card-"]:hover { box-shadow: 0 2px 14px color-mix(in srgb, var(--kind) 16%, transparent); }
[class*="st-key-card-"][class*="-navrh-"] {
  border-style: dashed !important; border-left-style: solid !important;
  border-top-color: color-mix(in srgb, var(--kind) 45%, transparent) !important;
  border-right-color: color-mix(in srgb, var(--kind) 45%, transparent) !important;
  border-bottom-color: color-mix(in srgb, var(--kind) 45%, transparent) !important;
}
[class*="st-key-card-"][class*="-otevrene-"] { background: transparent; }
[class*="st-key-card-"] button { min-height: 0; padding: 0.25rem 0.75rem !important; font-size: 0.85rem; }
[class*="st-key-card-"] [data-testid="stExpander"] summary { padding-top: 0.35rem; padding-bottom: 0.35rem; font-size: 0.85rem; }
""" + _KIND_RULES + """

/* Historie jako časová osa; zásah kontroly v kódu zvýrazněný */
[class*="st-key-event-"] {
  border-left: 2px solid var(--line); padding: 0.1rem 0 0.4rem 0.8rem; margin-left: 0.3rem; position: relative;
}
[class*="st-key-event-"]::before {
  content: ""; position: absolute; left: -5px; top: 0.45rem; width: 8px; height: 8px;
  border-radius: 50%; background: var(--accent);
}
[class*="st-key-event-shield-"] {
  border-left-color: #f59e0b; background: color-mix(in srgb, #f59e0b 8%, transparent); border-radius: 0 8px 8px 0;
}
[class*="st-key-event-shield-"]::before { background: #f59e0b; }
[class*="st-key-event-cancel-"]::before { background: #ef4444; }
[class*="st-key-event-check_circle-"]::before,
[class*="st-key-event-format_quote-"]::before,
[class*="st-key-event-edit-"]::before { background: #10b981; }
[class*="st-key-event-undo-"]::before { background: #94a3b8; }

/* Mapa záměru */
[data-testid="stGraphVizChart"] svg { max-width: 100%; height: auto; }

/* Pokrytí záměru */
.ba-coverage { display: flex; flex-wrap: wrap; gap: 0.35rem; margin: 0.1rem 0 0.35rem; }
.ba-chip {
  display: inline-flex; align-items: center; gap: 0.35rem;
  padding: 0.15rem 0.6rem; border-radius: 99px; font-size: 0.8rem;
  border: 1px solid color-mix(in srgb, var(--kind) 45%, transparent);
}
.ba-chip::before { content: ""; width: 0.5rem; height: 0.5rem; border-radius: 50%; border: 2px solid var(--kind); }
.ba-chip.potvrzeno { background: color-mix(in srgb, var(--kind) 14%, transparent); font-weight: 600; }
.ba-chip.potvrzeno::before { background: var(--kind); }
.ba-chip.rozpracovano::before { background: linear-gradient(90deg, var(--kind) 50%, transparent 50%); }
.ba-chip.chybi { opacity: 0.55; border-style: dashed; }

/* Stránky Jak to funguje a Výsledky */
[class*="st-key-pillar-"] { border-radius: var(--r-card) !important; }
[data-testid="stMetric"] { border-radius: var(--r-card) !important; }
</style>
"""


def coverage_html(coverage: list[tuple[Kind, str, str]]) -> str:
    """Štítky pokrytí; vstupem jsou jen konstanty kódu (druh, nadpis, úroveň)."""
    chips = "".join(
        f'<span class="ba-chip {level}" style="--kind: {KIND_COLORS[kind]}" '
        f'title="{escape(LEVEL_LABELS[level])}">{escape(heading)}</span>'
        for kind, heading, level in coverage
    )
    return f'<div class="ba-coverage">{chips}</div>'
