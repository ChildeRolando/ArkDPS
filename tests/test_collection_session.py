from types import SimpleNamespace

import pytest

from collection_session import CollectionSession
from connection import VersionStatus
from collector import BattleChanged, EnemyTelemetry, ProcessChanged, UnsupportedVersion, SampleUnavailable
from event_capture import CaptureRetry
from event_observer import ObserverStatus
from test_event_capture import Collector as SnapshotCollector, Observer, event
from test_enemy_lifecycle_telemetry import enemy


class Collector(SnapshotCollector):
    observer_boot_reason = None

    def __init__(self, calls):
        super().__init__()
        self.calls = calls
        self.diagnostics = SimpleNamespace(connection_ok=True, version_status=VersionStatus.COMPATIBLE)
        self.core = SimpleNamespace(mc=SimpleNamespace(pid=123, process_instance=('boot', 1)))
        self.state = 2

    def observer_boot_ready(self):
        return True

    def observer_lifecycle_ready(self):
        return False

    def locate_lifecycle(self):
        self.calls.append('lifecycle')

    def read_lifecycle(self):
        return dict(battle=(100, 200), state=self.state, ready=self.state == 2,
                    transiting=False, source='level_a', target='')

    def bind_battle(self, address):
        assert address == 100

    def read(self):
        return dict(super().read(), battle_identity=(100, 200), state=self.state)

    def connect(self, *, locate):
        assert locate is False
        self.calls.append('transport')

    def locate_battle(self, *, force=False):
        self.calls.append('locate')

    def close(self):
        self.calls.append('collector_close')


class LiveObserver(Observer):
    def __init__(self, collector, remote):
        super().__init__(collector)
        self.calls = collector.calls
        self.remote = remote
        self.probe_modes = {'coalesce_enemy_hp': False, 'trace_hp_context': False}

    def start(self):
        self.calls.append('attach')

    def stop(self):
        self.calls.append('detach')


def session(live=True):
    calls = []
    collector = Collector(calls)
    result = CollectionSession('adb', 'serial', collector=collector,
                               frida_remote='remote' if live else None,
                               observer_factory=LiveObserver)
    return result, collector, calls


def test_shared_entry_attaches_before_locating_and_publishes_core_result():
    current, collector, calls = session()
    records = []
    current.audit = lambda kind, data: records.append((kind, data))
    current.connect()
    assert ('observer_ready', {'remote': 'remote', 'coalesce_enemy_hp': False,
                               'trace_hp_context': False}) in records
    current.locate()
    assert calls == ['transport', 'attach', 'lifecycle']
    current.read()
    current.observer.sequence = current.observer.epoch = 1
    current.observer.events = [event(1)]
    collector.frame, collector.game_time, collector.damage = 2, 1, 120
    sample = current.read()
    assert sample['statistics']['rows']['char_a']['observed_damage'] == 20
    assert sample['rows'][0]['damage'] == 120 and sample['event_status'] == 'recording'
    current.close()
    assert calls[-2:] == ['detach', 'collector_close']


def test_android_pid_loss_during_attach_keeps_last_step_and_propagates(monkeypatch):
    current, collector, calls = session()
    records = []
    current.audit = lambda kind, payload: records.append((kind, payload))
    def lose_target(observer):
        observer.mumu_attach_step = 'create_script'
        raise ProcessChanged('discarded target')
    monkeypatch.setattr(LiveObserver, 'start', lose_target)
    try:
        with pytest.raises(ProcessChanged):
            current.connect()
        assert current.observer is None and calls.count('detach') == 1
        assert ('observer_error', {'error_type': 'ProcessChanged', 'mumu_attach_step': 'create_script'}) in records
    finally:
        current.close()


def test_observer_waits_for_its_lifecycle_dependency_before_preparation(monkeypatch):
    current, collector, calls = session()
    collector.observer_requires_lifecycle = True
    now = 0.
    monkeypatch.setattr('collection_session.time.monotonic', lambda: now)

    def locate():
        calls.append('locate')
        if now < 5:
            raise SampleUnavailable('loading')

    collector.locate_lifecycle = locate
    collector.observer_lifecycle_ready = lambda: calls.append('confirm') or True
    current.prepare_observer = lambda: (calls.append('prepare') is None, '')
    try:
        current.connect()
        assert current.event_status == 'waiting_game_init'
        for now in (.5, 1., 2., 4.):
            with pytest.raises(CaptureRetry):
                current.read()
        assert calls == ['transport', 'locate']
        now = 5.
        current.wait_for_game_init(wait_seconds=0)
        assert calls == ['transport', 'locate', 'locate', 'prepare', 'confirm', 'attach']
        assert current.capture.observer is current.observer is not None
        assert current.read()['state'] == 2
    finally:
        current.close()


