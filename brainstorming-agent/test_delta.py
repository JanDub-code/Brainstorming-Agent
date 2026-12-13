import unicodedata

import pytest
from pydantic import ValidationError

from delta import Fact, OpenPoint, Proposal, StateDelta, TextDecision, apply_delta, quote_in_message
from state import IntentState, Kind, Origin, Status

MESSAGE = "Potřebuju počítat lístky, teď to dělám ručně a chybuju."


def test_bad_prerequisites_cannot_create_cycles_overwrite_ids_or_turn_a_proposal_into_a_decision():
    state = IntentState()
    first = state.add_open("Přístup")
    proposed = state.add_proposal("Zřejmě máme API")
    report = apply_delta(state, StateDelta(open_points=[
        OpenPoint(text="Navazující", ref="druhy", depends_on=[first.id]),
        OpenPoint(text="Přístup", depends_on=["druhy"]),
        OpenPoint(text="Neznámý", depends_on=["chybi"]),
        OpenPoint(text="Nepotvrzený", depends_on=[proposed.id]),
        OpenPoint(text="Sám na sebe", ref="ja", depends_on=["ja"]),
        OpenPoint(text="Záměna", ref=first.id),
        OpenPoint(text="Záměna", ref="druhy"),
    ], proposals=[Proposal(text="Každý den", answers="druhy")]), "")
    assert len(report.violations) == 7
    assert report.refs == {"druhy": "b3"} and len(state.items) == 3
    assert state.ready_point_ids() == [first.id] and not first.depends_on


def test_quote_must_be_verbatim():
    assert quote_in_message("počítat lístky", MESSAGE)
    assert quote_in_message("„POČÍTAT   lístky.“", MESSAGE)  # velikost písmen a mezery nevadí
    assert not quote_in_message("počítat vstupenky", MESSAGE)
    assert not quote_in_message("", MESSAGE)
    assert not quote_in_message("a", MESSAGE)


@pytest.mark.parametrize("quote, message", [
    ("chci aplikaci v Pythonu", "Rozhodně nechci aplikaci v Pythonu."),  # zápor je součást slova
    ("mám rozpočet", "Nemám rozpočet."),
    ("teď to dělám ruč", MESSAGE),  # konec citace uprostřed slova
    ("100 Kč", "Rozpočet je 1100 Kč."),  # číslo uvnitř čísla
])
def test_quote_must_consist_of_whole_words(quote, message):
    assert not quote_in_message(quote, message)


def test_whole_word_quotes_still_match_including_punctuation_at_edges():
    message = "Rozhodně nechci aplikaci v Pythonu. Rozpočet je 1100 Kč (max.)."
    assert quote_in_message("nechci aplikaci v Pythonu", message)
    assert quote_in_message("„1100 Kč“", message)
    assert quote_in_message("Kč (max.)", message)  # konec citace není písmeno, hranice slova se tam nehlídá


RESERVED = "Hm, ano, ale ne nula — spíš 500 Kč."


def test_single_word_quote_only_counts_as_the_whole_message():
    assert not quote_in_message("ano", RESERVED)
    assert not quote_in_message("TypeScript", "Měním názor: místo Pythonu chci TypeScript.")
    assert quote_in_message("chci TypeScript", "Měním názor: místo Pythonu chci TypeScript.")
    assert quote_in_message("Ano", "Ano.")
    assert quote_in_message("„jo“", "  Jo!  ")


def test_short_fact_quote_from_longer_message_becomes_proposal():
    state = IntentState()
    report = apply_delta(state, StateDelta(facts=[Fact(text="V TypeScriptu", quote="TypeScript")]),
                         "Měním názor: místo Pythonu chci TypeScript.")
    assert state.items[0].status is Status.PROPOSED
    assert len(report.violations) == 1


@pytest.mark.parametrize("quote", ["ano", "ano, ale", "ano, ale ne nula"])
def test_confirmation_with_reservation_stays_a_proposal(quote):
    state = IntentState()
    budget = state.add_proposal("Rozpočet 0 Kč", Kind.CONSTRAINT)
    report = apply_delta(state, StateDelta(confirmations=[TextDecision(item_id=budget.id, quote=quote)]), RESERVED)

    assert budget.status is Status.PROPOSED
    assert len(report.violations) == 1
    assert not state.progress_this_turn


