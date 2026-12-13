import pytest

from delta import Fact, OpenPoint, StateDelta
from guards import ActionKind, ProposedAction, Verdict
from loop import ModelTurn, TurnResult, run_turn
from state import IntentState, Kind, Status

WHY = "Podle odpovědi se změní celý směr projektu."


def scripted(*turns):
    """Model nahrazený předem danými odpověďmi; pamatuje si výhrady, které dostal."""
    queue, feedback = list(turns), []

    def model_fn(state, message, reasons):
        feedback.append(reasons)
        return queue.pop(0)

    model_fn.feedback = feedback
    return model_fn


def ask(target, text):
    return ProposedAction(kind=ActionKind.ASK, target=target, text=text, what_changes=WHY)


def test_challenge_before_detail_and_advice_never_becomes_a_decision():
    state = IntentState()
    advice = "Začal bych u správce, protože zná limity školního systému."
    model = scripted(
        ModelTurn(delta=StateDelta(
            facts=[Fact(text="Automatické načítání", quote="Chci automatické načítání", ref="smer")],
            open_points=[
                OpenPoint(text="Kdo to využije?", focus="explore"),
                OpenPoint(text="Přístup k datům", focus="challenge", ref="zdroj", depends_on=["smer"]),
                OpenPoint(text="Interval synchronizace", focus="refine", ref="interval", depends_on=["zdroj"]),
            ]), action=ask("interval", "Jak často aktualizovat?")),
        ModelTurn(action=ProposedAction(kind=ActionKind.ASK, target="zdroj", text="Má škola API?",
                                        what_changes=WHY, recommendation=advice)),
        ModelTurn(delta=StateDelta(facts=[Fact(text="Škola má API", quote="Škola má API", replaces="b3")]),
                  action=ask("b4", "Jak často aktualizovat?")),
    )
    first = run_turn(state, "Chci automatické načítání termínů.", model)
    assert first.model_calls == 2 and not first.violations
    assert "b3" in model.feedback[1][0] and first.action.target == "b3"
    assert state.ready_point_ids() == ["b3", "b2"]
    assert state.messages[-1].recommendation == advice
    assert state.get("b3").depends_on == ["b1"] and state.get("b4").asked == 0
    assert run_turn(state, "Škola má API.", model).action.target == "b4"
    last = run_turn(state, "/staci", model)
    assert last.model_calls == 0 and advice not in last.message and "Škola má API" in last.message


def test_vague_request_dont_know_options_and_stop():
    state = IntentState()
    model = scripted(
        ModelTurn(
            delta=StateDelta(
                facts=[Fact(text="Chce vytvořit aplikaci", quote="Chci dělat aplikaci", kind=Kind.INTENT)],
                open_points=[OpenPoint(text="S čím má aplikace pomáhat?", ref="n1")],
            ),
            action=ask("n1", "S čím má aplikace pomáhat?"),
        ),
        ModelTurn(delta=StateDelta(dont_know=["b2"]), action=ask("b2", "A s čím tedy má pomáhat?")),
        ModelTurn(action=ProposedAction(kind=ActionKind.OFFER, target="b2", text="Napadají mě dva směry:",
                                        options=["Evidence vstupenek", "Plánování akcí"])),
        ModelTurn(
            delta=StateDelta(
                facts=[Fact(text="Poběží na Windows", quote="běží na Windows", kind=Kind.CONSTRAINT)],
                open_points=[OpenPoint(text="Odkud se berou data?", ref="n1")],
            ),
            action=ask("n1", "Odkud se berou data o vstupenkách?"),
        ),
    )

    first = run_turn(state, "Chci dělat aplikaci.", model)
    assert first.verdict is Verdict.OK and first.message == "S čím má aplikace pomáhat?"

    second = run_turn(state, "Nevím přesně.", model)
    assert second.action.kind is ActionKind.OFFER and second.model_calls == 2
    assert "nevím" in model.feedback[2][0]  # model dostal důvod, proč otázka neprošla

    state.confirm("b3")  # uživatel klikne na „Evidence vstupenek“
    assert state.get("b2").status is Status.REPLACED

    third = run_turn(state, "Jo, a hlavně ať to běží na Windows.", model)
    assert third.verdict is Verdict.OK and third.action.target == "b6"

    last = run_turn(state, "  /STACI  ", model)
    assert last.action.kind is ActionKind.FINISH and last.model_calls == 0
    assert state.finished
    assert "Záměr:\n- Chce vytvořit aplikaci" in last.message
    assert "Omezení:\n- Poběží na Windows" in last.message
    # Neschválená možnost a nezodpovězená otázka se nevydávají za součást záměru.
    unconfirmed = last.message.split("Následující body nejsou součástí potvrzeného záměru.")[1]
    assert "Plánování akcí" in unconfirmed and "Odkud se berou data?" in unconfirmed

    with pytest.raises(RuntimeError):
        run_turn(state, "Ještě něco?", model)


