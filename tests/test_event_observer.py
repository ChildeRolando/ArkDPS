import sys
from types import SimpleNamespace

import pytest
import mumu_arm64_fakes as arm

from connection import VersionStatus
from collection_session import CollectionSession
from event_observer import FridaEventObserver, NativePcFridaObserver, ObserverReadRetry, ObserverStatus
from native_pc.probe_native_pc import BUILD_ID


def collector(status):
    return SimpleNamespace(diagnostics=SimpleNamespace(connection_ok=True, version_status=status))


def test_incompatible_version_never_attaches():
    observer = FridaEventObserver(collector(VersionStatus.INCOMPATIBLE), 'unused')
    with pytest.raises(RuntimeError):
        observer.start()
    assert observer.status == ObserverStatus.INCOMPATIBLE


@pytest.mark.parametrize('native_error, expected', [
    ('Process is not using emulation', '请重启设备端 Frida 服务后重连观察者'),
    ('Unexpected realm failure', 'Unexpected realm failure'),
])
def test_emulated_attach_failure_keeps_native_realm_untouched(monkeypatch, native_error, expected):
    class NotSupportedError(Exception):
        pass

    realms = []

    def attach(pid, *, realm):
        realms.append((pid, realm))
        raise NotSupportedError(native_error)

    device = SimpleNamespace(attach=attach)
    manager = SimpleNamespace(add_remote_device=lambda remote: device)
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(
        __version__='17.26.1', get_device_manager=lambda: manager,
        NotSupportedError=NotSupportedError,
    ))
    active = collector(VersionStatus.COMPATIBLE)
    arm.install(monkeypatch, active, pid=17561)
    observer = FridaEventObserver(active, '127.0.0.1:27043')
    with pytest.raises((NotSupportedError, RuntimeError), match=expected):
        observer.start()
    assert observer.status == ObserverStatus.FAILED
    assert expected in observer.error
    assert realms == [(17561, 'emulated')]
    assert observer.session is observer.script is None


def test_unload_failure_still_detaches_own_session():
    calls = []

    class Script:
        is_destroyed = False

        def unload(self):
            calls.append('unload')
            raise RuntimeError('script gone')

    class Session:
        is_detached = False

        def detach(self):
            calls.append('detach')

    observer = FridaEventObserver(collector(VersionStatus.COMPATIBLE), 'unused')
    observer.script, observer.session = Script(), Session()
    with pytest.raises(RuntimeError):
        observer.stop()
    assert calls == ['unload', 'detach']
    assert observer.status == ObserverStatus.STOPPED


@pytest.mark.parametrize('already_detached', [True, False])
def test_stop_after_target_exit_is_idempotent(monkeypatch, already_detached):
    class InvalidOperationError(Exception):
        pass

    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(InvalidOperationError=InvalidOperationError))
    observer = FridaEventObserver(collector(VersionStatus.COMPATIBLE), 'unused')
    calls = []

    class Script:
        is_destroyed = already_detached

        def unload(self):
            pytest.fail('destroyed script was unloaded')

        def stop(self):
            calls.append('stop')
            self.is_destroyed = True
            session.is_detached = True
            raise InvalidOperationError('script destroyed during stop')

        @property
        def exports_sync(self):
            return self

    class Session:
        is_detached = already_detached

        def detach(self):
            pytest.fail('detached session was detached again')

    session = Session()
    observer.script, observer.session = Script(), session
    observer.status = ObserverStatus.READY
    observer.stop()
    observer.stop()
    assert calls == ([] if already_detached else ['stop'])
    assert observer.script is observer.session is None
    assert observer.status == ObserverStatus.STOPPED


