import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from acceptance.local_runtime import coexistence
from acceptance.local_runtime.coexistence import positive_sample


SCENARIO = Path(__file__).resolve().parents[1] / 'acceptance/local_runtime/scenarios/ark39-sk5.json'
STAGE_ID = 'wk_armor_5'
LEVEL_ID = 'Obt/Weekly/level_weekly_armor_5'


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
                    f'state=2 phase={"replay" if battle else "idle"} cost=0 frame=500 stage={LEVEL_ID}\n'
                    f'replay active={battle} frame=500 file=scenario.json\n'
                    f'stage_input={STAGE_ID} stage_code=SK-5 stage_name=固若金汤\n'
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
        (tmp_path / 'BetterBattle.status').write_text('ok=1\n已离开本地战斗，返回 HOME\nbattle=0', encoding='utf-8')
    assert coexistence.sandbox_leave_after(tmp_path, 100) is None


def test_sandbox_leave_uses_main_snapshot_even_when_damage_has_nonzero_battle_id(tmp_path):
    write_status(tmp_path, damage_battle=42)
    status = coexistence.sandbox_leave_after(tmp_path, 100)
    assert status['battle'] == 0 and status['mtime_ns'] == 200
    assert status['result'] == coexistence.LEAVE_RESULT_PREFIX + 'HOME'


@pytest.mark.parametrize('fault', ['failed', 'wrong_stage', 'wrong_stage_input', 'missing_stage_input',
                                  'duplicate_stage_input', 'inactive', 'wrong_file', 'other_result'])
def test_second_replay_must_succeed_for_the_requested_scenario(tmp_path, fault):
    framework = tmp_path / 'framework'
    output = tmp_path / 'capture'
    framework.mkdir()
    output.mkdir()
    (framework / 'scenario.json').write_bytes(SCENARIO.read_bytes())
    for name in ('battle_operations.json', 'battle_timeline.json'):
        (framework / name).write_text('{}')
    commands = []
    current_round = 0

    def command(text):
        nonlocal current_round
        commands.append(text)
        stamp = len(commands) * 1000
        if text.startswith('replay start'):
            current_round += 1
            bad = current_round == 2
            status = ('ok=0' if bad and fault == 'failed' else 'ok=1') + '\n'
            status += ('failed' if bad and fault in ('failed', 'other_result') else
                       '录像回放已装载：scenario.json，2 个操作，seed=20261203，普通关卡') + '\n'
            status += ('battle=1 playing=1 paused=0 state=2 phase=replay cost=0 frame=500 stage=' +
                       ('Obt/Weekly/level_weekly_armor_4' if bad and fault == 'wrong_stage' else LEVEL_ID) + '\n')
            status += ('replay active=' + ('0' if bad and fault == 'inactive' else '1') +
                       ' frame=500 file=' + ('other.json' if bad and fault == 'wrong_file' else 'scenario.json') + '\n')
            if not (bad and fault == 'missing_stage_input'):
                status += ('stage_input=' + ('wk_armor_4' if bad and fault == 'wrong_stage_input' else STAGE_ID)
                           + ' stage_code=SK-5 stage_name=固若金汤\n')
            if bad and fault == 'duplicate_stage_input':
                status += f'stage_input={STAGE_ID} stage_code=SK-5 stage_name=固若金汤\n'
            (framework / 'BetterBattle.status').write_text(status, encoding='utf-8')
            os.utime(framework / 'BetterBattle.status', ns=(stamp + 100, stamp + 100))
        else:
            write_status(framework, mtime_ns=stamp + 100)
        return stamp

    def wait_for(check, label):
        value = check()
        if not value:
            raise TimeoutError(label)
        return value

    result = {'rounds': []}
    with pytest.raises(TimeoutError, match='round 2 active battle timeout'):
        coexistence.run_sandbox_rounds(framework, output, command, wait_for,
                                      lambda *args: {'session': str(current_round), 'battle_id': str(current_round)}, result)
    assert commands == ['replay start scenario.json', 'leave', 'replay start scenario.json']
    assert len(result.get('sandbox_leaves', [])) == 1
    assert not result.get('sandbox_leave_observed')


@pytest.mark.parametrize('bad_round,stale', [(0, False), (1, False), (2, False), (1, True), (2, True)])
def test_each_round_waits_for_its_own_leave_before_reset_or_success(tmp_path, bad_round, stale):
    framework = tmp_path / 'framework'
    output = tmp_path / 'capture'
    framework.mkdir()
    output.mkdir()
    (framework / 'scenario.json').write_bytes(SCENARIO.read_bytes())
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
            write_status(framework, battle=1, message=coexistence.REPLAY_RESULT_PREFIX + '2 个操作', mtime_ns=issued_ns + 100)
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
    args = (framework, output, command, wait_for,
            lambda *args: {'session': [current_round, 123], 'battle_id': str(current_round)}, result)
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


def publication(*, session='123:456:controller-1', battle='battle-1', frame=510, wall=5.0):
    return {'kind': 'published', 'wall': wall, 'data': {
        'session': session, 'battle_id': battle, 'frame': frame, 'game_time': frame / 30,
        'observed_at': wall, 'event_status': 'recording',
        'event_watermark': {'frame': frame - 1, 'sequence': 20},
        'statistics': {'rows': {'operator': {'observed_damage': 20}}}}}


