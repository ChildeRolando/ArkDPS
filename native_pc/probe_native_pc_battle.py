"""Bounded research reads of the fingerprinted official Windows client.

Only the checked BattleController clock and BattleLogger aggregate Float32
counters are returned. Native counter signs and scope are preserved. Operator
attribution, effective damage, shields and ordered events need separate proof.
This module performs no live acquisition when imported.
"""

import math
from pathlib import Path
import struct
import sys
import time

from . import probe_native_pc as access
from .pc_runtime_layout import LEGACY_PC_LAYOUT, layout_for_build


BATTLE_CLASS_SLOT_RVA = LEGACY_PC_LAYOUT.battle_class_slot_rva
CLASS_DEFINITION_TABLE_RVA = LEGACY_PC_LAYOUT.class_definition_table_rva
BATTLE_TYPE_INDEX = LEGACY_PC_LAYOUT.battle_type_index
# This exact build's Runtime::Init holds this Baselib recursive lock until its
# final work has completed (owner/depth cleared at RVAs 0x435035/0x43503C).
# The done byte alone is early (written at 0x434D6A); the reference count alone
# is also early. Shutdown holds the same lock and sets the adjacent byte.
RUNTIME_INIT_LOCK_RVA = LEGACY_PC_LAYOUT.runtime_init_lock_rva
RUNTIME_INIT_FLAGS_RVA = LEGACY_PC_LAYOUT.runtime_init_flags_rva
RUNTIME_INIT_COUNT_RVA = LEGACY_PC_LAYOUT.runtime_init_count_rva
CLASS_PARENT = 0x58
CLASS_STATICS = 0xB8
CLASS_FIELDS = 0x80
CLASS_FIELD_COUNT = 0x124
BATTLE_LOGGER = 0xE0
BATTLE_LEVEL = 0x160
BATTLE_STATE = 0x228
BATTLE_RESULT = 0x22C
BATTLE_SPEED = 0x230
BATTLE_SLOW_FLAG = 0x234
BATTLE_PAUSE = 0x280
BATTLE_ORIGIN_TIME_SCALE = 0x288
BATTLE_READ_SIZE = BATTLE_ORIGIN_TIME_SCALE + 4
PAUSE_GETTER_OVERRIDE = LEGACY_PC_LAYOUT.pause_getter[1]
SPEED_GETTER_OVERRIDE = LEGACY_PC_LAYOUT.speed_getter[1]
LEVEL_ID = 0x18
LOGGER_CONTROLLER = 0x18
LOGGER_STATS = 0x30
LOGGER_VERBOSE = 0x38
CLOCK_FRAME = 0x14
CLOCK_TIME = 0x18
STATS_TOTAL_HEAL = 0xB8
STATS_TOTAL_DAMAGE = 0xBC
MAX_READ_CALLS = 1024
MAX_READ_BYTES = 256 * 1024
MAX_SINGLE_READ = 4096
MAX_POINTER = 0x00007FFFFFFFFFFF
GUARD_READ_RESERVE = 64
GUARD_BYTE_RESERVE = 16 * 1024

# Declared field indices and offsets come from the matching metadata v29 and
# its GameAssembly field-offset table. Runtime FieldInfo records re-check them.
_COMMON_BATTLE_FIELDS = (
    (5, 's_fixedFrameCnt', CLOCK_FRAME), (6, 's_fixedPlayTime', CLOCK_TIME),
    (42, 'm_logger', BATTLE_LOGGER), (58, 'm_levelData', BATTLE_LEVEL),
    (80, 'm_state', BATTLE_STATE), (81, 'm_result', BATTLE_RESULT),
    (82, 'm_speedLevel', BATTLE_SPEED), (83, 'm_speedLevelSlowFlag', BATTLE_SLOW_FLAG),
    (89, 'm_pauseState', BATTLE_PAUSE), (90, 'm_originTimeScale', BATTLE_ORIGIN_TIME_SCALE),
)


def _battle_fields_contract(layout):
    return (*_COMMON_BATTLE_FIELDS,
            (layout.pause_getter[0], '__Hotfix0_get_isPaused', layout.pause_getter[1]),
            (layout.speed_getter[0], '__Hotfix0_get_speedLevel', layout.speed_getter[1]))