def android_transport(monkeypatch, *, lose_during_load=False, cloak_state=None):
    """Exercise the real callback registration without Android, Frida or script execution."""
    from mumu import cloak as process_cloak
    calls = []
    statuses = {}

    class CloakScript:
        is_destroyed = False

        def __init__(self, session):
            self.session = session
            statuses[self] = (dict(kind=process_cloak.KIND, installed=True, already=False, cloaked=12)
                              if cloak_state is None else dict(cloak_state))
            self.exports_sync = SimpleNamespace(status=lambda: statuses[self])

        def on(self, event, callback):
            assert event == 'message'
            self.notify = callback

        def load(self):
            self.notify(dict(type='send', payload=statuses[self]), None)

        def eternalize(self):
            assert not self.session.is_detached and not self.is_destroyed
            calls.append('eternalize')
            self.is_destroyed = True

        def unload(self):
            assert not self.session.is_detached
            calls.append('unload-cloak')
            self.is_destroyed = True

    class Session:
        is_detached = False

        def on(self, event, callback):
            assert event == 'detached'
            self.notify = callback

        def create_script(self, source):
            if source == process_cloak.source():
                return self.make_cloak()
            calls.append('create-worker')
            return Script(self)

        def make_cloak(self):
            calls.append('create-cloak')
            return CloakScript(self)

        def detach(self, reason='application-requested', crash=None):
            assert not self.is_detached
            self.is_detached = True
            calls.append('detach')
            self.notify(reason, crash)

    class Script:
        is_destroyed = False

        def __init__(self, session):
            self.session = session
            self.exports_sync = self

        def on(self, event, callback):
            assert event == 'message'
            self.notify = callback

        def load(self):
            self.notify(dict(type='send', payload=arm.ready(pid=321)), None)
            if lose_during_load:
                self.session.detach('connection-terminated')

        def stop(self):
            assert not self.session.is_detached
            calls.append('stop')
            self.session.detach()
            assert not observer.should_reconnect_android()
            return arm.stopped()

        def unload(self):
            assert not self.session.is_detached
            calls.append('unload')
            self.is_destroyed = True

        def post(self, request):
            pytest.fail('detached observer may not post a new request')

    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(__version__='17.26.1'))
    observer = FridaEventObserver(collector(VersionStatus.COMPATIBLE), 'owned')
    monkeypatch.setattr(observer, '_attach_session', lambda _: Session())
    arm.install(monkeypatch, observer.collector, pid=321)
    return observer


@pytest.mark.parametrize('step', ['session', 'prepare_script', 'create_script', 'load_script',
                                  'wait_ready', 'ready'])
def test_android_attach_step_survives_teardown_without_changing_observer_result(monkeypatch, step):
    observer = android_transport(monkeypatch)
    transport = observer._attach_session(None)
    script = transport.create_script('fixture')
    from mumu import cloak as process_cloak
    monkeypatch.setattr(observer, '_attach_session', lambda _: transport)
    monkeypatch.setattr(transport, 'create_script',
                        lambda source: transport.make_cloak() if source == process_cloak.source() else script)
    def fail(*_args):
        raise RuntimeError('transport closed')
    failures = {'session': (observer, '_attach_session'), 'prepare_script': (observer, '_probe_source'),
                'create_script': (transport, 'create_script'), 'load_script': (script, 'load'),
                'wait_ready': (observer.ready, 'wait')}
    if step in failures:
        monkeypatch.setattr(*failures[step], fail)
    events = []
    session = CollectionSession(None, None, collector=observer.collector,
                                observer_factory=lambda *_: observer, audit=lambda k, v: events.append((k, v)))
    assert session._attach_observer() is (step == 'ready')
    kind, data = events[-1]
    assert kind == ('observer_ready' if step == 'ready' else 'observer_error')
    assert data['mumu_attach_step'] == step
    assert (session.observer is observer) is (step == 'ready')
    session._retire_observer()
    assert observer.session is observer.script is None