def test_clear_request_goes_straight_to_summary():
    state = IntentState()
    message = "Chci skript v Pythonu, který sečte zaplacené vstupenky z CSV."
    model = scripted(ModelTurn(
        delta=StateDelta(facts=[
            Fact(text="Skript sečte zaplacené vstupenky z CSV", quote="sečte zaplacené vstupenky z CSV", kind=Kind.INTENT),
            Fact(text="Bude v Pythonu", quote="skript v Pythonu", kind=Kind.CONSTRAINT),
        ]),
        action=ProposedAction(kind=ActionKind.SUMMARIZE),
    ))
    result = run_turn(state, message, model)
    assert result.action.kind is ActionKind.SUMMARIZE and result.model_calls == 1
    assert "Bude v Pythonu" in result.message and state.with_status(Status.OPEN) == []


def test_change_of_mind_in_text():
    state = IntentState()
    model = scripted(
        ModelTurn(delta=StateDelta(facts=[Fact(text="Bude v Pythonu", quote="v Pythonu")]),
                  action=ProposedAction(kind=ActionKind.SUMMARIZE)),
        ModelTurn(delta=StateDelta(facts=[Fact(text="Bude v JavaScriptu", quote="radši JavaScript", replaces="b1")]),
                  action=ProposedAction(kind=ActionKind.SUMMARIZE)),
    )
    run_turn(state, "Udělej to v Pythonu.", model)
    result = run_turn(state, "Vlastně radši JavaScript.", model)
    assert "Bude v JavaScriptu" in result.message and "Bude v Pythonu" not in result.message
    assert state.get("b1").status is Status.REPLACED


def test_second_invalid_step_falls_back_to_summary():
    state = IntentState()
    state.add_open("Jaký je rozpočet?")
    bad = ModelTurn(action=ProposedAction(kind=ActionKind.ASK, target="b1", text="Kolik? A do kdy?"))
    model = scripted(bad, bad)

    result = run_turn(state, "Chci aplikaci.", model)
    assert result.model_calls == 2
    assert result.verdict is Verdict.FORCED and result.action.kind is ActionKind.SUMMARIZE
    assert result.reasons  # zůstává záznam, proč krok neprošel
    assert state.get("b1").asked == 0


@pytest.mark.parametrize("repaired", [False, True])
def test_question_options_only_appear_in_chat_after_a_valid_offer(repaired):
    state = IntentState()
    point = state.add_open("Jazyk skriptu")
    options = ["Python", "Rust"]
    question = ask(point.id, "V čem to má být?")
    question.options = ["Volba bez návrhu", "Další volba bez návrhu"]
    repaired_action = ProposedAction(kind=ActionKind.OFFER, target=point.id, text="Co třeba:", options=options)
    model = scripted(ModelTurn(action=question), ModelTurn(action=repaired_action if repaired else question))

    result = run_turn(state, "Chci vybrat jazyk.", model)
    assert result.model_calls == 2 and "Možnosti patří do nabídky" in model.feedback[1][0]
    assert point.asked == 0
    assert result.action.kind is (ActionKind.OFFER if repaired else ActionKind.SUMMARIZE)
    assert state.messages[-1].options == (options if repaired else [])
    assert [item.text for item in state.with_status(Status.PROPOSED)] == state.messages[-1].options