@pytest.mark.parametrize('unready', ['scene_change', 'identity_unreadable'])
def test_preparation_cannot_carry_scene_readiness_across_a_transition(monkeypatch, unready):
    from collector import Collector as AndroidCollector

    current, collector, calls = session()
    collector.observer_requires_lifecycle = AndroidCollector.observer_requires_lifecycle
    now = 0.
    monkeypatch.setattr('collection_session.time.monotonic', lambda: now)
    ready = iter((False, True))
    current.prepare_observer = lambda: (calls.append('prepare') is None, '')
    def confirm():
        calls.append('confirm')
        result = next(ready)
        if not result and unready == 'identity_unreadable':
            raise SampleUnavailable('incomplete identity read')
        return result

    collector.observer_lifecycle_ready = confirm
    try:
        current.connect()
        assert calls == ['transport', 'lifecycle', 'prepare', 'confirm']
        assert current.observer is None
        first = current.read()
        assert first['event_status'] == 'waiting_game_init'
        now = 1.
        collector.frame, collector.game_time, collector.damage = 2, 1, 120
        second = current.read()
        assert second['battle_id'] == first['battle_id']
        assert second['statistics']['rows']['char_a']['damage'] == 120
        assert calls.count('attach') == calls.count('lifecycle') == 1
        assert calls[-2:] == ['confirm', 'attach']
    finally:
        current.close()


@pytest.mark.parametrize('failure', [ProcessChanged, UnsupportedVersion])
def test_source_invalidated_during_observer_recovery_stops_publication(failure):
    current, collector, calls = session()
    collector.observer_requires_lifecycle = True
    collector.observer_lifecycle_ready = lambda: True
    original = collector.read_lifecycle
    stage = 'level_a'
    collector.read_lifecycle = lambda: dict(original(), metadata=dict(stage_id=stage, evidence='fixture'))
    try:
        current.connect()
        first = current.read()
        current.observer.status = ObserverStatus.FAILED
        stage = 'level_b'
        collector.damage = 0

        def invalid():
            raise failure('invalidated')

        collector.observer_lifecycle_ready = invalid
        with pytest.raises(failure, match='invalidated'):
            current.read()
        assert calls.count('attach') == calls.count('detach') == 1
        assert current.runtime.display_sample()['battle_id'] == first['battle_id']
    finally:
        current.close()


@pytest.mark.parametrize('failure', [ProcessChanged, UnsupportedVersion])
@pytest.mark.parametrize('phase', ['locate', 'prepare', 'confirm', 'start'])
def test_source_invalidated_during_connection_cannot_degrade_to_snapshots(phase, failure):
    current, collector, calls = session()
    collector.observer_requires_lifecycle = True
    records = []
    current.audit = lambda kind, data: records.append(kind)

    def invalid():
        raise failure('invalidated')

    collector.observer_lifecycle_ready = lambda: True
    if phase == 'locate':
        collector.locate_lifecycle = invalid
    elif phase == 'prepare':
        current.prepare_observer = invalid
    elif phase == 'confirm':
        collector.observer_lifecycle_ready = invalid
    else:
        class InvalidObserver(LiveObserver):
            def start(self):
                invalid()
        current.observer_factory = InvalidObserver
    try:
        with pytest.raises(failure, match='invalidated'):
            current.connect()
        assert current.observer is None
        assert 'attach' not in calls and 'observer_ready' not in records
        assert calls.count('detach') == (1 if phase == 'start' else 0)
    finally:
        current.close()


