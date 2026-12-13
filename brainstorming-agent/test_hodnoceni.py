import json
from pathlib import Path

import pytest

from app import export_record
from codex_adapter import CodexModel
from hodnoceni import build, main, parse_overview
from render import render_overview
from state import IntentState, Kind, Message

PILOT_B = Path(__file__).with_name("pilot-codex") / "2026-11-28-rezim-b-pilot-1.json"


def c_state():
    state = IntentState()
    state.add_confirmed("Rozpočet 0 Kč", Kind.CONSTRAINT, quote="rozpočet nula")
    state.add_confirmed("Aplikace pro studenty", Kind.INTENT, quote="aplikaci pro studenty")
    state.add_proposal("Kartičky k učení", Kind.DIRECTION)
    state.add_open("Do kdy má být hotovo?", Kind.CONSTRAINT)
    return state


def finished(state):
    state.messages.append(Message(role="assistant", content=render_overview(state)))
    state.finished = True
    return state


def write(tmp_path, name, mode, overview, card="K1"):
    state = {"messages": [{"role": "user", "content": "Ahoj", "options": []},
                          {"role": "assistant", "content": overview, "options": []}], "finished": True}
    path = tmp_path / name
    path.write_text(json.dumps({"mode": mode, "participant": "P01", "card": card, "state": state},
                               ensure_ascii=False), encoding="utf-8")
    return path


def test_c_overview_keeps_item_texts_in_overview_order_and_drops_boilerplate():
    sheet = parse_overview(render_overview(c_state()))
    assert sheet.agreed == ["Aplikace pro studenty", "Rozpočet 0 Kč"]  # pořadí nadpisů, ne vzniku
    assert sheet.unconfirmed == ["Kartičky k učení", "Do kdy má být hotovo?"]
    assert sheet.warnings == []
    empty = parse_overview(render_overview(IntentState()))
    assert (empty.agreed, empty.unconfirmed, empty.warnings) == ([], [], [])


def test_b_and_c_with_the_same_content_give_the_same_sheet():
    # B vypisuje všechny nadpisy i prázdné oddíly, C prázdné vynechává; list to srovná.
    b_text = ("Záměr\nAplikace pro studenty\n\nZvolený směr\n(nic)\n\nOmezení:\n• Rozpočet 0 Kč\n\n"
              "Další kroky (jen to, co potvrdil)\n(nic)\n\nNávrhy čekající na potvrzení\n1. Kartičky k učení\n\n"
              "Otevřené body: Do kdy má být hotovo?")
    assert parse_overview(b_text) == parse_overview(render_overview(c_state()))


def test_b_and_c_with_success_criterion_give_the_same_sheet():
    state = c_state()
    state.add_confirmed("Používá ji aspoň 10 spolužáků", Kind.SUCCESS, quote="aspoň 10 spolužáků")
    b_text = ("Záměr\nAplikace pro studenty\n\nZvolený směr\n(nic)\n\nOmezení:\n• Rozpočet 0 Kč\n\n"
              "Kritéria úspěchu\n- Používá ji aspoň 10 spolužáků\n\nDalší kroky\n(nic)\n\n"
              "Návrhy čekající na potvrzení\n1. Kartičky k učení\n\nOtevřené body: Do kdy má být hotovo?")
    c_sheet = parse_overview(render_overview(state))
    assert c_sheet.agreed == ["Aplikace pro studenty", "Rozpočet 0 Kč", "Používá ji aspoň 10 spolužáků"]
    assert parse_overview(b_text) == c_sheet


def test_real_b_overviews_parse_and_flag_lines_that_only_say_nothing():
    pilot = json.loads(PILOT_B.read_text(encoding="utf-8"))
    sheets = {s["name"]: parse_overview(s["turns"][-1]["reply"]) for s in pilot["scenarios"]}
    change = sheets["zmena_nazoru"]
    assert change.agreed[:2] == ["Nástroj na evidenci výpůjček knih pro váš klub.",
                                 "Webová aplikace v TypeScriptu. Původní volbu Pythonu jsi změnil."]
    # Řádek s dvojtečkou uprostřed není nadpis; nadpis se závorkou z promptu ano.
    assert change.unconfirmed[-1].startswith("Kdo bude výpůjčky zapisovat: jeden správce")
    assert "Žádné." in change.unconfirmed and len(change.agreed) == 4
    flagged = [w for sheet in sheets.values() for w in sheet.warnings]
    assert all(w.startswith("Možná jen říká, že nic není") for w in flagged)
    assert {"„Žádné.“", "„Zatím nebyl vybrán.“", "„Žádné nebyly potvrzeny.“"} <= {w.split(": ", 1)[1] for w in flagged}


def test_sheets_hide_the_mode_shuffle_reproducibly_and_keep_the_key_apart(tmp_path):
    overview = render_overview(c_state())
    paths = [write(tmp_path, f"r{i}.json", mode, overview, card=f"K{i}") for i, mode in enumerate("BCBC", 1)]
    sheets, key, warnings = build(paths, seed=3)
    assert build(paths, seed=3)[0] == sheets and warnings == []
    assert [entry["file"] for entry in key.values()] != [path.name for path in paths]  # zamíchané pořadí
    assert {entry["mode"] for entry in key.values()} == {"B", "C"}
    # Režim výstup listů vůbec neovlivní: po prohození B a C jsou listy stejné.
    (tmp_path / "x").mkdir()
    swapped = [write(tmp_path / "x", f"r{i}.json", mode, overview, card=f"K{i}") for i, mode in enumerate("CBCB", 1)]
    assert build(swapped, seed=3)[0] == sheets
    assert "Karta: K1" in sheets and "Dohodnuté body:\n- Aplikace pro studenty" in sheets


def test_real_c_export_goes_through_and_cli_never_overwrites(tmp_path, capsys):
    record = export_record("C", CodexModel(model="m"), finished(c_state()), [], "P02", "K3")
    path = tmp_path / "c.json"
    path.write_text(record, encoding="utf-8")
    out = tmp_path / "listy"
    assert main([str(path), "--seed", "1", "--out", str(out)]) == 0
    assert "Karta: K3" in (out / "listy.md").read_text(encoding="utf-8")
    assert json.loads((out / "klic.json").read_text(encoding="utf-8"))["H01"]["mode"] == "C"
    with pytest.raises(SystemExit):
        main([str(path), "--seed", "1", "--out", str(out)])
    assert "už existuje" in capsys.readouterr().err


def test_unfinished_session_is_refused_before_anything_is_written(tmp_path, capsys):
    path = tmp_path / "rozehrana.json"
    path.write_text(export_record("C", CodexModel(model="m"), c_state(), []), encoding="utf-8")
    with pytest.raises(SystemExit):
        main([str(path), "--seed", "1", "--out", str(tmp_path / "listy")])
    assert "není ukončená" in capsys.readouterr().err and not (tmp_path / "listy").exists()
