"""MuMu Frida transport and the Windows Frida native listener owner."""
from copy import deepcopy
from event_probe import ObserverStatus, ReceiptAckOwner
from dataclasses import dataclass
import json
import os
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace

from connection import VersionStatus
from event_probe import (MUMU_CONTRACT, NATIVE_PC_CONTRACT, NativePcBinding, ObserverReadRetry,
                         ready_probe_modes, assemble_probe_source,
                         request_capture_pause,
                         reset_probe_cursor, commit_probe_prefix, check_round_start_range, read_probe_range)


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
    return (getattr(observer, 'contract', None) is MUMU_CONTRACT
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


class FridaEventObserver(ReceiptAckOwner):
    contract = MUMU_CONTRACT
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
        self._thread_guard = None
        self._accepted_ack_receipt = None
        self._verified_terminal_read = None
        reset_probe_cursor(self)
        self._autochess_enabled = None

    def set_autochess_setting(self, enabled):
        """Read the worker's latest preference at existing observation boundaries."""
        self._autochess_enabled = enabled

    def _with_autochess_setting(self, source):
        if self._autochess_enabled is None:
            return source
        mode = 'all' if self._autochess_enabled() else 'local'
        return f'globalThis.arkdpsAutoChessMode = "{mode}";\n' + source

    def _mark_options(self):
        return {} if self._autochess_enabled is None else {'autochess_enabled': self._autochess_enabled()}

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

    def _start_thread_guard(self, frida):
        """Keep Android 15's thread-name watcher from seeing Frida's own threads.

        Best effort: leave ``_thread_guard`` as None whenever the device cannot
        be queried or the watcher does not exist (Android 12 and tests).
        """
        self._thread_guard = None
        collector = self.collector
        core = getattr(collector, 'core', None)
        mc = getattr(core, 'mc', None)
        pid = getattr(mc, 'pid', None)
        if not callable(getattr(mc, 'shell', None)) or type(pid) is not int or pid <= 0:
            return
        try:
            import mumu_thread_guard
            if (mumu_thread_guard.android_major(mc) or 0) < mumu_thread_guard.MIN_ANDROID_MAJOR:
                return
            scanner = mumu_thread_guard.find_scan_thread(mc, pid)
            if scanner is not None:
                mumu_thread_guard.wait_for_scan_pass(mc, pid, scanner)
            guard = mumu_thread_guard.ThreadNameGuard(frida, self.remote, pid)
            guard.attach()
            self._thread_guard = guard
            guard.scan()
        except Exception:
            self._thread_guard = None

    def _scan_thread_guard(self):
        guard = getattr(self, '_thread_guard', None)
        if guard is not None:
            guard.scan()

    def _probe_source(self):
        from collector import android_event_layout

        assembled = assemble_probe_source('mumu')
        layout = android_event_layout(getattr(self.collector, 'android_build', None))
        self._probe_source_manifest = dict(assembled.audit(), android_battle_layout=layout)
        prefix = 'globalThis.arkdpsAndroidBattleLayout = ' + json.dumps(layout, separators=(',', ':')) + ';\n'
        return self._with_autochess_setting(prefix + assembled.source)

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
                if pending is not None and pending.id == payload.get('id'):
                    pending.response = payload.get('result')
                    pending.done.set()
        elif isinstance(payload, dict) and payload.get('ready'):
            self.probe_modes = ready_probe_modes(payload)
            if self._probe_source_manifest:
                self.probe_modes["probe_source"] = dict(self._probe_source_manifest)
            self.ready.set()

    def _detached(self, reason, crash=None, *_args):
        with self._request_lock:
            if self.status == ObserverStatus.STOPPED:
                return
            # An explicit session.detach() by another owner also reports
            # application-requested. Our own stop marks STOPPED before RPC.
            if (self.contract is MUMU_CONTRACT and self.status == ObserverStatus.READY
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
        if self.contract is not MUMU_CONTRACT:
            return callback
        lifetime = self._cursor_lifetime

        def current(value, detail=None):
            if self._cursor_lifetime is lifetime and self.status != ObserverStatus.STOPPED:
                callback(value, detail)

        return current

    def start(self):
        if self.status != ObserverStatus.STOPPED or self.session is not None:
            raise RuntimeError('observer is already started')
        root = Path(__file__).resolve().parent
        if self.contract is NATIVE_PC_CONTRACT or (root.parent / 'metadata' / 'release.json').is_file():
            # This module ships only in the standard dual-platform package.
            # Refuse retired experimental installations before attachment.
            from native_pc.internal_entry import require_pc_ledger
            require_pc_ledger(root)
        self.mumu_attach_step = None
        diagnostics = self.collector.diagnostics
        if not diagnostics.connection_ok or diagnostics.version_status != VersionStatus.COMPATIBLE:
            self.status = ObserverStatus.INCOMPATIBLE
            raise RuntimeError('a build-checked collector connection is required')
        reset_probe_cursor(self)
        self.status = ObserverStatus.ATTACHING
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
            # Last operation reached by the host, not a claim about the
            # point of process death. Detach notifications can arrive late.
            android = self.contract is MUMU_CONTRACT
            if android:
                self._start_thread_guard(frida)
                self.mumu_attach_step = 'session'
            self.session = self._attach_session(frida)
            self._scan_thread_guard()
            self.session.on('detached', self._session_callback(self._detached))
            if android:
                self.mumu_attach_step = 'prepare_script'
            source = self._probe_source()
            if os.environ.get('ARKDPS_TRACE_HP_CONTEXT') == '1':
                source = 'globalThis.arkdpsTraceHpContext = true;\n' + source
                if os.environ.get('ARKDPS_TRACE_NESTED_PARENT') == '1':
                    source = 'globalThis.arkdpsTraceNestedParent = true;\n' + source
            if os.environ.get('ARKDPS_COALESCE_ENEMY_HP') == '0':
                source = 'globalThis.arkdpsCoalesceEnemyHp = false;\n' + source
            self._probe_source_manifest['submitted_sha256'] = sha256(source.encode('utf-8')).hexdigest()
            self.probe_modes['probe_source'] = dict(self._probe_source_manifest)
            if android:
                self.mumu_attach_step = 'create_script'
            self.script = self.session.create_script(source)
            self.script.on('message', self._session_callback(self._message))
            self._scan_thread_guard()
            if android:
                self.mumu_attach_step = 'load_script'
            self.script.load()
            self._scan_thread_guard()
            if android:
                self.mumu_attach_step = 'wait_ready'
            notified = self.ready.wait(20)
            with self._request_lock:
                if (not notified or self.error or self.status != ObserverStatus.ATTACHING
                        or _android_session_closed(self)):
                    raise RuntimeError(self.error or 'observer did not become ready')
                self.status = ObserverStatus.READY
                if android:
                    self.mumu_attach_step = 'ready'
        except Exception as exc:
            self.error = str(exc)
            try:
                self._release()
            finally:
                self.status = ObserverStatus.FAILED
            raise

    def _request(self, operation, *, timeout=None, **arguments):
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

    def mark(self):
        return self._request('mark', **self._mark_options())

    @property
    def capture_pause_supported(self):
        version = self.probe_modes.get('capture_pause_version')
        return type(version) is int and version == 1

    def set_capture_paused(self, paused, revision):
        return request_capture_pause(self, paused, revision)

    def mark_with_presence(self):
        return self._request('mark', with_presence=True, **self._mark_options())

    def read_terminal_mark(self):
        # The battle already ended. An optional proof must not hold up archiving.
        return self._request('mark', timeout=self.terminal_mark_timeout, **self._mark_options())

    def read_through(self, sequence):
        return self._read_event_range(self._committed_sequence, sequence)

    def read_event_window(self, after, through):
        return self._read_event_range(after, through)

    def read_baseline(self, sequence):
        return self._read_event_range(sequence, sequence)

    def read_round_start_range(self, after, through):
        check_round_start_range(self, after)
        return self._read_event_range(after, through)

    def _read_event_range(self, after, through):
        return read_probe_range(self, after, through)

    def _accepted_ack_state(self):
        """Actual attached source identity, with no event or sampling reads."""
        script, session = self.script, self.session
        if (self.status != ObserverStatus.READY or script is None or session is None
                or self._pending_request is not None or self._ack_error is not None):
            return None
        try:
            if script.is_destroyed is not False or session.is_detached is not False:
                return None
            process = getattr(self.collector, 'process', None)
            if process is not None:
                instance = getattr(process, 'process_instance', None)
                if (type(instance) not in (tuple, list) or len(instance) != 2
                        or any(type(value) is not int or value <= 0 for value in instance)
                        or getattr(process, 'pid', None) != instance[0]
                        or process.process_alive() is not True):
                    return None
                identity = ('native_pc', *instance)
            else:
                pid = self.collector.core.mc.pid
                if type(pid) is not int or pid <= 0:
                    return None
                identity = ('mumu', pid)
        except Exception:
            return None
        return script, session, self._cursor_lifetime, identity

    def owns_android_target(self, adb, serial):
        """Check liveness without changing a queue cursor or sampling events."""
        if (self.collector.adb_path != adb or self.collector.serial != serial
                or self._accepted_ack_state() is None):
            return False
        self.collector._check_process_identity()
        return self._accepted_ack_state() is not None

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

    def commit_events(self, sequence):
        """Advance the host cursor and report whether the producer confirmed it."""
        return commit_probe_prefix(self, sequence,
            mismatch='observer acknowledgement did not match the committed watermark')

    def _release(self):
        self._reconnect_session = None
        self.detach_reason = None
        self._verified_terminal_read = None
        self._accepted_ack_receipt = None
        # Both releases must be attempted. Keep failed handles available for a
        # retry; clearing a Python reference is not evidence of remote release.
        errors = {}
        interrupted = None
        for name, method, released in (('script', 'unload', 'is_destroyed'),
                                       ('session', 'detach', 'is_detached')):
            resource = getattr(self, name)
            if resource is None:
                continue
            try:
                # Frida can report session loss before invalidating its local
                # script wrapper. There is no script RPC left on that session.
                _while_live(getattr(resource, method), lambda: getattr(resource, released)
                            or (name == 'script' and _android_session_closed(self)))
            except BaseException as exc:
                errors[name] = str(exc)
                if not isinstance(exc, Exception):
                    interrupted = exc
            else:
                setattr(self, name, None)
        guard = getattr(self, '_thread_guard', None)
        if guard is not None:
            try:
                guard.release()
            except BaseException as exc:
                errors['thread_guard'] = str(exc)
                if not isinstance(exc, Exception):
                    interrupted = exc
            else:
                self._thread_guard = None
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
                _while_live(lambda: self.script.exports_sync.stop(),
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
