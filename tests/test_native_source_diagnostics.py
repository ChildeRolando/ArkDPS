"""Low-frequency evidence survives source changes and journal rotation, never authorizes replay."""
from copy import deepcopy
import json

import pytest

from capture_cli import json_value
from desktop_audit import DesktopCaptureJournal
from event_observer import ObserverStatus
from event_probe import ObserverReadRetry
from metrics import (NATIVE_RECOVERY_COUNTERS, sanitize_native_runtime_failure,
                     sanitize_native_source_diagnostics, sanitize_native_vm_memory,
                     sanitize_native_retained_state)
from native_pc import native_hook_source as native
from test_native_transport_recovery import TestPipe, configured_probe, receipt


def vm_memory(**changes):
    value = dict(version=1, available=True, sample_id=7, queue_epoch=1,
        sampled_at_qpc=123456, qpc_frequency=10000000, duration_us=12,
        malloc_size=900, memory_used_size=800, malloc_limit=536870912,
        object_count=20, atom_count=10, shape_count=5, array_count=3,
        binary_object_count=2, binary_object_size=100)
    return dict(value, **changes)


def retained(**changes):
    return dict(dict(version=1, sample_id=7, queue_epoch=1, configuration_count=2,
        role_count=5, receiver_count=0, replay_depth=0, pending_retirement=False,
        js_available=False), **changes)


def diagnostic(**changes):
    return dict(dict(version=1, pid=42, process_created_filetime=100, queue_epoch=1,
        utc='2026-12-03T05:06:07.123456+00:00',
        recovery=dict.fromkeys(NATIVE_RECOVERY_COUNTERS, 0), vm_memory=vm_memory(),
        retained_state=retained()), **changes)


@pytest.mark.parametrize('changes', [dict(object_count=True), dict(sample_id=0),
    dict(queue_epoch=0), dict(qpc_frequency=0), dict(malloc_size=-1), dict(malloc_limit=2**64-1)])
def test_invalid_vm_measurement_is_unavailable_not_an_invented_zero(changes):
    assert sanitize_native_vm_memory(vm_memory(**changes)) is None
    clean = sanitize_native_source_diagnostics(diagnostic(vm_memory=vm_memory(**changes)))
    assert 'vm_memory' not in clean and clean['recovery']['queue_successes'] == 0


def allocator_sample(**changes):
    return dict(dict(version=1, available=False, allocator_only=True, sample_id=7, queue_epoch=1,
        sampled_at_qpc=123456, qpc_frequency=10000000, duration_us=3,
        malloc_size=900, malloc_limit=536870912), **changes)


def test_allocator_sample_survives_resanitization_without_inventing_a_heap_survey():
    supplied = diagnostic(queue_epoch=2, vm_memory=allocator_sample(secret='PRIVATE'),
                          retained_state=retained(js_available=True, event_count=13))
    clean = sanitize_native_source_diagnostics(supplied)
    assert clean['vm_memory'] == allocator_sample()
    assert clean['vm_memory']['sample_id'] == clean['retained_state']['sample_id']
    assert clean['retained_state']['event_count'] == 13
    assert sanitize_native_source_diagnostics(clean) == clean
    assert 'vm_memory' not in sanitize_native_source_diagnostics(diagnostic(vm_memory=allocator_sample(queue_epoch=2)))
    assert sanitize_native_vm_memory(dict(version=1, available=False)) == dict(version=1, available=False)


@pytest.mark.parametrize('changes', [dict(available=True), dict(allocator_only=1), dict(sample_id=0),
    dict(malloc_size=True), dict(malloc_limit=2**53), dict(object_count=0), dict(memory_used_size=900)])
def test_allocator_sample_rejects_ambiguous_or_invalid_measurements(changes):
    assert sanitize_native_vm_memory(allocator_sample(**changes)) is None


def test_cached_measurement_keeps_its_sample_epoch_and_never_takes_payloads():
    supplied = diagnostic(queue_epoch=3, vm_memory=vm_memory(private='PRIVATE_PAYLOAD'),
        retained_state=retained(private='PRIVATE_UID', event_count=999), token='PRIVATE_TOKEN')
    clean = sanitize_native_source_diagnostics(supplied)
    assert clean['queue_epoch'] == 3 and clean['vm_memory']['queue_epoch'] == 1
    assert clean['vm_memory']['sample_id'] == clean['retained_state']['sample_id'] == 7
    assert clean['retained_state']['js_available'] is False
    assert 'event_count' not in clean['retained_state'] and 'PRIVATE' not in repr(clean)
    future = sanitize_native_source_diagnostics(diagnostic(vm_memory=vm_memory(queue_epoch=2)))
    assert 'vm_memory' not in future


