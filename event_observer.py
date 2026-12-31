"""MuMu Frida transport and the Windows Frida native listener owner."""
from copy import deepcopy
from event_probe import ObserverStatus, ReceiptAckOwner
from dataclasses import dataclass
import json
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace

from connection import DEFAULT_EVENT_QUEUE_MEMORY_MIB, VersionStatus, event_queue_memory_mib
from event_probe import (MUMU_C8_CONTRACT, NativePcBinding, ObserverReadRetry, StreamGap,
                         ready_probe_modes, reset_probe_cursor, require_ledger_reply, native_queue_reset_receipt)
from native_publication import NativePublication, NativeRequestRejected
from mumu.binding import AndroidBinding
from mumu.cloak import ProcessCloak
from mumu import capture as arm64


def _while_live(operation, released):
    if released():
        return
    try:
        operation()
    except Exception as exc:
        if not released():
            raise
        from frida import InvalidOperationError
        if not isinstance(exc, InvalidOperationError):
            raise


def _android_session_closed(observer):
    session = observer.session
    return (getattr(observer, 'contract', None) is MUMU_C8_CONTRACT
            and session is not None and session.is_detached is True)


@dataclass(frozen=True)
class _FridaAcceptedAck:
    observer: object
    script: object
    session: object
    lifetime: object
    process_identity: tuple
    sequence: int
    terminal_key: str | None = None


