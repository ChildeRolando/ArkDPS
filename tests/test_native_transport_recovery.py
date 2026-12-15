"""Transport replacement retains the native producer and owned event cursor."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from event_observer import ObserverStatus
from event_probe import ObserverReadRetry
from event_stream import StreamGap
from native_pc import native_hook_source as native
from test_native_pc_native_hooks import Pipe, collector, setup_probe
from test_native_pipe_failure_origins import pipe_with_reply


class TestPipe(native.NativePipe):
    __test__ = False

    def __init__(self, handler):
        self.handle = 1
        self._poisoned = False
        self.calls = []
        self.handler = handler

    def request(self, operation, *, timeout, **arguments):
        self.calls.append((operation, arguments))
        return self.handler(operation, arguments)

    def close(self):
        self.handle = None

    def drop(self):
        self._poisoned = True
        raise OSError(109, 'controlled broken pipe')


def configured_probe(pipe):
    probe = native.NativeHookEventProbe(collector())
    probe._transport_endpoint = ('owned-pipe', 'fixture-token', native.BUILD_ID)
    probe._owned_process_instance = (42, 100)
    probe._native_queue_generation = 1
    probe._started = True
    probe._pipe = pipe
    probe.status = ObserverStatus.READY
    return probe


def receipt(*, acknowledged=0, delivered=0, queue_epoch=1, sequence_floor=0):
    return dict(transport_resume_version=1, transport_resume_select_version=1,
                acknowledged=acknowledged, delivered=delivered, queue_epoch=queue_epoch,
                sequence_floor=sequence_floor)


def test_typed_oversized_reply_and_local_request_validation_keep_the_pipe():
    pipe = pipe_with_reply(json.dumps(dict(id=1, result=dict(queue_epoch=1, native_request_error={
        'code': 'response_too_large', 'limit': 32, 'bytes': 35}))).encode() + b'\n')
    with pytest.raises(native.NativeRequestRejected) as rejected:
        pipe.request('read', after=0, through=float('nan'))
    assert rejected.value.code == 'invalid_local_request' and pipe._id == 0
    with pytest.raises(native.NativeRequestRejected) as rejected:
        pipe.request('read', after=0, through=2)
    assert rejected.value.code == 'response_too_large' and not pipe._poisoned
    pipe._buffer.extend(b'{"id":2,"result":{"ready":true}}\n')
    assert pipe.request('hello') == {'ready': True}


def test_ack_reply_lost_then_reconnects_to_same_producer_without_reset():
    pipe = TestPipe(lambda *_: pipe.drop())
    probe = configured_probe(pipe)
    probe._committed_sequence = probe._acknowledged_sequence = 8
    lifetime = probe._cursor_lifetime
    assert probe.commit_events(9) is False
    assert probe.status is ObserverStatus.READY and probe._ack_error is None
    assert probe._acknowledged_sequence == 8

    replacement = TestPipe(lambda operation, args: receipt(acknowledged=9, delivered=9)
        if operation == 'resume' else dict(acknowledged=args['sequence'], queue_epoch=1))

    def reopen(name, pid, *, timeout):
        assert (name, pid) == ('owned-pipe', 42)
        return replacement

    probe.pipe_factory = reopen
    assert probe.commit_events(9) is True
    assert probe._cursor_lifetime is lifetime and probe._acknowledged_sequence == 9
    assert pipe.handle is None and probe._pipe is replacement
    assert replacement.calls == [('resume', dict(token='fixture-token', ack_lower=8,
        ack_upper=9, queue_epoch=1)), ('ack', {'sequence': 9})]


def test_initialize_reply_lost_does_not_resume_an_unselected_source():
    original = TestPipe(lambda *_: original.drop())
    probe = configured_probe(original)
    probe._transport_endpoint = None
    probe._native_queue_generation = None
    probe.pipe_factory = lambda *_args, **_kwargs: pytest.fail('unselected source attempted to reconnect')
    with pytest.raises(OSError, match='controlled broken pipe'):
        probe._initialize_transport('fixture-token')
    assert [operation for operation, _ in original.calls] == ['initialize']
    assert probe._transport_endpoint is None


@pytest.mark.parametrize('resumed', ['accepted', 'not_selected', 'wrong_epoch', 'unproved_ack'])
def test_lost_selection_reply_requires_authenticated_resume_before_ready(setup_probe, resumed):
    make, loaders, _ = setup_probe
    probe = make()
    legacy = Pipe(r'\\.\pipe\ArkDPS.NativeEvents.42-fixture', 42)
    legacy.hello.update(transport_resume_version=1, transport_resume_select_version=1, queue_epoch=1)
    observed_status = []

    def initial_request(operation, arguments):
        if operation == 'stop':
            return original.drop()
        observed_status.append(probe.status)
        if operation == 'initialize':
            return legacy.request(operation, **arguments)
        assert operation == 'select_transport_resume'
        return original.drop()

    def recover_request(operation, arguments):
        observed_status.append(probe.status)
        assert operation == 'resume'
        assert probe._transport_endpoint is None and probe._native_queue_generation is None
        assert arguments['ack_lower'] == arguments['ack_upper'] == 0 and arguments['queue_epoch'] == 1
        assert arguments['token'] == legacy.calls[0][1]['token']
        if resumed == 'not_selected':
            raise native.NativeRequestRejected('resume_rejected')
        return receipt(queue_epoch=2 if resumed == 'wrong_epoch' else 1,
                       acknowledged=1 if resumed == 'unproved_ack' else 0)

    original = TestPipe(initial_request)
    replacement = TestPipe(recover_request)
    cleanup = TestPipe(lambda operation, _: dict(native_quiet=True, active=0) if operation == 'stop'
                       else pytest.fail('cleanup attempted an unproved operation'))
    opened = []

    def open_pipe(name, pid, *, timeout=None):
        opened.append((name, pid))
        return (original, replacement, cleanup)[len(opened) - 1]

    probe.pipe_factory = open_pipe
    lifetime = probe._cursor_lifetime
    if resumed == 'accepted':
        probe.start()
        assert probe.status == ObserverStatus.READY and probe._started
        assert probe._transport_endpoint is not None and probe._native_queue_generation == 1
        assert probe._pipe is replacement and len(opened) == 2 and not loaders[0].closed
    else:
        with pytest.raises(OSError, match='controlled broken pipe'):
            probe.start()
        assert probe.status == ObserverStatus.FAILED and not probe._started
        assert probe._transport_endpoint is None and probe._native_queue_generation is None
        assert probe.hook_disable_confirmed and loaders[0].closed and len(opened) == 3
        assert [operation for operation, _ in cleanup.calls] == ['stop']
        assert replacement.handle is None
    assert len(loaders) == 1 and original.handle is None
    assert observed_status and all(status is ObserverStatus.ATTACHING for status in observed_status)
    assert probe._cursor_lifetime is lifetime and probe._committed_sequence == probe._acknowledged_sequence == 0
    assert [operation for operation, _ in original.calls] == ['initialize', 'select_transport_resume'] + (
        [] if resumed == 'accepted' else ['stop'])
    assert [operation for operation, _ in replacement.calls] == ['resume']
    if resumed == 'accepted':
        replacement.handler = lambda operation, _: dict(native_quiet=True, active=0) if operation == 'stop' else None
        probe.stop()


def test_selected_startup_control_reply_loss_resumes_without_publishing_early_ready(setup_probe):
    make, loaders, _ = setup_probe
    probe = make()
    probe.set_autochess_setting(lambda: False)
    legacy = Pipe(r'\\.\pipe\ArkDPS.NativeEvents.42-fixture', 42)
    legacy.hello.update(transport_resume_version=1, transport_resume_select_version=1,
                        queue_epoch=1, native_mark_scheduler_version=1, mode_control_version=1)
    legacy.hello['ready']['native_sampling_version'] = 1
    observed_status = []
    desired = []

    def initial_request(operation, arguments):
        observed_status.append(probe.status)
        if operation == 'initialize':
            return legacy.request(operation, **arguments)
        if operation == 'select_transport_resume':
            return dict(transport_resume_version=1, queue_epoch=1)
        assert operation == 'configure_mode'
        desired.append(arguments['autochess_enabled'])
        return original.drop()

    def resumed_request(operation, arguments):
        if operation != 'stop':
            observed_status.append(probe.status)
        if operation == 'resume':
            assert arguments['ack_lower'] == arguments['ack_upper'] == 0
            return receipt()
        if operation == 'configure_mode':
            desired.append(arguments['autochess_enabled'])
            return dict(queue_epoch=1, mode_control_version=1, applied=True,
                        mode_epoch=1, desired_mode='local')
        assert operation == 'stop'
        return dict(native_quiet=True, active=0)

    original = TestPipe(initial_request)
    replacement = TestPipe(resumed_request)
    opened = []

    def open_pipe(name, pid, *, timeout=None):
        opened.append((name, pid))
        return original if len(opened) == 1 else replacement

    probe.pipe_factory = open_pipe
    lifetime = probe._cursor_lifetime
    probe.start()
    assert probe.status == ObserverStatus.READY and probe._started
    assert observed_status and all(status is ObserverStatus.ATTACHING for status in observed_status)
    assert desired == [False, False]
    assert len(opened) == 2 and len(loaders) == 1 and not loaders[0].closed
    assert probe._pipe is replacement and original.handle is None
    assert probe._cursor_lifetime is lifetime and probe._committed_sequence == probe._acknowledged_sequence == 0
    assert not any(operation in ('stop', 'read', 'ack') for operation, _ in original.calls + replacement.calls)
    assert [operation for operation, _ in replacement.calls] == ['resume', 'configure_mode']
    probe.stop()


def test_close_preserves_pipe_owned_by_an_inflight_request():
    pipe = pipe_with_reply(b'')
    closed = []
    pipe.kernel = SimpleNamespace(CloseHandle=closed.append)
    pipe._pending = None
    with pipe._lock:
        with pytest.raises(RuntimeError, match='request is still active'):
            pipe.close()
        assert pipe.handle == 1 and closed == []
    pipe.close()
    assert pipe.handle is None and closed == [1]


@pytest.mark.parametrize('hello', [{}, {'transport_resume_version': 2}])
def test_verified_legacy_hello_does_not_select_resume(hello):
    pipe = TestPipe(lambda *_: pytest.fail('legacy source attempted selection'))
    assert configured_probe(pipe)._select_transport_resume(hello) is None
    assert pipe.calls == []


@pytest.mark.parametrize('hello', [
    {'transport_resume_version': 1, 'queue_epoch': 1},
    {'transport_resume_version': None},
    {'transport_resume_version': True},
    {'transport_resume_version': 0},
    {'transport_resume_select_version': 1},
    {'transport_resume_version': 1, 'transport_resume_select_version': False, 'queue_epoch': 1},
    {'transport_resume_version': 1, 'transport_resume_select_version': 2, 'queue_epoch': 1},
    {'transport_resume_version': 1, 'transport_resume_select_version': 1, 'queue_epoch': False},
])
def test_missing_malformed_or_contradictory_selection_advertisement_is_rejected(hello):
    pipe = TestPipe(lambda *_: pytest.fail('invalid source attempted selection'))
    with pytest.raises(RuntimeError, match='恢复协议'):
        configured_probe(pipe)._select_transport_resume(hello)
    assert pipe.calls == []


@pytest.mark.parametrize('echo', [1, 2, True])
def test_selection_requires_same_epoch_echo(echo):
    pipe = TestPipe(lambda *_: dict(transport_resume_version=1, queue_epoch=echo))
    probe = configured_probe(pipe)
    hello = dict(transport_resume_version=1, transport_resume_select_version=1, queue_epoch=1)
    if type(echo) is int and echo == 1:
        assert probe._select_transport_resume(hello) == 1
    else:
        with pytest.raises(RuntimeError, match='恢复协议'):
            probe._select_transport_resume(hello)
    assert pipe.calls == [('select_transport_resume', dict(transport_resume_version=1, queue_epoch=1))]


@pytest.mark.parametrize('failure', [OSError(109, 'controlled lost selection reply'),
                                     native.NativeRequestRejected('request_rejected')])
def test_failed_selection_does_not_grant_resume(failure):
    def fail(*_):
        raise failure

    pipe = TestPipe(fail)
    probe = configured_probe(pipe)
    probe._transport_endpoint = None
    probe._native_queue_generation = None
    hello = dict(transport_resume_version=1, transport_resume_select_version=1, queue_epoch=1)
    with pytest.raises(type(failure)):
        probe._select_transport_resume(hello)
    assert probe._transport_endpoint is None and not probe.can_restore_owned_transport()
    assert [operation for operation, _ in pipe.calls] == ['select_transport_resume']


def test_startup_lost_selection_retains_stop_only_authority_until_quiet_receipt(setup_probe):
    make, loaders, pipes = setup_probe
    probe = make()
    first_pipe_factory = probe.pipe_factory
    stop_only = TestPipe(lambda *_: dict(native_quiet=True, active=0))
    stop_available = False

    def open_pipe(name, pid, *, timeout=None):
        if timeout is not None:
            if not stop_available:
                raise OSError(2, 'controlled unavailable cleanup pipe')
            return stop_only
        original = first_pipe_factory(name, pid)
        original.hello.update(transport_resume_version=1, transport_resume_select_version=1, queue_epoch=1)
        original_request = original.request

        def request(operation, **args):
            if operation == 'initialize':
                return original_request(operation, **args)
            original.calls.append((operation, args))
            raise ObserverReadRetry('controlled lost selection reply')

        original.request = request
        return original

    probe.pipe_factory = open_pipe
    with pytest.raises(ObserverReadRetry, match='lost selection reply'):
        probe.start()
    assert probe.status is ObserverStatus.FAILED and not probe.hook_disable_confirmed
    assert probe._loader is loaders[0] and probe._pipe is pipes[0]
    assert probe._transport_endpoint is None and not probe.can_restore_owned_transport()
    assert probe._startup_cleanup_endpoint is not None
    expected_token = pipes[0].calls[0][1]['token']

    stop_available = True
    probe.stop()
    assert stop_only.calls == [('stop', {'token': expected_token})]
    assert probe.status is ObserverStatus.STOPPED and probe.hook_disable_confirmed
    assert probe._startup_cleanup_endpoint is None and probe._loader is None and probe._pipe is None


def test_terminal_deadline_does_not_charge_more_than_one_recovery_budget(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(native, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    original = TestPipe(lambda *_: pytest.fail('retired pipe was reused'))
    original._poisoned = True
    probe = configured_probe(original)

    def reconnect(_name, _pid, *, timeout):
        assert timeout == .5
        clock[0] += timeout
        return TestPipe(lambda *_: pytest.fail('resume was issued after terminal deadline'))

    probe.pipe_factory = reconnect
    with pytest.raises(ObserverReadRetry, match='恢复原生通信管道'):
        probe._raw_request('mark', timeout=.5)
    assert probe._pipe is original and probe.status is ObserverStatus.READY


def test_resume_unavailable_preserves_live_owner_and_rejects_unproved_cursor():
    original = TestPipe(lambda *_: original.drop())
    probe = configured_probe(original)
    with pytest.raises(ObserverReadRetry):
        probe._raw_request('mark')

    def unavailable(*_args, **_kwargs):
        raise OSError(2, 'controlled unavailable pipe')

    probe.pipe_factory = unavailable
    with pytest.raises(ObserverReadRetry):
        probe._raw_request('mark')
    assert probe.status is ObserverStatus.READY and probe._pipe is original

    candidate = TestPipe(lambda *_: receipt(acknowledged=1, delivered=1))
    probe._transport_retry_at = 0
    probe.pipe_factory = lambda *_args, **_kwargs: candidate
    with pytest.raises(ObserverReadRetry, match='游标'):
        probe._raw_request('mark')
    assert probe.status is ObserverStatus.READY and probe._pipe is original
    assert candidate.handle is None and [name for name, _ in candidate.calls] == ['resume']


@pytest.mark.parametrize('phase', ['open', 'resume'])
@pytest.mark.parametrize('error_type', [RuntimeError, RecursionError], ids=['pipe-runtime', 'recursion'])
def test_transport_restore_preserves_recursion_but_retries_pipe_runtime_errors(phase, error_type):
    original = TestPipe(lambda *_: pytest.fail('retired pipe was reused'))
    original._poisoned = True
    probe = configured_probe(original)
    probe._committed_sequence = probe._acknowledged_sequence = 8
    lifetime = probe._cursor_lifetime
    error = error_type('controlled transport restoration failure')
    operations = []
    candidate = None

    def fail(*_args, **_kwargs):
        raise error

    def reconnect(*_args, **_kwargs):
        nonlocal candidate
        if phase == 'open':
            raise error
        # Exercise NativePipe's failure tagging without real I/O: a resume
        # request fault is attached to its non-server write phase.
        candidate = pipe_with_reply(b'')
        candidate._io = fail
        candidate.close = lambda: setattr(candidate, 'handle', None)
        request = candidate.request
        def record(operation, **arguments):
            operations.append(operation)
            return request(operation, **arguments)
        candidate.request = record
        return candidate

    probe.pipe_factory = reconnect
    expected = RecursionError if error_type is RecursionError else ObserverReadRetry
    with pytest.raises(expected) as caught:
        probe._raw_request('mark')
    if error_type is RecursionError:
        assert caught.value is error
        assert probe.status is ObserverStatus.FAILED
    else:
        assert probe.status is ObserverStatus.READY
    if phase == 'resume':
        assert error.native_pipe_failure['stage'] == 'write'
        assert candidate.handle is None
    assert operations == ([] if phase == 'open' else ['resume'])
    assert original.calls == [] and probe._pipe is original
    assert probe._cursor_lifetime is lifetime
    assert probe._committed_sequence == probe._acknowledged_sequence == 8


def test_lost_queue_reset_reply_reuses_receipt_without_acknowledging_discarded_events():
    def original_request(operation, _arguments):
        if operation == 'mark':
            return dict(retry=True, mark_retry_reason='native_queue_recovery_required',
                        native_queue_generation=1, queue_epoch=1)
        return original.drop()

    original = TestPipe(original_request)
    probe = configured_probe(original)
    probe._committed_sequence = probe._acknowledged_sequence = 4
    lifetime = probe._cursor_lifetime
    with pytest.raises(ObserverReadRetry):
        probe._raw_request('mark')
    assert probe.queue_recovery_generation == 1
    with pytest.raises(ObserverReadRetry):
        probe.recover_event_queue()

    reset = dict(version=1, generation=2, sequence=20)
    new_pipe = TestPipe(lambda operation, _: receipt(acknowledged=4, delivered=20, queue_epoch=2,
        sequence_floor=20) if operation == 'resume' else dict(native_queue_reset=reset, queue_epoch=2))
    probe.pipe_factory = lambda *_args, **_kwargs: new_pipe
    assert probe.recover_event_queue() == reset and probe.queue_recovery_generation is None
    assert probe._cursor_lifetime is not lifetime
    assert probe._native_queue_floor == 20
    assert probe._committed_sequence == probe._acknowledged_sequence == 4
    assert probe.commit_events(20) is True
    assert new_pipe.calls == [('resume', dict(token='fixture-token', ack_lower=4, ack_upper=4,
        queue_epoch=1)), ('queue_reset', {'generation': 1})]


@pytest.mark.parametrize('changes', [
    {},
    {'sequence_floor': 121, 'delivered': 121},
    {'acknowledged': 119},
    {'committed': 121},
])
def test_resume_after_reset_before_the_first_new_page(changes, monkeypatch):
    original = TestPipe(lambda *_: dict(
        native_queue_reset=dict(version=1, generation=2, sequence=120), queue_epoch=2))
    probe = configured_probe(original)
    monkeypatch.setattr(probe.binding, 'bind', lambda operation, result: result)
    probe._committed_sequence = probe._acknowledged_sequence = 100
    probe.queue_recovery_generation = 1
    probe.recover_event_queue()
    lifetime = probe._cursor_lifetime
    original._poisoned = True

    resumed = dict(acknowledged=100, delivered=120, queue_epoch=2, sequence_floor=120)
    resumed.update({key: value for key, value in changes.items() if key != 'committed'})
    probe._committed_sequence = committed = changes.get('committed', 100)
    replacement = TestPipe(lambda operation, args: receipt(**resumed) if operation == 'resume'
        else dict(after=args['after'], through=args['through'], events=[dict(sequence=121)], queue_epoch=2))
    probe.pipe_factory = lambda *_args, **_kwargs: replacement
    if changes:
        with pytest.raises(ObserverReadRetry, match='游标'):
            probe.read_through(121)
        assert replacement.handle is None and [name for name, _ in replacement.calls] == ['resume']
    else:
        assert probe.read_through(121)['events'] == [dict(sequence=121)]
        assert replacement.calls == [
            ('resume', dict(token='fixture-token', ack_lower=100, ack_upper=100, queue_epoch=2)),
            ('read', dict(after=120, through=121)),
        ]
    assert probe._cursor_lifetime is lifetime
    assert probe._native_queue_generation == 2 and probe._native_queue_floor == 120
    assert probe._committed_sequence == committed and probe._acknowledged_sequence == 100


def test_lost_reset_reply_must_match_the_floor_proved_on_resume():
    original = TestPipe(lambda *_: original.drop())
    probe = configured_probe(original)
    probe._committed_sequence = probe._acknowledged_sequence = 100
    probe.queue_recovery_generation = 1
    lifetime = probe._cursor_lifetime
    with pytest.raises(ObserverReadRetry):
        probe.recover_event_queue()
    replacement = TestPipe(lambda operation, _: receipt(acknowledged=100, delivered=120,
        queue_epoch=2, sequence_floor=120) if operation == 'resume' else dict(
        native_queue_reset=dict(version=1, generation=2, sequence=121), queue_epoch=2))
    probe.pipe_factory = lambda *_args, **_kwargs: replacement
    with pytest.raises(StreamGap):
        probe.recover_event_queue()
    assert probe._cursor_lifetime is lifetime and probe.queue_recovery_generation == 1
    assert probe._native_queue_generation == 1 and probe._native_queue_floor == 0


def test_explicit_stop_resumes_poisoned_pipe_and_uses_real_stop_receipt():
    original = TestPipe(lambda *_: original.drop())
    probe = configured_probe(original)
    probe.hook_disable_confirmed = False
    original._poisoned = True
    candidate = TestPipe(lambda operation, _: receipt() if operation == 'resume'
        else dict(active=0, native_quiet=True, queue_epoch=1))
    probe.pipe_factory = lambda *_args, **_kwargs: candidate
    probe.stop()
    assert probe.hook_disable_confirmed and probe.status is ObserverStatus.STOPPED
    assert candidate.handle is None and [name for name, _ in candidate.calls] == ['resume', 'stop']


def test_explicit_stop_uses_scoped_token_when_resume_rejects_the_event_cursor():
    original = TestPipe(lambda *_: original.drop())
    probe = configured_probe(original)
    probe.hook_disable_confirmed = False
    original._poisoned = True
    wrong_cursor = TestPipe(lambda *_: receipt(acknowledged=2, delivered=2))
    stop_only = TestPipe(lambda *_: dict(active=0, native_quiet=True))
    candidates = iter((wrong_cursor, stop_only))
    probe.pipe_factory = lambda *_args, **_kwargs: next(candidates)
    probe.stop()
    assert probe.hook_disable_confirmed and probe.status is ObserverStatus.STOPPED
    assert [name for name, _ in wrong_cursor.calls] == ['resume']
    assert stop_only.calls == [('stop', {'token': 'fixture-token'})]
    assert stop_only.handle is None


def test_rejected_sample_drops_only_the_stale_sample_request():
    def reject(*_):
        raise native.NativeRequestRejected('request_rejected')

    pipe = TestPipe(reject)
    probe = configured_probe(pipe)
    probe._committed_sequence = probe._acknowledged_sequence = 8
    probe._sample_request, probe._confirm_sample_request, probe._terminal_sample_request = '1', '2', '3'
    probe._sampling_anchor = object()
    lifetime = probe._cursor_lifetime
    with pytest.raises(ObserverReadRetry):
        probe._raw_request('mark')
    assert (probe._sample_request, probe._confirm_sample_request, probe._terminal_sample_request,
            probe._sampling_anchor) == (None, None, None, None)
    assert probe._committed_sequence == 8 and probe._cursor_lifetime is lifetime
    assert probe._pipe is pipe and probe.status is ObserverStatus.READY


@pytest.mark.parametrize('operation', ['read', 'terminal_read'])
@pytest.mark.parametrize('invalid', [False, True])
def test_large_range_is_paged_against_same_publication_without_ack(monkeypatch, operation, invalid):
    probe = native.NativeHookEventProbe(collector())
    publication = dict(version=1, token='9:3', closed_ticket='9', activity_begin='3',
                       activity_end='4', sequence=6, epoch=5)
    calls = []

    def request(kind, *, timeout, after, through, **opts):
        calls.append((kind, after, through))
        assert opts['publication_token'] == publication['token']
        if through - after > 3:
            raise native.NativeRequestRejected('response_too_large')
        events = [dict(sequence=i) for i in range(after+1, through+1)]
        if invalid and after == 0:
            events[-1]['sequence'] = 99
        return dict(after=after, through=through, events=events, hp_context=[{'page': after}],
                    native_publication=deepcopy(publication), terminal_only=kind == 'terminal_read')

    monkeypatch.setattr(probe, '_raw_request', request)
    if invalid:
        with pytest.raises(StreamGap, match='事件范围'):
            probe._read_wire_range(operation, after=0, through=6, publication_token='9:3')
    else:
        result = probe._read_wire_range(operation, after=0, through=6, publication_token='9:3')
        assert result['after'] == 0 and result['through'] == 6
        assert result['events'] == [dict(sequence=i) for i in range(1, 7)]
        assert result['hp_context'] == [{'page': 0}, {'page': 3}]
        assert result['terminal_only'] is (operation == 'terminal_read')
    assert calls == [(operation, 0, 6), ('read', 0, 3)] + ([] if invalid else [(operation, 3, 6)])


def test_second_battle_must_keep_the_same_origin_on_both_halves_of_a_split_response(monkeypatch):
    probe = native.NativeHookEventProbe(collector())
    pub = dict(version=1, token='9:3', closed_ticket='9', activity_begin='3',
               activity_end='4', sequence=11, epoch=5)

    def request(kind, *, after, through, **opts):
        if through - after > 3:
            raise native.NativeRequestRejected('response_too_large')
        point = dict(version=2, sequence=5, previous_terminal=dict(acknowledged=4 if after == 5 else 5))
        return dict(after=after, through=through, events=[dict(sequence=i) for i in range(after+1, through+1)],
                    hp_context=[], native_publication=deepcopy(pub), initial_boundary=point, terminal_only=False)

    monkeypatch.setattr(probe, '_raw_request', request)
    with pytest.raises(StreamGap, match='开场'):
        probe._read_wire_range('read', after=5, through=11, publication_token='9:3')
