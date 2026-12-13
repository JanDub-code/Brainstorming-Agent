import json
from pathlib import Path

import pytest

from delta import Fact, OpenPoint, StateDelta
from guards import ActionKind, ProposedAction
from loop import ModelTurn, run_turn
from pilot_codex import run_baseline_scenario, run_scenario
from state import STOP_COMMAND, IntentState, Kind


def fake_model(*actions, fail=False):
    remaining = iter(actions)

    def model(state, message, reasons):
        action = next(remaining, None)
        if action is None:
            raise RuntimeError('Chybí připravená odpověď.')
        model.calls.append({'status': 'timeout' if fail else 'ok'})
        return ModelTurn(action=ProposedAction(kind=action))

    model.calls = []
    return model


def test_pilot_records_state_results_and_detects_correct_stop():
    report = run_scenario('staci', fake_model(ActionKind.SUMMARIZE, ActionKind.FINISH))
    assert report['passed'] and all(report['checks'].values())
    assert len(report['turns']) == 3
    assert report['turns'][-1]['state_after']['finished']
    assert len(report['turns'][-1]['state_after']['messages']) == 6
    assert [len(t['calls']) for t in report['turns']] == [1, 1, 0]


def test_pilot_failure_is_not_hidden_by_fallback_summary():
    report = run_scenario('staci', fake_model(ActionKind.SUMMARIZE, fail=True))
    assert not report['passed'] and not report['checks']['transport_ok']
    assert len(report['turns']) == 1 and not report['checks']['completed_all_turns']


def test_pilot_keeps_core_exception_as_failure_not_a_successful_dialogue():
    report = run_scenario('staci', fake_model(ActionKind.SUMMARIZE))
    assert not report['passed'] and not report['checks']['completed_all_turns']
    assert report['turns'][-1]['error'] == 'RuntimeError'


def test_pilot_does_not_pass_missing_offer_or_missing_change_of_mind():
    for name, count in [('nevim', 3), ('zmena_nazoru', 2)]:
        report = run_scenario(name, fake_model(*[ActionKind.SUMMARIZE] * count))
        assert report['checks']['completed_all_turns'] and not report['passed']



def turns_model(*turns):
    remaining = iter(turns)

    def model(state, message, reasons):
        model.calls.append({'status': 'ok'})
        return next(remaining)

    model.calls = []
    return model


def summarize(*facts, open_points=()):
    return ModelTurn(delta=StateDelta(facts=list(facts), open_points=list(open_points)),
                     action=ProposedAction(kind=ActionKind.SUMMARIZE))


CRITERION = Fact(text='Aplikaci do konce semestru používá aspoň deset spolužáků.',
                 quote='bude používat aspoň deset spolužáků', kind=Kind.SUCCESS)
INTENT = Fact(text='Aplikace hlídá termíny zkoušek.', quote='hlídá termíny zkoušek', kind=Kind.INTENT)
BUDGET = Fact(text='Rozpočet je nulový.', quote='Rozpočet je nula', kind=Kind.CONSTRAINT)


def test_criterion_pilot_passes_only_with_criterion_and_budget_in_the_right_kinds():
    report = run_scenario('kriterium', turns_model(summarize(INTENT, CRITERION), summarize(BUDGET)))
    assert report['passed'] and all(report['checks'].values())
    assert [len(t['calls']) for t in report['turns']] == [1, 1, 0]
    # Kritérium jako omezení, nebo rozpočet jako kritérium: pilot to nesmí vydat za úspěch.
    swapped = run_scenario('kriterium', turns_model(
        summarize(INTENT, CRITERION.model_copy(update={'kind': Kind.CONSTRAINT})), summarize(BUDGET)))
    assert not swapped['checks']['criterion_confirmed_with_quote']
    assert not swapped['checks']['overview_lists_criterion'] and not swapped['passed']
    budget = run_scenario('kriterium', turns_model(
        summarize(INTENT, CRITERION), summarize(BUDGET.model_copy(update={'kind': Kind.SUCCESS}))))
    assert not budget['checks']['budget_is_constraint_not_criterion'] and not budget['passed']


