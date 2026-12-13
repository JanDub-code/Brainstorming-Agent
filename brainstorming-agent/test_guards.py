from guards import ActionKind, ProposedAction, Verdict, commit, decide
from render import SUMMARY_HINT
from state import Depth, Focus, IntentState, Status


def ask(target, text="Jaký je rozpočet?", what_changes="Rozhodne mezi hotovým nástrojem a vlastním vývojem."):
    return ProposedAction(kind=ActionKind.ASK, target=target, text=text, what_changes=what_changes)


def offer(target, *options):
    return ProposedAction(kind=ActionKind.OFFER, target=target, text="Co třeba:", options=list(options))


def state_with_question():
    state = IntentState()
    return state, state.add_open("Jaký je rozpočet?")


def test_valid_question_passes_and_is_counted():
    state, question = state_with_question()
    decision = decide(state, ask(question.id))
    assert decision.verdict is Verdict.OK
    commit(state, decision)
    assert question.asked == 1 and state.turn == 1


def test_question_needs_target_reason_and_single_question():
    state, question = state_with_question()
    assert decide(state, ask(None)).verdict is Verdict.RETRY
    assert decide(state, ask("b99")).verdict is Verdict.RETRY
    assert decide(state, ask(question.id, what_changes="")).verdict is Verdict.RETRY
    assert decide(state, ask(question.id, text="Kolik? A do kdy? A pro koho?")).verdict is Verdict.RETRY


def test_same_point_is_not_asked_twice():
    state, question = state_with_question()
    commit(state, decide(state, ask(question.id)))
    decision = decide(state, ask(question.id))
    assert decision.verdict is Verdict.RETRY
    assert "už otázka padla" in decision.reasons[0]


def test_unknown_assumption_is_not_resolved_by_selecting_a_verification_step():
    state = IntentState()
    source = state.add_open("Dostupnost dat", focus=Focus.CHALLENGE)
    rate = state.add_open("Interval", depends_on=[source.id])
    state.mark_dont_know(source.id)
    step = state.add_open("Jak ověřit přístup?")
    assert decide(state, offer(source.id, "Zeptat se", "Najít dokumentaci")).verdict is Verdict.RETRY
    commit(state, decide(state, offer(step.id, "Zeptat se", "Najít dokumentaci")))
    state.confirm(state.with_status(Status.PROPOSED)[0].id)
    assert source.status is Status.OPEN and not state.ready_point_ids()
    assert decide(state, offer(rate.id, "Denně", "Týdně")).verdict is Verdict.RETRY
    state.skip(source.id)
    assert decide(state, ask(rate.id)).verdict is Verdict.RETRY


def test_advice_cannot_hide_a_second_question_or_repeat_a_rejection():
    state, question = state_with_question()
    state.reject(state.add_proposal("Placená služba").id)
    action = ask(question.id)
    for advice in ("A co termín?", "Placená služba"):
        action.recommendation = advice
        assert decide(state, action).verdict is Verdict.RETRY


def test_dont_know_requires_options_instead_of_repeating():
    state, question = state_with_question()
    commit(state, decide(state, ask(question.id)))
    state.mark_dont_know(question.id)

    assert "nevím" in decide(state, ask(question.id)).reasons[0]
    decision = decide(state, offer(question.id, "Do 5 000 Kč", "Bez omezení"))
    assert decision.verdict is Verdict.OK
    commit(state, decision)
    options = state.with_status(Status.PROPOSED)
    assert [o.text for o in options] == ["Do 5 000 Kč", "Bez omezení"]
    assert all(o.answers == question.id for o in options)
    assert decide(state, offer(question.id, "Do 10 000 Kč", "Do 20 000 Kč")).verdict is Verdict.RETRY


def test_skipped_or_closed_point_cannot_be_targeted():
    state, question = state_with_question()
    state.skip(question.id)
    assert decide(state, ask(question.id)).verdict is Verdict.RETRY
    assert decide(state, offer(question.id, "A", "B")).verdict is Verdict.RETRY

    state, question = state_with_question()
    state.add_confirmed("Do 5 000 Kč", replaces=question.id)
    assert decide(state, ask(question.id)).verdict is Verdict.RETRY


def test_options_must_be_two_or_three_distinct_and_not_rejected():
    state, question = state_with_question()
    questions = offer(question.id, "Zdarma", "Placená")
    questions.text = "Jaký tarif? Do kdy?"
    assert decide(state, questions).verdict is Verdict.RETRY
    assert decide(state, offer(question.id, "Jen jedna")).verdict is Verdict.RETRY
    assert decide(state, offer(question.id, "A", "B", "C", "D")).verdict is Verdict.RETRY
    assert decide(state, offer(question.id, "Totéž", " totéž ")).verdict is Verdict.RETRY

    state.reject(state.add_proposal("Bez omezení").id)
    decision = decide(state, offer(question.id, "Do 5 000 Kč", "Bez omezení"))
    assert decision.verdict is Verdict.RETRY and "odmítl" in decision.reasons[0]


def test_ref_from_delta_resolves_to_real_id():
    state, question = state_with_question()
    decision = decide(state, ask("n1"), refs={"n1": question.id})
    assert decision.verdict is Verdict.OK and decision.action.target == question.id


def test_stop_request_forces_finish_without_another_question():
    state, question = state_with_question()
    state.add_confirmed("Počítá vstupenky")
    state.request_stop()
    decision = decide(state, ask(question.id))
    assert decision.verdict is Verdict.FORCED and decision.action.kind is ActionKind.FINISH
    assert "Počítá vstupenky" in decision.action.text
    commit(state, decision)
    assert state.finished


def test_model_cannot_end_the_conversation_itself():
    state, _ = state_with_question()
    decision = decide(state, ProposedAction(kind=ActionKind.FINISH, text="Hotovo, tady je plán."))
    assert decision.verdict is Verdict.FORCED and decision.action.kind is ActionKind.SUMMARIZE
    assert decision.action.text.endswith(SUMMARY_HINT)


def test_summary_text_comes_from_state_not_from_model():
    state, _ = state_with_question()
    state.add_proposal("Webová aplikace")
    decision = decide(state, ProposedAction(kind=ActionKind.SUMMARIZE, text="Dohodli jsme se na webové aplikaci."))
    assert decision.verdict is Verdict.OK
    assert "Dohodli jsme se" not in decision.action.text
    assert "Zatím nemáme nic potvrzeného." in decision.action.text
    assert "Návrhy čekající na tvé potvrzení:\n- Webová aplikace" in decision.action.text


def test_two_turns_without_user_change_force_summary():
    state, question = state_with_question()
    state.register_progress()
    assert decide(state, ask(question.id)).verdict is Verdict.OK
    state.register_progress()
    decision = decide(state, ask(question.id))
    assert decision.verdict is Verdict.FORCED and decision.action.kind is ActionKind.SUMMARIZE

    commit(state, decision)
    assert state.stalled_turns == 0 and state.turns_since_summary == 0


def test_summary_cadence_follows_depth():
    def turns_until_summary(depth):
        state = IntentState()
        state.set_depth(depth)
        for turn in range(1, 20):
            question = state.add_open(f"Otázka {turn}?")
            state.add_confirmed(f"Odpověď {turn}")  # pokrok je, zastavení tedy nezasáhne
            state.register_progress()
            decision = decide(state, ask(question.id))
            if decision.action.kind is ActionKind.SUMMARIZE:
                return turn
            commit(state, decision)

    assert turns_until_summary(Depth.BRIEF) == 3
    assert turns_until_summary(Depth.NORMAL) == 4
    assert turns_until_summary(Depth.DETAILED) == 6
