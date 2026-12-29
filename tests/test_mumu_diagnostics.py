"""Sanitized Android exit evidence, no ADB or app needed."""
from datetime import datetime
from types import SimpleNamespace
from pathlib import Path
import json
import subprocess

import pytest

import desktop_bridge as bridge
import mumu_diagnostics as diag
from collector import ProcessChanged
from event_observer import FridaEventObserver, ObserverStatus
from test_capture_error_repeat_audit import journal, records

PKG = 'com.hypergryph.arknights'
BOOT = 'b' * 36
TARGET = diag.Target('mock-adb', 'private-serial', PKG, 333, BOOT, 55)
UTC = '2026-12-29T01:02:03.456+00:00'
EPOCH = int(datetime.fromisoformat(UTC).timestamp())
BASE = dict(mumu_stage='playing', mumu_observer='ready', mumu_android='12')
RUN = 'a' * 32


def history(code=5, status=11, package=PKG, pid=333, stamp='2026-12-29 09:02:03.456'):
    return (f'  ApplicationExitInfo #0:\r\n    timestamp={stamp}\r\n    pid={pid}\r\n'
            f'    process={package}\r\n    reason={code} (NOT TRUSTED)\r\n'
            f'    subreason=5 (CRASH)\r\n    status={status}\r\n    description=private\r\n')


def native(package=PKG, signal=11, stamp=EPOCH, platform='libunity.so'):
    prefix = f'{stamp}.300  1000  1000 F DEBUG   : '
    return '\r\n'.join(prefix + line for line in [
        f'pid: 333, tid: 880, name: frida-agent-emu  >>> {package} <<<',
        f'signal {signal} (SIGSEGV), code 1, fault addr 0xDEADBEEF',
        f'      #00 pc 000000000013db40 /private/path/{platform} (private)'])


def inspect(monkeypatch, history='', log='', *, header=None, confirmed=True):
    monkeypatch.setattr(diag, 'time', SimpleNamespace(monotonic=lambda: 101.))
    def read(cmd):
        if cmd.startswith('date '):
            return header if header is not None else f'{EPOCH} +0800\r\n12\r\n{BOOT}\r\nabsent\r\n'
        if cmd.startswith('dumpsys '):
            assert PKG in cmd and 'exit-info' in cmd
            return history
        assert 'logcat -b crash' in cmd and f'-d -T {EPOCH-7}.000' in cmd
        return log
    return diag.collect(TARGET, 100., 95., confirmed, shell=read)


@pytest.mark.parametrize(('code', 'label'), [(0, 'unknown'), (1, 'self_exit'), (2, 'signaled'),
    (3, 'low_memory'), (4, 'java_crash'), (5, 'native_crash'), (6, 'anr'), (9, 'system'),
    (10, 'user_requested'), (11, 'user_requested'), (14, 'system'), (99, 'unknown')])
def test_exact_exit_type_and_signal_not_inferred_from_free_text(monkeypatch, code, label):
    result = inspect(monkeypatch, history(code))
    assert result['mumu_exit'] == label and result['mumu_evidence'] == 'exit_info'
    assert ('mumu_signal' in result) == (code in (2, 5))
    assert 'private' not in str(result)


def test_native_thread_module_and_signal_require_same_target_and_crash_writer(monkeypatch):
    facts = inspect(monkeypatch, history(), native())
    assert facts == dict(mumu_android='12', mumu_evidence='both', mumu_exit='native_crash',
                         mumu_signal='segv', mumu_module='unity', mumu_thread='observer')
    changed = native().replace('1000  1000 F DEBUG   : signal', '1001  1001 F DEBUG   : signal')
    assert inspect(monkeypatch, log=changed)['mumu_exit'] == 'unknown'
    assert inspect(monkeypatch, log=native(platform='secret-file'))['mumu_module'] == 'other'
    conflict = inspect(monkeypatch, history(), native(signal=6))
    assert conflict == dict(mumu_android='12', mumu_evidence='conflict', mumu_exit='unknown')


