"""Shared GUI/CLI lifecycle; default event observation can degrade to snapshots."""
import math
import time
from dataclasses import asdict, replace

from autochess_context import native_local_player
from battle_history import BattleRecord, HistoryError

from collector import (Collector, SampleUnavailable, BattleChanged, ProcessChanged,
                       UnsupportedVersion, collector_process)
from enemy_telemetry import defense_enemy_projection
from collection_failures import can_contain_feature_failure
from event_capture import CaptureRetry, LiveEventCapture
from event_probe import ObserverPending, ObserverReadRetry, ObserverStatus
from autochess_context import NATIVE_AUTOCHESS_CHARACTER_COUNTERS
from event_probe import EventProbe, native_queue_reset_receipt, probe_cursor_lifetime
from native_publication import NativePublication
from connection import (ConnectionDiagnostics, ConnectionUnavailable, DetectionStatus,
                        DEFAULT_EVENT_QUEUE_MEMORY_MIB, event_queue_memory_mib as validate_event_queue_memory_mib)
from metrics import TimingWindow, timed, timing_batch
from native_pc_collector import NativePcCollector


DEFAULT_FRIDA_REMOTE = '127.0.0.1:27043'
WAITING_GAME_INIT = 'waiting_game_init'
WAITING_OBSERVER = 'waiting_observer'
_WAITING = (WAITING_GAME_INIT, WAITING_OBSERVER)
_BOOT_POLL_PERIOD = 1.0
_LIFECYCLE_LOCATE_RETRY = 5.0
HISTORY_NOTICE_FAILED = '战绩已保存；列表通知失败，可打开战绩页或点击刷新恢复。'


def _local_defense_enemy_damage(sample, scope):
    unknown = dict(scope='local_account', complete=False, by_uid={})
    if scope.get('phase') != 4:
        return unknown
    player = native_local_player(sample)
    if player is None:
        return unknown
    multiplayer = sample['multiplayer']
    statistics = player['statistics']
    if (multiplayer.get('scope_kind') != 'defense' or multiplayer.get('context_identity') != scope
            or statistics.get('session') != f"{multiplayer['scope']}:{player['player_uid']}"
            or statistics.get('game_time') != sample.get('game_time')):
        return unknown
    damage = statistics.get('enemy_damage')
    if not isinstance(damage, dict):
        return unknown
    return dict(damage, scope='local_account', complete=(damage.get('complete') is True
                                                         and player.get('coverage_complete') is True))


class AndroidObserverStartupTerminated(ProcessChanged):
    """A confirmed process loss while admitting events also ends automatic startup."""
    code = 'android_observer_startup_terminated'

    def __init__(self, previous):
        message = ('逐击统计启动期间游戏进程已退出，已停止自动重试。'
                   '重启游戏后，可取消勾选「记录每次伤害和治疗」并应用设置，使用累计快照，'
                   '或点「重新连接」手动重试。')
        super().__init__(message)
        base = previous if isinstance(previous, ConnectionDiagnostics) else ConnectionDiagnostics()
        self.diagnostics = replace(base, status=DetectionStatus.ERROR, code=self.code,
                                   connection_ok=False, message=message, error='')


