"""Read-only Android collector. Upstream discovery is pinned in vendor/.

Only cumulative character damage and the game's fixed-step clock are published.
All data for one sample is read in a device-side frame-guarded transaction.
"""
from __future__ import annotations
from contextlib import contextmanager
from metrics import timed
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / 'vendor' / 'ark-source'
sys.path.insert(0, str(VENDOR))
from tools.enemy_health.android_runtime_build import (CERTIFIED_ANDROID_BUILDS, certified_android_build,
                                                       read_android_fingerprint)
from tools.enemy_health import game_structs as gs
from tools.enemy_health.enemy_reader import EnemyReader
from tools.enemy_health.memcore import TcpChannel
from tools.stage_global_state.memory import MemoryAccess, ReadFailure
from tools.deploy_tracker.ak_deploy_reader import DeployTrackerReader, LOGGER_CONTROLLER
from character_catalog import load_character_names
from enemy_telemetry import EnemyTelemetry
from connection import (ConnectionDiagnostics, DetectionStatus, VersionStatus,
                        ForwardRegistry, parse_game_version)
from roster import RosterReader, RosterSnapshot, RosterUnavailable, parse_results as parse_roster

DEFAULT_ADB = r'C:\Program Files\Netease\MuMu Player 12\nx_main\adb.exe'
DEFAULT_SERIAL = '127.0.0.1:16384'
PORT = 27381
# Allow the existing poll loop one reconnect interval to recover an uncertain
# Android identity. Never publish a sample or extend last_pid_check on failure.
IDENTITY_RETRY_SECONDS = 5.0
# Unity native object's managed back-reference, verified against the current
# Android runtime. connect() verifies the build before using this layout.
NATIVE_MANAGED_REFERENCE = 0x28


def android_event_layout(build=None) -> dict[str, int]:
    """Expose the effective package layout used by the guarded collector."""
    build = build or CERTIFIED_ANDROID_BUILDS[0]
    fields = gs.BattleControllerFields
    return dict(native=fields.UNITY_CACHED_PTR, nativeOwner=NATIVE_MANAGED_REFERENCE,
                logger=fields.M_LOGGER, loggerOwner=LOGGER_CONTROLLER,
                stats=gs.BattleLoggerFields.STATS, level=fields.LEVEL_DATA,
                state=fields.M_STATE, levelId=gs.LevelDataFields.LEVEL_ID,
                characterData=build.character_data_offset, enemyTile=build.enemy_tile_offset)


class SampleUnavailable(RuntimeError):
    pass


class AndroidObserverResident(RuntimeError):
    """A previous observer is still mapped into this Android process."""


@contextmanager
def _exclusive_observer_start(pid):
    # Serialize the check and actual load across desktop/CLI processes. The
    # lock contains no game identity and is released by the OS on host exit.
    # Only this short admission phase is locked, never battle polling.
    path = Path(tempfile.gettempdir()) / 'arkdps-mumu-observer-start.lock'
    with path.open('a+b') as lock:
        lock.seek(pid)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class NativeClockBusy(SampleUnavailable):
    """The native sample's complete closing clock/lifecycle bracket changed."""


class SnapshotGap(SampleUnavailable):
    """A verified observation is missing, with snapshot coverage interrupted."""

    def __init__(self, message, diagnostic=None):
        super().__init__(message)
        self.diagnostic = diagnostic


class BattleChanged(SampleUnavailable):
    pass


class BattleBindingChanged(BattleChanged):
    """A battle root lost ownership, with no evidence of process loss."""


class ProcessChanged(BattleChanged):
    """A successful lookup confirmed process absence or a different identity."""


class UnsupportedVersion(SampleUnavailable):
    """The transport works, but statistics for this game version are unverified.

    The diagnostic attached here deliberately reports connection_ok=True and
    version_status=incompatible so the GUI can distinguish "not connected"
    from "connected but unsupported".
    """

    def __init__(self, message, diagnostics=None):
        super().__init__(message)
        self.diagnostics = diagnostics


def collector_process(collector):
    """Resolve the process owner without requiring the Android transport on PC."""
    process = getattr(collector, 'process', None)
    return process if process is not None else collector.core.mc


