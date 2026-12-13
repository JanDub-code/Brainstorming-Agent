import pytest

from state import Depth, IntentState, InvalidTransition, Kind, Origin, Status


@pytest.mark.parametrize("change", ["edit", "replace", "reject"])
def test_change_reopens_only_linked_decisions_including_indirect_answers(change):
    state = IntentState()
    direction = state.add_confirmed("Použít API")
    other = state.add_confirmed("Rozpočet nula")
    interval = state.add_open("Jak často?", depends_on=[direction.id, other.id])
    answer = state.add_confirmed("Denně", quote="Denně", replaces=interval.id)
    time = state.add_open("V kolik?", depends_on=[answer.id])
    hour = state.confirm(state.add_proposal("V osm", answers=time.id).id)
    if change == "replace":
        replacement = state.add_confirmed("Použít export", replaces=direction.id)
        assert interval.depends_on == [replacement.id, other.id]
    elif change == "edit":
        state.edit(direction.id, "Použít export")
    else:
        state.reject(direction.id)
        assert interval.depends_on == [other.id]

    assert other.status is Status.CONFIRMED and interval.status is time.status is Status.OPEN
    assert all(item.review and not item.quote and item.status is Status.PROPOSED for item in (answer, hour))
    restored = IntentState.model_validate_json(state.model_dump_json())
    restored.restore_answer_links()
    assert restored.blockers(restored.get(time.id)) == [interval.id]
    restored.confirm(answer.id)
    assert not restored.blockers(restored.get(time.id)) and not restored.get(answer.id).review
    assert restored.get(hour.id).status is Status.PROPOSED


def test_rejecting_last_answer_relocks_followups_until_another_answer_is_confirmed():
    state = IntentState()
    point = state.add_open("Zdroj")
    answer = state.add_confirmed("API", replaces=point.id)
    followup = state.add_open("Interval", depends_on=[answer.id])
    state.reject(answer.id)
    proposal = state.add_proposal("Export", answers=point.id)
    assert state.blockers(followup) == [point.id]
    state.confirm(proposal.id)
    assert not state.blockers(followup)


def test_confirm_only_from_proposal():
    state = IntentState()
    proposal = state.add_proposal("Webová aplikace")
    open_point = state.add_open("Jaký je rozpočet?")

    state.confirm(proposal.id)
    assert proposal.status is Status.CONFIRMED
    assert proposal.origin is Origin.MODEL  # formuloval model, schválil uživatel

    with pytest.raises(InvalidTransition):
        state.confirm(open_point.id)
    with pytest.raises(InvalidTransition):
        state.confirm(proposal.id)  # podruhé už není návrhem
    with pytest.raises(InvalidTransition):
        state.confirm("b99")


def test_edit_confirms_with_user_wording_and_keeps_history():
    state = IntentState()
    proposal = state.add_proposal("Webová aplikace")
    state.edit(proposal.id, "Jen skript pro příkazovou řádku")

    assert proposal.status is Status.CONFIRMED
    assert proposal.origin is Origin.USER
    assert any("Webová aplikace" in event.detail for event in state.log)
    with pytest.raises(InvalidTransition):
        state.edit(proposal.id, "   ")


def test_edit_drops_citation_only_when_wording_changes():
    state = IntentState()
    item = state.add_confirmed("Bude to v Pythonu", quote="v Pythonu")
    state.edit(item.id, "  Bude to v Pythonu  ")
    assert item.quote == "v Pythonu"
    state.edit(item.id, "Bude to v JavaScriptu")
    assert item.quote is None
    assert state.log[-1].detail == "upraveno z: Bude to v Pythonu"


def test_confirmed_option_closes_the_open_point_it_answers():
    state = IntentState()
    question = state.add_open("Kde to poběží?")
    option = state.add_proposal("Lokálně na Windows", answers=question.id)
    other = state.add_proposal("Na serveru", answers=question.id)

    state.confirm(option.id)
    assert question.status is Status.REPLACED
    assert question.replaced_by == option.id
    assert other.status is Status.PROPOSED  # druhá možnost zůstává na uživateli


