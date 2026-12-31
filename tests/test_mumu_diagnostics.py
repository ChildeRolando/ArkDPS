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
from connection import VersionStatus
from event_observer import FridaEventObserver, ObserverStatus
from test_capture_error_repeat_audit import journal, records

PKG = 'com.hypergryph.arknights'
BOOT = 'b' * 36
TARGET = diag.Target('mock-adb', 'private-serial', PKG, 333, BOOT, 55)
UTC = '2026-12-29T01:02:03.456+00:00'
EPOCH = int(datetime.fromisoformat(UTC).timestamp())
BASE = dict(mumu_stage='playing', mumu_observer='ready', mumu_android='12')
RUN = 'a' * 32
NO_DELAY = SimpleNamespace(wait=lambda seconds: False, is_set=lambda: False)


def history(code=5, status=11, package=PKG, pid=333, stamp='2026-12-29 09:02:03.456'):
    return (f'  ApplicationExitInfo #0:\r\n    timestamp={stamp}\r\n    pid={pid}\r\n'
            f'    process={package}\r\n    reason={code} (NOT TRUSTED)\r\n'
            f'    subreason=5 (CRASH)\r\n    status={status}\r\n    description=private\r\n')


def compact_history(code=5, status=11, package=PKG, pid=333, stamp='2026-12-29 09:02:03.456'):
    return ('        ApplicationExitInfo #0:\n'
            f'          timestamp={stamp} pid={pid} realUid=10051 packageUid=10051 definingUid=10027 user=0\n'
            f'          process={package} reason={code} (CRASH_NATIVE) subreason=0 (UNKNOWN) status={status}\n')


def native(package=PKG, signal=11, stamp=EPOCH, platform='libunity.so'):
    prefix = f'{stamp}.300  1000  1000 F DEBUG   : '
    return '\r\n'.join(prefix + line for line in [
        f'pid: 333, tid: 880, name: frida-agent-emu  >>> {package} <<<',
        f'signal {signal} (SIGSEGV), code 1, fault addr 0xDEADBEEF',
        f'      #00 pc 000000000013db40 /private/path/{platform} (private)'])


def unity_crash(stamp=EPOCH, platform='frida-agent-arm64.so'):
    prefix = f'         {stamp}.669  333  880 E CRASH   : '
    return '\n'.join(prefix + line for line in [
        '*** *** *** *** *** *** *** ***',
        f'pid: 333, tid: 880, name: frida-agent-emu  >>> {PKG} <<<',
        'signal 6 (SIGABRT), code -6 (SI_TKILL), fault addr --------',
        f'      #00 pc 0000000000ff41b8  /private/path/{platform}',
        'No handler for signal 6'])


def inspect(monkeypatch, history='', log='', *, main='', header=None, confirmed=True):
    monkeypatch.setattr(diag, 'time', SimpleNamespace(monotonic=lambda: 101.))
    def read(cmd):
        if cmd.startswith('date '):
            return header if header is not None else f'{EPOCH} +0800\r\n12\r\n{BOOT}\r\nabsent\r\n'
        if cmd.startswith('dumpsys '):
            assert PKG in cmd and 'exit-info' in cmd
            return history
        if cmd.startswith('logcat -b main'):
            assert f'--pid={TARGET.pid} -d -T {EPOCH-7}.000' in cmd
            assert "CRASH:E '*:S'" in cmd and 'grep -E' in cmd and cmd.endswith('head -c 65536')
            return main
        assert 'logcat -b crash' in cmd and f'-d -T {EPOCH-7}.000' in cmd
        return log
    return diag.collect(TARGET, 100., 95., confirmed, shell=read, closing=NO_DELAY)


@pytest.mark.parametrize(('code', 'label'), [(0, 'unknown'), (1, 'self_exit'), (2, 'signaled'),
    (3, 'low_memory'), (4, 'java_crash'), (5, 'native_crash'), (6, 'anr'), (9, 'system'),
    (10, 'user_requested'), (11, 'user_requested'), (14, 'system'), (99, 'unknown')])
def test_exact_exit_type_and_signal_not_inferred_from_free_text(monkeypatch, code, label):
    result = inspect(monkeypatch, history(code))
    assert result['mumu_exit'] == label and result['mumu_evidence'] == 'exit_info'
    assert ('mumu_signal' in result) == (code in (2, 5))
    assert result.get('mumu_exit_code') == ('nonzero' if code == 1 else None)
    assert 'private' not in str(result)