def read_counter_roster(collector, *, defer_split_roster=False):
    """Prefer one guarded transaction whenever both snapshots are required.

    Legacy readers can defer their second request until the opening event
    barrier accepts the counters. A rejected joint read never falls back to
    separate reads.
    """
    paired = getattr(collector, 'read_snapshot_pair', None)
    if callable(paired):
        sample, roster = paired()
        if roster is None:
            raise RosterUnavailable('同帧读取缺少编队快照')
        return sample, roster
    sample = collector.read()
    return sample, None if defer_split_roster else collector.read_roster()


def check_battle_ownership(bc, native, managed_reference, logger_owner):
    if not native or managed_reference != bc or logger_owner != bc:
        raise BattleBindingChanged('战局归属已变化；保留最后有效记录并重新定位')


def u64(data, offset=0):
    return struct.unpack_from('<Q', data, offset)[0]


def i32(data, offset=0):
    return struct.unpack_from('<i', data, offset)[0]


def finite(value):
    if not math.isfinite(value) or abs(value) > 1e15:
        raise SampleUnavailable('伤害字段无效，请重新定位')
    return value


def decode_character(key, summary, type_head, types, names):
    length = i32(key, 0x10)
    if not 1 <= length <= 110:
        raise SampleUnavailable('干员标识长度无效')
    cid = key[0x14:0x14 + length * 2].decode('utf-16-le', errors='strict')
    if not re.fullmatch(r'[A-Za-z0-9_#.-]+', cid):
        raise SampleUnavailable('干员标识无效')
    if i32(type_head, gs.ListInternal.SIZE) != gs.DamageType.E_NUM:
        raise SampleUnavailable('伤害分类结构不匹配，可能需要适配游戏版本')
    values = [finite(x) for x in struct.unpack('<6f', types)]
    if any(x < -0.01 for x in values):
        raise SampleUnavailable('分类伤害出现负值，保留未知状态')
    damage = sum(values[n] for n in (1, 2, 3, 5))
    raw = finite(struct.unpack_from('<f', summary, gs.CharAdvancedStatsFields.OUTPUT_DAMAGE_TOTAL)[0])
    return dict(id=cid, name=names.get(cid, cid), damage=damage,
                physical=values[1], arts=values[2], true=values[3],
                elemental=values[5], healing=values[4], raw_output=raw)