@pytest.mark.parametrize('when', ['before_hello', 'after_hello', 'identity'])
def test_android_startup_death_survives_retirement_without_admitting_a_snapshot(monkeypatch, when):
    from collection_session import AndroidObserverStartupTerminated
    from connection import ConnectionUnavailable

    observer = android_transport(monkeypatch)
    transport = observer._attach_session(None)
    script = transport.create_script('fixture')
    from mumu import cloak as process_cloak
    monkeypatch.setattr(observer, '_attach_session', lambda _: transport)
    monkeypatch.setattr(transport, 'create_script',
                        lambda source: transport.make_cloak() if source == process_cloak.source() else script)
    send_hello = script.load

    def terminate():
        transport.detach('process-terminated')

    def load():
        if when == 'after_hello':
            send_hello()  # notification precedes host validation and admission
        terminate()

    if when == 'identity':
        monkeypatch.setattr(observer.collector, '_check_process_identity',
                            lambda: terminate() if observer.ready.is_set() else None)
    else:
        monkeypatch.setattr(script, 'load', load)
    audit = []
    session = CollectionSession(None, None, collector=observer.collector,
                                observer_factory=lambda *_: observer, audit=lambda *row: audit.append(row))
    with pytest.raises(AndroidObserverStartupTerminated) as caught:
        session._attach_observer()
    assert caught.value.diagnostics.code == 'android_observer_startup_terminated'
    assert not caught.value.diagnostics.connection_ok and observer.collector.diagnostics.connection_ok
    assert observer.startup_process_terminated and not observer.should_reconnect_android()
    assert session.observer is observer.session is observer.script is None
    assert session.event_status == 'failed' and not session.android_recovering
    assert [row[0] for row in audit] == ['observer_starting', 'observer_error']
    assert audit[-1][1]['mumu_attach_step'] == 'wait_ready'
    for action in (session.read, session.connect, session.locate):
        with pytest.raises(ConnectionUnavailable) as blocked:
            action()
        assert blocked.value.diagnostics == caught.value.diagnostics

    # Reusing a released provider for a new owner starts a fresh lifetime.
    monkeypatch.setattr(observer, '_attach_session', lambda _: type(transport)())
    monkeypatch.setattr(observer.collector, '_check_process_identity',
                        lambda: transport.notify('process-terminated'))
    observer.start()
    transport.notify('process-terminated')
    assert not observer.startup_process_terminated and observer.status == ObserverStatus.READY
    observer.stop()


@pytest.mark.parametrize('reason', ['process-replaced', 'device-lost', 'connection-terminated', 'script'])
def test_android_startup_requires_explicit_process_termination(monkeypatch, reason):
    observer = android_transport(monkeypatch)
    transport = observer._attach_session(None)
    script = transport.create_script('fixture')
    from mumu import cloak as process_cloak
    monkeypatch.setattr(observer, '_attach_session', lambda _: transport)
    monkeypatch.setattr(transport, 'create_script',
                        lambda source: transport.make_cloak() if source == process_cloak.source() else script)

    def fail():
        if reason == 'script':
            raise RuntimeError('observer detached: process-terminated')
        transport.detach(reason)

    monkeypatch.setattr(script, 'load', fail)
    session = CollectionSession(None, None, collector=observer.collector, observer_factory=lambda *_: observer)
    assert session._attach_observer() is False
    assert not observer.startup_process_terminated and session.event_status == 'failed'


@pytest.mark.parametrize('reason', ['connection-terminated', 'application-requested', 'device-lost'])
def test_android_live_transport_loss_reconnects_but_cannot_ack_the_old_cursor(monkeypatch, reason):
    observer = android_transport(monkeypatch)
    assert observer.collector.core.mc.pid == 321
    observer.start()
    assert not observer.should_reconnect_android()
    observer._committed_sequence = 1
    receipt = observer.accepted_ack_receipt(1)
    assert receipt is not None
    old, script = observer.session, observer.script
    old.detach(reason)
    assert observer.should_reconnect_android()
    assert observer.detach_reason == reason
    with pytest.raises(ObserverReadRetry):
        observer.mark()
    assert observer.retry_accepted_ack(1, receipt) is None
    assert observer._acknowledged_sequence == 0
    observer.stop()
    assert observer.session is observer.script is None and not observer.should_reconnect_android()
    observer.start()
    old.notify(reason)
    script.notify(dict(type='error', description='retired script'), None)
    assert observer.status == ObserverStatus.READY and not observer.should_reconnect_android()
    assert observer.retry_accepted_ack(1, receipt) is None
    assert observer._committed_sequence == observer._acknowledged_sequence == 0
    observer.stop()


@pytest.mark.parametrize('reason, crash', [
    ('process-terminated', None), ('process-replaced', None), ('unknown', None),
    ('connection-terminated', object()),
])
def test_unknown_or_terminated_target_is_not_a_reconnectable_transport(monkeypatch, reason, crash):
    observer = android_transport(monkeypatch)
    observer.start()
    observer.session.detach(reason, crash)
    assert not observer.startup_process_terminated
    assert observer.status == ObserverStatus.FAILED and not observer.should_reconnect_android()
    observer.stop()