def test_recovery_checkpoint_rejects_successes_without_an_attempt():
    supplied = diagnostic()
    supplied['recovery']['queue_successes'] = 1
    assert sanitize_native_source_diagnostics(supplied) is None


@pytest.mark.parametrize('utc', ['PRIVATE_TIME', '2026-12-03T05:06:07+08:00',
                               '2026-12-03T25:06:07+00:00', True])
def test_invalid_observation_utc_is_omitted_without_relabeling_vm_sample(utc):
    clean = sanitize_native_source_diagnostics(diagnostic(utc=utc))
    assert 'utc' not in clean and clean['vm_memory']['sampled_at_qpc'] == 123456
    legacy = diagnostic()
    legacy.pop('utc')
    assert 'utc' not in sanitize_native_source_diagnostics(legacy)


def test_retained_js_measurement_keeps_known_subsystems_without_inventing_missing_zeroes():
    fields = ('event_count context_count event_bytes journal_marks journal_metadata_bytes '
              'formula_threads formula_candidates shield_frames shield_targets '
              'shield_unknown_frames shield_unknown_targets scope_graphs publication_graphs mode_entries').split()
    supplied = retained(js_available=True, **dict.fromkeys(fields, 0))
    assert sanitize_native_retained_state(supplied) == supplied
    partial = retained(js_available=True, event_count=5, journal_marks=2, private='PRIVATE')
    assert sanitize_native_retained_state(partial) == retained(js_available=True, event_count=5, journal_marks=2)
    assert 'shield_targets' not in sanitize_native_retained_state(partial)
    supplied['shield_targets'] = True
    assert sanitize_native_retained_state(supplied) == retained()


@pytest.mark.parametrize('kind', [0, 1, 2])
def test_provider_exception_identity_keeps_unknown_without_granting_recovery(kind):
    failure = dict(version=1, stage=6, cause=3, json_exception_id=0,
        record=dict(ticket='99', hook_id=1, edge=0), script_lines=[], vm_failure=True)
    provider = dict(version=1, exception_kind=kind, operation=13, ticket='99', lease_nonce='1')
    clean = sanitize_native_runtime_failure(dict(failure, provider_failure=dict(provider, text='PRIVATE')))
    assert clean == dict(failure, provider_failure=provider)
    assert 'vm_exception_kind' not in clean and 'terminal_failure_code' not in clean
    assert sanitize_native_runtime_failure(dict(failure, provider_failure=dict(provider, ticket='98'))) == failure
    assert sanitize_native_runtime_failure(dict(failure, provider_failure=dict(provider, operation=14))) == failure
    sampling = dict(failure, record=None, provider_failure=dict(provider, ticket='0'))
    assert sanitize_native_runtime_failure(sampling) == sampling
    measured = sanitize_native_runtime_failure(dict(failure,
        provider_failure=dict(provider, malloc_size=1234)))['provider_failure']
    assert ('malloc_size' in measured) is (kind in (1, 2))


def test_normal_mode_samples_are_rate_limited_and_source_birth_retires_old_measurements(monkeypatch):
    clock, records = [0.], []
    monkeypatch.setattr(native.time, 'monotonic', lambda: clock[0])
    response = dict(queue_epoch=1, native_async_capture=dict(vm_memory=vm_memory(), retained_state=retained()))
    probe = configured_probe(TestPipe(lambda *_: deepcopy(response)))
    probe.set_request_timing_audit(lambda *row: records.append(row), enabled=lambda: False)
    for clock[0] in (0., 1., 9.99, 10.):
        assert probe._raw_request('mark')['native_async_capture']['vm_memory']['sample_id'] == 7
    snapshots = [data for kind, data in records if kind == 'native_source_diagnostics']
    assert len(snapshots) == 2 and snapshots[0]['vm_memory'] == snapshots[1]['vm_memory']
    assert all(row['utc'].endswith('+00:00') for row in snapshots)
    probe._note_recovery('queue', 'attempts')
    probe._owned_process_instance = (43, 101)
    probe._audit_source_diagnostics(force=True)
    latest = records[-1][1]
    assert latest['pid'] == 43 and latest['process_created_filetime'] == 101
    assert 'vm_memory' not in latest and latest['recovery']['queue_attempts'] == 0


