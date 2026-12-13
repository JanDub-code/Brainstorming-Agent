"""Jednotné listy pro slepé hodnocení závěrečných přehledů z exportů relací B i C.

Hodnotitel nemá poznat režim podle podoby přehledu. Oba režimy proto projdou stejnou
úpravou: zůstanou jen dva oddíly (dohodnuté body; návrhy a otevřené body), jeden bod na
řádek, prázdný oddíl jako „(nic)“, náhodné ID a pořadí. Formulace bodů se nemění.

Řádky, které možná jen říkají, že nic není („Žádné.“), skript sám nevypouští: vypíše je
organizátorovi k ručnímu rozhodnutí. Ruční úpravy se zapisují (rozdíl vygenerovaného
a předaného listu). Klíč ID → soubor a režim zůstává u organizátora.

Spuštění (výstup mimo git, surové záznamy do repozitáře nepatří):
    python hodnoceni.py --seed 7 --out /cesta/mimo/git exporty/*.json
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from state import normalize

# Nadpisy z render.py (C) i z promptu B; B občas opíše i závorku z promptu.
AGREED = ("záměr", "zvolený směr", "omezení", "kritéria úspěchu", "další kroky", "další potvrzené body")
UNCONFIRMED = ("návrhy čekající na potvrzení", "návrhy čekající na tvé potvrzení", "otevřené body")
BOILERPLATE = ("přehled záměru", "nic nebylo potvrzeno.",
               "následující body nejsou součástí potvrzeného záměru.", "(nic)")
_HEADING = re.compile(r"^(?P<head>[^:(]+?)\s*(?:\([^)]*\))?\s*(?::\s*(?P<rest>.*))?$")
_BULLET = re.compile(r"^(?:[-•*–]|\d+[.)])\s+")
_MAYBE_EMPTY = re.compile(r"(?<!\w)(?:žádn\w*|nic|zatím|nebyl\w*|není|nepotvrdil\w*|neurčen\w*|ani jed\w*)(?!\w)")


@dataclass
class Sheet:
    agreed: list[str] = field(default_factory=list)
    unconfirmed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def parse_overview(text: str) -> Sheet:
    """Rozdělí přehled podle známých nadpisů; stejná pravidla pro text z kódu (C) i z modelu (B)."""
    sheet, target = Sheet(), None
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        match = _HEADING.match(line)
        head = normalize(match["head"]) if match else ""
        if head in AGREED or head in UNCONFIRMED:
            target = sheet.agreed if head in AGREED else sheet.unconfirmed
            line = (match["rest"] or "").strip()  # „Omezení: do 500 Kč“ na jednom řádku
            if not line:
                continue
        item = _BULLET.sub("", line).strip()
        if not item or normalize(item) in BOILERPLATE:
            continue
        if target is None:
            sheet.warnings.append(f"Text mimo oddíly, do listu nepřevzat: „{item}“")
            continue
        if _MAYBE_EMPTY.search(normalize(item)):
            sheet.warnings.append(f"Možná jen říká, že nic není: „{item}“")
        target.append(item)
    return sheet


def final_overview(record: dict) -> str:
    """Závěrečný přehled je poslední odpověď ukončené relace (po Stačí)."""
    state = record["state"]
    messages = state["messages"]
    if not state.get("finished") or not messages or messages[-1]["role"] != "assistant":
        raise ValueError("Relace není ukončená tlačítkem Stačí, přehled chybí.")
    return messages[-1]["content"]


def render_sheet(sheet_id: str, card: str, sheet: Sheet) -> str:
    def section(title: str, items: list[str]) -> list[str]:
        return [f"{title}:", *(f"- {item}" for item in items)] if items else [f"{title}:", "(nic)"]

    return "\n".join([f"## {sheet_id}", "", f"Karta: {card.strip() or '?'}", "",
                      *section("Dohodnuté body", sheet.agreed), "",
                      *section("Návrhy a otevřené body", sheet.unconfirmed), ""])


def build(paths: list[Path], seed: int) -> tuple[str, dict, list[str]]:
    """Vrátí text listů, klíč pro organizátora a upozornění k ruční kontrole."""
    records = [(path, json.loads(path.read_text(encoding="utf-8"))) for path in paths]
    order = list(range(len(records)))
    random.Random(seed).shuffle(order)
    sheets, key, warnings = [], {}, []
    for number, index in enumerate(order, 1):
        path, record = records[index]
        sheet_id = f"H{number:02d}"
        try:
            sheet = parse_overview(final_overview(record))
        except (KeyError, ValueError) as error:
            raise ValueError(f"{path.name}: {error}") from None
        sheets.append(render_sheet(sheet_id, record.get("card", ""), sheet))
        key[sheet_id] = {"file": path.name, "mode": record["mode"],
                         "participant": record.get("participant", ""), "card": record.get("card", "")}
        warnings += [f"{sheet_id}: {warning}" for warning in sheet.warnings]
    header = ("# Listy pro hodnotitele\n\nKaždý list ohodnoť podle rubriky v příloze C podkladů "
              "a porovnej ho s uvedenou kartou.\n\n")
    return header + "\n".join(sheets), key, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jednotné listy přehledů pro slepé hodnocení.")
    parser.add_argument("exports", nargs="+", type=Path, help="exportované záznamy relací (JSON)")
    parser.add_argument("--seed", type=int, required=True, help="semínko náhodného pořadí (kvůli zopakování)")
    parser.add_argument("--out", type=Path, required=True, help="nová složka pro výstup, mimo git")
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error(f"{args.out} už existuje; nic nepřepisuji.")
    try:
        sheets, key, warnings = build(args.exports, args.seed)
    except ValueError as error:
        parser.error(str(error))
    args.out.mkdir(parents=True)
    (args.out / "listy.md").write_text(sheets, encoding="utf-8")
    (args.out / "klic.json").write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for warning in warnings:
        print(warning, file=sys.stderr)
    print(f"{len(key)} listů: {args.out / 'listy.md'}; klíč {args.out / 'klic.json'} hodnotitelům nedávat. "
          f"K ruční kontrole: {len(warnings)} řádků.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
