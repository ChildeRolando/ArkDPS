import json
import os
import sys
from types import SimpleNamespace

import pytest

from acceptance.local_runtime import coexistence
from acceptance.local_runtime.coexistence import positive_sample


def test_control_trigger_uses_event_statistics_instead_of_display_counter_rows():
    sample = {'session': [123, 4], 'frame': 500, 'game_time': 16.7,
              'battle_id': 'sandbox-1', 'event_status': 'recording',
              'event_watermark': {'sequence': 9, 'frame': 499},
              # display_sample() emits compatibility counter rows without observed_damage.
              'rows': [{'id': 'char_1045_svash2', 'damage': 999}],
              'statistics': {'rows': {'char_1045_svash2': {'observed_damage': 20}}}}
    trigger = positive_sample(sample)
    assert trigger == {key: sample[key] for key in
                       ('session', 'frame', 'game_time', 'event_status', 'battle_id', 'event_watermark')}
    sample['statistics']['rows'] = {}
    assert positive_sample(sample) is None


@pytest.mark.parametrize('amount', [None, 0, True, float('nan'), float('inf')])
def test_control_trigger_rejects_unknown_or_invalid_observed_amount(amount):
    assert positive_sample({'event_status': 'recording',
                            'statistics': {'rows': {'operator': {'observed_damage': amount}}}}) is None


def test_unavailable_event_source_cannot_trigger_from_stale_positive_statistics():
    assert positive_sample({'event_status': 'gap',
                            'statistics': {'rows': {'operator': {'observed_damage': 20}}}}) is None


def write_status(framework, *, battle=0, damage_battle=0, ok=1,
                 message=coexistence.LEAVE_RESULT_PREFIX + 'HOME', mtime_ns=200):
    path = framework / 'BetterBattle.status'
    path.write_text(f'ok={ok}\n{message}\nbattle={battle} playing=0 paused=0 '
                    f'state=-1 phase=idle cost=0 frame=0 stage=\n'
                    f'damage available=0 battle={damage_battle} sequence=0\n', encoding='utf-8')
    os.utime(path, ns=(mtime_ns, mtime_ns))


@pytest.mark.parametrize('case', ['damage_zero', 'old_snapshot', 'same_timestamp', 'failed_leave',
                                  'other_result', 'unconsumed_request', 'partial_snapshot'])
def test_sandbox_leave_rejects_false_or_stale_acknowledgements(tmp_path, case):
    options = {
        'damage_zero': {'battle': 1, 'damage_battle': 0},
        'old_snapshot': {'mtime_ns': 90},
        'same_timestamp': {'mtime_ns': 100},
        'failed_leave': {'ok': 0, 'message': '离开战斗失败：StartScene returned false'},
        'other_result': {'message': 'refreshed'},
    }
    write_status(tmp_path, **options.get(case, {}))
    if case == 'unconsumed_request':
        (tmp_path / 'BetterBattle.request').write_text('leave\n')
    if case == 'partial_snapshot':
        (tmp_path / 'BetterBattle.status').write_text('ok=1\n已离开本地战斗，返回 HOME\nbattle=0')
    assert coexistence.sandbox_leave_after(tmp_path, 100) is None


def test_sandbox_leave_uses_main_snapshot_even_when_damage_has_nonzero_battle_id(tmp_path):
    write_status(tmp_path, damage_battle=42)
    status = coexistence.sandbox_leave_after(tmp_path, 100)
    assert status['battle'] == 0 and status['mtime_ns'] == 200
    assert status['result'] == coexistence.LEAVE_RESULT_PREFIX + 'HOME'


