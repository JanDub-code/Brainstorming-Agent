"""Živé studio musí zobrazovat skutečné záznamy, včetně chybějících dat a ručních změn."""
import json

import pytest
from streamlit.testing.v1 import AppTest

import app as ui
import studio
from porovnani_rezimu import pilot
from state import IntentState, Kind
from test_app import app, scripted_model, send_offer, serial_reruns


def test_replacement_and_timing_use_only_completed_model_turns():
    sample = pilot("C", "zmena_nazoru")
    turns = sample["turns"]
    turns[0]["calls"][0]["elapsed_seconds"] = 2
    turns[1]["calls"][0]["elapsed_seconds"] = 4
    first, second, stop = studio.frames(sample["state"], turns, ui.KINDS)
    assert first["state"]["coverage"] == 40
    assert first["state"]["replacements"] == 0
    assert second["state"]["replacements"] == 1
    assert "TypeScript" not in str(first) and "TypeScript" in str(second)
    assert first["usage"]["average"] == 2
    assert stop["usage"] == second["usage"] == {"count": 2, "failed": 0, "average": 3, "interventions": 0}
    assert not stop["review"]["attempts"] and stop["action"] == "Závěrečný přehled"


def test_repair_demo_uses_real_rules_without_counting_a_model_call():
    state, turns = studio.control_demo()
    frame, = studio.frames(state, turns, ui.KINDS, simulated=True)
    review = frame["review"]
    assert [a["verdict"] for a in review["attempts"]] == ["Vráceno k opravě", "Schváleno"]
    assert "10 000" in review["violations"][0]
    assert frame["usage"] == {"count": 0, "failed": 0, "average": None, "interventions": 1}
    assert frame["state"]["coverage"] == 20
    assert frame["state"]["nodes"][1]["status"] == "navrh"
    state.confirm("b2")
    first, panel = studio.frames(state, turns, ui.KINDS, simulated=True)
    assert panel["state"]["coverage"] == 40 and panel["review"] is None
    assert first == frame and panel["usage"] == frame["usage"]


def test_answer_is_not_a_change_of_mind_and_skipped_is_not_open():
    state = IntentState()
    question = state.add_open("Pro koho?", Kind.DIRECTION)
    state.add_confirmed("Studenti", Kind.DIRECTION, replaces=question.id)
    state.skip(state.add_open("Kdy?").id)
    state.add_open("Co dál?")
    snapshot = studio.snapshot(state, ui.KINDS)
    assert snapshot["replacements"] == 0 and snapshot["open"] == 1


def test_trace_distinguishes_failure_missing_data_and_forced_outcome():
    sample = pilot("C", "zmena_nazoru")
    turn = sample["turns"][0]
    del turn["items_after"]
    turn["calls"] = [{"status": "timeout", "elapsed_seconds": "nan"}]
    frame = studio.frames(sample["state"], sample["turns"], ui.KINDS)[0]
    assert frame["state"] is None and frame["note"]
    assert frame["usage"]["failed"] == 1 and frame["usage"]["average"] is None
    assert frame["review"]["attempts"][0]["proposal"] == "Volání selhalo"
    turn["calls"] = [{"status": "ok", "elapsed_seconds": 1}]
    assert studio.trace(turn)["attempts"][0]["proposal"] == "Návrh není v záznamu"
    turn["calls"][0]["response"] = {"action": {"kind": "konec"}}
    turn["result"].verdict = studio.Verdict.FORCED
    review = studio.trace(turn)
    assert review["intervention"] and review["final"] == "Krok nahrazen"
    assert review["attempts"][0]["proposal"] == "Konec"


def test_live_trace_dialog_is_read_only(app, scripted_model):
    send_offer(app, scripted_model)
    s = app.session_state
    before = s.intent.model_dump_json()
    app.button(key="inspect_1").click().run()
    assert not app.exception and not app.error
    data = json.loads(app.get("bidi_component")[0].proto.json)
    assert data["start"] == 0 and data["view"] == "trace"
    assert data["frames"][0]["state"]["open"] == 1
    assert s.intent.model_dump_json() == before and len(scripted_model[1]) == 1


def test_studio_sources_and_export_privacy(monkeypatch):
    def fail(*args):
        pytest.fail("Nesmí volat model.")

    monkeypatch.setattr(ui.CodexModel, "__call__", fail)
    page = AppTest.from_string("from app import studio_page; studio_page()").run()
    assert page.selectbox[0].value == "Ukázka · Změna názoru"
    page.selectbox[0].select(ui.CONTROL_DEMO).run()
    demo = json.loads(page.get("bidi_component")[0].proto.json)
    assert demo["frames"][0]["review"]["attempts"][0]["verdict"] == "Vráceno k opravě"
    page.selectbox[0].select("Vlastní JSON").run()
    for mode in ("B", "C"):
        record = pilot(mode, "nevim")
        raw = ui.export_record(mode, ui.MODELS[mode](model=record["model"]),
                               record["state"], record["turns"], participant="P99")
        page.file_uploader[0].set_value(("ukazka.json", raw.encode(), "application/json")).run()
        assert not page.exception
        if mode == "B":
            assert page.error and not page.get("bidi_component")
        else:
            assert not page.error
            data = page.get("bidi_component")[0].proto.json
            assert len(json.loads(data)["frames"]) == 4
            assert all(key not in data for key in ("P99", "usage_metadata", "returncode", "diagnostic_items"))
            assert set(ui.STUDIO_FILES) <= json.loads(raw)["source_sha256"].keys()