@pytest.mark.parametrize("message, quote, confirmed", [
    ("Ale jo, beru tu první.", "beru tu první", True),  # „ale jo“ před citací je souhlas
    ("Tu první.", "Tu první", True),
    ("Beru tu první, ale bez rozpočtu.", "Beru tu první", False),  # opatrně: nechá klik v panelu
    ("Beru tu první, jenže až v létě.", "Beru tu první", False),
])
def test_reservation_after_the_quote_blocks_only_text_confirmation(message, quote, confirmed):
    state = IntentState()
    first = state.add_proposal("Hlídání termínů")
    apply_delta(state, StateDelta(confirmations=[TextDecision(item_id=first.id, quote=quote)]), message)
    assert (first.status is Status.CONFIRMED) is confirmed


def test_rejection_with_reservation_still_rejects():
    state = IntentState()
    mobile = state.add_proposal("Mobilní aplikace")
    report = apply_delta(state, StateDelta(rejections=[TextDecision(item_id=mobile.id, quote="Mobil ne")]),
                         "Mobil ne, ale web by šel.")
    assert mobile.status is Status.REJECTED
    assert report.violations == []


def test_decomposed_diacritics_match_composed_message():
    message = unicodedata.normalize("NFC", "Chci rychlé řešení bez přihlašování.")
    quote = unicodedata.normalize("NFD", "rychlé řešení")
    assert quote != "rychlé řešení"  # opravdu jiný zápis týchž písmen
    assert quote_in_message(quote, message)
    state = IntentState()
    state.add_proposal(unicodedata.normalize("NFD", "Bez přihlašování"))
    assert state.find_by_text("bez přihlašování", Status.PROPOSED) is not None


def test_negated_message_cannot_confirm_the_opposite_claim():
    state = IntentState()
    delta = StateDelta(facts=[Fact(text="Uživatel chce aplikaci v Pythonu", quote="chci aplikaci v Pythonu")])
    report = apply_delta(state, delta, "Rozhodně nechci aplikaci v Pythonu.")

    assert state.with_status(Status.CONFIRMED) == []
    assert state.items[0].status is Status.PROPOSED
    assert len(report.violations) == 1


def test_fact_with_real_quote_is_confirmed():
    state = IntentState()
    delta = StateDelta(facts=[Fact(text="Chce počítat lístky", quote="počítat lístky", kind=Kind.INTENT)])
    report = apply_delta(state, delta, MESSAGE)

    assert report.violations == []
    item = state.items[0]
    assert (item.status, item.origin, item.quote) == (Status.CONFIRMED, Origin.USER, "počítat lístky")
    assert state.progress_this_turn


def test_fact_with_invented_quote_becomes_proposal():
    state = IntentState()
    delta = StateDelta(facts=[Fact(text="Chce to v Pythonu", quote="napiš to v Pythonu")])
    report = apply_delta(state, delta, MESSAGE)

    item = state.items[0]
    assert (item.status, item.origin) == (Status.PROPOSED, Origin.MODEL)
    assert len(report.violations) == 1
    assert not state.progress_this_turn


def test_model_cannot_set_status_directly():
    with pytest.raises(ValidationError):
        Proposal.model_validate({"text": "Webová aplikace", "status": "potvrzeno"})
    with pytest.raises(ValidationError):
        StateDelta.model_validate({"confirmed": ["Webová aplikace"]})


def test_text_confirmation_and_rejection_need_a_quote():
    state = IntentState()
    web = state.add_proposal("Webová aplikace")
    mobile = state.add_proposal("Mobilní aplikace")
    message = "Web jo, mobil ne."

    delta = StateDelta(
        confirmations=[TextDecision(item_id=web.id, quote="Web jo")],
        rejections=[TextDecision(item_id=mobile.id, quote="mobil rozhodně nechci")],
    )
    report = apply_delta(state, delta, message)

    assert web.status is Status.CONFIRMED
    assert mobile.status is Status.PROPOSED  # citace ve zprávě není
    assert len(report.violations) == 1