class FridaEventObserver(NativePublication, ReceiptAckOwner):
    require_publication = True
    _sampling_supported = _sampling_scheduler_supported = True
    contract = MUMU_C8_CONTRACT
    provides_autochess_context = True
    # Frida decodes a fresh event list for every reply. The observer retains no
    # reference to those records after delivering the batch to the collector.
    transfers_event_records = True

    def __init__(self, collector, remote):
        self.collector = collector
        self.remote = remote
        self.status = ObserverStatus.STOPPED
        self.error = None
        self.session = None
        self.script = None
        self.cloak = None
        self.ready = Event()
        self.probe_modes = {}
        self.capture_paused = False
        self._capture_control_revision = self._capture_control_generation = 0
        self._probe_source_manifest = {}
        self.cleanup_errors = {}
        self._request_lock = Lock()
        self._request_id = 0
        self._pending_request = None
        self._reconnect_session = None
        self.detach_reason = None
        self.mumu_attach_step = None
        self.binding = AndroidBinding(collector)
        self._session_lifetime = None
        self._staged = self._configuration = self._hello = None
        self.configured_event_queue_memory_mib = DEFAULT_EVENT_QUEUE_MEMORY_MIB
        self.effective_event_queue_memory_mib = None
        self._reset_native_session()
        self._accepted_ack_receipt = None
        self._verified_terminal_read = None
        reset_probe_cursor(self)
        self._autochess_enabled = None

    def set_autochess_setting(self, enabled):
        """Read the worker's latest preference at existing observation boundaries."""
        self._autochess_enabled = enabled

    def _reset_native_session(self):
        self._session_lifetime = object()
        self._startup_open = False
        self.startup_process_terminated = False
        self._hello = None
        self._native_queue_generation = None
        self._native_queue_floor = 0
        self.queue_recovery_generation = self._queue_reset_resume_floor = None
        self._accepted_ack_receipt = self._verified_terminal_read = None
        self._reset_publication()
        self.binding.reset()

    def set_event_queue_memory_mib(self, value):
        if self.status != ObserverStatus.STOPPED:
            raise RuntimeError('事件队列预算只能在启动前设置')
        self.configured_event_queue_memory_mib = event_queue_memory_mib(value)

    request_timeout = 5.0
    terminal_mark_timeout = 0.5

    def _attach_session(self, frida):
        device = frida.get_device_manager().add_remote_device(self.remote)
        try:
            return device.attach(self.collector.core.mc.pid, realm='emulated')
        except frida.NotSupportedError as exc:
            if str(exc).strip().casefold() != 'process is not using emulation':
                raise
            raise RuntimeError(
                'Frida 服务无法加载 ARM64 事件探针（process is not using emulation）。'
                '请重启设备端 Frida 服务后重连观察者。'
            ) from exc

    def _probe_source(self):
        worker = arm64.material()
        options = self._mark_options()
        self._configuration = arm64.configuration(
            self.collector, worker, self.configured_event_queue_memory_mib, options)
        self._configured_options = tuple(sorted(options.items()))
        self._probe_source_manifest = dict(worker.writer,
            android_battle_layout=self._configuration['layout'], native_sha256=worker.sha256,
            bridge_sha256=worker.bridge_sha256)
        self.collector._check_process_identity()
        self.binding.begin_session()
        self._staged = arm64.StagedWorker(self.collector.core.mc)
        self._staged.push(worker)
        return worker.source(self._staged.path, self._configuration)

    def _admit_worker(self):
        hello = self._hello
        required = ('native_android_worker_version', 'native_mark_scheduler_version', 'native_sampling_version',
                    'mode_control_version', 'native_capture_pause_version', 'capture_pause_version',
                    'terminal_read_version', 'event_queue_memory_version', 'queue_epoch')
        if (type(hello) is not dict or hello.get('ready') is not True or hello.get('error')
                or hello.get('interceptor') != 'frida' or hello.get('arch') != 'arm64'
                or any(type(hello.get(key)) is not int or hello[key] != 1 for key in required)
                or type(hello.get('native_process_pid')) is not int
                or hello['native_process_pid'] != self._configuration['pid']
                or hello.get('native_writer_sha256') != self._configuration['writer']
                or type(hello.get('effective_event_queue_memory_mib')) is not int
                or hello['effective_event_queue_memory_mib'] != self.configured_event_queue_memory_mib):
            raise RuntimeError('MuMu 原生组件未确认当前进程、版本或完整采集能力')
        self._native_queue_generation = hello['queue_epoch']
        self.effective_event_queue_memory_mib = hello['effective_event_queue_memory_mib']
        self.probe_modes = ready_probe_modes(hello)
        self.probe_modes.update({key: hello[key] for key in required})
        self.probe_modes['probe_source'] = dict(self._probe_source_manifest)

    def _wake_request(self):
        with self._request_lock:
            if self._pending_request is not None:
                self._pending_request.done.set()

    def _message(self, message, _data):
        payload = message.get('payload')
        if message.get('type') == 'error':
            self._reconnect_session = None
            self.error = message.get('description', 'observer script error')
            self.status = ObserverStatus.FAILED
            self.ready.set()
            self._wake_request()
        elif isinstance(payload, dict) and payload.get('kind') == 'arkdps-event-response':
            with self._request_lock:
                pending = self._pending_request
                if (pending is not None and not pending.done.is_set()
                        and type(payload.get('id')) is int and pending.id == payload['id']):
                    pending.response = payload.get('result')
                    pending.done.set()
        elif isinstance(payload, dict) and payload.get('ready'):
            if self.status == ObserverStatus.ATTACHING and not self.ready.is_set():
                self.probe_modes.update(ready_probe_modes(payload))
                self._hello = payload
                self.ready.set()

    def _detached(self, reason, crash=None, *_args, lifetime=None):
        with self._request_lock:
            # A delayed notification must still own this attempt after taking
            # the lock, not just when it entered the callback.
            if (self.status == ObserverStatus.STOPPED
                    or lifetime is not None and lifetime is not self._session_lifetime):
                return
            # ready is also a wakeup for errors. Only admission under this same
            # lock ends startup. Remember an explicit death across handle release.
            if self._startup_open and reason == 'process-terminated':
                self.startup_process_terminated = True
            # An explicit session.detach() by another owner also reports
            # application-requested. Our own stop marks STOPPED before RPC.
            if (self.contract is MUMU_C8_CONTRACT and self.status == ObserverStatus.READY
                    and crash is None and self._ack_error is None
                    and reason in ('application-requested', 'connection-terminated', 'device-lost')):
                self._reconnect_session = self.session
                self.detach_reason = reason
            else:
                self._reconnect_session = None
            self.target_detached = reason != 'application-requested'
            self.error = f'observer detached: {reason}'
            self.status = ObserverStatus.FAILED
            self.ready.set()
            if self._pending_request is not None:
                self._pending_request.done.set()

    def should_reconnect_android(self):
        """Only a lost, previously ready transport. Admission rechecks the game and service."""
        return (self.status == ObserverStatus.FAILED and self._reconnect_session is self.session
                and self._reconnect_session is not None and _android_session_closed(self))

    def _session_callback(self, callback):
        lifetime = self._session_lifetime

        def current(value, detail=None):
            if self._session_lifetime is lifetime and self.status != ObserverStatus.STOPPED:
                callback(value, detail)

        return current

    def start(self):
        if (self.status != ObserverStatus.STOPPED or self.session is not None or self.script is not None
                or getattr(self, 'cloak', None) is not None or self._staged is not None):
            raise RuntimeError('observer is already started')
        from native_pc.internal_entry import require_pc_ledger
        require_pc_ledger(Path(__file__).resolve().parent)
        self.mumu_attach_step = None
        diagnostics = self.collector.diagnostics
        if not diagnostics.connection_ok or diagnostics.version_status != VersionStatus.COMPATIBLE:
            self.status = ObserverStatus.INCOMPATIBLE
            raise RuntimeError('a build-checked collector connection is required')
        reset_probe_cursor(self)
        with self._request_lock:
            self._reset_native_session()
            lifetime = self._session_lifetime
            self.status = ObserverStatus.ATTACHING
            self._startup_open = True
            self._reconnect_session = None
            self.target_detached = False
            self.error = None
            self.ready.clear()
        self.probe_modes = {}
        self.capture_paused = False
        self._capture_control_revision = self._capture_control_generation = 0
        self._probe_source_manifest = {}
        try:
            import frida
            if frida.__version__ != '17.26.1':
                raise RuntimeError('Frida 17.26.1 is required')
            self.mumu_attach_step = 'prepare_script'
            source = self._probe_source()
            self._probe_source_manifest['submitted_sha256'] = sha256(source.encode('utf-8')).hexdigest()
            self.probe_modes['probe_source'] = dict(self._probe_source_manifest)
            self.mumu_attach_step = 'session'
            self.session = self._attach_session(frida)
            self.session.on('detached', lambda reason, crash=None:
                            self._detached(reason, crash, lifetime=lifetime))
            # The session's own hygiene script is loaded before the worker so the
            # agent's threads are hidden from the target's /proc/self/task scans
            # from the first moment the session exists.
            self.mumu_attach_step = 'create_script'
            self.cloak = ProcessCloak(self.session)
            self.cloak.create()
            self.mumu_attach_step = 'load_script'
            self.cloak.load()
            self.mumu_attach_step = 'create_script'
            self.script = self.session.create_script(source)
            self.script.on('message', self._session_callback(self._message))
            self.mumu_attach_step = 'load_script'
            self.script.load()
            self.mumu_attach_step = 'wait_ready'
            notified = self.ready.wait(65)
            if not notified or self.error:
                raise RuntimeError(self.error or 'observer did not become ready')
            self._admit_worker()
            if getattr(self, 'cloak', None) is not None and self.cloak.state is not None:
                self.probe_modes['cloak'] = dict(self.cloak.state)
            self._release_staged_worker()
            self.collector._check_process_identity()
            self.binding.identity()
            with self._request_lock:
                if self.error or self.status != ObserverStatus.ATTACHING or _android_session_closed(self):
                    raise RuntimeError(self.error or 'observer did not become ready')
                self._startup_open = False
                self.status = ObserverStatus.READY
                self.mumu_attach_step = 'ready'
        except Exception as exc:
            with self._request_lock:
                self._startup_open = False
            self.error = str(exc)
            try:
                self._release()
            finally:
                self.status = ObserverStatus.FAILED
            raise

    def _raw_request(self, operation, *, timeout=None, **arguments):
        if self.queue_recovery_generation is not None and operation != 'queue_reset':
            raise ObserverReadRetry('MuMu 原生事件队列等待恢复')
        result = self._post_request(operation, timeout=timeout, **arguments)
        if 'native_request_error' in result:
            raise NativeRequestRejected.from_result(result)
        epoch = result.pop('queue_epoch', None)
        expected = self._native_queue_generation
        if operation == 'queue_reset' and native_queue_reset_receipt(result.get('native_queue_reset')):
            expected += 1
        if type(epoch) is not int or epoch != expected:
            raise StreamGap('MuMu 回复不属于当前事件队列世代')
        if result.get('retry') is True and result.get('mark_retry_reason') == 'native_queue_recovery_required':
            generation = result.get('native_queue_generation')
            if type(generation) is not int or generation != expected:
                raise StreamGap('MuMu 原生队列恢复缺少世代身份')
            self.queue_recovery_generation = generation
            raise ObserverReadRetry('MuMu 原生事件队列等待恢复')
        return require_ledger_reply(operation, result, 'MuMu')

    def recover_event_queue(self):
        generation = self.queue_recovery_generation
        if generation is None:
            return None
        receipt = self._reset_queue(generation)
        self._accepted_ack_receipt = self._verified_terminal_read = None
        return receipt

    def _post_request(self, operation, *, timeout=None, **arguments):
        script = self.script
        if self.status != ObserverStatus.READY or script is None:
            if self.should_reconnect_android():
                raise ObserverReadRetry('observer detached before request')
            raise RuntimeError(self.error or f'observer is {self.status.value}')
        if _android_session_closed(self):
            raise ObserverReadRetry('waiting for observer detach notification')
        # Frida's synchronous export wrapper has no response deadline. A
        # request ID lets a late answer expire without changing the cursor.
        with self._request_lock:
            if self._pending_request is not None:
                raise RuntimeError('observer request is already in flight')
            self._request_id += 1
            pending = SimpleNamespace(id=self._request_id, done=Event(), response=None)
            self._pending_request = pending
        try:
            try:
                script.post(dict(type='arkdps-event-request', id=pending.id,
                                 operation=operation, **arguments))
            except Exception as exc:
                if self.should_reconnect_android() or (
                        self.status == ObserverStatus.READY and _android_session_closed(self)):
                    # The callback may lag the local transport state. An ACK
                    # interrupted here is unknown, not a protocol rejection.
                    raise ObserverReadRetry('observer detached during request') from exc
                if self.status != ObserverStatus.READY or script.is_destroyed:
                    raise RuntimeError(self.error or str(exc)) from exc
                raise ObserverReadRetry(f'observer {operation} request failed: {exc}') from exc
            received = pending.done.wait(self.request_timeout if timeout is None else timeout)
            if _android_session_closed(self):
                raise ObserverReadRetry('observer detached during request')
            if self.status != ObserverStatus.READY or script is not self.script or script.is_destroyed:
                raise RuntimeError(self.error or 'observer no longer available')
            if not received:
                raise ObserverReadRetry(f'observer {operation} response timed out')
            if not isinstance(pending.response, dict):
                raise RuntimeError(f'invalid observer {operation} response')
            return pending.response
        finally:
            with self._request_lock:
                self._pending_request = None

    def mark_with_presence(self):
        return self._open_mark(with_presence=True)

    def confirm_mark_with_presence(self, opening):
        return self._confirm_mark(opening, with_presence=True)

    def read_event_window(self, after, through):
        # The diagnostic window may start later than the undelivered prefix.
        # Fetch it contiguously. The window reader checks and selects its own range.
        first = max(self._native_queue_floor, self._committed_sequence)
        if type(after) is not int or after < first:
            raise StreamGap('MuMu 事件窗口早于当前可读前缀')
        return self._read_range(first, through)

    def read_terminal_tail(self, after, *, deadline=None):
        self._verified_terminal_read = None
        state = self._accepted_ack_state()
        result = super().read_terminal_tail(after, deadline=deadline)
        if state is not None and state == self._accepted_ack_state():
            self._verified_terminal_read = result['sequence'], deepcopy(result['terminal_boundary']), state
        return result

    def _accepted_ack_state(self):
        """Actual attached source identity, with no event or sampling reads."""
        script, session = self.script, self.session
        if (self.status != ObserverStatus.READY or script is None or session is None
                or self._pending_request is not None or self._ack_error is not None):
            return None
        try:
            if script.is_destroyed is not False or session.is_detached is not False:
                return None
            if self.contract is MUMU_C8_CONTRACT:
                birth, build = self.binding.identity()
                identity = ('mumu', *birth, build)
            else:
                process = self.collector.process
                instance = getattr(process, 'process_instance', None)
                if (type(instance) not in (tuple, list) or len(instance) != 2
                        or any(type(value) is not int or value <= 0 for value in instance)
                        or getattr(process, 'pid', None) != instance[0]
                        or process.process_alive() is not True):
                    return None
                identity = ('native_pc', *instance)
        except Exception:
            return None
        return script, session, self._cursor_lifetime, identity

    def owns_android_target(self, adb, serial):
        """Check liveness without changing a queue cursor or sampling events."""
        if self.collector.adb_path != adb or self.collector.serial != serial:
            return False
        previous = self._accepted_ack_state()
        if previous is None:
            return False
        self.collector._check_process_identity()
        current = self._accepted_ack_state()
        return (current is not None and current[0] is previous[0] and current[1] is previous[1]
                and current[2] is previous[2] and current[3] == previous[3])

    def accepted_ack_receipt(self, sequence):
        """Issue one capability only for a committed-but-unconfirmed ACK.

        The shared script's EventStore sequence never resets within the same
        script/session lifetime. This grants no new read, baseline or ingestion.
        """
        if (type(sequence) is not int or not self._acknowledged_sequence < sequence <= self._committed_sequence):
            return None
        state = self._accepted_ack_state()
        if state is None:
            return None
        receipt = _FridaAcceptedAck(self, *state, sequence)
        self._accepted_ack_receipt = receipt
        return receipt

    def retry_accepted_ack(self, sequence, receipt):
        if (type(sequence) is not int or not isinstance(receipt, _FridaAcceptedAck)
                or receipt is not self._accepted_ack_receipt or receipt.observer is not self
                or receipt.sequence != sequence or sequence > self._committed_sequence
                or receipt.terminal_key is not None):
            return None
        state = self._accepted_ack_state()
        if (state is None or state[0] is not receipt.script or state[1] is not receipt.session
                or state[2] is not receipt.lifetime or state[3] != receipt.process_identity):
            return None
        return self.commit_events(sequence)

    @staticmethod
    def _terminal_ack_key(final_mark):
        if type(final_mark) is not dict:
            return None
        try:
            return json.dumps(final_mark, sort_keys=True, separators=(',', ':'), allow_nan=False)
        except (TypeError, ValueError):
            return None

    def accepted_terminal_ack_receipt(self, sequence, final_mark):
        """Authorize only a consumed final prefix from this source's real tail read."""
        verified = self._verified_terminal_read
        state = self._accepted_ack_state()
        if (type(sequence) is not int or verified is None or state is None
                or not self._acknowledged_sequence < sequence
                or sequence != self._committed_sequence
                or verified[0] != sequence or not NativePcBinding._same(verified[1], final_mark)
                or state[0] is not verified[2][0] or state[1] is not verified[2][1]
                or state[2] is not verified[2][2] or state[3] != verified[2][3]):
            return None
        key = self._terminal_ack_key(final_mark)
        if key is None:
            return None
        receipt = _FridaAcceptedAck(self, *state, sequence, terminal_key=key)
        self._accepted_ack_receipt = receipt
        return receipt

    def can_retry_accepted_terminal_ack(self, sequence, final_mark, receipt):
        if (type(sequence) is not int or not isinstance(receipt, _FridaAcceptedAck)
                or receipt is not self._accepted_ack_receipt or receipt.observer is not self
                or receipt.sequence != sequence or sequence != self._committed_sequence
                or receipt.terminal_key is None
                or receipt.terminal_key != self._terminal_ack_key(final_mark)):
            return False
        state = self._accepted_ack_state()
        if (state is None or state[0] is not receipt.script or state[1] is not receipt.session
                or state[2] is not receipt.lifetime or state[3] != receipt.process_identity):
            return False
        return True

    def retry_accepted_terminal_ack(self, sequence, final_mark, receipt):
        if not self.can_retry_accepted_terminal_ack(sequence, final_mark, receipt):
            return None
        return self.commit_events(sequence)

    def _release_staged_worker(self):
        if self._staged is not None:
            self._staged.release()
            self._staged = None

    def _release(self):
        self._reconnect_session = None
        self.detach_reason = None
        self._verified_terminal_read = None
        self._accepted_ack_receipt = None
        # Both releases must be attempted. Keep failed handles available for a
        # retry; clearing a Python reference is not evidence of remote release.
        errors = {}
        interrupted = None
        for name, method, released in (('script', 'unload', 'is_destroyed'),):
            resource = getattr(self, name)
            if resource is None:
                continue
            try:
                # Frida can report session loss before invalidating its local
                # script wrapper. There is no script RPC left on that session.
                _while_live(getattr(resource, method), lambda: getattr(resource, released)
                            or _android_session_closed(self))
            except BaseException as exc:
                errors[name] = str(exc)
                if not isinstance(exc, Exception):
                    interrupted = exc
            else:
                setattr(self, name, None)
        cloak = getattr(self, 'cloak', None)
        if cloak is not None:
            try:
                # An installed filter is eternalized so it outlives this session;
                # the resident agent's threads remain for the process lifetime. A
                # process already hidden by an earlier installer only needed this
                # session's no-op script, which is unloaded normally.
                operation = cloak.eternalize if cloak.keep() else cloak.unload
                _while_live(operation, lambda: cloak.destroyed or _android_session_closed(self))
            except BaseException as exc:
                errors['cloak'] = str(exc)
                if not isinstance(exc, Exception):
                    interrupted = exc
            else:
                self.cloak = None
        for name, method, released in (('session', 'detach', 'is_detached'),):
            resource = getattr(self, name)
            if resource is None:
                continue
            try:
                _while_live(getattr(resource, method), lambda: getattr(resource, released))
            except BaseException as exc:
                errors[name] = str(exc)
                if not isinstance(exc, Exception):
                    interrupted = exc
            else:
                setattr(self, name, None)
        try:
            if getattr(self, '_staged', None) is not None:
                self._release_staged_worker()
        except BaseException as exc:
            errors['staging'] = str(exc)
            if not isinstance(exc, Exception):
                interrupted = exc
        self.cleanup_errors = errors
        if interrupted is not None:
            raise interrupted
        if errors:
            raise RuntimeError('; '.join(f'{name}: {error}' for name, error in errors.items()))

    def stop(self):
        was_ready = self.status == ObserverStatus.READY
        self.status = ObserverStatus.STOPPED
        try:
            if self.script is not None and was_ready:
                def stop_worker():
                    result = self.script.exports_sync.stop()
                    if (type(result) is not dict or result.get('native_quiet') is not True
                            or type(result.get('active')) is not int or result['active'] != 0
                            or result.get('error') or type(result.get('queue_epoch')) is not int
                            or result['queue_epoch'] != self._native_queue_generation):
                        raise RuntimeError('MuMu 原生组件未确认停机')
                _while_live(stop_worker,
                            lambda: self.script.is_destroyed or _android_session_closed(self))
        finally:
            self._release()