def test_rejecting_last_confirmed_answer_reopens_question():
    state = IntentState()
    point = state.add_open("Kde to poběží?")
    first = state.add_proposal("Lokálně", answers=point.id)
    second = state.add_proposal("Na serveru", answers=point.id)
    state.confirm(first.id)
    state.edit(second.id, "Na vlastním serveru")

    state.reject(first.id)
    assert point.status is Status.REPLACED and point.replaced_by == second.id
    state.reject(second.id)
    assert point.status is Status.OPEN and point.replaced_by is None
    assert state.askable() == [point]


@pytest.mark.parametrize("action", ["confirm", "edit", "direct"])
def test_answer_link_survives_replacing_a_confirmed_answer(action):
    state = IntentState()
    point = state.add_open("Jazyk skriptu")
    answer = state.add_confirmed("Python", replaces=point.id)
    if action == "direct":
        replacement = state.add_confirmed("JavaScript", replaces=answer.id)
    else:
        replacement = state.add_proposal("JavaScript", replaces=answer.id)
        if action == "confirm":
            state.confirm(replacement.id)
        else:
            state.edit(replacement.id, "TypeScript")

    assert point.status is Status.REPLACED and replacement.answers == point.id
    restored = IntentState.model_validate_json(state.model_dump_json())
    restored.reject(replacement.id)
    assert restored.get(point.id).status is Status.OPEN
    assert restored.get(point.id).replaced_by is None
    assert restored.get(answer.id).status is Status.REPLACED


def test_direct_replacement_for_pending_answer_closes_its_question():
    state = IntentState()
    point = state.add_open("Jazyk skriptu")
    proposal = state.add_proposal("Python", answers=point.id)
    answer = state.add_confirmed("Rust", replaces=proposal.id)
    assert point.status is Status.REPLACED and point.replaced_by == answer.id
    state.reject(answer.id)
    assert point.status is Status.OPEN


def test_change_of_mind_replaces_old_point():
    state = IntentState()
    old = state.add_confirmed("Bude to v Pythonu")
    new = state.add_confirmed("Bude to v JavaScriptu", replaces=old.id)

    assert old.status is Status.REPLACED and old.replaced_by == new.id
    assert [item.text for item in state.with_status(Status.CONFIRMED)] == ["Bude to v JavaScriptu"]
    with pytest.raises(InvalidTransition):
        state.add_confirmed("Bude to v Rustu", replaces=old.id)  # nahrazený bod už nejde nahradit


def test_rejected_proposal_cannot_come_back():
    state = IntentState()
    proposal = state.add_proposal("Mobilní aplikace")
    state.reject(proposal.id)

    with pytest.raises(InvalidTransition):
        state.add_proposal("  mobilní APLIKACE ")
    assert state.add_proposal("Webová aplikace").status is Status.PROPOSED


def test_duplicates_are_not_added_twice():
    state = IntentState()
    first = state.add_open("Jaký je rozpočet?")
    assert state.add_open("jaký je  rozpočet?") is first
    fact = state.add_confirmed("Počítá vstupenky", Kind.INTENT)
    state.register_progress()
    assert state.add_confirmed("Počítá vstupenky") is fact
    assert state.progress_this_turn is False  # zopakování není pokrok


def test_skip_and_dont_know_only_on_open_points():
    state = IntentState()
    question = state.add_open("Jaký je rozpočet?")
    proposal = state.add_proposal("Do 5 000 Kč")

    state.mark_dont_know(question.id)
    state.skip(question.id)
    assert question.dont_know and question.skipped
    assert state.askable() == []
    with pytest.raises(InvalidTransition):
        state.skip(proposal.id)


def test_progress_counts_only_user_changes():
    state = IntentState()
    state.add_open("Jaký je rozpočet?")
    state.add_proposal("Do 5 000 Kč")
    state.register_progress()
    assert state.stalled_turns == 1  # návrhy modelu samy o sobě pokrok nejsou

    state.reject("b2")
    state.register_progress()
    assert state.stalled_turns == 0
    assert state.turns_since_summary == 2


