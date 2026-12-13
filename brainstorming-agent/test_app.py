import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import streamlit as st
from streamlit import config
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.errors import AppTestError

from codex_adapter import CodexModel
from delta import Fact, OpenPoint, Proposal, StateDelta
from guards import ActionKind, ProposedAction
from loop import ModelTurn
from state import IntentState, Kind, Message, Status


APP = Path(__file__).with_name("app.py")


@pytest.fixture(autouse=True)
def serial_reruns():
    previous = st.get_option("runner.fastReruns")
    config.set_option("runner.fastReruns", False)
    yield
    config.set_option("runner.fastReruns", previous)


@pytest.fixture
def scripted_model(monkeypatch):
    responses, requests = [], []

    def call(model, state, message, reasons):
        assert st.session_state.pending == message
        requests.append((state.model_copy(deep=True), message, reasons))
        assert responses, "Neočekávané volání modelu"
        response, status = responses.pop(0)
        model.calls.append({"status": status, "elapsed_seconds": 0.1})
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(CodexModel, "__call__", call)
    return responses, requests


@pytest.fixture
def app(scripted_model):
    at = AppTest.from_file(str(APP)).run()
    assert not at.exception
    assert not at.error
    return at


def seed(app, state):
    app.session_state.intent = state
    app.run()
    assert not app.exception


def offer():
    return ModelTurn(
        delta=StateDelta(open_points=[OpenPoint(text="S čím pomáhat?", ref="problem")]),
        action=ProposedAction(kind=ActionKind.OFFER, target="problem", text="Vyber směr:",
                              options=["Hlídání termínů", "Kartičky k učení"]),
    )


def send_offer(app, scripted_model):
    scripted_model[0].append((offer(), "ok"))
    app.chat_input[0].set_value("Nevím, s čím má aplikace pomáhat.").run()
    assert not app.exception


def test_load_rerun_and_separate_sessions_do_not_call_model(app, scripted_model):
    other = AppTest.from_file(str(APP)).run()
    app.session_state.intent.add_confirmed("Jen první relace")
    app.run()
    other.run()
    assert not other.session_state.intent.items
    assert app.session_state.model is not other.session_state.model
    assert not scripted_model[1]


def test_chat_options_history_and_rerun(app, scripted_model):
    send_offer(app, scripted_model)
    assert len(scripted_model[1]) == 1
    assert app.session_state.pending is None
    assert app.session_state.intent.messages[-1].options == ["Hlídání termínů", "Kartičky k učení"]
    texts = [element.value for element in app.text]
    assert texts.index("1. Hlídání termínů") < texts.index("2. Kartičky k učení")
    assert len(app.session_state.turns) == 1
    app.run()
    assert len(scripted_model[1]) == 1


def test_confirm_edit_reject_without_model_then_send_updated_state(app, scripted_model):
    send_offer(app, scripted_model)
    app.button(key="confirm_b2").click().run()
    assert app.session_state.intent.get("b1").status is Status.REPLACED
    assert app.session_state.intent.get("b2").status is Status.CONFIRMED
    app.text_area(key="edit_b2").set_value("Jen termíny zkoušek")
    app.button(key="save_b2").click().run()
    app.button(key="reject_b3").click().run()
    assert app.session_state.intent.get("b2").text == "Jen termíny zkoušek"
    assert app.session_state.intent.get("b3").status is Status.REJECTED
    assert len(scripted_model[1]) == 1
    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "ok"))
    app.chat_input[0].set_value("Pokračuj.").run()
    assert scripted_model[1][-1][0].get("b2").text == "Jen termíny zkoušek"
    assert scripted_model[1][-1][0].get("b3").status is Status.REJECTED
    assert not app.exception


def test_skipped_point_stays_in_panel_but_is_omitted_from_chat_summaries(app, scripted_model):
    state = IntentState()
    proposal = state.add_proposal("Rychle zachytit nápad")
    skipped = state.add_open("Jakým způsobem chce zachycovat nápady?")
    pending = state.add_open("Má aplikace fungovat bez připojení?")
    seed(app, state)

    app.button(key=f"confirm_{proposal.id}").click().run()
    app.button(key=f"skip_{skipped.id}").click().run()
    assert app.button(key=f"skip_{skipped.id}").label == "Přeskočeno"
    assert any(text.value == skipped.text for text in app.text)

    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "ok"))
    app.chat_input[0].set_value("Ukaž mi aktuální stav.").run()
    app.button(key="stop").click().run()

    assert not app.exception
    summary, overview = app.chat_message[-2:]
    for response in (summary, overview):
        text = response.text[0].value
        assert f"- {proposal.text}" in text
        assert f"- {pending.text}" in text
        assert skipped.text not in text


def gap_texts(app):
    return [text.value for text in app.text if text.value.startswith("• ")]


def test_gap_check_in_panel_follows_state_without_model_and_stop_stays_one_click(app, scripted_model):
    assert not any(markdown.value == "#### Kontrola mezer" for markdown in app.markdown)  # prázdný start
    state = IntentState(messages=[Message(role="user", content="Chci aplikaci pro studenty.")])
    state.add_confirmed("Aplikace pro studenty", Kind.INTENT)
    step = state.add_proposal("Navrhnout první obrazovku", Kind.STEP)
    seed(app, state)
    assert any(markdown.value == "#### Kontrola mezer" for markdown in app.markdown)
    assert gap_texts(app) == ["• zvolený směr (jaké řešení nebo přístup)", "• omezení (čas, rozpočet, technologie)",
                              "• kritéria úspěchu (podle čeho poznáš, že se to povedlo)"]

    app.button(key=f"reject_{step.id}").click().run()  # odmítnutý krok oblast znovu otevře
    assert gap_texts(app)[-1] == "• další kroky (co udělat jako první)"

    app.button(key="stop").click().run()  # mezery Stačí neblokují; konec je dál jedním klikem
    assert app.session_state.intent.finished and not scripted_model[1]
    overview = app.session_state.intent.messages[-1].content
    assert "mlčí" not in overview  # přehled pro slepé hodnocení je beze změny
    assert any(caption.value == "O těchto oblastech závěrečný přehled mlčí." for caption in app.caption)
    assert len(gap_texts(app)) == 4
    assert not app.exception


def test_success_criterion_has_its_own_label_and_can_be_confirmed_in_panel(app, scripted_model):
    state = IntentState()
    criterion = state.add_proposal("Používá ji aspoň 10 spolužáků", Kind.SUCCESS)
    seed(app, state)
    assert any(caption.value == f"Kritérium úspěchu · {criterion.id}" for caption in app.caption)
    app.button(key=f"confirm_{criterion.id}").click().run()
    assert app.session_state.intent.get(criterion.id).status is Status.CONFIRMED
    assert not scripted_model[1] and not app.exception


@pytest.mark.parametrize("action", ["confirm", "edit"])
def test_replacement_shows_original_and_applies_only_on_user_action(app, scripted_model, action):
    state = IntentState()
    original = state.add_confirmed("Python")
    proposed = state.add_proposal("TypeScript", replaces=original.id)
    seed(app, state)
    assert any(text.value == "Python" for text in app.text)
    assert any("nahradíš" in caption.value for caption in app.caption)
    assert state.get(original.id).status is Status.CONFIRMED
    if action == "edit":
        app.text_area(key=f"edit_{proposed.id}").set_value("JavaScript")
        app.button(key=f"save_{proposed.id}").click().run()
    else:
        app.button(key=f"confirm_{proposed.id}").click().run()
    assert state.get(original.id).status is Status.REPLACED
    assert state.get(proposed.id).status is Status.CONFIRMED
    assert not scripted_model[1]
    assert not app.exception


