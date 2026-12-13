import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from codex_adapter import (
    BASELINE_INSTRUCTIONS, INSTRUCTIONS, MAX_HISTORY, BaselineModel, CodexModel, build_baseline_prompt,
    build_prompt, codex_executable, output_schema,
)
from delta import Fact, StateDelta
from guards import ActionKind, ProposedAction
from loop import ModelTurn, run_turn
from render import _KIND_HEADINGS
from state import IntentState, Kind, Message


def summary():
    return ModelTurn(action=ProposedAction(kind=ActionKind.SUMMARIZE))


def install_cli(monkeypatch, response=None, *, returncode=0, events=None, write=True):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if write:
            Path(command[command.index('--output-last-message') + 1]).write_text(
                response if response is not None else summary().model_dump_json(), encoding='utf-8',
            )
        if events is None:
            stdout = json.dumps({'type': 'turn.completed', 'usage': {
                'input_tokens': 120, 'cached_input_tokens': 50, 'output_tokens': 30,
            }}) + '\n'
        else:
            stdout = events
        return subprocess.CompletedProcess(command, returncode, stdout, 'private stderr')

    monkeypatch.setattr('codex_adapter.subprocess.run', fake_run)
    return calls


def test_schema_requires_all_fields_without_changing_pydantic_defaults():
    def check(node):
        if isinstance(node, dict):
            assert 'default' not in node
            if node.get('type') == 'object':
                assert node['additionalProperties'] is False
                assert set(node['required']) == set(node['properties'])
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)

    check(output_schema())
    assert ModelTurn.model_json_schema()['required'] == ['action']
    assert summary().delta == StateDelta()


def test_prompt_keeps_order_current_message_once_and_repair_context():
    state = IntentState(messages=[
        Message(role='user', content='Aplikaci'),
        Message(role='assistant', content='Vyber:', options=['Web', 'Mobil']),
    ])
    state.add_proposal('Web')  # skutečná položka diagnostického logu zůstává jen lokálně
    before = state.model_dump_json()
    payload = json.loads(build_prompt(state, 'Tu první.', ['Otázka se opakuje.']).split('\nDATA_JSON\n')[1])
    assert payload['state'] == state.model_dump(mode='json', exclude={'log'})
    assert payload['user_message'] == 'Tu první.'
    assert payload['repair_reasons'] == ['Otázka se opakuje.']
    assert state.model_dump_json() == before


def payload_of(prompt):
    return json.loads(prompt.split('\nDATA_JSON\n')[1])


def test_long_history_is_trimmed_but_keeps_items_and_the_question_being_answered():
    state = IntentState(messages=[
        Message(role='user' if i % 2 == 0 else 'assistant', content=f'zpráva {i}') for i in range(MAX_HISTORY + 6)
    ])
    for i in range(30):
        state.add_proposal(f'Návrh {i}')
    payload = payload_of(build_prompt(state, 'Ano, tu první.', []))
    assert payload['messages_omitted'] == 6
    assert len(payload['state']['messages']) == MAX_HISTORY
    assert payload['state']['messages'][-1]['content'] == f'zpráva {MAX_HISTORY + 5}'
    assert len(payload['state']['items']) == 30  # body se nikdy nezkracují
    assert len(state.messages) == MAX_HISTORY + 6  # stav aplikace zůstal celý


def test_short_history_is_sent_whole():
    state = IntentState(messages=[Message(role='user', content='Ahoj'), Message(role='assistant', content='Čau')])
    payload = payload_of(build_prompt(state, 'Dál', []))
    assert payload['messages_omitted'] == 0 and len(payload['state']['messages']) == 2


def test_instructions_state_the_enforced_quote_and_history_rules():
    assert f'posledních {MAX_HISTORY} zpráv' in INSTRUCTIONS
    assert 'aspoň dvě slova' in INSTRUCTIONS and 'celá zpráva' in INSTRUCTIONS
    assert 'Zápor ani výhradu' in INSTRUCTIONS and 'Souhlas s výhradou' in INSTRUCTIONS