BATTLE_FIELDS = _battle_fields_contract(LEGACY_PC_LAYOUT)
LEVEL_FIELDS = ((1, 'levelId', LEVEL_ID),)
PAUSE_FIELDS = ((0, 'm_keys', 0x10),)
KEY_SET_FIELDS = ((0, 'm_items', 0x10),)
KEY_LIST_FIELDS = ((2, '_size', 0x18), (3, '_version', 0x1C))
STATE_NAMES = {0: 'NONE', 1: 'INITED_BUT_NOT_START', 2: 'PLAYING', 3: 'FINISHED'}
SPEED_NAMES = {0: 'SLOW_MOTION', 1: 'STANDARD', 2: 'FAST', 3: 'SUPER_FAST'}
LOGGER_FIELDS = ((4, 'm_controller', LOGGER_CONTROLLER), (7, 'm_stats', LOGGER_STATS),
                 (8, 'm_verboseRecorder', LOGGER_VERBOSE))
STATS_FIELDS = ((5, 'charAdvancedStats', 0x30),
                (23, 'totalHeal', STATS_TOTAL_HEAL), (24, 'totalDamage', STATS_TOTAL_DAMAGE))
LIMITATIONS = [
    'BattleLogger aggregate counter scope and signs require live reconciliation.',
    'Operator attribution, effective damage, shields and ordered events remain unverified.',
]


class ResearchFailure(RuntimeError):
    def __init__(self, status, reason, diagnostic=None):
        self.status, self.reason, self.diagnostic = status, reason, diagnostic
        super().__init__(reason)


def _require(condition, reason, status='unsupported_layout', diagnostic=None):
    if not condition:
        raise ResearchFailure(status, reason, diagnostic)


class BoundedReader:
    def __init__(self, api, handle):
        self.api, self.handle = api, handle
        self.identities = {}
        self.verified_fields = set()
        self.reset_budget()

    def reset_budget(self):
        self.calls, self.bytes_requested = 0, 0

    def read(self, address, size):
        _require(type(address) is int and type(size) is int and 0x10000 <= address
                 and 0 < size <= MAX_SINGLE_READ and address + size - 1 <= MAX_POINTER,
                 'invalid_read_range')
        _require(self.calls < MAX_READ_CALLS
                 and self.bytes_requested + size <= MAX_READ_BYTES, 'read_budget_exhausted')
        self.calls += 1
        self.bytes_requested += size
        result = self.api.read(self.handle, address, size)
        _require(isinstance(result, bytes) and len(result) == size, 'short_read', 'read_failed')
        return result

    def read_optional(self, address, size):
        """Leave enough of the transaction budget for its closing checks."""
        _require(self.calls + GUARD_READ_RESERVE < MAX_READ_CALLS
                 and self.bytes_requested + size + GUARD_BYTE_RESERVE <= MAX_READ_BYTES,
                 'optional_read_budget_exhausted')
        return self.read(address, size)

    def u64(self, address):
        return struct.unpack('<Q', self.read(address, 8))[0]

    def pointer(self, address):
        value = self.u64(address)
        _require(value == 0 or (0x10000 <= value <= MAX_POINTER and value % 8 == 0),
                 'invalid_pointer')
        return value

    def cstring(self, address):
        raw = self.read(address, 128)
        end = raw.find(b'\0')
        _require(end >= 0, 'unterminated_metadata_name')
        try:
            return raw[:end].decode('ascii', errors='strict')
        except UnicodeDecodeError:
            raise ResearchFailure('unsupported_layout', 'invalid_metadata_name') from None

    def class_identity(self, klass):
        if klass not in self.identities:
            name, namespace = struct.unpack('<QQ', self.read(klass + 0x10, 16))
            identity = (self.cstring(name), self.cstring(namespace))
            self.identities[klass] = identity
        return self.identities[klass]

    def require_class(self, klass, name, namespace):
        _require(self.class_identity(klass) == (name, namespace), 'class_identity_mismatch')

    def verify_fields(self, klass, expected_count, fields):
        key = (klass, expected_count, fields)
        if key in self.verified_fields:
            return
        count = struct.unpack('<H', self.read(klass + CLASS_FIELD_COUNT, 2))[0]
        _require(count == expected_count, 'field_count_mismatch')
        table = self.pointer(klass + CLASS_FIELDS)
        _require(table != 0, 'field_table_missing')
        for index, name, offset in fields:
            _require(0 <= index < count, 'field_index_out_of_bounds')
            record = self.read(table + index * 32, 32)
            name_pointer, _, parent, actual, _ = struct.unpack('<QQQiI', record)
            _require(parent == klass and actual == offset and self.cstring(name_pointer) == name,
                     'field_layout_mismatch')
        self.verified_fields.add(key)