def test_text_confirmation_of_open_point_is_refused():
    state = IntentState()
    question = state.add_open("Jaký je rozpočet?")
    report = apply_delta(state, StateDelta(confirmations=[TextDecision(item_id=question.id, quote="jo")]), "jo")
    assert question.status is Status.OPEN
    assert len(report.violations) == 1


def test_answer_replaces_open_point_and_change_of_mind_replaces_fact():
    state = IntentState()
    question = state.add_open("V čem to má být napsané?")
    apply_delta(state, StateDelta(facts=[Fact(text="V Pythonu", quote="v Pythonu", replaces=question.id)]),
                "Asi v Pythonu.")
    python = state.find_by_text("V Pythonu", Status.CONFIRMED)
    assert question.status is Status.REPLACED and question.replaced_by == python.id

    apply_delta(state, StateDelta(facts=[Fact(text="V JavaScriptu", quote="radši JavaScript", replaces=python.id)]),
                "Vlastně radši JavaScript.")
    assert python.status is Status.REPLACED
    assert [item.text for item in state.with_status(Status.CONFIRMED)] == ["V JavaScriptu"]


def test_same_confirmed_words_can_answer_two_points_independently():
    state = IntentState()
    server = state.add_open("Jazyk serveru")
    script = state.add_open("Jazyk skriptu")
    for point, quote in ((server, "server v Pythonu"), (script, "skript taky v Pythonu")):
        report = apply_delta(state, StateDelta(facts=[Fact(text="V Pythonu", quote=quote, replaces=point.id)]),
                             quote)
        assert not report.violations

    first, second = state.with_status(Status.CONFIRMED)
    assert server.replaced_by == first.id and first.quote == "server v Pythonu"
    assert script.replaced_by == second.id and second.quote == "skript taky v Pythonu"
    state.reject(second.id)
    assert script.status is Status.OPEN and server.status is Status.REPLACED
    assert first.status is Status.CONFIRMED


def test_unverified_answer_stays_linked_to_its_open_point():
    state = IntentState()
    question = state.add_open("V čem to má být napsané?")
    apply_delta(state, StateDelta(facts=[Fact(text="V Pythonu", quote="chci Python", replaces=question.id)]), "Nevím.")

    proposal = state.find_by_text("V Pythonu", Status.PROPOSED)
    assert proposal.answers == question.id and question.status is Status.OPEN
    state.confirm(proposal.id)  # až uživatel návrh schválí, otevřený bod se uzavře
    assert question.status is Status.REPLACED


def test_rejected_proposal_is_not_reintroduced():
    state = IntentState()
    state.reject(state.add_proposal("Mobilní aplikace").id)
    report = apply_delta(state, StateDelta(proposals=[Proposal(text="Mobilní aplikace")]), "Co dál?")
    assert state.with_status(Status.PROPOSED) == []
    assert len(report.violations) == 1


def test_refs_let_a_proposal_point_at_a_new_open_point():
    state = IntentState()
    delta = StateDelta(
        open_points=[OpenPoint(text="Kde to poběží?", ref="n1")],
        proposals=[Proposal(text="Lokálně", answers="n1")],
    )
    report = apply_delta(state, delta, "Chci aplikaci.")
    question = state.find_by_text("Kde to poběží?", Status.OPEN)
    assert report.refs == {"n1": question.id}
    assert state.find_by_text("Lokálně", Status.PROPOSED).answers == question.id


def test_model_cannot_request_stop_via_delta():
    with pytest.raises(ValidationError, match="stop_quote"):
        StateDelta.model_validate({"stop_quote": "stačí"})


def test_dont_know_marks_open_point():
    state = IntentState()
    question = state.add_open("Jaký je rozpočet?")
    report = apply_delta(state, StateDelta(dont_know=[question.id, "b99"]), "Nevím.")
    assert question.dont_know
    assert len(report.violations) == 1  # neznámý bod