def test_java_main_requires_fatal_line_and_exact_pid(monkeypatch):
    prefix = f'{EPOCH}.500 333 404 E AndroidRuntime: '
    lines = prefix + 'FATAL EXCEPTION: main\n' + prefix + f'Process: {PKG}, PID: 333'
    assert inspect(monkeypatch, log=lines)['mumu_exit'] == 'java_crash'
    for invalid in (lines.splitlines()[-1], lines.replace('PID: 333', 'PID: 22'),
                    lines.replace(PKG, PKG + ':GP7Worker')):
        assert inspect(monkeypatch, log=invalid)['mumu_exit'] == 'unknown'


def test_unrelated_child_previous_pid_old_clock_and_no_evidence_are_not_crashes(monkeypatch):
    other = history(package=PKG + ':GP7Worker') + history(pid=444) + history(stamp='2026-12-29 09:01:30.200')
    log = native(stamp=EPOCH - 180) + '\n' + native(PKG + ':child')
    assert inspect(monkeypatch, other, log) == dict(mumu_android='12', mumu_exit='unknown',
                                                    mumu_evidence='process_check')
    assert inspect(monkeypatch, other, log, confirmed=False)['mumu_exit'] == 'unverified'
    assert inspect(monkeypatch, history()+history())['mumu_evidence'] == 'conflict'


def test_live_identity_boot_change_invalid_time_zone_and_timeout(monkeypatch):
    header = f"{EPOCH} +0800\n15\n{BOOT}\n333 (abc) " + '0 ' * 19 + '55\n'
    assert inspect(monkeypatch, history(), native(), header=header, confirmed=False) == dict(
        mumu_android='15', mumu_exit='still_running', mumu_evidence='process_check')
    assert inspect(monkeypatch, history(), header=header)['mumu_evidence'] == 'conflict'
    for invalid in ('', header.replace(BOOT, 'another boot'), header.replace('+0800', 'unknown')):
        assert inspect(monkeypatch, history(), header=invalid)['mumu_evidence'] == 'unavailable'
    def timeout(*_):
        raise subprocess.TimeoutExpired('private', 2)
    assert diag.collect(TARGET, 100., 95., False, shell=timeout)['mumu_exit'] == 'unverified'


@pytest.mark.parametrize('debug', [False, True])
def test_both_journal_modes_and_last_receipt_are_allowlisted(tmp_path, debug):
    details = dict(BASE, mumu_exit='unverified', mumu_evidence='unavailable')
    with journal(tmp_path, debug) as writer:
        for values in (dict(details, uid='private'), dict(details, mumu_signal='private'), details):
            writer.write('mumu_incident', dict(utc=UTC, details=values, path='private'))
            diag.save_incident(tmp_path, RUN, UTC, values)
    rows = [r['data'] for r in records(tmp_path) if r['kind'] == 'mumu_incident']
    assert len(rows) == 1 and rows[0]['details'] == details and 'private' not in str(rows)
    saved = json.loads((tmp_path / 'mumu-last-incident.json').read_text())
    assert saved['details'] == details and set(saved) == {'schema', 'utc', 'desktop_run_id', 'details'}
    assert datetime.fromisoformat(saved['utc']) == datetime.fromisoformat(UTC)


def session():
    mc = SimpleNamespace(pid=TARGET.pid, package=PKG, process_instance=(BOOT, TARGET.birth))
    collector = SimpleNamespace(core=SimpleNamespace(mc=mc), adb_path=TARGET.adb, serial=TARGET.serial,
                                _check_process_identity=lambda: None)
    observer = FridaEventObserver(collector, 'endpoint')
    observer.session, observer.script = SimpleNamespace(is_detached=False), SimpleNamespace(is_destroyed=False)
    observer.status = ObserverStatus.READY
    return SimpleNamespace(collector=collector, observer=observer, closed=False, event_status='recording')


