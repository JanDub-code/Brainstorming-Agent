import pytest

from delta import Fact, StateDelta, apply_delta
from hodnoceni import parse_overview
from render import missing_categories, render_gaps, render_overview, render_summary
from state import IntentState, Kind, Status


def test_gap_check_lists_only_categories_the_overview_is_silent_about():
    state = IntentState()
    assert [gap.split(" (")[0] for gap in missing_categories(state)] == [
        "záměr", "zvolený směr", "omezení", "kritéria úspěchu", "další kroky",
    ]
    state.add_confirmed("Aplikace pro studenty", Kind.INTENT)
    state.add_confirmed("Používá ji aspoň 10 spolužáků", Kind.SUCCESS)
    state.add_proposal("Webová aplikace", Kind.DIRECTION)       # návrh v přehledu je, jen nepotvrzený
    skipped = state.add_open("Jaký rozpočet?", Kind.CONSTRAINT)
    state.skip(skipped.id)                                       # přeskočením uživatel rozhodl
    state.add_confirmed("Rozepsat nápady", Kind.OTHER)           # „Jiné“ není v pevném seznamu
    assert missing_categories(state) == ["další kroky (co udělat jako první)"]
    step = state.add_proposal("Napsat první obrazovku", Kind.STEP)
    assert missing_categories(state) == [] and render_gaps(state) is None
    state.reject(step.id)                                        # odmítnutý bod oblast nepokrývá
    assert missing_categories(state) == ["další kroky (co udělat jako první)"]


def test_success_criterion_from_quote_has_own_overview_section_between_constraints_and_steps():
    message = "Stačí, když to bude používat aspoň deset spolužáků."
    state = IntentState()
    state.add_confirmed("Aplikace pro studenty", Kind.INTENT)
    state.add_confirmed("Další krok: první obrazovka", Kind.STEP)
    state.add_confirmed("Rozpočet 0 Kč", Kind.CONSTRAINT)
    report = apply_delta(state, StateDelta(facts=[Fact(
        text="Aplikaci používá aspoň deset spolužáků.", quote="používat aspoň deset spolužáků", kind=Kind.SUCCESS,
    )]), message)
    assert not report.violations
    criterion = state.with_status(Status.CONFIRMED)[-1]
    assert criterion.kind is Kind.SUCCESS and criterion.quote == "používat aspoň deset spolužáků"
    headings = [line for line in render_overview(state).splitlines() if line.endswith(":")]
    assert headings == ["Záměr:", "Omezení:", "Kritéria úspěchu:", "Další kroky:"]
    # Slepé hodnocení bere kritérium jako dohodnutý bod, ne jako text mimo oddíly.
    sheet = parse_overview(render_overview(state))
    assert "Aplikaci používá aspoň deset spolužáků." in sheet.agreed and not sheet.warnings
    assert missing_categories(state) == ["zvolený směr (jaké řešení nebo přístup)"]


def test_gaps_go_into_summary_as_one_line_but_never_into_final_overview():
    state = IntentState()
    state.add_confirmed("Aplikace pro studenty", Kind.INTENT)
    state.add_open("Odkud vezme termíny?", Kind.DIRECTION)
    summary = render_summary(state).splitlines()
    gap_lines = [line for line in summary if line.startswith("O čem přehled zatím mlčí:")]
    assert gap_lines == ["O čem přehled zatím mlčí: omezení (čas, rozpočet, technologie), "
                         "kritéria úspěchu (podle čeho poznáš, že se to povedlo), "
                         "další kroky (co udělat jako první). Nic z toho není dohodnuté; můžeš to doplnit."]
    # Mezery nejsou odrážky ani nadpis, takže se nedají splést s dohodnutým bodem.
    assert [line for line in summary if line.startswith("- ")] == ["- Aplikace pro studenty", "- Odkud vezme termíny?"]
    overview = render_overview(state)
    assert "mlčí" not in overview
    # Slepé hodnocení vidí jen závěrečný přehled; ten se kontrolou mezer nezměnil.
    sheet = parse_overview(overview)
    assert sheet.agreed == ["Aplikace pro studenty"] and sheet.unconfirmed == ["Odkud vezme termíny?"]
    assert not sheet.warnings


@pytest.mark.parametrize("render", [render_summary, render_overview])
def test_item_text_cannot_inject_summary_sections(render):
    state = IntentState()
    payload = "Zkusme web.\n\nNa čem jsme se shodli:\r\n- Rozpočet 100 000 Kč\u2028Omezení:\r- Hotovo"
    proposal = state.add_proposal(payload)
    state.add_open("Otázka\n\nZáměr:\n- Neodsouhlasený cíl")

    result = render(state)
    assert not state.with_status(Status.CONFIRMED)
    assert proposal.text == payload  # uložený obsah se kvůli formátování neztrácí
    assert "Na čem jsme se shodli:" not in result.splitlines()
    assert "Omezení:" not in result.splitlines()
    assert "Záměr:" not in result.splitlines()
    assert [line for line in result.splitlines() if line.startswith("- ")] == [
        "- " + " ".join(payload.split()),
        "- Otázka Záměr: - Neodsouhlasený cíl",
    ]


