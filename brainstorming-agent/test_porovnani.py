"""Porovnání při obhajobě musí fungovat i bez sítě a přihlášení k modelu."""
import json

import pytest
from streamlit.testing.v1 import AppTest

import app as ui
from porovnani_rezimu import SCENARIOS, compare, pilot


@pytest.mark.parametrize("scenario", SCENARIOS.values())
def test_pilots_have_identical_inputs_and_model_but_different_final_calls(scenario):
    b, c = pilot("B", scenario), pilot("C", scenario)
    pairs = compare(b, c)
    assert b["model"] == c["model"]
    assert len(pairs) == len(b["turns"]) == len(c["turns"])
    for pair in pairs:
        assert pair["b"]["user"] == pair["c"]["user"]
        assert "counts" not in pair["b"] and "counts" in pair["c"]
    end = pairs[-1]
    assert end["title"] == "Závěrečný přehled"
    assert end["b"]["calls"] == 1 and end["c"]["calls"] == 0
    assert "ze stavu" in end["c"]["action"]


def test_replacement_is_visible_with_both_answers_and_no_future_changes():
    b, c = pilot("B", "zmena_nazoru"), pilot("C", "zmena_nazoru")
    first, second, _ = compare(b, c)
    assert "TypeScript" not in str(first)
    assert "TypeScript" in second["b"]["answer"]
    assert len(second["c"]["options"]) == 3
    assert any(label == "Nahrazeno" and "Python" in text for _, label, text in second["c"]["changes"])
    assert any(label == "Potvrzeno citací" and "TypeScript" in text for _, label, text in second["c"]["changes"])


def test_different_lengths_align_only_the_final_summaries_and_keep_panel_edits_separate():
    b, c = pilot("B", "nevim"), pilot("C", "staci")
    pairs = compare(b, c)
    assert pairs[0]["b"]["user"] != pairs[0]["c"]["user"]
    assert pairs[-2]["c"] is None and pairs[-2]["b"]["title"] == "Tah 3"
    assert pairs[-1]["b"]["user"] == pairs[-1]["c"]["user"] == "/staci"
    # Ještě otevřená relace s úpravou v panelu po poslední odpovědi.
    c["turns"].pop()
    c["state"].messages = c["state"].messages[:-2]
    c["state"].finished = False
    c["state"].add_confirmed("Setkání v pátek")
    pairs = compare(b, c)
    assert pairs[-2]["c"] is None and pairs[-2]["b"]["user"] == "/staci"
    assert pairs[-1]["b"] is None and "Setkání v pátek" in pairs[-1]["c"]["answer"]
    assert "calls" not in pairs[-1]["c"]


def _file(mode, scenario):
    data = pilot(mode, scenario)
    model = ui.MODELS[mode](model=data["model"])
    model.calls = [call for turn in data["turns"] for call in turn["calls"]]
    raw = ui.export_record(mode, model, data["state"], data["turns"]).encode()
    return (mode + ".json", raw, "application/json")


def test_comparison_page_reads_only_valid_pair_and_never_calls_models(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("Porovnání nesmí volat model.")

    for model in ui.MODELS.values():
        monkeypatch.setattr(model, "__call__", fail)
    page = AppTest.from_string("from app import comparison_page; comparison_page()").run()
    assert len(page.get("bidi_component")) == 1
    page.button_group(key="comparison_scenario").set_value("Vlastní JSON").run()
    assert not page.get("bidi_component")
    c = _file("C", "staci")
    page.file_uploader(key="compare_file_B").set_value(c).run()
    assert "Sem patří záznam B" in page.error[0].value
    page.file_uploader(key="compare_file_B").set_value(_file("B", "nevim")).run()
    page.file_uploader(key="compare_file_C").set_value(("bad.json", b"[]", "application/json")).run()
    assert not page.get("bidi_component") and "Neplatný" in page.error[0].value
    page.file_uploader(key="compare_file_C").set_value(c).run()
    assert not page.exception and not page.error
    result = json.loads(page.get("bidi_component")[0].proto.json)
    assert result["mode"] == "BC" and len(result["frames"]) == 4
    assert result["frames"][2]["c"] is None
    page.file_uploader(key="compare_file_C").clear().run()
    assert not page.get("bidi_component")
