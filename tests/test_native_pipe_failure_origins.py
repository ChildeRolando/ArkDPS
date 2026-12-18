"""Failure origin survives real pipe parsing without changing source authority."""
import json
from threading import Lock

import pytest

from event_observer import ObserverStatus
from event_probe import ObserverReadRetry
from native_pc import native_hook_source as module
from test_native_pc_native_hooks import collector


def pipe_with_reply(reply, pipe_type=module.NativePipe):
    pipe = pipe_type.__new__(pipe_type)
    pipe._lock, pipe._id, pipe._poisoned = Lock(), 0, False
    pipe.handle, pipe._buffer = 1, bytearray(reply)
    pipe._io = lambda operation, buffer, size, deadline: size
    return pipe


@pytest.mark.parametrize('reply,reason,stage', [
    (b'private invalid JSON\n', 'invalid_json', 'decode'),
    (b'{"id":1,"id":1}\n', 'invalid_json', 'decode'),
    (b'{"id":2,"result":{}}\n', 'envelope_mismatch', 'envelope'),
    (b'{"id":1,"error":"private raw error"}\n', 'runtime_error', 'server'),
    (b'{"id":1,"result":null}\n', 'result_not_object', 'result'),
    (b'{"id":1,"result":{}}\nprivate tail', 'unsolicited_data', 'decode'),
])
def test_real_failure_origin_reaches_normal_journal(tmp_path, reply, reason, stage):
    from desktop_audit import DesktopCaptureJournal
    pipe = pipe_with_reply(reply)
    probe = module.NativeHookEventProbe(collector())
    probe._pipe, probe.status = pipe, ObserverStatus.READY
    audits = []
    with DesktopCaptureJournal(tmp_path, encoder=lambda x: x, warn=pytest.fail,
            header=lambda *_args, **_kwargs: {'kind': 'log_header', 'data': {}}) as journal:
        def sink(kind, data):
            audits.append((kind, data))
            journal.write(kind, data)
        probe.set_request_timing_audit(sink, enabled=lambda: False)
        with pytest.raises(RuntimeError) as caught:
            probe._raw_request('mark')
    assert pipe._poisoned and probe.status is ObserverStatus.FAILED
    diagnostic = audits[0][1]['native_pipe_failure']
    assert diagnostic == dict(version=1, reason=reason, stage=stage, request_id=1,
                              request_bytes=len(b'{"id":1,"operation":"mark"}\n'),
                              response_bytes=len(reply))
    assert caught.value.native_pipe_failure == diagnostic
    records = [json.loads(line) for line in next(tmp_path.glob('wpf-*.jsonl')).read_text(encoding='utf-8').splitlines()]
    failure, = [r['data'] for r in records if r['kind'] == 'native_hook_request_failed']
    assert failure['native_pipe_failure'] == diagnostic
    assert 'private' not in json.dumps(records)
    # A complete error reply still ends the authenticated source. No retry or ACK.
    with pytest.raises(RuntimeError):
        probe._raw_request('mark')
    assert len(audits) == 1


@pytest.mark.parametrize('operation,reason,stage', [
    ('WriteFile', 'write_no_progress', 'write'),
    ('ReadFile', 'response_closed', 'read'),
])
def test_eof_is_distinct_from_remote_runtime_error(operation, reason, stage):
    pipe = pipe_with_reply(b'')
    pipe._io = lambda current, buffer, size, deadline: 0 if current == operation else size
    with pytest.raises(RuntimeError) as caught:
        pipe.request('mark')
    assert caught.value.native_pipe_failure['reason'] == reason
    assert caught.value.native_pipe_failure['stage'] == stage
    assert pipe._poisoned


@pytest.mark.parametrize('original,reason', [
    (OSError(233, 'private I/O'), 'io_error'),
    (ObserverReadRetry('private timeout'), 'io_timeout'),
])
def test_io_exception_identity_and_poison_are_preserved(original, reason):
    pipe = pipe_with_reply(b'')
    def fail(*_args):
        raise original
    pipe._io = fail
    with pytest.raises(type(original)) as caught:
        pipe.request('mark')
    assert caught.value is original
    assert original.native_pipe_failure['reason'] == reason
    assert original.native_pipe_failure['stage'] == 'write'
    assert pipe._poisoned