class CollectionSession:
    def __init__(self, adb, serial, *, frida_remote=DEFAULT_FRIDA_REMOTE, audit=None, log=print,
                 collector=None, observer_factory=None, prepare_observer=None,
                 history=None, on_history=None, on_history_result=None, state_dir=None,
                 autochess_enabled=None, debug_mode=None, performance_diagnostics=None,
                 event_queue_memory_mib=DEFAULT_EVENT_QUEUE_MEMORY_MIB):
        self.collector = (collector if collector is not None else
                          Collector(adb, serial, log=log, state_dir=state_dir))
        self.frida_remote = frida_remote
        self.observer_factory = observer_factory
        self.prepare_observer = prepare_observer
        self.autochess_enabled = autochess_enabled
        self.event_queue_memory_mib = event_queue_memory_mib
        if not callable(event_queue_memory_mib):
            # Validation is shared with connection persistence and CLI.
            validate_event_queue_memory_mib(event_queue_memory_mib)
        self.debug_mode = debug_mode
        self.observer: EventProbe | None = None
        self._pending_observers = []
        self.capture = None
        self.audit = audit or (lambda *_args: None)
        self.performance_diagnostics = performance_diagnostics or (lambda: False)
        self._performance_timings = TimingWindow(self.performance_diagnostics, self.audit, source='collector')
        self.event_status = 'unavailable'
        self._observer_lease = None
        self._startup_failure = None
        self._android_recovery = None
        self._recovery_iteration = 0
        self._pause_revision = 0
        self.event_error = None
        self._next_boot_check = float('-inf')
        self._next_lifecycle_locate = float('-inf')
        self._lifecycle_bound = False
        self._last_boot_probe = None
        self._enemy_session = None
        self._enemy_last_poll = float('-inf')
        self._enemy_projection_retry_at = 0.
        self._enemy_payload = None
        self._enemy_event_data = {}
        self.runtime = None
        self.closed = False
        self._resources_closed = False
        # Retain cleanup failures and retired observers across snapshot fallback
        # and battle retries. Shutdown must retry releases and report failures.
        self.cleanup_errors = {}
        self.history = history
        # Display owners get one notification per newly committed record; the
        # callback must not read history itself (the session owns the write).
        self.on_history = on_history
        self.on_history_result = on_history_result
        self.history_error = None
        self._pending_history = None
        self._observer_generation = None
        self.events_paused = False
        self._event_capture_generation = 0
        self._pending_event_control = None
        self._pause_tail = None
        self._event_identity_only = getattr(self.collector, 'event_identity_only', False)
        self._snapshot_fallback_observer = None

    def _audit_diagnostic(self, kind, data):
        """Optional observer logging cannot decide source ownership or health."""
        try:
            self.audit(kind, data)
        except Exception as error:
            if not can_contain_feature_failure(error):
                raise

    def enable_lifecycle(self, runtime=None):
        """Use ordered battle generations in the GUI and capture entry points."""
        if self.capture is not None:
            raise RuntimeError('enable lifecycle before connecting')
        from battle_lifecycle import BattleRuntime
        self.runtime = runtime if runtime is not None else BattleRuntime()
        self._pending_history = self.runtime.pending_history
        self.runtime.record = self._record_lifecycle_observation
        if isinstance(self.runtime, BattleRuntime):
            self.runtime.record_terminal_ack = lambda decision: self._audit_diagnostic('terminal_ack_decision', decision)

    def _record_lifecycle_observation(self, observation):
        # Tag the audit copy before the ACK. A missing decision must not make
        # a new capture look like an old journal with archive-only outcomes.
        if (getattr(observation, 'kind', None) == 'end' and getattr(self.runtime, 'record_terminal_ack', None) is not None
                and 'terminal_tail_version' in (observation.events or {})):
            observation = replace(observation, events=dict(observation.events, terminal_ack_decision_version=1))
        self.audit('lifecycle_observation', observation)

    def _is_native_pc(self):
        diagnostics = getattr(self.collector, 'diagnostics', None)
        return getattr(diagnostics, 'platform', None) == 'native_pc'

    def _observer_requested(self):
        if self._is_native_pc():
            # Native Windows observation has no remote Android endpoint.
            # The empty string is the explicit --no-events sentinel.
            return self.runtime is not None and self.frida_remote is None
        return bool(self.frida_remote)

    def _require_live_target(self):
        if self._startup_failure is not None:
            raise ConnectionUnavailable(self._startup_failure.message, self._startup_failure)

    def connect(self):
        self._require_live_target()
        # All capabilities, including snapshot-only collection, use the same
        # generation, terminal-evidence and archive owners.
        if self.runtime is None:
            self.enable_lifecycle()
        self.collector.connect(locate=False)
        self._lifecycle_bound = False
        process = collector_process(self.collector)
        self.audit('connected', {'diagnostics': vars(self.collector.diagnostics),
                                 'pid': process.pid,
                                 'process_instance': getattr(process, 'process_instance', None)})
        if self._is_native_pc():
            self.event_error = getattr(self.collector, 'event_capability', {}).get('error')
            if self.observer_factory is not None and not self._observer_requested():
                self.event_error = 'PC 观察者需要生命周期模式及 frida_remote=None'
            if self._observer_requested() and callable(getattr(self.collector, 'observer_boot_ready', None)):
                self.event_status, self.event_error = WAITING_GAME_INIT, None
                self._next_boot_check = float('-inf')
                if not self._finish_when_game_ready():
                    self._audit_diagnostic('observer_waiting_game_init', {'pid': process.pid})
                return
            self._finish_connect()
            return
        if not self.frida_remote:
            capability = getattr(self.collector, 'event_capability', {})
            self.event_error = capability.get('error')
            self._finish_connect()
            return
        self.event_status, self.event_error = WAITING_GAME_INIT, None
        self._next_boot_check = float('-inf')
        if not self._finish_when_game_ready() and self.event_status == WAITING_GAME_INIT:
            self._audit_diagnostic('observer_waiting_game_init', {'pid': collector_process(self.collector).pid})

    @staticmethod
    def _probe_ready(probe):
        try:
            return probe()
        except (BattleChanged, UnsupportedVersion):
            raise
        except SampleUnavailable:
            # A partial identity read proves neither readiness nor replacement.
            return False

    def _finish_when_game_ready(self):
        if self.event_status not in _WAITING:
            return True
        now = time.monotonic()
        if now < self._next_boot_check:
            return False
        self._next_boot_check = now + _BOOT_POLL_PERIOD
        pid = collector_process(self.collector).pid
        source = 'build_metadata'
        if not self._probe_ready(self.collector.observer_boot_ready):
            fast_reason = getattr(self.collector, 'observer_boot_reason', None)
            lifecycle_bound = self._lifecycle_bound
            lifecycle_ready = getattr(self.collector, 'observer_lifecycle_ready', None)
            # A provider must explicitly supply this readiness proof. Native
            # PC keeps its VM initialization gate; scene presence cannot replace it.
            fallback_ready = (not self._is_native_pc() and lifecycle_bound
                              and callable(lifecycle_ready) and self._probe_ready(lifecycle_ready))
            probe = dict(pid=pid, fast_reason=fast_reason,
                         lifecycle_reason=(getattr(self.collector, 'observer_boot_reason', None)
                                           if lifecycle_bound else 'lifecycle_unbound'),
                         lifecycle_ready=bool(fallback_ready))
            if probe != self._last_boot_probe:
                self._audit_diagnostic('observer_game_init_probe', probe)
                self._last_boot_probe = probe
            if not fallback_ready:
                return False
            source = 'lifecycle'
        if getattr(self.collector, 'observer_requires_lifecycle', False) and not self._lifecycle_bound:
            try:
                self._locate_pending_lifecycle()
            except CaptureRetry:
                return False
        self._audit_diagnostic('observer_game_init_ready', {'pid': pid, 'source': source})
        self._finish_connect()
        return self.event_status not in _WAITING

    def _finish_connect(self):
        if self._observer_requested():
            self._attach_observer()
        self._start_capture()

    def _start_capture(self):
        if self.runtime is not None:
            self.collector.event_capability = dict(status=self.event_status, error=self.event_error)
            self._bind_lifecycle()
        if self.capture is None:
            self.capture = LiveEventCapture(self.collector, self.observer, audit=self.audit)

    def _bind_lifecycle(self):
        if not self._lifecycle_bound:
            self.collector.locate_lifecycle()
            self._lifecycle_bound = True
            self.audit('lifecycle_header', {'feed': self.runtime.feed.id, 'publication_version': 2})

    def _locate_pending_lifecycle(self):
        if (self._is_native_pc() or self.runtime is None
                or not callable(getattr(self.collector, 'observer_lifecycle_ready', None))
                or time.monotonic() < self._next_lifecycle_locate):
            raise CaptureRetry('等待游戏初始化')
        try:
            self._bind_lifecycle()
        except (BattleChanged, UnsupportedVersion):
            raise
        except (OSError, RuntimeError, UnicodeError) as exc:
            self._next_lifecycle_locate = time.monotonic() + _LIFECYCLE_LOCATE_RETRY
            self._audit_diagnostic('observer_lifecycle_locate_retry', {
                'pid': collector_process(self.collector).pid, 'reason': getattr(exc, 'reason', str(exc)),
            })
            raise CaptureRetry('等待游戏初始化') from exc

    def wait_for_game_init(self, *, wait_seconds, cancelled=None):
        """Bound the CLI readiness wait, using the same probe as live collection."""
        self._require_live_target()
        deadline = time.monotonic() + wait_seconds
        while self.event_status in _WAITING:
            if cancelled is not None and cancelled():
                raise InterruptedError('collection cancelled before game initialization')
            try:
                game_ready = self._finish_when_game_ready()
            except ProcessChanged:
                if self.runtime is not None and self.capture is not None:
                    self.runtime.process_changed()
                    self._drain_archives()
                raise
            if game_ready:
                return
            if (not self._is_native_pc() and self.runtime is not None
                    and callable(getattr(self.collector, 'observer_lifecycle_ready', None))):
                # The headless entry waits before its first public read. Use
                # the same guarded lifecycle path as desktop collection so
                # scene readiness and pre-observer counters can be established.
                try:
                    self.read()
                except CaptureRetry:
                    pass
                if self.event_status not in _WAITING:
                    return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if self.event_status == WAITING_OBSERVER:
                    raise SampleUnavailable(self.event_error)
                raise SampleUnavailable('等待游戏初始化超时')
            time.sleep(min(0.2, remaining))

    def _configure_observer(self, factory):
        self.observer = factory(self.collector, self.frida_remote)
        configure_queue = getattr(self.observer, 'set_event_queue_memory_mib', None)
        if callable(configure_queue):
            budget = self.event_queue_memory_mib() if callable(self.event_queue_memory_mib) else self.event_queue_memory_mib
            configure_queue(validate_event_queue_memory_mib(budget))
        if self.autochess_enabled is not None:
            configure = getattr(self.observer, 'set_autochess_setting', None)
            if callable(configure):
                configure(self.autochess_enabled)
        timing = getattr(self.observer, 'set_request_timing_audit', None)
        if callable(timing):
            if self.debug_mode is None:
                timing(self.audit)
            else:
                timing(self.audit, enabled=self.debug_mode)
        configure_performance = getattr(self.observer, 'set_performance_diagnostics', None)
        if callable(configure_performance):
            configure_performance(self.audit, enabled=self.performance_diagnostics)

    def _wait_for_observer(self, reason):
        self.event_status, self.event_error = WAITING_OBSERVER, str(reason)
        self._next_boot_check = time.monotonic() + 5
        self._audit_diagnostic('observer_waiting', {'code': reason.code})
        return False

    def _attach_observer(self, *, reconnect=False, replace_pc=None):
        # A failed stop can leave live hooks or a native session behind. The
        # session keeps their ownership across snapshot fallback and must not
        # construct another observer until every retired owner is released.
        if not self._retire_observer(keep_lease=reconnect):
            if self._observer_lease is not None:
                return self._wait_for_observer(ObserverPending(
                    'observer_busy', '正在等待旧事件观察器释放。'))
            self.event_status = 'failed'
            self.event_error = '旧事件观察者尚未释放，请重试清理后重新连接'
            self._audit_diagnostic('observer_attach_blocked', {
                'reason': self.event_error, 'pending_observers': len(self._pending_observers),
            })
            return False
        self.event_status, self.event_error = 'attaching', None
        android = not self._is_native_pc()
        acquire = getattr(self.collector, 'observer_lease', None) if android else None
        try:
            factory = self.observer_factory
            if factory is None:
                # Standard PC and MuMu have distinct Frida observers. The
                # native-only package supplies its own factory before here.
                try:
                    from event_observer import FridaEventObserver, NativePcFridaObserver
                except ModuleNotFoundError as exc:
                    if android or exc.name != 'event_observer':
                        raise
                    raise RuntimeError('PC 账本缺少原生事件源。') from exc
                factory = FridaEventObserver if android else NativePcFridaObserver
            if acquire and not reconnect:
                self._observer_lease = acquire(self.frida_remote)
            if self.prepare_observer is not None:
                ok, detail = self.prepare_observer()
                if not ok:
                    if acquire:
                        raise ObserverPending('endpoint_unavailable', '事件服务暂时无法连接。')
                    raise RuntimeError(detail)
            # Endpoint preparation can outlive the scene or process checked
            # at boot. Require a new proof from the bound read-only source.
            if (getattr(self.collector, 'observer_requires_lifecycle', False)
                    and not self._probe_ready(self.collector.observer_lifecycle_ready)):
                if reconnect:
                    raise ObserverPending('inspection_failed', '正在重新核实游戏场景。')
                self.event_status = WAITING_GAME_INIT
                self._next_boot_check = time.monotonic() + _BOOT_POLL_PERIOD
                self._release_observer_lease()
                return False
            mode = None
            if self._observer_lease:
                mode = self._observer_lease.recheck() if reconnect else self._observer_lease.check()
            self._configure_observer(factory)
            if replace_pc is not None and (
                    type(self.observer) is not type(replace_pc) or self.observer is replace_pc
                    or self.observer.collector is not self.collector or not replace_pc.owns_live_process()):
                raise RuntimeError('无法确认原 PC 进程及 Frida 采集入口')
            if android:
                self._audit_diagnostic('observer_starting', {'agent': mode} if mode else {})
            try:
                self.observer.start()
            except Exception as exc:
                # A detached transport alone still permits a verified snapshot.
                # A dead target cannot provide either source, even if a counter
                # session was already opened while waiting for initialization.
                if android and getattr(self.observer, 'startup_process_terminated', False) is True:
                    failure = AndroidObserverStartupTerminated(self.collector.diagnostics)
                    self._startup_failure = failure.diagnostics
                    self._android_recovery = None
                    self.event_status, self.event_error = 'failed', str(failure)
                    raise failure from exc
                raise
            if self._observer_lease:
                self._observer_lease.confirm()
            self.event_status = 'ready'
            self._audit_diagnostic('observer_ready', {
                'remote': self.frida_remote, **getattr(self.observer, 'probe_modes', {}),
                **self._android_attach_diagnostic(),
                **({'iteration': self._recovery_iteration} if reconnect else {}),
            })
            return True
        except ObserverPending as exc:
            self._retire_observer(keep_lease=reconnect)
            return self._wait_for_observer(exc)
        except (BattleChanged, UnsupportedVersion) as exc:
            # The snapshot source is invalid too. Never report a usable fallback.
            # A PID change during session creation or lease confirmation may
            # remove the observer before the desktop gets the exception.
            if isinstance(exc, ProcessChanged) and (step := self._android_attach_diagnostic()):
                self._audit_diagnostic('observer_error', {'error_type': type(exc).__name__, **step})
            self._retire_observer()
            raise
        except Exception as exc:
            self.event_status, self.event_error = 'failed', str(exc)
            failure = {'reason': str(exc), 'error_type': type(exc).__name__}
            failure.update(self._android_attach_diagnostic())
            code = getattr(exc, 'code', None)
            if type(code) in (str, int):
                failure['code'] = code
            script_error = getattr(self.observer, 'script_error', None)
            if isinstance(script_error, dict) and script_error:
                failure['script_error'] = dict(script_error)
            modes = getattr(self.observer, 'probe_modes', None)
            if isinstance(modes, dict) and isinstance(modes.get('probe_source'), dict):
                failure['probe_source'] = dict(modes['probe_source'])
            self._audit_diagnostic('observer_error', failure)
            self._retire_observer(keep_lease=reconnect)
            if reconnect:
                if not can_contain_feature_failure(exc):
                    raise
                return self._wait_for_observer(ObserverPending(
                    'endpoint_unavailable', '事件会话暂时无法恢复。'))
            return False

    def _android_attach_diagnostic(self):
        if self._is_native_pc() or self.observer is None:
            return {}
        from mumu_diagnostics import attach_step
        step = attach_step(getattr(self.observer, 'mumu_attach_step', None))
        return {'mumu_attach_step': step} if step else {}

    def _release_observer_lease(self):
        if self._observer_lease is not None:
            self._observer_lease.close()
            self._observer_lease = None

    def _retire_observer(self, *, keep_lease=False):
        """Remove an unusable observer from capture, not from cleanup ownership."""
        observer, self.observer = self.observer, None
        self._pending_event_control = self._pause_tail = None
        self._event_capture_generation = 0
        if observer is not None and self.runtime is not None:
            self.runtime.observer_retired(observer)
        if self.capture is not None and self.capture.observer is observer:
            self.capture.observer = None
        if observer is not None and observer not in self._pending_observers:
            # Claim ownership before stop or diagnostic I/O can fail.
            self._pending_observers.append(observer)
        for pending in tuple(self._pending_observers):
            try:
                pending.stop()
            except BaseException as cleanup:
                self.cleanup_errors.setdefault('observer', []).append(str(cleanup))
                self._audit_diagnostic('observer_cleanup_error', {'reason': str(cleanup), 'error_type': type(cleanup).__name__})
                if not isinstance(cleanup, Exception):
                    raise
            else:
                self._pending_observers.remove(pending)
        if self._pending_observers:
            return False
        if not keep_lease:
            self._release_observer_lease()
        return True

    @property
    def android_recovering(self):
        # A ready endpoint awaiting a battle sample can serve controls and
        # diagnostics already. In the lobby that sample may never arrive.
        return self._android_recovery in ('attach', 'pause')

    def _android_detached(self):
        # Only an admitted MuMu provider may signal physical session loss.
        # Rejection of a sample, a script error or a missing ACK cannot.
        if self._observer_lease is None or self._is_native_pc():
            return False
        detached = getattr(self.observer, 'should_reconnect_android', None)
        return callable(detached) and detached() is True

    def _recover_android_observer(self):
        if self._android_detached():
            repeated = self._android_recovery in ('baseline', 'pause')
            self._android_recovery = 'attach'
            self._recovery_iteration += 1
            self._next_boot_check = float('-inf')
            self._audit_diagnostic('observer_disconnected', {
                'iteration': self._recovery_iteration,
                'code': getattr(self.observer, 'detach_reason', None),
                'generation': self.runtime.sessions.generation,
            })
            if repeated:
                self._retire_observer(keep_lease=True)
                self._wait_for_observer(ObserverPending(
                    'endpoint_unavailable', '事件会话反复断开，稍后自动重试。'))
        if not self.android_recovering:
            return
        if self._android_recovery == 'attach':
            if time.monotonic() < self._next_boot_check or not self._attach_observer(reconnect=True):
                raise CaptureRetry(self.event_error)
        if self.events_paused:
            # A busy pause barrier owns this new script. Retry its receipt
            # in place, without installing a second producer or a new segment.
            self._android_recovery = 'pause'
            try:
                reply = self.observer.set_capture_paused(True, self._pause_revision)
            except ObserverReadRetry as exc:
                raise CaptureRetry(str(exc)) from exc
            if (reply.get('paused') is not True or reply.get('revision') != self._pause_revision
                    or type(reply.get('capture_generation')) is not int):
                raise RuntimeError('事件暂停确认与请求不匹配')
            self._event_capture_generation = reply['capture_generation']
            self.event_status = 'paused'
            self.collector.event_capability = dict(status='paused', error=None)
            self._android_recovery = self._observer_generation = None
            return
        # The replacement script starts an independent sequence. Do not give
        # it the previous queue's cursor, pending ACK or control tail.
        sessions = self.runtime.sessions
        if sessions.latest_sample is not None and sessions.state in ('playing', 'frozen'):
            boundary = self.runtime.begin_observer_recovery_segment()
            self.capture = LiveEventCapture(self.collector, self.observer, audit=self.audit)
            self.audit('event_capture_segment', boundary)
            self._drain_archives()
        self._observer_generation = None
        self.collector.event_capability = dict(status='ready', error=None)
        self._android_recovery = 'baseline'

    def _prepare_battle_observer(self, observation):
        generation = observation.generation
        previous, self._observer_generation = self._observer_generation, generation
        error = (observation.events or {}).get('error')
        if (self.event_status in _WAITING or
                previous is None or previous == generation or not self._observer_requested()):
            return False, self.observer
        status = getattr(self.observer, 'status', None)
        # Sampling admission and transport lifetime are independent. A guarded
        # read can fail while the producer, cursor and queued prefix remain live.
        # An untyped external provider has no positive transport-health proof.
        observer_ready = self.observer is not None and (
            status == ObserverStatus.READY or (status is None and not error))
        process_owned = self.observer is not None and not getattr(
            self.observer, 'can_restart_in_process', True)
        if observer_ready or process_owned:
            if error or not observer_ready:
                self._audit_diagnostic('observer_recovery_deferred', dict(
                    generation=generation, observer_status=status,
                    code='sample_rejected' if observer_ready else 'observer_unavailable',
                    can_restart_in_process=not process_owned))
            return False, self.observer
        # The feed has confirmed a different battle. A failed attempt belongs
        # to this generation even when its first event barrier needs a retry.
        old_status, old_error = self.event_status, error or self.event_error
        self._attach_observer()
        self.collector.event_capability = dict(status=self.event_status, error=self.event_error)
        if self.event_status == WAITING_OBSERVER:
            raise CaptureRetry(self.event_error)
        self._audit_diagnostic('observer_retry', dict(generation=generation, previous_status=old_status,
                                         previous_error=old_error, event_status=self.event_status,
                                         event_error=self.event_error))
        return True, self.observer

    @property
    def event_pause_supported(self):
        return (self.observer is not None
                and getattr(self.observer, 'status', None) == ObserverStatus.READY
                and getattr(self.observer, 'capture_pause_supported', False) is True
                and callable(getattr(self.observer, 'set_capture_paused', None)))

    def _cancel_stale_pause_tail(self):
        tail = self._pause_tail
        if (tail is None or len(tail) < 4 or tail[2] is self.observer
                and tail[3] is probe_cursor_lifetime(self.observer)):
            return False
        # The old physical source was replaced. Retire its logical capability,
        # never send its target to the replacement or stop a healthy new script.
        if self.runtime is not None:
            self.runtime.observer_retired(tail[2])
        self._pending_event_control = self._pause_tail = None
        self._event_capture_generation = 0
        return True

    def set_events_paused(self, paused, revision):
        """Run on the acquisition owner; a protocol reply alone cannot rewrite history."""
        if type(paused) is not bool or type(revision) is not int or not 1 <= revision <= 2147483647:
            raise ValueError('无效的事件暂停请求')
        if not self.event_pause_supported:
            raise RuntimeError('当前观察者不支持暂停事件采集')
        if self._cancel_stale_pause_tail():
            raise ObserverReadRetry('旧来源的暂停确认已取消，请在当前来源重试')
        if self._pending_event_control is not None and self._pending_event_control[0] != paused:
            # Finish an already issued physical pause and its owned tail before
            # enabling callbacks again. A newer desired value cannot erase it.
            self.set_events_paused(*self._pending_event_control)
        if self.runtime is not None and not self.runtime.settle_event_ack(self.observer):
            raise ObserverReadRetry('等待已接纳事件前缀的确认')
        try:
            reply = self.observer.set_capture_paused(paused, revision)
        except ObserverReadRetry:
            self._pending_event_control = (paused, revision)
            raise
        if (not isinstance(reply, dict) or reply.get('paused') is not paused
                or type(reply.get('revision')) is not int or reply['revision'] != revision):
            raise RuntimeError('事件暂停确认与请求不匹配')
        generation = reply.get('capture_generation')
        if generation is not None and (type(generation) is not int or generation < self._event_capture_generation):
            raise RuntimeError('事件控制世代无效或回退')
        changed = (self.events_paused != paused or
                   generation is not None and generation != self._event_capture_generation)
        if changed and self.runtime is not None and (paused or not self.events_paused):
            sequence = reply.get('sequence')
            if type(sequence) is not int or sequence < 0:
                raise RuntimeError('事件控制确认缺少有效的尾部水位')
            if self._pause_tail is None:
                self._pause_tail = (sequence, self.runtime.sessions.generation,
                                    self.observer, probe_cursor_lifetime(self.observer))
            self._pending_event_control = (paused, revision)
            if not self.runtime.control_tail_ready(sequence):
                self.runtime.poll_control_tail(self.collector, self.observer, *self._pause_tail)
            if not self.runtime.control_tail_ready(sequence):
                raise ObserverReadRetry('等待暂停前已采集尾部接纳和确认')
        self.events_paused = paused
        if paused and self._android_recovery == 'baseline':
            self._android_recovery = None
        self._pause_revision = revision
        if hasattr(self.collector, 'event_identity_only'):
            self.collector.event_identity_only = False if paused else self._event_identity_only
        if changed and self.runtime is not None:
            reason = 'event_capture_paused' if paused else 'event_capture_resumed'
            boundary = self.runtime.begin_capture_segment(reason)
            self.capture = LiveEventCapture(self.collector, None if paused else self.observer, audit=self.audit)
            self._observer_generation = None
            self.audit('event_capture_segment', dict(boundary, revision=revision))
            self._drain_archives()
        if generation is not None:
            self._event_capture_generation = generation
        self._pending_event_control = None
        self._pause_tail = None
        self.event_status = 'paused' if paused else 'ready'
        self.event_error = '事件采集已暂停，累计快照继续' if paused else None
        self.collector.event_capability = dict(status=self.event_status, error=self.event_error)
        return reply

    def locate(self, *, force=False, wait_seconds=0, cancelled=None):
        """Compatibility readiness gate; BattleFeed alone binds battle roots.

        `force` no longer drives a second battle locator. Each read acquires
        guarded lifecycle evidence, including when no battle is active yet.
        """
        self.wait_for_game_init(wait_seconds=wait_seconds, cancelled=cancelled)

    @timing_batch
    def read(self):
        self._require_live_target()
        try:
            self._recover_android_observer()
            if not self._finish_when_game_ready() and self.capture is None:
                self._locate_pending_lifecycle()
                self._start_capture()
        except ProcessChanged:
            if self.runtime is not None and self.capture is not None:
                self.runtime.process_changed()
                self._drain_archives()
            raise
        if self.capture is None:
            raise RuntimeError('collection session is not connected')
        if self.event_status == WAITING_OBSERVER:
            raise CaptureRetry(self.event_error)
        return self._read_lifecycle()

    def preserve_host_stream_gap(self, error):
        """Retain ownership, never admit the rejected event or acknowledge it.

        Only an intact, process-bound native transport proves that reconnecting
        would destroy a still-owned one-shot source. Unknown health fails closed.
        """
        from event_probe import StreamGap
        from native_pc.native_hook_source import NativeHookEventProbe
        observer = self.observer
        if (not isinstance(error, StreamGap) or self.closed or not self._is_native_pc()
                or not isinstance(observer, NativeHookEventProbe)
                or observer.collector is not self.collector
                or observer.status != ObserverStatus.READY
                or observer.can_restart_in_process is not False):
            return False
        return observer.has_live_owned_transport()

    def _recover_pc_publication(self):
        """Retire a proven failed producer once. Never resume its old cursor."""
        old = self._snapshot_fallback_observer
        if (old is None or self.observer is not old or self.events_paused
                or not self._observer_requested() or old.interceptor != 'frida'
                or old._owned_process_instance in self.runtime.pc_publication_restarts
                or not self._enter_native_snapshot_fallback() or not old.can_replace_failed_publication()):
            return
        instance = old._owned_process_instance
        self.runtime.pc_publication_restarts.add(instance)
        released = self._retire_observer()
        if not released or not old.frida_retirement_confirmed or not old.owns_live_process():
            self._audit_diagnostic('observer_recovery_failed', dict(code='retirement_unconfirmed'))
            return
        if not self._attach_observer(replace_pc=old):
            self.event_status = 'failed'
            self.event_error = self.event_error or '事件源重连失败，累计快照继续'
            self.collector.event_capability = dict(status='failed', error=self.event_error)
            self._audit_diagnostic('observer_recovery_failed', dict(code='reattach_failed'))
            return
        self._snapshot_fallback_observer = self._observer_generation = None
        self.collector.event_identity_only = self._event_identity_only
        self.collector.event_capability = dict(status='ready', error=None)
        sessions = self.runtime.sessions
        if sessions.latest_sample is not None and sessions.state in ('playing', 'frozen'):
            boundary = self.runtime.begin_observer_recovery_segment(native_pc=True)
            self.audit('event_capture_segment', boundary)
            self._drain_archives()
        self.capture = LiveEventCapture(self.collector, self.observer, audit=self.audit)

    def _enter_native_snapshot_fallback(self):
        """Retire failed event coverage, preserving the independent read owner.

        A failed ArkPie source cannot restart within this game process. Its
        queued tail remains unacknowledged and its resources remain ours until
        close; only separately guarded native counters may continue.
        """
        from connection import DetectionStatus, VersionStatus
        from native_pc.native_hook_source import NativeHookEventProbe
        observer = self.observer
        if observer is None and self._snapshot_fallback_observer is not None:
            # A failed retirement/reattach must not trigger automatic battle
            # retries. The independent counter reader remains available.
            return True
        diagnostics = getattr(self.collector, 'diagnostics', None)
        if (self.closed or not isinstance(self.collector, NativePcCollector)
                or not isinstance(observer, NativeHookEventProbe)
                or observer.collector is not self.collector
                or observer.status != ObserverStatus.FAILED
                or not observer.has_owned_transport_failure()
                or diagnostics.status != DetectionStatus.READY_UNIQUE
                or diagnostics.version_status != VersionStatus.COMPATIBLE
                or diagnostics.connection_ok is not True
                or not observer.owns_live_process()):
            return False
        if self._snapshot_fallback_observer is observer:
            return True
        self.runtime.observer_retired(observer)
        self.runtime.disconnected('event_source_failed')
        self.collector.event_identity_only = False
        self.event_status = 'failed'
        self.event_error = '原生事件采集已中断；累计快照继续，恢复事件需正常重启游戏。'
        self.collector.event_capability = dict(status=self.event_status, error=self.event_error)
        self._pending_event_control = self._pause_tail = None
        self._snapshot_fallback_observer = observer
        self._audit_diagnostic('observer_snapshot_fallback', dict(code='native_event_source_failed',
            event_status='failed', pid=observer._owned_process_instance[0],
            process_created_filetime=observer._owned_process_instance[1]))
        return True

    def _read_lifecycle(self):
        from snapshot_adapter import FrameMismatch
        from roster import RosterUnavailable
        from native_pc.native_hook_source import NativeHookEventProbe
        if isinstance(self.observer, NativeHookEventProbe):
            self.observer.raise_uncontained_request_failure()
        if self._snapshot_fallback_observer is not None:
            self._recover_pc_publication()
        snapshot_fallback = self._enter_native_snapshot_fallback()
        try:
            observer = self.observer
            if (not snapshot_fallback and isinstance(observer, NativePublication)
                    and getattr(observer, 'queue_recovery_generation', None) is not None):
                previous_cursor = probe_cursor_lifetime(observer)
                receipt = observer.recover_event_queue()
                if not native_queue_reset_receipt(receipt):
                    raise RuntimeError('原生事件队列恢复回执无效')
                boundary = self.runtime.begin_queue_recovery_segment(observer, previous_cursor, receipt)
                self._pending_event_control = self._pause_tail = None
                self._observer_generation = None
                self.capture = LiveEventCapture(self.collector, None if self.events_paused else observer,
                                                audit=self.audit)
                self.audit('event_capture_segment', dict(boundary, queue_reset=receipt))
                self._drain_archives()
                raise CaptureRetry('事件队列已恢复，等待新的有效采样')
            if self._cancel_stale_pause_tail():
                raise CaptureRetry('旧来源的暂停尾部已取消，等待当前来源采样')
            if self._pause_tail is not None and not snapshot_fallback:
                observation = self.runtime.poll_control_tail(self.collector, self.observer, *self._pause_tail)
            else:
                without_events = self.events_paused or snapshot_fallback
                observation = self.runtime.poll(self.collector, None if without_events else self.observer,
                    prepare_observer=None if without_events else self._prepare_battle_observer)
        except UnsupportedVersion:
            raise
        except (CaptureRetry, ObserverReadRetry, FrameMismatch, RosterUnavailable, SampleUnavailable) as exc:
            if not isinstance(exc, BattleChanged):
                self._enter_native_snapshot_fallback()
            if isinstance(exc, (CaptureRetry, BattleChanged)):
                raise
            raise CaptureRetry(str(exc)) from exc
        except Exception as exc:
            if (isinstance(self.observer, NativeHookEventProbe)
                    and self.observer.is_owned_transport_failure(exc)
                    and self._enter_native_snapshot_fallback()):
                raise CaptureRetry('事件源失效，切换独立累计采样') from exc
            raise
        finally:
            if isinstance(self.observer, NativeHookEventProbe):
                self.observer.raise_uncontained_request_failure()
            self._drain_archives()
        if not snapshot_fallback and self._enter_native_snapshot_fallback():
            # Never relabel the last event projection as a fresh counter read.
            raise CaptureRetry('事件源失效，切换独立累计采样')
        if self.runtime.sessions.capture is not None:
            self.capture = self.runtime.sessions.capture
        if self._android_recovery == 'baseline' and observation.kind in ('waiting', 'end'):
            self._android_recovery = None
        if (observation.kind not in ('sample', 'terminal') or observation.sample is None
                or observation.generation != self.runtime.sessions.generation):
            raise CaptureRetry(f'lifecycle: {observation.kind}/{observation.reason}')
        sample = self.runtime.display_sample()
        if sample is None:
            raise CaptureRetry('waiting for a reliable battle baseline')
        if self._android_detached():
            # A disconnect between the two marks must not produce a fresh
            # event publication. Recover on the next acquisition turn.
            raise CaptureRetry('事件会话已断开，正在恢复')
        if self.events_paused and not snapshot_fallback:
            sample.update(event_status='paused', event_error='事件采集已暂停，累计快照继续')
        status = sample['event_status']
        if status == 'unavailable' or self.event_status == WAITING_GAME_INIT:
            sample.update(event_status=self.event_status, event_error=self.event_error)
        else:
            self.event_status, self.event_error = status, sample['event_error']
        if snapshot_fallback:
            sample['event_recovery'] = 'restart_game'
        if self._android_recovery == 'baseline':
            if status == 'gap' and not self._android_detached():
                self._android_recovery = None
                self._audit_diagnostic('observer_recovery_failed', {
                    'iteration': self._recovery_iteration, 'code': 'invalid_baseline'})
                raise RuntimeError(sample.get('event_error') or '新观察器的首个事件水位无效')
            if status != 'recording' or sample.get('event_watermark') is None:
                raise CaptureRetry('等待新观察器的首个可靠事件水位')
            self._android_recovery = None
            self._audit_diagnostic('observer_recovered', {
                'iteration': self._recovery_iteration, 'frame': sample['frame'],
                'sequence': sample['event_watermark']['sequence'],
            })
        self._attach_enemy_guarded(sample)
        self.audit('published', sample)
        return sample

    @timed('enemy_projection')
    def _attach_enemy_guarded(self, sample):
        """An optional view cannot revoke an already admitted core sample."""
        session = sample.get('session')
        if session != self._enemy_session:
            self._enemy_projection_retry_at = 0.
        now = time.monotonic()
        if now < self._enemy_projection_retry_at:
            sample['enemy'] = self._enemy_payload
            return
        self._enemy_projection_retry_at = 0.
        try:
            self._attach_enemy(sample)
        except Exception as exc:
            if not can_contain_feature_failure(exc):
                raise
            self._enemy_session = session
            self._enemy_projection_retry_at = now + 1.
            self._enemy_payload = {
                'status': 'unavailable', 'error': '可选敌人投影暂不可用',
                'ready': False, 'rows': [], 'totals': {}, 'series': []}
            sample['enemy'] = self._enemy_payload

    def _attach_enemy(self, sample):
        """Project enemy lifecycle and HP damage at the same committed watermark."""
        events_only = sample.get('native_counter_scope') == 'events_only'
        event_scope = sample.get('enemy_world_scope') or {}
        context_phase = (sample.get('autochess_context') or {}).get('phase')
        defense = events_only and event_scope.get('phase', context_phase) == 4
        session = sample.get('session')
        if session is not None and session != self._enemy_session:
            self._enemy_session = session
            self._enemy_last_poll = float('-inf')
            self._enemy_payload = None
            self._enemy_event_data = {}
            telemetry = getattr(self.collector, 'enemy_telemetry', None)
            if telemetry is not None:
                telemetry.reset()
        stats = sample.get('statistics') or {}
        rows = stats.get('rows') or {}
        known_rows = [value for value in rows.values()
                      if isinstance(value, dict)
                      and isinstance(value.get('damage'), (int, float))]
        effective = [value.get('effective_damage') for value in known_rows]
        if events_only or sample.get('native_counter_scope') == NATIVE_AUTOCHESS_CHARACTER_COUNTERS:
            # Neither the event-only baseline nor unscoped character counters
            # establish a native team-damage amount.
            our_damage = None
        elif not known_rows:
            our_damage = 0.0
        elif all(isinstance(value, (int, float)) and not isinstance(value, bool)
                 for value in effective):
            our_damage = sum(effective)
        else:
            our_damage = None
        read = getattr(self.collector, 'read_enemies', None)
        if read is None:
            sample['enemy'] = self._enemy_payload or {
                'status': 'unavailable', 'error': '敌人遥测未接入', 'ready': False,
                'rows': [], 'totals': {}, 'series': []}
            return
        now = time.monotonic()
        poll_due = now - self._enemy_last_poll >= 1.0
        frame_bound = getattr(self.collector, 'enemy_frame_bound', False)
        event_data = {key: stats[key] for key in ('enemy_entry', 'enemy_phases', 'enemy_state', 'enemy_damage')
                      if key in stats}
        if defense:
            event_data['enemy_damage'] = _local_defense_enemy_damage(sample, event_scope)
        state = event_data.get('enemy_state')
        if (frame_bound or poll_due or (state is not None and state['complete'])
                or event_data != self._enemy_event_data):
            if poll_due:
                self._enemy_last_poll = now
            try:
                context = {'frame': sample.get('frame')} if frame_bound or state is not None else {}
                if events_only and frame_bound:
                    # A terminal END context may already be outside the combat
                    # scope. Use the committed world prefix's own identity.
                    context.update(allow_partial=True, event_scope=event_scope)
                self._enemy_payload = read(game_time=sample.get('game_time'), our_damage=our_damage,
                                            **event_data, **context)
                self._enemy_event_data = event_data
            except Exception as exc:
                if not can_contain_feature_failure(exc):
                    raise
                self._enemy_projection_retry_at = now + 1.
                self._enemy_payload = {
                    'status': 'unavailable', 'error': f'敌人遥测失败：{exc}',
                    'ready': False, 'rows': [], 'totals': {}, 'series': []}
        enemy = self._enemy_payload or {
            'status': 'starting', 'error': None, 'ready': False,
            'rows': [], 'totals': {}, 'series': []}
        if defense:
            sample['enemy'] = defense_enemy_projection(enemy)
            return
        other_counters = (stats.get('non_team_output') or {}).values()
        other_damage = sum(amount for amount in (row.get('damage') for row in other_counters)
                           if type(amount) in (int, float) and math.isfinite(amount) and amount > 0)
        sample['enemy'] = dict(enemy, non_team_native_damage=other_damage) if other_damage else enemy

    def _notify_saved_history(self, callback, *args):
        # The durable write has finished. A display notice cannot invalidate it
        # or cause the archive to be saved/reduced a second time.
        try:
            callback(*args)
        except Exception as exc:
            if not can_contain_feature_failure(exc):
                raise
            if self.history_error is None:
                self.history_error = HISTORY_NOTICE_FAILED
            self.audit('history_notice_error', dict(code='saved_notice_failed'))

    def _drain_archives(self):
        pending = getattr(self.runtime, 'pending_terminal_archive', None)
        archives = (self.runtime.sessions.pop_archives(pending_terminal=pending)
                    if pending is not None else self.runtime.sessions.pop_archives())
        if self.history is not None:
            # Claim the entire batch before diagnostic I/O can interrupt handoff.
            self._pending_history.extend(archives)
        for archive in archives:
            self.audit('archive_ready', archive)
        if self.history is None:
            return
        self.history_error = None
        # Attempt each handoff once per drain. A bad record must not starve
        # other battles or be retried indefinitely in this same read.
        for _ in range(len(self._pending_history)):
            archive = self._pending_history.popleft()
            try:
                result = self.history.save(BattleRecord.from_archive(archive))
            except HistoryError as exc:
                # Keep failures across reads, closes and transport replacement.
                self._pending_history.append(archive)
                if self.history_error is None or self.history_error == HISTORY_NOTICE_FAILED:
                    self.history_error = str(exc)
                self.audit('history_error', dict(battle_id=archive['battle_id'], error=str(exc)))
            else:
                # Announce before diagnostic I/O so a journal failure cannot hide
                # a record that is already durable on disk.
                if result.written:
                    if self.on_history_result is not None:
                        self._notify_saved_history(self.on_history_result, result)
                    if self.on_history is not None:
                        self._notify_saved_history(self.on_history)
                self.audit('history_saved', dict(battle_id=archive['battle_id'], written=result.written,
                           diagnostics=[asdict(d) for d in result.diagnostics]))

    def close(self):
        if self.closed:
            return
        errors = []
        if not self._resources_closed:
            try:
                if self.runtime is not None:
                    self._drain_archives()
                    if self.capture is not None:
                        self.runtime.disconnected('capture_stopped')
                        self._drain_archives()
                        self.audit('lifecycle_summary', self.runtime.sessions.live())
                if self.capture is not None:
                    self.capture.close()
                    self.audit('coverage_closed', self.capture.adapter.result())
            except BaseException as exc:
                errors.append(('capture', exc))
            retain_collector = False
            for observer in tuple(self._pending_observers) + ((self.observer,)
                                                            if self.observer is not None else ()):
                try:
                    observer.stop()
                except BaseException as exc:
                    errors.append(('observer', exc))
                    # A retry needs the original process handle to authenticate
                    # the stop endpoint or prove exit, including during startup.
                    if isinstance(self.collector, NativePcCollector):
                        from native_pc.native_hook_source import NativeHookEventProbe
                        if (isinstance(observer, NativeHookEventProbe) and observer.collector is self.collector
                                and not observer.hook_disable_confirmed
                                and (observer._transport_endpoint or observer._startup_cleanup_endpoint)):
                            retain_collector = True
                else:
                    if observer in self._pending_observers:
                        self._pending_observers.remove(observer)
            if not any(resource == 'observer' for resource, _ in errors):
                self._release_observer_lease()
            if not retain_collector:
                try:
                    self.collector.close()
                except BaseException as exc:
                    errors.append(('collector', exc))
            for resource, exc in errors:
                self.cleanup_errors.setdefault(resource, []).append(str(exc))
            self._resources_closed = not errors

        self.event_status = 'stopped'
        try:
            self.audit('stopped', {'cleanup_errors': self.cleanup_errors} if self.cleanup_errors else {})
        except BaseException as exc:
            self.cleanup_errors.setdefault('audit', []).append(str(exc))
            self.closed = False
            raise
        self.closed = self._resources_closed and not self.cleanup_errors
        if errors:
            raise errors[0][1]


