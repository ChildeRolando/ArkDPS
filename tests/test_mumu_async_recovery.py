"""MuMu worker and reply ownership tests. All transports are local fakes."""
import pytest

from event_observer import ObserverReadRetry, ObserverStatus
from event_probe import StreamGap, stream_gap_failure_context
from test_event_observer import android_transport


@pytest.mark.parametrize('change', ['boot', 'ticks', 'removed', 'client', 'pid'])
def test_reused_android_target_cannot_claim_an_outstanding_ack(monkeypatch, change):
    observer = android_transport(monkeypatch)
    observer.start()
    observer._committed_sequence = 5
    receipt = observer.accepted_ack_receipt(5)
    assert receipt is not None
    target = observer.collector.core.mc
    if change == 'boot':
        target.process_instance = ('new-boot', target.process_instance[1])
    if change == 'ticks':
        target.process_instance = (target.process_instance[0], target.process_instance[1] + 1)
    if change == 'removed':
        target.process_instance = None
    if change == 'client':
        observer.collector.diagnostics.version_actual = '2.8.01'
    if change == 'pid':
        target.pid += 1
    assert observer.retry_accepted_ack(5, receipt) is None
    assert observer._acknowledged_sequence == 0
    observer.stop()


def test_queue_reset_lost_reply_never_bridges_ack_or_publication_lifetimes(monkeypatch):
    observer = android_transport(monkeypatch)
    observer.start()
    observer._committed_sequence, observer._acknowledged_sequence = 7, 5
    observer._publication_token = '23:1'
    observer._atomic_publication = {'token': '23:1'}
    old_lease = observer._cursor_lifetime
    receipt = observer.accepted_ack_receipt(7)
    assert receipt is not None
    calls = []
    reset = dict(version=1, generation=2, sequence=11)

    def post(op, *, timeout=None, **args):
        calls.append((op, args))
        if op == 'mark':
            return dict(queue_epoch=1, retry=True, mark_retry_reason='native_queue_recovery_required',
                        native_queue_generation=1)
        assert op == 'queue_reset' and args == {'generation': 1}
        if len(calls) == 2:
            raise ObserverReadRetry('lost response')
        return dict(queue_epoch=2, native_queue_reset=reset)

    observer._post_request = post
    with pytest.raises(ObserverReadRetry):
        observer.mark()
    with pytest.raises(ObserverReadRetry):
        observer.recover_event_queue()
    assert observer._cursor_lifetime is old_lease and observer.queue_recovery_generation == 1
    assert observer.retry_accepted_ack(7, receipt) is False
    with pytest.raises(ObserverReadRetry):
        observer.read_through(8)
    assert len(calls) == 2
    assert observer.recover_event_queue() == reset
    assert observer._cursor_lifetime is not old_lease and observer.queue_recovery_generation is None
    assert observer._publication_token is observer._atomic_publication is None
    assert observer._native_queue_floor == 11 and observer._native_queue_generation == 2
    assert observer.retry_accepted_ack(7, receipt) is None
    assert observer.commit_events(11) is True
    assert (observer._committed_sequence, observer._acknowledged_sequence) == (7, 5)
    assert len(calls) == 3
    observer._post_request = lambda *args, **kwargs: dict(queue_epoch=1, acknowledged=12)
    with pytest.raises(StreamGap) as caught:
        observer._raw_request('ack', sequence=12)
    assert stream_gap_failure_context(caught.value, 'acknowledge')['reason'] == 'android_queue_generation'
    assert observer._acknowledged_sequence == 5
    original = observer.script.stop
    observer.script.stop = lambda: dict(original(), queue_epoch=2)
    observer.stop()


@pytest.mark.parametrize('corrupt', ['epoch', 'floor', 'generation', 'boolean', 'stopped', 'error', 'fatal'])
def test_bad_reset_cannot_adopt_a_new_queue(monkeypatch, corrupt):
    observer = android_transport(monkeypatch)
    observer.start()
    observer.queue_recovery_generation = 1
    observer._committed_sequence = 7
    old = observer._cursor_lifetime
    reset = dict(version=1, generation=2, sequence=11)
    if corrupt == 'floor':
        reset['sequence'] = 6
    if corrupt == 'generation':
        reset['generation'] = 3
    if corrupt == 'boolean':
        reset['version'] = True
    failure = {corrupt: 'failed' if corrupt == 'error' else True} if corrupt in ('error', 'stopped', 'fatal') else {}
    observer._post_request = lambda *a, **kw: dict(queue_epoch=1 if corrupt == 'epoch' else 2,
                                                 native_queue_reset=reset, **failure)
    with pytest.raises(StreamGap):
        observer.recover_event_queue()
    assert observer._cursor_lifetime is old and observer._native_queue_generation == 1
    assert observer._committed_sequence == 7 and observer._acknowledged_sequence == 0
    observer.stop()


@pytest.mark.parametrize('failure', ['copy', 'verify', 'release'])
def test_worker_startup_failure_removes_only_its_own_file_and_blocks_replacement(monkeypatch, failure):
    observer = android_transport(monkeypatch)
    target = observer.collector.core.mc
    shell = target.shell
    target.staged.add('other-owner')
    if failure == 'copy':
        def fail_copy(*args, **kwargs):
            raise OSError('interrupted')
        target.adb = fail_copy

    def reply(command, **kwargs):
        if failure == 'release' and command.startswith('rm -f '):
            return 'unconfirmed'
        result = shell(command, **kwargs)
        if failure == 'verify' and command.startswith('chmod 555 '):
            return result.replace('a'*64, '0'*64)
        return result

    target.shell = reply
    with pytest.raises((OSError, RuntimeError)):
        observer.start()
    assert observer.status == ObserverStatus.FAILED and observer.session is observer.script is None
    if failure == 'release':
        assert observer._staged.directory in target.staged and 'staging' in observer.cleanup_errors
        with pytest.raises(RuntimeError):
            observer.start()
    target.shell = shell
    observer.stop()
    observer.stop()
    assert observer._staged is None and not observer.cleanup_errors
    assert target.staged == {'other-owner'}