def test_cli_uses_stdin_isolated_directory_chatgpt_auth_and_no_shell(monkeypatch):
    calls = install_cli(monkeypatch)
    monkeypatch.setenv('OPENAI_API_KEY', 'must-not-leak')
    monkeypatch.setenv('CODEX_API_KEY', 'must-not-leak-either')
    monkeypatch.setenv('CODEX_HOME', '/existing-login')
    model = CodexModel(model='test-model', timeout=12)
    state = IntentState()
    before = state.model_dump_json()
    result = model(state, 'Text $(touch /tmp/nope); --dangerously-bypass-approvals-and-sandbox', [])
    assert result == summary() and state.model_dump_json() == before
    command, kwargs = calls[0]
    assert command[:2] == [codex_executable(), 'exec'] and command[-1] == '-'
    for flag in ('--ephemeral', '--ignore-user-config', '--skip-git-repo-check', '--json'):
        assert flag in command
    assert command[command.index('--sandbox') + 1] == 'read-only'
    assert 'forced_login_method="chatgpt"' in command
    assert 'features.shell_tool=false' in command
    assert 'features.plugins=false' in command
    assert not any(c.startswith('model_providers.openai.') for c in command)
    assert 'Text $(' not in ' '.join(command)
    assert 'Text $(' in kwargs['input']
    assert not kwargs.get('shell', False) and kwargs['timeout'] == 12
    assert 'OPENAI_API_KEY' not in kwargs['env'] and 'CODEX_API_KEY' not in kwargs['env']
    assert kwargs['env']['CODEX_HOME'] == '/existing-login'
    assert not Path(kwargs['cwd']).exists()  # dočasné soubory uklizené i po úspěchu
    record = model.calls[0]
    assert record['status'] == 'ok' and record['returncode'] == 0
    assert record['usage']['output_tokens'] == 30
    assert record['response'] == summary().model_dump(mode='json')
    assert record['elapsed_seconds'] >= 0 and record['unexpected_items'] == []
    assert 'private stderr' not in json.dumps(record)


@pytest.mark.parametrize('response', ['not json', '{"action":{"kind":"shrnuti"},"injected":true}'])
def test_bad_model_output_falls_back_without_changing_state(monkeypatch, response):
    install_cli(monkeypatch, response=response)
    model = CodexModel(model='test-model')
    state = IntentState()
    assert model(state, 'Ahoj', []) == summary()
    assert state == IntentState()
    assert model.calls[0]['status'] == 'invalid_output'