@pytest.mark.parametrize('audit_error', [OSError('journal unavailable'), PermissionError('journal denied')])
def test_observer_ready_diagnostic_failure_preserves_healthy_source_and_event_reads(audit_error):
    current, collector, calls = session()
    attempted = []

    class ReadyObserver(LiveObserver):
        def start(self):
            super().start()
            self.status = ObserverStatus.READY

    current.observer_factory = ReadyObserver

    def audit(kind, _data):
        attempted.append(kind)
        if kind == 'observer_ready':
            raise audit_error

    current.audit = audit
    try:
        current.connect()
        observer = current.observer
        assert current.event_status == 'ready' and current.event_error is None
        assert current._pending_observers == [] and calls == ['transport', 'attach', 'lifecycle']
        current.locate()
        current.read()
        observer.sequence = observer.epoch = 1
        observer.events = [event(1)]
        collector.frame, collector.game_time, collector.damage = 2, 1, 120
        sample = current.read()
        assert sample['statistics']['rows']['char_a']['observed_damage'] == 20
        assert sample['event_status'] == 'recording' and current.observer is observer
        assert observer.status == ObserverStatus.READY and calls.count('attach') == 1 and 'detach' not in calls
        assert 'observer_ready' in attempted and 'observer_error' not in attempted
    finally:
        current.close()


@pytest.mark.parametrize('diagnostic', ['observer_error', 'observer_cleanup_error'])
def test_failed_observer_diagnostic_cannot_replace_failure_or_skip_owned_cleanup(diagnostic):
    calls, owners = [], []

    class FailedObserver(LiveObserver):
        def start(self):
            owners.append(self)
            super().start()
            raise RuntimeError('controlled source startup failure')

        def stop(self):
            super().stop()
            if diagnostic == 'observer_cleanup_error' and calls.count('detach') == 1:
                raise RuntimeError('controlled cleanup pending')

    def audit(kind, _data):
        if kind == diagnostic:
            raise PermissionError('controlled diagnostic sink failure')

    current = CollectionSession('adb', 'serial', collector=Collector(calls), frida_remote='remote',
                                observer_factory=FailedObserver, audit=audit)
    try:
        current.connect()
        assert current.event_status == 'failed' and current.event_error == 'controlled source startup failure'
        assert current.observer is None and calls.count('detach') == 1
        assert current._pending_observers == (owners if diagnostic == 'observer_cleanup_error' else [])
        current.locate()
        assert current.read()['statistics']['rows']['char_a']['damage'] == 100
    finally:
        current.close()
    assert not current._pending_observers and calls[-1] == 'collector_close'


@pytest.mark.parametrize('error', [MemoryError('resource failure'), InterruptedError('cancelled')])
def test_observer_diagnostic_does_not_contain_resource_or_cancellation(error):
    current, _, _ = session()

    def audit(*_):
        raise error

    current.audit = audit
    with pytest.raises(type(error)) as failure:
        current._audit_diagnostic('observer_ready', {})
    assert failure.value is error


def test_shared_entry_without_frida_keeps_shields_unknown():
    current, _, calls = session(live=False)
    current.connect()
    current.locate()
    sample = current.read()
    assert 'attach' not in calls
    assert sample['statistics']['rows']['char_a']['shield_absorbed'] is None
    assert sample['event_status'] == 'unavailable'
    current.close()


def test_enemy_page_shows_other_native_damage_separately_from_team_effective_damage():
    current, collector, _ = session()
    collector.read_enemies = lambda **kwargs: {'last_point': {'our_effective_damage': kwargs['our_damage']}}
    sample = {'session': 'test', 'statistics': {
        'rows': {'char_a': {'damage': 1200, 'effective_damage': 1100}},
        'non_team_output': {'trap_011_ore': {'damage': 500.0, 'healing': 0.0}},
    }}
    current._attach_enemy(sample)
    assert sample['enemy']['last_point']['our_effective_damage'] == 1100
    assert sample['enemy']['non_team_native_damage'] == 500