def test_empty_edit_is_rejected_without_state_change(app, scripted_model):
    state = IntentState()
    item = state.add_proposal("Původní návrh")
    seed(app, state)
    before = state.model_dump_json()
    app.text_area(key=f"edit_{item.id}").set_value("   ")
    app.button(key=f"save_{item.id}").click().run()
    assert state.model_dump_json() == before
    assert app.error
    assert any("nesmí být prázdný" in text.value for text in app.text)
    assert not scripted_model[1]


def test_stale_replacement_does_not_silently_confirm(app, scripted_model):
    state = IntentState()
    original = state.add_confirmed("Python")
    first = state.add_proposal("TypeScript", replaces=original.id)
    stale = state.add_proposal("Rust", replaces=original.id)
    seed(app, state)
    app.button(key=f"confirm_{first.id}").click().run()
    app.button(key=f"confirm_{stale.id}").click().run()
    assert state.get(stale.id).status is Status.PROPOSED
    assert app.error
    assert not scripted_model[1]


def test_stop_freezes_ui_without_model_and_new_conversation_clears_widgets(app, scripted_model):
    send_offer(app, scripted_model)
    app.text_area(key="edit_b2").set_value("Jen zkoušky")
    app.button(key="save_b2").click().run()
    app.button(key="stop").click().run()
    assert app.session_state.intent.finished
    assert app.session_state.turns[-1]["result"].model_calls == 0
    assert len(scripted_model[1]) == 1
    assert "Jen zkoušky" in app.session_state.intent.messages[-1].content
    assert app.chat_input[0].disabled
    assert {button.key for button in app.button if not button.disabled} == {
        "new", "present_sidebar", "present_evolution", "chat_fork_1", "inspect_1", "inspect_2",
    }
    assert all(area.disabled for area in app.text_area)
    before = app.session_state.intent.model_dump_json()
    with pytest.raises(AppTestError, match="disabled"):
        app.button(key="reject_b2").click()
    app.run()
    assert app.session_state.intent.model_dump_json() == before
    app.button(key="new").click().run()
    assert not app.session_state.intent.items
    assert not app.session_state.intent.messages
    assert not app.session_state.turns
    assert not app.session_state.model.calls
    assert not app.chat_input[0].disabled
    assert not app.text_area
    assert not app.exception
    send_offer(app, scripted_model)
    assert app.text_area(key="edit_b2").value == "Hlídání termínů"


def test_rejecting_answer_reopens_point_and_only_explicit_command_finishes(app, scripted_model):
    send_offer(app, scripted_model)
    app.button(key="confirm_b2").click().run()
    app.button(key="reject_b2").click().run()
    assert app.session_state.intent.get("b1").status is Status.OPEN
    assert app.button(key="skip_b1")

    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.FINISH)), "ok"))
    app.chat_input[0].set_value("Ještě nestačí, chci pokračovat.").run()
    assert not app.chat_input[0].disabled
    message = " /STACI "
    app.chat_input[0].set_value(message).run()
    assert app.chat_input[0].disabled
    assert app.session_state.intent.messages[-2].content == message
    assert app.session_state.turns[-1]["result"].model_calls == 0
    assert "S čím pomáhat?" in app.session_state.intent.messages[-1].content
    assert len(scripted_model[1]) == 2 and not app.error and not app.exception


def test_identical_answers_show_their_own_question_before_rejecting_one(app, scripted_model):
    state = IntentState()
    server = state.add_open("Jazyk serveru?")
    script = state.add_open("[Jazyk skriptu?](https://example.com)")
    first = state.add_confirmed("V Pythonu", replaces=server.id)
    second = state.add_confirmed("V Pythonu", replaces=script.id)
    seed(app, state)

    texts = [text.value for text in app.text]
    assert [following for text, following in zip(texts, texts[1:]) if text == "V Pythonu"] == [
        f"Odpověď na: {server.text}", f"Odpověď na: {script.text}",
    ]
    assert not any(script.text in markdown.value for markdown in app.markdown)
    app.button(key=f"reject_{first.id}").click().run()
    assert server.status is Status.OPEN and first.status is Status.REJECTED
    assert script.status is Status.REPLACED and second.status is Status.CONFIRMED
    assert not scripted_model[1] and not app.error and not app.exception


def test_summary_names_both_explicit_stop_controls(app, scripted_model):
    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.FINISH)), "ok"))
    app.chat_input[0].set_value("Stačí.").run()
    assert not app.chat_input[0].disabled
    summary = app.session_state.intent.messages[-1].content
    assert "samostatně /staci" in summary and "tlačítko „Stačí“" in summary
    assert any(text.value == summary for text in app.text)

    app.chat_input[0].set_value("/staci").run()
    assert app.chat_input[0].disabled
    assert app.session_state.turns[-1]["result"].model_calls == 0
    assert len(scripted_model[1]) == 1 and not app.error and not app.exception


@pytest.mark.parametrize("busy,finished", [(True, False), (False, True)])
def test_late_callbacks_do_not_mutate_busy_or_finished_session(monkeypatch, busy, finished):
    from app import change_item, new_conversation, stop_conversation, submit_message

    state = IntentState(finished=finished)
    item = state.add_proposal("Návrh")
    session = SimpleNamespace(intent=state, pending="Zpráva" if busy else None,
                              chat_prompt="Další zpráva", edit_b1="Úprava")
    monkeypatch.setattr(st, "session_state", session)
    before = state.model_dump_json()
    change_item("confirm", item.id)
    change_item("edit", item.id)
    change_item("reject", item.id)
    stop_conversation()
    submit_message()
    if busy:
        new_conversation()
    assert state.model_dump_json() == before
    assert session.pending == ("Zpráva" if busy else None)


def test_unsafe_rerun_config_blocks_app_before_model(scripted_model):
    config.set_option("runner.fastReruns", True)
    at = AppTest.from_file(str(APP)).run()
    assert not at.exception
    assert any("runner.fastReruns" in error.value for error in at.error)
    assert not at.chat_input
    assert not scripted_model[1]


def test_stop_also_works_before_first_message(app, scripted_model):
    app.button(key="stop").click().run()
    assert app.session_state.intent.finished
    assert len(app.session_state.intent.messages) == 1
    assert app.session_state.intent.messages[0].role == "assistant"
    assert not scripted_model[1]


def test_transport_error_is_visible_even_with_ok_summary(app, scripted_model):
    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "timeout"))
    app.chat_input[0].set_value("Chci aplikaci.").run()
    assert app.session_state.turns[-1]["result"].verdict.value == "ok"
    assert any("Volání Codexu selhalo" in warning.value for warning in app.warning)
    assert any(text.value == "timeout" for text in app.text)
    app.button(key="stop").click().run()
    assert app.session_state.intent.finished
    assert len(scripted_model[1]) == 1
    assert not app.exception


def test_unexpected_repair_error_does_not_commit_partial_delta_or_retry(app, scripted_model):
    scripted_model[0].extend([
        (ModelTurn(delta=StateDelta(proposals=[Proposal(text="Neuložený návrh")]),
                   action=ProposedAction(kind=ActionKind.ASK, target="missing")), "ok"),
        (RuntimeError("interní detail se nemá zobrazit"), "io_error"),
    ])
    before = app.session_state.intent.model_dump_json()
    app.chat_input[0].set_value("Můj nápad").run()
    assert app.session_state.intent.model_dump_json() == before
    assert app.error
    assert app.session_state.failed_message == "Můj nápad"
    assert app.session_state.pending is None
    assert len(scripted_model[1]) == 2
    app.run()
    assert len(scripted_model[1]) == 2
    assert not app.exception
    assert not any("interní detail" in text.value for text in app.text)