def shutdown_report(session):
    """Report what a finished session actually released, from operation outcomes.

    A stale or foreign ``closed`` flag never substitutes for the recorded
    cleanup results: the receipt is built from ``cleanup_errors`` and the
    remaining observer/forward handles.
    """
    cleanup_errors = getattr(session, 'cleanup_errors', {}) if session is not None else {}
    issues = []
    session_closed = ((session is None or bool(getattr(session, 'closed', False)))
                      and not cleanup_errors)
    if not session_closed:
        issues.append('采集会话未关闭')
    observer_released = not cleanup_errors.get('observer')
    if session is not None:
        if getattr(session, '_pending_observers', []):
            observer_released = False
        observer = getattr(session, 'observer', None)
        if observer is not None:
            observer_released = (observer_released and
                                 not getattr(observer, 'cleanup_errors', {}) and
                                 getattr(observer, 'script', None) is None and
                                 getattr(observer, 'session', None) is None)
    if not observer_released:
        issues.append('事件观察器释放未确认')
    for resource, errors in cleanup_errors.items():
        issues.extend(f'{resource} 清理失败：{error}' for error in errors)
    forwards_released = True
    collector = getattr(session, 'collector', None) if session is not None else None
    registry = getattr(collector, 'forward_registry', None)
    owned = getattr(registry, 'owned', {}) if registry is not None else {}
    if owned:
        forwards_released = False
        issues.append(f'仍有 {len(owned)} 个 ADB 转发未释放')
    return dict(ok=not issues, session_closed=session_closed,
                observer_released=observer_released,
                forwards_released=forwards_released, issues=issues)