@pytest.mark.parametrize('complete', [True, False])
def test_enemy_page_matches_damage_to_the_exact_entered_uid(complete):
    current, collector, _ = session()
    reader = SimpleNamespace(poll_fast=lambda: {
        'ok': True, 'fixed_frame': 10,
        'enemies': [enemy('10'), enemy('20', eid='trap_box', roster_id=2)],
    })
    telemetry = EnemyTelemetry(reader, clock=lambda: 0, bootstrap=lambda _: True)
    collector.enemy_telemetry = telemetry
    collector.read_enemies = telemetry.sample
    sample = {
        'session': 'scope', 'frame': 10, 'game_time': 1.0,
        'statistics': {
            'rows': {'char_a': {'damage': 500, 'effective_damage': 400}},
            'enemy_state': {'complete': True, 'start_frame': 10, 'events': []},
            'enemy_damage': {'complete': complete, 'by_uid': {
                '10': {'eid': 'enemy_a', 'amount': 20.0},
                '20': {'eid': 'trap_box', 'amount': 7.0},
                '30': {'eid': 'trap_box', 'amount': 100.0},
            }},
        },
    }
    current._attach_enemy(sample)
    assert sample['enemy']['damage_scope'] == 'entered'
    point = sample['enemy']['last_point']
    assert point['our_effective_damage'] == 27
    assert point['our_damage_complete'] is complete


def test_default_entry_observes_after_certification_before_locating():
    calls = []
    current = CollectionSession('adb', 'serial', collector=Collector(calls),
                                observer_factory=LiveObserver)
    try:
        current.connect()
        current.locate()
        assert calls == ['transport', 'attach', 'lifecycle']
        assert current.observer.remote == '127.0.0.1:27043'
        assert current.read()['event_status'] == 'recording'
    finally:
        current.close()


def test_lifecycle_waits_for_game_signal_then_attaches_once_before_battle(monkeypatch):
    current, collector, calls = session()
    current.enable_lifecycle()
    records = []
    current.audit = lambda kind, data: records.append((kind, data))
    now, initialized = 0.0, False
    monkeypatch.setattr('collection_session.time.monotonic', lambda: now)

    def boot_ready():
        calls.append('check')
        return initialized

    def prepare_observer():
        calls.append('prepare')
        return True, 'ready'

    current.prepare_observer = prepare_observer
    monkeypatch.setattr(collector, 'observer_boot_ready', boot_ready)
    lifecycle = collector.read_lifecycle
    monkeypatch.setattr(collector, 'read_lifecycle', lambda: dict(lifecycle(), battle=None))
    try:
        current.connect()
        assert current.event_status == 'waiting_game_init'
        assert current.observer is None and current.capture is None
        for now in (0.2, 3.0, 25.0):
            with pytest.raises(CaptureRetry, match='lifecycle'):
                current.read()
        assert calls == ['transport', 'check', 'lifecycle', 'check', 'check']
        now, initialized = 26.0, True
        with pytest.raises(CaptureRetry, match='lifecycle'):
            current.read()
        assert current.event_status == 'ready'
        assert calls == ['transport', 'check', 'lifecycle', 'check', 'check', 'check', 'prepare', 'attach']
        assert [kind for kind, _ in records if kind.startswith('observer_')
                and kind != 'observer_game_init_probe'] == [
            'observer_waiting_game_init', 'observer_game_init_ready', 'observer_starting', 'observer_ready']
        monkeypatch.setattr(collector, 'read_lifecycle', lifecycle)
        assert current.read()['event_status'] == 'recording'
        assert calls.count('attach') == 1
    finally:
        current.close()


def test_lifecycle_fallback_starts_observer_during_same_battle_without_losing_snapshots(monkeypatch):
    current, collector, calls = session()
    current.enable_lifecycle()
    records = []
    current.audit = lambda kind, data: records.append((kind, data))
    now = 0.0
    monkeypatch.setattr('collection_session.time.monotonic', lambda: now)
    monkeypatch.setattr(collector, 'observer_boot_ready', lambda: False)
    collector.observer_boot_reason = 'class_slot_build_mismatch'
    monkeypatch.setattr(collector, 'observer_lifecycle_ready', lambda: now >= 2.0)

    def prepare_observer():
        calls.append('prepare')
        return True, 'ready'

    current.prepare_observer = prepare_observer
    try:
        current.connect()
        first = current.read()
        assert first['event_status'] == 'waiting_game_init'
        assert first['statistics']['rows']['char_a']['damage'] == 100
        assert first['event_watermark'] is None
        assert calls == ['transport', 'lifecycle']

        now = 2.0
        collector.frame, collector.game_time, collector.damage = 2, 1, 120
        baseline = current.read()
        assert baseline['battle_id'] == first['battle_id']
        assert baseline['event_status'] == 'recording'
        assert baseline['event_watermark']['frame'] == 2
        assert baseline['statistics']['coverage_start'] == first['statistics']['coverage_start'] == 0
        assert baseline['statistics']['rows']['char_a']['shield_coverage_start'] == 1
        assert baseline['statistics']['rows']['char_a']['damage'] == 120
        assert ('observer_game_init_ready', {'pid': 123, 'source': 'lifecycle'}) in records
        assert calls == ['transport', 'lifecycle', 'prepare', 'attach']

        collector.frame, collector.game_time, collector.damage = 3, 2, 150
        current.observer.sequence = current.observer.epoch = 1
        current.observer.events = [event(1, frame=3, game_time=2, amount=30)]
        result = current.read()
        assert result['event_status'] == 'recording'
        assert result['statistics']['rows']['char_a']['damage'] == 150
        assert result['statistics']['rows']['char_a']['observed_damage'] == 30
        assert calls.count('attach') == 1
    finally:
        current.close()