@pytest.mark.parametrize('release,record', [('12', history), ('15', compact_history)])
def test_structured_exit_rows_select_only_the_bound_main_process(monkeypatch, release, record):
    header = f'{EPOCH} +0800\n{release}\n{BOOT}\nabsent\n'
    other = (record(package='com.android.webview:sandboxed_process0:service:0') +
             record(package=PKG + ':GP7Worker') + record(pid=444) +
             record(stamp='2026-12-29 09:01:30.000'))
    rows = other + record(2, 6) + '          description=reason=5 (CRASH_NATIVE) status=11\n'
    assert inspect(monkeypatch, rows, header=header) == dict(
        mumu_android=release, mumu_exit='signaled', mumu_signal='abrt', mumu_evidence='exit_info')
    assert inspect(monkeypatch, rows + record(), header=header)['mumu_evidence'] == 'conflict'
    for forged in (record().replace('pid=', 'description=pid='),
                   record().replace('reason=', 'description=reason='),
                   'description=private ' + record().lstrip(),
                   record(package=PKG + ':child') + f'description=process={PKG} reason=5 status=11\n'):
        assert inspect(monkeypatch, forged, header=header)['mumu_evidence'] == 'process_check'
    missing = record().replace('status=11', 'description=status=11')
    assert 'mumu_signal' not in inspect(monkeypatch, missing, header=header)


def test_native_thread_module_and_signal_require_same_target_and_crash_writer(monkeypatch):
    facts = inspect(monkeypatch, history(), native())
    assert facts == dict(mumu_android='12', mumu_evidence='both', mumu_exit='native_crash',
                         mumu_signal='segv', mumu_module='unity', mumu_thread='observer')
    changed = native().replace('1000  1000 F DEBUG   : signal', '1001  1001 F DEBUG   : signal')
    assert inspect(monkeypatch, log=changed)['mumu_exit'] == 'unknown'
    assert inspect(monkeypatch, log=native(platform='secret-file'))['mumu_module'] == 'other'
    conflict = inspect(monkeypatch, history(), native(signal=6))
    assert conflict == dict(mumu_android='12', mumu_evidence='conflict', mumu_exit='unknown')


def test_signaled_exit_and_empty_crash_buffer_use_same_thread_unity_report(monkeypatch):
    facts = inspect(monkeypatch, history(2, 6), main=unity_crash(), confirmed=False)
    assert facts == dict(mumu_android='12', mumu_evidence='both', mumu_exit='native_crash',
                         mumu_signal='abrt', mumu_module='observer', mumu_thread='observer')
    assert diag.clean_details(dict(BASE, **facts)) == dict(BASE, **facts)
    assert inspect(monkeypatch, main=unity_crash()) == dict(facts, mumu_evidence='crash_log')
    assert inspect(monkeypatch, history(2, 6))['mumu_exit'] == 'signaled'


@pytest.mark.parametrize(('before', 'after'), [
    ('333  880 E', '444  880 E'), ('333  880 E', '333  881 E'), ('pid: 333', 'pid: 444'),
    ('tid: 880', 'tid: 881'), (PKG, PKG + ':GP7Worker'), (PKG, PKG + '.other'),
    ('333  880 E CRASH   : signal', '333  881 E CRASH   : signal'),
    ('333  880 E CRASH   : signal', '334  880 E CRASH   : signal'),
    ('CRASH', 'DEBUG'), ('signal 6 (SIGABRT)', 'signal 6 (SIGSEGV)'),
    ('signal 6 (SIGABRT)', 'other signal 6 (SIGABRT)'),
    (f'{EPOCH}.669', f'{EPOCH-100}.669'),
])
def test_unbound_or_malformed_main_log_cannot_upgrade_os_signal(monkeypatch, before, after):
    facts = inspect(monkeypatch, history(2, 6), main=unity_crash().replace(before, after))
    assert facts == dict(mumu_android='12', mumu_evidence='exit_info', mumu_exit='signaled',
                         mumu_signal='abrt')