def test_startup_lost_after_ready_signal_cannot_publish_or_reconnect(monkeypatch):
    observer = android_transport(monkeypatch, lose_during_load=True)
    with pytest.raises(RuntimeError, match='connection-terminated'):
        observer.start()
    assert observer.status == ObserverStatus.FAILED and not observer.should_reconnect_android()
    assert observer.session is observer.script is None


@pytest.mark.parametrize('fault', ['script', 'protocol', 'timeout', 'gap', 'signal_only'])
def test_reconnect_needs_a_physical_android_session_loss_after_healthy_start(monkeypatch, fault):
    observer = android_transport(monkeypatch)
    observer.start()
    if fault == 'script':
        observer.script.notify(dict(type='error', description='script failure'), None)
        observer.session.detach()
    elif fault == 'protocol':
        observer._ack_error = 'invalid watermark'
        observer.session.detach()
    elif fault == 'timeout':
        observer.request_timeout = 0
        observer.script.post = lambda request: None
        with pytest.raises(ObserverReadRetry):
            observer.mark()
    elif fault == 'gap':
        observer.error = 'observer detached: connection-terminated'
        observer.status = ObserverStatus.FAILED
    else:
        observer.session.notify('connection-terminated')
    assert not observer.should_reconnect_android()
    observer.stop()
    assert not observer.should_reconnect_android()


@pytest.mark.parametrize('post_error', [True, False])
def test_android_detach_between_post_and_callback_invalidates_ack(monkeypatch, post_error):
    observer = android_transport(monkeypatch)
    observer.start()

    def post(request):
        observer.session.is_detached = True
        observer.script.is_destroyed = True
        if post_error:
            raise RuntimeError('session closed while posting')
        observer.script.notify(dict(type='send', payload=dict(
            kind='arkdps-event-response', id=request['id'], result=dict(acknowledged=1))), None)

    observer.script.post = post
    assert observer.commit_events(1) is False
    assert observer._acknowledged_sequence == 0 and observer._ack_error is None
    assert not observer.should_reconnect_android()
    observer.session.notify('connection-terminated')
    assert observer.should_reconnect_android()
    observer.stop()


def test_native_pc_detach_does_not_request_android_reconnect():
    observer = NativePcFridaObserver(native_collector())
    observer.status = ObserverStatus.READY
    observer.session = SimpleNamespace(is_detached=True)
    observer._detached('connection-terminated')
    assert not observer.should_reconnect_android()


def test_read_and_ack_timeouts_reuse_the_committed_cursor(monkeypatch):
    observer = FridaEventObserver(arm.install(monkeypatch), 'unused')
    observer.status = ObserverStatus.READY
    observer._publication_token = '3:1'
    observer._native_queue_generation = 1
    observer.request_timeout = .05
    requests = []
    missed = {}

    def response(request, result):
        observer._message({'type': 'send', 'payload': {
            'kind': 'arkdps-event-response', 'id': request['id'], 'result': result,
        }}, None)

    def post(request):
        requests.append(request)
        operation = request['operation']
        if operation not in missed:
            missed[operation] = request
            return
        response(missed[operation], {'error': 'late response'})
        if operation == 'read':
            response(request, dict(arm.evidence(request['through']),
                                   events=list(range(request['after'] + 1, request['through'] + 1))))
        else:
            response(request, {'acknowledged': request['sequence'], 'error': None, 'queue_epoch': 1})

    observer.script = SimpleNamespace(post=post, is_destroyed=False)
    with pytest.raises(ObserverReadRetry, match='response timed out'):
        observer.read_through(2)
    assert observer.read_through(3)['events'] == [1, 2, 3]
    observer.commit_events(3)
    assert observer.read_through(4)['events'] == [4]
    observer.commit_events(4)
    observer.commit_events(4)
    assert [(r['operation'], r.get('after'), r.get('through'), r.get('sequence')) for r in requests] == [
        ('read', 0, 2, None), ('read', 0, 3, None), ('ack', None, None, 3),
        ('read', 3, 4, None), ('ack', None, None, 4),
    ]
    assert observer.status == ObserverStatus.READY