def test_loss_uses_frozen_target_one_job_per_loss_and_fresh_attempts(tmp_path, monkeypatch):
    from threading import Event
    gate = Event()
    calls = []

    def collect(target, when, live, confirmed):
        assert gate.wait(3)
        calls.append((target, confirmed))
        return dict(mumu_android='12', mumu_evidence='exit_info', mumu_exit='native_crash')

    monkeypatch.setattr(diag, 'collect', collect)
    monkeypatch.setenv('ARKDPS_DESKTOP_RUN_ID', RUN)
    tracker = diag.IncidentMonitor(tmp_path)
    owner = session()
    tracker.reset(True)
    tracker.observe('observer_starting', owner)
    tracker.reset(True)
    tracker.observe('observer_starting', owner)
    tracker.observe('observer_ready', owner)
    tracker.lost(owner, 'playing', ProcessChanged('secret'))
    tracker.lost(owner, 'playing')
    owner.collector.core.mc.pid = 1
    assert len(tracker.jobs) == 1 and not calls
    gate.set()
    tracker.jobs[0].result(5)
    captured = []
    tracker.drain(lambda k, r: captured.append((k, r)), closing=True)
    assert calls == [(TARGET, True)]
    assert captured[0][0] == 'mumu_incident'
    assert captured[0][1]['details'] == dict(BASE, mumu_exit='native_crash', mumu_evidence='exit_info',
        mumu_attach='repeat_in_worker', mumu_since_ready='under_5s')
    assert 'private' not in str(captured) and 'secret' not in str(captured)
    assert (tmp_path / 'mumu-last-incident.json').is_file()


def test_event_enums_match_public_contract():
    contract = json.loads((Path(__file__).parents[1] / 'contracts/experience.json').read_text(encoding='utf-8'))
    expected = {k: set(v) for k,v in contract['diagnostics']['events'].items()
                if k.startswith('mumu_') and k != 'mumu_recency'}
    assert diag._FIELDS == expected


@pytest.mark.parametrize('fault', [None, 'different_target', 'birth', 'dead', 'script', 'changed_options'])
def test_rescan_preserves_only_a_proven_live_android_observer(tmp_path, monkeypatch, fault):
    worker = bridge.CollectionWorker(bridge.DesktopState(tmp_path / 'state'))
    worker.session = owner = session()
    cfg = bridge.ConnectionConfig()
    options = (cfg.to_dict(), True, worker.endpoint, None, None)
    target = SimpleNamespace(adb_path=TARGET.adb, serial=TARGET.serial)
    monkeypatch.setattr(bridge, 'resolve_configured', lambda _: target)
    if fault == 'different_target':
        target.serial = 'different'
    elif fault == 'birth':
        def replaced():
            raise ProcessChanged('different')
        owner.collector._check_process_identity = replaced
    elif fault == 'dead':
        owner.observer.session.is_detached = True
    elif fault == 'script':
        owner.observer.script.is_destroyed = True
    elif fault == 'changed_options':
        worker.endpoint = 'new_endpoint'
    assert worker._can_retry_owned_input(cfg, True, options) is (fault is None)


@pytest.mark.parametrize('state', ['Z', 'X', 'x'])
def test_dead_stat_entries_do_not_hide_native_crash(monkeypatch, state):
    header = f"{EPOCH} +0800\n12\n{BOOT}\n333 (abc) {state} " + '0 ' * 18 + '55\n'
    result = inspect(monkeypatch, history(), native(), header=header, confirmed=False)
    assert result['mumu_exit'] == 'native_crash' and result['mumu_evidence'] == 'both'