@pytest.mark.parametrize('error', [subprocess.TimeoutExpired('codex', 1), FileNotFoundError('private path')])
def test_transport_exception_falls_back_once_and_is_logged(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr('codex_adapter.subprocess.run', fail)
    model = CodexModel(model='test-model')
    result = run_turn(IntentState(), 'Ahoj', model)
    assert result.action.kind is ActionKind.SUMMARIZE
    assert result.model_calls == len(model.calls) == 1
    assert model.calls[0]['status'] in ('timeout', 'io_error')
    assert 'private path' not in json.dumps(model.calls)


@pytest.mark.parametrize('model', [CodexModel(model='test-model'), BaselineModel(model='test-model')])
def test_unexpected_error_is_logged_as_failed_call_and_reraised(monkeypatch, model):
    def fail(*args, **kwargs):
        raise RuntimeError('private detail')
    monkeypatch.setattr('codex_adapter.subprocess.run', fail)
    with pytest.raises(RuntimeError):
        model(IntentState(), 'Ahoj', []) if isinstance(model, CodexModel) else model([], 'Ahoj')
    # Export nesmí ukázat neúspěšné volání jako „ok“; chybu dál hlásí aplikace.
    assert [call['status'] for call in model.calls] == ['unexpected_error']
    assert 'private detail' not in json.dumps(model.calls)


@pytest.mark.parametrize('returncode,write,status', [(1, True, 'exit_error'), (0, False, 'io_error')])
def test_failed_process_or_missing_output_is_not_reported_as_success(monkeypatch, returncode, write, status):
    untrusted = ModelTurn(delta=StateDelta(facts=[Fact(text='Nový bod', quote='Ahoj')]),
                          action=ProposedAction(kind=ActionKind.SUMMARIZE))
    install_cli(monkeypatch, response=untrusted.model_dump_json(), returncode=returncode, write=write)
    model = CodexModel(model='test-model')
    assert model(IntentState(), 'Ahoj', []) == summary()
    assert model.calls[0]['status'] == status


@pytest.mark.parametrize('events,status', [
    ('not json\n', 'invalid_output'),
    ('{}\n', 'invalid_output'),
    ('{"type":"turn.failed","error":{"message":"private"}}\n', 'invalid_output'),
    ('{"type":"item.completed","item":{"type":"command_execution"}}\n'
     '{"type":"turn.completed"}\n', 'unexpected_tool'),
])
def test_event_stream_must_complete_without_tools(monkeypatch, events, status):
    untrusted = ModelTurn(delta=StateDelta(facts=[Fact(text='Nový bod', quote='Ahoj')]),
                          action=ProposedAction(kind=ActionKind.SUMMARIZE))
    install_cli(monkeypatch, response=untrusted.model_dump_json(), events=events)
    model = CodexModel(model='test-model')
    assert model(IntentState(), 'Ahoj', []) == summary()
    assert model.calls[0]['status'] == status


def test_cli_warning_is_counted_but_not_confused_with_a_tool_or_failed_turn(monkeypatch):
    install_cli(monkeypatch, events='{"type":"item.completed","item":{"type":"error","message":"private"}}\n'
                                   '{"type":"turn.completed"}\n')
    model = CodexModel(model='test-model')
    assert model(IntentState(), 'Ahoj', []) == summary()
    assert model.calls[0]['status'] == 'ok' and model.calls[0]['diagnostic_items'] == 1
    assert 'private' not in json.dumps(model.calls)


@pytest.mark.parametrize('stall', [False, True])
def test_real_subprocess_with_fake_cli_checks_stdin_files_and_timeout(monkeypatch, tmp_path, stall):
    script = f'''import json, os, sys, time
from pathlib import Path
assert 'OPENAI_API_KEY' not in os.environ
prompt = sys.stdin.buffer.read().decode('utf-8')  # adaptér posílá UTF-8 nezávisle na locale konzole
assert 'Pokus přes stdin' in prompt
schema = json.loads(Path(sys.argv[sys.argv.index('--output-schema') + 1]).read_text())
assert schema['additionalProperties'] is False
if {stall!r}:
    # Na Windows ukončí timeout jen obal codex.cmd; uvolněné roury nenechají test čekat na sleep.
    os.close(1)
    os.close(2)
    time.sleep(10)
Path(sys.argv[sys.argv.index('--output-last-message') + 1]).write_text('{{"action":{{"kind":"shrnuti"}}}}')
print('{{"type":"turn.completed"}}')
'''
    if os.name == 'nt':  # npm na Windows instaluje obal .cmd, ne spustitelný soubor bez přípony
        (tmp_path / 'codex.py').write_text(script, encoding='utf-8')
        (tmp_path / 'codex.cmd').write_text(f'@"{sys.executable}" "%~dp0codex.py" %*\n', encoding='utf-8')
    else:
        executable = tmp_path / 'codex'
        executable.write_text(f'#!{sys.executable}\n' + script, encoding='utf-8')
        executable.chmod(0o700)
    monkeypatch.delenv('CODEX_BIN', raising=False)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    monkeypatch.setenv('OPENAI_API_KEY', 'do-not-forward')
    model = CodexModel(model='fake-model', timeout=0.2 if stall else 5)
    assert model(IntentState(), 'Pokus přes stdin', []) == summary()
    assert model.calls[0]['status'] == ('timeout' if stall else 'ok')


def test_codex_bin_overrides_path_lookup(monkeypatch, tmp_path):
    monkeypatch.setenv('CODEX_BIN', str(tmp_path / 'vlastni-codex'))
    monkeypatch.setenv('PATH', str(tmp_path))
    assert codex_executable() == str(tmp_path / 'vlastni-codex')


def test_missing_cli_keeps_plain_name_and_falls_back_as_io_error(monkeypatch, tmp_path):
    monkeypatch.delenv('CODEX_BIN', raising=False)
    monkeypatch.setenv('PATH', str(tmp_path))
    assert codex_executable() == 'codex'
    model = CodexModel(model='test-model')
    assert model(IntentState(), 'Ahoj', []) == summary()
    assert model.calls[0]['status'] == 'io_error'


@pytest.mark.skipif(os.name != 'nt', reason='npm obal .cmd existuje jen na Windows')
def test_windows_npm_shim_resolves_to_native_executable(monkeypatch, tmp_path):
    (tmp_path / 'codex.cmd').write_text('@echo off\n', encoding='utf-8')
    native = (tmp_path / 'node_modules' / '@openai' / 'codex' / 'node_modules' / '@openai' / 'codex-win32-x64'
              / 'vendor' / 'x86_64-pc-windows-msvc' / 'bin' / 'codex.exe')
    native.parent.mkdir(parents=True)
    native.write_bytes(b'')
    monkeypatch.delenv('CODEX_BIN', raising=False)
    monkeypatch.setenv('PATH', str(tmp_path))
    assert codex_executable() == str(native)
    native.unlink()  # bez nativního souboru zůstane obal .cmd, který subprocess spustit umí
    assert Path(codex_executable()).name.lower() == 'codex.cmd'


def test_failure_during_guard_repair_does_not_reapply_first_delta(monkeypatch):
    first = ModelTurn(delta=StateDelta(facts=[Fact(text='Aplikace', quote='aplikaci')]),
                      action=ProposedAction(kind=ActionKind.ASK, text='Co?'))
    calls = install_cli(monkeypatch, response=first.model_dump_json())
    cli = subprocess.run

    def second_fails(*args, **kwargs):
        if calls:
            raise subprocess.TimeoutExpired('codex', 1)
        return cli(*args, **kwargs)

    monkeypatch.setattr('codex_adapter.subprocess.run', second_fails)
    model = CodexModel(model='test-model')
    state = IntentState()
    result = run_turn(state, 'Chci aplikaci', model)
    assert result.model_calls == 2 and len(model.calls) == 2
    assert [r['status'] for r in model.calls] == ['ok', 'timeout']
    assert len(state.items) == 1 and len(state.messages) == 2 and state.turn == 1
    assert result.action.kind is ActionKind.SUMMARIZE


def test_stop_button_does_not_start_cli(monkeypatch):
    calls = install_cli(monkeypatch)
    model = CodexModel(model='test-model')
    state = IntentState(stop_requested=True)
    result = run_turn(state, '', model)
    assert result.action.kind is ActionKind.FINISH and result.model_calls == 0
    assert not calls and not model.calls


def test_baseline_uses_the_same_isolated_cli_but_no_schema(monkeypatch):
    calls = install_cli(monkeypatch, 'Jaký problém má aplikace řešit? Podle toho zvolíme první funkci.')
    monkeypatch.setenv('OPENAI_API_KEY', 'must-not-leak')
    model = BaselineModel(model='test-model', timeout=7)
    history = [Message(role='user', content='Ahoj'), Message(role='assistant', content='Co chceš vymyslet?')]
    reply = model(history, 'Chci malou aplikaci.')
    assert reply == 'Jaký problém má aplikace řešit? Podle toho zvolíme první funkci.'
    command, kwargs = calls[0]
    assert '--output-schema' not in command and '--output-last-message' in command
    for flag in ('--ephemeral', '--ignore-user-config', '--skip-git-repo-check', '--json'):
        assert flag in command
    assert command[command.index('--sandbox') + 1] == 'read-only'
    assert 'forced_login_method="chatgpt"' in command and 'features.shell_tool=false' in command
    assert kwargs['timeout'] == 7 and 'OPENAI_API_KEY' not in kwargs['env']
    assert kwargs['input'].startswith(BASELINE_INSTRUCTIONS)
    payload = payload_of(kwargs['input'])
    assert payload['user_message'] == 'Chci malou aplikaci.'
    assert [m['content'] for m in payload['messages']] == ['Ahoj', 'Co chceš vymyslet?']
    record = model.calls[0]
    assert record['status'] == 'ok' and record['response'] == reply and not record['repair']


@pytest.mark.parametrize('returncode, response, status', [
    (1, 'cokoli', 'exit_error'),
    (0, '   ', 'invalid_output'),
])
def test_baseline_failure_returns_none_and_is_logged(monkeypatch, returncode, response, status):
    install_cli(monkeypatch, response, returncode=returncode)
    model = BaselineModel(model='test-model')
    assert model([], 'Ahoj') is None
    assert model.calls[0]['status'] == status and model.calls[0]['response'] is None


def test_baseline_prompt_trims_history_and_names_the_shared_overview_headings():
    history = [Message(role='user', content=f'zpráva {i}') for i in range(MAX_HISTORY + 3)]
    payload = payload_of(build_baseline_prompt(history, 'Dál'))
    assert payload['messages_omitted'] == 3 and len(payload['messages']) == MAX_HISTORY
    assert payload['messages'][-1]['content'] == f'zpráva {MAX_HISTORY + 2}'
    assert f'posledních {MAX_HISTORY} zpráv' in BASELINE_INSTRUCTIONS
    for heading in ('Záměr', 'Zvolený směr', 'Omezení', 'Další kroky', 'Návrhy čekající', 'Otevřené body'):
        assert heading in BASELINE_INSTRUCTIONS
    # Jednotný tvar pro listy hodnotitelů (hodnoceni.py): prázdný oddíl „(nic)“, žádná závorka u nadpisu.
    assert '„(nic)“' in BASELINE_INSTRUCTIONS and 'Další kroky (' not in BASELINE_INSTRUCTIONS


def test_success_criterion_is_in_schema_prompt_and_b_headings_follow_c_overview_order():
    kinds = json.dumps(output_schema(), ensure_ascii=False)
    assert '"kriterium"' in kinds
    assert 'kriterium' in INSTRUCTIONS and 'kritérium úspěchu' in INSTRUCTIONS
    # B musí vypsat stejné nadpisy dohody ve stejném pořadí jako přehled C (kvůli slepému hodnocení).
    c_headings = [heading for kind, heading in _KIND_HEADINGS if kind is not Kind.OTHER]
    assert 'Kritéria úspěchu' in c_headings
    positions = [BASELINE_INSTRUCTIONS.index(heading) for heading in c_headings]
    assert positions == sorted(positions)
    assert 'Pod prvních pět nadpisů' in BASELINE_INSTRUCTIONS and len(c_headings) == 5