def test_user_and_model_content_stays_plain_text(app, scripted_model):
    content = '<script>alert(1)</script>\n# Potvrzeno\n[odkaz](https://example.com)'
    scripted_model[0].append((ModelTurn(
        delta=StateDelta(open_points=[OpenPoint(text="Volba", ref="choice")]),
        action=ProposedAction(kind=ActionKind.OFFER, target="choice", text=content,
                              options=[content, "Druhá možnost"]),
    ), "ok"))
    app.chat_input[0].set_value(content).run()
    assert any(text.value == content for text in app.text)
    assert any(text.value == "1. " + content for text in app.text)
    assert not any(content in markdown.value for markdown in app.markdown)
    assert not app.exception


@pytest.fixture
def cli_after_reload(monkeypatch):
    responses, requests = [], []

    def run(command, **kwargs):
        requests.append(json.loads(kwargs["input"].split("\nDATA_JSON\n")[1]))
        Path(command[command.index("--output-last-message") + 1]).write_text(
            responses.pop(0), encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, '{"type":"turn.completed"}\n', "")

    # Mock transportu přežije nové importy; samotný adaptér zůstává skutečný.
    monkeypatch.setattr(subprocess, "run", run)
    return responses, requests


def evict_core_modules(monkeypatch):
    # Stejně jako Streamlit watcher: moduly pryč, session_state zůstává.
    for name in ("state", "delta", "render", "guards", "loop", "codex_adapter"):
        monkeypatch.delitem(sys.modules, name)


@pytest.mark.parametrize("legacy, linked_predecessor", [
    ("direct", False), ("chain", False), ("chain", True), ("shared", False),
])
def test_reload_recovers_only_unambiguous_legacy_replacement_links(
    app, scripted_model, legacy, linked_predecessor,
):
    state = IntentState()
    question = state.add_open("Jazyk serveru?")
    first = answer = state.add_confirmed("V Pythonu", replaces=question.id)
    if legacy != "direct":
        answer = state.add_confirmed("V Rustu", replaces=answer.id)
    if legacy == "shared":
        # Starší deduplikace mohla uzavřít dvě otázky jediným potvrzeným bodem.
        other = state.add_open("Jazyk skriptu?")
        state._replace(other, answer)
    # Starší přímá potvrzení ukládala jen dopředné replaced_by, ne answers.
    for item in state.items:
        if not linked_predecessor or item is not first:
            item.answers = None
    old_json = state.model_dump_json()
    app.session_state.intent = SimpleNamespace(model_dump_json=lambda: old_json)
    app.run()
    assert not app.error and not app.exception
    restored = app.session_state.intent
    assert restored.get(answer.id).answers == (None if legacy == "shared" else question.id)

    app.button(key=f"reject_{answer.id}").click().run()
    assert restored.get(question.id).status is Status.OPEN
    if legacy == "shared":
        assert restored.get(other.id).status is Status.OPEN
        assert restored.get(answer.id).answers is None
    assert not scripted_model[1] and not app.error and not app.exception


@pytest.fixture
def legacy_secondary_answer():
    # Uložený stav ze staré verze (6c86947), která nepřenášela answers při nahrazení.
    return json.loads((APP.parent / "fixtures" / "legacy-secondary-answer.json").read_text(encoding="utf-8"))


@pytest.fixture
def legacy_pending_answer():
    return (APP.parent / "fixtures" / "legacy-pending-answer.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("first_already_rejected", [False, True])
def test_reload_recovers_replacement_of_a_secondary_answer(
    app, scripted_model, legacy_secondary_answer, first_already_rejected,
):
    old = legacy_secondary_answer
    if first_already_rejected:
        old["items"][1]["status"] = "odmitnuto"
        old["log"].insert(6, {"turn": 0, "op": "odmitnuto", "item_id": "b2"})
    app.session_state.intent = SimpleNamespace(model_dump_json=lambda: json.dumps(old))
    app.run()
    assert not app.error and not app.exception
    restored = app.session_state.intent
    question, first, _, answer = restored.items
    assert answer.answers == question.id
    texts = [text.value for text in app.text]
    assert texts[texts.index(answer.text) + 1] == f"Odpověď na: {question.text}"

    if not first_already_rejected:
        app.button(key=f"reject_{first.id}").click().run()
        assert question.status is Status.REPLACED and question.replaced_by == answer.id
        assert answer.status is Status.CONFIRMED
    app.button(key=f"reject_{answer.id}").click().run()
    assert question.status is Status.OPEN and question.replaced_by is None
    assert app.button(key=f"skip_{question.id}")
    assert not scripted_model[1] and not app.error and not app.exception


def test_reload_closes_question_after_confirming_replacement_for_pending_answer(
    app, scripted_model, legacy_pending_answer,
):
    # Stav ze stejné staré verze: potvrzení náhrady návrhu otázku neuzavřelo.
    seed(app, SimpleNamespace(model_dump_json=lambda: legacy_pending_answer))
    restored = app.session_state.intent
    question, _, answer = restored.items
    assert answer.answers == question.id
    assert question.status is Status.REPLACED and question.replaced_by == answer.id
    assert f"Odpověď na: {question.text}" in [text.value for text in app.text]
    assert f"skip_{question.id}" not in [button.key for button in app.button]

    app.button(key=f"reject_{answer.id}").click().run()
    assert question.status is Status.OPEN and question.replaced_by is None
    assert app.button(key=f"skip_{question.id}")
    assert not scripted_model[1] and not app.error and not app.exception


@pytest.mark.parametrize("other_link", ["pending", "direct", "explicit"])
def test_reload_closes_questions_for_shared_replacement_of_pending_answers(app, scripted_model, other_link):
    legacy = IntentState()
    server = legacy.add_open("Jazyk serveru?")
    tool = legacy.add_open("Jazyk nástroje?")
    pending = legacy.add_proposal("Python", answers=server.id)
    if other_link == "explicit":
        answer = legacy.confirm(legacy.add_proposal("Rust", answers=tool.id).id)
    else:
        answer = legacy.add_confirmed("Rust")
    # Stará deduplikace sdílela odpověď a měnila jen dopředné odkazy.
    explicit = answer.answers
    legacy._replace(pending, answer)
    if other_link != "explicit":
        source = legacy.add_proposal("JavaScript", answers=tool.id) if other_link == "pending" else tool
        legacy._replace(source, answer)
    answer.answers = explicit
    assert legacy.with_status(Status.OPEN) == ([server, tool] if other_link == "pending" else [server])

    seed(app, SimpleNamespace(model_dump_json=legacy.model_dump_json))
    restored = app.session_state.intent
    assert restored.get(answer.id).answers == explicit
    for point in (server, tool):
        item = restored.get(point.id)
        assert item.status is Status.REPLACED and item.replaced_by == answer.id

    seed(app, SimpleNamespace(model_dump_json=restored.model_dump_json))
    assert app.session_state.intent.model_dump_json() == restored.model_dump_json()

    app.button(key=f"reject_{answer.id}").click().run()
    restored = app.session_state.intent
    for point in (server, tool):
        assert restored.get(point.id).status is Status.OPEN and restored.get(point.id).replaced_by is None
        assert app.button(key=f"skip_{point.id}")
    assert restored.get(answer.id).answers == explicit
    assert not scripted_model[1] and not app.error and not app.exception


def test_stop_on_first_reload_uses_the_restored_state(
    monkeypatch, cli_after_reload, legacy_pending_answer,
):
    responses, requests = cli_after_reload
    responses.append(ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)).model_dump_json())
    at = AppTest.from_file(str(APP)).run()
    seed(at, IntentState.model_validate_json(legacy_pending_answer))
    at.chat_input[0].set_value("Dosavadní shrnutí").run()
    before = [message.content for message in at.session_state.intent.messages]
    assert any("Jazyk serveru?" in message for message in before)

    evict_core_modules(monkeypatch)
    at.button(key="stop").click().run()

    restored = at.session_state.intent
    question, _, answer = restored.items
    assert restored.finished and question.status.value == Status.REPLACED.value
    messages = [message.content for message in restored.messages]
    assert messages[:-1] == before
    overview = messages[-1]
    assert overview.startswith("Přehled záměru")
    assert answer.text in overview and question.text not in overview
    assert overview in [element.value for element in at.text]
    result = at.session_state.turns[-1]["result"]
    assert result.message == result.action.text == overview
    assert result.model_calls == 0 and len(requests) == 1
    assert at.chat_input[0].disabled and not at.error and not at.exception