def test_lifecycle_locate_retries_are_bounded_during_game_start(monkeypatch):
    current, collector, calls = session()
    current.enable_lifecycle()
    now = 0.0
    monkeypatch.setattr('collection_session.time.monotonic', lambda: now)
    monkeypatch.setattr(collector, 'observer_boot_ready', lambda: False)
    locate = collector.locate_lifecycle

    def locate_lifecycle():
        if now < 5:
            calls.append('locate_pending')
            raise SampleUnavailable('游戏场景暂未可读')
        locate()

    monkeypatch.setattr(collector, 'locate_lifecycle', locate_lifecycle)
    try:
        current.connect()
        for now in (0.2, 1.0, 5.0):
            with pytest.raises(CaptureRetry, match='等待游戏初始化'):
                current.read()
        assert calls == ['transport', 'locate_pending']
        now = 5.3
        assert current.read()['event_status'] == 'waiting_game_init'
        assert calls == ['transport', 'locate_pending', 'lifecycle']
    finally:
        current.close()


def test_automatic_server_preparation_failure_preserves_snapshots_and_reason():
    current, _, calls = session()
    detail = '无法向选中的实例传输包内服务'
    current.prepare_observer = lambda: (False, detail)
    try:
        current.connect()
        current.locate()
        sample = current.read()
        assert calls == ['transport', 'lifecycle']
        assert current.observer is None and sample['event_status'] == 'failed'
        assert sample['event_error'] == detail
        assert sample['statistics']['rows']['char_a']['damage'] == 100
    finally:
        current.close()


def test_game_replacement_during_initialization_never_attaches_to_stale_process(monkeypatch):
    current, collector, calls = session()
    current.enable_lifecycle()
    records = []
    current.audit = lambda kind, data: records.append(kind)
    now = 0.0
    monkeypatch.setattr('collection_session.time.monotonic', lambda: now)
    monkeypatch.setattr(collector, 'observer_boot_ready', lambda: False)
    try:
        current.connect()
        now = 2.0

        def process_replaced():
            raise ProcessChanged('游戏进程已变化')

        monkeypatch.setattr(collector, 'observer_boot_ready', process_replaced)
        with pytest.raises(ProcessChanged):
            current.read()
        assert 'attach' not in calls
    finally:
        current.close()
    assert not any(kind.startswith('lifecycle_') for kind in records)
    assert calls[-1] == 'collector_close'


def test_process_change_after_native_fallback_ends_existing_lifecycle(monkeypatch):
    current, collector, calls = session()
    current.enable_lifecycle()
    now = 0.0
    monkeypatch.setattr('collection_session.time.monotonic', lambda: now)
    monkeypatch.setattr(collector, 'observer_boot_ready', lambda: False)
    try:
        current.connect()
        assert current.read()['state'] == 2

        def process_replaced():
            raise ProcessChanged('游戏进程已变化')

        now = 2.0
        monkeypatch.setattr(collector, 'observer_boot_ready', process_replaced)
        with pytest.raises(ProcessChanged):
            current.read()
        assert current.runtime.sessions.state == 'ended'
        assert current.runtime.sessions.connection == 'disconnected'
        assert 'attach' not in calls
    finally:
        current.close()


