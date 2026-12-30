"""Real observer startup/cleanup callbacks against the shared resource ledger."""
import pytest

from event_observer import ObserverStatus
from test_native_pc_frida_state_sequences import ObservedScript, ObservedSession, World, make_observer


SCRIPT_ERROR = {
    'type': 'error', 'description': 'Error: access violation accessing 0x10',
    'stack': 'Error: access violation accessing 0x10\n    at className (event_probe_native_pc.js:134)',
    'fileName': 'event_probe_native_pc.js', 'lineNumber': 134, 'columnNumber': 10,
    'unrelated': {'ignored': True},
}


class CallbackScript(ObservedScript):
    def __init__(self, session):
        super().__init__(session.world)
        self.session = session
        self.world.core.on_request = self.during_request

    def load(self):
        if self.session.during_load is not None:
            self.session.during_load()
        if self.session.fail:
            self.callback(dict(SCRIPT_ERROR), None)
        else:
            super().load()

    def during_request(self, operation, arguments):
        if operation == 'stop' and self.session.detach_during_stop:
            self.session.disconnect('application-requested')


class CallbackSession(ObservedSession):
    def __init__(self, world, *, fail=False, defer=False, detach_during_stop=False, during_load=None):
        super().__init__(world)
        self.fail, self.defer = fail, defer
        self.detach_during_stop = detach_during_stop
        self.during_load = during_load
        self.delayed = []

    def create_script(self, source):
        self.world.core.check_script(source)
        return CallbackScript(self)

    def detach(self):
        super().detach()
        if self.defer:
            self.delayed.append(self.detached_callback)
        else:
            self.detached_callback('application-requested')

    def disconnect(self, reason):
        assert not self.is_detached
        self.is_detached = True
        self.world.ledger.drop(self.token)
        self.detached_callback(reason)


@pytest.fixture
def case(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    observers = []
    def observer(**session_options):
        world.attach = lambda *_args, **_kwargs: CallbackSession(world, **session_options)
        value = make_observer(world)
        observers.append(value)
        return value
    world.make_callback_observer = observer
    yield world
    for value in observers:
        value.stop()
    for birth in world.births:
        birth.alive = False
    world.close()


def assert_registration_unchanged(world, expected):
    state = world.runtime.describe()
    assert state['status'] == 'ready' and state['ready_generation'] == expected['generation']
    assert world.runtime._endpoint_owner is expected['endpoint']
    assert world.transport_calls.count('endpoint_add') == 1
    assert world.transport_calls.count('endpoint_remove') == 0


def test_probe_initialization_error_cleanup_preserves_error_metadata_and_endpoint_generation(case):
    expected = {}
    def fail_probe():
        expected.update(generation=case.runtime.describe()['ready_generation'], endpoint=case.runtime._endpoint_owner)
        value = case.make_callback_observer(fail=True)
        with pytest.raises(RuntimeError, match='access violation accessing 0x10'):
            value.start()
        assert value.status == ObserverStatus.FAILED and value.error == SCRIPT_ERROR['description']
        assert value.script_error == {key: SCRIPT_ERROR[key] for key in
            ('description', 'stack', 'fileName', 'lineNumber', 'columnNumber')}
        assert value.script is value.session is None
        assert case.runtime.describe()['active_observers'] == 0
        assert not case.ledger.live('script') and not case.ledger.live('session')
        assert_registration_unchanged(case, expected)
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
        case.do('probe init error causes owned detach', fail_probe),
        *[case.do('cleanup must not create auth epoch', lambda: assert_registration_unchanged(case, expected))
          for _ in range(3)]])
    assert len(case.loads) == 1


def test_late_cleanup_callback_cannot_wake_a_reused_start_or_pending_request(case):
    expected = {}
    def reuse_after_failure():
        expected.update(generation=case.runtime.describe()['ready_generation'], endpoint=case.runtime._endpoint_owner)
        old = []
        def attach_old(*_args, **_kwargs):
            session = CallbackSession(case, fail=True, defer=True)
            old.append(session)
            return session
        value = case.make_callback_observer()
        case.attach = attach_old
        with pytest.raises(RuntimeError, match='access violation'):
            value.start()
        value.stop()
        assert value.script_error is not None
        # A native cursor is single-use. A replacement owns its own script
        # and pipe even when it uses the same process and Gadget registration.
        retired = value
        with pytest.raises(RuntimeError, match='started twice'):
            retired.start()
        value = case.make_callback_observer()
        late_detach = old[0].delayed.pop()

        def old_event_during_new_load():
            assert value.status == ObserverStatus.ATTACHING and not value.ready.is_set()
            assert value.script_error is None
            late_detach('application-requested')
            assert not value.ready.is_set()
            assert value.error is None and value.script_error is None
            assert_registration_unchanged(case, expected)

        def old_event_during_new_request(operation, arguments):
            if operation == 'mark':
                pipe = value._pipe
                late_detach('application-requested')
                assert value.status == ObserverStatus.READY
                assert value._pipe is pipe and value.has_live_owned_transport()
                assert value.error is None and value.script_error is None
                assert_registration_unchanged(case, expected)

        case.attach = lambda *_args, **_kwargs: CallbackSession(case, during_load=old_event_during_new_load)
        value.start()
        assert value.status == ObserverStatus.READY and value.script_error is None
        case.core.on_request = old_event_during_new_request
        assert value.mark()['native_session'] == 'owned-session'
        value.stop()
        assert retired.status == ObserverStatus.STOPPED and retired.session is retired.script is None
        assert_registration_unchanged(case, expected)
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('replace observer while old detach callback is delayed', reuse_after_failure)])