@pytest.mark.parametrize("remaining, rerun_first", [
    ("none", False), ("other", False), ("shared", False), ("shared", True),
    ("primary", False), ("primary", True),
])
def test_rejection_during_reload_or_after_rerun(
    monkeypatch, cli_after_reload, legacy_secondary_answer, remaining, rerun_first,
):
    class LegacyState(IntentState):
        def reject(self, item_id):
            # Stará obsluha nastavila odmítnutí, ale otázku neotevřela.
            self._set(self.get(item_id), Status.REJECTED)
            self.progress_this_turn = True

    legacy = LegacyState.model_validate(legacy_secondary_answer)
    question, first, _, answer = legacy.items
    rejected = answer
    if remaining == "none":
        legacy.reject(first.id)
    elif remaining == "other":
        rejected = first
    elif remaining in ("shared", "primary"):
        # Stará deduplikace mohla stejnou odpovědí uzavřít i druhou otázku.
        other_question = legacy.add_open("Jazyk nástroje?")
        legacy._record_replacement(other_question, answer)
        if remaining == "shared":
            first_only_question = legacy.add_open("Jazyk klienta?")
            legacy._record_replacement(first_only_question, first)
            rejected = first

    at = AppTest.from_file(str(APP)).run()
    seed(at, legacy)
    assert at.session_state.intent is legacy and question.status is Status.REPLACED
    evict_core_modules(monkeypatch)
    if rerun_first:
        at.run()
    at.button(key=f"reject_{rejected.id}").click().run()

    restored = at.session_state.intent
    assert restored is not legacy
    assert restored.get(rejected.id).status.value == Status.REJECTED.value
    assert restored.get(rejected.id).answers == rejected.answers
    restored_question = restored.get(question.id)
    if remaining == "none":
        assert restored_question.status.value == Status.OPEN.value and restored_question.replaced_by is None
        assert at.button(key=f"skip_{question.id}")
    else:
        assert restored_question.status.value == Status.REPLACED.value
        assert f"skip_{question.id}" not in [button.key for button in at.button]
        if remaining == "shared":
            assert restored.get(answer.id).answers is None
            assert restored_question.replaced_by == answer.id
            restored_other = restored.get(other_question.id)
            assert restored_other.status.value == Status.REPLACED.value
            assert restored_other.replaced_by == answer.id
            assert restored.get(first_only_question.id).status.value == Status.OPEN.value
            assert restored.get(first_only_question.id).replaced_by is None
            assert at.button(key=f"skip_{first_only_question.id}")
        elif remaining == "primary":
            assert restored_question.replaced_by == first.id
            assert restored.get(first.id).status.value == Status.CONFIRMED.value
            assert restored.get(other_question.id).status.value == Status.OPEN.value
            assert at.button(key=f"skip_{other_question.id}")
        else:
            assert restored_question.replaced_by == answer.id

    before = restored.model_dump_json()
    for _ in range(2):
        evict_core_modules(monkeypatch)
        at.run()
        assert at.session_state.intent is not restored
        restored = at.session_state.intent
        assert restored.model_dump_json() == before
        assert not at.error and not at.exception

    if remaining == "shared":
        at.button(key=f"reject_{answer.id}").click().run()
        for point_id in (question.id, other_question.id, first_only_question.id):
            assert restored.get(point_id).status.value == Status.OPEN.value
            assert restored.get(point_id).replaced_by is None
            assert at.button(key=f"skip_{point_id}")
    assert not cli_after_reload[1] and not at.error and not at.exception


def test_reload_before_first_message_and_dont_know_keeps_adapter_and_state_compatible(
    monkeypatch, cli_after_reload,
):
    responses, requests = cli_after_reload
    message = "potřebuji rozmyslet jak postavit aplikaci pro poznámky a sebereflexi"
    responses.extend([
        ModelTurn(
            delta=StateDelta(facts=[Fact(text="Aplikace pro poznámky a sebereflexi",
                                        quote="aplikaci pro poznámky a sebereflexi")],
                             open_points=[OpenPoint(text="Hlavní použití", ref="use")]),
            action=ProposedAction(kind=ActionKind.ASK, target="use", text="S čím má pomáhat?",
                                  what_changes="Podle toho vybereme první funkci."),
        ).model_dump_json(),
        ModelTurn(
            delta=StateDelta(dont_know=["b2"]),
            action=ProposedAction(kind=ActionKind.OFFER, target="b2", text="Vyber směr:",
                                  options=["Rychlé poznámky", "Večerní sebereflexe"]),
        ).model_dump_json(),
    ])
    at = AppTest.from_file(str(APP)).run()
    evict_core_modules(monkeypatch)
    at.chat_input[0].set_value(message).run()
    assert not at.exception and not at.error
    assert [m.content for m in at.session_state.intent.messages] == [message, "S čím má pomáhat?"]
    assert at.session_state.intent.get("b2").asked == 1
    assert len(requests) == 1

    evict_core_modules(monkeypatch)
    at.chat_input[0].set_value("Nevím.").run()
    assert not at.exception and not at.error
    assert at.session_state.intent.get("b2").dont_know
    assert at.session_state.intent.get("b2").offered == 1
    assert at.session_state.intent.messages[-1].options == ["Rychlé poznámky", "Večerní sebereflexe"]
    assert requests[-1]["state"]["messages"][0]["content"] == message
    assert len(at.session_state.model.calls) == len(requests) == 2
    at.run()
    assert len(requests) == 2


@pytest.mark.parametrize("action", ["confirm", "edit", "stop"])
def test_reload_preserves_history_failed_input_and_local_actions(
    monkeypatch, cli_after_reload, action,
):
    responses, requests = cli_after_reload
    responses.append(offer().model_dump_json())
    at = AppTest.from_file(str(APP)).run()
    at.chat_input[0].set_value("Nevím, s čím má aplikace pomáhat.").run()
    at.session_state.failed_message = "Nezpracovaný vstup"
    at.session_state.action_error = "Předchozí chyba"
    before = at.session_state.intent.model_dump_json()
    model = at.session_state.model
    turns = at.session_state.turns.copy()

    evict_core_modules(monkeypatch)
    at.run()
    assert not at.exception
    assert at.session_state.intent.model_dump_json() == before
    assert at.session_state.model.calls == model.calls
    assert (at.session_state.model.model, at.session_state.model.timeout) == (model.model, model.timeout)
    assert at.session_state.turns == turns
    assert at.session_state.failed_message == "Nezpracovaný vstup"
    assert at.session_state.action_error == "Předchozí chyba"
    assert at.text_area(key="edit_b2").value == "Hlídání termínů"
    assert not at.button(key="confirm_b2").disabled
    assert not at.button(key="skip_b1").disabled
    assert len(requests) == 1

    if action == "edit":
        at.text_area(key="edit_b2").set_value("Jen zkoušky")
    at.button(key={"confirm": "confirm_b2", "edit": "save_b2", "stop": "stop"}[action]).click().run()
    assert not at.exception and not at.error
    if action == "stop":
        assert at.session_state.intent.finished
        assert at.session_state.turns[-1]["result"].model_calls == 0
        assert at.chat_input[0].disabled
    else:
        assert at.session_state.intent.get("b1").status.value == "nahrazeno"
        assert at.session_state.intent.get("b2").status.value == "potvrzeno"
        assert at.session_state.intent.get("b2").text == (
            "Jen zkoušky" if action == "edit" else "Hlídání termínů"
        )
    assert len(requests) == 1