class NativePcBattleProbe:
    """Own one build-checked process handle and acquire guarded research samples."""

    def __init__(self, game_root, api=None):
        self.api, self.handle = api, None
        self.pid = None
        self.process_instance = None
        self.reader = None
        self.base = self.module_size = 0
        self._battle_class = None
        self._identity = self._last_clock = None
        self._stage_id = None
        self._serial = 0
        root = Path(game_root)
        if self.api is None:
            _require(sys.platform == 'win32' and access.ctypes.sizeof(access.ctypes.c_void_p) == 8,
                     'requires_windows_x64_python', 'unsupported_environment')
            self.api = access.WindowsApi()
        try:
            candidates = self.api.named_processes()
            matched = []
            for pid in candidates:
                query = None
                try:
                    query = self.api.open_process(pid, access.PROCESS_QUERY_LIMITED_INFORMATION)
                    if access.same_path(self.api.image_path(query), root / 'Arknights.exe'):
                        created, _ = self.api.process_times(query)
                        _require(type(created) is int and created > 0,
                                 'invalid_creation_time', 'process_unavailable')
                        matched.append((pid, created))
                finally:
                    if query is not None:
                        self.api.close(query)
            _require(len(matched) == 1, 'process_not_unique', 'process_unavailable')
            self.pid, created = matched[0]
            self.process_instance = (self.pid, created)
            self.handle = self.api.open_process(self.pid, access.READ_ACCESS)
            _require(access.same_path(self.api.image_path(self.handle), root / 'Arknights.exe'),
                     'process_path_changed', 'process_unavailable')
            self._require_process_alive()
            # Path/lifetime checks are ordinary queries. Defer expensive disk
            # hashing until there is a process, but still gate every module and
            # memory read on the exact accepted build.
            try:
                self.build, fixed_samples = access.verify_build(root)
            except (OSError, ValueError):
                raise ResearchFailure('unsupported_build', 'build_check_failed') from None
            _require(fixed_samples is not None, 'build_fingerprint_mismatch', 'unsupported_build')
            self.layout = layout_for_build(self.build.get('source_build'))
            _require(self.layout is not None, 'build_layout_unavailable', 'unsupported_build')
            self._battle_fields_contract = _battle_fields_contract(self.layout)
            self._require_process_alive()
            modules = self.api.modules(self.handle)
            _require(len(modules) == 1, 'module_not_unique', 'module_unavailable')
            path, self.base, self.module_size = modules[0]
            _require(access.same_path(path, root / 'GameAssembly.dll'),
                     'module_path_mismatch', 'module_unavailable')
            self.reader = BoundedReader(self.api, self.handle)
            for _, rva, expected in fixed_samples:
                self._module_range(rva, len(expected))
                _require(self.reader.read(self.base + rva, len(expected)) == expected,
                         'module_bytes_mismatch', 'unsupported_build')
            self._module_range(self.layout.battle_class_slot_rva, 8)
            self._module_range(self.layout.class_definition_table_rva, 8)
            self._module_range(self.layout.runtime_init_lock_rva, 12)
            self._module_range(self.layout.runtime_init_flags_rva, 2)
            self._module_range(self.layout.runtime_init_count_rva, 4)
            self._require_process_alive()
        except access.ApiFailure as error:
            self.close()
            raise ResearchFailure('process_access_failed', 'windows_api_failed',
                                  error.diagnostic()) from None
        except BaseException:
            self.close()
            raise

    @property
    def battle_identity(self):
        """Return checked roots in process without adding addresses to reports."""
        return self._identity

    def battle_serial_for(self, identity, frame, fixed_time, stage_id):
        """Predict this guarded identity's serial without advancing sampler state."""
        identity_changed = identity != self._identity
        stage_changed = (not identity_changed and stage_id is not None and self._stage_id is not None
                         and stage_id != self._stage_id)
        clock_reset = (self._last_clock is not None
                       and (frame < self._last_clock[0] or fixed_time < self._last_clock[1]))
        return self._serial + int(identity_changed or stage_changed or clock_reset)

    def process_alive(self):
        """Return false only for confirmed exit; preserve query failures.

        The reserved exit code STILL_ACTIVE cannot prove a process is alive.
        A target that exits with that code will instead fail later reads.
        """
        if self.handle is None:
            return False
        created, _ = self.api.process_times(self.handle)
        _require(type(created) is int and created > 0,
                 'invalid_creation_time', 'process_unavailable')
        _require(self.process_instance == (self.pid, created),
                 'process_creation_time_changed', 'process_changed')
        code = self.api.exit_code(self.handle)
        _require(type(code) is int and 0 <= code <= 0xFFFFFFFF,
                 'invalid_exit_code', 'process_unavailable')
        return code == access.STILL_ACTIVE

    def _require_process_alive(self):
        _require(self.process_alive(), 'owned_process_exited', 'process_exited')
        return tuple(self.process_instance)  # process_alive compared this with the actual creation time.

    def _module_range(self, rva, size):
        _require(self.base and 0 <= rva and rva + size <= self.module_size,
                 'module_range_mismatch')

    def _resolve_battle_class(self):
        klass = self.reader.u64(self.base + self.layout.battle_class_slot_rva)
        if klass & 1:
            table = self.reader.pointer(self.base + self.layout.class_definition_table_rva)
            if not table:
                return 0
            klass = self.reader.pointer(table + self.layout.battle_type_index * 8)
        _require(klass == 0 or (klass % 8 == 0 and 0x10000 <= klass <= MAX_POINTER),
                 'invalid_class_pointer')
        return klass

    def _binding(self):
        klass = self._resolve_battle_class()
        if not klass:
            raise ResearchFailure('waiting_game_init', 'battle_class_uninitialized')
        if self._battle_class is None:
            self.reader.require_class(klass, 'BattleController', 'Torappu.Battle')
            self.reader.verify_fields(klass, self.layout.battle_field_count, self._battle_fields_contract)
            parent = self.reader.pointer(klass + CLASS_PARENT)
            self.reader.require_class(parent, 'SingletonMonoBehaviour`1', 'Torappu')
            self._battle_class = klass
        _require(klass == self._battle_class, 'battle_class_changed')
        parent = self.reader.pointer(klass + CLASS_PARENT)
        singleton_fields = self.reader.pointer(parent + CLASS_STATICS)
        clock_fields = self.reader.pointer(klass + CLASS_STATICS)
        if not singleton_fields or not clock_fields:
            raise ResearchFailure('waiting_game_init', 'static_storage_uninitialized')
        return klass, parent, singleton_fields, clock_fields

    def _observer_runtime_state(self):
        initialized, shutdown = self.reader.read(self.base + self.layout.runtime_init_flags_rva, 2)
        _require(initialized in (0, 1) and shutdown in (0, 1), 'invalid_runtime_init_flags')
        owner, depth = struct.unpack('<Qi', self.reader.read(self.base + self.layout.runtime_init_lock_rva, 12))
        count, = struct.unpack('<i', self.reader.read(self.base + self.layout.runtime_init_count_rva, 4))
        # The owner is a Baselib thread ID, not an address. Nonzero is busy.
        _require(depth >= 0, 'invalid_runtime_init_lock_depth')
        return initialized, shutdown, owner, depth, count

    def observer_boot_ready(self):
        """Wait for completed IL2CPP initialization and checked class/statics."""
        self.reader.reset_budget()
        self.observer_boot_reason = None
        self._require_process_alive()
        try:
            before = self._observer_runtime_state()
            initialized, shutdown, owner, depth, count = before
            if not initialized or shutdown or owner or depth or count <= 0:
                # Do not mistake a held lock or an in-progress shutdown for a
                # complete VM. A stable negative count outside either is bad
                # runtime state, not a normal initialization wait.
                if count < 0 and not shutdown and not owner and not depth:
                    _require(self._observer_runtime_state() != before, 'invalid_runtime_init_count')
                self.observer_boot_reason = 'runtime_init_pending'
                return False
            binding_ready = True
            try:
                self._binding()
            except ResearchFailure as exc:
                if (exc.status == 'unsupported_layout' and exc.reason == 'field_table_missing'
                        and self._battle_class is None):
                    # _binding has checked BattleController identity and its
                    # exact build's field count before discovering a null lazy
                    # fields table. Recheck that narrow condition; never turn
                    # populated-but-invalid metadata into a readiness wait.
                    klass = self._resolve_battle_class()
                    self.reader.require_class(klass, 'BattleController', 'Torappu.Battle')
                    count, = struct.unpack('<H', self.reader.read(klass + CLASS_FIELD_COUNT, 2))
                    _require(count == self.layout.battle_field_count,
                             'field_count_mismatch')
                    if self.reader.pointer(klass + CLASS_FIELDS):
                        self._binding()  # A table published meanwhile must pass every original check.
                    else:
                        binding_ready = False
                        self.observer_boot_reason = 'field_table_missing'
                elif exc.status == 'waiting_game_init':
                    binding_ready = False
                    self.observer_boot_reason = exc.reason
                else:
                    raise
            after = self._observer_runtime_state()
            if after != before:
                self.observer_boot_reason = 'runtime_init_changed'
            return binding_ready and after == before
        finally:
            self._require_process_alive()

    @staticmethod
    def _battle_fields(raw):
        return (struct.unpack_from('<Q', raw)[0], struct.unpack_from('<Q', raw, 0x10)[0],
                struct.unpack_from('<Q', raw, BATTLE_LOGGER)[0],
                struct.unpack_from('<Q', raw, BATTLE_LEVEL)[0],
                struct.unpack_from('<i', raw, BATTLE_STATE)[0])

    def _stage(self, level):
        """Keep optional stage evidence separate from the checked counter roots."""
        reader = self.reader
        try:
            klass = reader.pointer(level)
            reader.require_class(klass, 'LevelData', 'Torappu')
            reader.verify_fields(klass, 23, LEVEL_FIELDS)
            pointer_bytes = reader.read(level + LEVEL_ID, 8)
            pointer, = struct.unpack('<Q', pointer_bytes)
            guards = [(level, struct.pack('<Q', klass)), (level + LEVEL_ID, pointer_bytes)]
            if not pointer:
                return None, 'level_id_missing', guards
            header = reader.read(pointer, 0x14)
            reader.require_class(struct.unpack_from('<Q', header)[0], 'String', 'System')
            length, = struct.unpack_from('<i', header, 0x10)
            _require(0 < length <= 512, 'invalid_level_id_length')
            value = reader.read(pointer + 0x14, length * 2)
            try:
                stage_id = value.decode('utf-16-le', errors='strict')
            except UnicodeDecodeError:
                raise ResearchFailure('unsupported_layout', 'invalid_level_id_utf16') from None
            guards.extend(((pointer, header), (pointer + 0x14, value)))
            return stage_id, None, guards
        except ResearchFailure as error:
            return None, error.reason, []
        except access.ApiFailure:
            return None, 'level_id_read_failed', []

    def _pause(self, raw, clock_fields):
        # Stock get_isPaused (RVA 0x6714B0) negates ListSet.IsEmpty through
        # EnableStateWithKey<BattlePauseKey>. Delegate overrides remain unknown.
        reader = self.reader
        try:
            override_address = clock_fields + self.layout.pause_getter[1]
            override_bytes = reader.read(override_address, 8)
            guards = [(override_address, override_bytes)]
            if struct.unpack('<Q', override_bytes)[0]:
                return None, None, 'pause_getter_override_present', guards
            wrapper, = struct.unpack_from('<Q', raw, BATTLE_PAUSE)
            if not wrapper:
                return None, None, 'pause_state_missing', guards
            klass = reader.pointer(wrapper)
            wrapper_class = klass
            reader.require_class(klass, 'EnableStateWithKey`1', 'Torappu')
            reader.verify_fields(klass, 1, PAUSE_FIELDS)
            set_bytes = reader.read(wrapper + 0x10, 8)
            key_set, = struct.unpack('<Q', set_bytes)
            _require(key_set != 0, 'pause_key_set_missing')
            klass = reader.pointer(key_set)
            set_class = klass
            reader.require_class(klass, 'ListSet`1', 'Torappu')
            reader.verify_fields(klass, 1, KEY_SET_FIELDS)
            list_bytes = reader.read(key_set + 0x10, 8)
            key_list, = struct.unpack('<Q', list_bytes)
            _require(key_list != 0, 'pause_key_list_missing')
            klass = reader.pointer(key_list)
            list_class = klass
            reader.require_class(klass, 'List`1', 'System.Collections.Generic')
            reader.verify_fields(klass, 6, KEY_LIST_FIELDS)
            count_bytes = reader.read(key_list + 0x18, 8)
            count, _version = struct.unpack('<ii', count_bytes)
            _require(0 <= count <= 128, 'invalid_pause_key_count')
            guards.extend(((wrapper, struct.pack('<Q', wrapper_class)),
                           (key_set, struct.pack('<Q', set_class)),
                           (key_list, struct.pack('<Q', list_class)),
                           (wrapper + 0x10, set_bytes), (key_set + 0x10, list_bytes),
                           (key_list + 0x18, count_bytes)))
            return count > 0, count, None, guards
        except ResearchFailure as error:
            return None, None, error.reason, []
        except access.ApiFailure:
            return None, None, 'pause_state_read_failed', []

    def _metadata(self, raw, level, state, clock_fields):
        stage_id, stage_reason, guards = self._stage(level)
        paused, pause_count, pause_reason, pause_guards = self._pause(raw, clock_fields)
        guards.extend(pause_guards)
        result, speed = struct.unpack_from('<ii', raw, BATTLE_RESULT)
        slow = raw[BATTLE_SLOW_FLAG]
        speed_reason = None
        try:
            override_address = clock_fields + self.layout.speed_getter[1]
            override = self.reader.read(override_address, 8)
            guards.append((override_address, override))
            if struct.unpack('<Q', override)[0]:
                speed_reason = 'speed_getter_override_present'
        except (ResearchFailure, access.ApiFailure):
            speed_reason = 'speed_override_read_failed'
        if speed not in SPEED_NAMES or slow not in (0, 1):
            speed_reason = 'invalid_speed_field'
        effective_speed = None if speed_reason else (0 if slow else speed)
        outcome = {1: 'victory', 2: 'defeat'}.get(result) if state == 3 else None
        outcome_reason = None if outcome else (
            'battle_not_finished' if state != 3 else 'result_not_yet' if result == 0
            else 'unrecognized_result')
        origin_scale, = struct.unpack_from('<f', raw, BATTLE_ORIGIN_TIME_SCALE)
        origin_reason = None
        if not math.isfinite(origin_scale) or origin_scale < 0:
            origin_scale, origin_reason = None, 'invalid_origin_time_scale'
        metadata = {
            'stage_id': stage_id, 'stage_status': 'available' if stage_id else 'unavailable',
            'stage_reason': stage_reason, 'battle_state_name': STATE_NAMES[state],
            'battle_result': result, 'outcome': outcome, 'outcome_reason': outcome_reason,
            'speed_level_raw': speed, 'speed_level': effective_speed,
            'speed_name': SPEED_NAMES.get(effective_speed),
            'slow_motion_override': bool(slow) if slow in (0, 1) else None,
            'speed_status': 'unavailable' if speed_reason else 'available',
            'speed_reason': speed_reason, 'paused': paused, 'pause_key_count': pause_count,
            'pause_status': 'unavailable' if pause_reason else 'available',
            'pause_reason': pause_reason, 'origin_time_scale': origin_scale,
            'origin_time_scale_reason': origin_reason,
        }
        return metadata, guards

    def _read_sample(self, extra_reader, idle_reader):
        reader = self.reader
        klass, parent, singleton_fields, clock_fields = self._binding()
        battle = reader.pointer(singleton_fields)
        context = {'class_definition_table_slot': self.base + self.layout.class_definition_table_rva,
                   'pc_runtime_layout': self.layout}
        if not battle:
            extra = {}
            if idle_reader is not None:
                extra = idle_reader(reader.read_optional, context)
            _require(type(extra) is dict and not extra.keys() & {'status', 'reason', 'research_only'},
                     'invalid_idle_sample')
            # A null singleton ends a battle only after its complete binding
            # still agrees. Initialization/rebinding can cross this poll.
            after_class = self._resolve_battle_class()
            after_parent = reader.pointer(klass + CLASS_PARENT)
            after_singleton_fields = reader.pointer(parent + CLASS_STATICS)
            after_clock_fields = reader.pointer(klass + CLASS_STATICS)
            after_battle = reader.pointer(singleton_fields)
            if not (after_class == klass and after_parent == parent and
                    after_singleton_fields == singleton_fields and
                    after_clock_fields == clock_fields and after_battle == 0):
                raise ResearchFailure('sample_retry', 'frame_or_lifecycle_changed',
                                      {'native_window': {'attempts': 1, 'idle_binding': 1}})
            self._identity = self._last_clock = None
            return {'status': 'waiting_for_battle', 'reason': 'singleton_is_null',
                    'research_only': True, **extra}
        window_start = time.perf_counter_ns()
        start_calls = reader.calls
        clock_before = reader.read(clock_fields + CLOCK_FRAME, 12)
        raw = reader.read(battle, BATTLE_READ_SIZE)
        actual_class, native, logger, level, state = self._battle_fields(raw)
        # A mismatch here discards the whole frame, so record what was actually
        # seen. A bare reason cannot tell a torn-down singleton (class 0), a
        # slot taken over by another battle, or a valid class with bad state.
        _require(actual_class == klass, 'battle_object_class_mismatch', diagnostic={
            'actual_class': actual_class, 'expected_class': klass,
            'battle': battle, 'state': state, 'native': native,
            'logger': logger, 'level': level,
            'singleton_fields': singleton_fields, 'clock_fields': clock_fields,
        })
        if state not in (2, 3) or not native or not logger or not level:
            self._identity = self._last_clock = None
            raise ResearchFailure('battle_not_ready', 'battle_roots_not_ready')
        metadata, metadata_guards = self._metadata(raw, level, state, clock_fields)
        logger_raw = reader.read(logger, 0x40)
        logger_class = struct.unpack_from('<Q', logger_raw)[0]
        reader.require_class(logger_class, 'BattleLogger', 'Torappu.Battle')
        reader.verify_fields(logger_class, 46, LOGGER_FIELDS)
        _require(struct.unpack_from('<Q', logger_raw, LOGGER_CONTROLLER)[0] == battle,
                 'logger_owner_mismatch')
        stats = struct.unpack_from('<Q', logger_raw, LOGGER_STATS)[0]
        if not stats:
            raise ResearchFailure('battle_not_ready', 'battle_stats_missing')
        stats_raw = reader.read(stats, STATS_TOTAL_DAMAGE + 4)
        stats_class = struct.unpack_from('<Q', stats_raw)[0]
        reader.require_class(stats_class, 'BattleStats', '')
        reader.verify_fields(stats_class, 44, STATS_FIELDS)
        heal, damage = struct.unpack_from('<ff', stats_raw, STATS_TOTAL_HEAL)
        _require(all(math.isfinite(value) and abs(value) <= 1e15 for value in (heal, damage)),
                 'invalid_aggregate_counter')
        frame, fixed_time = struct.unpack('<Iq', clock_before)
        game_time = fixed_time / (1 << 32)
        _require(0 <= game_time <= 864000, 'invalid_logic_clock')
        extra = {}
        crossed_before_enrichment = False

        def clock_already_crossed():
            # This checkpoint can only veto work. Never use it instead of the
            # closing guard, even if the original clock later reappears.
            nonlocal crossed_before_enrichment
            try:
                current = reader.read_optional(clock_fields + CLOCK_FRAME, len(clock_before))
            except ResearchFailure as error:
                # Keep the original optional-reader and closing budgets. No
                # remaining budget means no early verdict, not a bad layout.
                if error.reason != 'optional_read_budget_exhausted':
                    raise
            else:
                if current != clock_before:
                    crossed_before_enrichment = True
            return crossed_before_enrichment

        optional_start = time.perf_counter_ns()
        before_optional = reader.calls
        if extra_reader is not None:
            extra = extra_reader(reader.read_optional, {**context, 'clock_already_crossed': clock_already_crossed,
                                              'battle_controller': battle, 'battle_native': native,
                                              'battle_state': state, 'battle_logger': logger,
                                              'battle_stats': stats, 'level_data': level, 'frame': frame,
                                              'game_time': game_time,
                                              'stage_id': metadata['stage_id'],
                                              'stage_status': metadata['stage_status'],
                                              'game_assembly_range': (self.base, self.module_size)})
            _require(type(extra) is dict, 'invalid_extra_sample')
        optional_ns = time.perf_counter_ns() - optional_start
        optional_calls = reader.calls - before_optional
        # Every mutable source used above is re-read inside the same logic-clock bracket.
        after_raw = reader.read(battle, BATTLE_READ_SIZE)
        after_logger = reader.read(logger, 0x40)
        after_stats = reader.read(stats, 8)
        after_counters = reader.read(stats + STATS_TOTAL_HEAL, 8)
        after_singleton = reader.pointer(singleton_fields)
        after_class = self._resolve_battle_class()
        after_parent = reader.pointer(klass + CLASS_PARENT)
        after_singleton_fields = reader.pointer(parent + CLASS_STATICS)
        after_clock_fields = reader.pointer(klass + CLASS_STATICS)
        metadata_unchanged = all(reader.read(address, len(expected)) == expected
                                 for address, expected in metadata_guards)
        clock_after = reader.read(clock_fields + CLOCK_FRAME, 12)
        # Preserve all closing predicates. Several can change together, e.g.
        # frame and counters. Never infer a sole cause from the first mismatch.
        after_fields = self._battle_fields(after_raw)
        clock_ok = not crossed_before_enrichment and clock_after == clock_before
        binding_ok = (after_singleton == battle and after_class == klass and after_parent == parent
                      and after_singleton_fields == singleton_fields and after_clock_fields == clock_fields)
        roots_ok = after_fields[:4] == (actual_class, native, logger, level)
        state_ok = (after_fields[4] == state and after_raw[BATTLE_STATE:BATTLE_SLOW_FLAG + 1]
                    == raw[BATTLE_STATE:BATTLE_SLOW_FLAG + 1]
                    and after_raw[BATTLE_PAUSE:BATTLE_READ_SIZE] == raw[BATTLE_PAUSE:BATTLE_READ_SIZE])
        logger_ok = after_logger == logger_raw
        stats_ok = after_stats == stats_raw[:8]
        counters_ok = after_counters == stats_raw[STATS_TOTAL_HEAL:STATS_TOTAL_DAMAGE + 4]
        if not (clock_ok and binding_ok and roots_ok and state_ok and metadata_unchanged
                and logger_ok and stats_ok and counters_ok):
            window = dict(attempts=1, window_us=(time.perf_counter_ns() - window_start) // 1000,
                          optional_us=optional_ns // 1000, reads=reader.calls - start_calls,
                          optional_reads=optional_calls)
            if crossed_before_enrichment:
                window['skipped_enrichment'] = 1
                if extra.get('skipped_presence'):
                    window['skipped_presence'] = 1
            for name, same in (('clock', clock_ok), ('binding', binding_ok), ('roots', roots_ok),
                               ('state', state_ok), ('metadata', metadata_unchanged),
                               ('logger', logger_ok), ('stats', stats_ok), ('counters', counters_ok)):
                if not same:
                    window[name] = 1
            for name in ('actor_rows', 'presence', 'enemies', 'game_flow', 'stage_spawns', 'actions'):
                if extra.get(name + '_status') not in (None, 'not_requested'):
                    window['with_' + name] = 1
            raise ResearchFailure('sample_retry', 'frame_or_lifecycle_changed', {'native_window': window})
        identity = (battle, native, logger, stats, level)
        identity_changed = identity != self._identity
        self._serial = self.battle_serial_for(identity, frame, fixed_time, metadata['stage_id'])
        self._identity, self._last_clock = identity, (frame, fixed_time)
        if identity_changed or metadata['stage_id'] is not None:
            self._stage_id = metadata['stage_id']
        sample = {'battle_serial': self._serial, 'frame': frame, 'game_time': game_time,
                  'battle_state': state, 'total_damage': damage, 'total_heal': heal,
                  'verbose_recorder_present': bool(struct.unpack_from('<Q', logger_raw, LOGGER_VERBOSE)[0])}
        root_names = ('controller', 'native', 'logger', 'stats', 'level')
        after_identity = (after_singleton, after_fields[1], after_fields[2],
                          struct.unpack_from('<Q', after_logger, LOGGER_STATS)[0], after_fields[3])
        after_frame, after_fixed = struct.unpack('<Iq', clock_after)
        sample['native_window_guard'] = dict(version=1, source='native_pc_guarded_read',
            source_build=self.build['source_build'], battle_serial=self._serial,
            before=dict(native_identity={key: hex(value) for key, value in zip(root_names, identity)},
                        frame=frame, native_fixed_time=str(fixed_time), stage_id=metadata['stage_id']),
            after=dict(native_identity={key: hex(value) for key, value in zip(root_names, after_identity)},
                       frame=after_frame, native_fixed_time=str(after_fixed), stage_id=metadata['stage_id']))
        sample.update(metadata)
        _require(not sample.keys() & extra.keys(), 'reserved_extra_field')
        sample.update(extra)
        return {'status': 'sample_available', 'research_only': True,
                'sample': sample, 'limitations': list(LIMITATIONS)}

    def sample(self, extra_reader=None, *, idle_reader=None):
        if self.handle is None:
            return {'status': 'closed', 'reason': 'probe_is_closed', 'research_only': True}
        self.reader.reset_budget()
        started = time.monotonic()
        try:
            birth_before = self._require_process_alive()
            try:
                report = self._read_sample(extra_reader, idle_reader)
            finally:
                birth_after = self._require_process_alive()
            if report['status'] == 'sample_available':
                report['sample']['native_window_guard'].update(
                    process_instance_before=list(birth_before), process_instance_after=list(birth_after))
        except ResearchFailure as error:
            report = {'status': error.status, 'reason': error.reason, 'research_only': True}
            if error.diagnostic is not None:
                report['diagnostic'] = error.diagnostic
        except access.ApiFailure as error:
            report = {'status': 'read_failed', 'reason': 'windows_api_failed',
                      'diagnostic': error.diagnostic(), 'research_only': True}
        finished = time.monotonic()
        report['acquisition'] = {'started_monotonic': started, 'finished_monotonic': finished,
                                 'duration_ms': (finished - started) * 1000}
        return report

    def close(self):
        if self.handle is not None:
            self.api.close(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
