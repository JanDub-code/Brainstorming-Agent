"""Stránky pro akademiky a zájemce: jak agent funguje a co ukázaly piloty. Model nevolají.

Veškerý Markdown je konstanta kódu. Data z JSON záznamů pilotů jdou do tabulek (st.dataframe), ne do Markdownu.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from statistics import median

import streamlit as st

PILOT_DIR = Path(__file__).resolve().parent / "pilot-codex"

# Kontext k jednotlivým běhům podle README; selhání zůstávají vidět jako data (metodika A1).
PILOT_NOTES = {
    "2026-11-17-prvni-beh.json": "Selhalo před modelem: CLI odmítlo nastavení providera. Chyba konfigurace, ne modelu.",
    "2026-11-17-rozhovory.json": "Chyba parseru adaptéru (diagnostika brána jako nástroj). Opraveno, ne chyba modelu.",
    "2026-11-17-pilot-1.json": "První úplný pilot. Scénář „nevím“ nepokryl větev otázka → nevím → nabídka.",
    "2026-11-17-pilot-2.json": "Po zúžení vstupu a úpravě promptu (řízení dialogu nejsou fakta).",
    "2026-11-28-pilot-3.json": "Verze po opravách review (citace, NFC, výhrady, export).",
    "2026-11-28-rezim-b-pilot-1.json": "Srovnávací režim B: stejný model, silný prompt, bez stavu a kontrol.",
    "2026-11-28-rezim-b-pilot-2.json": "Režim B po sjednocení nadpisů přehledu pro slepé hodnocení.",
    "2026-11-30-pilot-kriterium.json": "Kritérium úspěchu (A15): zapsání s citací a otevření chybějícího kritéria.",
}

ARCHITECTURE = """digraph smycka {
  graph [rankdir=LR bgcolor="transparent" pad=0.25 nodesep=0.35 ranksep=0.5];
  node [shape=box style="rounded,filled" fontname="Helvetica" fontsize=12 fontcolor="#1e293b" margin="0.18,0.1"];
  edge [color="#94a3b8" fontname="Helvetica" fontsize=10 fontcolor="#64748b" penwidth=1.3];
  uzivatel [label="Uživatel\\nzpráva v chatu" fillcolor="#d1fae5" color="#10b981"];
  model [label="Model (Codex)\\nnavrhne změnu stavu\\na další krok (JSON)" fillcolor="#fef3c7" color="#f59e0b"];
  citace [label="Kód: citace\\ntvrzení jen s doslovnou\\ncitací uživatele" fillcolor="#ede9fe" color="#7c5cff"];
  pravidla [label="Kód: pravidla kroku\\njedna otázka s důvodem,\\npo „nevím“ možnosti" fillcolor="#ede9fe" color="#7c5cff"];
  stav [label="Stav záměru\\nbody s původem\\na historií" fillcolor="#e0f2fe" color="#3b82f6"];
  panel [label="Panel: potvrď,\\nuprav, odmítni" fillcolor="#d1fae5" color="#10b981"];
  prehled [label="Přehled píše kód\\njen z potvrzeného" fillcolor="#e0f2fe" color="#3b82f6"];
  uzivatel -> model; model -> citace; citace -> pravidla;
  pravidla -> model [label="max. 1 oprava" style=dashed color="#f59e0b"];
  pravidla -> stav; stav -> panel; panel -> uzivatel [label="rozhoduje člověk"];
  stav -> prehled [label="Stačí" style=dashed];
}"""

PROBLEM = """**Problém.** Chatboti při brainstormingu domýšlejí za uživatele. Odhad modelu se v dlouhém
rozhovoru tiše stane „dohodou“ a z vágního nápadu vznikne plán, který uživatel nikdy neřekl."""
SOLUTION = """**Řešení.** Model jen *navrhuje*. Co se zapíše jako dohoda, rozhoduje kód: tvrzení musí stát
na doslovné citaci uživatele, jinak zůstane návrhem, který člověk potvrdí, nebo odmítne."""
DIFFERENCE = """**Co je jinak.** Pravidla nehlídá prompt, ale kód, a lze je testovat. Každý bod má původ
a historii, závěrečný přehled skládá kód jen z potvrzeného a export umožní slepé hodnocení."""

RULES = """
| Pravidlo | Jak ho kód vynucuje |
|---|---|
| Dohodu potvrzuje jen uživatel | Kliknutím v panelu, nebo doslovnou citací celých slov (aspoň dvě, nebo celá zpráva). Souhlas s výhradou („ano, ale…“) zůstane návrhem. |
| Jedna otázka s důvodem | Otázka míří na jeden otevřený bod a říká, co odpověď změní. Na tentýž bod jen jednou. |
| Nejdřív předpoklady | Dokud chybí rozhodnutí, na němž otázka závisí, kód nepustí otázku ani nabídku. Po změně rozhodnutí vrátí navázané odpovědi k potvrzení. |
| Po „nevím“ se neopakuje otázka | Místo ní 2–3 navzájem různé možnosti, které nebyly odmítnuty. |
| Shrnutí, když rozhovor stojí | Po dvou tazích bez změny od uživatele, jinak podle zvolené hloubky. |
| Ukončit smí jen uživatel | Když chce skončit model, kód místo konce ukáže shrnutí. |
| Přehled píše kód | Ze stavu, ne z textu modelu; nepotvrzené body jsou zvlášť a oblasti bez dohody vidět. |
| Chybný krok modelu | Jedna šance na opravu s důvody, pak shrnutí z kódu. Každý zásah je vidět u odpovědi i v historii. |
"""

MODES = """
| | Režim C (stavový agent) | Režim B (srovnávací) |
|---|---|---|
| Model a transport | stejný | stejný |
| Prompt | strukturovaný výstup podle schématu | silný prompt, volný text |
| Stav, citace, pravidla v kódu | ano | ne |
| Panel bodů, mapa, historie | ano | ne |
| Závěrečný přehled | skládá kód ze stavu | píše model |
"""

LIMITS = """
- **Citace se ověřuje doslovně, ne významově.** Kód pozná, že slova zazněla, ne že je model správně pochopil.
- **Souvislosti rozpoznává model.** Kód hlídá jen zaznamenané vazby. Agent sám neověří třeba dostupnost školního systému.
- **Ruční kontrola zabere čas.** Uživatel může každé rozhodnutí opravit, ale čím delší je zadání, tím více bodů musí projít.
- **Piloty používají syntetické vstupy.** Ověřují chování na konkrétních příkladech, ne celkovou spolehlivost.
- **Prahy jsou odhady.** Kadence shrnutí a limit tahů bez pokroku nejsou změřené hodnoty.
"""

AUDIENCES = """
- **Výzkum a výuka:** vynucená pravidla jsou testovaná offline, každý běh má hash promptu, schématu i zdrojů a export relace jde převést na listy pro slepé hodnocení B proti C.
- **Týmy a konzultanti:** zadání projektu, discovery workshop nebo příprava semestrální práce. Výsledkem je přehled, u kterého je vidět, co klient opravdu řekl a co je jen návrh.
"""


def about_page() -> None:
    st.title("Jak to funguje")
    st.caption("Stavový brainstormingový agent: model navrhuje, kód hlídá hranici důvěry, člověk rozhoduje.")
    for number, (column, text) in enumerate(zip(st.columns(3), (PROBLEM, SOLUTION, DIFFERENCE))):
        with column.container(border=True, key=f"pillar-{number}"):
            st.markdown(text)
    st.subheader("Jak se mění rozhovor")
    st.image(Path(__file__).with_name("vizualizace") / "workflow-4k.png", width="stretch")
    st.caption("Příklad: pro automatické hlídání zkoušek potřebuješ zdroj termínů. Agent nejdřív zjistí, "
               "jestli k nim máš přístup. Pokud ne, nabídne jiné cesty místo ladění synchronizace. "
               "Doporučení není dohoda. Kdykoli můžeš říct „Nevím“, přeskočit otázku nebo skončit.")
    st.subheader("Jeden tah rozhovoru")
    st.graphviz_chart(ARCHITECTURE, width="stretch")
    st.caption("Fialové kroky jsou kód, oranžový model, zelené člověk. Model nikdy nemění stav přímo.")
    rules, modes = st.columns([3, 2], gap="large")
    with rules:
        st.subheader("Pravidla, která hlídá kód, ne prompt")
        st.markdown(RULES)
    with modes:
        st.subheader("Dvě podmínky pro srovnání")
        st.markdown(MODES)
        st.subheader("Pro koho")
        st.markdown(AUDIENCES)
    st.subheader("Co zatím neumí")
    st.markdown(LIMITS)


def summarize_pilot(path: Path) -> dict:
    """Souhrn jednoho záznamu pilotu: scénáře, kontroly, volání, latence a tokeny. Chybějící pole toleruje."""
    record = json.loads(path.read_text(encoding="utf-8"))
    scenarios = record.get("scenarios", [])
    calls = [call for scenario in scenarios for turn in scenario.get("turns", []) for call in turn.get("calls", [])]
    seconds = [call["elapsed_seconds"] for call in calls if isinstance(call.get("elapsed_seconds"), (int, float))]
    usage = [call.get("usage") or {} for call in calls]
    checks = [value for scenario in scenarios for value in scenario.get("checks", {}).values()]
    # Datum a režim jdou i do popisku expanderu (Markdown), proto jen v ověřeném tvaru.
    date = str(record.get("started_at_utc", ""))[:10]
    return {
        "Záznam": path.name,
        "Datum": date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else "?",
        "Režim": {None: "C", "C": "C", "B": "B"}.get(record.get("mode"), "?"),  # nejstarší piloty byly jen v C
        "Scénáře prošly": f"{sum(bool(s.get('passed')) for s in scenarios)}/{len(scenarios)}",
        "Kontroly prošly": f"{sum(bool(value) for value in checks)}/{len(checks)}",
        "Volání": len(calls),
        "Neúspěšná volání": sum(call.get("status") != "ok" for call in calls),
        "Medián latence (s)": round(median(seconds), 1) if seconds else None,
        "Vstupní tokeny": sum(u.get("input_tokens", 0) for u in usage),
        "Výstupní tokeny": sum(u.get("output_tokens", 0) for u in usage),
        "Poznámka": PILOT_NOTES.get(path.name, ""),
        "_scenarios": [(s.get("name", "?"), bool(s.get("passed")), s.get("checks", {})) for s in scenarios],
        "_seconds": seconds,
    }


def load_pilots(directory: Path = PILOT_DIR) -> list[dict]:
    return [summarize_pilot(path) for path in sorted(directory.glob("*.json"))]


def results_page() -> None:
    st.title("Výsledky pilotů")
    st.caption("Načteno přímo ze záznamů v pilot-codex/. Piloty ověřují reakce na předem připravené "
               "zprávy. Výsledky zahrnují i neúspěšné běhy.")
    pilots = load_pilots()
    if not pilots:
        st.info("Ve složce pilot-codex zatím nejsou žádné záznamy.")
        return
    scenarios = [s for pilot in pilots for s in pilot["_scenarios"]]
    seconds = [value for pilot in pilots for value in pilot["_seconds"]]
    total, failed, passed = (sum(p["Volání"] for p in pilots), sum(p["Neúspěšná volání"] for p in pilots),
                             sum(ok for _, ok, _ in scenarios))
    for column, (label, value) in zip(st.columns(5), (
        ("Záznamy pilotů", len(pilots)),
        ("Scénáře prošly", f"{passed}/{len(scenarios)}"),
        ("Volání modelu", total),
        ("Neúspěšná volání", failed),
        ("Medián latence", f"{median(seconds):.1f} s" if seconds else "–"),
    )):
        column.metric(label, value, border=True)
    st.dataframe([{k: v for k, v in pilot.items() if not k.startswith("_")} for pilot in pilots],
                 hide_index=True, width="stretch")
    st.subheader("Kontroly po scénářích")
    for pilot in reversed(pilots):
        with st.expander(f"{pilot['Datum']} · režim {pilot['Režim']} · {pilot['Scénáře prošly']} scénářů"):
            st.text(pilot["Záznam"] + (f" — {pilot['Poznámka']}" if pilot["Poznámka"] else ""))
            rows = [{"Scénář": name, "Kontrola": check, "Prošla": bool(ok)}
                    for name, _, checks in pilot["_scenarios"] for check, ok in checks.items()]
            st.dataframe(rows, hide_index=True, width="stretch")