# --- Hranice důvěry v UI, export, hloubka a režim B (nálezy A4–A7, 28. 11.) ---

def test_panel_shows_quote_and_chat_shows_reason_of_the_question_as_plain_text(app, scripted_model):
    question = ModelTurn(
        delta=StateDelta(facts=[Fact(text="Aplikace pro studenty", quote="Chci *malou* aplikaci")],
                         open_points=[OpenPoint(text="Jaký problém řeší?", ref="problem")]),
        action=ProposedAction(kind=ActionKind.ASK, target="problem", text="Jaký problém má aplikace řešit?",
                              what_changes="Podle odpovědi zvolíme **první** funkci."),
    )
    scripted_model[0].append((question, "ok"))
    app.chat_input[0].set_value("Chci *malou* aplikaci pro studenty.").run()
    texts = [text.value for text in app.text]
    assert "„Chci *malou* aplikaci“" in texts
    assert texts[texts.index("Jaký problém má aplikace řešit?") + 1] == "Podle odpovědi zvolíme **první** funkci."
    assert any(caption.value == "Proč se ptám:" for caption in app.caption)
    assert not any("první** funkci" in markdown.value for markdown in app.markdown)
    assert not app.exception


def test_challenge_and_advice_survive_export_and_are_shown_as_plain_text(app, scripted_model):
    import app as ui

    advice = "Začni u **správce**, protože zná podmínky."
    scripted_model[0].append((ModelTurn(
        delta=StateDelta(open_points=[
            OpenPoint(text="Dostupnost dat", ref="data", focus="challenge"),
            OpenPoint(text="Interval synchronizace", depends_on=["data"], focus="refine")]),
        action=ProposedAction(kind=ActionKind.ASK, target="data", text="Máš přístup k termínům?",
                              what_changes="Bez dat je potřeba jiný postup.", recommendation=advice)
    ), "ok"))
    app.chat_input[0].set_value("Chci automatizovat načítání termínů.").run()
    assert not app.exception
    assert any("Prověření předpokladu" in m.value for m in app.markdown)
    assert not any("**správce**" in m.value for m in app.markdown)
    assert {advice, "Čeká na: Dostupnost dat"} <= {t.value for t in app.text}
    session = app.session_state
    restored = ui.load_record(ui.export_record("C", session.model, session.intent, session.turns).encode())
    assert restored["state"].messages[-1].recommendation == advice
    assert restored["state"].ready_point_ids() == ["b1"]


def test_export_contains_state_turns_all_calls_and_versions(app, scripted_model):
    import app as ui
    from codex_adapter import INSTRUCTIONS

    send_offer(app, scripted_model)
    app.text_input(key="participant").set_value("P01 ").run()
    assert app.download_button(key="export").label == "Stáhnout záznam (JSON)"
    session = app.session_state
    record = json.loads(ui.export_record(session.mode, session.model, session.intent, session.turns,
                                         session.participant, session.card))
    assert record["mode"] == "C" and record["participant"] == "P01 "
    assert record["prompt_sha256"] == ui.sha256(INSTRUCTIONS) and record["schema_sha256"]
    assert {"state.py", "delta.py", "app.py", "codex_adapter.py"} <= set(record["source_sha256"])
    assert not any(name.startswith("test_") for name in record["source_sha256"])
    assert record["state"]["messages"][-1]["options"] == ["Hlídání termínů", "Kartičky k učení"]
    turn = record["turns"][0]
    assert turn["result"]["verdict"] == "ok" and turn["calls"] == record["all_calls"]
    assert turn["started_at_utc"] <= turn["finished_at_utc"] and turn["mode"] == "C"
    assert ui.export_file_name("C", "P01 ").startswith("brainstorming-C-P01-")
    assert ui.export_file_name("B", "../x y").startswith("brainstorming-B-xy-")


def test_depth_choice_changes_summary_cadence_without_calling_the_model(app, scripted_model):
    from state import Depth

    app.radio(key="depth_choice").set_value("stručně").run()
    assert app.session_state.intent.depth is Depth.BRIEF
    assert app.session_state.intent.log[-1].op == "hloubka"
    assert not scripted_model[1]
    app.radio(key="depth_choice").set_value("podrobně").run()
    assert app.session_state.intent.depth is Depth.DETAILED
    assert "hloubka podrobně" in app.caption[0].value


@pytest.fixture
def scripted_baseline(monkeypatch):
    from codex_adapter import BaselineModel

    responses, requests = [], []

    def call(model, messages, message):
        requests.append(([m.model_copy() for m in messages], message))
        assert responses, "Neočekávané volání modelu v režimu B"
        reply, status = responses.pop(0)
        model.calls.append({"status": status, "elapsed_seconds": 0.2})
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(BaselineModel, "__call__", call)
    return responses, requests


def choose_baseline(app):
    app.radio(key="mode_choice").set_value("B – srovnávací chat bez panelu").run()
    assert app.session_state.mode == "B" and not app.exception


def test_mode_b_uses_plain_chat_and_model_written_overview(app, scripted_model, scripted_baseline):
    import app as ui
    from codex_adapter import BASELINE_INSTRUCTIONS, BASELINE_STOP, BaselineModel

    responses, requests = scripted_baseline
    choose_baseline(app)
    assert isinstance(app.session_state.model, BaselineModel)
    assert not any(button.key.startswith("confirm_") for button in app.button)
    responses.append(("Jaký problém má aplikace řešit? Podle toho zvolíme funkci.", "ok"))
    app.chat_input[0].set_value("Chci malou aplikaci.").run()
    assert requests[-1] == ([], "Chci malou aplikaci.")
    assert app.radio(key="mode_choice").disabled  # po první zprávě se režim nemění
    assert [m.role for m in app.session_state.intent.messages] == ["user", "assistant"]

    responses.append(("Přehled záměru\nZáměr:\n- Malá aplikace", "ok"))
    app.button(key="stop").click().run()
    history, message = requests[-1]
    assert message == BASELINE_STOP and [m.content for m in history][0] == "Chci malou aplikaci."
    state = app.session_state.intent
    assert state.finished and state.messages[-1].content.startswith("Přehled záměru")
    assert [m.role for m in state.messages] == ["user", "assistant", "assistant"]  # tlačítko není zpráva
    assert app.chat_input[0].disabled and not scripted_model[1]

    session = app.session_state
    record = json.loads(ui.export_record(session.mode, session.model, session.intent, session.turns))
    assert record["mode"] == "B" and record["prompt_sha256"] == ui.sha256(BASELINE_INSTRUCTIONS)
    assert record["schema_sha256"] is None and [t["result"] for t in record["turns"]] == [None, None]
    assert len(record["all_calls"]) == 2


def test_mode_b_failure_keeps_message_for_resend_and_logs_the_call(app, scripted_model, scripted_baseline):
    responses, requests = scripted_baseline
    choose_baseline(app)
    responses.append((None, "timeout"))
    app.chat_input[0].set_value("Chci malou aplikaci.").run()
    assert not app.session_state.intent.messages and not app.session_state.turns
    assert app.session_state.failed_message == "Chci malou aplikaci."
    assert "timeout" in app.session_state.action_error
    assert app.session_state.model.calls[-1]["status"] == "timeout"
    assert app.radio(key="mode_choice").disabled  # i neúspěšné volání patří do záznamu režimu B