@pytest.mark.parametrize('failure', [ModuleNotFoundError('optional frida missing'),
                                    RuntimeError('Frida version mismatch'),
                                    ConnectionError('remote unreachable'),
                                    RuntimeError('attach failed')])
@pytest.mark.parametrize('cleanup_fails', [False, True])
def test_observer_start_failure_preserves_native_snapshots(failure, cleanup_fails):
    calls, audit = [], []

    class FailedObserver(LiveObserver):
        def start(self):
            super().start()
            raise failure

        def stop(self):
            super().stop()
            if cleanup_fails:
                raise RuntimeError('cleanup failed')

    collector = Collector(calls)
    current = CollectionSession('adb', 'serial', collector=collector,
                                frida_remote='remote',
                                observer_factory=FailedObserver,
                                audit=lambda kind, data: audit.append((kind, data)))
    try:
        current.connect()
        assert current.observer is None and current.capture.observer is None
        current.locate()
        first = current.read()
        collector.frame, collector.game_time, collector.damage = 2, 1, 120
        sample = current.read()
        assert sample['event_status'] == 'failed' and sample['event_error'] == str(failure)
        assert first['statistics']['rows']['char_a']['damage'] == 100
        row = sample['statistics']['rows']['char_a']
        assert row['damage'] == 120 and row['healing'] == 0
        assert row['shield_absorbed'] is None and row['active_damage'] is None
        assert sample['event_watermark'] is None
        assert calls == ['transport', 'attach', 'detach', 'lifecycle']
        assert ('observer_error', {'reason': str(failure), 'error_type': type(failure).__name__}) in audit
        assert any(kind == 'observer_cleanup_error' for kind, _ in audit) == cleanup_fails
    finally:
        if cleanup_fails:
            with pytest.raises(RuntimeError, match='cleanup failed'):
                current.close()
        else:
            current.close()
    assert calls[-1] == 'collector_close'
    assert calls.count('detach') == (2 if cleanup_fails else 1)
    assert bool(current._pending_observers) == cleanup_fails


def test_observer_construction_failure_also_degrades():
    def fail(*_args):
        raise RuntimeError('observer construction failed')

    current = CollectionSession('adb', 'serial', frida_remote='remote',
                                collector=Collector([]), observer_factory=fail)
    try:
        current.connect()
        current.locate()
        sample = current.read()
        assert sample['statistics']['rows']['char_a']['damage'] == 100
        assert sample['event_error'] == 'observer construction failed'
    finally:
        current.close()


@pytest.mark.parametrize('failure', [UnsupportedVersion('uncertified'),
                                    SampleUnavailable('process identity unverified')])
def test_collector_rejection_never_attaches_or_publishes(monkeypatch, failure):
    calls = []
    collector = Collector(calls)

    def reject(**_kwargs):
        raise failure

    monkeypatch.setattr(collector, 'connect', reject)
    current = CollectionSession('adb', 'serial', collector=collector, observer_factory=LiveObserver)
    try:
        with pytest.raises(type(failure)):
            current.connect()
        assert current.capture is None and 'attach' not in calls
        with pytest.raises(RuntimeError, match='not connected'):
            current.read()
    finally:
        current.close()


def test_live_gap_keeps_native_totals_and_freezes_event_coverage():
    current, collector, _ = session()
    current.connect()
    current.locate()
    current.read()
    current.observer.error = 'probe stopped'
    collector.frame, collector.game_time, collector.damage = 2, 1, 120
    sample = current.read()
    assert sample['event_status'] == 'gap'
    row = sample['statistics']['rows']['char_a']
    assert row['damage'] == 120 and row['event_coverage_end'] == 0
    assert not row['event_coverage_complete']
    current.close()


def test_event_gap_keeps_presence_so_full_cycle_dps_survives():
    current, collector, _ = session()
    current.connect()
    current.locate()
    current.read()
    current.observer.error = 'probe stopped'
    collector.frame, collector.game_time, collector.damage = 2, 1, 120
    sample = current.read()
    assert sample['event_status'] == 'gap'
    row = sample['statistics']['rows']['char_a']
    assert row['presence_complete'] is True and row['presence_seconds'] == 1
    collector.frame, collector.game_time, collector.damage = 4, 3, 150
    sample = current.read()
    row = sample['statistics']['rows']['char_a']
    assert sample['event_status'] == 'gap'
    assert row['damage'] == 150
    assert row['presence_complete'] is True and row['presence_seconds'] == 3
    current.close()


