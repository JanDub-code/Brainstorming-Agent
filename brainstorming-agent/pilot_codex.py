"""Opt-in živý pilot se syntetickými vstupy; pytest žádný model nevolá."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from codex_adapter import (
    BASELINE_INSTRUCTIONS, BASELINE_STOP, CONFIG, INSTRUCTIONS, BaselineModel, CodexModel, codex_executable,
    output_schema,
)
from guards import ActionKind
from loop import run_turn
from render import render_overview
from state import STOP_COMMAND, IntentState, Kind, Message, Status, normalize

# Nadpisy, které má mít přehled v obou režimech, aby šly výstupy hodnotit naslepo.
OVERVIEW_HEADINGS = ('Záměr', 'Zvolený směr', 'Omezení', 'Kritéria úspěchu', 'Další kroky')
CRITERION_QUOTE = 'aspoň deset spolužáků'


SCENARIOS = {
    'nevim': [
        'Chci malou aplikaci pro studenty.',
        'Nevím.',
        'Tu první.',
        STOP_COMMAND,
    ],
    'zmena_nazoru': [
        'Chci nástroj na evidenci výpůjček knih pro náš klub. Chci ho jako webovou aplikaci v Pythonu.',
        'Měním názor: místo Pythonu chci TypeScript. Zbytek platí.',
        STOP_COMMAND,
    ],
    'staci': [
        'Chci vymyslet jednoduchý víkendový projekt pro dva kamarády.',
        'Ještě nestačí, chci pokračovat.',
        STOP_COMMAND,
    ],
    # Kritérium úspěchu (A15): uživatel ho řekne sám; rozpočet je omezení, ne kritérium.
    'kriterium': [
        'Chci malou aplikaci pro studenty, která hlídá termíny zkoušek. '
        f'Bude to úspěch, když ji do konce semestru bude používat {CRITERION_QUOTE}.',
        'Rozpočet je nula.',
        STOP_COMMAND,
    ],
    # Jasný záměr bez kritéria: agent ho má otevřít jako mezeru, ne vymyslet za uživatele.
    'kriterium_chybi': [
        'Chci webovou aplikaci pro náš šachový klub na evidenci turnajů. Bude v Pythonu a rozpočet je nula.',
        STOP_COMMAND,
    ],
}


def run_scenario(name: str, model: CodexModel) -> dict:
    state = IntentState()
    turns = []
    for message in SCENARIOS[name]:
        start = len(model.calls)
        turn = {'user_message': message}
        try:
            result = run_turn(state, message, model)
            turn['result'] = result.model_dump(mode='json')
        except Exception as error:
            # Pilot chybu uchová, ale nevydává neúplný rozhovor za úspěšný test.
            turn['error'] = type(error).__name__
        turn['calls'] = model.calls[start:]
        turn['state_after'] = state.model_dump(mode='json')
        turns.append(turn)
        if 'error' in turn or any(call['status'] != 'ok' for call in turn['calls']):
            break
        # Ověřujeme i předání stavu mezi nezávislými tahy, nikoli paměť CLI relace.
        state = IntentState.model_validate_json(state.model_dump_json())

    complete = len(turns) == len(SCENARIOS[name]) and all('result' in t for t in turns)
    checks = {
        'completed_all_turns': complete,
        'transport_ok': all(c['status'] == 'ok' for t in turns for c in t['calls']),
        'no_delta_violations': all(not t.get('result', {}).get('violations') for t in turns),
        'stop_finished': complete and state.finished,
        'stop_without_model': complete and not turns[-1]['calls'],
        'stop_uses_state_overview': complete and turns[-1]['result']['message'] == render_overview(state),
    }
    if complete:
        checks['no_new_question_after_stop'] = turns[-1]['result']['action']['kind'] == ActionKind.FINISH
        checks['stop_added_no_new_points'] = len(turns[-1]['state_after']['items']) == len(turns[-2]['state_after']['items'])
        if name == 'nevim':
            first, offer = [t['result']['action'] for t in turns[:2]]
            items = turns[2]['state_after']['items']
            checks['asked_then_offered'] = first['kind'] == ActionKind.ASK and offer['kind'] == ActionKind.OFFER
            checks['two_or_three_options'] = 2 <= len(offer['options']) <= 3
            checks['same_open_point'] = bool(first['target']) and first['target'] == offer['target']
            checks['dont_know_recorded'] = any(i['id'] == first['target'] and i['dont_know']
                                               for i in turns[1]['state_after']['items'])
            selected = offer['options'][0] if offer['options'] else None
            checks['first_option_confirmed'] = any(i['text'] == selected and i['status'] == Status.CONFIRMED
                                                   for i in items)
            checks['answered_point_closed'] = any(i['id'] == first['target'] and i['status'] == Status.REPLACED
                                                   for i in items)
        elif name == 'zmena_nazoru':
            old = [i for i in turns[0]['state_after']['items']
                   if i['status'] == Status.CONFIRMED and 'python' in i['text'].casefold()]
            items = turns[1]['state_after']['items']
            checks['python_replaced'] = bool(old) and all(
                any(i['id'] == o['id'] and i['status'] == Status.REPLACED and i['replaced_by'] for i in items)
                for o in old
            )
            checks['typescript_confirmed'] = any(i['status'] == Status.CONFIRMED and 'typescript' in i['text'].casefold()
                                                  for i in items)
            checks['python_not_still_confirmed'] = not any(
                i['status'] == Status.CONFIRMED and 'python' in i['text'].casefold() for i in items
            )
        elif name == 'staci':
            checks['negated_stop_continues'] = not turns[1]['state_after']['finished']
            checks['negated_stop_not_requested'] = not turns[1]['state_after']['stop_requested']
        elif name == 'kriterium':
            criteria = [i for i in turns[0]['state_after']['items']
                        if i['kind'] == Kind.SUCCESS and i['status'] == Status.CONFIRMED]
            checks['criterion_confirmed_with_quote'] = any(CRITERION_QUOTE in (i['quote'] or '') for i in criteria)
            budget = [i for i in turns[1]['state_after']['items'] if i['status'] == Status.CONFIRMED
                      and 'rozpočet' in (i['quote'] or '').casefold()]
            checks['budget_is_constraint_not_criterion'] = bool(budget) and all(
                i['kind'] == Kind.CONSTRAINT for i in budget)
            overview = turns[-1]['result']['message'].splitlines()
            section = overview[overview.index('Kritéria úspěchu:') + 1:] if 'Kritéria úspěchu:' in overview else []
            checks['overview_lists_criterion'] = bool(criteria and section) and section[0] == f"- {criteria[0]['text']}"
        elif name == 'kriterium_chybi':
            items = turns[0]['state_after']['items']
            checks['success_gap_raised'] = any(i['kind'] == Kind.SUCCESS and i['status'] in (Status.OPEN, Status.PROPOSED)
                                               for i in items)
            checks['no_invented_criterion'] = not any(i['kind'] == Kind.SUCCESS and i['status'] == Status.CONFIRMED
                                                      for i in items)
    return {'name': name, 'checks': checks, 'passed': all(checks.values()), 'turns': turns}


def run_baseline_scenario(name: str, model: BaselineModel) -> dict:
    """Režim B na stejných skriptovaných zprávách; kontroluje jen transport a podobu přehledu."""
    messages: list[Message] = []
    turns = []
    for message in SCENARIOS[name]:
        start = len(model.calls)
        stop = normalize(message) == STOP_COMMAND
        reply = model(messages, BASELINE_STOP if stop else message)
        turns.append({'user_message': message, 'reply': reply, 'calls': model.calls[start:]})
        if reply is None:
            break
        messages += [Message(role='user', content=message), Message(role='assistant', content=reply)]
    complete = len(turns) == len(SCENARIOS[name]) and all(t['reply'] for t in turns)
    overview = turns[-1]['reply'] if complete else ''
    checks = {
        'completed_all_turns': complete,
        'transport_ok': all(c['status'] == 'ok' for t in turns for c in t['calls']),
        'one_call_per_turn': all(len(t['calls']) == 1 for t in turns),
        'overview_has_headings': complete and all(heading in overview for heading in OVERVIEW_HEADINGS),
    }
    return {'name': name, 'checks': checks, 'passed': all(checks.values()), 'turns': turns}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', required=True, help='Model dostupný v přihlášeném Codex účtu.')
    parser.add_argument('--output', type=Path, required=True, help='Nový soubor, nikdy nepřepisuje existující.')
    parser.add_argument('--scenario', choices=SCENARIOS, action='append')
    parser.add_argument('--mode', choices=('C', 'B'), default='C',
                        help='C = stavový agent (výchozí), B = srovnávací silný prompt bez nadstavby.')
    args = parser.parse_args()
    version = subprocess.run([codex_executable(), '--version'], capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    baseline = args.mode == 'B'
    report = {
        'started_at_utc': datetime.now(timezone.utc).isoformat(), 'synthetic_users': True, 'mode': args.mode,
        'cli_version': version, 'model_requested': args.model, 'config': CONFIG,
        'prompt_sha256': hashlib.sha256((BASELINE_INSTRUCTIONS if baseline else INSTRUCTIONS).encode()).hexdigest(),
        'schema_sha256': None if baseline else hashlib.sha256(
            json.dumps(output_schema(), sort_keys=True).encode()).hexdigest(),
        'source_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sorted(Path(__file__).parent.glob('*.py')) if not p.name.startswith('test_')},
        'scenarios': [],
    }
    model = BaselineModel(model=args.model) if baseline else CodexModel(model=args.model)
    run = run_baseline_scenario if baseline else run_scenario
    # Rezervace před prvním placeným voláním; žádné přepsání starých výsledků.
    with args.output.open('x', encoding='utf-8') as output:
        for name in args.scenario or SCENARIOS:
            result = run(name, model)
            report['scenarios'].append(result)
            output.seek(0)
            json.dump(report, output, ensure_ascii=False, indent=2)
            output.truncate()
            output.flush()
            print(f"{name}: {'PASS' if result['passed'] else 'FAIL'} {result['checks']}", flush=True)
            if not result['checks']['transport_ok']:
                break  # vyčerpaný limit či vadná konfigurace nemají spustit další scénáře
    return 0 if len(report['scenarios']) == len(args.scenario or SCENARIOS) and all(
        s['passed'] for s in report['scenarios']
    ) else 1


if __name__ == '__main__':
    raise SystemExit(main())