@pytest.mark.parametrize("repaired", [False, True])
def test_targetless_offer_does_not_display_unconfirmable_options(repaired):
    state = IntentState()
    server = state.add_open("Jazyk serveru?")
    existing = state.add_confirmed("V Pythonu", replaces=server.id)
    script = state.add_open("Jazyk skriptu?")
    offer = ProposedAction(kind=ActionKind.OFFER, text="Co třeba:", options=["V Pythonu", "V Rustu"])
    second = offer.model_copy(update={"target": script.id}) if repaired else offer

    result = run_turn(state, "Jaké mám možnosti?", scripted(
        ModelTurn(action=offer), ModelTurn(action=second),
    ))

    assert result.model_calls == 2 and result.attempts[0].verdict is Verdict.RETRY
    assert "otevřený bod" in result.attempts[0].reasons[0]
    assert result.action.kind is (ActionKind.OFFER if repaired else ActionKind.SUMMARIZE)
    options = offer.options if repaired else []
    assert state.messages[-1].options == options
    assert [(i.text, i.answers) for i in state.with_status(Status.PROPOSED)] == [
        (text, script.id) for text in options
    ]
    assert script.offered == int(repaired)
    assert existing.status is Status.CONFIRMED and existing.answers == server.id


def test_stalled_conversation_gets_summary_instead_of_another_question():
    state = IntentState()
    model = scripted(
        ModelTurn(delta=StateDelta(open_points=[OpenPoint(text="K čemu to má být?", ref="n1")]),
                  action=ask("n1", "K čemu to má být?")),
        ModelTurn(delta=StateDelta(open_points=[OpenPoint(text="Kdo to bude používat?", ref="n1")]),
                  action=ask("n1", "Kdo to bude používat?")),
    )
    assert run_turn(state, "Chci něco nějak.", model).action.kind is ActionKind.ASK
    result = run_turn(state, "No, prostě něco.", model)
    assert result.verdict is Verdict.FORCED and result.action.kind is ActionKind.SUMMARIZE
    assert model.feedback == [[], []]  # vynucené shrnutí nestojí další volání modelu


def test_stop_button_ends_without_calling_model():
    state = IntentState()
    state.add_confirmed("Počítá vstupenky", Kind.INTENT)
    state.request_stop()

    def model(state, message, reasons):
        raise AssertionError("model se po stisku „stačí“ volat nemá")

    result = run_turn(state, "", model)
    assert result.action.kind is ActionKind.FINISH and result.model_calls == 0
    assert state.finished


@pytest.mark.parametrize("amount", ["5 000", "50 000"])
def test_next_turn_receives_exact_previous_question_after_reload(amount):
    state = IntentState()
    point = state.add_open("Výše rozpočtu")
    question = f"Počítáš s rozpočtem {amount} Kč?"
    run_turn(state, "Chci určit rozpočet.", scripted(ModelTurn(action=ask(point.id, question))))
    restored = IntentState.model_validate_json(state.model_dump_json())

    def model_fn(state, message, reasons):
        assert message == "Ano" and reasons == []
        assert [(m.role, m.content) for m in state.messages] == [
            ("user", "Chci určit rozpočet."), ("assistant", question),
        ]
        return ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE))

    result = run_turn(restored, "Ano", model_fn)
    assert [(m.role, m.content) for m in restored.messages[-2:]] == [
        ("user", "Ano"), ("assistant", result.message),
    ]