def test_invalid_later_failure_cannot_erase_the_last_verified_cause():
    probe = configured_probe(TestPipe(lambda *_: dict(queue_epoch=1)))
    records = []
    probe.set_request_timing_audit(lambda *row: records.append(row))
    failure = dict(version=1, stage=6, cause=3, json_exception_id=0,
        record=dict(ticket='99', hook_id=1, edge=0), script_lines=[], vm_failure=True)
    probe._audit_source_diagnostics(runtime_failure=failure, force=True)
    first_utc = records[-1][1]['last_runtime_failure_utc']
    probe._native_queue_generation = 2
    probe._audit_source_diagnostics(runtime_failure=failure, force=True)
    assert records[-1][1]['last_runtime_failure_epoch'] == 1
    assert records[-1][1]['last_runtime_failure_utc'] == first_utc
    probe._audit_source_diagnostics(runtime_failure=dict(text='PRIVATE_INVALID'), force=True)
    assert records[-1][1]['last_runtime_failure'] == failure
    assert 'PRIVATE' not in repr(records)


def test_pipe_cause_retains_original_epoch_and_utc_across_queue_change_and_rotation(tmp_path):
    probe = configured_probe(TestPipe(lambda *_: dict(queue_epoch=1)))
    records = []
    probe.set_request_timing_audit(lambda *row: records.append(row))
    failure = dict(version=1, reason='response_closed', stage='read',
                   request_id=10, request_bytes=40, response_bytes=0)
    probe._audit_source_diagnostics(pipe_failure=failure, force=True)
    first_utc = records[-1][1]['last_pipe_failure_utc']
    probe._native_queue_generation = 2
    probe._audit_source_diagnostics(pipe_failure=failure, force=True)
    latest = records[-1][1]
    assert latest['queue_epoch'] == 2 and latest['last_pipe_failure_epoch'] == 1
    assert latest['last_pipe_failure_utc'] == first_utc
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            segment_bytes=1, total_bytes=8192,
            header=lambda *_args, **_kwargs: dict(kind='log_header', data={})) as journal:
        journal.write('native_source_diagnostics', latest)
        journal.write('capture_retry', dict(error_type='CaptureRetry'))
    rows = [json.loads(line) for line in sorted(tmp_path.glob('wpf-*.jsonl'))[-1].read_text(encoding='utf-8').splitlines()]
    checkpoint = rows[1]['data']
    assert checkpoint['last_pipe_failure_epoch'] == 1 and checkpoint['last_pipe_failure_utc'] == first_utc
    probe._owned_process_instance = (43, 101)
    probe._audit_source_diagnostics(force=True)
    assert 'last_pipe_failure' not in records[-1][1]


def test_actual_reconnect_attempts_failures_and_successes_are_counted_without_reset(monkeypatch):
    clock = [0.]
    monkeypatch.setattr(native.time, 'monotonic', lambda: clock[0])
    original = TestPipe(lambda *_: original.drop())
    probe = configured_probe(original)
    probe._committed_sequence = probe._acknowledged_sequence = 8
    with pytest.raises(ObserverReadRetry):
        probe._raw_request('mark')
    def unavailable(*_args, **_kwargs):
        raise OSError(2, 'owned fixture unavailable')
    probe.pipe_factory = unavailable
    with pytest.raises(ObserverReadRetry):
        probe._raw_request('mark')
    replacement = TestPipe(lambda operation, args: receipt(acknowledged=8, delivered=8)
                           if operation == 'resume' else dict(queue_epoch=1, ready=True))
    clock[0] = probe.reconnect_interval + 1
    probe.pipe_factory = lambda *_args, **_kwargs: replacement
    assert probe._raw_request('mark') == dict(ready=True)
    counts = probe._diagnostic_recovery
    assert (counts['transport_attempts'], counts['transport_failures'], counts['transport_successes']) == (2, 1, 1)
    assert counts['transport_retries'] >= 1
    assert counts['queue_attempts'] == 0 and probe._acknowledged_sequence == 8