@pytest.mark.parametrize('fault', [None, 'before_command', 'old_session', 'old_battle', 'foreign_birth',
                                  'old_observation', 'old_wall', 'frame_before', 'frame_after',
                                  'old_watermark', 'future_watermark', 'missing_watermark', 'zero_sequence',
                                  'partial_line'])
def test_publication_requires_this_round_birth_scope_and_frame_window(tmp_path, fault):
    journal = tmp_path / 'capture.jsonl'
    old = publication(session='123:456:previous-controller', battle='old-battle', wall=1.0)
    journal.write_text(json.dumps(old) + '\n', encoding='utf-8')
    row = publication()
    if fault == 'before_command':
        # A different positive battle was already published before round two.
        with journal.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(row) + '\n')
    boundary = coexistence.publication_boundary(journal)
    data = row['data']
    if fault == 'old_session': data['session'] = old['data']['session']
    if fault == 'old_battle': data['battle_id'] = old['data']['battle_id']
    if fault == 'foreign_birth': data['session'] = '123:999:controller-1'
    if fault == 'old_observation': data['observed_at'] = 3.0
    if fault == 'old_wall': row['wall'] = 3.0
    if fault == 'frame_before': data['frame'] = 499
    if fault == 'frame_after': data['frame'] = 521
    if fault == 'old_watermark': data['event_watermark']['frame'] = 499
    if fault == 'future_watermark': data['event_watermark']['frame'] = 511
    if fault == 'missing_watermark': data['event_watermark'] = None
    if fault == 'zero_sequence': data['event_watermark']['sequence'] = 0
    if fault != 'before_command':
        with journal.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(row) + ('' if fault == 'partial_line' else '\n'))
    sample = coexistence.positive_publication(journal, boundary, 4_000_000_000,
        {'frame': 500}, {'frame': 520}, {'pid': 123, 'birth_filetime': 456})
    assert (sample is not None) is (fault is None)
    if sample:
        assert sample['battle_id'] == 'battle-1'
        assert sample['publication']['offset'] == boundary['offset']


@pytest.mark.parametrize('stale_second', [False, True])
def test_second_round_requires_its_own_postcommand_battle(tmp_path, stale_second):
    framework = tmp_path / 'framework'
    output = tmp_path / 'capture'
    framework.mkdir()
    output.mkdir()
    (framework / 'scenario.json').write_bytes(SCENARIO.read_bytes())
    for name in ('battle_operations.json', 'battle_timeline.json'):
        (framework / name).write_text('{}')
    journal = output / 'capture.jsonl'
    commands = []

    def command(text):
        commands.append(text)
        stamp = len(commands) * 1_000_000_000
        if text == 'leave':
            # An unrelated battle publishes before the next command is sent.
            with journal.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(publication(session='123:456:other', battle='other', wall=2.5)) + '\n')
            write_status(framework, mtime_ns=stamp + 100)
        else:
            write_status(framework, battle=1, message=coexistence.REPLAY_RESULT_PREFIX + '2 个操作', mtime_ns=stamp + 100)
            if len(commands) == 1 or not stale_second:
                number = 1 if len(commands) == 1 else 2
                row = publication(session=f'123:456:controller-{number}', battle=f'battle-{number}',
                                  frame=500, wall=len(commands) + .5)
                row['data']['event_watermark']['frame'] = 500
                with journal.open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(row) + '\n')
        return stamp

    def wait_for(check, label):
        value = check()
        if not value:
            raise TimeoutError(label)
        return value

    # watermark and snapshot frame have to cover the hit in this first round.
    def read_hit(*args):
        return coexistence.positive_publication(journal, *args, {'pid': 123, 'birth_filetime': 456})

    result = {'rounds': []}
    if stale_second:
        with pytest.raises(TimeoutError, match='round 2 real hit timeout'):
            coexistence.run_sandbox_rounds(framework, output, command, wait_for, read_hit, result)
        assert commands == ['replay start scenario.json', 'leave', 'replay start scenario.json']
        assert len(result['rounds']) == len(result['sandbox_leaves']) == 1
        assert not result.get('sandbox_leave_observed')
    else:
        coexistence.run_sandbox_rounds(framework, output, command, wait_for, read_hit, result)
        assert commands == ['replay start scenario.json', 'leave'] * 2
        assert result['sandbox_leave_observed'] is True
        assert [item['battle_id'] for item in result['rounds']] == ['battle-1', 'battle-2']
        for hit, leave in zip(result['rounds'], result['sandbox_leaves']):
            assert hit['start_status']['stage'] == hit['hit_status']['stage'] == LEVEL_ID
            assert hit['start_status']['stage_input'] == hit['hit_status']['stage_input'] == STAGE_ID
            assert hit['start_status']['frame'] <= hit['frame'] <= hit['hit_status']['frame']
            assert hit['publication']['offset'] >= hit['boundary']['offset']
            assert (hit['session'], hit['battle_id'], hit['frame']) == (leave['session'], leave['battle_id'], leave['hit_frame'])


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