def test_terminal_mark_uses_short_deadline_without_changing_normal_requests(monkeypatch):
    observer = FridaEventObserver(collector(VersionStatus.COMPATIBLE), 'unused')
    requests = []

    def request(operation, **arguments):
        requests.append((operation, arguments))
        return dict(arm.evidence(1), terminal_boundary={'sequence': 1})

    monkeypatch.setattr(observer, '_raw_request', request)
    monkeypatch.setattr(observer.binding, 'bind_terminal_mark', lambda result: result)
    monkeypatch.setattr(observer.binding, 'bind', lambda op, result: result)
    assert observer.read_terminal_mark()['terminal_boundary'] == {'sequence': 1}
    observer.mark()
    assert requests == [('mark', dict(timeout=.5, sampling='terminal', native_publication_version=1)),
                        ('mark', dict(timeout=None, sampling='fresh', native_publication_version=1))]


def test_native_baseline_reads_only_the_watermark_before_releasing_the_prefix(monkeypatch):
    observer = NativePcFridaObserver(collector(VersionStatus.COMPATIBLE))
    requests = []

    def request(operation, **arguments):
        requests.append((operation, arguments))
        if operation == 'read':
            return {'events': list(range(arguments['after'] + 1, arguments['through'] + 1))}
        return {'acknowledged': arguments['sequence']}

    monkeypatch.setattr(observer, '_request', request)
    assert observer.read_baseline(50)['events'] == []
    assert requests == [('read', {'after': 50, 'through': 50, 'baseline': True})]
    observer.commit_events(50)
    assert observer.read_through(51)['events'] == [51]
    assert requests[1:] == [('ack', {'sequence': 50}), ('read', {'after': 50, 'through': 51})]


def native_collector():
    value = collector(VersionStatus.COMPATIBLE)
    value.diagnostics.version_actual = BUILD_ID
    value.process = SimpleNamespace(pid=123, process_instance=(123, 456), process_alive=lambda: True, observer_boot_ready=lambda: True)
    return value


@pytest.mark.parametrize('platform', ('native_pc', 'mumu'))
def test_observer_reads_scope_preference_at_start_and_existing_marks(monkeypatch, platform):
    value = native_collector()
    value.diagnostics.platform = platform
    if platform == 'mumu':
        arm.install(monkeypatch, value)
    observer = NativePcFridaObserver(value) if platform == 'native_pc' else FridaEventObserver(value, 'fixture')
    calls, sources = [], []
    choices = [False]
    def assembled():
        if platform == 'native_pc':
            from native_pc.native_hook_source import _native_source
            return _native_source(observer.root, observer._autochess_enabled)[1]
        return observer._probe_source()
    monkeypatch.setattr(observer, 'start', lambda: sources.append(assembled()))
    if platform == 'native_pc':
        monkeypatch.setattr(observer.binding, 'bind', lambda _op, result: result)
        # This case checks preference transport, not terminal proof admission.
        monkeypatch.setattr(observer.binding, 'bind_terminal_mark', lambda result: result)

    def request(self, operation, *, timeout=None, **arguments):
        calls.append((operation, timeout, arguments))
        if operation == 'configure_mode':
            return dict(mode_control_version=1, applied=True, mode_epoch=1, desired_mode='all')
        return dict(partial_damage_version=8, atomic_hp_settlement_version=8) if platform == "native_pc" else arm.evidence()

    if platform == 'native_pc':
        monkeypatch.setattr(NativePcFridaObserver, '_raw_request', request)
    else:
        monkeypatch.setattr(FridaEventObserver, '_raw_request', request)
    session = CollectionSession(None, None, collector=value, observer_factory=lambda *_: observer,
                                frida_remote=None, autochess_enabled=lambda: choices[0])
    assert session._attach_observer()
    if platform == 'native_pc':
        assert sources[0].startswith('globalThis.arkdpsAutoChessMode = "local";\n')
    else:
        assert '"all":false' in sources[0] and observer._configuration['all'] is False
        observer._release_staged_worker()
    observer.mark()
    choices[0] = True
    observer.mark()
    observer.read_terminal_mark()
    observer.read_through(42)
    if platform == 'native_pc':
        assert calls[0][2].pop('native_publication_version') == calls[1][2].pop('native_publication_version') == 1
        assert 0 < calls[-1][1] <= observer.request_timeout
        calls[-1] = (calls[-1][0], None, calls[-1][2])
    else:
        timeout = calls[-1][1]
        assert 0 < timeout <= observer.request_timeout
        assert calls == [
            ('mark', None, dict(native_publication_version=1, sampling='fresh')),
            ('configure_mode', None, dict(autochess_enabled=True)),
            ('mark', None, dict(native_publication_version=1, sampling='fresh')),
            ('mark', observer.terminal_mark_timeout, dict(native_publication_version=1, sampling='terminal')),
            ('read', timeout, dict(after=0, through=42, publication_token='3:1')),
        ]
        return
    assert calls == [
        ('mark', None, {'autochess_enabled': False}),
        ('mark', None, {'autochess_enabled': True}),
        ('mark', observer.terminal_mark_timeout, {'autochess_enabled': True}),
        ('read', None, {'after': 0, 'through': 42}),
    ]


