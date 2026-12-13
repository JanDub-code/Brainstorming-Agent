"""Automatická prezentace a společná sazba obrazovky a PDF."""
import json
from xml.etree import ElementTree

import pytest
from streamlit.testing.v1 import AppTest

import app as ui
import kniha
import pribeh
from porovnani_rezimu import pilot
from state import IntentState, Kind
from test_app import app, scripted_model, send_offer, serial_reruns
from test_strom import archive


def story(record):
    return pribeh.chapters(record["mode"], record["state"], record["turns"])


def test_confirmed_and_proposed_stay_separate():
    chapters = story(pilot("C", "nevim"))
    groups = {c["title"]: c["rows"] for c in chapters}
    assert "termínů" in str(groups["Výsledný záměr"])
    assert "kvíz" not in str(groups["Výsledný záměr"])
    assert "kvíz" in str(groups["Čeká na potvrzení"])
    assert "Nevím" in str(groups["Slovy uživatele"])
    assert "zadávat termíny" in str(groups["Co dál"])
    assert not any("/staci" in str(c) for c in chapters)


def test_stop_before_first_idea(app):
    app.chat_input[0].set_value(" /STACI ").run()
    s = app.session_state
    chapters = pribeh.chapters("C", s.intent, s.turns)
    assert "Ukončeno bez zadání." in str(chapters) and "/STACI" not in str(chapters)


def test_replacement_and_no_invented_steps():
    chapters = story(pilot("C", "zmena_nazoru"))
    groups = {c["title"]: c["rows"] for c in chapters}
    assert "Python" in str(groups["Co se změnilo"]) and "Python" not in str(groups["Výsledný záměr"])
    assert "TypeScript" in str(groups["Výsledný záměr"])
    assert "Dohodnutý krok" not in str(groups["Co dál"])
    with pytest.raises(ValueError):
        pribeh.chapters("C", IntentState(), [])


def test_rejected_manual_edits_and_branch_summary():
    sample = pilot("C", "nevim")
    state = sample["state"]
    state.finished = False
    state.edit("b4", "Nová verze kvízů")
    state.reject("b5")
    state.add_confirmed("Oslovit školu", Kind.STEP)
    chapters = story(sample)
    assert "Před úpravou" in str(chapters) and "Odmítnuto" in str(chapters)
    assert ("Dohodnutý krok", "Oslovit školu") in chapters[-1]["rows"]
    alt = IntentState()
    alt.add_confirmed("Jiný projekt")
    branches = pribeh.branch_summary({0: state, 1: alt}, {0: {}, 1: {"parent": 0, "after_turn": 1}},
                                       {0: "Základ", 1: "Odbočka"}, 1, 0)
    assert "Jiný projekt" in str(branches[1]) and "vítěz" in str(branches[1])
    assert "Jiný projekt" not in str(branches[0])


def test_long_text_and_markup_in_svg_and_pdf():
    content = 'Žluťoučký kůň <script>alert("pokus")</script> & ' + "č"*1100 + " poslední věta"
    frames, raw = kniha.publish([dict(title="Vstup", rows=[("Zpráva", content)], icon="start")], "Česká ukázka")
    assert len(frames) >= 3 and "poslední věta" in frames[-1]["description"]
    assert raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF")
    for frame in frames:
        doc = ElementTree.fromstring(frame["svg"])
        assert not doc.findall(".//{*}script")
    assert "Žluťoučký kůň" in frames[0]["svg"]


def test_live_story_no_model_and_read_only(app, scripted_model):
    send_offer(app, scripted_model)
    s = app.session_state
    app.button(key="chat_fork_1").click().run()
    before = s.intent.model_dump_json(), repr(s.turns)
    at = AppTest.from_string("from app import story_page; story_page()")
    for key in ("intent", "mode", "path_id", "path_names", "winner", "other_paths", "routes", "turns"):
        at.session_state[key] = s[key]
    at.run()
    assert not at.exception and not at.error
    assert "Alternativní cesty" in str(json.loads(at.get("bidi_component")[0].proto.json))
    at.checkbox(key="story_branches").uncheck().run()
    assert "Alternativní cesty" not in str(json.loads(at.get("bidi_component")[0].proto.json))
    assert before == (s.intent.model_dump_json(), repr(s.turns)) and len(scripted_model[1]) == 1


def test_story_sources_and_tree_selection(app, monkeypatch):
    app.button(key="demo_fork").click().run()
    raw = archive(app, monkeypatch)
    at = AppTest.from_string("from app import story_page; story_page()").run()
    assert at.download_button(key="story_pdf")
    at.selectbox(key="story_source").select("Vlastní JSON nebo ZIP").run()
    for data in (b"bad zip", raw):
        at.file_uploader[0].set_value(("cesty.zip", data, "application/zip")).run()
        if data != raw:
            assert at.error and not at.get("bidi_component")
    assert not at.exception and not at.error and at.selectbox[1].value == 1
    at.selectbox[1].select(0).run()
    assert "TypeScript" in at.get("bidi_component")[0].proto.json
    sample = pilot("B", "nevim")
    raw = ui.export_record("B", ui.MODELS["B"](model=sample["model"]), sample["state"], sample["turns"],
                           participant="P99").encode()
    at.file_uploader[0].set_value(("chat.json", raw, "application/json")).run()
    assert not at.exception and not at.error
    payload = json.loads(at.get("bidi_component")[0].proto.json)
    assert "P99" not in str(payload)
    assert payload["slides"][-1]["title"] == "Závěrečný přehled"