def test_explicit_stop_marks_intent_before_pipe_stop_callback(case):
    def start_then_stop():
        expected = {'generation': case.runtime.describe()['ready_generation'], 'endpoint': case.runtime._endpoint_owner}
        value = case.make_callback_observer(detach_during_stop=True)
        value.start()
        value.stop()
        assert value.status == ObserverStatus.STOPPED and value.error is None
        assert_registration_unchanged(case, expected)
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('pipe stop triggers session callback before base finally', start_then_stop)])


def test_runtime_cancel_preserves_cancellation_reason_when_session_later_detaches(case):
    def cancel_then_detach():
        value = case.make_callback_observer()
        value.start()
        generation = case.runtime.describe()['ready_generation']
        case.runtime.cancel()
        error = value.error
        value.session.disconnect('application-requested')
        assert 'cancelled' in error and value.error == error
        assert case.runtime.describe()['ready_generation'] == generation
        assert case.transport_calls.count('endpoint_remove') == 0
        value.stop()
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('owned cancellation precedes delayed session detach', cancel_then_detach)])


def test_genuine_detached_callback_still_recovers_after_physical_release(case):
    owned = {}
    def start():
        owned['observer'] = case.make_callback_observer()
        owned['observer'].start()
        owned['generation'] = case.runtime.describe()['ready_generation']
    def disconnect():
        owned['observer'].session.disconnect('connection-terminated')
        assert owned['observer'].status == ObserverStatus.FAILED
        assert owned['observer'].error == 'observer detached: connection-terminated'
        assert case.runtime.describe()['status'] == 'authenticating'
        assert case.runtime.describe()['ready_generation'] == owned['generation']
        assert case.runtime.describe()['active_observers'] == 1
        assert case.transport_calls.count('endpoint_remove') == 0
    def recovered():
        assert case.runtime.describe()['ready_generation'] == owned['generation'] + 1
        assert case.transport_calls.count('endpoint_add') == 2
        assert case.transport_calls.count('endpoint_remove') == 1
        assert len(case.loads) == 1
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
        case.do('start physical observer', start), case.do('real transport disconnect', disconnect),
        case.do('release failed physical observer', lambda: owned['observer'].stop()), case.ready(),
        *[case.do('only one genuine recovery epoch', recovered) for _ in range(3)]])


@pytest.mark.parametrize('bad', ['old_writer', 'wrong_pid', 'boolean_version', 'arm64', 'arkpie', 'missing'])
def test_frida_requires_both_bootstrap_and_native_interceptor_identity(case, bad):
    def wrong_endpoint():
        value = case.make_callback_observer()
        if bad in ('arkpie', 'missing'):
            def reply(operation, arguments):
                assert operation == 'initialize'
                ready = dict(ready=True, arch='x64')
                if bad == 'arkpie':
                    ready['interceptor'] = 'arkpie'
                return dict(provider='arkdps-native-hooks', protocol=1, ready=ready)
            case.attach = lambda *_args, **_kwargs: ObservedSession(case)
            case.core.on_request = reply
        else:
            def message(pid):
                payload = dict(frida_capture=1, arch='x64', pid=pid)
                if bad == 'old_writer':
                    payload = dict(ready=True, arch='x64')
                elif bad == 'wrong_pid':
                    payload['pid'] += 1
                elif bad == 'arm64':
                    payload['arch'] = 'arm64'
                else:
                    payload['frida_capture'] = True
                return dict(type='send', payload=payload)
            case.core.loaded = message
        with pytest.raises(RuntimeError, match='采集入口|Windows x64'):
            value.start()
        assert value.status == ObserverStatus.FAILED
        assert value.script is value.session is None
        assert not case.ledger.live('script') and not case.ledger.live('session')
        assert not list(value.runtime_dir.rglob('*.json'))
        assert len(case.core.pipes) == int(bad in ('arkpie', 'missing'))
        assert all(pipe.handle is None for pipe in case.core.pipes)
        assert 'select_transport_resume' not in case.transport_calls
        assert case.runtime.describe()['active_observers'] == 0

    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('mismatched PC capture entry', wrong_endpoint)])