def test_native_pc_uses_local_native_device_without_android_endpoint(monkeypatch):
    calls = []
    attached = SimpleNamespace()
    device = SimpleNamespace(attach=lambda pid, **kwargs: calls.append((pid, kwargs)) or attached)
    frida = SimpleNamespace(get_local_device=lambda: device)
    observer = NativePcFridaObserver(native_collector())
    assert observer._attach_session(frida) is attached
    assert calls == [(123, {'realm': 'native'})]
    with pytest.raises(ValueError, match='frida_remote'):
        NativePcFridaObserver(observer.collector, '127.0.0.1:27043')


def test_native_pc_start_loads_pc_probe_and_reuses_full_cleanup(monkeypatch, tmp_path):
    from pc_frida_fakes import FridaCore
    core = FridaCore(tmp_path, monkeypatch)
    calls = []
    class Script:
        is_destroyed = False

        def on(self, event, callback):
            assert event == 'message'
            self.notify = callback

        def load(self):
            self.notify(core.loaded(123), None)

        def stop(self):
            calls.append('stop')

        @property
        def exports_sync(self):
            return self

        def unload(self):
            self.is_destroyed = True
            calls.append('unload')

    class Session:
        is_detached = False

        def on(self, event, callback):
            assert event == 'detached'

        def create_script(self, source):
            core.check_script(source)
            return Script()

        def detach(self):
            self.is_detached = True
            calls.append('detach')

    frida = SimpleNamespace(__version__='17.26.1', get_local_device=lambda: SimpleNamespace(
        attach=lambda pid, **kwargs: Session()))
    monkeypatch.setitem(sys.modules, 'frida', frida)
    observer = core.bind(NativePcFridaObserver(native_collector()), calls)
    observer.start()
    assert observer.status == ObserverStatus.READY
    assert observer.interceptor == 'frida' and 'GameAssembly.dll' in core.pipes[0].config['source']
    observer.stop()
    assert calls == ['initialize', 'select_transport_resume', 'stop', 'unload', 'detach']
    assert observer.script is observer.session is None


@pytest.mark.parametrize('hp,nested,enabled', [('1', '1', True), ('1', '0', False), ('0', '1', False)])
def test_native_diagnostic_prefixes_match_except_retired_coalescing_switch(monkeypatch, tmp_path, hp, nested, enabled):
    from native_pc.native_hook_source import _native_source
    from test_atomic_hit_evidence_activation import PROFILE, ROOT, installed_manifest
    monkeypatch.setenv('ARKDPS_TRACE_HP_CONTEXT', hp)
    monkeypatch.setenv('ARKDPS_TRACE_NESTED_PARENT', nested)
    monkeypatch.setenv('ARKDPS_COALESCE_ENEMY_HP', '0')
    from pc_frida_fakes import FridaCore
    core = FridaCore(tmp_path, monkeypatch)
    observer = core.bind(NativePcFridaObserver(native_collector()))

    class Script:
        is_destroyed = False
        def on(self, _event, notify):
            self.notify = notify

        def load(self):
            self.notify(core.loaded(123), None)

    script = Script()
    session = SimpleNamespace(on=lambda *_: None, is_detached=False,
        create_script=lambda source: (core.check_script(source) or script))
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(__version__='17.26.1'))
    monkeypatch.setattr(observer, '_attach_session', lambda _: session)
    observer.start()
    # Source-only tests cannot enable a PC ledger. Validate the real labeled
    # package contract, then compare the entire program and all prefixes.
    root = installed_manifest(tmp_path, **PROFILE)
    program, source = _native_source(root, read_file=lambda path: (ROOT / path.name).read_bytes())
    assert program.audit()['settlement_writer'] == 'ledger'
    sources = [pipe.config['source'] for pipe in core.pipes]
    assert sources == [source]
    assert 'globalThis.arkdpsCoalesceEnemyHp = false;' not in source
    assert ('globalThis.arkdpsTraceHpContext = true;\n' in source) is (hp == '1')
    assert ('globalThis.arkdpsTraceNestedParent = true;\n' in source) is enabled
    assert ('globalThis.arkdpsTraceNestedParent = true;\n' in sources[0]) is enabled