from native_pc.native_hook_source import NativeHookEventProbe


class NativePcFridaObserver(NativeHookEventProbe):
    """Frida owns the listener session. All event traffic uses the PC pipe."""

    interceptor = 'frida'

    def __init__(self, collector, remote=None, *, root=None, runtime_dir=None, pipe_factory=None):
        if remote is not None:
            raise ValueError('PC Frida 使用本机进程，frida_remote 必须为 None')
        from native_pc.native_hook_source import PcLedgerPipe
        super().__init__(collector, root=root, runtime_dir=runtime_dir, pipe_factory=pipe_factory or PcLedgerPipe)
        self.script = self.session = None
        self.ready = Event()
        self.target_detached = False
        self._listener_owner = self._process_owner = None

    def _confirmed_owned_process_exit(self):
        # Use the collector's original Windows handle, never a new PID lookup.
        # A closed handle or a failed query is not evidence of process exit.
        if self._process_owner is None:
            return False
        process, handle = self._process_owner
        try:
            return (handle is not None and process.handle == handle
                    and process.process_instance == self._owned_process_instance
                    and process.process_alive() is False and process.handle == handle)
        except Exception:
            return False

    def _listener_gone(self):
        owner = self._listener_owner
        if owner is None or owner[0] is not self.script or owner[1] is not self.session:
            return False
        if self.script.is_destroyed is True or self.session.is_detached is True:
            return True
        # A fatal producer can retire before the live script is detached. Only
        # ask its pinned module after stop recovery failed. This is never a
        # quiet receipt and grants no right to read, advance or confirm a cursor.
        try:
            import frida
            from threading import Timer
            cancellation = frida.Cancellable()
            timer = Timer(self.reconnect_timeout, cancellation.cancel)
            timer.daemon = True
            timer.start()
            try:
                with cancellation:
                    return owner[0].exports_sync.retired() is True and owner is self._listener_owner
            finally:
                timer.cancel()
        except Exception:
            return False

    def _listener_live(self):
        owner = self._listener_owner
        return (owner is not None and owner[0] is self.script and owner[1] is self.session
                and self.script.is_destroyed is False and self.session.is_detached is False)

    def should_reconnect_android(self):
        return False

    def _message(self, message, data):
        payload = message.get('payload')
        if message.get('type') == 'error':
            self.error = message.get('description', 'Frida capture installation failed')
        elif self.status != ObserverStatus.ATTACHING:
            return  # Listener scripts have no authority over data or control replies.
        elif (isinstance(payload, dict) and type(payload.get('frida_capture')) is int
              and payload['frida_capture'] == 1 and payload.get('arch') == 'x64'
              and type(payload.get('pid')) is int and payload['pid'] == self._owned_process_instance[0]):
            self.ready.set()
            return
        else:
            self.error = 'PC Frida 探针必须运行在已验证的 Windows x64 进程'
        self.status = ObserverStatus.FAILED
        self.ready.set()

    def _detached(self, reason, *_args):
        if self.status != ObserverStatus.STOPPED:
            self.target_detached = reason != 'application-requested'
            self.error = f'observer detached: {reason}'
            self.status = ObserverStatus.FAILED
            self.ready.set()

    def _attach_session(self, frida):
        process = self.collector.process
        if not process.process_alive():
            raise RuntimeError('PC 游戏进程已退出，请重新连接')
        instance = process.process_instance
        if (not isinstance(instance, tuple) or len(instance) != 2
                or instance[0] != process.pid or type(instance[1]) is not int or instance[1] <= 0):
            raise RuntimeError('PC 缺少已验证的进程创建时间')
        try:
            return frida.get_local_device().attach(process.pid, realm='native')
        except frida.PermissionDeniedError as exc:
            raise RuntimeError('Windows 拒绝 Frida 访问PC 游戏进程，请以管理员权限启动 ArkDPS') from exc
        except frida.ProcessNotRespondingError as exc:
            raise RuntimeError('Frida 本机附加未完成，代理会话未建立；PC 事件探针尚未执行：' + str(exc)) from exc

    def _load_core(self, staged):
        import frida
        from native_pc.frida_capture import capture_script

        if frida.__version__ != '17.26.1':
            raise RuntimeError('Frida 17.26.1 is required')
        if not self.owns_live_process():
            raise RuntimeError('PC 缺少已验证的进程创建时间')
        process = self.collector.process
        self._process_owner = process, getattr(process, 'handle', None)
        self.session = self._attach_session(frida)
        self.session.on('detached', self._detached)
        if not self.owns_live_process() or not self.collector.process.observer_boot_ready():
            raise RuntimeError('游戏进程或 IL2CPP 初始化状态在加载前发生变化')
        self.script = self.session.create_script(capture_script(staged))
        self._listener_owner = self.script, self.session
        self.script.on('message', self._message)
        self.script.load()
        if not self.ready.wait(self.request_timeout) or self.status != ObserverStatus.ATTACHING:
            raise RuntimeError(self.error or 'Frida 采集入口启动超时')
        if not self.owns_live_process():
            raise RuntimeError('游戏进程在 Frida 初始化期间退出')

    def _release(self):
        try:
            super()._release()
        finally:
            self._listener_owner = self._process_owner = None
            # Never relinquish a failed cleanup handle. The caller retries
            # release of that exact script/session on its next close attempt.
            for name, method, flag in (('script', 'unload', 'is_destroyed'),
                                       ('session', 'detach', 'is_detached')):
                owner = getattr(self, name)
                if owner is None:
                    continue
                try:
                    _while_live(getattr(owner, method), lambda: getattr(owner, flag))
                except Exception as exc:
                    self.cleanup_errors[name] = str(exc)
                else:
                    setattr(self, name, None)
            if self.cleanup_errors:
                raise RuntimeError('; '.join(f'{k}: {v}' for k, v in self.cleanup_errors.items()))