def test_observer_drain_exception_degrades_instead_of_stopping_snapshots(monkeypatch):
    current, collector, _ = session()
    try:
        current.connect()
        current.locate()
        current.read()
        collector.frame, collector.game_time, collector.damage = 2, 1, 120
        def fail():
            raise ConnectionError('drain disconnected')
        monkeypatch.setattr(current.observer, 'drain', fail)
        sample = current.read()
        assert sample['event_status'] == 'gap'
        assert 'drain disconnected' in sample['event_error']
        assert sample['statistics']['rows']['char_a']['damage'] == 120
        assert sample['statistics']['rows']['char_a']['event_coverage_end'] == 0
    finally:
        current.close()


def test_native_resources_are_closed_even_if_observer_cleanup_fails(monkeypatch):
    current, _, calls = session()
    current.connect()
    def fail():
        raise RuntimeError('observer detached already')
    monkeypatch.setattr(current.observer, 'stop', fail)
    with pytest.raises(RuntimeError):
        current.close()
    assert calls[-1] == 'collector_close'


def test_final_stopped_audit_failure_is_retained_and_retried_without_reclosing_resources():
    calls, stopped_records = [], []
    fail_once = True

    def audit(kind, data):
        nonlocal fail_once
        if kind == 'stopped':
            stopped_records.append(data)
            if fail_once:
                fail_once = False
                raise OSError('audit disk full')

    collector = Collector(calls)
    current = CollectionSession('adb', 'serial', collector=collector, audit=audit)
    with pytest.raises(OSError, match='audit disk full'):
        current.close()
    assert not current.closed
    assert current.cleanup_errors == {'audit': ['audit disk full']}
    assert calls.count('collector_close') == 1

    current.close()
    assert not current.closed  # historical audit failures remain reportable
    assert calls.count('collector_close') == 1
    assert len(stopped_records) == 2
    assert stopped_records[-1] == {'cleanup_errors': {'audit': ['audit disk full']}}


def test_final_watermark_clips_intervals_without_creating_a_gap(monkeypatch):
    current, collector, _ = session()
    current.connect()
    current.locate()
    current.read()
    current.observer.sequence = current.observer.epoch = 1
    current.observer.events = [event(1)]
    collector.frame, collector.game_time, collector.damage = 2, 1, 120
    collector.state = 3
    sample = current.read()
    row = sample['statistics']['rows']['char_a']
    assert sample['event_status'] == 'finished'
    assert sample['statistics']['ended'] and row['active_damage'] == 1
    assert row['event_coverage_end'] == 1 and row['event_coverage_complete']
    assert current.read()['event_status'] == 'finished'
    current.close()
    assert current.capture.adapter.result()['rows']['char_a']['event_coverage_complete']


def test_late_settlement_publishes_matching_native_and_statistics_revision(monkeypatch):
    current, collector, _ = session()
    current.connect()
    current.locate()
    current.read()
    collector.frame, collector.game_time = 2964, 98.8
    collector.damage = 28985.8828125
    collector.state = 3
    initial = current.read()
    assert initial['statistics']['rows']['char_a']['damage'] == initial['rows'][0]['damage']
    collector.damage = 31899.103515625
    revised = current.read()
    assert revised['frame'] == initial['frame'] == 2964
    assert revised['statistics']['rows']['char_a']['damage'] == revised['rows'][0]['damage'] == collector.damage
    assert revised['snapshot_revision'] > initial['snapshot_revision']
    assert revised['event_watermark'] == initial['event_watermark']
    assert revised['statistics']['game_time'] == initial['statistics']['game_time']
    assert revised['statistics']['rows']['char_a']['recent_damage'] is None
    assert current.read()['snapshot_revision'] == revised['snapshot_revision']
    collector.session = 'new battle'
    with pytest.raises(CaptureRetry, match='lifecycle: end/finished'):
        current.read()
    assert current.runtime.sessions.state == 'ended'
    assert current.capture.adapter.result()['rows']['char_a']['damage'] == 31899.103515625
    current.close()