class Collector:
    # A boot probe only checks the scene. The persistent reader also verifies
    # the loaded build and must be usable before starting an event source.
    observer_requires_lifecycle = True

    def __init__(self, adb=DEFAULT_ADB, serial=DEFAULT_SERIAL, log=print, *, state_dir=None):
        self.log = log
        runtime = Path(state_dir) if state_dir is not None else ROOT / 'runtime'
        self.core = EnemyReader(adb_path=adb, adb_serial=serial,
            cache_file=str(runtime / 'unused.pkl'), log=log)
        self.forward_registry = ForwardRegistry()
        self.core.mc.forward_registry = self.forward_registry
        self.core.shared_channel = True
        self.enemy_telemetry = EnemyTelemetry(self.core, log=log)
        # Dedicated port: do not share the upstream app's stream.
        self.names = load_character_names()
        self.last_pid_check = 0.0
        self._identity_failure_since = None
        self.cache_path = runtime / 'address_hint.json'
        self._roster_reader = None
        self._lifecycle_reader = None
        self._lifecycle_maps_refresh_at = float('-inf')
        self.observer_boot_reason = None
        self.android_build = None
        self.adb_path = adb
        self.serial = serial
        self.diagnostics = ConnectionDiagnostics(
            status=DetectionStatus.NO_INSTANCE, adb_path=adb,
            selected_serial=serial, version_expected=None)

    def _valid_battle(self, bc):
        mc=self.core.mc
        if not mc.is_ptr(bc) or mc.read_klass_name(bc) != 'BattleController':
            return False
        native=mc.read_ptr(bc + gs.BattleControllerFields.UNITY_CACHED_PTR)
        logger=mc.read_ptr(bc + gs.BattleControllerFields.M_LOGGER)
        if not native or not logger or not mc.is_ptr(native) or not mc.is_ptr(logger):
            return False
        try:
            check_battle_ownership(bc,native,mc.read_ptr(native+NATIVE_MANAGED_REFERENCE),
                                   mc.read_ptr(logger+LOGGER_CONTROLLER))
        except BattleChanged:
            return False
        return mc.read_klass_name(logger) == 'BattleLogger'

    def _locate_active_battle(self):
        loc=DeployTrackerReader(self.core.mc)
        loc._channel=self.core._chan
        loc.set_status_callback(self.log)
        objects=loc._scan_class_objects(('BattleController',))
        candidates=loc._battle_controller_candidates(objects.get('BattleController',()))
        valid=[bc for bc in sorted(candidates) if self._valid_battle(bc)]
        if not valid:
            raise SampleUnavailable('未找到当前战斗。进入关卡后点击“重新定位”')
        if len(valid)!=1:
            raise SampleUnavailable('发现多个有效战局，无法确认当前局；停止发布数据')
        self.core.bc_addr=valid[0]

    def connect(self, force=False, *, locate=True, lifecycle=False):
        self.log('正在连接 MuMu…')
        self._lifecycle_reader = None
        self._identity_failure_since = None
        self.observer_boot_reason = None
        self.android_build = None
        self.core.bc_addr = 0
        if not hasattr(self, 'enemy_telemetry'):
            self.enemy_telemetry = EnemyTelemetry(self.core, log=self.log)
        self.enemy_telemetry.reset()
        # MemCore owns its channel; its creation uses the class port default.
        TcpChannel.PORT = PORT
        self.core.connect()
        if not hasattr(self, 'diagnostics'):
            self.diagnostics = ConnectionDiagnostics()
        self.adb_path = getattr(self, 'adb_path', None)
        self.serial = getattr(self, 'serial', None)
        self.diagnostics.adb_path = self.adb_path
        self.diagnostics.selected_serial = self.serial
        self.diagnostics.version_status = VersionStatus.UNKNOWN
        self.diagnostics.version_actual = None
        self.diagnostics.version_expected = None
        self.diagnostics.details = {}
        self.diagnostics.code = None
        if not self.core.mc.process_instance:
            self.diagnostics.connection_ok = False
            raise SampleUnavailable('无法验证游戏进程身份，请重试连接')
        self.diagnostics.connection_ok = True
        self.diagnostics.status = DetectionStatus.READY_UNIQUE
        package_info = self.core.mc.shell(f'dumpsys package {self.core.mc.package}', timeout=10)
        actual = parse_game_version(package_info)
        if not actual:
            self.diagnostics.message = '已连接，但无法解析游戏版本；拒绝读取统计'
            raise UnsupportedVersion(self.diagnostics.message, self.diagnostics)
        self.diagnostics.version_actual = actual
        try:
            fingerprint = read_android_fingerprint(self.core.mc.shell, self.core.mc.package)
        except (OSError, subprocess.TimeoutExpired):
            fingerprint = None
        if fingerprint is None:
            self.diagnostics.code = 'android_build_unreadable'
            self.diagnostics.message = f'已连接 Android {actual}，暂时无法核对客户端构建。'
            raise UnsupportedVersion(self.diagnostics.message, self.diagnostics)
        build = certified_android_build(fingerprint)
        if build is None:
            self.diagnostics.version_status = VersionStatus.INCOMPATIBLE
            self.diagnostics.code = 'android_build_unsupported'
            self.diagnostics.message = (
                f'已连接 Android {actual}，此客户端构建需要更新采集适配。')
            raise UnsupportedVersion(self.diagnostics.message, self.diagnostics)
        self._check_process_identity()
        self.core.select_android_layout(build.reference_version)
        self.android_build = build
        self.diagnostics.version_status = VersionStatus.COMPATIBLE
        self.diagnostics.version_expected = build.reference_version
        self.diagnostics.message = '客户端构建校验通过。'
        self.core.read_instance_uids = True
        self.core._chan = self.core.mc.channel()
        self.last_pid_check = time.monotonic()
        if lifecycle:
            self.locate_lifecycle()
        elif locate:
            self.locate_battle(force=force)

    def locate_lifecycle(self):
        """Locate live singleton slots after process/version certification."""
        if self.diagnostics.version_status != VersionStatus.COMPATIBLE:
            raise UnsupportedVersion('版本未通过校验，拒绝定位战局', self.diagnostics)
        from tools.enemy_health.battle_lifecycle import locate_lifecycle
        locator = DeployTrackerReader(self.core.mc)
        try:
            self._lifecycle_reader = locate_lifecycle(
                self.core.mc, None, locator, channel=self.core._chan, build=self.android_build)
        except ReadFailure as exc:
            if exc.reason == 'class_slot_build_mismatch':
                self._reject_loaded_build()
            raise
        finally:
            locator.close()

    def _reject_loaded_build(self):
        self.diagnostics.version_status = VersionStatus.INCOMPATIBLE
        self.diagnostics.code = 'android_loaded_build_mismatch'
        self.diagnostics.message = '运行中的游戏构建与已验证的安装包不同，请重启游戏后重连。'
        raise UnsupportedVersion(self.diagnostics.message, self.diagnostics)

    def locate_battle(self, force=False):
        """Locate after a version-checked connection, allowing pre-battle hooks."""
        if self.diagnostics.version_status != VersionStatus.COMPATIBLE:
            raise UnsupportedVersion('版本未通过校验，拒绝定位战局', self.diagnostics)
        from tools.enemy_health.battle_lifecycle import verify_loaded_android_build
        try:
            verify_loaded_android_build(MemoryAccess(self.core.mc, self.core._chan), self.android_build)
        except ReadFailure as exc:
            if exc.reason == 'class_slot_build_mismatch':
                self._reject_loaded_build()
            raise SampleUnavailable('等待游戏采集库加载并通过校验') from exc
        self.core.bc_addr = 0
        hint = None
        try:
            hint = json.loads(self.cache_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
        if not force and hint and hint.get('pid') == self.core.mc.pid and hint.get('birth') == list(self.core.mc.process_instance or ()):
            bc = int(hint.get('bc', 0))
            if self._valid_battle(bc):
                self.core.bc_addr = bc
        if not self.core.bc_addr:
            self.log('正在定位本局，首次通常需要约 10–30 秒…')
            self._locate_active_battle()
        if not self.core._resolve_battle_clock():
            raise SampleUnavailable('未找到游戏逻辑时钟')
        self._roster_reader = None
        if hasattr(self, 'enemy_telemetry'):
            self.enemy_telemetry.reset()
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(dict(pid=self.core.mc.pid,
            birth=self.core.mc.process_instance, bc=self.core.bc_addr)), encoding='utf-8')

    def _base_ops(self):
        B, L, S = gs.BattleControllerFields, gs.BattleLoggerFields, gs.BattleStatsFields
        return [
            ('direct', self.core.bc_addr, max(B.UNIT_MANAGER + 8, B.M_REAL_PLAY_TIME + 4)),
            ('deref', 0, B.M_LOGGER, 0, L.READ_SIZE),
            ('deref', 1, L.STATS, 0, S.READ_SIZE),
            ('deref', 2, S.CHAR_ADVANCED_STATS, 0, 0x20),
        ]

    def read(self):
        sample, _ = self._read_snapshot(with_roster=False)
        return sample

    def read_snapshot_pair(self):
        """Read counters and roster under one device-side fixed-frame guard."""
        return self._read_snapshot(with_roster=True)

    @timed('snapshot_read')
    def _read_snapshot(self, *, with_roster):
        try:
            return self._read_bound_snapshot(with_roster=with_roster)
        except BattleBindingChanged:
            # Even if the next singleton reuses the address, resolve its clock
            # and rebuild the battle-local readers before using it again.
            self.core.bc_addr = 0
            self._roster_reader = None
            raise

    def _read_bound_snapshot(self, *, with_roster):
        started = time.perf_counter()
        captured_monotonic = time.monotonic()
        if (getattr(self, '_identity_failure_since', None) is not None
                or time.monotonic() - self.last_pid_check > 2):
            self._check_process_identity()
        channel = self.core._chan
        headers = channel.transaction_read(self._base_ops())
        if headers[0] is not None and not u64(headers[0], gs.BattleControllerFields.UNITY_CACHED_PTR):
            raise BattleBindingChanged('上一局已离场，正在重新定位')
        if any(x is None for x in headers):
            raise SampleUnavailable('本局地址已失效，请重新定位')
        count = i32(headers[3], gs.ListInternal.SIZE)
        if not 0 <= count <= 128:
            raise SampleUnavailable('干员统计容器异常')
        ops = self._base_ops()
        F = gs.BattleControllerStaticFields
        clock_size = F.DELTA_PLAY_TIME_FP - F.FIXED_FRAME_COUNT + 8
        ops.append(('direct', self.core._bc_static_fields + F.FIXED_FRAME_COUNT, clock_size))
        pair_index = len(ops)
        if count:
            ops.append(('deref', 3, gs.ListInternal.ITEMS, gs.Il2CppArray.ITEMS, count * 16))
        indices = []
        for n in range(count):
            key = len(ops)
            ops.append(('deref', pair_index, n * 16, 0, 256))
            summary = len(ops)
            ops.append(('deref', pair_index, n * 16 + 8, 0, gs.CharAdvancedStatsFields.READ_SIZE))
            head = len(ops)
            ops.append(('deref', summary, gs.CharAdvancedStatsFields.OUTPUT_DAMAGE_BY_TYPE_TOTAL, 0, 0x20))
            types = len(ops)
            ops.append(('deref', head, gs.ListInternal.ITEMS, gs.Il2CppArray.ITEMS, 24))
            indices.append((key, summary, head, types))
        native_check=len(ops)
        ops.append(('deref',0,gs.BattleControllerFields.UNITY_CACHED_PTR,NATIVE_MANAGED_REFERENCE,8))
        # Re-read the ownership chain inside the same guarded transaction.
        tail = len(ops)
        for op in self._base_ops():
            if op[0] == 'direct':
                ops.append(op)
            else:
                ops.append((op[0], op[1] + tail, *op[2:]))
        # Size discovery above is only a hint. Both copies of the ownership
        # chain, the checked count and all roster slots share this one guard.
        counter_count = len(ops)
        if with_roster:
            ops, layout = self._get_roster_reader().operations(prefix=ops)
        values, guard = channel.guarded_transaction_read(ops,
            self.core._bc_static_fields + F.FIXED_FRAME_COUNT)
        if (with_roster and not guard['complete'] and guard['start'] is not None
                and guard['end'] is not None and guard['start'] != guard['end']):
            from snapshot_adapter import PairMismatch
            raise PairMismatch('guard_changed')
        # Unused roster slots can be null. Only the roster parser can decide
        # whether a missing slot was required for attribution.
        if (not guard['complete'] or len(values) != len(ops)
                or any(values[i] is None for i in range(counter_count))):
            raise SampleUnavailable('采样跨帧或读取不完整，正在重试')
        B, L, S = gs.BattleControllerFields, gs.BattleLoggerFields, gs.BattleStatsFields
        if not u64(values[0], B.UNITY_CACHED_PTR) or not u64(values[tail], B.UNITY_CACHED_PTR):
            raise BattleBindingChanged('战斗已离场；当前显示为最后有效记录')
        check_battle_ownership(self.core.bc_addr,u64(values[0],B.UNITY_CACHED_PTR),
                               u64(values[native_check]),u64(values[1],LOGGER_CONTROLLER))
        if u64(values[tail+1],LOGGER_CONTROLLER)!=self.core.bc_addr:
            raise BattleBindingChanged('统计记录的战局归属已变化')
        for index, off in ((0, B.UNITY_CACHED_PTR), (0, B.M_LOGGER), (0, B.LEVEL_DATA), (1, L.STATS), (2, S.CHAR_ADVANCED_STATS), (3, gs.ListInternal.ITEMS)):
            if u64(values[index], off) != u64(values[tail + index], off):
                raise SampleUnavailable('战局对象已切换，正在重试')
        if any(i32(values[n], gs.ListInternal.SIZE) != count for n in (3, tail + 3)):
            raise SampleUnavailable('统计列表变化，正在重试')
        frame, game_time, _delta = self.core._decode_battle_clock_snapshot(values[4])
        if frame != guard['start'] or game_time is None or game_time < 0:
            raise SampleUnavailable('逻辑时间无效')
        rows = [decode_character(*(values[n] for n in ids), self.names) for ids in indices]
        if len({r['id'] for r in rows}) != len(rows):
            raise SampleUnavailable('重复干员标识，拒绝重复计数')
        global_total = finite(struct.unpack_from('<f', values[2], S.TOTAL_DAMAGE)[0])
        state = i32(values[0], B.M_STATE)
        if state not in (0, 1, 2, 3):
            raise SampleUnavailable('战斗状态无效')
        roster = None
        if with_roster:
            # A frame number can be reused across battles. Verify the roster's
            # own controller block before accepting any attribution from it.
            controller = values[layout['controller']]
            if (not controller or len(controller) < B.M_STATE + 4
                    or any(u64(controller, offset) != u64(values[0], offset)
                           for offset in (B.UNITY_CACHED_PTR, B.M_LOGGER, B.LEVEL_DATA))
                    or i32(controller, B.M_STATE) != state or i32(values[tail], B.M_STATE) != state):
                raise SampleUnavailable('编队与累计的战局归属或状态不一致')
            roster = parse_roster(values, layout, int(guard['start']))
        session = ':'.join(map(str, (*self.core.mc.process_instance, self.core.mc.pid,
            self.core.bc_addr, u64(values[1], L.STATS), u64(values[0], B.LEVEL_DATA))))
        sample = dict(session=session, frame=frame, game_time=game_time,
            battle_identity=(self.core.bc_addr, u64(values[0], B.UNITY_CACHED_PTR)),
            observer_logger=u64(values[0], B.M_LOGGER),
            damage_basis='client character counters; includes overkill; excludes healing',
            state=state, speed=i32(values[0], B.M_SPEED_LEVEL), rows=rows,
            global_total=abs(global_total), sum_damage=sum(r['damage'] for r in rows),
            read_ms=round((time.perf_counter() - started) * 1000, 2),
            observed_at=time.time(), captured_monotonic=captured_monotonic, guard=guard)
        return sample, roster

    def read_enemies(self, *, game_time, our_damage, enemy_entry=None, enemy_phases=None,
                     enemy_state=None, enemy_damage=None, frame=None):
        """Read supplemental enemy live telemetry without affecting counters."""
        return self.enemy_telemetry.sample(game_time=game_time,
                                           our_damage=our_damage,
                                           enemy_entry=enemy_entry,
                                            enemy_phases=enemy_phases,
                                            enemy_state=enemy_state,
                                            enemy_damage=enemy_damage,
                                            frame=frame)

    def read_lifecycle(self):
        if self._lifecycle_reader is None:
            raise SampleUnavailable('生命周期尚未连接')
        self._check_process_identity()
        try:
            observation = self._lifecycle_reader.sample()
        except ReadFailure as exc:
            if exc.reason != 'binding_invalid' or self.last_pid_check - self._lifecycle_maps_refresh_at < 1:
                raise
            # Scene loads can allocate objects outside the process's cached
            # readable ranges. Refresh the ranges, then repeat all identity checks.
            self._lifecycle_maps_refresh_at = self.last_pid_check
            self.core.mc.reload_maps()
            observation = self._lifecycle_reader.sample()
        diagnostics = getattr(self, 'diagnostics', None)
        if (getattr(diagnostics, 'version_status', None) == VersionStatus.COMPATIBLE
                and diagnostics.version_actual and observation.get('battle') is not None):
            metadata = dict(observation.get('metadata') or {})
            metadata.setdefault('evidence', 'android_runtime_build')
            metadata.update(platform='android', source_build=f'android:{diagnostics.version_actual}')
            return dict(observation, metadata=metadata)
        return observation

    def observer_boot_ready(self):
        """Check the live game scene through the read-only channel before injection."""
        from tools.enemy_health.battle_lifecycle import observer_boot_reason
        mc = self.core.mc
        self._check_process_identity()
        # The first connection can precede the libil2cpp mapping and the heaps
        # holding the scene controller. Refresh only during bounded boot polls.
        mc.reload_maps()
        self.observer_boot_reason = observer_boot_reason(mc, self.core._chan, build=self.android_build)
        if self.observer_boot_reason == 'class_slot_build_mismatch':
            self._reject_loaded_build()
        if self.observer_boot_reason is not None:
            return False
        self._check_process_identity()
        return True

    def observer_lifecycle_ready(self):
        """Check the same attach condition using the existing lifecycle reader."""
        from tools.enemy_health.battle_lifecycle import observer_scene_reason
        if self._lifecycle_reader is None:
            self.observer_boot_reason = 'lifecycle_unbound'
            return False
        try:
            sample = self.read_lifecycle()
        except ReadFailure as exc:
            self.observer_boot_reason = exc.reason
            return False
        except UnicodeError:
            self.observer_boot_reason = 'scene_decode_failed'
            return False
        self.observer_boot_reason = observer_scene_reason(sample)
        if self.observer_boot_reason is not None:
            return False
        self._check_process_identity()
        return True

    @contextmanager
    def guard_observer_start(self):
        """A detached emulated session can leave its agent in the game.

        The actual address space, not the current host, port, or server PID,
        determines whether it is safe to create a new observer. A replaced
        or deleted file can still be mapped by the previous agent.
        """
        mc = self.core.mc
        pid = int(mc.pid)
        if pid <= 0:
            raise ProcessChanged('游戏进程已变化')
        with _exclusive_observer_start(pid):
            self._check_process_identity()
            # Return a classification only. Require a nonempty map, an
            # observed executable mapping and a successful read through EOF.
            result = mc.shell(
                r"""awk '$2 ~ /x/ { executable=1 } """
                r"""/[\/:]frida-agent(-[[:alnum:]_]+)?\.so( \(deleted\))?$/ { resident=1 } """
                r"""END { if (resident) print "resident"; else if (executable) print "clear" }' """
                f'/proc/{pid}/maps && echo complete', timeout=5)
            self._check_process_identity()
            verdict = result.strip().splitlines()
            if verdict == ['resident', 'complete']:
                raise AndroidObserverResident('游戏进程仍保留事件观察器，累计统计继续。战斗结束后重启游戏可恢复详细统计。')
            if verdict != ['clear', 'complete']:
                raise RuntimeError('无法确认游戏进程是否仍有事件观察器，暂只统计总量。')
            yield

    def _check_process_identity(self):
        # This check brackets every paired acquisition, including menu polls.
        # Cached metadata must never be reused across PID/birth reuse.
        mc = self.core.mc
        try:
            _package, pid = mc._pid_for_known_package()
            if pid != mc.pid:
                raise ProcessChanged('游戏进程已变化')
            raw = mc.shell(f'cat /proc/sys/kernel/random/boot_id /proc/{int(pid)}/stat', timeout=5)
            boot, stat = raw.strip().split('\n', 1)
            if not boot.strip() or not stat.startswith(f'{pid} ('):
                raise ValueError('invalid Android process record')
            identity = (boot.strip(), int(stat.rsplit(')', 1)[1].split()[19]))
        except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError, IndexError) as exc:
            from collection_failures import can_contain_feature_failure
            if not can_contain_feature_failure(exc):
                raise
            now = time.monotonic()
            if getattr(self, '_identity_failure_since', None) is None:
                self._identity_failure_since = now
            if now - self._identity_failure_since >= IDENTITY_RETRY_SECONDS:
                # Let the worker reconnect, without manufacturing a process exit.
                raise RuntimeError('持续无法核对游戏进程身份，正在重新连接') from exc
            raise SampleUnavailable('暂时无法核对游戏进程身份') from exc
        if identity != mc.process_instance:
            raise ProcessChanged('游戏进程出生标识已变化')
        self._identity_failure_since = None
        self.last_pid_check = time.monotonic()

    def bind_battle(self, address):
        """Bind only the live singleton selected by the lifecycle reader."""
        if self.core.bc_addr == address and self.core._bc_static_fields:
            return
        self.core.bc_addr = address
        self._roster_reader = None
        if hasattr(self, 'enemy_telemetry'):
            self.enemy_telemetry.reset()
        if not self.core._resolve_battle_clock():
            raise SampleUnavailable('未能验证当前单例的逻辑时钟')

    @timed('roster_read')
    def read_roster(self, max_attempts: int = 8) -> RosterSnapshot:
        """Read stable statistic keys, host mapping and live membership.

        The transaction is frame-guarded and tied to the current battle
        controller; callers must treat RosterUnavailable as a gap, never as an
        empty roster.
        """
        return self._get_roster_reader().read(max_attempts=max_attempts)

    def _get_roster_reader(self) -> RosterReader:
        if getattr(self, '_roster_reader', None) is None or self._roster_reader.bc_addr != self.core.bc_addr:
            static_fields = getattr(self.core, '_bc_static_fields', 0)
            if not self.core.bc_addr or not static_fields:
                raise RosterUnavailable('战局或逻辑时钟尚未定位')
            self._roster_reader = RosterReader(
                self.core.mc, self.core.bc_addr, static_fields, self.log,
                character_data_offset=self.android_build.character_data_offset)
        return self._roster_reader

    def close(self):
        try:
            self.core.close()
        finally:
            try:
                self.core.mc.close()
            finally:
                for serial, local in list(self.forward_registry.owned):
                    self.forward_registry.release(serial, local)