def test_failed_first_b_call_locks_mode_so_the_export_stays_b(app, scripted_model, scripted_baseline,
                                                              monkeypatch):
    import app as ui
    from codex_adapter import BASELINE_INSTRUCTIONS, BaselineModel

    responses, requests = scripted_baseline
    choose_baseline(app)
    responses.append((None, "timeout"))
    app.chat_input[0].set_value("Chci malou aplikaci.").run()
    # Pozdní callback (klik těsně před zamčením) režim nepřepne a volba v UI zůstane na B.
    app.session_state.mode_choice = ui.MODES["C"]
    with monkeypatch.context() as patch:
        patch.setattr(st, "session_state", app.session_state)
        ui.change_mode()
    session = app.session_state
    assert session.mode == "B" and isinstance(session.model, BaselineModel)
    assert session.mode_choice == ui.MODES["B"]
    record = json.loads(ui.export_record(session.mode, session.model, session.intent, session.turns))
    assert record["mode"] == "B" and record["prompt_sha256"] == ui.sha256(BASELINE_INSTRUCTIONS)
    assert [call["status"] for call in record["all_calls"]] == ["timeout"]

    responses.append(("Jaký problém má aplikace řešit?", "ok"))
    app.chat_input[0].set_value("Chci malou aplikaci.").run()  # opakování ve stejném režimu
    session = app.session_state
    record = json.loads(ui.export_record(session.mode, session.model, session.intent, session.turns))
    assert [call["status"] for call in record["all_calls"]] == ["timeout", "ok"]
    assert [call["status"] for call in record["turns"][0]["calls"]] == ["ok"]


def test_unexpected_b_error_is_reported_and_not_retried_on_rerun(app, scripted_model, scripted_baseline):
    responses, requests = scripted_baseline
    choose_baseline(app)
    responses.append((RuntimeError("chyba"), "unexpected_error"))
    app.chat_input[0].set_value("Chci malou aplikaci.").run()
    assert not app.exception
    session = app.session_state
    assert "RuntimeError" in session.action_error and session.failed_message == "Chci malou aplikaci."
    assert session.pending is None and not session.intent.messages and len(requests) == 1
    app.run()  # další překreslení (třeba klik kamkoli) nesmí volání zopakovat
    assert not app.exception and len(requests) == 1


def test_mode_b_stop_before_first_message_and_slash_command(app, scripted_model, scripted_baseline):
    from codex_adapter import BASELINE_STOP

    responses, requests = scripted_baseline
    choose_baseline(app)
    app.button(key="stop").click().run()
    assert app.session_state.intent.finished and not requests  # není co shrnout, model se nevolá
    app.button(key="new").click().run()
    assert app.session_state.mode == "C"  # nový rozhovor začíná ve výchozím režimu
    choose_baseline(app)
    responses.append(("Ahoj, co chceš vymyslet?", "ok"))
    app.chat_input[0].set_value("Ahoj").run()
    responses.append(("Přehled záměru\nNic nebylo potvrzeno.", "ok"))
    app.chat_input[0].set_value("/staci").run()
    assert requests[-1][1] == BASELINE_STOP and app.session_state.intent.finished
    assert app.session_state.intent.messages[-2].content == "/staci"


def test_mode_cannot_change_after_first_message_even_by_late_callback(app, scripted_model, monkeypatch):
    import app as ui

    send_offer(app, scripted_model)
    app.session_state.mode_choice = "B – srovnávací chat bez panelu"
    monkeypatch.setattr(st, "session_state", app.session_state)
    ui.change_mode()
    assert app.session_state.mode == "C"
    assert app.session_state.mode_choice == ui.MODES["C"]  # volba v UI neukazuje jiný režim


# --- Vzhled a doplňkové funkce UI (30. 11.) ------------------------------------------------------

def upload(raw, name="relace.json"):
    return SimpleNamespace(name=name, getvalue=lambda: raw)


def test_starter_sends_first_message_like_chat_and_disappears(app, scripted_model):
    from app import STARTERS

    assert [app.button(key=f"starter_{n}").label for n in range(3)] == list(STARTERS)
    scripted_model[0].append((offer(), "ok"))
    app.button(key="starter_0").click().run()
    assert scripted_model[1][0][1] == STARTERS[0]  # stejná cesta jako zpráva z chatu
    assert app.session_state.intent.messages[0].content == STARTERS[0]
    assert not any(button.key.startswith("starter_") for button in app.button)
    assert not app.exception


def test_stop_hint_counts_what_would_stay_outside_the_agreement(app, scripted_model):
    send_offer(app, scripted_model)  # 2 návrhy a 1 otevřený bod
    hint = "Kdybys teď skončil(a), mimo dohodu by zůstalo: 2 návrhy a 1 otevřený bod."
    assert any(caption.value.startswith(hint) for caption in app.caption)
    app.button(key="confirm_b2").click().run()  # potvrzení uzavře otázku, zbude 1 návrh
    assert any(caption.value.startswith("Kdybys teď skončil(a), mimo dohodu by zůstalo: 1 návrh.")
               for caption in app.caption)
    app.button(key="reject_b3").click().run()
    assert not any(caption.value.startswith("Kdybys teď") for caption in app.caption)


def test_plural_follows_czech_counts():
    from app import plural

    forms = ("návrh", "návrhy", "návrhů")
    assert [plural(n, *forms) for n in (0, 1, 2, 4, 5, 11)] == ["návrhů", "návrh", "návrhy", "návrhy", "návrhů", "návrhů"]


def test_coverage_progress_and_session_metrics_follow_state_without_model(app, scripted_model):
    assert app.get("progress")[0].proto.text == "Potvrzeno 0 z 5 oblastí"
    send_offer(app, scripted_model)
    app.button(key="confirm_b2").click().run()  # možnost z nabídky má druh „Jiné“, pokrytí nemění
    state = app.session_state.intent
    state.add_confirmed("Aplikace pro studenty", Kind.INTENT)
    state.add_confirmed("Aspoň 10 uživatelů", Kind.SUCCESS)
    app.run()
    assert app.get("progress")[0].proto.text == "Potvrzeno 2 z 5 oblastí"
    metrics = {metric.label: metric.value for metric in app.metric}
    assert {label: metrics[label] for label in ("Tahy", "Volání", "Čas modelu")} == {
        "Tahy": "1", "Volání": "1", "Čas modelu": "0 s"}
    assert len(scripted_model[1]) == 1 and not app.exception


def test_overview_download_appears_only_after_stop(app, scripted_model):
    send_offer(app, scripted_model)
    assert not any(button.key == "overview_download" for button in app.get("download_button"))
    app.button(key="stop").click().run()
    assert app.download_button(key="overview_download").label == "Stáhnout přehled"
    assert app.download_button(key="evidence_download").label == "Přehled s citacemi"
    assert not scripted_model[1][1:] and not app.exception


def finished_export(app, scripted_model):
    import app as ui

    send_offer(app, scripted_model)
    app.button(key="confirm_b2").click().run()
    app.text_input(key="participant").set_value("P07").run()
    session = app.session_state
    return ui.export_record(session.mode, session.model, session.intent, session.turns, session.participant,
                            session.card).encode("utf-8")