def test_unity_log_cannot_splice_frames_or_borrow_delayed_signal(monkeypatch):
    report = unity_crash().splitlines()
    second = report[2].replace('6 (SIGABRT)', '11 (SIGSEGV)')
    ambiguous = '\n'.join(report[:3] + [second] + report[3:])
    assert inspect(monkeypatch, main=ambiguous)['mumu_evidence'] == 'conflict'
    report[3] = report[3].replace('333  880 E', '333  881 E')
    assert 'mumu_module' not in inspect(monkeypatch, main='\n'.join(report))
    report[1] = report[1].replace(str(EPOCH), str(EPOCH - 4))
    assert inspect(monkeypatch, main='\n'.join(report))['mumu_exit'] == 'unknown'


def test_android_dump_and_matching_unity_log_describe_one_fault(monkeypatch):
    dump = native(signal=6, platform='frida-agent-arm64.so').replace('SIGSEGV', 'SIGABRT')
    for log in (dump, dump.rsplit('\r\n', 1)[0]):
        assert inspect(monkeypatch, history(2, 6), log, main=unity_crash()) == dict(
            mumu_android='12', mumu_evidence='both', mumu_exit='native_crash',
            mumu_signal='abrt', mumu_module='observer', mumu_thread='observer')
    for other in (native(), dump.replace('tid: 880', 'tid: 881'),
                  dump.replace('frida-agent-arm64.so', 'libunity.so'),
                  dump.replace('frida-agent-emu', 'UnityMain'),
                  dump.replace(str(EPOCH), str(EPOCH-4)), dump + '\n' + dump):
        assert inspect(monkeypatch, log=other, main=unity_crash())['mumu_evidence'] == 'conflict'
    for incompatible in (history(10), history(2, 11), history(5, 11)):
        assert inspect(monkeypatch, incompatible, main=unity_crash()) == dict(
            mumu_android='12', mumu_evidence='conflict', mumu_exit='unknown')


@pytest.mark.parametrize('missing', ['main', 'crash'])
def test_native_log_buffers_have_independent_read_budgets(monkeypatch, missing):
    monkeypatch.setattr(diag, 'time', SimpleNamespace(monotonic=lambda: 101.))
    def read(cmd):
        if cmd.startswith('date '):
            return f'{EPOCH} +0800\n12\n{BOOT}\nabsent\n'
        if cmd.startswith('dumpsys'):
            return ''
        if cmd.startswith('logcat -b ' + missing):
            raise subprocess.TimeoutExpired('adb', 1)
        return unity_crash() if cmd.startswith('logcat -b main') else native()
    facts = diag.collect(TARGET, 100., 95., True, shell=read, closing=NO_DELAY)
    assert facts['mumu_evidence'] == 'crash_log'
    assert facts['mumu_signal'] == ('abrt' if missing == 'crash' else 'segv')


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


def replay(monkeypatch, first, late, *, seconds_per_read=0):
    now = 101.
    calls = []
    monkeypatch.setattr(diag, 'time', SimpleNamespace(monotonic=lambda: now))

    def wait(seconds):
        nonlocal now
        assert 0 <= seconds <= 1.2
        now += seconds
        return False

    def read(cmd):
        nonlocal now
        now += seconds_per_read
        kind = ('probe' if cmd.startswith('date ') else 'history' if cmd.startswith('dumpsys ')
                else 'main' if cmd.startswith('logcat -b main ') else 'crash')
        calls.append(kind)
        attempt = calls.count('probe')
        assert 1 <= attempt <= 2
        data = first if attempt == 1 else late
        if kind == 'probe':
            return data.get(kind, f'{EPOCH+attempt-1} +0800\n15\n{BOOT}\nabsent\n')
        if kind in ('main', 'crash') and not seconds_per_read:
            assert f'-T {EPOCH-7}.000' in cmd
        return data.get(kind, '')

    closing = SimpleNamespace(wait=wait, is_set=lambda: False)
    result = diag.collect(TARGET, 100., 95., True, shell=read, closing=closing)
    return result, calls


def test_android15_main_process_self_exit_is_terminal_even_with_zero_uids(monkeypatch):
    rows = ('        ApplicationExitInfo #0:\n'
            '          timestamp=2026-12-29 09:02:03.456 pid=333 realUid=0 packageUid=0 definingUid=0 user=0\n'
            f'          process={PKG} reason=1 (EXIT_SELF) subreason=0 (UNKNOWN) status=0\n')
    details, calls = replay(monkeypatch, dict(history=rows), {})
    assert details == dict(mumu_android='15', mumu_exit='self_exit', mumu_evidence='exit_info',
                           mumu_exit_code='zero')
    assert calls == ['probe', 'history', 'crash', 'main']


