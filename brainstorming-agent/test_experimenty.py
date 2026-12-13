"""Laboratoř má projít skutečnými pravidly a nesmí odesílat žádný požadavek."""
import json

import pytest
from streamlit.testing.v1 import AppTest

import codex_adapter
import experimenty
from state import IntentState


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("Laboratoř nesmí spouštět CLI.")
    monkeypatch.setattr(codex_adapter, "_run_cli", fail)


@pytest.mark.parametrize("case", experimenty.CASES)
def test_offline_case_and_repeatability(case):
    result = experimenty.run(case)
    assert result["passed"] and len(result["checks"]) == 2
    assert result == experimenty.run(case)
    assert len(result["turns"]) == result["state"].turn
    if case == "vypadek":
        assert result["turns"][1]["calls"][0]["status"] == "timeout"
        assert not result["state"].finished


def test_failed_condition_is_visible(monkeypatch):
    original = experimenty.inputs("vyhrada")
    monkeypatch.setattr(experimenty, "inputs", lambda _: [original[0], ("Ano, souhlasím.", original[1][1])])
    run = experimenty.run("vyhrada")
    assert not run["passed"] and not any(ok for _, ok in run["checks"])


def test_full_suite_does_not_change_live_chat():
    app = AppTest.from_string("from app import lab_page; lab_page()")
    app.session_state.intent = IntentState()
    app.session_state.intent.add_confirmed("Soukromý bod")
    before = app.session_state.intent.model_dump_json()
    app.run()
    app.button(key="lab_all").click().run()
    assert not app.exception and not app.error
    assert len(app.session_state.lab_results) == 6 and len(app.success) == 2
    app.button(key="lab_vypadek").click().run()
    data = json.loads(app.get("bidi_component")[0].proto.json)
    assert data["start"] == 1 and data["frames"][1]["review"]["attempts"][0]["issue"]
    assert data["frames"][-1]["usage"]["count"] == 0
    assert "Soukromý bod" not in str(data) and before == app.session_state.intent.model_dump_json()
