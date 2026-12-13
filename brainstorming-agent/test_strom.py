"""Obnova celého stromu, včetně starších archivů a izolace větví."""
import io
import json
from zipfile import ZipFile

import pytest
import streamlit as st

import app as ui
import strom
from state import Status
from test_app import app, scripted_model, send_offer, serial_reruns, upload
from test_varianty import summary


def archive(app, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(st, "session_state", app.session_state)
        return ui.paths_archive()


def replace(raw, modify):
    buf = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as old, ZipFile(buf, "w") as new:
        for i, name in enumerate(old.namelist()):
            record = json.loads(old.read(name))
            modify(i, record)
            new.writestr(name, json.dumps(record))
    return buf.getvalue()


def test_restore_named_nested_tree_resume_and_compare_siblings(app, scripted_model, monkeypatch):
    send_offer(app, scripted_model)
    app.button(key="chat_fork_1").click().run()
    app.toggle(key="show_tree").set_value(True).run()
    app.text_input(key="tree_name_path_1").set_value("Kartičky & kvíz").run()
    app.button(key="tree_win").click().run()
    app.button(key="confirm_b3").click().run()
    app.button(key="chat_fork_1").click().run()
    app.button_group(key="path_choice").set_value("Originál").run()
    app.button(key="chat_fork_1").click().run()
    summary(scripted_model)
    app.chat_input[0].set_value("Zkusíme plánování").run()
    assert not app.exception
    raw = archive(app, monkeypatch)
    app.button(key="new").click().run()
    app.button(key="reset_all").click().run()
    app.file_uploader(key="import_file").set_value(("strom.zip", raw, "application/zip")).run()
    app.button(key="import").click().run()
    assert not app.exception and not app.error
    s = app.session_state
    assert s.path_id == 3 and s.winner == 1 and s.path_names[1] == "Kartičky & kvíz"
    assert s.routes[2] == {"parent": 1, "after_turn": 1} and len(s.other_paths) == 3
    assert len(scripted_model[1]) == 2 and s.show_tree
    app.button(key="compare_paths").click().run()
    app.selectbox[0].select(1).run()
    assert not app.exception and "Zkusíme plánování" in [item.value for item in app.text]
    app.button_group(key="path_choice").set_value("1 · Kartičky & kvíz").run()
    assert s.intent.get("b3").status == Status.CONFIRMED
    app.button(key="undo").click().run()
    assert s.intent.get("b3").status == Status.PROPOSED
    summary(scripted_model)
    app.chat_input[0].set_value("Jiný směr").run()
    assert not app.exception and "Zkusíme plánování" not in s.intent.model_dump_json()
    assert "Zkusíme plánování" in s.other_paths[3]["intent"].model_dump_json()
    app.button(key="chat_fork_2").click().run()
    assert s.path_id == 4 and len(s.turns) == 2
    assert not app.exception and not app.error


def test_bad_archive_does_not_change_session_and_legacy_zip_loads(app, monkeypatch):
    app.button(key="demo_fork").click().run()
    raw = archive(app, monkeypatch)
    app.button(key="new").click().run()
    app.button(key="reset_all").click().run()
    s = app.session_state
    state = s.intent.model_dump_json()
    for data in [
        b"broken zip",
        replace(raw, lambda i, d: i and d["branch"].update(parent=1)),
        replace(raw, lambda i, d: i and d["turns"][0]["checkpoint"].update(sha256="wrong")),
        replace(raw, lambda i, d: not i and d["tree"].update(active=15)),
        replace(raw, lambda i, d: i and d["state"]["messages"][0].update(content="Jiný rozhovor")),
    ]:
        with monkeypatch.context() as patch:
            patch.setattr(st, "session_state", s)
            ui.import_record(upload(data, "strom.zip"))
        assert s.action_error and not s.other_paths and s.intent.model_dump_json() == state
    old = replace(raw, lambda i, d: (d.pop("tree", None), d.pop("resume")))
    paths, routes, meta = strom.unpack(old, ui.load_record)
    assert meta.active == 0 and meta.winner is None and len(paths) == len(routes) == 2
    assert paths[0]["state"].finished and not paths[1]["state"].finished


def test_common_turn_when_forking_before_parents_split():
    routes = {0: {}, 1: {"parent": 0, "after_turn": 3}, 2: {"parent": 1, "after_turn": 1},
              3: {"parent": 0, "after_turn": 4}, 4: {"parent": 1, "after_turn": 6}}
    assert strom.common_turn(routes, 2, 3) == 1
    assert strom.common_turn(routes, 3, 4) == 3
    assert strom.common_turn(routes, 1, 4) == 6
