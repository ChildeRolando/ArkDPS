import json
from types import SimpleNamespace

import pytest

import connection
from acceptance import run_mumu_update_acceptance as runner


def test_product_ready_requires_observer_and_exact_candidate(tmp_path):
    path = tmp_path / 'READY.json'
    capture = SimpleNamespace(poll=lambda: None)
    expected = {'head': 'a' * 40, 'game_version': '2.8.01', 'serial': '127.0.0.1:16384'}
    valid = {**expected, 'status': 'observer_ready', 'event_status': 'ready'}
    path.write_text(json.dumps(valid), encoding='utf-8')
    runner._wait_ready(capture, path, expected, 1)
    path.write_text(json.dumps({**valid, 'game_version': '2.7.91'}), encoding='utf-8')
    with pytest.raises(RuntimeError, match='identity mismatch: game_version'):
        runner._wait_ready(capture, path, expected, 1)
    path.write_text(json.dumps({**valid, 'event_status': 'failed'}), encoding='utf-8')
    with pytest.raises(RuntimeError, match='observer_ready'):
        runner._wait_ready(capture, path, expected, 1)


def test_capture_gate_accepts_only_stable_lobby_evidence(tmp_path):
    journal = tmp_path / 'capture.jsonl'
    capture = SimpleNamespace(poll=lambda: None)
    lobby = {'kind': 'waiting', 'lifecycle': {'target': 'home', 'battle': None, 'transiting': False}}
    transition = {**lobby, 'lifecycle': {**lobby['lifecycle'], 'transiting': True}}
    assert not runner._stable_lobby(transition)
    journal.write_text(json.dumps({'kind': 'lifecycle_observation', 'data': transition}) + '\n'
                       + json.dumps({'kind': 'lifecycle_observation', 'data': lobby}) + '\n',
                       encoding='utf-8')
    runner._wait_capture_record(capture, journal, 'lifecycle_observation', runner._stable_lobby, 1)


def test_forward_must_belong_to_selected_emulator(monkeypatch):
    serial = '127.0.0.1:16384'
    instance = connection.MuMuInstance('test-instance', (serial, 'emulator-5554'), 'MuMu', True, True)
    monkeypatch.setattr(connection, 'detect_instances', lambda *_args, **_kw: SimpleNamespace(instances=[instance]))
    binding = SimpleNamespace(stdout='emulator-5554 tcp:27043 tcp:27042\n')
    monkeypatch.setattr(runner.subprocess, 'run', lambda *_args, **_kw: binding)
    assert runner._verify_target('adb', serial, '127.0.0.1:27043') == 'test-instance'
    binding.stdout = '127.0.0.1:16416 tcp:27043 tcp:27042\n'
    with pytest.raises(RuntimeError, match='existing ADB forward to the chosen test instance'):
        runner._verify_target('adb', serial, '127.0.0.1:27043')


def test_copilot_job_does_not_start_for_a_different_native_stage(tmp_path):
    resource = tmp_path / 'resource' / 'Arknights-Tile-Pos'
    resource.mkdir(parents=True)
    index = {
        'wk_kc_5': {'code': 'LS-5', 'levelId': 'obt/weekly/level_weekly_killcost_5'},
        'wk_melee_5': {'code': 'CE-5', 'levelId': 'obt/weekly/level_weekly_melee_5'},
    }
    (resource / 'overview.json').write_text(json.dumps(index), encoding='utf-8')
    runner._check_job_stage(tmp_path, 'LS-5', 'Obt/Weekly/level_weekly_killcost_5')
    with pytest.raises(RuntimeError, match='differs from the expected native stage'):
        runner._check_job_stage(tmp_path, 'CE-5', 'Obt/Weekly/level_weekly_killcost_5')


def test_battle_lasts_beyond_copilot_actions_and_history_is_bound_to_archive(tmp_path, monkeypatch):
    journal = tmp_path / 'capture.jsonl'
    journal.touch()
    receipt = {'phase': 'copilot'}
    clock = [0.]
    task = SimpleNamespace(poll=lambda: 0 if clock[0] >= 1 else None)
    capture = SimpleNamespace(poll=lambda: None)
    events = iter([
        (1, 'published', {'frame': 10}),
        (6, 'archive_ready', {'battle_id': 'current'}),
        (7, 'history_saved', {'battle_id': 'previous', 'written': True}),
        (8, 'history_saved', {'battle_id': 'current', 'written': True}),
    ])

    def advance(_):
        at, kind, data = next(events)
        clock[0] = at
        with journal.open('a') as stream:
            print(json.dumps(dict(kind=kind, data=data)), file=stream)

    monkeypatch.setattr(runner, 'time', SimpleNamespace(monotonic=lambda: clock[0], sleep=advance))
    runner._wait_battle(task, capture, journal, receipt, job_timeout=7, archive_timeout=3)
    assert clock[0] == 8 and receipt['phase'] == 'history'


def test_job_and_play_share_a_deadline_without_a_terminal_receipt(tmp_path, monkeypatch):
    journal = tmp_path / 'capture.jsonl'
    journal.touch()
    clock = [0.]
    capture = SimpleNamespace(poll=lambda: None)
    task = SimpleNamespace(poll=lambda: 0 if clock[0] >= 2 else None)
    monkeypatch.setattr(runner, 'time', SimpleNamespace(monotonic=lambda: clock[0],
                                                       sleep=lambda _: clock.append(clock.pop() + 1)))
    with pytest.raises(TimeoutError, match='archive_ready'):
        runner._wait_battle(task, capture, journal, {}, job_timeout=3, archive_timeout=10)
    assert clock[0] == 3