@pytest.mark.parametrize('bad_round,stale', [(0, False), (1, False), (2, False), (1, True), (2, True)])
def test_each_round_waits_for_its_own_leave_before_reset_or_success(tmp_path, bad_round, stale):
    framework = tmp_path / 'framework'
    output = tmp_path / 'capture'
    framework.mkdir()
    output.mkdir()
    for filename in ('battle_operations.json', 'battle_timeline.json'):
        (framework / filename).write_text('{}')
    commands = []
    current_round = 0

    def command(text):
        nonlocal current_round
        commands.append(text)
        issued_ns = len(commands) * 1000
        if text.startswith('replay start'):
            current_round += 1
            write_status(framework, battle=1, message='replay started', mtime_ns=issued_ns + 100)
        else:
            write_status(framework, battle=int(current_round == bad_round and not stale),
                         mtime_ns=issued_ns - 100 if current_round == bad_round and stale else issued_ns + 100)
        return issued_ns

    def wait_for(check, label):
        value = check()
        if not value:
            raise TimeoutError(label)
        return value

    result = {'rounds': []}
    args = (framework, output, command, wait_for, lambda: {'session': [current_round, 123]}, result)
    if bad_round:
        with pytest.raises(TimeoutError, match=f'round {bad_round} sandbox leave timeout'):
            coexistence.run_sandbox_rounds(*args)
        assert len(result.get('sandbox_leaves', [])) == bad_round - 1
        assert not result.get('sandbox_leave_observed')
        assert commands == ['replay start scenario.json', 'leave'] * bad_round
    else:
        coexistence.run_sandbox_rounds(*args)
        assert result['sandbox_leave_observed'] is True
        assert [leave['session'] for leave in result['sandbox_leaves']] == [[1, 123], [2, 123]]
        assert [leave['round'] for leave in result['sandbox_leaves']] == [1, 2]
        assert commands == ['replay start scenario.json', 'leave'] * 2


@pytest.mark.parametrize('foreign', [False, True])
def test_cancel_before_root_stops_armed_controller_and_publishes_failure(tmp_path, monkeypatch, foreign):
    private = tmp_path / 'private'
    private.mkdir()
    (tmp_path / 'coexistence').mkdir()
    plan = {'run_id': 'owned-run', 'sdk_route': {'bundle_files': {}, 'game_root': str(tmp_path)},
            'coexistence': {'variant': 'minimal', 'observation_seconds': 85}}
    (tmp_path / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')
    expected = coexistence.digest(tmp_path / 'plan.json')
    runtime = SimpleNamespace(status='waiting', _armed=True, start=lambda: None, close=lambda: closed.append(True))
    closed = []
    monkeypatch.setitem(sys.modules, 'app', SimpleNamespace(_utf8_streams=lambda: None, parser_for=None))
    monkeypatch.setitem(sys.modules, 'capture_cli', SimpleNamespace(run_capture=None))
    monkeypatch.setitem(sys.modules, 'native_pc.native_hook_runtime', SimpleNamespace(
        NativeHookRuntime=lambda *a, **k: runtime, RuntimeState=SimpleNamespace(WAITING_PROCESS='waiting')))
    monkeypatch.setitem(sys.modules, 'native_pc.probe_native_pc', SimpleNamespace(
        ApiFailure=OSError, WindowsApi=object, same_path=None))
    monkeypatch.setattr(sys, 'path', sys.path.copy())
    publish = coexistence.publish

    def arm_then_cancel(path, value):
        publish(path, value)
        if path.name == 'coexistence-armed.json':
            publish(private / 'coexistence-cancel.json', {
                'run_id': 'foreign-run' if foreign else plan['run_id'], 'plan_sha256': expected})

    monkeypatch.setattr(coexistence, 'publish', arm_then_cancel)
    assert coexistence.run(tmp_path, expected) == 1
    result = coexistence.read_json(tmp_path / 'coexistence-result.json')
    assert result['error']['message'] == ('coexistence_cancel_identity_mismatch' if foreign else 'coexistence_cancelled')
    assert closed == [True] and 'root' not in result
    assert not (private / 'root-created.json').exists()
    assert (tmp_path / 'coexistence/capture/STOP').exists()
