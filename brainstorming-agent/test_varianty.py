"""Odbočení musí izolovat stav, historii i telemetrii. Testy používají stejný offline model jako test_app."""
import io
import json
from zipfile import ZipFile

import pytest
import streamlit as st

import app as ui
import varianty
from guards import ActionKind, ProposedAction
from loop import ModelTurn
from state import Depth, Status
from test_app import app, scripted_model, send_offer, serial_reruns


def summary(scripted_model):
    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "ok"))


def test_demo_fork_and_confirmed_reset(app, scripted_model):
    app.button(key="demo_fork").click().run()
    s = app.session_state
    assert not app.exception and not app.error and s.path_id == 1
    assert app.button_group(key="path_choice").value == "Varianta 1"
    assert s.restored_from["synthetic"] and len(s.turns) == 1
    assert len(s.other_paths[0]["turns"]) > 1 and not scripted_model[1]
    app.button(key="new").click().run()
    app.button(key="reset_all").click().run()
    assert not app.exception and s.path_id == 0 and not s.other_paths
    assert not s.turns and not s.intent.messages and not s.model.calls and not s.restored_from
    app.radio(key="mode_choice").set_value(ui.MODES["B"]).run()
    assert not app.exception and not any(b.key == "demo_fork" for b in app.button)


def test_fork_finished_compare_and_resume_both_paths(app, scripted_model):
    send_offer(app, scripted_model)
    s = app.session_state
    first = s.intent.model_dump(exclude={"log"})
    app.button(key="confirm_b2").click().run()
    app.radio(key="depth_choice").set_value("stručně").run()
    summary(scripted_model)
    app.chat_input[0].set_value("Původní volba").run()
    app.button(key="stop").click().run()
    original = s.intent.model_dump_json()
    assert len(s.turns) == 3 and not any(b.key == "chat_fork_3" for b in app.button)
    app.button(key="chat_fork_1").click().run()
    assert not app.exception and not app.error
    assert s.path_id == 1 and s.intent.model_dump(exclude={"log"}) == first
    assert len(s.turns) == len(s.model.calls) == 1 and len(scripted_model[1]) == 2
    assert s.intent.depth == Depth.NORMAL and app.radio(key="depth_choice_path_1").value == "normálně"
    assert not app.chat_input[0].disabled and s.last_action is None
    app.button(key="confirm_b3").click().run()
    summary(scripted_model)
    app.chat_input[0].set_value("Jiná cesta").run()
    seen, message, _ = scripted_model[1][-1]
    assert message == "Jiná cesta" and "Původní volba" not in seen.model_dump_json()
    assert seen.get("b3").status == Status.CONFIRMED and len(s.model.calls) == 2
    alternative = s.intent.model_dump_json()
    app.button(key="compare_paths").click().run()
    assert not app.exception and {"Původní volba", "Jiná cesta"} <= {t.value for t in app.text}
    app.button_group(key="path_choice").set_value("Originál").run()
    assert not app.exception and s.path_id == 0
    assert s.intent.model_dump_json() == original and app.chat_input[0].disabled
    app.button(key="new").click().run()
    assert s.other_paths and app.button(key="reset_all")
    app.button(key="keep_paths").click().run()
    app.button_group(key="path_choice").set_value("Varianta 1").run()
    assert s.intent.model_dump_json() == alternative and not app.chat_input[0].disabled
    assert len(scripted_model[1]) == 3 and not app.exception


def test_nested_fork_preserves_undo_and_edit_values(app, scripted_model):
    send_offer(app, scripted_model)
    app.text_area(key="edit_b2").set_value("Jen pro prváky")
    app.button(key="save_b2").click().run()
    app.button_group(key="evolution_point").set_value("Tah 1").run()
    app.button(key="evo_fork_1").click().run()
    assert not app.exception
    assert app.text_area(key="edit_b2_path_1").value == "Hlídání termínů"
    app.text_area(key="edit_b2_path_1").set_value("Jiný text")
    app.button(key="save_b2_path_1").click().run()
    assert app.session_state.intent.get("b2").text == "Jiný text"
    app.button(key="chat_fork_1").click().run()
    assert app.button_group(key="path_choice").value == "Varianta 2"
    assert app.session_state.routes[2] == {"parent": 1, "after_turn": 1}
    app.button_group(key="path_choice").set_value("Originál").run()
    assert app.text_area(key="edit_b2").value == "Jen pro prváky"
    app.button(key="undo").click().run()
    assert app.session_state.intent.get("b2").status == Status.PROPOSED
    assert len(scripted_model[1]) == 1 and not app.exception


def test_export_and_reimport_checkpoint_and_archive(app, scripted_model, monkeypatch):
    send_offer(app, scripted_model)
    app.button(key="chat_fork_1").click().run()
    app.button(key="confirm_b3").click().run()
    s = app.session_state
    with monkeypatch.context() as patch:
        patch.setattr(st, "session_state", s)
        raw = ui.paths_archive()
    with ZipFile(io.BytesIO(raw)) as archive:
        assert archive.namelist() == ["original.json", "varianta-1.json"]
        assert json.loads(archive.read("varianta-1.json"))["branch"] == {"id": 1, "parent": 0, "after_turn": 1}
        assert ui.load_record(archive.read("original.json"))["state"].get("b3").status == Status.PROPOSED
        restored = ui.load_record(archive.read("varianta-1.json"))
    assert restored["state"].get("b3").status == Status.CONFIRMED
    state, turns, calls = varianty.fork(restored["state"], restored["turns"], restored["calls"], 1)
    assert state.get("b3").status == Status.PROPOSED and len(turns) == len(calls) == 1


def test_invalid_or_missing_checkpoint_does_not_replace_state(app, scripted_model):
    send_offer(app, scripted_model)
    s = app.session_state
    before = s.intent.model_dump_json()
    s.turns[0]["checkpoint"]["flow"]["next_id"] = 1
    app.button(key="chat_fork_1").click().run()
    assert s.path_id == 0 and not s.other_paths and s.intent.model_dump_json() == before and app.error
    del s.turns[0]["checkpoint"]
    app.run()
    assert not any(b.key == "chat_fork_1" for b in app.button)
    with pytest.raises(ValueError):
        varianty.fork(s.intent, s.turns, s.model.calls, 1)


def test_fork_keeps_only_failed_calls_before_selected_turn(app, scripted_model):
    scripted_model[0].append((RuntimeError("první pokus"), "chyba"))
    app.chat_input[0].set_value("Nepovedlo se").run()
    send_offer(app, scripted_model)
    scripted_model[0].append((RuntimeError("pozdější pokus"), "chyba"))
    app.chat_input[0].set_value("Další pokus").run()
    app.button(key="chat_fork_1").click().run()
    s = app.session_state
    assert not app.exception and not s.failed_message and not app.error
    assert [call["status"] for call in s.model.calls] == ["chyba", "ok"]
    assert len(s.other_paths[0]["model"].calls) == 3
    assert s.other_paths[0]["failed_message"] == "Další pokus"
