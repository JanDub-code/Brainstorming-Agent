"""Interaktivní mapa pracuje se snímky pouze pro čtení."""
import json

import pytest
from streamlit.testing.v1 import AppTest

import app as ui
import mapa
from porovnani_rezimu import pilot
from state import IntentState, Kind


def test_replacement_does_not_leak_into_previous_turn():
    record = pilot("C", "zmena_nazoru")
    state = record["state"]
    before = state.model_dump_json()
    frames = mapa.map_frames(state, record["turns"], ui.KINDS)
    assert [frame["label"] for frame in frames] == ["Tah 1", "Tah 2", "Konec"]
    assert "TypeScript" not in str(frames[0])
    first = {n["id"]: n for n in frames[0]["nodes"]}
    second = {n["id"]: n for n in frames[1]["nodes"]}
    assert first["b2"]["status"] == "potvrzeno" and first["b2"]["links"] == []
    assert second["b2"]["status"] == "nahrazeno"
    assert second["b2"]["links"] == [["b4", "Nahrazeno bodem", "Nahrazuje"]]
    assert "TypeScript" in second["b4"]["quote"]
    assert [n["links"][0][0] for n in second.values() if n["status"] == "navrh"] == ["b3"] * 3
    assert state.model_dump_json() == before


def test_answer_has_one_link_and_panel_action_gets_its_own_frame():
    state = IntentState()
    question = state.add_open("Pro koho?", Kind.DIRECTION)
    option = state.add_proposal("Pro studenty", Kind.DIRECTION, answers=question.id)
    turns = [{"items_after": state.model_dump(mode="json")["items"]}]
    state.confirm(option.id)
    first, last = mapa.map_frames(state, turns, ui.KINDS)
    assert first["nodes"][1]["status"] == "navrh"
    assert last["label"] == "Poslední stav"
    assert last["nodes"][0]["links"] == []
    assert last["nodes"][1]["links"] == [[question.id, "Odpovídá na", "Odpověď"]]


def test_legacy_record_and_skipped_item():
    state = IntentState()
    item = state.add_open("Test", Kind.STEP)
    state.skip(item.id)
    frame, = mapa.map_frames(state, [{}, {"items_after": [{}]}], ui.KINDS)
    assert frame["label"] == "Poslední stav"
    assert frame["nodes"][0]["status"] == "preskoceno"


def test_duplicate_ids_cannot_merge_unrelated_items():
    state = IntentState()
    first = state.add_confirmed("První")
    state.add_confirmed("Druhý").id = first.id
    with pytest.raises(ValueError, match="jedinečné"):
        mapa.nodes(state, ui.KINDS)


def _file(mode):
    record = pilot(mode, "nevim")
    model = ui.MODELS[mode](model=record["model"])
    raw = ui.export_record(mode, model, record["state"], record["turns"], participant="P99")
    return ("test.json", raw.encode(), "application/json")


def test_map_source_switches_without_mutation_or_model(monkeypatch):
    def fail(*args):
        pytest.fail("Mapa nesmí volat model.")

    for model in ui.MODELS.values():
        monkeypatch.setattr(model, "__call__", fail)
    page = AppTest.from_string("from app import map_page; map_page()")
    session = page.session_state
    record = pilot("C", "staci")
    session.mode, session.intent, session.turns = "C", record["state"], record["turns"]
    before = session.intent.model_dump_json(), repr(session.turns)
    page.run()
    assert page.selectbox[0].value == "Aktuální rozhovor"
    page.selectbox[0].select("Ukázka · Změna názoru").run()
    assert "TypeScript" in page.get("bidi_component")[0].proto.json
    page.selectbox[0].select("Vlastní JSON").run()
    for bad in [_file("B"), ("test.json", b"[]", "application/json")]:
        page.file_uploader[0].set_value(bad).run()
        assert page.error and not page.get("bidi_component")
    page.file_uploader[0].set_value(_file("C")).run()
    assert not page.error and not page.exception
    data = json.loads(page.get("bidi_component")[0].proto.json)
    assert len(data["frames"]) == 4 and "P99" not in str(data) and "calls" not in str(data)
    assert (session.intent.model_dump_json(), repr(session.turns)) == before