@pytest.mark.parametrize('record', [history, compact_history])
def test_self_exit_code_requires_a_trusted_status_and_unique_exit(monkeypatch, record):
    for status, expected in [(0, 'zero'), (1, 'nonzero'), (11, 'nonzero'), (255, 'nonzero')]:
        details = inspect(monkeypatch, record(1, status))
        assert details['mumu_exit_code'] == expected and 'mumu_signal' not in details
    for status in ('', '00', '0x0', '-1', '256', '0.0', 'private', '0 status=1', '0\n    status=1'):
        details = inspect(monkeypatch, record(1, status))
        assert details['mumu_exit'] == 'self_exit' and 'mumu_exit_code' not in details
    for untrusted in (record(1, 0).replace('status=0', ''), record(1, 0).replace('status=', 'description=status='),
                      record(1, 0) + record(1, 0)):
        assert 'mumu_exit_code' not in inspect(monkeypatch, untrusted)
    assert 'mumu_exit_code' not in inspect(monkeypatch, record(1, 0), native())
    late, _ = replay(monkeypatch, {}, dict(history=record(1, 0)))
    assert late['mumu_exit_code'] == 'zero'


@pytest.mark.parametrize('first,expected_retry', [
    ({}, ['probe', 'history', 'crash', 'main']),
    (dict(history=compact_history(2, 6)), ['probe', 'crash', 'main']),
    (dict(main=unity_crash()), ['probe', 'history']),
])
def test_publication_lag_rechecks_only_missing_sources(monkeypatch, first, expected_retry):
    late = dict(history=compact_history(2, 6), main=unity_crash())
    details, calls = replay(monkeypatch, first, late)
    assert calls == ['probe', 'history', 'crash', 'main'] + expected_retry
    assert details == dict(mumu_android='15', mumu_exit='native_crash', mumu_evidence='both',
                           mumu_signal='abrt', mumu_thread='observer', mumu_module='observer')


def test_late_sources_keep_original_window_and_cannot_splice_or_overwrite_conflict(monkeypatch):
    lines = unity_crash().splitlines()
    late = dict(history=compact_history(stamp='2026-12-29 09:02:05.123'),
                crash=native(stamp=EPOCH + 2), main='\n'.join(lines[2:]))
    details, _ = replay(monkeypatch, dict(main='\n'.join(lines[:2])), late)
    assert details == dict(mumu_android='15', mumu_exit='unknown', mumu_evidence='process_check')
    details, _ = replay(monkeypatch, dict(history=compact_history(2, 6)), dict(crash=native()))
    assert details['mumu_evidence'] == 'conflict'
    details, calls = replay(monkeypatch, dict(history=history()+history()), dict(history=history()))
    assert details['mumu_evidence'] == 'conflict' and calls.count('probe') == 1


@pytest.mark.parametrize('stat', ['absent', '333 (abc) S ' + '0 ' * 18 + '66'])
def test_late_record_requires_same_guest_and_pid_generation(monkeypatch, stat):
    probe = f'{EPOCH} +0800\n15\n{BOOT}\n{stat}\n'
    first = dict(probe=probe, history=compact_history(2, 6))
    for unexpected in ('', probe.replace(BOOT, 'new boot'), probe.replace('+0800', '-0800'),
                       probe.replace(str(EPOCH), str(EPOCH+50)), probe.replace(stat, 'unreadable'),
                       probe.replace(stat, '333 (abc) S ' + '0 ' * 18 + '77')):
        details, calls = replay(monkeypatch, first, dict(probe=unexpected, main=unity_crash()))
        assert details['mumu_exit'] == 'signaled' and calls[4:] == ['probe']
    details, _ = replay(monkeypatch, first, dict(probe=probe, main=unity_crash()))
    assert details['mumu_evidence'] == 'both'