def test_successful_repair_keeps_attempts_but_only_final_reply_in_dialogue():
    state = IntentState()
    point = state.add_open("Výše rozpočtu")
    bad = ModelTurn(action=ProposedAction(kind=ActionKind.ASK, target=point.id, text="Kolik?"))
    good = ModelTurn(action=ask(point.id, "Jaký máš rozpočet?"))
    result = run_turn(state, "Chci určit rozpočet.", scripted(bad, good))

    assert result.verdict is Verdict.OK and result.reasons == []
    assert result.model_calls == len(result.attempts) == 2
    assert [a.verdict for a in result.attempts] == [Verdict.RETRY, Verdict.OK]
    reason = result.attempts[0].reasons[0]
    assert "co se podle odpovědi změní" in reason
    assert any(reason in e.detail for e in state.log)
    assert [(m.role, m.content) for m in state.messages] == [
        ("user", "Chci určit rozpočet."), ("assistant", "Jaký máš rozpočet?"),
    ]
    assert TurnResult.model_validate_json(result.model_dump_json()) == result
    good.action.text = "Pozdější změna"
    assert result.attempts[-1].action.text == "Jaký máš rozpočet?"
    assert state.messages[-1].content == "Jaký máš rozpočet?"


def test_failed_repair_keeps_both_reasons_and_only_displays_fallback():
    state = IntentState()
    point = state.add_open("Výše rozpočtu")
    bad = ModelTurn(action=ProposedAction(kind=ActionKind.ASK, target=point.id, text="Kolik?"))
    wrong_target = ModelTurn(action=ask("b99", "Jaký máš rozpočet?"))
    result = run_turn(state, "Chci určit rozpočet.", scripted(bad, wrong_target))
    assert result.verdict is Verdict.FORCED and result.model_calls == 2
    assert [a.verdict for a in result.attempts] == [Verdict.RETRY, Verdict.RETRY]
    assert "co se podle odpovědi změní" in result.attempts[0].reasons[0]
    assert "b99" in result.attempts[1].reasons[0]
    assert len(state.messages) == 2 and state.messages[-1].content == result.message
    assert result.action.kind is ActionKind.SUMMARIZE


def test_offered_existing_proposal_closes_point_and_history_keeps_options():
    state = IntentState()
    existing = state.add_proposal("Python")
    point = state.add_open("Jazyk")
    options = ["Python", "JavaScript"]
    result = run_turn(state, "Nevím.", scripted(ModelTurn(action=ProposedAction(
        kind=ActionKind.OFFER, target=point.id, text="Co třeba:", options=options,
    ))))
    assert state.messages[-1].content == "Co třeba:"
    assert state.messages[-1].options == options
    result.action.options.append("Rust")
    assert state.messages[-1].options == options
    state.confirm(existing.id)
    assert point.status is Status.REPLACED
    assert IntentState.model_validate_json(state.model_dump_json()).messages == state.messages


def test_stop_button_records_overview_without_fake_user_message_or_attempt():
    state = IntentState()
    state.request_stop()
    result = run_turn(state, "", scripted())
    assert result.model_calls == 0 and result.attempts == []
    assert [(m.role, m.content) for m in state.messages] == [("assistant", result.message)]


@pytest.mark.parametrize("message", ["Ještě nestačí, chci pokračovat.", "Díky, už stačí.", "Co dělá /staci?"])
def test_model_cannot_finish_a_noncommand_message(message):
    state = IntentState()
    result = run_turn(state, message, scripted(ModelTurn(action=ProposedAction(kind=ActionKind.FINISH))))
    assert result.action.kind is ActionKind.SUMMARIZE and result.model_calls == 1
    assert not state.stop_requested and not state.finished


def test_summary_can_change_model_output_without_any_guard_intervention():
    state = IntentState()
    state.add_proposal("Webová aplikace")
    model_text = "Dohodli jsme se na webové aplikaci."
    result = run_turn(state, "Shrň to.", scripted(ModelTurn(
        action=ProposedAction(kind=ActionKind.SUMMARIZE, text=model_text),
    )))
    assert result.verdict is Verdict.OK and not result.violations
    assert len(result.attempts) == 1 and result.attempts[0].verdict is Verdict.OK
    assert result.message != model_text
    assert "Zatím nemáme nic potvrzeného." in result.message
    assert state.messages[-1].content == result.message


def test_model_failure_does_not_append_unfinished_dialogue():
    state = IntentState()
    def unavailable(*args):
        raise TimeoutError("Model není dostupný")
    with pytest.raises(TimeoutError):
        run_turn(state, "Ahoj", unavailable)
    assert state.messages == [] and state.turn == 0
