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