def test_no_second_scan_for_live_or_unreadable_pid_or_exhausted_budget(monkeypatch):
    for stat, reads in [('unreadable', 4), ('333 (abc) S ' + '0 ' * 18 + '55', 1)]:
        probe = f'{EPOCH} +0800\n15\n{BOOT}\n{stat}\n'
        _, calls = replay(monkeypatch, dict(probe=probe), dict(history=history()))
        assert len(calls) == reads
    _, calls = replay(monkeypatch, {}, dict(history=history()), seconds_per_read=1.)
    assert calls == ['probe', 'history', 'crash', 'main']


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
                                _check_process_identity=lambda: None,
                                diagnostics=bridge.ConnectionDiagnostics(connection_ok=True,
                                    version_status=VersionStatus.COMPATIBLE, version_actual='2.8.01'))
    observer = FridaEventObserver(collector, 'endpoint')
    observer.binding.begin_session()
    observer.session, observer.script = SimpleNamespace(is_detached=False), SimpleNamespace(is_destroyed=False)
    observer.status = ObserverStatus.READY
    return SimpleNamespace(collector=collector, observer=observer, closed=False, event_status='recording')


def test_shutdown_interrupts_optional_second_scan(tmp_path, monkeypatch):
    tracker = diag.IncidentMonitor(tmp_path)
    waiting = diag.Event()
    calls = []
    wait = tracker._closing.wait

    def observe_wait(seconds):
        waiting.set()
        return wait(seconds)

    def read(target, cmd):
        calls.append(cmd)
        if cmd.startswith('date '):
            return f'{EPOCH} +0800\n15\n{BOOT}\nabsent\n'
        return ''

    monkeypatch.setattr(diag.Target, 'shell', read)
    monkeypatch.setattr(tracker._closing, 'wait', observe_wait)
    tracker.lost(session(), 'playing', ProcessChanged('gone'))
    job = tracker.jobs[0]
    assert waiting.wait(3)
    tracker.drain(lambda *_: None, closing=True)
    assert job.result(3)['details']['mumu_evidence'] == 'process_check'
    assert len(calls) == 4


def test_loss_uses_frozen_target_one_job_per_loss_and_fresh_attempts(tmp_path, monkeypatch):
    from threading import Event
    gate = Event()
    calls = []

    def collect(target, when, live, confirmed, *, closing):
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


def test_optional_fields_require_their_owning_fact_and_accept_old_receipts(tmp_path):
    old = dict(BASE, mumu_exit='self_exit', mumu_evidence='exit_info')
    assert diag.clean_details(old) == old
    valid = dict(old, mumu_exit_code='nonzero', mumu_attach='first_in_worker', mumu_attach_step='load_script')
    assert diag.clean_details(valid) == valid
    diag.save_incident(tmp_path, RUN, UTC, valid)
    assert json.loads((tmp_path / 'mumu-last-incident.json').read_text())['details'] == valid
    for invalid in (dict(old, mumu_attach_step='ready'), dict(valid, mumu_exit='signaled'),
                    dict(valid, mumu_exit_code=0), dict(valid, mumu_attach_step='private')):
        assert diag.clean_details(invalid) is None


@pytest.mark.parametrize('step', ['session', 'prepare_script', 'create_script', 'load_script', 'wait_ready', 'ready'])
def test_step_from_current_audit_survives_retirement(tmp_path, monkeypatch, step):
    tracker = diag.IncidentMonitor(tmp_path)
    owner = session()
    monkeypatch.setattr(tracker, '_read', lambda *args: args[-1])
    tracker.observe('observer_starting', owner)
    tracker.observe('observer_ready' if step == 'ready' else 'observer_error', owner,
                    {'mumu_attach_step': step, 'reason': 'private'})
    owner.observer = None
    tracker.lost(owner, 'playing')
    facts = tracker.jobs[0].result(3)
    tracker.drain(lambda *_: None, closing=True)
    assert facts['mumu_attach_step'] == step and facts['mumu_attach'] == 'first_in_worker'
    assert 'private' not in str(facts)


@pytest.mark.parametrize('case', ['live', 'invalid', 'error', 'waiting', 'retry', 'preflight', 'new_owner', 'reset'])
def test_live_step_cannot_leak_between_attempts_or_override_error_audit(tmp_path, monkeypatch, case):
    tracker = diag.IncidentMonitor(tmp_path)
    owner = session()
    monkeypatch.setattr(tracker, '_read', lambda *args: args[-1])
    tracker.observe('observer_starting', owner)
    owner.observer.mumu_attach_step = 'create_script'
    if case == 'invalid':
        owner.observer.mumu_attach_step = ['private']
    elif case == 'error':
        tracker.observe('observer_error', owner, {'mumu_attach_step': ['private']})
    elif case != 'live':
        tracker.observe('observer_ready', owner, {'mumu_attach_step': 'ready'})
        if case == 'waiting':
            tracker.observe('observer_waiting', owner)
        elif case == 'retry':
            owner.observer = session().observer
            tracker.observe('observer_starting', owner)
            owner.observer.mumu_attach_step = 'session'
        elif case == 'preflight':
            owner.event_status = 'attaching'
        elif case == 'new_owner':
            owner.observer = session().observer
        else:
            tracker.reset(True)
    tracker.lost(owner, 'playing')
    facts = tracker.jobs[0].result(3)
    tracker.drain(lambda *_: None, closing=True)
    assert facts.get('mumu_attach_step') == {'live': 'create_script', 'retry': 'session'}.get(case)
    if case == 'retry':
        assert facts['mumu_attach'] == 'repeat_in_worker'