@pytest.mark.parametrize('code', [4, 10, True, '4', None, 0, 256])
def test_recovery_audit_keeps_only_the_reporting_queues_numeric_cause(code):
    reply = dict(queue_epoch=1, retry=True, mark_retry_reason='native_queue_recovery_required',
                 native_queue_generation=1, native_queue_failure_code=code)
    probe = configured_probe(TestPipe(lambda *_: reply.copy()))
    records = []
    probe.set_request_timing_audit(lambda *row: records.append(row), enabled=lambda: False)
    with pytest.raises(ObserverReadRetry):
        probe._raw_request('mark')
    event, data = records[-1]
    assert event == 'native_source_diagnostics' and data['queue_epoch'] == 1
    if type(code) is int and 1 <= code <= 255:
        assert data['queue_recovery_code'] == code
    else:
        assert 'queue_recovery_code' not in data
    probe._native_queue_generation = 2
    probe._audit_source_diagnostics(force=True)
    assert 'queue_recovery_code' not in records[-1][1]


def test_queue_drain_retry_is_distinct_from_failure_and_keeps_real_ack():
    responses = iter([dict(queue_epoch=1, retry=True),
        dict(queue_epoch=2, native_queue_reset=dict(version=1, generation=2, sequence=10))])
    probe = configured_probe(TestPipe(lambda *_: next(responses)))
    probe.queue_recovery_generation = 1
    probe._committed_sequence = probe._acknowledged_sequence = 7
    with pytest.raises(ObserverReadRetry):
        probe.recover_event_queue()
    assert probe.recover_event_queue() == dict(version=1, generation=2, sequence=10)
    counts = probe._diagnostic_recovery
    assert (counts['queue_attempts'], counts['queue_successes'], counts['queue_failures'], counts['queue_retries']) == (2, 1, 0, 1)
    assert probe._acknowledged_sequence == 7 and probe._native_queue_generation == 2


@pytest.mark.parametrize('fault', ['sink', 'sanitize'])
def test_diagnostic_oom_does_not_fail_or_advance_the_source(monkeypatch, fault):
    response = dict(queue_epoch=1, native_async_capture=dict(vm_memory=vm_memory()))
    probe = configured_probe(TestPipe(lambda *_: deepcopy(response)))
    def oom(*_args, **_kwargs):
        raise MemoryError('owned diagnostic OOM')
    probe.set_request_timing_audit(oom if fault == 'sink' else lambda *_: None)
    if fault == 'sanitize':
        monkeypatch.setattr(native, 'sanitize_native_vm_memory', oom)
    probe._raw_request('mark')
    assert probe.status is ObserverStatus.READY and probe._acknowledged_sequence == 0


@pytest.mark.parametrize('debug', [False, True])
@pytest.mark.parametrize('measurement', [vm_memory, allocator_sample])
def test_rotation_replays_only_latest_source_bound_evidence_with_debug_off_or_on(tmp_path, debug, measurement):
    header = lambda *_args, **_kwargs: dict(kind='log_header', data={})
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            segment_bytes=1, total_bytes=8192, header=header, debug_mode=debug) as journal:
        data = diagnostic(queue_epoch=3, vm_memory=measurement())
        data['recovery'].update(queue_attempts=2, queue_successes=2)
        journal.write('native_source_diagnostics', dict(data, private='PRIVATE'))
        journal.write('capture_retry', dict(error_type='CaptureRetry'))
    second = sorted(tmp_path.glob('wpf-*.jsonl'))[-1]
    rows = [json.loads(line) for line in second.read_text(encoding='utf-8').splitlines()]
    assert [row['kind'] for row in rows] == ['log_header', 'native_source_diagnostics_checkpoint', 'capture_retry']
    assert rows[1]['data'] == data and 'PRIVATE' not in second.read_text(encoding='utf-8')


def test_rotation_checkpoint_encoding_oom_cannot_break_the_next_record(tmp_path, monkeypatch):
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            segment_bytes=1, total_bytes=8192,
            header=lambda *_args, **_kwargs: dict(kind='log_header', data={})) as journal:
        journal.write('native_source_diagnostics', diagnostic())
        encode = journal._encode
        def fail_checkpoint(record):
            if record['kind'] == 'native_source_diagnostics_checkpoint':
                raise MemoryError('owned checkpoint OOM')
            return encode(record)
        monkeypatch.setattr(journal, '_encode', fail_checkpoint)
        journal.write('capture_retry', dict(error_type='CaptureRetry'))
    rows = [json.loads(line) for line in sorted(tmp_path.glob('wpf-*.jsonl'))[-1].read_text(encoding='utf-8').splitlines()]
    assert [row['kind'] for row in rows] == ['log_header', 'capture_retry']