def test_native_pc_permission_failure_names_admin_requirement():
    class PermissionDeniedError(Exception):
        pass

    def attach(*_args, **_kwargs):
        raise PermissionDeniedError('access denied')

    frida = SimpleNamespace(PermissionDeniedError=PermissionDeniedError,
                            get_local_device=lambda: SimpleNamespace(attach=attach))
    observer = NativePcFridaObserver(native_collector())
    with pytest.raises(RuntimeError, match='管理员权限'):
        observer._attach_session(frida)


def test_native_pc_loader_timeout_is_distinct_from_permission_or_layout_failure():
    class PermissionDeniedError(Exception):
        pass

    class ProcessNotRespondingError(Exception):
        pass

    def attach(*_args, **_kwargs):
        raise ProcessNotRespondingError('agent loader failed')

    frida = SimpleNamespace(PermissionDeniedError=PermissionDeniedError,
                            ProcessNotRespondingError=ProcessNotRespondingError,
                            get_local_device=lambda: SimpleNamespace(attach=attach))
    observer = NativePcFridaObserver(native_collector())
    with pytest.raises(RuntimeError, match='代理会话未建立.*尚未执行.*agent loader failed'):
        observer._attach_session(frida)


def test_native_pc_rechecks_owned_process_before_attach():
    value = native_collector()
    value.process.process_alive = lambda: False
    with pytest.raises(RuntimeError, match='已退出'):
        NativePcFridaObserver(value)._attach_session(SimpleNamespace())


def test_native_pc_mark_binds_raw_clock_and_rejects_generation_reassignment(monkeypatch):
    value = native_collector()
    binding = {'native_session': '123:456:first-battle', 'source_build': 'checked-build'}
    seen = []
    value.observer_binding = lambda **kwargs: seen.append(kwargs) or dict(binding)
    reply = dict(partial_damage_version=8, atomic_hp_settlement_version=8,
                 native_process_pid=123, native_generation=1, native_identity={'controller': '0x10000'},
                 native_stage_id='stage', native_frame=30, native_fixed_time=str(1 << 32),
                 frame=30, game_time=1.0, sequence=4, epoch=8, active=0)
    monkeypatch.setattr(NativePcFridaObserver, '_raw_request', lambda *args, **kwargs: dict(reply))
    observer = NativePcFridaObserver(value)
    result = observer.mark()
    assert result['native_session'] == binding['native_session']
    assert seen[-1] == dict(frame=30, game_time=1.0, native_identity=reply['native_identity'],
                            native_stage_id='stage', native_process_pid=123, native_fixed_time=str(1 << 32))
    reply['native_generation'] = 2
    with pytest.raises(RuntimeError, match='新事件世代'):
        observer.mark()
    binding['native_session'] = '123:456:second-battle'
    assert observer.mark()['native_session'] == binding['native_session']
    binding['native_session'] = '123:456:third-battle'
    with pytest.raises(RuntimeError, match='已确认战局'):
        observer.read_through(4)


def test_native_pc_stale_pair_is_retryable_and_unstable_mark_is_retained(monkeypatch):
    from collector import SampleUnavailable

    value = native_collector()
    def pending(**kwargs):
        raise SampleUnavailable('new lifecycle pending')
    value.observer_binding = pending
    reply = dict(partial_damage_version=8, atomic_hp_settlement_version=8,
                 native_process_pid=123, native_generation=1, native_frame=0,
                 native_fixed_time='0', frame=0, game_time=0.0)
    monkeypatch.setattr(NativePcFridaObserver, '_raw_request', lambda *args, **kwargs: dict(reply))
    observer = NativePcFridaObserver(value)
    with pytest.raises(ObserverReadRetry, match='lifecycle pending'):
        observer.mark()
    reply.clear()
    reply.update(retry=True, error=None)
    with pytest.raises(ObserverReadRetry, match='正在变化'):
        observer.mark()