@pytest.mark.parametrize('kind, data, expected', [
    ('observer_starting', {'agent': 'first'}, 'first'),
    ('observer_starting', {'agent': 'reuse', 'serial': 'private'}, 'reuse'),
    ('observer_starting', {'agent': 'private'}, None),
    ('observer_waiting', {'code': 'service_changed'}, 'conflict'),
    ('observer_waiting', {'code': 'observer_busy'}, 'waiting'),
    ('observer_waiting', {'code': 'private'}, None),
])
def test_bound_agent_mode_is_distinct_from_this_workers_attach_count(tmp_path, monkeypatch, kind, data, expected):
    tracker = diag.IncidentMonitor(tmp_path)
    owner = session()
    monkeypatch.setattr(tracker, '_read', lambda *args: args[-1])
    tracker.reset(True)
    if kind == 'observer_waiting':
        tracker.observe('observer_starting', owner, {'agent': 'first'})
        tracker.observe('observer_ready', owner)
    tracker.observe(kind, owner, data)
    tracker.lost(owner, 'playing')
    facts = tracker.jobs[0].result(3)
    tracker.drain(lambda *_: None, closing=True)
    assert facts.get('mumu_agent') == expected
    assert 'private' not in str(facts)
    if kind == 'observer_waiting':
        assert facts['mumu_observer'] == 'waiting'
        assert 'mumu_attach' not in facts and 'mumu_since_ready' not in facts
    else:
        assert facts['mumu_attach'] == 'first_in_worker'
    tracker.reset(True)
    assert tracker.agent is None


def test_loss_before_retry_admission_omits_previous_wait_reason(tmp_path, monkeypatch):
    tracker = diag.IncidentMonitor(tmp_path)
    owner = session()
    monkeypatch.setattr(tracker, '_read', lambda *args: args[-1])
    tracker.reset(True)
    tracker.observe('observer_waiting', owner, {'code': 'observer_busy'})
    owner.event_status = 'attaching'
    tracker.lost(owner, 'playing')
    facts = tracker.jobs[0].result(3)
    tracker.drain(lambda *_: None, closing=True)
    assert facts == dict(mumu_stage='attaching', mumu_observer='attaching')


@pytest.mark.parametrize('fault', [None, 'different_target', 'birth', 'dead', 'script', 'changed_options',
                                  'unknown_version', 'different_build', 'new_birth', 'new_script', 'cursor'])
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
    elif fault == 'unknown_version':
        owner.collector.diagnostics.version_status = VersionStatus.UNKNOWN
    elif fault == 'different_build':
        owner.collector.diagnostics.version_actual = '2.7.91'
    elif fault == 'new_birth':
        owner.collector.core.mc.process_instance = (BOOT, TARGET.birth + 1)
        owner.observer.binding.reset()  # Queue reset cannot renew attachment ownership.
    elif fault in ('new_script', 'cursor'):
        def changed():
            if fault == 'new_script':
                owner.observer.script = SimpleNamespace(is_destroyed=False)
            else:
                owner.observer._cursor_lifetime = object()
        owner.collector._check_process_identity = changed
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
        result = diag.collect(TARGET, 100., 95., True, shell=read, closing=NO_DELAY)
        assert result['mumu_exit'] == 'native_crash' and result['mumu_evidence'] == expected


def test_startup_detach_and_process_change_share_first_incident(tmp_path, monkeypatch):
    calls = []
    def read(target, when, live, confirmed, *, closing):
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
    diagnostic = bridge.ConnectionDiagnostics(selected_serial=TARGET.serial, version_actual='2.8.01',
                                              connection_ok=True, version_status=VersionStatus.COMPATIBLE)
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