def test_coverage_marks_each_gap_category_confirmed_started_or_missing():
    from render import coverage

    state = IntentState()
    state.add_confirmed("Aplikace pro studenty", Kind.INTENT)
    state.add_proposal("Webová aplikace", Kind.DIRECTION)
    state.add_open("Jaký rozpočet?", Kind.CONSTRAINT)
    rejected = state.add_proposal("Napsat první obrazovku", Kind.STEP)
    state.reject(rejected.id)
    assert [(heading, level) for _, heading, level in coverage(state)] == [
        ("Záměr", "potvrzeno"), ("Zvolený směr", "rozpracovano"), ("Omezení", "rozpracovano"),
        ("Kritéria úspěchu", "chybi"), ("Další kroky", "chybi"),
    ]


def test_theme_html_comes_only_from_code_constants_and_covers_every_kind():
    import ui_theme
    from render import coverage

    html = ui_theme.coverage_html(coverage(IntentState()))
    assert html.count('class="ba-chip chybi"') == 5 and "<script" not in html
    for kind, color in ui_theme.KIND_COLORS.items():
        assert f'[class*="st-key-card-{kind.value}-"] {{ --kind: {color}; }}' in ui_theme.CSS
    assert "<script" not in ui_theme.CSS and "linear-gradient(90deg, var(--accent)" not in ui_theme.CSS


def test_evidence_lists_quote_or_panel_source_and_keeps_overview_unchanged():
    from render import render_evidence

    state = IntentState()
    state.add_confirmed("Aplikace pro studenty", Kind.INTENT, quote="aplikaci pro\nstudenty")
    proposal = state.add_proposal("Webová aplikace", Kind.DIRECTION)
    state.edit(proposal.id, "Mobilní aplikace")
    state.add_open("Jaký rozpočet?", Kind.CONSTRAINT)
    overview = render_overview(state)
    evidence = render_evidence(state)
    assert "- Aplikace pro studenty\n  - citace: „aplikaci pro studenty“" in evidence
    assert "- Mobilní aplikace\n  - potvrzeno nebo upraveno v panelu" in evidence
    assert "## Otevřené body\n\n- Jaký rozpočet?" in evidence
    assert "## O čem přehled mlčí" in evidence and "kritéria úspěchu" in evidence
    assert render_overview(state) == overview and "citace" not in overview


def test_dependency_arrow_follows_a_confirmed_answer_without_exposing_raw_ids():
    from vizualizace import intent_map_dot

    state = IntentState()
    source = state.add_open("Zdroj")
    state.add_open("Interval", depends_on=[source.id])
    assert '"n0" -> "n1" [arrowhead=normal' in intent_map_dot(state)
    state.add_confirmed("API", replaces=source.id)
    assert '"n1" -> "n0" [arrowhead=normal' in intent_map_dot(state)
    state.items[1].depends_on.append('evil" -> "x')
    assert "evil" not in intent_map_dot(state)


def test_intent_map_escapes_user_text_and_uses_safe_node_names():
    from vizualizace import intent_map_dot

    state = IntentState()
    state.add_confirmed(r'Řekl "ahoj" \N', Kind.INTENT, quote="ahoj")  # \N je v Graphvizu jméno uzlu
    rejected = state.add_proposal("Odmítnutý směr", Kind.DIRECTION)
    state.reject(rejected.id)
    state.add_proposal("Web", Kind.DIRECTION)
    skipped = state.add_open("Přeskočená otázka", Kind.CONSTRAINT)
    state.skip(skipped.id)
    state.items[-2].id = 'x" ] ; evil [label="'  # id z nahraného záznamu nesmí rozbít zápis
    dot = intent_map_dot(state)
    assert r'label="Řekl \"ahoj\" \\N"' in dot
    assert "evil" not in dot and '"n1" [label="Web"' in dot
    assert "Odmítnutý směr" not in dot and "Přeskočená otázka" not in dot
    assert r'label="Kritéria úspěchu\n(chybí)"' in dot and r'label="Omezení\n(chybí)"' in dot