def test_import_restores_session_and_conversation_continues(app, scripted_model, monkeypatch):
    import app as ui

    raw = finished_export(app, scripted_model)
    fresh = AppTest.from_file(str(APP)).run()
    monkeypatch.setattr(st, "session_state", fresh.session_state)
    ui.import_record(upload(raw))
    fresh.run()
    restored = fresh.session_state
    assert restored.intent.get("b2").status is Status.CONFIRMED
    assert [m.content for m in restored.intent.messages] == [m.content for m in app.session_state.intent.messages]
    assert len(restored.turns) == 1 and len(restored.model.calls) == 1 and restored.participant == "P07"
    assert restored.restored_from["file"] == "relace.json" and len(restored.restored_from["sha256"]) == 64
    assert restored.intent.log[-1].op == "obnoveno_ze_zaznamu"
    assert any(text.value == "relace.json" for text in fresh.text)
    assert not any(button.key == "import" for button in fresh.button)  # do neprázdné relace už ne

    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "ok"))
    fresh.chat_input[0].set_value("Pokračujme.").run()  # navázání po restartu
    assert scripted_model[1][-1][0].get("b2").status is Status.CONFIRMED
    exported = json.loads(ui.export_record(restored.mode, restored.model, restored.intent, restored.turns,
                                           restored.participant, restored.card, restored.restored_from))
    assert exported["restored_from"]["file"] == "relace.json" and len(exported["all_calls"]) == 2
    assert not fresh.exception and not fresh.error


def test_import_restores_mode_b_and_its_mode_choice(app, scripted_model, scripted_baseline, monkeypatch):
    import app as ui

    responses, _ = scripted_baseline
    choose_baseline(app)
    responses.append(("Co chceš vymyslet?", "ok"))
    app.chat_input[0].set_value("Ahoj").run()
    session = app.session_state
    raw = ui.export_record(session.mode, session.model, session.intent, session.turns).encode("utf-8")
    fresh = AppTest.from_file(str(APP)).run()
    monkeypatch.setattr(st, "session_state", fresh.session_state)
    ui.import_record(upload(raw))
    fresh.run()
    assert fresh.session_state.mode == "B" and isinstance(fresh.session_state.model, ui.BaselineModel)
    assert fresh.radio(key="mode_choice").value == ui.MODES["B"] and fresh.radio(key="mode_choice").disabled
    assert not fresh.exception


@pytest.mark.parametrize("raw, message", [
    (b"\xff\xfe", "není záznam relace ve formátu JSON"),
    (b"[]", "není záznam relace z této aplikace"),
    (b'{"mode": "C", "state": {}}', "poškozený"),
])
def test_import_rejects_files_that_are_not_records(app, monkeypatch, raw, message):
    import app as ui

    monkeypatch.setattr(st, "session_state", app.session_state)
    ui.import_record(upload(raw))
    app.run()
    assert message in app.session_state.action_error and app.error
    assert not app.session_state.intent.messages and app.session_state.restored_from is None


def test_import_rejects_incomplete_record_and_never_overwrites_a_started_session(app, scripted_model, monkeypatch):
    import app as ui

    raw = finished_export(app, scripted_model)
    incomplete = json.loads(raw)
    incomplete["turns"] = []
    with pytest.raises(ValueError, match="neúplný"):
        ui.load_record(json.dumps(incomplete).encode("utf-8"))
    app.session_state.intent.add_confirmed("Jen v této relaci")
    before = app.session_state.intent.model_dump_json()
    monkeypatch.setattr(st, "session_state", app.session_state)
    ui.import_record(upload(raw))  # relace už běží: záznam ji nesmí přepsat
    assert app.session_state.intent.model_dump_json() == before
    assert app.session_state.restored_from is None


# --- Vrácení akce, historie, mapa, přehled s citacemi (30. 11.) -----------------------------------

def test_undo_restores_last_panel_action_and_keeps_both_in_history(app, scripted_model):
    send_offer(app, scripted_model)
    app.button(key="reject_b3").click().run()
    assert app.session_state.intent.get("b3").status is Status.REJECTED
    assert app.button(key="undo").label == "Vrátit odmítnutí b3"
    app.button(key="undo").click().run()
    state = app.session_state.intent
    assert state.get("b3").status is Status.PROPOSED and app.session_state.last_action is None
    assert [event.op for event in state.log[-2:]] == ["odmitnuto", "vraceno"]  # export nic nezamlčí
    assert state.log[-1].detail == "vráceno: odmítnutí b3"
    assert not any(button.key == "undo" for button in app.button)
    assert len(scripted_model[1]) == 1 and not app.exception


def test_undo_is_dropped_after_a_model_turn_and_after_stop(app, scripted_model):
    send_offer(app, scripted_model)
    app.button(key="confirm_b2").click().run()
    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "ok"))
    app.chat_input[0].set_value("Pokračuj.").run()
    assert app.session_state.last_action is None  # model už pracoval s potvrzeným bodem
    app.button(key="reject_b3").click().run()
    app.button(key="stop").click().run()
    assert not any(button.key == "undo" for button in app.button)  # po konci se nic nevrací
    assert app.session_state.intent.get("b3").status is Status.REJECTED


def test_history_tab_lists_events_newest_first_as_plain_text(app, scripted_model):
    send_offer(app, scripted_model)
    app.button(key="confirm_b2").click().run()
    captions = [caption.value for caption in app.caption]
    assert any(value.endswith("Tah 1 · Potvrzeno v panelu") for value in captions)
    assert any(value.endswith("Tah 0 · Agent otevřel otázku") for value in captions)
    newest = next(index for index, value in enumerate(captions) if "Potvrzeno v panelu" in value)
    oldest = next(index for index, value in enumerate(captions) if "Agent otevřel otázku" in value)
    assert newest < oldest
    assert "b2: Hlídání termínů" in [text.value for text in app.text]


def test_evidence_export_only_in_mode_c(app, scripted_model, scripted_baseline):
    responses, _ = scripted_baseline
    choose_baseline(app)
    responses.append(("Ahoj, co vymyslíme?", "ok"))
    app.chat_input[0].set_value("Ahoj").run()
    responses.append(("Přehled záměru\nZáměr:\n(nic)", "ok"))
    app.button(key="stop").click().run()
    assert app.download_button(key="overview_download")
    assert not any(button.key == "evidence_download" for button in app.get("download_button"))


def test_cards_show_provenance_and_chat_shows_guard_interventions(app, scripted_model):
    unquoted = ModelTurn(
        delta=StateDelta(facts=[Fact(text="Rozpočet je 500 Kč", quote="pět set korun")]),
        action=ProposedAction(kind=ActionKind.SUMMARIZE),
    )
    scripted_model[0].append((unquoted, "ok"))
    app.chat_input[0].set_value("Chci aplikaci pro studenty.").run()
    # Citace ve zprávě není: kód tvrzení nezapsal jako dohodu a řekne to přímo u odpovědi.
    assert app.session_state.intent.items[0].status is Status.PROPOSED
    assert any(caption.value == ":material/shield: Kód odmítl část změny navržené modelem"
               for caption in app.caption)
    assert any(text.value.startswith("• Tvrzení „Rozpočet je 500 Kč“ nemá platnou citaci") for text in app.text)
    assert any("Návrh agenta · čeká na tebe" in markdown.value for markdown in app.markdown)
    app.button(key="confirm_b1").click().run()
    assert any("Potvrzeno tebou v panelu" in markdown.value for markdown in app.markdown)
    assert not any("pět set" in markdown.value for markdown in app.markdown) and not app.exception


# --- Výběr v chatu, rychlé odpovědi, čistší panel (30. 11.) -----------------------------------------