def test_valid_not_ready_reply_is_not_a_transport_failure():
    pipe = pipe_with_reply(b'{"id":1,"result":{"retry":true,"mark_retry_reason":"raw_prefix_open"}}\n')
    probe = module.NativeHookEventProbe(collector())
    probe._pipe, probe.status = pipe, ObserverStatus.READY
    audits = []
    probe.set_request_timing_audit(lambda *row: audits.append(row), enabled=lambda: False)
    assert probe._raw_request('mark')['retry'] is True
    assert not pipe._poisoned and probe.status is ObserverStatus.READY and not audits


@pytest.mark.parametrize('unavailable', ['closed', 'poisoned'])
def test_unavailable_pipe_has_admission_evidence(unavailable):
    pipe = pipe_with_reply(b'')
    if unavailable == 'closed':
        pipe.handle = None
    else:
        pipe._poisoned = True
    with pytest.raises(RuntimeError) as caught:
        pipe.request('mark')
    assert caught.value.native_pipe_failure == dict(version=1, reason='unavailable',
        stage='admission', request_id=0, request_bytes=0, response_bytes=0)


@pytest.mark.parametrize('with_newline', [False, True])
def test_local_response_size_failure_is_not_a_remote_error(with_newline):
    pipe = pipe_with_reply(b'x' * (module.NativePipe.max_response_bytes + 1) +
                           (b'\n' if with_newline else b''))
    with pytest.raises(RuntimeError) as caught:
        pipe.request('mark')
    assert caught.value.native_pipe_failure['reason'] == 'response_too_large'
    assert caught.value.native_pipe_failure['stage'] == ('decode' if with_newline else 'read')
    assert pipe._poisoned


RUNTIME_FAILURE = dict(version=1, stage=6, cause=2, json_exception_id=403,
    record=dict(ticket='34901791', hook_id=15, edge=1), script_lines=[])


@pytest.mark.parametrize('failure,accepted', [
    (RUNTIME_FAILURE, True),
    (dict(RUNTIME_FAILURE, cause=True), False),
    (dict(RUNTIME_FAILURE, record=dict(ticket='01', hook_id=15, edge=1)), False),
    (dict(RUNTIME_FAILURE, script_lines=[dict(source=1, line=10, private='secret')]), True),
])
def test_remote_first_failure_context_does_not_grant_recovery(failure, accepted):
    reply = json.dumps(dict(id=1, error='private error', runtime_failure=failure)).encode() + b'\n'
    pipe = pipe_with_reply(reply)
    probe = module.NativeHookEventProbe(collector())
    probe._pipe, probe.status = pipe, ObserverStatus.READY
    audits = []
    probe.set_request_timing_audit(lambda *row: audits.append(row), enabled=lambda: False)
    with pytest.raises(RuntimeError, match='private error') as caught:
        probe._raw_request('mark')
    assert pipe._poisoned and probe.status is ObserverStatus.FAILED
    assert ('runtime_failure' in audits[0][1]) is accepted
    assert hasattr(caught.value, 'runtime_failure') is accepted
    assert 'private' not in json.dumps(audits)


def test_runtime_context_is_forbidden_on_success_envelope():
    reply = json.dumps(dict(id=1, result=dict(retry=True), runtime_failure=RUNTIME_FAILURE)).encode() + b'\n'
    pipe = pipe_with_reply(reply)
    with pytest.raises(RuntimeError, match='envelope mismatch') as caught:
        pipe.request('mark')
    assert pipe._poisoned
    assert caught.value.native_pipe_failure['reason'] == 'envelope_mismatch'