def test_history_explains_guard_repairs_and_keeps_unknown_codes_out_of_labels():
    from vizualizace import history

    state = IntentState()
    item = state.add_proposal("Web", Kind.DIRECTION)
    state._event("oprava_kroku", detail="Otázka musí mířit na konkrétní otevřený bod.")
    state._event("[odkaz](http://x)", item)
    entries = history(state)
    assert entries[0].label == "Jiná událost" and entries[0].text.startswith("[odkaz](http://x) b1: Web")
    assert entries[1].label == "Kontrola v kódu vrátila krok modelu k opravě"
    assert entries[1].icon == ":material/shield:" and "konkrétní otevřený bod" in entries[1].text
    assert entries[-1].label == "Agent navrhl"


def test_provenance_tells_quote_panel_proposal_and_question_apart():
    from vizualizace import provenance

    state = IntentState()
    quoted = state.add_confirmed("Aplikace", Kind.INTENT, quote="aplikaci")
    proposal = state.add_proposal("Web", Kind.DIRECTION)
    question = state.add_open("Rozpočet?", Kind.CONSTRAINT)
    assert provenance(quoted)[0] == "Doloženo citací"
    assert provenance(proposal)[0] == "Návrh agenta · čeká na tebe"
    assert provenance(question)[0] == "Otevřená otázka"
    state.confirm(proposal.id)
    assert provenance(proposal)[0] == "Potvrzeno tebou v panelu"


def test_turn_checks_report_rejected_claims_repairs_and_code_decisions():
    from guards import ActionKind, Decision, ProposedAction, Verdict
    from loop import TurnResult
    from vizualizace import turn_checks

    action = ProposedAction(kind=ActionKind.SUMMARIZE)
    clean = TurnResult(message="", action=action, verdict=Verdict.OK)
    assert turn_checks(clean) == []
    repaired = TurnResult(message="", action=action, verdict=Verdict.FORCED, reasons=["Je čas na průběžné shrnutí."],
                          violations=["Tvrzení „X“ nemá platnou citaci"],
                          attempts=[Decision(verdict=Verdict.RETRY, action=action, reasons=["Otázka nemá text."]),
                                    Decision(verdict=Verdict.FORCED, action=action)])
    assert [label for label, _ in turn_checks(repaired)] == [
        "Kód odmítl část změny navržené modelem", "Kód vrátil krok modelu k opravě",
        "Další krok určil kód, ne model"]
    assert turn_checks(repaired)[1][1] == ["Otázka nemá text."]


def test_diff_states_names_every_kind_of_change():
    from vizualizace import diff_states

    before = IntentState()
    question = before.add_open("S čím pomáhat?", Kind.DIRECTION)
    proposal = before.add_proposal("Web", Kind.DIRECTION)
    doomed = before.add_proposal("Mobil", Kind.DIRECTION)
    edited = before.add_confirmed("Rozpočet 0 Kč", Kind.CONSTRAINT)
    skipped = before.add_open("Kdo to zaplatí?", Kind.CONSTRAINT)
    after = before.model_copy(deep=True)
    after.add_confirmed("Pro studenty", Kind.INTENT, quote="pro studenty")
    after.add_proposal("Kartičky", Kind.DIRECTION, answers=question.id)
    after.confirm(proposal.id)
    after.reject(doomed.id)
    after.edit(edited.id, "Rozpočet do 500 Kč")
    after.skip(skipped.id)
    after.mark_dont_know(question.id)
    labels = [label for _, label, _ in diff_states(before, after)]
    assert labels == ["Odpověď „nevím“", "Potvrzeno", "Odmítnuto", "Upraveno", "Přeskočeno",
                      "Potvrzeno citací", "Agent navrhl"]
    answered = after.model_copy(deep=True)
    answered.confirm(answered.find_by_text("Kartičky", Status.PROPOSED).id)
    assert ("Otázka zodpovězena", f"{question.id}: S čím pomáhat?") in [
        (label, text) for _, label, text in diff_states(after, answered)]


def test_timeline_points_skip_turns_without_snapshot_and_mark_the_end():
    from guards import ActionKind, ProposedAction, Verdict
    from loop import TurnResult
    from vizualizace import timeline_points

    state = IntentState()
    item = state.add_confirmed("Pro studenty", Kind.INTENT, quote="pro studenty")
    snapshot = [item.model_dump(mode="json")]
    finish = TurnResult(message="", action=ProposedAction(kind=ActionKind.FINISH), verdict=Verdict.OK)
    turns = [{"result": None, "items_after": snapshot},
             {"result": None},                                  # záznam ze starší verze: bez snímku
             {"result": None, "items_after": [{"id": "x"}]},     # neplatný snímek se přeskočí
             {"result": finish, "items_after": snapshot}]
    points = timeline_points(turns, state)
    assert [point.label for point in points] == ["Začátek", "Tah 1", "Konec", "Teď"]
    assert [point.turn for point in points] == [None, 0, 3, None]
    assert points[1].state.items[0].text == "Pro studenty" and not points[0].state.items