def test_pick_in_chat_confirms_the_proposal_like_the_panel_without_model(app, scripted_model):
    send_offer(app, scripted_model)
    assert [app.button(key=f"pick_1_{n}").label for n in (1, 2)] == ["Zvolit 1", "Zvolit 2"]
    app.button(key="pick_1_1").click().run()
    state = app.session_state.intent
    assert state.get("b2").status is Status.CONFIRMED and state.get("b1").status is Status.REPLACED
    assert app.button(key="undo").label == "Vrátit potvrzení b2"  # stejná cesta jako Potvrdit v panelu
    # Potvrzená možnost už vybrat nejde, zbylá ano; model se nevolal.
    assert not any(button.key == "pick_1_1" for button in app.button)
    assert any(button.key == "pick_1_2" for button in app.button)
    assert len(scripted_model[1]) == 1 and not app.exception


def test_pick_answers_the_current_question_not_an_earlier_identical_option(app, scripted_model):
    state = IntentState()
    earlier = state.add_open("V čem vyniká konkurence?")
    option = state.add_proposal("Hlídání termínů", answers=earlier.id)
    seed(app, state)
    send_offer(app, scripted_model)
    app.button(key="pick_1_1").click().run()
    current = app.session_state.intent
    assert current.get(option.id).status is Status.PROPOSED
    assert current.with_status(Status.CONFIRMED)[0].answers == app.session_state.turns[-1]["result"].action.target


def test_picks_only_for_the_latest_offer_and_not_after_stop(app, scripted_model):
    send_offer(app, scripted_model)
    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "ok"))
    app.chat_input[0].set_value("Ještě přemýšlím.").run()
    assert not any(button.key.startswith("pick_") for button in app.button)  # nabídka už není poslední
    app.button(key="stop").click().run()
    assert not any(button.key.startswith(("pick_", "quick_")) for button in app.button)


def test_quick_reply_is_sent_as_a_normal_user_message(app, scripted_model):
    assert not any(button.key.startswith("quick_") for button in app.button)  # prázdný chat má náměty
    send_offer(app, scripted_model)
    assert [app.button(key=f"quick_{n}").label for n in (0, 1)] == ["Nevím.", "Shrň, co zatím máme."]
    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "ok"))
    app.button(key="quick_0").click().run()
    assert scripted_model[1][-1][1] == "Nevím." and app.session_state.intent.messages[-2].content == "Nevím."
    assert not app.exception


def test_panel_hides_empty_sections_and_shows_a_hint_instead(app, scripted_model):
    assert not any(markdown.value.startswith("#### Návrhy k potvrzení") for markdown in app.markdown)
    assert any(caption.value.startswith("Body záměru se objeví tady") for caption in app.caption)
    send_offer(app, scripted_model)
    titles = [markdown.value for markdown in app.markdown if markdown.value.startswith("#### ")]
    assert "#### Návrhy k potvrzení (2)" in titles and "#### Otevřené body (1)" in titles
    assert not any(title.startswith("#### Potvrzené body") for title in titles)


# --- Přehrávač vývoje záměru a odpověď v bublině (30. 11.) ------------------------------------------

def test_evolution_replays_turns_with_user_message_changes_and_map(app, scripted_model):
    import app as ui

    assert any(caption.value.startswith("Vývoj se ukáže po první odpovědi") for caption in app.caption)
    send_offer(app, scripted_model)
    app.button(key="confirm_b2").click().run()
    scripted_model[0].append((ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE)), "ok"))
    app.chat_input[0].set_value("Pokračuj.").run()
    steps = app.button_group(key="evolution_point")
    assert steps.options == ["Začátek", "Tah 1", "Tah 2", "Teď"] and steps.value == "Teď"
    steps.set_value("Tah 1").run()
    captions = [caption.value for caption in app.caption]
    assert ":material/person: Uživatel napsal" in captions
    assert "Nevím, s čím má aplikace pomáhat." in [text.value for text in app.text]
    assert ":material/help: Agent otevřel otázku" in captions and ":material/lightbulb: Agent navrhl" in captions
    app.button_group(key="evolution_point").set_value("Tah 2").run()  # potvrzení v panelu mezi tahy
    assert ":material/task_alt: Otázka zodpovězena" in [caption.value for caption in app.caption]
    assert ":material/check_circle: Potvrzeno" in [caption.value for caption in app.caption]
    exported = json.loads(ui.export_record("C", app.session_state.model, app.session_state.intent,
                                           app.session_state.turns))
    assert [len(turn["items_after"]) for turn in exported["turns"]] == [3, 3]  # snímek bodů po každém tahu
    assert not scripted_model[1][2:] and not app.exception


def presentation_data(app):
    component, = app.get("bidi_component")
    return json.loads(component.proto.json)


def test_presentation_export_replays_panel_changes_without_overwriting_session(app, scripted_model, monkeypatch):
    raw = finished_export(app, scripted_model)
    app.button(key="stop").click().run()
    session = app.session_state
    before = session.intent.model_dump_json(), repr(session.turns), repr(session.model.calls)
    app.button(key="present_evolution").click().run()
    live = presentation_data(app)
    assert live["source"] == "Aktuální rozhovor"
    assert live["frames"][-1]["action"] == "Závěrečný přehled"
    assert not live["frames"][-1]["user"]  # Stačí bez zprávy uživatele

    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: upload(raw))
    app.button(key="present_sidebar").click().run()
    imported = presentation_data(app)
    assert imported["source"] == "Záznam JSON"
    first, panel = imported["frames"]
    assert first["options"] == ["Hlídání termínů", "Kartičky k učení"]
    assert first["counts"] == [0, 2, 1]
    assert all(kind == "new" for kind, _, _ in first["changes"])
    assert panel["counts"] == [1, 1, 0]
    assert ["changed", "Potvrzeno", "b2: Hlídání termínů"] in panel["changes"]
    assert before == (session.intent.model_dump_json(), repr(session.turns), repr(session.model.calls))
    assert not app.exception and not app.error and len(scripted_model[1]) == 1


def test_presentation_old_record_does_not_invent_snapshots(app, scripted_model):
    import app as ui
    from prezentace import slides

    record = json.loads(finished_export(app, scripted_model))
    del record["turns"][0]["items_after"]
    record["turns"][0]["result"]["violations"] = ["Nedoložená citace"]
    record["turns"][0]["calls"][0]["status"] = "timeout"
    parts = ui.load_record(json.dumps(record).encode())
    first, final = slides("C", parts["state"], parts["turns"])
    assert "counts" not in first and "note" in first and "warning" in first
    assert first["checks"][0][1] == ["Nedoložená citace"]
    assert final["counts"] == [1, 1, 0] and "changes" not in final


def test_presentation_baseline_without_state_or_model_call(app, scripted_model, monkeypatch):
    import app as ui

    state = IntentState(messages=[Message(role="user", content="Ahoj"),
                                  Message(role="assistant", content="<b>Jak se máš?</b>")])
    raw = ui.export_record("B", app.session_state.model, state, [{"calls": [], "result": None}]).encode()
    def select_record(*args, **kwargs):
        return upload(raw) if kwargs["key"] == "presentation_file" else None

    monkeypatch.setattr(st, "file_uploader", select_record)
    app.button(key="present_sidebar").click().run()
    shown = presentation_data(app)
    assert shown["mode"] == "B" and app.session_state.mode == "C"
    frame, = shown["frames"]
    assert frame["answer"] == "<b>Jak se máš?</b>" and "counts" not in frame
    assert not app.session_state.intent.messages and not scripted_model[1] and not app.exception


@pytest.mark.parametrize("raw", [b"oops", b'{"mode":[]}', b'{"mode":"C","state":{}}'])
def test_presentation_rejects_bad_json(app, scripted_model, monkeypatch, raw):
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: upload(raw))
    app.button(key="present_sidebar").click().run()
    assert any("nelze přehrát" in error.value for error in app.error)
    assert not app.exception and not scripted_model[1]