@pytest.mark.parametrize('operation', ['queue_reset', 'capture_status', 'configure_mode'])
def test_remote_failure_preserves_real_recovery_and_control_operation(operation):
    reply = json.dumps(dict(id=1, error='private error',
        runtime_failure=dict(RUNTIME_FAILURE, terminal_failure_code=6))).encode() + b'\n'
    pipe = pipe_with_reply(reply)
    probe = module.NativeHookEventProbe(collector())
    probe._pipe, probe.status = pipe, ObserverStatus.READY
    audits = []
    probe.set_request_timing_audit(lambda *row: audits.append(row), enabled=lambda: False)
    with pytest.raises(RuntimeError):
        probe._raw_request(operation, **(dict(generation=1) if operation == 'queue_reset' else {}))
    failure, = [data for kind, data in audits if kind == 'native_hook_request_failed']
    assert failure['op'] == operation
    assert failure['native_pipe_failure']['stage'] == 'server'
    assert pipe._poisoned and probe.status is ObserverStatus.FAILED
    assert 'private' not in json.dumps(audits)


def test_queue_reset_server_fatal_is_not_retried_as_a_transport_break():
    from test_native_transport_recovery import configured_probe
    failure = dict(RUNTIME_FAILURE, terminal_failure_code=6)
    reply = json.dumps(dict(id=1, error='private fatal error', runtime_failure=failure)).encode() + b'\n'
    pipe = pipe_with_reply(reply)
    probe = configured_probe(pipe)
    probe.queue_recovery_generation = 1
    probe.hook_disable_confirmed = False
    probe._committed_sequence = probe._acknowledged_sequence = 7
    lifetime = probe._cursor_lifetime
    probe.pipe_factory = lambda *_args, **_kwargs: pytest.fail('fatal source attempted transport resume')
    with pytest.raises(RuntimeError) as caught:
        probe.recover_event_queue()
    assert caught.value.runtime_failure['terminal_failure_code'] == 6
    assert pipe._poisoned and probe.status is ObserverStatus.FAILED and pipe._id == 1
    assert probe.has_owned_transport_failure() and not probe.hook_disable_confirmed
    assert probe._native_queue_generation == probe.queue_recovery_generation == 1
    assert probe._cursor_lifetime is lifetime and probe._acknowledged_sequence == 7
    counts = probe._diagnostic_recovery
    assert (counts['queue_attempts'], counts['queue_successes'], counts['queue_failures']) == (1, 0, 1)
    assert counts['transport_attempts'] == 0 and counts['transport_successes'] == 0
    with pytest.raises(RuntimeError):
        probe._raw_request('mark')
    assert pipe._id == 1


def test_typed_nonterminal_queue_rejection_keeps_the_pipe_for_a_real_retry():
    from test_native_transport_recovery import configured_probe
    reply = json.dumps(dict(id=1, result=dict(queue_epoch=1,
        native_request_error=dict(code='request_rejected', diagnostic='private request detail')))).encode() + b'\n'
    pipe = pipe_with_reply(reply)
    probe = configured_probe(pipe)
    probe.queue_recovery_generation = 1
    probe._committed_sequence = probe._acknowledged_sequence = 7
    with pytest.raises(module.NativeRequestRejected):
        probe.recover_event_queue()
    assert not pipe._poisoned and probe.status is ObserverStatus.READY and pipe._id == 1
    assert not probe.has_owned_transport_failure() and probe._acknowledged_sequence == 7
    pipe._buffer.extend(json.dumps(dict(id=2, result=dict(queue_epoch=2,
        native_queue_reset=dict(version=1, generation=2, sequence=10)))).encode() + b'\n')
    assert probe.recover_event_queue() == dict(version=1, generation=2, sequence=10)
    assert not pipe._poisoned and probe.status is ObserverStatus.READY and pipe._id == 2
    counts = probe._diagnostic_recovery
    assert (counts['queue_attempts'], counts['queue_successes'], counts['queue_failures'], counts['queue_retries']) == (2, 1, 0, 1)
    assert counts['transport_attempts'] == 0 and probe._acknowledged_sequence == 7
