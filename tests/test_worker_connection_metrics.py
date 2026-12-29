"""Local capture outcomes from the real worker with in-memory sources."""
import json
from functools import partial
from types import SimpleNamespace

import pytest

import desktop_bridge as bridge
from mumu_diagnostics import IncidentMonitor
from test_capture_health import run_snapshot_worker
from test_native_pc_observer_worker import run_worker
from test_native_same_source_rescan import run_owned_worker


def rows(tmp_path):
    files = sorted((tmp_path / 'state' / 'captures').glob('wpf-*.jsonl'))
    return [json.loads(line) for path in files for line in path.read_text(encoding='utf-8').splitlines()]


def signals(records):
    return [row['kind'] for row in records if row['kind'] in
            ('connection_attempt', 'connected', 'capture_connected', 'connection_failed', 'first_sample')]


@pytest.mark.parametrize('debug', [False, True])
def test_publication_is_once_per_usable_session_including_automatic_reconnect(tmp_path, monkeypatch, debug):
    steps = [('idle', 0.), ('initializing', 0.), ('both', 0.), ('disconnect', 0.),
             ('ok', 0.), ('ok', 0.), ('disconnect', 0.), ('ok', 0.), ('ok', 0.)]
    run_snapshot_worker(tmp_path, monkeypatch, steps, debug=debug)
    records = rows(tmp_path)
    opened = ['connection_attempt', 'connected', 'capture_connected']
    assert signals(records) == opened + (opened + ['first_sample']) * 2
    assert [r['data']['revision'] for r in records if r['kind'] == 'connection_attempt'] == [1, 1, 1]
    for row in records:
        if row['kind'] in ('log_header', 'worker_started', 'connection_attempt'):
            assert row['data']['connection_outcomes'] is True
        if row['kind'] in ('capture_connected', 'first_sample'):
            assert set(row['data']) == (set() if debug else {'utc'})


@pytest.fixture
def worker(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge, 'ROOT', tmp_path)
    target = SimpleNamespace(adb_path='mock', serial='mock', diagnostics=bridge.ConnectionDiagnostics())
    monkeypatch.setattr(bridge, 'resolve_configured', lambda config: target)
    return bridge.CollectionWorker(bridge.DesktopState(tmp_path / 'state'))


@pytest.mark.parametrize('transport_opened', [False, True])
def test_repeated_failures_have_distinct_attempts_and_no_success(tmp_path, monkeypatch, worker, transport_opened):
    monkeypatch.setattr(bridge, 'DesktopCaptureJournal', partial(bridge.DesktopCaptureJournal, segment_bytes=1))
    attempts = 0

    def connect(*args, audit, **kwargs):
        nonlocal attempts
        attempts += 1
        if transport_opened:
            audit('connected', {'pid': 1})
        worker.last_connect_attempt = float('-inf')
        raise RuntimeError('synthetic failure after transport selection')

    waits = 0

    def wait(delay):
        nonlocal waits
        waits += 1
        if attempts >= 2 or waits >= 5:
            worker.stop.set()

    monkeypatch.setattr(worker, '_connect_session', connect)
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(bridge.ConnectionConfig(platform='mumu'), False)
    worker.run()
    records = rows(tmp_path)
    assert signals(records) == (['connection_attempt'] + (['connected'] if transport_opened else [])
                                + ['connection_failed']) * 2
    headers = [r['data'] for r in records if r['kind'] == 'log_header']
    assert len(headers) > 1 and all(h['connection_outcomes'] is True for h in headers)


@pytest.mark.parametrize('closing', [False, True])
def test_shutdown_interruption_is_neither_failed_attempt_nor_mumu_loss(tmp_path, monkeypatch, worker, closing):
    incidents = []
    monkeypatch.setattr(IncidentMonitor, 'lost', lambda *args, **kwargs: incidents.append(True))

    def connect(*args, audit, **kwargs):
        audit('connected', {'pid': 1})
        if closing:
            worker.stop.set()
        raise InterruptedError('interrupted')

    monkeypatch.setattr(worker, '_connect_session', connect)
    monkeypatch.setattr(worker.stop, 'wait', lambda delay: worker.stop.set())
    worker.request(bridge.ConnectionConfig(platform='mumu'), False)
    worker.run()
    assert signals(rows(tmp_path)) == ['connection_attempt', 'connected'] + ([] if closing else ['connection_failed'])
    assert incidents == ([] if closing else [True])


@pytest.mark.parametrize('publish', [False, True])
def test_pc_bootstrap_polls_are_one_attempt(tmp_path, monkeypatch, publish):
    run_worker(tmp_path, monkeypatch, bootstrap_pending=True, publish=publish)
    assert signals(rows(tmp_path)) == ['connection_attempt', 'capture_connected'] + (['first_sample'] if publish else [])


def test_same_source_manual_rescan_keeps_initial_publication(tmp_path, monkeypatch):
    report, _, _ = run_owned_worker(tmp_path, monkeypatch)
    assert report['requested'] and report['session_count'] == 1
    assert signals(rows(tmp_path)) == ['connection_attempt', 'capture_connected', 'first_sample']