def test_dont_know_accepts_ref_of_open_point_created_in_the_same_turn():
    # Živý průchod 30. 11.: „Nevím, s čím…“ v první zprávě. Model založil otevřený bod s ref „pomoc“
    # a stejný ref dal do dont_know. Kód ho dřív odmítl („Neznámý bod 'pomoc'“) a „nevím“ se ztratilo.
    state = IntentState()
    delta = StateDelta(open_points=[OpenPoint(text="S čím má aplikace pomáhat?", kind=Kind.DIRECTION, ref="pomoc")],
                       dont_know=["pomoc", "neexistuje"])
    report = apply_delta(state, delta, "Chci aplikaci pro studenty. Nevím, s čím přesně má pomáhat.")
    point = state.with_status(Status.OPEN)[0]
    assert point.dont_know and report.refs == {"pomoc": point.id}
    assert report.violations == ["Neznámý bod 'neexistuje'."]  # neznámý ref či id se dál odmítá


def test_dont_know_on_a_new_point_blocks_asking_it_again_in_the_next_turn():
    from guards import ActionKind, ProposedAction, decide

    state = IntentState()
    report = apply_delta(state, StateDelta(open_points=[OpenPoint(text="S čím pomáhat?", ref="pomoc")],
                                           dont_know=["pomoc"]), "Nevím, s čím má pomáhat.")
    asked = decide(state, ProposedAction(kind=ActionKind.ASK, text="S čím má pomáhat?", target="pomoc",
                                         what_changes="Určí hlavní funkci aplikace."), report.refs)
    assert asked.verdict == "oprava" and any("nevím" in reason for reason in asked.reasons)
    offered = decide(state, ProposedAction(kind=ActionKind.OFFER, text="Vyber:", target="pomoc",
                                           options=["Termíny", "Kartičky"]), report.refs)
    assert offered.verdict == "ok"


@pytest.mark.parametrize("user_action", ["confirm", "edit", "reject"])
def test_unverified_change_of_mind_keeps_replacement_until_user_decides(user_action):
    state = IntentState()
    old = state.add_confirmed("Bude v Pythonu", Kind.CONSTRAINT)
    state.register_progress()
    report = apply_delta(state, StateDelta(facts=[Fact(
        text="Bude v JavaScriptu", quote="Použij JavaScript", replaces=old.id,
        kind=Kind.CONSTRAINT,
    )]), "Vlastně radši JavaScript.")

    proposal = state.with_status(Status.PROPOSED)[0]
    assert report.violations and not state.progress_this_turn
    assert proposal.replaces == old.id and proposal.answers is None
    assert old.status is Status.CONFIRMED
    state = IntentState.model_validate_json(state.model_dump_json())
    if user_action == "edit":
        state.edit(proposal.id, "Bude v TypeScriptu")
    else:
        getattr(state, user_action)(proposal.id)

    if user_action == "reject":
        assert state.get(old.id).status is Status.CONFIRMED
        assert state.get(proposal.id).status is Status.REJECTED
    else:
        assert state.get(old.id).status is Status.REPLACED
        assert state.get(old.id).replaced_by == proposal.id
        assert [i.id for i in state.with_status(Status.CONFIRMED)] == [proposal.id]


def test_quoted_confirmation_also_applies_pending_replacement():
    state = IntentState()
    old = state.add_confirmed("V Pythonu")
    apply_delta(state, StateDelta(facts=[Fact(text="V JavaScriptu", quote="chci JS", replaces=old.id)]), "Nevím.")
    proposal = state.with_status(Status.PROPOSED)[0]
    report = apply_delta(state, StateDelta(confirmations=[TextDecision(item_id=proposal.id, quote="jo")]), "jo")
    assert not report.violations
    assert old.status is Status.REPLACED and old.replaced_by == proposal.id


def test_unverified_replacement_with_unknown_target_is_not_silently_detached():
    state = IntentState()
    report = apply_delta(state, StateDelta(facts=[Fact(text="V Pythonu", quote="chci Python", replaces="b99")]), "Nevím.")
    assert state.items == []
    assert any("b99" in violation for violation in report.violations)


def test_model_can_propose_a_replacement_without_claiming_user_agreement():
    state = IntentState()
    old = state.add_confirmed("V Pythonu")
    state.register_progress()
    report = apply_delta(state, StateDelta(proposals=[Proposal(text="V JavaScriptu", replaces=old.id)]), "Co jiného?")
    assert not report.violations and not state.progress_this_turn
    assert old.status is Status.CONFIRMED
    state.confirm(state.with_status(Status.PROPOSED)[0].id)
    assert old.status is Status.REPLACED