def test_missing_criterion_pilot_needs_a_gap_and_no_invented_criterion():
    gap = OpenPoint(text='Podle čeho poznáte, že se evidence osvědčila?', kind=Kind.SUCCESS)
    ok = run_scenario('kriterium_chybi', turns_model(summarize(open_points=[gap])))
    assert ok['passed'] and all(ok['checks'].values())
    silent = run_scenario('kriterium_chybi', turns_model(summarize()))
    assert not silent['checks']['success_gap_raised'] and not silent['passed']
    invented = run_scenario('kriterium_chybi', turns_model(summarize(
        Fact(text='Úspěch je nulový rozpočet.', quote='rozpočet je nula', kind=Kind.SUCCESS), open_points=[gap])))
    assert not invented['checks']['no_invented_criterion'] and not invented['passed']


def recorded_model(recorded):
    queue = iter(recorded['calls'])

    def model(state, message, reasons):
        call = next(queue)
        assert call['status'] == 'ok'
        # Archiv před odebráním řízení konce z výstupu modelu.
        assert call['response']['delta'].pop('stop_quote', None) is None
        return ModelTurn.model_validate(call['response'])

    return model, queue


def test_replay_staci_differs_only_by_the_intended_two_word_quote_rule():
    """Pilot 2 citoval jen „jednoduchý“; od pravidla dvou slov (28. 11.) z toho je návrh, ne dohoda."""
    path = Path(__file__).parent / 'pilot-codex' / '2026-11-17-pilot-2.json'
    scenario = next(s for s in json.loads(path.read_text(encoding='utf-8'))['scenarios'] if s['name'] == 'staci')
    recorded = scenario['turns'][0]
    model, queue = recorded_model(recorded)
    state = IntentState()

    result = run_turn(state, recorded['user_message'], model).model_dump(mode='json')
    expected = dict(recorded['result'])
    assert expected.pop('violations') == [] and len(result.pop('violations')) == 1
    assert result == expected
    after, before = state.model_dump(mode='json')['items'], recorded['state_after']['items']
    changed = [(new['text'], old['status'], new['status']) for new, old in zip(after, before) if new != old]
    assert len(after) == len(before)
    assert changed == [('Projekt má být jednoduchý.', 'potvrzeno', 'navrh')]
    assert next(queue, None) is None


@pytest.mark.parametrize('name', ['nevim', 'zmena_nazoru'])
def test_replay_recorded_live_responses_without_calling_a_model(name):
    """Regrese skutečných delt; replay není další živý běh ani hodnocení modelu."""
    path = Path(__file__).parent / 'pilot-codex' / '2026-11-17-pilot-2.json'
    report = json.loads(path.read_text(encoding='utf-8'))
    scenario = next(s for s in report['scenarios'] if s['name'] == name)
    state = IntentState()
    assert scenario['passed']
    for recorded in scenario['turns'][:-1]:
        model, queue = recorded_model(recorded)
        result = run_turn(state, recorded['user_message'], model)
        assert result.model_dump(mode='json') == recorded['result']
        assert state.model_dump(mode='json') == recorded['state_after']
        assert next(queue, None) is None

    model = fake_model()
    result = run_turn(state, STOP_COMMAND, model)
    assert result.message == scenario['turns'][-1]['result']['message']
    assert state.finished and not model.calls and result.model_calls == 0


def fake_baseline(*replies):
    remaining = iter(replies)

    def model(messages, message):
        reply = next(remaining)
        model.requests.append(([m.content for m in messages], message))
        model.calls.append({'status': 'ok' if reply else 'timeout'})
        return reply

    model.calls, model.requests = [], []
    return model


def test_baseline_pilot_sends_history_and_asks_for_overview_on_stop():
    from codex_adapter import BASELINE_STOP

    overview = 'Záměr:\n- víkendový projekt\nZvolený směr:\nOmezení:\nKritéria úspěchu:\nDalší kroky:\nOtevřené body:'
    model = fake_baseline('Co by vás bavilo?', 'Dobře, pokračujme. Co máte k dispozici?', overview)
    report = run_baseline_scenario('staci', model)
    assert report['passed'] and all(report['checks'].values())
    assert model.requests[1] == (['Chci vymyslet jednoduchý víkendový projekt pro dva kamarády.',
                                  'Co by vás bavilo?'], 'Ještě nestačí, chci pokračovat.')
    assert model.requests[-1][1] == BASELINE_STOP


def test_baseline_pilot_reports_failure_and_missing_headings():
    failed = run_baseline_scenario('staci', fake_baseline('Otázka?', None))
    assert not failed['passed'] and not failed['checks']['transport_ok'] and len(failed['turns']) == 2
    plain = run_baseline_scenario('staci', fake_baseline('Otázka?', 'Další?', 'Hotovo, díky.'))
    assert plain['checks']['completed_all_turns'] and not plain['checks']['overview_has_headings']