def test_lost_pipe_ack_reuses_frida_observer_and_committed_cursor(case):
    def retry():
        value = case.make_callback_observer()
        value.start()
        session, script, lifetime = value.session, value.script, value._cursor_lifetime
        first = value._pipe
        assert value.mark()['sequence'] == 1
        value.read_through(1)
        def lose_response(operation, arguments):
            if operation == 'ack' and value._pipe is first:
                first._poisoned = True
                raise BrokenPipeError('reply lost after commit')
            if operation == 'resume':
                assert (arguments['queue_epoch'], arguments['ack_lower'], arguments['ack_upper']) == (1, 0, 1)
        case.core.on_request = lose_response
        assert value.commit_events(1) is False
        assert value._acknowledged_sequence == 0 and value._committed_sequence == 1
        assert value.can_retry_owned_ack(1) and value.can_restore_owned_transport()
        assert value.commit_events(1) is True
        assert value._acknowledged_sequence == value._committed_sequence == 1
        assert value._cursor_lifetime is lifetime
        assert first.handle is None and value.has_live_owned_transport()
        assert value.session is session and value.script is script
        assert case.transport_calls[-3:] == ['ack', 'resume', 'ack']
        assert case.transport_calls.count('initialize') == 1
        value.stop()
        assert all(pipe.handle is None for pipe in case.core.pipes)
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('retry only the lost acknowledgement', retry)])


def test_frida_session_retained_until_backend_confirms_quiet_stop(case):
    def stop():
        value = case.make_callback_observer()
        value.start()
        session, script = value.session, value.script
        def still_active(operation, arguments):
            assert operation == 'stop'
            return dict(native_quiet=False, active=1)
        case.core.on_request = still_active
        with pytest.raises(RuntimeError, match='in-flight callbacks'):
            value.stop()
        assert value.session is session and value.script is script
        assert 'script_unload' not in case.transport_calls and 'session_detach' not in case.transport_calls
        assert case.runtime.describe()['active_observers'] == 1 and not value.hook_disable_confirmed
        case.core.on_request = None
        value.stop()
        assert value.hook_disable_confirmed and value.status == ObserverStatus.STOPPED
        assert value.session is value.script is None and case.runtime.describe()['active_observers'] == 0
        assert case.transport_calls[-3:] == ['stop', 'script_unload', 'session_detach']
        assert all(pipe.handle is None for pipe in case.core.pipes)
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('quiet stop before unload', stop)])


@pytest.mark.parametrize('lost', ['process', 'script', 'session'])
def test_disappeared_listener_releases_client_without_inventing_a_quiet_receipt(case, lost):
    def exercise():
        value = case.make_callback_observer()
        value.collector.process.handle = object()
        value.start()
        def unavailable(operation, arguments):
            assert operation == 'stop'
            raise BrokenPipeError('owner lost')
        case.core.on_request = unavailable
        if lost == 'process':
            value.collector.process.process_alive = lambda: False
        elif lost == 'session':
            value.session.disconnect('connection-terminated')
        else:
            value.script.unload()
        assert not value.has_live_owned_transport()
        value.stop()
        assert value.status == ObserverStatus.STOPPED
        assert value.hook_disable_confirmed is (lost == 'process')
        assert value.script is value.session is value._pipe is None
        assert not value._transport_endpoint and not value._resume_pipe
        assert case.runtime.describe()['active_observers'] == 0
        assert 'ack' not in case.transport_calls
        assert all(pipe.handle is None for pipe in case.core.pipes)
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('release after listener loss', exercise)])


def test_cancel_at_rpc_exit_requires_native_quiet_before_script_unload(case, monkeypatch):
    from contextlib import contextmanager
    def exercise():
        value = case.make_callback_observer()
        original = value.runtime._rpc
        @contextmanager
        def cancel_at_exit(frida):
            with original(frida):
                yield
                if value._started:
                    raise InterruptedError('cancel at RPC exit')
        monkeypatch.setattr(value.runtime, '_rpc', cancel_at_exit)
        with pytest.raises(InterruptedError, match='cancel at RPC exit'):
            value.start()
        assert case.transport_calls[-3:] == ['stop', 'script_unload', 'session_detach']
        assert value.hook_disable_confirmed and value.status == ObserverStatus.FAILED
        assert case.runtime.describe()['active_observers'] == 0
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('cancel after selected pipe', exercise)])


def test_only_positive_retirement_proof_releases_a_live_listener_after_stop_failure(case):
    def exercise():
        from types import SimpleNamespace
        value = case.make_callback_observer()
        value.start()
        script = value.script
        def unavailable(operation, arguments):
            assert operation == 'stop'
            raise BrokenPipeError('server gone')
        case.core.on_request = unavailable
        for invalid in (False, 1, 'true'):
            script.exports_sync = SimpleNamespace(retired=lambda: invalid)
            with pytest.raises(BrokenPipeError):
                value.stop()
            assert value.script is script and not script.is_destroyed
            assert not value.hook_disable_confirmed
        script.exports_sync = SimpleNamespace(retired=lambda: True)
        value.stop()
        assert value.status == ObserverStatus.STOPPED and not value.hook_disable_confirmed
        assert script.is_destroyed and value.script is value.session is value._pipe is None
        assert case.runtime.describe()['active_observers'] == 0
        assert 'ack' not in case.transport_calls
    case.drive([case.status('waiting_for_process'), case.do('new birth', case.spawn), case.ready(),
                case.do('retired module closes without confirming the lost prefix', exercise)])