def test_non_crash_conflict_and_independent_sources(monkeypatch):
    assert inspect(monkeypatch, history(10), native())['mumu_evidence'] == 'conflict'
    for failed_source, expected in [('dumpsys', 'crash_log'), ('logcat', 'exit_info')]:
        def read(command):
            if command.startswith('date'):
                return f'{EPOCH} +0800\n12\n{BOOT}\nabsent\n'
            if command.startswith(failed_source):
                raise subprocess.TimeoutExpired('timeout', 1)
            return history() if command.startswith('dumpsys') else native()
        result = diag.collect(TARGET, 100., 95., True, shell=read)
        assert result['mumu_exit'] == 'native_crash' and result['mumu_evidence'] == expected


def test_startup_detach_and_process_change_share_first_incident(tmp_path, monkeypatch):
    calls = []
    def read(target, when, live, confirmed):
        calls.append(confirmed)
        return dict(mumu_android='12', mumu_evidence='crash_log', mumu_exit='native_crash')
    monkeypatch.setattr(diag, 'collect', read)
    tracker = diag.IncidentMonitor(tmp_path)
    owner = session()
    tracker.reset(True)
    tracker.observe('observer_starting', owner)
    owner.observer.target_detached = True
    tracker.observe('observer_error', owner)
    tracker.lost(owner, 'idle', connecting=True, detached=True)
    owner.observer = None
    tracker.lost(owner, 'idle', ProcessChanged('new process'))
    assert len(tracker.jobs) == 1
    tracker.jobs[0].result(3)
    tracker.reset(True)
    tracker.lost(owner, 'idle', connecting=True)
    tracker.jobs[-1].result(3)
    rows = []
    tracker.drain(lambda kind, row: rows.append(row), closing=True)
    assert calls == [True] and len(rows) == 1
    assert rows[0]['details'] == dict(mumu_stage='attaching', mumu_observer='detached',
        mumu_android='12', mumu_attach='first_in_worker', mumu_exit='native_crash', mumu_evidence='crash_log')


def test_manual_rescan_republishes_verified_connection_without_loading_again(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge, 'ROOT', tmp_path)
    state = bridge.DesktopState(tmp_path / 'state')
    worker = bridge.CollectionWorker(state)
    config = bridge.ConnectionConfig()
    diagnostic = bridge.ConnectionDiagnostics(selected_serial=TARGET.serial, version_actual='2.8.01')
    selected = SimpleNamespace(adb_path=TARGET.adb, serial=TARGET.serial, diagnostics=diagnostic)
    monkeypatch.setattr(bridge, 'resolve_configured', lambda _: selected)
    monkeypatch.setattr(bridge, 'ensure_frida_endpoint', lambda *a, **kw: (True, 'ready'))
    monkeypatch.setattr(bridge, 'keep_frida_endpoint', lambda *a, **kw: (True, 'ready'))
    monkeypatch.setattr(worker, '_advance_event_pause', lambda *_: None)
    connections = []

    def connect(adb, serial, runtime, **kwargs):
        worker.session = s = session()
        connections.append(s)
        s.collector.diagnostics = diagnostic
        s.runtime = runtime
        s.close = lambda: None
        s.cleanup_errors = {}
        s.read = lambda: None
        s.event_error = None
        kwargs['audit']('observer_starting', {})
        kwargs['audit']('observer_ready', {})

    status = []
    def wait(_):
        while not worker.events.empty():
            state.accept(*worker.events.get_nowait())
        status.append((state.connection_text, state.diagnostic, state.scanning))
        if len(status) == 1:
            state.expect_connection_request(config, worker.request(config, True))
        else:
            worker.stop.set()

    monkeypatch.setattr(worker, '_connect_session', connect)
    monkeypatch.setattr(worker.stop, 'wait', wait)
    state.expect_connection_request(config, worker.request(config, True))
    worker.run()
    assert len(connections) == 1 and len(status) == 2
    assert status[0] == status[1] and not status[1][2]
    assert status[1][0].endswith('2.8.01') and status[1][1]['version_actual'] == '2.8.01'