def test_state_survives_json_roundtrip():
    state = IntentState()
    state.add_confirmed("Počítá vstupenky", Kind.INTENT, quote="počítat lístky")
    state.set_depth(Depth.BRIEF)
    restored = IntentState.model_validate_json(state.model_dump_json())
    assert restored == state


def test_reusing_proposal_attaches_answer_without_counting_model_progress():
    state = IntentState()
    proposal = state.add_proposal("V Pythonu")
    point = state.add_open("Programovací jazyk")
    assert state.add_proposal("v  PYTHONU", answers=point.id) is proposal
    assert proposal.answers == point.id and not state.progress_this_turn
    state.confirm(proposal.id)
    assert point.status is Status.REPLACED and point.replaced_by == proposal.id


def test_same_wording_for_another_point_does_not_steal_original_binding():
    state = IntentState()
    first = state.add_open("Jazyk serveru")
    second = state.add_open("Jazyk skriptu")
    option = state.add_proposal("Python", answers=first.id)
    other = state.add_proposal("Python", answers=second.id)
    assert other.id != option.id and option.answers == first.id
    assert state.add_proposal("Python", answers=second.id) is other
    state.confirm(other.id)
    assert second.status is Status.REPLACED and first.status is Status.OPEN


@pytest.mark.parametrize("target", ["missing", "closed"])
def test_duplicate_proposal_still_validates_answer_target(target):
    state = IntentState()
    state.add_proposal("Python")
    point = state.add_open("Jazyk")
    if target == "closed":
        state.add_confirmed("Rust", replaces=point.id)
    before = state.model_dump()
    with pytest.raises(InvalidTransition):
        state.add_proposal("Python", answers="b99" if target == "missing" else point.id)
    assert state.model_dump() == before


def test_existing_confirmed_text_needs_new_consent_for_another_point():
    state = IntentState()
    old = state.add_confirmed("Python")
    point = state.add_open("Jazyk dalšího skriptu")
    state.register_progress()
    option = state.add_proposal("Python", answers=point.id)
    assert option.id != old.id and option.status is Status.PROPOSED
    assert point.status is Status.OPEN and not state.progress_this_turn
    state.confirm(option.id)
    assert point.status is Status.REPLACED


@pytest.mark.parametrize("user_action", ["confirm", "edit"])
def test_stale_pending_replacement_fails_before_changing_anything(user_action):
    state = IntentState()
    old = state.add_confirmed("Python")
    option = state.add_proposal("JavaScript", replaces=old.id)
    state.add_confirmed("Rust", replaces=old.id)
    before = state.model_dump()
    with pytest.raises(InvalidTransition):
        if user_action == "edit":
            state.edit(option.id, "TypeScript")
        else:
            state.confirm(option.id)
    assert state.model_dump() == before


def test_proposal_cannot_answer_and_replace_different_points_at_once():
    state = IntentState()
    point = state.add_open("Jazyk")
    old = state.add_confirmed("Python")
    before = state.model_dump()
    with pytest.raises(InvalidTransition):
        state.add_proposal("JavaScript", answers=point.id, replaces=old.id)
    assert state.model_dump() == before


def test_pending_replacement_can_reuse_unbound_proposal_and_be_edited_later():
    state = IntentState()
    old = state.add_confirmed("Python")
    option = state.add_proposal("JavaScript")
    assert state.add_proposal("JavaScript", replaces=old.id) is option
    assert state.add_proposal("JavaScript", replaces=old.id) is option
    state.confirm(option.id)
    state.edit(option.id, "TypeScript")
    assert old.status is Status.REPLACED and option.text == "TypeScript"


def test_same_text_replacement_does_not_link_proposal_to_itself():
    state = IntentState()
    old = state.add_proposal("Python")
    new = state.add_proposal("Python", replaces=old.id)
    assert new.id != old.id
    state.confirm(new.id)
    assert old.status is Status.REPLACED and new.status is Status.CONFIRMED
