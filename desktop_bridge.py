"""Private versioned stdio JSON Lines adapter for the native WPF client.

Python alone owns collection, ADB, metrics and archives. No Tk imports.
--offline is an explicit device-free acceptance boundary, never fallback.
"""
from __future__ import annotations
import argparse
import base64
from collections import deque
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
import math
import re
import os
from pathlib import Path
import queue
import socket
import sys
import threading
from concurrent.futures import Future, wait as wait_futures
import time
import traceback
from uuid import uuid4

from atomic_hp import MAX_FRAMES
from autochess_context import (NATIVE_AUTOCHESS_CHARACTER_COUNTERS, NATIVE_AUTOCHESS_CHARACTER_LABEL,
                               native_local_player as _native_local_player, valid_player_uid)
from battle_history import BattleHistory, HistoryResult
from battle_lifecycle import (BattleRuntime, MappingRetry, NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED,
                              autochess_scene)
from battle_share import (AUTOCHESS_SNAPSHOT_NOTE, json_bytes, record_display, record_statistics,
                         write_export)
from collection_failures import can_contain_feature_failure
from collection_session import (CollectionSession, DEFAULT_FRIDA_REMOTE, WAITING_GAME_INIT, WAITING_OBSERVER,
                                AndroidObserverStartupTerminated, HISTORY_NOTICE_FAILED)
from collector import BattleChanged, NativeClockBusy, ProcessChanged, SampleUnavailable, SnapshotGap, ROOT
from connection import (PC_EVENT_BACKENDS, ConnectionConfig, ConnectionConfigStore, ConnectionDiagnostics,
                        DetectionStatus, detect_instances, native_event_feed_path, resolve_configured,
                        event_queue_memory_mib, event_queue_memory_argument)
from desktop_audit import (CAPTURE_STALE_REPORT_PERIOD, DesktopCaptureJournal, NATIVE_HOOK_STARTUP_EVENTS,
                            NATIVE_HOOK_STARTUP_OVERFLOW, sanitize_native_hook_startup, sanitize_native_window)
from event_capture import CaptureRetry
from event_probe import (BarrierBusy, CallbackBusyMark, NATIVE_PC_CONTRACT, ObserverReadRetry, ObserverStatus,
                         atomic_hp_settlement_capability, barrier_failure_context, probe_cursor_lifetime)
from frida_provision import ensure_frida_endpoint, keep_frida_endpoint
from layout_store import LayoutStore, GuiGeometry, HudPlacement, HudStyle
from log_context import LogContext
from metrics import observation_age, TimingWindow, timing_batch
from native_pc.event_source import PcEventSource, PcEventSourceCleanupError
from panel_model import (Category, EventAvailability, PanelConfig, Ranking, RateBasis, detail_rates,
                         live_damage_rates, observed_live_damage_rate, observed_live_damage_total,
                         observer_wait_hint, panel_statistics, player_resource_gap, render_panel,
                         rows_from_statistics, settled_boss_damage_rates, team_status, format_compact)
import stage_names
from game_assets import current as game_assets, display_enemies, display_statistics
from snapshot_adapter import FrameMismatch, PairMismatch

PROTOCOL_VERSION = 1
MAX_MESSAGE = 32 * 1024 * 1024
BRIDGE_SLOW_PHASE_SECONDS = .5
BRIDGE_EVENT_LIMIT = 32
BRIDGE_EVENT_BUDGET = .025
# Shared by both diagnostic writers. Leave time for the snapshot and the
# final stdio response before BridgeClient's five-second quit deadline.
BRIDGE_JOURNAL_CLOSE_SECONDS = 4.6
# This additional budget starts only after the reply has left stdout.
# It fits inside the separate ten-second process exit wait.
BRIDGE_JOURNAL_EXIT_SECONDS = 3.

COLLECTION_PERIOD = .2
COLLECTION_MIN_REST = .05
CAPTURE_STALE_SECONDS = 2.
NATIVE_BUSY_ATTEMPTS = 3
NATIVE_BUSY_BUDGET = .04
NATIVE_BUSY_REST = .005
CONNECTION_ACTION_REQUIRED_CODES = frozenset((
    'native_permission_denied', 'native_root_required', 'native_unsupported_build',
    'android_build_unsupported', 'android_loaded_build_mismatch', AndroidObserverStartupTerminated.code,
))
BRIDGE_COMMANDS = frozenset((
    'hello', 'snapshot', 'save_status', 'quit', 'detect', 'rescan', 'panel_add', 'panel_duplicate',
    'panel_update', 'panel_delete', 'theme', 'number_units', 'hud_style', 'placement',
    'history_refresh', 'history_select', 'history_config', 'export', 'connection_apply',
    'multiplayer_enabled', 'debug_mode', 'performance_diagnostics', 'event_pause', 'event_queue_memory',
))
BRIDGE_KEY_COMMANDS = frozenset(('hello', 'connection_apply', 'rescan', 'history_refresh', 'quit', 'debug_mode', 'event_pause'))
PC_STARTUP_KEY_EVENTS = frozenset(('target_selected', 'loader_submitted', 'loader_completed', 'target_unavailable')) | NATIVE_HOOK_STARTUP_EVENTS
PC_STARTUP_KEY_STATES = frozenset(('waiting_for_process', 'ready', 'failed', 'process_failed', 'cleanup_pending'))


def _pc_capture_interceptor(config):
    # Only the native backend can select a cooperative file. A saved feed
    # may remain in the config during a one-off Frida launch.
    if config.platform == 'native_pc':
        if config.native_pc_event_backend == 'frida':
            return 'frida'
        if config.native_pc_event_backend == 'native' and not config.native_pc_event_feed:
            return 'arkpie'
    return None


def _write_diagnostic_event(category, event):
    try:
        sys.stderr.write(f'[{category}] ' + json.dumps(event, ensure_ascii=False, separators=(',', ':')) + '\n')
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def event_label(status, error=None):
    if status == WAITING_OBSERVER:
        return '等待恢复详细统计 · ' + observer_wait_hint(error)
    labels = {'recording': '事件观察中 · 护盾仅含观察区间',
              'ready': '观察者已就绪 · 等待战斗样本', 'attaching': '正在挂载事件观察',
              WAITING_GAME_INIT: '等待游戏初始化',
              'gap': '事件中断 · 伤害/治疗快照继续',
              'failed': '事件不可用 · 使用伤害/治疗快照',
              'incompatible': '观察者与游戏版本不兼容 · 使用伤害/治疗快照',
              'stopped': '观察者已停止 · 使用伤害/治疗快照',
              'disabled': '事件已关闭 · 使用伤害/治疗快照',
              'unavailable': '事件关闭或不可用 · 使用伤害/治疗快照',
              'finished': '事件观察结束 · 保留已覆盖区间'}
    labels['snapshot_only'] = 'PC 累计快照 · 逐事件不可用'
    return labels.get(status, '等待事件能力诊断') + (f'（{error}）' if error else '')


def _ordinary_clock_point(sample, *, include_transitions=False):
    if (not isinstance(sample, dict) or type(sample.get('state')) is not int or sample['state'] != 2
            or type(sample.get('speed')) is not int
            or sample['speed'] not in ((0, 1, 2) if include_transitions else (2,))
            or sample.get('paused') is not False):
        return None
    metadata = sample.get('battle_metadata')
    stage = metadata.get('stage_id') if isinstance(metadata, dict) else None
    if (not isinstance(stage, str) or not stage.strip() or 'AUTOCHESS' in stage.upper()
            or metadata.get('platform') != 'native_pc'):
        return None
    session, frame, when = sample.get('session'), sample.get('frame'), sample.get('observed_at')
    if (not isinstance(session, str) or not session or type(frame) is not int or frame < 0
            or type(when) not in (int, float) or not math.isfinite(when)):
        return None
    return session, stage, frame, when


def _ordinary_retry_target(previous, current, error):
    """Start-to-start spacing for a rejected ordinary double-speed frame.

    Only a pacing hint. Never authorize an attempt or predict a valid tick.
    At 2x the 30 Hz logic clock advances about once per 16.7 ms of wall time.
    A later crossing in the read means the opening was earlier in that tick.
    Aim progressively further into the next tick to avoid the same collision.
    """
    # Prefer two consecutive accepted points of the same ordinary battle.
    if previous is None or current is None or previous[:2] != current[:2]:
        return None
    elapsed = current[3] - previous[3]
    if not (elapsed > 0 and 55 <= (current[2] - previous[2]) / elapsed <= 65):
        return None
    return _ordinary_crossing_delay(error)


NATIVE_WAKE_MARGIN = .002


def _record_ordinary_progress(points, previous, current):
    """Keep only adjacent accepted points, never a sample or game object."""
    if not points or points[-1] != previous or not current or not previous or previous[:2] != current[:2]:
        points.clear()
    else:
        elapsed = current[3] - previous[3]
        frames = current[2] - previous[2]
        if not (0 < elapsed <= CAPTURE_STALE_SECONDS and frames > 0
                and abs(frames / 60 - elapsed) <= 1 / 60 + NATIVE_WAKE_MARGIN):
            points.clear()
    if current:
        points.append(current)


def _phase_is_stable(points, current, horizon):
    # The accepted endpoints quantize progress to whole frames. Project
    # both measured drift and one frame of uncertainty over this retry
    # horizon; if either could swamp the wake margin, keep normal pacing.
    if len(points) < 2 or points[-1] != current or not 0 < horizon <= 2 * COLLECTION_PERIOD + NATIVE_BUSY_BUDGET:
        return False
    first = points[0]
    elapsed = current[3] - first[3]
    drift = abs((current[2] - first[2]) / 60 - elapsed)
    return elapsed > 0 and (drift + 1 / 60) * horizon <= NATIVE_WAKE_MARGIN * elapsed


def _avoid_repeated_phase(starts, earliest, planned):
    """Move a colliding retry into the largest available gap of a 60 Hz tick.

    No extra wait and no predicted frame is accepted as evidence. A shift
    smaller than the existing wake margin cannot reliably separate starts.
    """
    if earliest >= planned:
        return planned
    tick = 1 / 60
    phases = sorted((planned - start) % tick for start in starts)
    if min(phases[0], tick - phases[-1]) > NATIVE_WAKE_MARGIN:
        return planned
    # Work backwards from the nominal start, for at most one tick. The
    # endpoints of the allowed interval and gap centres contain the optimum.
    width = min(tick, planned - earliest)
    boundaries = [phases[-1] - tick, *phases, phases[0] + tick]
    best, clearance = 0., min(phases[0], tick - phases[-1])
    for left, right in zip(boundaries, boundaries[1:]):
        if left >= width:
            break
        shift = min(width, (left + right) / 2)
        room = min(shift - left, right - shift)
        if shift > 0 and room > clearance:
            best, clearance = shift, room
    return planned - best if clearance > NATIVE_WAKE_MARGIN else planned


@dataclass(frozen=True)
class _OrdinaryMisses:
    owner: tuple
    sequence: int
    point: tuple
    burst: float
    starts: tuple
    original_retry: float | None = None

    def matches(self, owner, sequence, point):
        return (self.point == point and self.sequence == sequence and self.owner[0] == owner[0]
                and all(a is b for a, b in zip(self.owner[1:], owner[1:])))


def _ordinary_opening_progress(sample, started, error):
    """Use measured progress while waiting for the first two fast samples.

    A fresh, scope-checked event mark precedes the rejected independent
    observation. Its clock can guide spacing, never acceptance. Compare it
    with the last accepted sample on the worker's monotonic clock. Avoid
    inferring a rate from the few milliseconds between retries.
    """
    opening = getattr(error.__cause__, 'ordinary_retry_clock', None)
    if type(opening) is not tuple or len(opening) != 3:
        return None
    point = _ordinary_clock_point(sample, include_transitions=True)
    session, stage, frame = opening
    if (point is None or not isinstance(session, str) or not session
            or sample.get('native_session') != session or point[1] != stage or type(frame) is not int):
        return None
    anchor = sample.get('captured_monotonic')
    if type(anchor) not in (int, float) or not math.isfinite(anchor):
        return None
    elapsed = started - anchor
    delta = frame - point[2]
    # Require one full refresh period of frame progress. A single coarse
    # monotonic tick can otherwise make a short, slower interval look fast.
    if not (delta >= COLLECTION_PERIOD * 60 and 0 < elapsed <= CAPTURE_STALE_SECONDS
            and 55 * elapsed <= delta <= 65 * elapsed):
        return None
    return delta, elapsed


def _ordinary_crossing_delay(error):
    tick = 1 / 60
    cause = error.__cause__
    if isinstance(cause, NativeClockBusy) and cause.__cause__ is None:
        window = sanitize_native_window(getattr(cause, 'native_window', None))
        if (window and window['attempts'] == 1 and window.get('clock') == 1
                and not any(window.get(key) for key in (
                    'state', 'roots', 'binding', 'metadata', 'logger', 'stats', 'idle_binding'))):
            return tick * 1.5
    if not isinstance(cause, BarrierBusy) or cause.__cause__ is not None:
        return None
    failure = getattr(cause, 'window_failure', None)
    if not isinstance(failure, dict):
        return None
    before, snapshot = failure.get('before'), failure.get('snapshot')
    if (not isinstance(before, dict) or not isinstance(snapshot, dict)
            or type(before.get('frame')) is not int or type(snapshot.get('frame')) is not int):
        return None
    if failure.get('stage') == 'ordinary_opening' and snapshot['frame'] == before['frame'] + 1:
        return tick * 1.25
    if failure.get('stage') == 'guarded_events' and snapshot['frame'] == before['frame']:
        after = failure.get('after')
        if (isinstance(after, dict) and type(after.get('frame')) is int
                and after['frame'] == before['frame'] + 1
                and all(type(before.get(key)) is int and type(after.get(key)) is int
                        and before[key] == after[key]
                        for key in ('native_generation', 'damage_settlement_scope'))):
            return tick * (1 + 2 / 3)
    return None


def _wait_for_native_retry(stop, delay):
    # Event.wait(5 ms) can cost a full 15.6 ms scheduler tick. On Windows
    # CPython 3.11+ sleep uses a waitable timer. Keep cancellation responsive
    # without spinning or changing the machine's timer resolution.
    until = time.perf_counter() + delay
    while not stop.is_set():
        try:
            time.sleep(min(delay, NATIVE_BUSY_REST))
        except OSError:
            stop.wait(delay)
            return
        if delay <= NATIVE_BUSY_REST:
            return
        delay = until - time.perf_counter()
        if delay <= 0:
            return


def _wait_for_native_cadence(stop, started):
    """Pace an accepted sample on the same high-resolution clock as its next read."""
    now = time.perf_counter()
    due = max(started + COLLECTION_PERIOD, now + COLLECTION_MIN_REST)
    # Event.wait can run a Windows timer tick (~15.6 ms) late. Keep the
    # bulk cancellable, then wait out only the residual, without spinning.
    bulk = due - now - .016
    if bulk > 0 and stop.wait(bulk):
        return
    remaining = due - time.perf_counter()
    if remaining > 0:
        _wait_for_native_retry(stop, remaining)


def _native_clock_busy(error):
    """Only typed acquisition evidence qualifies; messages and RPC retries do not."""
    leaf_busy = False
    seen = set()
    while error is not None and id(error) not in seen and len(seen) < 16:
        seen.add(id(error))
        if isinstance(error, (MappingRetry, SnapshotGap, BattleChanged)):
            return False
        if not isinstance(error, (CaptureRetry, ObserverReadRetry, BarrierBusy, NativeClockBusy)):
            return False
        # A native mark with active callbacks is a typed fence rejection.
        # Generic ObserverReadRetry still has no such acquisition proof.
        leaf_busy = isinstance(error, (BarrierBusy, CallbackBusyMark, NativeClockBusy))
        error = error.__cause__
    return leaf_busy and error is None


def team_totals(statistics):
    """Whole-team metric strip. Unknown rows stay None; no partial sum is shown as a total."""
    rows = (statistics or {}).get('rows') or {}
    result = {}
    for key in ('damage', 'healing', 'shield_absorbed'):
        values = [row.get(key) for row in rows.values()]
        result[key] = (sum(values) if values and all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in values) else None)
    return result


DESKTOP_PER_HIT_LIMIT = 20000


def _atomic_hp_contact(observation):
    """First observed positive counter, independent of ACK and per-hit logs."""
    if observation.kind != 'sample' or not isinstance(observation.sample, dict):
        return None
    sample = observation.sample
    damage = sample.get('sum_damage')
    if type(damage) not in (float, int) or not 0 < damage < math.inf:
        return None
    evidence = observation.events
    mark = evidence.get('after') if isinstance(evidence, dict) else None
    capability = atomic_hp_settlement_capability(mark)
    if capability not in (5, 7, 8) or type(mark.get('atomic_source_reference_ready')) is not bool:
        return None
    frame, observed = sample.get('frame'), sample.get('observed_at')
    if (type(frame) is not int or frame < 0 or type(observed) not in (int, float)
            or not 0 < observed < 253402300800):
        return None
    return dict(generation=observation.generation, frame=frame, observed_at_ms=math.ceil(observed * 1000),
                capability=capability, source_reference_ready=mark['atomic_source_reference_ready'])


_SHIELD_TOTAL_REASONS = ('platform_unverified', 'readiness_unavailable', 'entry_unavailable', 'entry_nonzero',
 'identity_changed', 'clock_changed', 'tail_missing', 'tail_order', 'hotfix_unverified',
 'virtual_unverified', 'receiver_changed', 'unbound_block', 'unsupported_block', 'block_unclosed',
 'assign_missing', 'assignment_changed', 'aggregate_changed', 'raw_overflow', 'layer_mismatch',
 'writer_observed', 'action_unverified', 'capture_unavailable', 'capacity', 'unbound_original')
_SHIELD_CHAIN_HELPER_ROLES = ('list_get_enumerator', 'forward_move_next', 'list_get_current',
 'forward_dispose', 'list_forward_dispose', 'buff_context', 'container_context', 'controller_context',
 'buff_owner', 'container_owner', 'buff_source', 'buff_uid', 'buff_finished_or_disabled',
 'buff_is_finished', 'buff_is_enabled', 'container_valid', 'target_alive', 'target_root_tile',
 'state_running', 'state_contains', 'context_begin', 'context_set_buff', 'context_set_source', 'context_set_target',
 'context_set_tile', 'buff_update_enabled', 'mark_clear_derived', 'target_attributes', 'attribute_remove',
 'attribute_mask', 'abnormal_flag', 'abnormal_immune', 'abnormal_combo', 'abnormal_combo_immune')
_SHIELD_TOTAL_STAGES = ('apply', 'unit', 'entity', 'sp', 'buff_container', 'buff', 'block', 'assign', 'mode_pre',
 'mode_finalize', 'cancel', 'getter', 'animator', 'action_util', 'action_dispatch', 'lua', 'constructor',
 'assign_modifier', 'emit', 'block_damage_observer', 'block_container', 'block_buff', 'buff_finish',
 'buff_actions', 'buff_core', 'buff_valid', 'context_snapshot', 'context_modifier', 'context_dispose',
 'effect', 'effect_direction', 'effect_ignore', 'effect_animator', 'finish_execute', 'buff_mark',
 'container_check_finished', 'container_remove_finished', 'container_finish', 'unknown_action_execute') + _SHIELD_CHAIN_HELPER_ROLES

_SHIELD_IDENTITY_CAUSES = ('opening_anchor', 'return_anchor', 'apply_virtual', 'ignore_for_sp',
 'shared_flags', 'ignore_miss', 'ignore_cancel', 'modifier_pointer', 'clock_scope', 'anchor_missing',
 'source_pointer', 'target_pointer', 'source_uid', 'target_uid', 'source_cached_uid', 'target_cached_uid',
 'source_unity_invalid', 'source_null', 'source_evidence_unavailable', 'source_class', 'target_class',
 'source_id', 'source_character_uid', 'target_id', 'target_type', 'damage_type')

_SHIELD_TRACE_ROLES = ('apply', 'buff', 'block', 'assign', 'entity', 'unit', 'sp', 'buff_container', 'container_getter',
 'mode_pre', 'mode_finalize', 'cancel', 'getter', 'animator', 'action_util', 'unknown_action_util',
 'lua', 'constructor', 'assign_modifier', 'reset_action', 'action_dispatch', 'block_damage_observer',
 'block_container', 'block_buff', 'buff_finish', 'buff_actions', 'buff_core', 'buff_valid',
 'context_snapshot', 'context_modifier', 'context_dispose', 'effect', 'effect_direction', 'effect_ignore',
 'effect_animator', 'finish_execute', 'buff_mark', 'container_check_finished',
 'container_remove_finished', 'container_finish', 'unknown_action_execute') + _SHIELD_CHAIN_HELPER_ROLES
_SHIELD_TRACE_FIELDS = {'aliases': ['receiver', 'modifier', 'snapshot', 'node', 'blackboard', 'buff', 'source', 'target',
             'returned', 'array', 'context', 'action_data', 'comparer'],
 'boolean_map': ['hotfixes'],
 'bounded_integer': {'array_count': [0, 64], 'slot': [0, 65535]},
 'byte': ['return_al', 'mode_dynamic', 'mode_negative', 'mode_fixed', 'filter_damage', 'show_number',
          'use_source', 'filter_apply', 'ignore_for_sp', 'action_use_special_source'],
 'class_indices64': ['node_classes'],
 'finite_number': ['dynamic_value', 'fixed_value', 'predicate_value'],
 'int32': ['type', 'target_type', 'delta_type', 'cancel', 'action_target_type', 'event_code',
           'action_buff_owner', 'action_special_source', 'state_id'],
 'nullable_class_index': ['node_class_index', 'receiver_class_index', 'source_class_index', 'target_class_index',
                          'comparer_class_index'],
 'signed64_decimal': ['value_bits', 'extra_bits', 'resource_bits', 'absorbed_bits', 'fixed_time_bits', 'return_bits'],
 'text200': ['predicate_key', 'source_id', 'target_id', 'buff_key'],
 'unsigned32': ['cached_source_uid', 'cached_target_uid', 'source_uid', 'target_uid', 'flags', 'ignore_miss', 'ignore_cancel',
                'source_type', 'damage_mask', 'apply_filter', 'clock_frame', 'apply_way',
                'source_character_uid', 'execute_rva', 'virtual_rva', 'action_flags', 'buff_uid', 'return_u32']}
_SHIELD_TRACE_HOTFIXES = frozenset(('Modifier.__Hotfix0_get_targetType', 'Modifier.__Hotfix0_get_deltaType',
 'Modifier.__Hotfix0_set_deltaType', 'Modifier.__Hotfix0_get_isCancelled',
 'Modifier.__Hotfix0_get_isDamage', 'Modifier.__Hotfix0_get_target', 'Modifier.__Hotfix0_get_damageType',
 'Modifier.__Hotfix0_get_applyWay', 'Modifier.__Hotfix0_set_cancelReason',
 'Modifier.__Hotfix0_get_value', 'Modifier.__Hotfix0_set_value', 'Modifier.__Hotfix0_Cancel',
 'Modifier.__Hotfix0_CheckIgnoreCancel', 'Modifier.__Hotfix0__CheckIgnoreMiss',
 'Modifier.__Hotfix0_CheckSharedFlag', 'Blackboard.__Hotfix2_Assign', 'Blackboard.__Hotfix1_Assign',
 'Blackboard.__Hotfix0_GetFpOrDefault', 'Blackboard.__Hotfix0_TryGetFP',
 'Blackboard.__Hotfix0__TryGetNumber', 'Blackboard.__Hotfix0_GetStringOrDefault',
 'Blackboard.__Hotfix0_TryGetString', 'BlockDamage.__Hotfix0_Execute',
 'BlockDamage.__Hotfix0__AssignDynamicVar', 'BlockDamage.__Hotfix0_get_allowedSource',
 'BlockDamage.__Hotfix0_get_showShieldUI', 'BlockDamage.__Hotfix0_get_damageMask',
 'Entity.__Hotfix0_OnBlockDamage', 'BuffContainer.__Hotfix0_OnBlockDamage',
 'BuffContainer.__Hotfix0__CheckFinishedBuffs', 'BuffContainer.__Hotfix0__FinishAndRemoveBuff',
 'BuffContainer.__Hotfix0__FinishBuff', 'Buff.__Hotfix0_OnBlockDamage', 'Buff.__Hotfix0_OnFinish',
 'Buff.__Hotfix0__RunActions', 'Buff.__Hotfix0_get_enableEventReentryGuard',
 'Buff.__Hotfix0__RunActionsCore', 'Buff.__Hotfix0__IsActionValid',
 'Buff.__Hotfix0_MarkFinish', 'Buff.__Hotfix0_set_isEnabled',
 'BattleController.__Hotfix0_CreateEffect', 'BattleController.__Hotfix1_CreateEffect',
 'Unit.__Hotfix0_TryIgnoreEffect', 'Enemy.__Hotfix0_TryIgnoreEffect',
 'EmptyAnimator.__Hotfix0_TryIgnoreEffect', 'EmptyAnimator.__Hotfix0_get_enableWhiteList',
 'EmptyAnimator.__Hotfix0_get_effectWhiteList', 'UnitAnimator.__Hotfix0_TryIgnoreEffect',
 'FinishBuff.__Hotfix0_Execute', 'CreateBuff.__Hotfix0_get_allowedSource',
 'CreateBuff.__Hotfix0_get_data', 'CreateBuff.__Hotfix0_Execute',
 'CreateBuff.__Hotfix0_GatherBuffs', 'CreateBuff.__Hotfix0_TryHookEffect',
 'Buff.__Hotfix0_OnTakeDamage', 'Buff.__Hotfix0_get_context', 'Buff.__Hotfix0_get_owner',
 'Buff.__Hotfix0_get_source', 'Buff.__Hotfix0_get_instanceUid', 'Buff.__Hotfix0_get_isFinishedOrDisabled',
 'Buff.__Hotfix0_get_isFinished', 'Buff.__Hotfix0_get_isEnabled',
 'Buff.__Hotfix0__UpdateIsEnabledIfNotFinished', 'Buff.__Hotfix0_OnDisable',
 'Buff.__Hotfix0_ClearDerivedBuffsIfNot', 'Buff.__Hotfix0_get_attributeMask',
 'Buff.__Hotfix0_get_abnormalFlagMask', 'Buff.__Hotfix0_get_abnormalImmuneMask',
 'Buff.__Hotfix0_get_abnormalComboMask', 'Buff.__Hotfix0_get_abnormalComboImmuneMask',
 'BuffContainer.__Hotfix0_OnTakeDamage', 'BuffContainer.__Hotfix0__CheckBuffsActionValid',
 'BuffContainer.__Hotfix0_get_context', 'BuffContainer.__Hotfix0_get_owner',
 'BattleController.__Hotfix0_get_context', 'Entity.__Hotfix0_get_alive',
 'Entity.__Hotfix0_get_attributes', 'Enemy.__Hotfix0_get_rootTile',
 'DoubleBufferedList.__Hotfix0_GetEnumerator', 'DoubleBufferedList.__Hotfix0__ForwardEnumeratorOnDispose'))


_SHIELD_FAILURE_CHECK_LAYOUT = {
    **dict.fromkeys(('root_closing', 'context_modifier_input', 'context_modifier_return', 'context_snapshot_copy',
        'block_buff_copyback', 'block_container_copyback', 'block_notify_copyback', 'sp_unchanged',
        'buff_copyback', 'block_output', 'block_early_output', 'assign_opening', 'assign_return',
        'finish_snapshot_unchanged'), 'modifier'),
    **dict.fromkeys(('core_action_output', 'action_output', 'action_seed', 'action_snapshot_close',
                    'neutral_snapshot_close'), 'snapshot'),
    'block_node_unchanged': 'block_node',
}
_SHIELD_FAILURE_SCALAR_CHECKS = frozenset(('capture_missing', 'reentry_state', 'enum_state', 'finish_state',
    'state_branch', 'state_comparer', 'action_array', 'blackboard_state', 'identity_state'))
_SHIELD_FAILURE_CHECKS = frozenset(_SHIELD_FAILURE_CHECK_LAYOUT) | _SHIELD_FAILURE_SCALAR_CHECKS
_SHIELD_FAILURE_COPY_LAYOUTS = {
    'modifier': (0x98, (0, 0x10, 0x20, 0x58)),
    'snapshot': (0x100, (0, 8, 0x10, 0x18, 0x20, 0x30, 0x40, 0x78, 0xb8, 0xc0, 0xc8, 0xf8)),
    'block_node': (0x38, (0, 8, 0x20)),
}
_SHIELD_FAILURE_FACT_FIELDS = {
    'byte': ('entry_enabled', 'return_enabled', 'entry_disposed', 'return_disposed',
             'entry_finished', 'return_finished', 'entry_requested', 'return_requested',
             'entry_limit', 'return_limit', 'entry_depth', 'return_depth'),
    'word_or_null': ('checkpoint', 'group_count'),
    'byte_or_null': ('group_status',),
    'int32': ('event_code', 'entry_cursor', 'return_cursor', 'state_id', 'state_id_after', 'expected_key', 'actual_key'),
    'counter32': ('entry_count', 'return_count', 'expected_length', 'actual_length'),
    'unsigned32': ('expected_uid', 'actual_uid', 'entry_result', 'return_result'),
    'rva_or_null': ('expected_code', 'actual_code'),
    'alias': ('expected_alias', 'actual_alias', 'entry_class_alias', 'return_class_alias',
              'entry_sync_alias', 'return_sync_alias', 'entry_bounds_alias', 'return_bounds_alias'),
    'keys': ('entry_keys', 'return_keys'),
    'aliases': ('entry_items', 'return_items'),
    'boolean': ('data_truncated',),
    'role': ('requested_role',),
    'status': ('status',),
    'text_or_null': ('expected_name', 'actual_name'),
    'signed64_decimal': ('expected_bits', 'actual_bits'),
}


def _valid_shield_failure_witness(value, alias_limit):
    """Check a detached first refusal; its bytes never enter the ledger."""
    keys = {'version', 'check', 'frame_id', 'invocation', 'role', 'point', 'status'}
    integer = lambda item, low, high: type(item) is int and low <= item <= high
    if (type(value) is not dict or not keys <= set(value)
            or not set(value) <= keys | {'comparison', 'facts'}
            or type(value['version']) is not int or value['version'] != 1
            or type(value['check']) is not str or value['check'] not in _SHIELD_FAILURE_CHECKS
            or value['role'] not in _SHIELD_TRACE_ROLES or value['point'] not in ('entry', 'leave')
            or value['status'] not in ('available', 'unavailable')):
        return False
    unavailable = value['status'] == 'unavailable'
    for key, high in (('frame_id', 9007199254740991), ('invocation', 2048)):
        if not (integer(value[key], 1, high) or unavailable and value[key] is None):
            return False
    comparison = value.get('comparison')
    if 'comparison' in value:
        if (type(comparison) is not dict or set(comparison) != {'layout', 'expected', 'actual'}
                or type(comparison['layout']) is not str or comparison['layout'] not in _SHIELD_FAILURE_COPY_LAYOUTS):
            return False
        size, pointers = _SHIELD_FAILURE_COPY_LAYOUTS[comparison['layout']]
        for side in ('expected', 'actual'):
            copy = comparison[side]
            if (type(copy) is not dict or set(copy) != {'hex', 'aliases'}
                    or type(copy['hex']) is not str or len(copy['hex']) != size * 2
                    or re.fullmatch('[0-9a-f]+', copy['hex']) is None
                    or type(copy['aliases']) is not list or len(copy['aliases']) != len(pointers)
                    or any(not (integer(alias, 0, alias_limit) or unavailable and alias is None)
                           for alias in copy['aliases'])
                    or any(copy['hex'][offset * 2:(offset + 8) * 2] != '0' * 16 for offset in pointers)):
                return False
        if not unavailable and comparison['expected'] == comparison['actual']:
            return False
        if _SHIELD_FAILURE_CHECK_LAYOUT.get(value['check']) != comparison['layout']:
            return False
    elif value['check'] in _SHIELD_FAILURE_CHECK_LAYOUT and not unavailable:
        return False
    if 'facts' in value:
        facts = value['facts']
        categories = {key: group for group, names in _SHIELD_FAILURE_FACT_FIELDS.items() for key in names}
        if type(facts) is not dict or not facts or not set(facts) <= categories.keys():
            return False
        for key, item in facts.items():
            group = categories[key]
            if group in ('byte', 'int32', 'counter32', 'unsigned32'):
                low, high = {'byte': (0, 255), 'int32': (-(2**31), 2**31-1),
                             'counter32': (-(2**31), 2**32-1), 'unsigned32': (0, 2**32-1)}[group]
                valid = integer(item, low, high)
            elif group in ('word_or_null', 'byte_or_null', 'rva_or_null'):
                valid = item is None or integer(item, 0, {'word_or_null': 65535,
                    'byte_or_null': 255, 'rva_or_null': 2**32-1}[group])
            elif group == 'alias':
                valid = integer(item, 0, alias_limit) or unavailable and item is None
            elif group == 'keys':
                valid = type(item) is list and len(item) <= 128 and all(type(key) is str and len(key) <= 200 for key in item)
            elif group == 'aliases':
                valid = (type(item) is list and len(item) <= 128
                         and all(integer(alias, 0, alias_limit) or unavailable and alias is None for alias in item))
            elif group == 'boolean':
                valid = type(item) is bool and (not item or unavailable)
            elif group == 'role':
                valid = type(item) is str and re.fullmatch('[A-Za-z0-9_.]{1,80}', item) is not None
            elif group == 'text_or_null':
                valid = item is None or type(item) is str and len(item) <= 200
            elif group == 'signed64_decimal':
                valid = (unavailable and item is None or type(item) is str
                         and re.fullmatch(r'(?:0|-?[1-9][0-9]{0,18})', item) is not None
                         and -(2**63) <= int(item) < 2**63)
            else:
                valid = type(item) is str and item in ('missing', 'unreadable', 'ambiguous', 'unavailable')
            if not valid:
                return False
        if 'status' in facts and not unavailable:
            return False
        if comparison is None and value['check'] in _SHIELD_FAILURE_CHECK_LAYOUT and not {'requested_role', 'status'} <= set(facts):
            return False
        if value['check'] == 'capture_missing' and (not {'requested_role', 'status'} <= set(facts) or not unavailable):
            return False
        if (not unavailable and comparison is None
                and not set(facts) - {'requested_role', 'status', 'checkpoint', 'group_count', 'group_status', 'data_truncated'}):
            return False
    elif comparison is None:
        return False
    try:
        return len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')) <= 8192
    except (ValueError, UnicodeError, OverflowError):
        return False


def _project_shield_total_trace(raw):
    """Validate detached instrumented-edge observations; never grant money authority."""
    root_keys = {'version', 'domain', 'status', 'observer_ready', 'selection', 'selected',
                 'root_dropped', 'bytes', 'aliases', 'edges'}
    retention_keys = {'retention', 'omitted_edges'}
    if (type(raw) is not dict or not root_keys <= set(raw)
            or not set(raw) <= root_keys | retention_keys | {'failure_witness'}
            or ('retention' in raw) != ('omitted_edges' in raw)):
        return None

    def integer(value, low, high):
        return type(value) is int and low <= value <= high

    def classes(value):
        return (type(value) is list and len(value) <= 64
                and all(item is None or integer(item, 0, 65535) for item in value))

    selection, edges = raw['selection'], raw['edges']
    selection_keys = {'reason', 'stage', 'node_class_index', 'positive_block', 'node_classes', 'identity_cause'}
    if (type(raw['version']) is not int or raw['version'] != 1
            or raw['domain'] != 'instrumented_edges_only'
            or raw['status'] not in ('complete', 'truncated', 'unavailable')
            or type(raw['observer_ready']) is not bool or type(raw['selected']) is not bool
            or not integer(raw['root_dropped'], 0, 2147483647)
            or not integer(raw['bytes'], 0, 262144) or not integer(raw['aliases'], 0, 4096)
            or type(edges) is not list or len(edges) > 512
            or type(selection) is not dict or not set(selection) <= selection_keys
            or not selection_keys.difference({'node_classes', 'identity_cause'}) <= set(selection)
            or selection['reason'] is not None and selection['reason'] not in _SHIELD_TOTAL_REASONS
            or selection['stage'] is not None and selection['stage'] not in _SHIELD_TOTAL_STAGES
            or selection['node_class_index'] is not None and not integer(selection['node_class_index'], 0, 65535)
            or type(selection['positive_block']) is not bool
            or selection.get('identity_cause') is not None and selection['identity_cause'] not in _SHIELD_IDENTITY_CAUSES
            or 'node_classes' in selection and not classes(selection['node_classes'])):
        return None
    if (not raw['selected'] and (edges or raw['status'] != 'truncated' or raw['root_dropped'] == 0)
            or raw['status'] == 'complete' and not raw['observer_ready']):
        return None
    if 'failure_witness' in raw and (not raw['selected'] or selection['reason'] is None
            or not _valid_shield_failure_witness(raw['failure_witness'], raw['aliases'])):
        return None
    retained_window = 'retention' in raw
    if retained_window and (raw['retention'] != 'head_failure_tail' or not edges
            or raw['status'] != 'truncated' or not raw['selected']
            or not integer(raw['omitted_edges'], 1, 9007199254740991)):
        return None
    edge_keys = {'order', 'invocation', 'parent', 'frame_id', 'role', 'edge', 'capture', 'observed'}
    categories = {key: group for group, keys in _SHIELD_TRACE_FIELDS.items()
                  for key in (keys if type(keys) is list else keys.keys())}
    last_order = 0
    for order, edge in enumerate(edges, 1):
        if (type(edge) is not dict or set(edge) != edge_keys or type(edge['order']) is not int
                or not integer(edge['order'], last_order + 1, 9007199254740991)
                or not retained_window and edge['order'] != order
                or not (integer(edge['invocation'], 1, 2048)
                        or edge['invocation'] is None and edge['capture']=='unavailable' and raw['status']!='complete')
                or edge['parent'] is not None and not integer(edge['parent'], 1, 2048)
                or edge['frame_id'] is not None and not integer(edge['frame_id'], 1, 9007199254740991)
                or edge['role'] not in _SHIELD_TRACE_ROLES or edge['edge'] not in ('entry', 'leave')
                or edge['capture'] not in ('complete', 'unavailable')
                or type(edge['observed']) is not dict or not set(edge['observed']) <= categories.keys()
                or raw['status'] == 'complete' and edge['capture'] != 'complete'):
            return None
        last_order = edge['order']
        for key, value in edge['observed'].items():
            if value is None:
                continue
            group = categories[key]
            if group == 'aliases':
                valid = integer(value, 0, raw['aliases'])
            elif group == 'signed64_decimal':
                valid = (type(value) is str and re.fullmatch(r'(?:0|-?[1-9][0-9]{0,18})', value) is not None
                         and -(2**63) <= int(value) < 2**63)
            elif group in ('unsigned32', 'int32', 'byte', 'nullable_class_index'):
                low, high = {'unsigned32': (0, 0xffffffff), 'int32': (-(2**31), 2**31-1),
                             'byte': (0, 255), 'nullable_class_index': (0, 65535)}[group]
                valid = integer(value, low, high)
            elif group == 'bounded_integer':
                valid = integer(value, *_SHIELD_TRACE_FIELDS[group][key])
            elif group == 'finite_number':
                valid = (type(value) is float and math.isfinite(value)
                         or type(value) is int and -sys.float_info.max <= value <= sys.float_info.max)
            elif group == 'text200':
                valid = type(value) is str and len(value) <= 200
            elif group == 'class_indices64':
                valid = classes(value)
            elif group == 'boolean_map':
                valid = (type(value) is dict and set(value) <= _SHIELD_TRACE_HOTFIXES
                         and all(item is None or type(item) is bool for item in value.values()))
            else:
                valid = False
            if not valid:
                return None
    if retained_window and raw['omitted_edges'] != last_order - len(edges):
        return None
    try:
        # Enforce the actual wire size independently of the producer's conservative cost.
        if len(json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')) > 262144:
            return None
    except (ValueError, UnicodeError, OverflowError):
        return None
    return deepcopy(raw)


def _shadow_diagnostics(batch, *, limit):
    """Project bounded, pointer-free notes from the same batch as lifecycle replay."""
    if not isinstance(batch, dict) or not isinstance(batch.get('hp_context'), list):
        return []
    rows = []
    fields = ('event_sequence', 'root_frame_id', 'frame_id', 'parent_frame_id', 'frame',
              'game_time', 'round', 'phase', 'source_character_uid', 'damage_type',
              'legacy_hp_loss', 'nominal_amount', 'effective_hp_loss', 'observed_shield_loss')
    ledger_fields = ('hp_before', 'hp_after', 'total_hp_debit', 'total_hp_heal',
                     'total_maxhp_rebase', 'observed_hp_drop', 'accounted_hp_drop')

    def number(value):
        if type(value) is int and abs(value) <= 9007199254740991:
            return value
        if type(value) is float and math.isfinite(value):
            return value
        return None

    def component_capture(note):
        # Diagnostics explain a producer decision; they never authorize money.
        raw = note.get('component_capture')
        if (not isinstance(raw, dict) or type(raw.get('version')) is not int or raw['version'] != 1
                or type(raw.get('identity_verified')) is not bool
                or any(type(raw.get(key)) is not int or not 0 <= raw[key] <= 8192
                       for key in ('shield_layers', 'shield_pending'))
                or raw.get('details_status') not in ('identity_unverified', 'legacy_ambiguous',
                       'cancel_unverified', 'eligible', 'optional_unavailable')):
            return None
        amount, cancel, issue = (raw.get(key) for key in ('amount', 'cancel', 'shield_issue'))
        if (amount is not None and number(amount) is None
                or cancel is not None and (type(cancel) is not int or not -(2**31) <= cancel < 2**31)
                or issue is not None and issue not in (
                    'shield_component_capacity', 'shield_layer_capacity', 'shield_layer_reused',
                    'shield_layer_overlap', 'shield_layer_gain', 'shield_layer_discontinuity',
                    'shield_layer_cross_thread', 'shield_component_entry_unavailable',
                    'shield_component_close_unavailable', 'shield_component_unclosed',
                    'shield_copy_unverified', 'shield_copy_capacity', 'unrepresented_resource_change')):
            return None
        return {key: raw.get(key) for key in ('version', 'identity_verified', 'amount', 'cancel',
                    'shield_layers', 'shield_issue', 'shield_pending', 'details_status')}

    def shield_total_capture(note):
        raw = note.get('shield_total_capture')
        reasons = _SHIELD_TOTAL_REASONS
        stages = _SHIELD_TOTAL_STAGES
        gates = ('ActionNode.__Hotfix0_get_executeCondition', 'ActionUtil.__Hotfix0_CheckExecute',
            'ActionUtil.__Hotfix0_RunActions', 'BlockDamage.__Hotfix0_Execute',
            'BlockDamage.__Hotfix0__AssignDynamicVar', 'BlockDamage.__Hotfix0_get_allowedSource',
            'BlockDamage.__Hotfix0_get_damageMask', 'BlockDamage.__Hotfix0_get_showShieldUI',
            'IsBlackboardZero.__Hotfix0_get_allowedSource', 'IsBlackboardZero.__Hotfix0_Execute',
            'Blackboard.__Hotfix0_GetFpOrDefault', 'Blackboard.__Hotfix0_TryGetFP',
            'Blackboard.__Hotfix0__TryGetNumber',
            'FinishBuff.__Hotfix0_get_allowedSource', 'FinishBuffsById.__Hotfix0_get_allowedSource',
            'SwitchMode.__Hotfix0_get_allowedSource', 'CreateEffect.__Hotfix0_get_allowedSource',
            'SetSharedFlag.__Hotfix0_get_allowedSource', 'SetSharedFlag.__Hotfix0_Execute',
            'Modifier.__Hotfix0_SetSharedFlag', 'Modifier.__Hotfix1_SetSharedFlag',
            'Buff.__Hotfix0_OnTakeDamage', 'Buff.__Hotfix0__IsActionValid', 'Buff.__Hotfix0__RunActions',
            'Buff.__Hotfix0__RunActionsCore', 'BuffContainer.__Hotfix0_OnTakeDamage',
            'DefaultGameMode.__Hotfix0_OnEntityApplyModifier', 'DefaultGameMode.__Hotfix0_OnFinalizeEntityDamage',
            'EmptyAnimator.__Hotfix0_OnTakeDamage', 'Entity.__Hotfix0_ApplyModifier',
            'Entity.__Hotfix0_DoApplyModifier', 'Entity.__Hotfix0_IsUnhurtableWithModifier',
            'Entity.__Hotfix0_OnAfterOutputDamage', 'Entity.__Hotfix0_OnAppliedModifier',
            'Entity.__Hotfix0_OnTakeDamage', 'Entity.__Hotfix0__OnApplyingModifier',
            'Entity.__Hotfix0__OnBeforeApplyingModifier', 'Entity.__Hotfix0__VerifyAbilityDamageMiss',
            'Entity.__Hotfix0_get_buffContainer', 'MeshAnimator.__Hotfix0_OnTakeDamage',
            'Modifier.__Hotfix0_get_isCancelled', 'Modifier.__Hotfix0_get_source', 'Modifier.__Hotfix0_get_target',
            'SpController.__Hotfix0_OnTakeDamage', 'SpineAnimator.__Hotfix0_OnTakeDamage',
            'SpineAnimator.__Hotfix0__CheckShowDamageFlash', 'Unit.__Hotfix0_OnTakeDamage', 'Unit.__Hotfix0_get_animator')
        if (type(raw) is not dict or type(raw.get('version')) is not int or raw['version'] != 1
                or any(key not in raw for key in ('status', 'reason', 'stage', 'entry_zero', 'amount',
                                                  'blocks_opened', 'blocks_closed', 'layers', 'gate', 'action_class_index'))
                or raw.get('status') not in ('verified', 'unverified', 'unavailable')
                or raw.get('reason') is not None and raw['reason'] not in reasons
                or raw.get('stage') is not None and raw['stage'] not in stages
                or raw.get('entry_zero') is not None and type(raw['entry_zero']) is not bool
                or raw.get('amount') is not None and number(raw['amount']) is None
                or raw['gate'] is not None and raw['gate'] not in gates
                or raw['action_class_index'] is not None and (type(raw['action_class_index']) is not int
                    or not 0 <= raw['action_class_index'] <= 65535)
                or any(type(raw.get(key)) is not int or not 0 <= raw[key] <= 8192
                       for key in ('blocks_opened', 'blocks_closed', 'layers'))
                or raw['blocks_closed'] > raw['blocks_opened'] or raw['layers'] > raw['blocks_closed']):
            return None
        if raw['status'] == 'verified':
            if (raw['reason'] is not None or raw['entry_zero'] is not True
                    or raw['amount'] is None or raw['amount'] < 0 or raw['blocks_opened'] != raw['blocks_closed']):
                return None
        elif raw['reason'] is None:
            return None
        # This detached note localizes a capture gate, never a total receipt.
        result = {key: raw.get(key) for key in ('version', 'status', 'reason', 'stage', 'entry_zero',
                    'amount', 'blocks_opened', 'blocks_closed', 'layers', 'gate', 'action_class_index')}
        classes = raw.get('action_classes')
        if (type(classes) is list and len(classes) <= 64
                and all(value is None or type(value) is int and 0 <= value <= 65535 for value in classes)):
            result['action_classes'] = list(classes)
        if raw.get('identity_cause') in _SHIELD_IDENTITY_CAUSES:
            result['identity_cause'] = raw['identity_cause']
        return result

    def target_interval(note):
        raw = note.get('target_hp_interval')
        parent, uid = note.get('parent_frame_id'), note.get('target_uid')
        if (not isinstance(raw, dict) or type(raw.get('version')) is not int or raw['version'] not in (1, 2)
                or type(note.get('event_sequence')) is not int
                or type(parent) is not int or not note['root_frame_id'] <= parent < note['frame_id']
                or not isinstance(uid, str) or re.fullmatch(r'[1-9][0-9]{0,9}', uid) is None
                or int(uid) > 0xffffffff):
            return None
        finish, entries, exits = (raw.get(key) for key in (
            'finish_sequence', 'zero_child_frames', 'zero_child_exits'))
        if ((finish is not None and (type(finish) is not int or not 0 < finish < note['event_sequence']))
                or (raw['version'] == 1 and finish is None)
                or type(entries) is not int or not 0 <= entries <= MAX_FRAMES
                or (raw['version'] == 1 and entries == 0)
                or (raw['version'] == 2 and entries != 0)
                or type(exits) is not int or not 0 <= exits <= entries):
            return None
        before, after, debit = (number(raw.get(key)) for key in ('hp_before', 'hp_after', 'hp_debit'))
        issue = raw.get('issue')
        if ('issue' not in raw or 'hp_after' not in raw or 'hp_debit' not in raw
                or before is None or before <= 0 or (after is None and raw['hp_after'] is not None)
                or (after is not None and after < 0) or (debit is None and raw['hp_debit'] is not None)
                or (debit is not None and debit < 0)
                or issue not in (None, 'closing_hp_unavailable', 'closing_hp_nonzero', 'cross_thread',
                                 'hp_discontinuous', 'writer_open', 'zero_child_unverified', 'allocation_mismatch')):
            return None
        if (issue == 'closing_hp_unavailable' and after is not None
                or issue == 'closing_hp_nonzero' and (after is None or after == 0)):
            return None
        if issue is None:
            frame_debit = number(note.get('effective_hp_loss'))
            tolerance = max(.05, before * 1e-6)
            if (entries != exits or debit is None or debit <= 0 or frame_debit is None
                    or frame_debit <= 0 or after is None or abs(before - after - debit) > tolerance
                    or abs(frame_debit - debit) > tolerance):
                return None
            if (raw['version'] == 1 and after != 0
                    or raw['version'] == 2 and (debit != before - after or debit != frame_debit
                        or (finish is None) != (after > 0))):
                return None
        return dict(version=raw['version'], finish_sequence=finish, hp_before=before, hp_after=after, hp_debit=debit,
                    zero_child_frames=entries, zero_child_exits=exits, issue=issue)

    trace_roots = 0
    trace_marker = False
    for note in batch['hp_context']:
        if len(rows) >= limit:
            break
        if (not isinstance(note, dict) or note.get('kind') != 'atomic_settlement_shadow'
                or type(note.get('version')) is not int or note['version'] != 1
                or any(type(note.get(key)) is not int or not 0 < note[key] <= 9007199254740991
                       for key in ('frame_id', 'root_frame_id'))):
            continue
        total_capture = shield_total_capture(note)
        bound_event = type(note.get('event_sequence')) is int and 0 < note['event_sequence'] <= 9007199254740991
        if not bound_event and not ('event_sequence' in note and note['event_sequence'] is None
                and total_capture is not None and total_capture['status'] != 'verified'):
            continue
        raw = note.get('ledger')
        if not isinstance(raw, dict):
            continue
        ledger = {key: number(raw.get(key)) for key in ledger_fields}
        observed, accounted = ledger['observed_hp_drop'], ledger['accounted_hp_drop']
        hp_verified = (note.get('hp_verified') is True and raw.get('hp_issue') is None
                       and raw.get('overflowed') is False and all(v is not None for v in ledger.values())
                       and abs(observed - (ledger['hp_before'] - ledger['hp_after'])) <= .05
                       and abs(accounted - (ledger['total_hp_debit'] - ledger['total_hp_heal']
                                            - ledger['total_maxhp_rebase'])) <= .05
                       and abs(observed - accounted) <= max(.05, abs(accounted)*1e-6))
        issue = raw.get('hp_issue')
        if issue not in ('transaction_incomplete', 'cross_thread', 'hp_discontinuous',
                         'closing_hp_unavailable', 'hp_residual'):
            issue = None if hp_verified else 'incomplete_diagnostic'
        incomplete_cause = raw.get('transaction_incomplete_cause')
        if (issue == 'transaction_incomplete' and raw.get('overflowed') is True
                and incomplete_cause in ('target_capacity', 'frame_capacity', 'stack_capacity',
                                         'stack_order', 'target_unavailable')):
            ledger['transaction_incomplete_cause'] = incomplete_cause
        cause = raw.get('hp_discontinuity_cause')
        if issue == 'hp_discontinuous' and cause in (
                'hp_before_mismatch', 'max_hp_before_mismatch', 'writer_context_changed',
                'max_hp_lifecycle_close', 'pending_writer_overlap', 'post_finish_repeated',
                'post_finish_recycled', 'post_finish_fake_death', 'post_finish_reborn',
                'post_finish_hp_setter', 'post_finish_max_hp_setter', 'post_finish_child_exit',
                'post_finish_root_exit', 'post_finish_enter'):
            ledger['hp_discontinuity_cause'] = cause
        # These counts localize an observed terminal writer. They do not take
        # part in the damage/conservation calculation or become event fields.
        for key in ('completed_hp_writers', 'terminal_hp_writers', 'fake_death_hp_writers'):
            value = raw.get(key)
            if type(value) is int and 0 <= value <= 9007199254740991:
                ledger[key] = value
        post_finish = raw.get('post_finish_zero_frames')
        if (type(post_finish) is int and 0 < post_finish <= MAX_FRAMES
                and ledger.get('terminal_hp_writers', 0) > 0):
            ledger['post_finish_zero_frames'] = post_finish
            post_finish_exit = raw.get('post_finish_zero_exit_frames')
            if type(post_finish_exit) is int and 0 < post_finish_exit <= post_finish:
                ledger['post_finish_zero_exit_frames'] = post_finish_exit
        # HP endpoint conservation does not prove all debits have a frame and
        # a distinct canonical event. Recheck that separate diagnostic fact;
        # old notes lacking it remain HP-only, never silently upgraded.
        allocation = {key: number(raw.get(key)) for key in ('attributed_hp_debit',
            'event_bound_hp_debit', 'unattributed_hp_debit', 'unbound_hp_debit')}
        tolerance = max(.05, abs(ledger['total_hp_debit'] or 0)*1e-6)
        frame_verified = (bound_event and hp_verified and note.get('frame_attribution_verified') is True
            and raw.get('frame_attribution_issue') is None
            and all(value is not None and value >= 0 for value in allocation.values())
            and allocation['unattributed_hp_debit'] == allocation['unbound_hp_debit'] == 0
            and abs(allocation['attributed_hp_debit'] - ledger['total_hp_debit']) <= tolerance
            and abs(allocation['event_bound_hp_debit'] - allocation['attributed_hp_debit']) <= tolerance)
        frame_issue = raw.get('frame_attribution_issue')
        if frame_issue not in ('hp_unverified', 'unattributed_hp_debit',
                               'event_binding_incomplete', 'attribution_residual'):
            frame_issue = None if frame_verified else 'incomplete_diagnostic'
        ledger.update(allocation, frame_attribution_issue=frame_issue)
        source, uid = note.get('source'), note.get('target_uid')
        row = dict({key: number(note.get(key)) for key in fields}, version=1,
            source=source if isinstance(source, str) and re.fullmatch(r'(?:char|token)_[a-zA-Z0-9_]{1,100}', source) else None,
            target_uid=uid if isinstance(uid, str) and re.fullmatch(r'[1-9][0-9]{0,9}', uid) else None,
            hp_verified=hp_verified, frame_attribution_verified=frame_verified,
            shield_verified=False, legacy_complete=note.get('legacy_complete') is True,
            ledger=dict(ledger, hp_issue=issue))
        interval = target_interval(note)
        if interval is not None:
            row['target_hp_interval'] = interval
        capture = component_capture(note)
        if capture is not None:
            row['component_capture'] = capture
        if total_capture is not None:
            row['shield_total_capture'] = total_capture
        trace = _project_shield_total_trace(note.get('shield_total_trace'))
        if trace is not None:
            if trace['selected'] and trace_roots < 32:
                row['shield_total_trace'] = trace
                trace_roots += 1
            elif not trace['selected'] and not trace_marker:
                row['shield_total_trace'] = trace
                trace_marker = True
        rows.append(row)
    return rows


def _event_only_statistics(statistics):
    # A detached display container opts into existing event-lane values. The
    # accepted sample and its four Statistics results retain their native None.
    return dict(statistics, native_counter_scope='unavailable',
                event_only_projection=True, totals_complete=False)


def _defense_has_settlement(sample):
    """A counter baseline is not a replacement for an observed defense result."""
    payload = sample.get('multiplayer') or {}
    for player in payload.get('players') or ():
        uid, statistics = player.get('player_uid'), player.get('statistics') or {}
        if (not valid_player_uid(uid) or statistics.get('session') != f"{payload.get('scope')}:{uid}"
                or statistics.get('game_time') != sample.get('game_time')):
            continue
        for actor in player.get('actor_ledgers') or ():
            if actor.get('player_uid') != uid:
                continue
            lane = actor.get('ledger') or {}
            for hits, amount in (('nominal_hits', 'observed_damage'), ('observed_hits', 'effective_damage')):
                value = lane.get(amount)
                if (type(lane.get(hits)) is int and lane[hits] > 0
                        and type(value) in (int, float) and math.isfinite(value) and value >= 0):
                    return True
    local = _native_local_player(sample)
    if local is not None:
        uid, statistics = local['player_uid'], local['statistics']
        if (statistics.get('session') != f"{payload['scope']}:{uid}"
                or statistics.get('game_time') != sample.get('game_time')):
            return False
        rows = statistics.get('rows')
        if not isinstance(rows, dict):
            return False
        for actor in local.get('actor_ledgers') or ():
            owner, actor_uid, cid = actor.get('owner_id'), actor.get('actor_uid'), actor.get('cid')
            if (actor.get('player_uid') != uid or type(actor_uid) is not int or not 0 < actor_uid <= 0xffffffff
                    or not isinstance(cid, str) or not cid or owner != f'{uid}:{cid}#{actor_uid}'):
                continue
            row = rows.get(owner)
            if (not isinstance(row, dict) or row.get('id') != owner or row.get('cid') != cid
                    or type(row.get('unique_id')) is not int or row['unique_id'] != actor_uid
                    or row.get('player_uid') != uid):
                continue
            value = row.get('observed_healing_total', row.get('observed_healing'))
            if type(value) in (int, float) and math.isfinite(value) and value > 0:
                return True
    return False


def _native_display_source(sample):
    """Assist shows the evidenced battlefield; other phases still select self."""
    payload = sample.get('multiplayer')
    if not isinstance(payload, dict) or payload.get('scope_kind') != 'assist':
        return _native_local_player(sample)
    scope, when = payload.get('scope'), payload.get('game_time')
    if (sample.get('native_counter_scope') != 'events_only'
            or payload.get('schema_version') != 2 or payload.get('available') is not True
            or payload.get('native_phase') != 5 or type(payload.get('native_phase')) is not int
            or type(payload.get('native_round')) is not int or payload['native_round'] < 0
            or not isinstance(scope, str) or not scope
            or type(when) not in (int, float) or not math.isfinite(when) or when < 0):
        return None
    identity = payload.get('context_identity')
    if not isinstance(identity, dict) or set(identity) != {'scope_key', 'phase', 'round'}:
        return None
    root = identity['scope_key']
    if (not isinstance(root, str) or not 0 < len(root) <= 2048
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in root)
            or type(identity['phase']) is not int or identity['phase'] != payload['native_phase']
            or type(identity['round']) is not int or not 0 <= identity['round'] < 1 << 31
            or identity['round'] != payload['native_round']):
        return None
    players = payload.get('players')
    if not isinstance(players, (list, tuple)):
        return None
    if payload.get('collection_mode') == 'local':
        local = _native_local_player(sample)
        players = (local,) if local is not None else ()
    rows, actors = {}, []
    for player in players:
        if not isinstance(player, dict):
            continue
        uid, statistics = player.get('player_uid'), player.get('statistics')
        if (not valid_player_uid(uid) or sum(isinstance(other, dict)
                and other.get('player_uid') == uid for other in players) != 1
                or not isinstance(statistics, dict)
                or statistics.get('session') != f'{scope}:{uid}'
                or statistics.get('game_time') != when
                or not isinstance(statistics.get('rows'), dict)):
            continue
        # A row is displayed only with its own unambiguous actor witness. The
        # union retains existing owner keys and lanes; no Statistics is replayed.
        ledgers = {}
        raw_actors = player.get('actor_ledgers')
        if not isinstance(raw_actors, (list, tuple)):
            continue
        for actor in raw_actors:
            if isinstance(actor, dict) and isinstance(actor.get('owner_id'), str):
                owner = actor['owner_id']
                ledgers[owner] = None if owner in ledgers else actor
        for owner, row in statistics['rows'].items():
            actor = ledgers.get(owner)
            if not isinstance(row, dict) or actor is None:
                continue
            actor_uid, cid = actor.get('actor_uid'), actor.get('cid')
            if (actor.get('player_uid') != uid or row.get('player_uid') != uid
                    or type(actor_uid) is not int or not 0 < actor_uid <= 0xffffffff
                    or not isinstance(cid, str) or not cid
                    or type(row.get('unique_id')) is not int
                    or row.get('unique_id') != actor_uid or row.get('cid') != cid
                    or row.get('id') != owner or owner != f'{uid}:{cid}#{actor_uid}'):
                continue
            rows[owner] = row
            actors.append(dict(owner_id=owner, actor_uid=actor_uid, cid=cid,
                               player_uid=uid, player_side=player.get('player_side')))
    statistics = dict(sample.get('statistics') or {}, rows=rows, game_time=when,
                      display_scope_label='当前协防战场')
    return dict(statistics=statistics, actor_ledgers=actors)


def _display_statistics(sample, *, source=None):
    statistics = sample.get('statistics') or {}
    if sample.get('native_counter_scope') == NATIVE_AUTOCHESS_CHARACTER_COUNTERS:
        return dict(statistics, totals_complete=False, display_scope_label=NATIVE_AUTOCHESS_CHARACTER_LABEL)
    if sample.get('native_counter_scope') != 'events_only':
        return statistics
    player = source if source is not None else _native_display_source(sample)
    if player is not None:
        return _event_only_statistics(player['statistics'])
    return dict(rows={}, totals_complete=False, native_counter_scope='unavailable',
                game_time=sample.get('game_time'), ended=statistics.get('ended') is True)


def _display_analysis_identity(sample):
    battle_id = sample.get('battle_id', sample.get('session'))
    if sample.get('native_counter_scope') != 'events_only' or not isinstance(battle_id, str):
        return battle_id
    player = _native_local_player(sample)
    payload = sample.get('multiplayer') or {}
    return 'autochess:' + json.dumps([battle_id, payload.get('scope'),
        payload.get('scope_kind'), payload.get('native_phase'), payload.get('native_round'),
        'assist_scene' if payload.get('scope_kind') == 'assist' else
        player['player_uid'] if player else None])


def _unknown_player(slot):
    return dict(slot=slot, player_uid=None, player_name=None, player_side=None,
                label='玩家身份未知', is_local=None, status='unknown',
                damage=None, dps=None, recent_dps=None, observed_damage=None,
                observed_dps=None, observed_recent_dps=None, observed_window=None,
                coverage_complete=False, reasons=['玩家身份未确认'],
                statistics=None, actor_ledgers=[])


def _preparing_multiplayer():
    return dict(schema_version=2, available=False, status='preparing',
                scope_kind='prepare', scope=None, native_phase=None, native_round=None,
                round_id=None, game_time=None, coverage_start=None,
                note='战斗准备中，等待当前阶段的玩家与结算证据。',
                players=[_unknown_player(slot) for slot in range(1, 5)])


def team_unassigned_hits(statistics, *, boss_scope):
    unassigned = statistics.get('settlement_unassigned') or {}
    key = 'boss_hits' if boss_scope else 'unscoped_hits'
    count = unassigned.get(key, unassigned.get('hits'))
    return count if type(count) is int and count > 0 else 0


def empty_text(config, source, complete, view):
    if config.boss_scope:
        if not view['boss_damage_available']:
            return view['boss_damage_reason']
        # The displayed metric can be a rate or effective damage even when
        # raw cumulative damage is known.
        complete_key = 'footer_rate_complete' if config.ranking.value == 'dps' else 'footer_total_complete'
        if not view[complete_key]:
            return view['boss_damage_reason'] or '当前首领伤害指标尚无可靠数据'
        return '暂无首领伤害（已知为零）'
    if not source:
        return '还没有战斗数据。「—」表示暂时不知道数值。'
    if view.get('observed_healing_only'):
        if (config.ranking is Ranking.RECENT or
                config.ranking is Ranking.DPS and config.rate_basis is RateBasis.RECENT_5S):
            observed = view.get('footer_rate' if config.ranking is Ranking.DPS else 'footer_total')
            if observed is None:
                return '近 5 秒治疗尚无可靠观察窗口'
            if observed == 0:
                return '当前观察窗口内暂无治疗'
        if config.ranking is Ranking.TOTAL:
            return '暂无已观察到的治疗'
    if config.ranking is Ranking.DPS:
        # A known cumulative counter cannot certify a missing rate denominator
        # or event stream. Recent/full-cycle rates do not require events.
        if config.rate_basis is RateBasis.ENGAGEMENT and view.get('rate_available') is False:
            return view.get('rate_reason') or '暂时无法计算这项数据。「—」表示数值未知。'
        if view.get('footer_rate') is None:
            return view.get('share_reason') or '暂时无法计算这项数据。「—」表示数值未知。'
        if not complete or view.get('footer_rate_complete') is not True:
            return '已观察输出为零 · 未覆盖部分仍未知'
        return '暂无输出（已知为零）'
    if config.category.value == 'damage' and config.effective_only and any(
            row.get('effective_damage') is None for row in source.values()):
        return '当前有效伤害尚无可靠数据'
    key = {'damage': 'damage', 'healing': 'healing', 'shield': 'shield_absorbed'}[config.category.value]
    if config.ranking is Ranking.RECENT:
        key = 'recent_' + config.category.value
    if any(row.get(key) is None for row in source.values()):
        return '暂时无法计算这项数据。「—」表示数值未知。'
    coverage = 'event_coverage_complete' if config.category.value == 'shield' else 'counter_snapshot_complete'
    if not complete or not all(row.get(coverage, False) for row in source.values()):
        return '已观察输出为零 · 未覆盖部分仍未知'
    return '暂无输出（已知为零）'


# Inspector identity/presence, legacy composition and exact rate denominators only.
# Amount evidence and ratios are in details_by_owner; raw replay remains untouched.
from contextvars import ContextVar
_VIEW_MATERIALIZATION = ContextVar('arkdps_view_materialization', default=None)

INSPECTOR_SOURCE_FIELDS = frozenset({
    'name', 'portrait_id', 'present', 'healing', 'shield_absorbed', 'sources',
    'burst_unknown_reason', 'damage_by_type', 'types_available', 'types_stale',
    'observed_skill_coverage', 'observed_skill_active_seconds', 'skill_timed_presence_seconds',
    'presence_complete', 'presence_seconds', 'observed_presence_seconds',
    'active_damage', 'active_healing', 'engagement_damage', 'engagement_healing',
    'event_coverage_complete', 'actor_uid', 'player_uid', 'player_side',
})

_PRESENTATION_UNCHANGED = object()


@dataclass(frozen=True)
class CollectionPresentation:
    """One collection outcome; never a general batch or a source proof.

    The producer has already completed the read/ACK decision. Scene, lifecycle,
    rejection and its accepted sample must cross the UI queue as one item.
    """
    outcome: str
    lifecycle: str | None = None
    scene_changed: bool = False
    scene: object = None
    rejection_changed: bool = False
    sampling_rejection: dict | None = None
    sample: dict | None = None
    error: str | None = None

    def __post_init__(self):
        if (self.outcome not in ('sample', 'retry', 'error')
                or type(self.scene_changed) is not bool or type(self.rejection_changed) is not bool
                or self.lifecycle is not None and not isinstance(self.lifecycle, str)
                or self.sample is not None and (self.outcome != 'sample' or not isinstance(self.sample, dict))
                or self.error is not None and (not isinstance(self.error, str)
                    or self.outcome != 'error' and (self.error != '' or self.lifecycle == 'playing'))
                or self.outcome == 'error' and (self.error is None or self.lifecycle is not None
                    or self.sample is not None or self.rejection_changed)
                or self.outcome in ('sample', 'retry') and self.lifecycle is None
                or self.outcome == 'retry' and self.sample is not None
                or self.sampling_rejection is not None and (not self.rejection_changed
                    or not isinstance(self.sampling_rejection, dict))):
            raise ValueError('invalid collection presentation outcome')

    def events(self):
        """Fixed reducer order; old direct-event callers remain supported."""
        result = []
        if self.scene_changed:
            result.append(('autochess_scene', self.scene))
        if self.lifecycle is not None:
            result.append(('lifecycle', self.lifecycle))
        if self.rejection_changed:
            result.append(('sampling_rejection', self.sampling_rejection))
        if self.sample is not None:
            result.append(('sample', self.sample))
        if self.error is not None:
            result.append(('error', self.error))
        return tuple(result)


def _commit_config(write, publish):
    write()
    publish()


class DesktopState:
    """Single-threaded command owner; collector input is queued by its worker."""
    def __init__(self, directory=None):
        directory = Path(directory) if directory else ROOT / 'runtime'
        self.directory = directory
        self._presentation_revision = 0
        self._materialized_views = dict(owner=self, scopes={}, views={})
        self.store = LayoutStore(directory / 'layout.json')
        loaded = self.store.load()
        self.layout = loaded.layout
        self._performance_timings = TimingWindow(lambda: self.layout.performance_diagnostics,
            lambda kind, data: _write_diagnostic_event(kind, data), source='presentation')
        self.connection_store = ConnectionConfigStore(directory / 'connection.json')
        config = self.connection_store.load()
        self.connection = config.config
        self._event_queue_memory_override = None
        self._event_queue_memory_status_reader = None
        from native_pc.internal_entry import native_hook_candidate_profile, native_hook_candidate_defaults
        self.native_hook_profile = native_hook_candidate_profile(ROOT)
        self.effective_connection = native_hook_candidate_defaults(self.native_hook_profile, self.connection)
        self._source_request_revision = None
        self._source_request_platform = self.connection.platform
        self._awaiting_source = False
        self.warnings = [x for x in (loaded.warning, config.warning) if x]
        if self.native_hook_profile is not None:
            self.warnings.append('此独立便携包固定使用 ArkPie PC 事件后端。')
            if (directory / 'connection.json').is_file():
                self.warnings.append('此目录已有连接设置；本候选不支持迁移旧 runtime。有效来源固定为PC ArkPie、空合作文件，不会自动改写已保存连接。')
        self.history = BattleHistory(directory / 'history')
        self.records = {}
        self.selected = None
        self._previous_selected = None
        self.history_config = PanelConfig(panel_id='history')
        self._history_index = []
        self._history_view_key = None
        self._history_view = None
        self.last = None
        self._autochess_scene = self._sample_scene = None
        self._autochess_scene_announced = False
        self._defense_sample = None
        self._defense_analysis = (None, None, None)
        self._requested_native_root = None
        self._requested_connection = self.connection
        self.last_frame = None
        self.last_progress = 0.
        self.live_analysis = None
        self.boss_live_analysis = None
        self.boss_effective_live_analysis = None
        self.analysis_interrupted = False
        self.error = ''
        self.endpoint_warning = ''
        self.connection_text = '等待定位本局'
        self.diagnostic = None
        self.game_fps_monitor = None
        self.game_fps_journal = None
        self.game_fps_log_error = ''
        self.deferred_log_close = None
        self.event_status = self.event_error = self.lifecycle = None
        self.observer_status = self.observer_error = None
        self.native_pc_bootstrap = None
        self.sampling_rejection = None
        self._waiting_for_connection_sample = False
        self.battle_waiting = False
        self.scanning = False
        self.event_capture_control = dict(supported=False, requested_paused=False, paused=False,
            state='unavailable', revision=0, reason='等待事件观察者就绪', error=None)
        self.history_notice = ''
        self.refresh_history()

    def start_game_fps(self):
        """Independent render observation must survive a blocked battle reader."""
        if self.game_fps_monitor is not None:
            return
        from game_fps import GameFpsMonitor
        context = LogContext(self.directory)

        def warn(message):
            self.game_fps_log_error = message
            _write_diagnostic_event('game-fps', {'code': 'log_write_failed', 'message': message})

        journal = DesktopCaptureJournal(self.directory / 'performance' / 'fps',
            encoder=str, warn=warn, segment_bytes=4 * 1024 ** 2, total_bytes=32 * 1024 ** 2,
            header=lambda _source, **_kwargs: context.header('game_fps', debug_mode=False),
            debug_mode=True, background=True)
        journal.__enter__()
        self.game_fps_journal = journal

        def emit(sample):
            journal.write('game_fps', sample)
            if not journal.retry_at:
                self.game_fps_log_error = ''

        self.game_fps_monitor = GameFpsMonitor(emit=emit, frame_timing=lambda: self.layout.performance_diagnostics)

    def close_game_fps(self, *, journal_deadline=None):
        # Retain ownership when stop fails so final cleanup can retry. The
        # journal cannot be closed while the observer can still publish to it.
        if self.game_fps_monitor is not None:
            self.game_fps_monitor.close()
            self.game_fps_monitor = None
        if self.game_fps_journal is not None:
            self.game_fps_journal.close_deadline = journal_deadline
            self.game_fps_journal.__exit__(None, None, None)
            self.deferred_log_close = self.game_fps_journal.deferred_close
            self.game_fps_journal = None

    def game_fps_snapshot(self):
        if self.game_fps_monitor is None:
            return dict(status='unavailable', source=None, fps=None, error_code='not_running')
        self.game_fps_monitor.configure(self.effective_connection.to_dict(), self.diagnostic)
        result = self.game_fps_monitor.snapshot()
        if self.game_fps_log_error:
            result['log_error'] = self.game_fps_log_error
        return result

    def refresh_history(self):
        result = self.history.list_recent()
        self._install_history(result.records, result.diagnostics)

    def _install_history(self, records, diagnostics):
        self.records = {r.battle_id: r for r in records}
        history = []
        for record in records:
            item = record_display(record)
            # Readable labels and the native id both match, so old records stay searchable.
            names = record.operator_names
            item['search'] = ' '.join((*item['labels'], item['date'], ' '.join(names),
                                      item['stage_raw'] or '')).casefold()
            history.append(item)
        self._history_index = history
        self.history_notice = '；'.join(f'{d.code}: {d.message[:160]}' for d in diagnostics)
        if self.selected is None and records:
            self.selected = records[0]

    def _history_committed(self, result):
        if not isinstance(result, HistoryResult):
            # Legacy in-process callers can still explicitly request a rescan;
            # the collection producer always publishes the committed result.
            self.refresh_history()
            return
        if not result.written:
            return
        if result.recent is not None:
            self._install_history(result.recent, result.diagnostics)
            return
        records = dict(self.records)
        records.update((record.battle_id, record) for record in result.records)
        def order(record):
            data = record.display_metadata()
            return datetime.fromisoformat(data['observed_at'] or data['recorded_at']), record.battle_id
        recent = sorted(records.values(), key=order, reverse=True)[:100]
        self._install_history(recent, result.diagnostics)

    def _invalidate_presentation(self):
        self._presentation_revision += 1
        self._materialized_views = dict(owner=self, scopes={}, views={})

    def add_warning(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def visible_warnings(self):
        # Endpoint health is a live condition: report it only while the latest
        # bind or keepalive is failing, never after capture has recovered.
        return self.warnings + ([self.endpoint_warning] if self.endpoint_warning else [])

    def accept(self, kind, value):
        if kind == 'collection_presentation':
            if not isinstance(value, CollectionPresentation):
                raise ValueError('invalid collection presentation payload')
            # This reducer runs on the stdio owner. A drain limit may stop before
            # or after the item, never between its related presentation fields.
            self._invalidate_presentation()
            for event_kind, event_value in value.events():
                self._accept_event(event_kind, event_value, invalidate=False)
            return
        self._accept_event(kind, value)

    def _accept_event(self, kind, value, *, invalidate=True):
        if kind == 'event_capture_control':
            if (self._awaiting_source and (not isinstance(value, dict)
                    or value.get('source_revision') != self._source_request_revision)):
                return
            if (isinstance(value, dict) and type(value.get('revision')) is int
                    and value['revision'] >= self.event_capture_control['revision']
                    and value.get('state') in ('running', 'pausing', 'paused', 'resuming', 'error', 'unavailable')
                    and all(type(value.get(key)) is bool for key in ('supported', 'requested_paused', 'paused'))):
                keys = ('supported', 'requested_paused', 'paused', 'state', 'revision', 'error', 'reason')
                if 'source_revision' in value:
                    keys += ('source_revision',)
                self.event_capture_control = {key: value.get(key) for key in keys}
            return
        if kind == 'endpoint_warning':
            warning = '' if value is None else str(value)
            if warning != self.endpoint_warning:
                self.endpoint_warning = warning
                self._invalidate_presentation()
            return
        # Every admitted source/quality event is a revision, even at the same frame.
        # FPS is an independent overlay and is read directly from its monitor.
        if invalidate:
            self._invalidate_presentation()
        if kind == 'worker_error':
            # Setup/loop failure can precede a source marker. It is global to
            # the worker, rather than stale data from a retired session.
            self.error = str(value)
            self.scanning = False
            self.analysis_interrupted = True
            return
        if kind == 'connection_source':
            if (isinstance(value, dict) and type(value.get('revision')) is int
                    and value['revision'] == self._source_request_revision
                    and value.get('platform') == self._source_request_platform):
                self._awaiting_source = False
            return
        # The acquisition thread is the sole source-event producer. Its FIFO
        # marker precedes all events for the newly accepted request, so earlier
        # queued events cannot repopulate a superseded connection's status.
        # Archive notifications are global and must survive source transitions.
        if self._awaiting_source and kind != 'history':
            return
        if kind == 'autochess_scene':
            self._autochess_scene_announced = True
            self._set_autochess_scene(value)
        elif kind == 'sample':
            scene = autochess_scene(value) if self._autochess_scene_announced else None
            character_counters = value.get('native_counter_scope') == NATIVE_AUTOCHESS_CHARACTER_COUNTERS
            if scene != self._autochess_scene and not character_counters:
                # A late terminal DTO may finish the cached defense. It cannot
                # take over the live assist or reset the current presentation.
                self._remember_defense(value, scene, late=True)
                return
            self.sampling_rejection = None
            self._waiting_for_connection_sample = False
            if self.last is not None and observation_age(self.last) > CAPTURE_STALE_SECONDS:
                self.analysis_interrupted = True
            self.error = ''
            frame = (value.get('session'), value.get('frame'))
            if frame != self.last_frame:
                self.last_progress = time.monotonic()
                self.last_frame = frame
            self.last = value
            # Newly read unscoped counters remain displayable until the next scene announcement.
            self._sample_scene = self._autochess_scene if character_counters and scene is None else scene
            self.event_status, self.event_error = value.get('event_status'), value.get('event_error')
            self.update_live_analysis(value)
            self._remember_defense(value, scene)
        elif kind == 'error':
            self.error = str(value)
            if self.error:
                self.analysis_interrupted = True
        elif kind == 'warning':
            self.add_warning(value)
        elif kind == 'connection':
            self.connection_text = value
        elif kind == 'diagnostic':
            self.diagnostic = value
        elif kind == 'event':
            self.event_status, self.event_error = value
        elif kind == 'observer':
            self.observer_status, self.observer_error = value
            if self.observer_status == WAITING_OBSERVER:
                # A retry can begin inside read(), without a new scan. Keep the
                # last battle visible but never claim its stream is still live.
                self._waiting_for_connection_sample = True
                self.event_status = self.event_error = None
                self.analysis_interrupted = True
        elif kind == 'native_pc_bootstrap':
            self.native_pc_bootstrap = value
        elif kind == 'sampling_rejection':
            self.sampling_rejection = (dict(code='mapping_unavailable', reason=value['reason'][:200])
                if isinstance(value, dict) and value.get('code') == 'mapping_unavailable'
                and isinstance(value.get('reason'), str) and value['reason'].strip() else None)
            if (self.sampling_rejection and self.effective_connection.platform == 'native_pc'
                    and value.get('scope_code') == NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED):
                self.sampling_rejection['scope_code'] = NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED
                self.analysis_interrupted = True
        elif kind == 'lifecycle':
            self.lifecycle = value
        elif kind == 'battle_waiting':
            self.battle_waiting = value
        elif kind == 'history':
            # The writer already validated/read back this durable record. Do
            # not synchronously rescan every archive on the IPC response path.
            self._history_committed(value)
        elif kind == 'scanning':
            self.scanning = value
            if value:
                self.error = ''
                self.endpoint_warning = ''
                self.observer_status = self.observer_error = None
                # Retain the last battle data, including its coverage gaps, as
                # a stale view. It is not the new connection's event status.
                self.event_status = self.event_error = None
                self._waiting_for_connection_sample = True
                self.analysis_interrupted = True

    def expect_connection_request(self, config, revision):
        self._invalidate_presentation()
        prior = self._requested_connection
        changed = (config.platform != prior.platform or
                   ((config.native_game_root, config.native_pc_event_backend, config.native_pc_event_feed) !=
                    (prior.native_game_root, prior.native_pc_event_backend, prior.native_pc_event_feed)
                    if config.platform == 'native_pc' else
                    (config.adb_path, config.serial) != (prior.adb_path, prior.serial)))
        if changed:
            self._set_autochess_scene(None)
        self._requested_connection = config
        self._requested_native_root = config.native_game_root
        self._source_request_platform = config.platform
        self._source_request_revision = revision if type(revision) is int else None
        # Keep the last battle/history, but never use the prior connection's
        # readiness as permission to start a game for this new request.
        self._awaiting_source = True
        self.native_pc_bootstrap = None
        self.sampling_rejection = None
        self.observer_status = self.observer_error = None
        self.event_status = self.event_error = None
        self.diagnostic = None
        self.error = ''
        self.endpoint_warning = ''
        self.connection_text = '正在准备采集连接'
        self.scanning = True
        self._waiting_for_connection_sample = True
        self.analysis_interrupted = True

    def finish_offline_connection(self):
        self._awaiting_source = False
        self.scanning = False
        self.endpoint_warning = ''
        self.connection_text = '离线模式 · 未连接采集源'

    def _clear_live_source(self):
        self._set_autochess_scene(None)
        self.last = self.last_frame = None
        self.last_progress = 0.
        self.live_analysis = self.boss_live_analysis = self.boss_effective_live_analysis = None
        self.analysis_interrupted = True
        self.error = ''
        self.endpoint_warning = ''
        self.connection_text = '正在切换采集平台'
        self.diagnostic = None
        self.event_status = self.event_error = self.lifecycle = None
        self.observer_status = self.observer_error = None
        self.native_pc_bootstrap = None
        self.sampling_rejection = None
        self.battle_waiting = None
        self.scanning = True
        self._source_request_revision = None
        self._awaiting_source = True

    def _set_autochess_scene(self, scene):
        prior = self._autochess_scene
        if scene == prior:
            return
        self._autochess_scene = scene
        if prior is not None and (scene is None or scene.match != prior.match):
            self._defense_sample = None
            self._defense_analysis = (None, None, None)
            if self._sample_scene is not None:
                self.last = self.last_frame = self._sample_scene = None
                self.live_analysis = self.boss_live_analysis = self.boss_effective_live_analysis = None
        self.analysis_interrupted = True

    def _remember_defense(self, sample, scene, *, late=False):
        active = self._autochess_scene
        if scene is None or active is None or scene.match != active.match:
            return
        payload = sample.get('multiplayer')
        player = _native_local_player(sample)
        if (player is None or payload.get('scope_kind') != 'defense'
                or sample.get('event_status') not in ('recording', 'finished')
                or player['statistics'].get('session') != f"{payload['scope']}:{player['player_uid']}"
                or player['statistics'].get('game_time') != sample.get('game_time')):
            return
        old = self._defense_sample
        same_scope = old is not None and old['multiplayer']['scope'] == payload['scope']
        if same_scope and (sample['frame'] < old['frame'] or sample['game_time'] < old['game_time']):
            return
        current = scene == active and scene.phase == 4 and scene.scope == payload['scope']
        if not current and not (same_scope and sample.get('state') == 3):
            return
        if old is not None and _defense_has_settlement(old) and not _defense_has_settlement(sample):
            # Preparation can still show the last defense with observed output.
            return
        # Keep the review data independent of the live sample, excluding the
        # shared world statistics journal.
        self._defense_sample = deepcopy({key: sample[key] for key in (
            'native_counter_scope', 'multiplayer', 'battle_id', 'session', 'game_time',
            'battle_metadata', 'event_status', 'event_error', 'frame', 'state', 'enemy'
        ) if key in sample})
        if not late:
            self._defense_analysis = deepcopy(
                (self.live_analysis, self.boss_live_analysis, self.boss_effective_live_analysis))
        else:
            self._defense_analysis = (None, None, None)

    def _presented_battle(self):
        sample = self.last or {}
        analysis = (self.live_analysis, self.boss_live_analysis, self.boss_effective_live_analysis)
        scene, defense = self._autochess_scene, self._defense_sample
        if (sample.get('native_counter_scope') == NATIVE_AUTOCHESS_CHARACTER_COUNTERS
                and self._sample_scene == scene):
            return sample, None, analysis, None
        if scene is None:
            multiplayer = _preparing_multiplayer() if self.lifecycle == 'preparing' else sample.get('multiplayer')
            return sample, multiplayer, analysis, None
        if scene.phase in (4, 5, 6):
            multiplayer = sample.get('multiplayer') or {}
            kind = {4: 'defense', 5: 'assist', 6: 'boss'}[scene.phase]
            if (self._sample_scene == scene and multiplayer.get('scope') == scene.scope
                    and multiplayer.get('scope_kind') == kind and multiplayer.get('available') is True):
                return sample, multiplayer, analysis, None
            if scene.phase == 4:
                return {}, None, (None,) * 3, '等待本轮防御数据'
            label = '当前协防战场' if scene.phase == 5 else '当前首领战场'
            return dict(statistics=dict(rows={}, display_scope_label=label)), None, (None,) * 3, label + ' · 等待数据'
        if defense is not None:
            multiplayer = defense['multiplayer']
            note = f"上一场防御 · 第 {multiplayer['native_round']} 回合"
            return defense, dict(multiplayer, previous_defense=True, note=note), self._defense_analysis, note
        return {}, _preparing_multiplayer(), (None,) * 3, None

    def update_live_analysis(self, sample):
        """Keep one chart sample and its in-process observed peak per battle."""
        statistics = _display_statistics(sample)
        battle_id = _display_analysis_identity(sample)
        game_time = statistics.get('game_time', sample.get('game_time'))
        previous = self.live_analysis
        same_battle = previous is not None and previous['battle_id'] == battle_id
        if not same_battle:
            self.live_analysis = None
            self.boss_live_analysis = None
            self.boss_effective_live_analysis = None
            self.analysis_interrupted = False
        if (not isinstance(battle_id, str) or not battle_id or
                type(game_time) not in (float, int) or not math.isfinite(game_time) or game_time < 0 or
                observation_age(sample) > 2 or (same_battle and game_time < previous['game_time'])):
            self.analysis_interrupted = True
            return

        terminal = statistics.get('ended') is True or self.lifecycle in ('ended', 'frozen', 'finalizing')
        _, analysis_rows, _ = self._scope_rows(PanelConfig(), statistics, context=self._materialized_views)
        team_recent, operators = live_damage_rates(statistics, game_time, prepared_rows=analysis_rows)
        scope_label = statistics.get('display_scope_label')
        character_counters = sample.get('native_counter_scope') == NATIVE_AUTOCHESS_CHARACTER_COUNTERS
        if scope_label and not character_counters:
            for operator in operators:
                row = statistics['rows'][operator['owner_id']]
                operator.update(player_uid=row['player_uid'], actor_uid=row['unique_id'])
        complete, _, _ = team_status(statistics)
        team_total = team_totals(statistics)['damage'] if complete else None
        if team_total is not None and (not math.isfinite(team_total) or team_total < 0):
            team_total = None
        if not complete or terminal:
            team_recent = None
        if terminal:
            for operator in operators:
                operator['recent_dps'] = None

        events_current = sample.get('event_status') in (None, 'ready', 'recording', 'finished')
        observed, contributions = None, {}
        if not character_counters and not terminal and team_recent is None:
            observed, contributions = observed_live_damage_rate(
                statistics, operators, game_time, events_current=events_current)

        segment = previous['segment'] if same_battle else 0
        peak = previous['observed_peak_dps'] if same_battle else None
        if same_battle:
            # A new deployment can shorten the window. A current hit ledger
            # can also keep the trace continuous when a counter is unavailable.
            had_rate = previous['team_recent_dps'] is not None or 'observed_team_recent_dps' in previous
            all_rates_observed = observed is not None and len(contributions) == len(operators)
            lost_coverage = (
                previous['team_total_damage'] is not None and team_total is None and not all_rates_observed
                or had_rate and team_recent is None and observed is None and not terminal
            )
            if self.analysis_interrupted or lost_coverage:
                segment += 1
        if team_recent is not None:
            peak = team_recent if peak is None else max(peak, team_recent)
        average = team_total / game_time if team_total is not None and game_time > 0 else None
        self.live_analysis = dict(
            battle_id=battle_id, game_time=game_time, segment=segment,
            team_recent_dps=team_recent,
            team_average_dps=average if average is not None and math.isfinite(average) else None,
            observed_peak_dps=peak, team_total_damage=team_total, operators=operators)
        if scope_label:
            self.live_analysis['scope_label'] = scope_label
        if observed is not None:
            self.live_analysis['observed_team_recent_dps'] = observed
            if observed > 0:
                self.live_analysis['observed_contributions'] = contributions
        # A partial peak is a display fallback only. Never seed the full-team
        # maximum with a short window, even when its rate is higher.
        if peak is None and not character_counters:
            partial_peak = previous.get('partial_peak_dps') if same_battle else None
            if observed is not None:
                partial_peak = observed if partial_peak is None else max(partial_peak, observed)
            if partial_peak is not None:
                self.live_analysis['partial_peak_dps'] = partial_peak
        if team_total is None and not character_counters:
            observed_total = observed_live_damage_total(analysis_rows)
            if observed_total is not None:
                self.live_analysis['observed_team_total_damage'] = observed_total
                if game_time > 0 and math.isfinite(observed_average := observed_total / game_time):
                    self.live_analysis['observed_team_average_dps'] = observed_average
        for effective, state_field in ((False, 'boss_live_analysis'), (True, 'boss_effective_live_analysis')):
            config = PanelConfig(boss_only=True, effective_only=effective)
            boss_statistics, boss_rows, _ = self._scope_rows(config, statistics, context=self._materialized_views)
            previous_boss = getattr(self, state_field)
            if boss_statistics['boss_damage_available'] or previous_boss is not None:
                setattr(self, state_field, self.boss_trend_point(
                    boss_statistics, battle_id, game_time, previous_boss,
                    terminal=terminal, covered=events_current, effective=effective, prepared_rows=boss_rows))
        self.analysis_interrupted = False

    def boss_trend_point(self, statistics, battle_id, game_time, previous, *,
                         terminal, covered, effective=False, prepared_rows=None):
        settled = settled_boss_damage_rates(statistics, game_time, effective=effective, prepared_rows=prepared_rows)
        if settled is None:
            team_recent, operators = live_damage_rates(statistics, game_time, effective=effective)
            complete, _, _ = team_status(statistics)
        else:
            team_recent, operators = settled
            complete = team_recent is not None
        if not complete or terminal or not covered or team_unassigned_hits(statistics, boss_scope=True):
            team_recent = None
        if terminal or not covered:
            for operator in operators:
                operator['recent_dps'] = None
                if 'observed_recent_dps' in operator:
                    operator['observed_recent_dps'] = None
        segment = 0
        if previous is not None:
            segment = previous['segment']
            def operator_rate(row):
                return row['recent_dps'] if row['recent_dps'] is not None else row.get('observed_recent_dps')
            current_rates = {row['owner_id']: operator_rate(row) for row in operators}
            lost_coverage = not terminal and (
                previous['team_recent_dps'] is not None and team_recent is None
                or any(operator_rate(row) is not None and current_rates.get(row['owner_id']) is None
                       for row in previous['operators']))
            if self.analysis_interrupted or lost_coverage:
                segment += 1
        return dict(battle_id=battle_id, game_time=game_time, segment=segment,
                    team_recent_dps=team_recent, operators=operators)

    def _sampling_rejection_label(self):
        rejection = self.sampling_rejection
        if rejection.get('scope_code') != NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED:
            return '当前样本未通过归属校验：' + rejection['reason']
        if self.observer_status == 'snapshot_only':
            return '卫戍小局 · 暂无可靠的原生角色累计'
        if self.observer_status in ('failed', 'incompatible', 'stopped'):
            detail = (self.observer_error or '').partition('\n')[0][:120]
            return '卫戍小局 · 事件观察不可用' + (f'（{detail}）' if detail else '')
        return '卫戍小局 · 等待确认阶段和玩家的逐次事件归属'

    def status(self):
        if self.scanning:
            return 'locating', '正在定位 · 保留最后有效记录'
        if self.error:
            return 'disconnected', '连接断开 / 读取中断 · 显示最后有效记录'
        if self.sampling_rejection:
            label = self._sampling_rejection_label()
            if self.last:
                label += ' · 保留最后有效记录'
                if observation_age(self.last) > CAPTURE_STALE_SECONDS:
                    return 'stale', '数据已过期 · ' + label
            return 'sampling_rejected', label
        if self._waiting_for_connection_sample:
            return ('frozen', '等待新连接的可靠样本 · 上次快照') if self.last else (
                'waiting', '等待新连接的可靠样本')
        if self.lifecycle == 'preparing':
            return 'preparing', ('战斗准备中 · 保留上一局统计' if self.last else '战斗准备中')
        if not self.last:
            return 'waiting', '等待战斗数据'
        if self.lifecycle in ('ended', 'finalizing', 'frozen'):
            return self.lifecycle, {'ended': '战斗结束', 'finalizing': '等待结算确认', 'frozen': '战局冻结'}[self.lifecycle]
        if observation_age(self.last) > CAPTURE_STALE_SECONDS:
            return 'stale', '数据已过期 · 等待下一次可靠采样 · 保留最后有效记录'
        if time.monotonic() - self.last_progress > .8:
            return 'paused', '暂停 / 等待战斗推进'
        if (self.event_status in ('gap', 'failed', 'unavailable')
                and self.effective_connection.platform != 'native_pc'):
            return 'degraded', '正在统计 · 事件降级'
        return 'live', '正在统计'

    def _scope_rows(self, config, statistics, *, history=False, context=None):
        # Projection wrappers are shallow; the raw rows identify the accepted scope.
        # Revision binds same-frame money/quality changes; retain rows to prevent id reuse.
        scope_key = (self._presentation_revision, id(statistics.get('rows')), statistics.get('session'),
                     statistics.get('game_time'), statistics.get('native_counter_scope'),
                     statistics.get('event_only_projection'), statistics.get('display_scope_label'),
                     config.boss_scope, config.effective_only if config.boss_scope else False, history)
        if context is not None and scope_key in context['scopes']:
            _, scoped, rows = context['scopes'][scope_key]
        else:
            scoped = display_statistics(panel_statistics(config, statistics, history=history))
            rows = rows_from_statistics(scoped)
            if context is not None:
                context['scopes'][scope_key] = statistics, scoped, rows
        return scoped, rows, scope_key

    def view(self, config, statistics, complete=None, event=None):
        context = _VIEW_MATERIALIZATION.get()
        context = context if context is not None and context['owner'] is self else None
        statistics, rows, scope_key = self._scope_rows(config, statistics,
            history=event is not None and not event.live, context=context)
        view_key = (scope_key, config, complete, event, self.layout.number_units)
        if context is not None and view_key in context['views']:
            return deepcopy(context['views'][view_key])
        source = statistics.get('rows') or {}
        number_units = self.layout.number_units
        if complete is None or config.boss_scope:
            complete, reason, note = team_status(statistics, number_units)
        else:
            reason, note = '', ''
        if statistics.get('event_only_projection') is True:
            scope_label = statistics.get('display_scope_label') or '当前玩家'
            reason = f'原生累计未知，以下仅含{scope_label}的已观察结算'
            note = '已观察结算口径；未覆盖区间保持未知'
            if config.category is Category.HEALING:
                reason = f'仅统计{scope_label}已观察到的治疗'
                note = '仅统计归属已确认的治疗事件'
        if config.boss_scope:
            reason = statistics['boss_damage_reason'] or reason
            complete = complete and statistics['boss_damage_available']
            note = ''
        team_total_complete = team_rate_complete = True
        coverage_note = ''
        if config.category is Category.DAMAGE:
            unassigned = team_unassigned_hits(statistics, boss_scope=config.boss_scope)
            if unassigned:
                team_total_complete = not (config.effective_only or config.boss_scope)
                settlement = statistics.get('settlement_unassigned') or {}
                team_rate_complete = team_total_complete and not (
                    config.rate_basis is RateBasis.ENGAGEMENT and 'unscoped_hits' in settlement)
                if config.boss_scope:
                    coverage_note = f'首领伤害覆盖不完整 · {unassigned} 次命中的归属或目标待确认'
                elif not team_total_complete or not team_rate_complete:
                    scope = '有效伤害' if config.effective_only else '接敌伤害'
                    pending = ('次伤害命中未归属' if 'unscoped_hits' in settlement
                               else '次命中的归属或目标待确认')
                    coverage_note = f'全队{scope}覆盖不完整 · {unassigned} {pending}'
            if player_resource_gap(statistics):
                event_total = config.effective_only or config.boss_scope or statistics.get('event_only_projection')
                if event_total:
                    team_total_complete = False
                if event_total or config.rate_basis is RateBasis.ENGAGEMENT:
                    team_rate_complete = False
                    coverage_note = ' · '.join(filter(None, (coverage_note, '存在未绑定原击的资源变化')))
        view = asdict(render_panel(config, rows,
                                   team_complete=complete, team_reason=reason,
                                   team_note=note, team_coverage_note=coverage_note,
                                   team_total_complete=team_total_complete,
                                   team_rate_complete=team_rate_complete,
                                   event=event, number_units=number_units))
        if config.boss_scope:
            view['boss_damage_available'] = statistics['boss_damage_available']
            view['boss_damage_reason'] = statistics['boss_damage_reason']
        ranking_complete = team_rate_complete if config.ranking is Ranking.DPS else team_total_complete
        view['empty_text'] = empty_text(config, source, complete and ranking_complete, view)
        view['rates'] = detail_rates(
            rows, event, effective=config.effective_only and config.category is Category.DAMAGE,
            number_units=number_units)
        for entry in view['entries']:
            entry['bar_color'] = {'damage': '#F2AC7A', 'healing': '#73B78A', 'shield': '#9ABFCE'}[config.category.value]
            entry['portrait_id'] = source[entry['owner_id']]['portrait_id']
        view['source'] = {owner: {key: deepcopy(value) for key, value in row.items() if key in INSPECTOR_SOURCE_FIELDS}
                          for owner, row in source.items()}
        if scope_label := statistics.get('display_scope_label'):
            view['scope_label'] = scope_label
            view['title'] = f"{scope_label} · {view['title']}"
        if context is not None:
            context['views'][view_key] = deepcopy(view)
        return view

    def _actor_view(self, config, statistics, actors, *, side=None, player_uid=None, event=None):
        view = self.view(config, statistics, event=event)
        view['source'] = dict(view['source'])
        for actor in actors or ():
            if not isinstance(actor, dict):
                continue
            owner = actor.get('owner_id') or actor.get('actor_id')
            if owner not in view['source']:
                continue
            uid = actor.get('uid', actor.get('actor_uid', actor.get('unique_id')))
            identity = dict(actor_uid=uid, player_side=side if side is not None else actor.get('player_side'))
            if (owner_uid := player_uid if player_uid is not None else actor.get('player_uid')) is not None:
                identity['player_uid'] = owner_uid
            view['source'][owner] = dict(view['source'][owner], **identity)
            for entry in view['entries']:
                if entry['owner_id'] == owner:
                    entry.update(identity)
        return view

    def _selected_history(self):
        if self.selected is None:
            self._history_view_key = self._history_view = None
            return None
        key = self.selected, self.history_config, self.layout.number_units, self.layout.multiplayer_enabled
        if key != self._history_view_key:
            event_status = self.selected.event_status
            if self.selected.metadata.get('platform') == 'native_pc' and event_status == 'unavailable':
                event_status = 'snapshot_only'
            event = EventAvailability(event_status, self.selected.event_error, live=False)
            sample = self.selected.last_sample
            unverified = self.selected.unverified_autochess_scope
            multiplayer = None if unverified else sample.get('multiplayer')
            if (sample.get('native_counter_scope') == 'events_only'
                    and isinstance(multiplayer, dict) and multiplayer.get('schema_version') == 2):
                player = _native_display_source(sample)
                statistics = _display_statistics(sample, source=player)
                view = (self._actor_view(self.history_config, statistics, player.get('actor_ledgers'),
                            side=player.get('player_side'), player_uid=player.get('player_uid'), event=event)
                        if player else self.view(self.history_config, statistics, event=event))
            else:
                view = self.view(self.history_config, record_statistics(self.selected, for_panel=True), event=event)
            if unverified and not view['source']:
                view['empty_text'] = '这条卫戍快照没有可核实的角色累计记录。' + AUTOCHESS_SNAPSHOT_NOTE
            self._history_view = dict(
                record_display(self.selected),
                view=view, multiplayer=(self.multiplayer_view(multiplayer, event=event)
                                        if self.layout.multiplayer_enabled and
                                         self.selected.metadata.get('platform') == 'native_pc' and
                                        (multiplayer or {}).get('collection_mode') != 'local' else None),
                event_status=self.selected.event_status, event_error=event.error)
            self._history_view_key = key
        return self._history_view

    def event_queue_memory_requested(self):
        return (self._event_queue_memory_override if self._event_queue_memory_override is not None
                else self.connection.event_queue_memory_mib)

    def event_queue_memory_view(self):
        configured = self.event_queue_memory_requested()
        config = self.effective_connection
        applicable = _pc_capture_interceptor(config) is not None
        actual = None
        if callable(self._event_queue_memory_status_reader):
            try:
                actual = self._event_queue_memory_status_reader()
            except Exception:
                pass  # A diagnostic getter cannot invalidate the desktop snapshot.
        effective = actual.get('effective_mib') if isinstance(actual, dict) else None
        known = (applicable and isinstance(actual, dict) and actual.get('applicable') is True
                 and actual.get('supported') is True and type(effective) is int and 512 <= effective <= 2048)
        pending = known and effective != configured
        return dict(configured_mib=configured, saved_mib=self.connection.event_queue_memory_mib,
                    override_mib=self._event_queue_memory_override,
                    effective_mib=effective if known else None, applicable=applicable,
                    supported=(actual.get('supported') if applicable and isinstance(actual, dict)
                               and type(actual.get('supported')) is bool else None),
                    pending_restart=pending, effective_known=known,
                    status='not_applicable' if not applicable else 'unavailable' if not known else
                           'pending_restart' if pending else 'active')

    def multiplayer_view(self, payload, *, event=None):
        """Render the same statistics model in a player/actor-scoped view."""
        if not isinstance(payload, dict) or payload.get('schema_version') not in (1, 2):
            return None
        result = dict(payload)
        native = payload['schema_version'] == 2
        raw_players = payload.get('players') or ()
        if native:
            slots = {}
            for raw in raw_players:
                slot = raw.get('slot') if isinstance(raw, dict) else None
                if type(slot) is int and 1 <= slot <= 4:
                    slots[slot] = None if slot in slots else raw
            raw_players = [slots.get(slot) or _unknown_player(slot) for slot in range(1, 5)]
        players = []
        for raw in raw_players:
            if not isinstance(raw, dict):
                continue
            player = dict(raw)
            side = player.get('player_side')
            position = player.get('slot') if native else side
            if type(position) is not int or not 1 <= position <= 4:
                continue
            if native:
                uid = player.get('player_uid')
                if (not valid_player_uid(uid) or sum(row.get('player_uid') == uid
                        for row in raw_players if isinstance(row, dict)) != 1):
                    player = _unknown_player(position)
                elif payload.get('available') is not True:
                    player.update({key: value for key, value in _unknown_player(position).items()
                                   if key not in ('slot', 'player_uid', 'player_name', 'label')})
            statistics = player.get('statistics') or {'rows': {}}
            if native and isinstance(player.get('statistics'), dict):
                statistics = _event_only_statistics(statistics)
            config = PanelConfig(panel_id=f'multiplayer-{position}', effective_only=True,
                                 ranking=Ranking.TOTAL, rate_basis=RateBasis.ENGAGEMENT,
                                 title='已观察有效伤害 · 接敌 DPS')
            player['view'] = self._actor_view(config, statistics, player.get('actor_ledgers'),
                                            side=player.get('player_side'),
                                            player_uid=player.get('player_uid') if native else None,
                                            event=event)
            def display(exact_key, observed_key):
                exact, observed = player.get(exact_key), player.get(observed_key)
                valid = lambda value: (type(value) in (int, float)
                                       and math.isfinite(value) and value >= 0)
                if valid(exact):
                    return format_compact(exact, self.layout.number_units)
                if valid(observed):
                    return '已观察 ' + format_compact(observed, self.layout.number_units)
                return '未知'
            player['display'] = dict(
                damage=display('damage', 'observed_damage'),
                dps=display('dps', 'observed_dps'),
                recent_dps=display('recent_dps', 'observed_recent_dps'),
                coverage='；'.join(player.get('reasons') or ())
                    or ('已观察结算事件' if player.get('observed_damage') is not None else '尚无可靠输出证据'))
            window = player.get('observed_window')
            if (isinstance(window, (list, tuple)) and len(window) == 2
                    and all(type(value) in (int, float) and math.isfinite(value) for value in window)):
                player['window_text'] = f'观察 {window[0]:.1f}—{window[1]:.1f} 游戏秒'
            # The rendered view owns the wire-facing source and details. Keep
            # the raw statistics/actor ledgers only in samples and archives.
            player.pop('statistics', None)
            player.pop('actor_ledgers', None)
            players.append(player)
        result['players'] = players
        return result

    @timing_batch
    def snapshot(self):
        # Bound the cache independently of layout editing or a long paused scope.
        # Ordinary polls share immutable projection work; age/FPS/IPC overlays below
        # remain live. Each accept/config/source transition invalidates the revision.
        if len(self._materialized_views['views']) >= 128 or len(self._materialized_views['scopes']) >= 128:
            self._materialized_views = dict(owner=self, scopes={}, views={})
        token = _VIEW_MATERIALIZATION.set(self._materialized_views)
        try:
            return self._snapshot()
        finally:
            _VIEW_MATERIALIZATION.reset(token)

    def _snapshot(self):
        sample, multiplayer, analysis, presentation_note = self._presented_battle()
        desired = self.layout.multiplayer_enabled
        supported = self.effective_connection.platform == 'native_pc'
        counter_scope = sample.get('native_counter_scope')
        character_counters = counter_scope == NATIVE_AUTOCHESS_CHARACTER_COUNTERS
        scene = None if character_counters else self._autochess_scene
        detail_mode = None
        if scene is not None and scene.phase in (4, 6):
            detail_mode = scene.collection_mode
        elif (scene is not None and scene.phase in (7, 8)
              and (multiplayer or {}).get('previous_defense') is True):
            detail_mode = multiplayer.get('collection_mode')
        # Assist acquires its whole verified battlefield even when the
        # separate teammate detail is disabled in settings.
        active = supported and (detail_mode == 'all' if detail_mode in ('all', 'local') else desired)
        scope_unverified = (supported and scene is None and counter_scope != 'events_only'
                            and 'AUTOCHESS' in str((sample.get('battle_metadata') or {}).get('stage_id', '')).upper())
        local_player = _native_display_source(sample)
        stats = _display_statistics(sample, source=local_player)
        if multiplayer and multiplayer.get('previous_defense') is True:
            stats = dict(stats, display_scope_label=multiplayer['note'])
        status, label = self.status()
        if character_counters and status == 'live':
            label = NATIVE_AUTOCHESS_CHARACTER_LABEL
        if presentation_note is not None:
            if self.scanning or self.error or self._waiting_for_connection_sample or self.sampling_rejection:
                label += ' · ' + presentation_note
            else:
                status = 'preparing' if multiplayer and multiplayer.get('previous_defense') else 'waiting'
                label = presentation_note
        live_stage = stage_names.resolve((sample.get('battle_metadata') or {}).get('stage_id'))
        has_live_stage = bool((sample.get('battle_metadata') or {}).get('stage_id'))
        live_event_status = (self.observer_status if self._waiting_for_connection_sample
                             else sample.get('event_status', self.event_status))
        live_event_error = (self.observer_error if self._waiting_for_connection_sample
                            else sample.get('event_error', self.event_error))
        if self.effective_connection.platform == 'native_pc' and live_event_status in (None, 'unavailable'):
            live_event_status = self.observer_status or 'snapshot_only'
            if self.observer_status not in (None, 'snapshot_only'):
                live_event_error = self.observer_error
        live_event = EventAvailability(status=live_event_status,
                                       error=live_event_error, live=True,
                                       recovery=sample.get('event_recovery') if not self._waiting_for_connection_sample else None)
        event_status, event_error = self.event_status, self.event_error
        if event_status is None or self.observer_status in (
                WAITING_GAME_INIT, WAITING_OBSERVER, 'disabled', 'failed', 'incompatible', 'stopped', 'snapshot_only'):
            event_status, event_error = self.observer_status, self.observer_error
        return dict(protocol=PROTOCOL_VERSION, layout=self.layout.to_dict(),
                    native_hook_candidate=self.native_hook_profile,
                    event_capture_control=dict(self.event_capture_control),
                    connection_config=self.connection.to_dict(), warnings=self.visible_warnings(),
                    event_queue_memory=self.event_queue_memory_view(),
                    effective_connection_config=self.effective_connection.to_dict(),
                    totals=team_totals({} if character_counters else stats), native_counter_scope=counter_scope,
                    status=status, status_text=label, error=self.error,
                    battle_waiting=self.battle_waiting,
                    connection_text=self.connection_text, diagnostic=self.diagnostic,
                    game_fps=self.game_fps_snapshot(),
                    observer_status=self.observer_status, event_status=self.event_status,
                    observer_wait_hint=(observer_wait_hint(self.observer_error)
                                        if self.observer_status == WAITING_OBSERVER else None),
                    native_pc_bootstrap=self.native_pc_bootstrap,
                    sampling_rejection=self.sampling_rejection,
                    event_text=event_label(event_status, event_error),
                    battle_id=sample.get('battle_id', sample.get('session')),
                    game_time=stats.get('game_time', sample.get('game_time')),
                    stage=live_stage.label if has_live_stage else None,
                    stage_code=live_stage.code or None, stage_name=live_stage.name or None,
                    stage_raw=live_stage.raw, stage_detail=live_stage.detail,
                    stage_known=live_stage.known,
                    panels=[self._actor_view(p, stats, local_player.get('actor_ledgers'),
                                side=local_player.get('player_side'), player_uid=local_player.get('player_uid'),
                                event=live_event) if local_player else self.view(p, stats, None, live_event)
                            for p in self.layout.panels],
                    multiplayer_supported=supported, multiplayer_active=active,
                    multiplayer_mode_pending=supported and active != desired,
                    multiplayer_scope_unverified=scope_unverified,
                    multiplayer_scope_detail=('仅显示按角色汇总的原生累计' if character_counters else
                                              sample.get('autochess_scope_detail') if scope_unverified else None),
                    multiplayer=(self.multiplayer_view(multiplayer, event=live_event)
                                 if active and (multiplayer or {}).get('collection_mode') != 'local' else None),
                    live_analysis=analysis[0],
                    boss_live_analysis=analysis[1],
                    boss_effective_live_analysis=analysis[2],
                    enemy=display_enemies(sample.get('enemy')) if sample.get('enemy') else
                        dict(status='starting', error=None, ready=False, rows=[], totals={}, series=[]),
                    history=self._history_index, history_selected=self._selected_history(),
                    history_notice=self.history_notice)

    def persist(self, layout, commit=_commit_config):
        def publish():
            self._invalidate_presentation()
            self.layout = layout

        commit(lambda: self.store.save(layout), publish)

    def command(self, cmd, *, commit=_commit_config):
        def persist(layout):
            self.persist(layout, commit)

        if type(cmd.get('version')) is not int or cmd.get('version') != PROTOCOL_VERSION:
            raise ValueError('不支持的 worker 协议版本')
        op = cmd['op']
        if op == 'snapshot':
            return None
        if op in ('panel_add', 'panel_duplicate'):
            config = PanelConfig(panel_id=str(uuid4()))
            if op == 'panel_duplicate':
                old = next(p for p in self.layout.panels if p.panel_id == cmd['panel_id'])
                config = replace(old, panel_id=config.panel_id)
            persist(replace(self.layout, panels=self.layout.panels + (config,)))
        elif op == 'panel_update':
            config = PanelConfig.from_dict(cmd['config'])
            if config.panel_id not in {p.panel_id for p in self.layout.panels}:
                raise ValueError('源面板已删除')
            persist(replace(self.layout, panels=tuple(config if p.panel_id == config.panel_id else p
                                                          for p in self.layout.panels)))
        elif op == 'panel_delete':
            panels = tuple(p for p in self.layout.panels if p.panel_id != cmd['panel_id'])
            if not panels:
                raise ValueError('至少保留一个面板')
            panel_id = cmd['panel_id']
            persist(replace(self.layout, panels=panels,
                                 huds=tuple(h for h in self.layout.huds if h.panel_id != panel_id),
                                 hud_styles=tuple((key, style) for key, style in self.layout.hud_styles
                                                  if key != panel_id)))
        elif op == 'theme':
            persist(replace(self.layout, theme=cmd['theme']))
        elif op == 'number_units':
            persist(replace(self.layout, number_units=cmd['number_units']))
        elif op == 'multiplayer_enabled':
            enabled = cmd.get('enabled')
            if type(enabled) is not bool:
                raise ValueError('卫戍队友DPS开关必须是布尔值')
            if enabled != self.layout.multiplayer_enabled:
                persist(replace(self.layout, multiplayer_enabled=enabled))
        elif op == 'event_queue_memory':
            value = event_queue_memory_mib(cmd.get('value'))
            config = ConnectionConfig.from_dict(dict(self.connection.to_dict(), event_queue_memory_mib=value))
            def publish():
                self.connection = config
                self._event_queue_memory_override = None

            commit(lambda: self.connection_store.save(config), publish)
        elif op == 'performance_diagnostics':
            enabled = cmd.get('enabled')
            if type(enabled) is not bool:
                raise ValueError('性能计时开关必须是布尔值')
            if enabled != self.layout.performance_diagnostics:
                persist(replace(self.layout, performance_diagnostics=enabled))
        elif op == 'debug_mode':
            enabled = cmd.get('enabled')
            if type(enabled) is not bool:
                raise ValueError('调试模式开关必须是布尔值')
            if enabled != self.layout.debug_mode:
                persist(replace(self.layout, debug_mode=enabled))
        elif op == 'event_pause':
            if type(cmd.get('paused')) is not bool:
                raise ValueError('事件暂停开关必须是布尔值')
        elif op == 'hud_style':
            panel_id = cmd['panel_id']
            if panel_id not in {p.panel_id for p in self.layout.panels}:
                raise ValueError('HUD 源面板已删除')
            styles = dict(self.layout.hud_styles)
            if cmd['style'] is None:
                styles.pop(panel_id, None)
            else:
                styles[panel_id] = HudStyle.from_dict(cmd['style'])
            persist(replace(self.layout, hud_styles=tuple(styles.items())))
        elif op == 'placement':
            known = {p.panel_id for p in self.layout.panels}
            huds = tuple(HudPlacement.from_dict(h) for h in cmd['huds'])
            if any(h.panel_id not in known for h in huds):
                raise ValueError('HUD 源面板已删除')
            persist(replace(self.layout, gui=GuiGeometry.from_dict(cmd['gui']), huds=huds,
                                 side_mode=cmd.get('side_mode', self.layout.side_mode)))
        elif op == 'history_refresh':
            self.refresh_history()
        elif op == 'history_select':
            selected = self.records[cmd['battle_id']]
            if self.selected is None or selected.battle_id != self.selected.battle_id:
                self._previous_selected, self.selected = self.selected, selected
        elif op == 'history_config':
            self.history_config = PanelConfig.from_dict(dict(cmd['config'], panel_id='history'))
        elif op == 'export':
            battle_id = cmd['battle_id']
            # The save dialog can outlive a pending selection or an archive refresh.
            record = next((record for record in (self.selected, self._previous_selected)
                           if record is not None and record.battle_id == battle_id), None)
            if record is None:
                record = self.records.get(battle_id)
            if record is None:
                raise ValueError('无法找到要导出的战绩')
            if cmd['format'] == 'json':
                payload = json_bytes(record)
            elif cmd['format'] == 'png':
                payload = base64.b64decode(cmd['payload'], validate=True)
                if not payload.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise ValueError('无效 PNG')
            else:
                raise ValueError('未知导出格式')
            write_export(cmd['path'], payload, history_directory=self.history.directory,
                         overwrite=bool(cmd.get('overwrite', False)))
            return '已保存：' + Path(cmd['path']).name
        elif op == 'connection_apply':
            config = ConnectionConfig.from_dict(cmd['config'])
            from native_pc.internal_entry import validate_native_hook_candidate_connection
            validate_native_hook_candidate_connection(self.native_hook_profile, config)
            if config.platform == 'mumu' and not config.auto_detect and not config.serial:
                raise ValueError('自动检测关闭时必须填写端口地址')
            enabled = cmd['events']
            if not isinstance(enabled, bool):
                raise ValueError('事件开关必须为布尔值')
            old_layout = self.layout
            candidate_layout = replace(old_layout, event_observation=enabled)

            def write():
                self.store.save(candidate_layout)
                try:
                    self.connection_store.save(config)
                except Exception as exc:
                    try:
                        self.store.save(old_layout)
                    except Exception as rollback:
                        raise RuntimeError(
                            f'连接配置保存失败：{exc}；旧布局回滚失败：{rollback}') from exc
                    raise

            def publish():
                self.layout = candidate_layout
                self.connection = config
                if config.platform != self.effective_connection.platform:
                    self._clear_live_source()
                self.effective_connection = config

            commit(write, publish)
        else:
            raise ValueError('未知命令：' + str(op))
        return None


def _capture_retry_cause(error):
    # A busy wrapper can conceal a deeper read or transport failure.
    for _ in range(16):
        if error.__cause__ is None:
            return error
        error = error.__cause__
    return None


def _capture_retry_code(error, observation_kind, observation_reason):
    if observation_kind == 'scope_unavailable' and observation_reason == NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED:
        return 'autochess_scope_unverified'
    if isinstance(error, MappingRetry):
        return 'mapping_unavailable'
    code = ('lifecycle_transition' if observation_kind in ('waiting', 'preparing', 'terminal', 'end', 'gap')
            else 'capture_retry')
    error = _capture_retry_cause(error)
    if isinstance(error, CallbackBusyMark):
        return 'callback_busy'
    if isinstance(error, NativeClockBusy):
        return 'native_clock_busy'
    if isinstance(error, BarrierBusy):
        return 'event_barrier_busy'
    if isinstance(error, (SnapshotGap, FrameMismatch, OSError)):
        return 'read_failed'
    if isinstance(error, ObserverReadRetry):
        return 'observer_retry'
    if isinstance(error, SampleUnavailable):
        return 'sample_unavailable'
    return code


class _CaptureHealth:
    """Report gaps in the worker's accepted acquisition clock."""

    def __init__(self, emit):
        self.emit = emit
        self.reset()

    def reset(self):
        self.generation = None
        self.captured = None
        self._clear_episode()

    def _clear_episode(self):
        self.gap_since = self.last_notice = self.reason = None
        self.retries = 0
        self.native_window = {}
        self.pair_mismatches = {}

    def observe(self, *, now, started, generation, active, captured=None, code=None, native_window=None,
                pair_mismatch=None):
        if not active:
            self.reset()
            return
        if generation != self.generation:
            self.reset()
            self.generation = generation
        if code is not None and self.captured is not None:
            self.reason = code
            self.retries += 1
            if code == 'read_failed' and type(pair_mismatch) is str and pair_mismatch in PairMismatch.MESSAGES:
                self.pair_mismatches[pair_mismatch] = self.pair_mismatches.get(pair_mismatch, 0) + 1
            if native_window is not None:
                for key, value in native_window.items():
                    self.native_window[key] = self.native_window.get(key, 0) + value
        if type(captured) not in (int, float) or not math.isfinite(captured):
            captured = None
        previous = self.captured
        # One slow successful read can leave a visible gap between samples.
        oldest = min(previous, captured) if previous is not None and captured is not None else (
            previous if previous is not None else captured)
        if oldest is None:
            return
        if now - oldest > CAPTURE_STALE_SECONDS:
            if self.gap_since is None:
                self.gap_since = oldest
                if self.reason is None:
                    self.reason = ('publication_delay' if captured is not None and now - captured > CAPTURE_STALE_SECONDS
                                   else 'sample_gap')
            if self.last_notice is None or now - self.last_notice >= CAPTURE_STALE_REPORT_PERIOD:
                self._report('stale' if self.last_notice is None else 'still_stale', now, oldest, started)
                self.last_notice = now
        if captured is not None:
            self.captured = captured
            if now - captured <= CAPTURE_STALE_SECONDS:
                if self.gap_since is not None:
                    self._report('recovered', now, captured, started)
                self._clear_episode()

    def _report(self, phase, now, captured, started):
        values = dict(phase=phase, code=self.reason, age_ms=round(max(0, now - captured) * 1000),
                      attempt_ms=round(max(0, now - started) * 1000), retry_count=self.retries,
                      generation=self.generation)
        if phase == 'recovered':
            values['gap_ms'] = round((now - self.gap_since) * 1000)
        if self.native_window:
            values['native_window'] = self.native_window.copy()
        if self.pair_mismatches:
            values['pair_mismatches'] = self.pair_mismatches.copy()
        try:
            self.emit(values)
        except Exception:
            pass  # Health diagnostics cannot invalidate a sample or change retry behavior.


def _android_recovering(session):
    # A Frida detach callback can precede the read which transfers ownership
    # to the session's recovery path. In either phase the game may still be live.
    if getattr(session, 'android_recovering', False) is True:
        return True
    pending = getattr(getattr(session, 'observer', None), 'should_reconnect_android', None)
    return callable(pending) and pending() is True


class CollectionWorker:
    """Owns the sole CollectionSession, never references WPF or pipe objects."""
    def __init__(self, state, *, endpoint=DEFAULT_FRIDA_REMOTE, native_pc_observer_factory=None,
                 arkframework_root=None):
        self.directory = state.directory
        self.history, self.endpoint = state.history, endpoint
        self.native_pc_observer_factory = native_pc_observer_factory
        self.arkframework_root = Path(arkframework_root) if arkframework_root is not None else None
        self.requests, self.events = queue.Queue(), queue.Queue()
        self.effective = (state.connection, state.layout.event_observation)
        self._queue_memory_requested = state.event_queue_memory_requested
        state._event_queue_memory_status_reader = self.event_queue_memory_status
        self._request_lock = threading.Lock()
        self._autochess_enabled = state.layout.multiplayer_enabled
        self._performance_enabled = threading.Event()
        self.set_performance_diagnostics(state.layout.performance_diagnostics)
        self._debug_mode = threading.Event()
        self.set_debug_mode(state.layout.debug_mode)
        self._request_revision = 0
        self.stop = threading.Event()
        self.session = None
        self.cleanup_error = ''
        self.retired_errors = []
        self.pc_source = PcEventSource(state.history.directory.parent,
                                       observer_factory=native_pc_observer_factory, collector_root=ROOT)
        self.pc_cleanup_error = ''
        self._last_pc_bootstrap = None
        self._pc_bootstrap_revision = None
        self._bootstrap_audit = None
        self._pc_startup_audit_queue = queue.Queue(maxsize=64)
        self._pc_startup_audit_dropped = 0
        self._pc_startup_audit_reported_drops = 0
        self.pending_history_count = 0
        self._journal_deadline = None
        self.capture_log_warning = ''
        self.deferred_log_close = None
        self.last_connect_attempt = 0.0
        self.last_endpoint_check = 0.0
        self.thread = threading.Thread(target=self.run, name='ArkDPS collection')
        self._event_capture_control = dict(getattr(state, 'event_capture_control', dict(
            supported=False, requested_paused=False, paused=False, state='unavailable', revision=0,
            reason='等待事件观察者就绪', error=None)))
        self._event_pause_revision = 0
        self._requested_events_paused = False
        self._applied_event_pause_revision = -1
        self._event_control_owner = None
        self._event_control_source_revision = None

    def request_event_pause(self, paused):
        if type(paused) is not bool:
            raise ValueError('事件暂停开关必须是布尔值')
        with self._request_lock:
            if self.stop.is_set():
                raise RuntimeError('采集器正在关闭')
            if not self._event_capture_control['supported']:
                raise RuntimeError(self._event_capture_control.get('reason') or '当前观察者不支持暂停事件采集')
            if self._event_control_source_revision != self._request_revision:
                raise RuntimeError('采集来源正在切换，请等待连接就绪')
            if self._event_pause_revision >= 2147483647:
                raise RuntimeError('事件控制请求序号已用尽，请重新启动 ArkDPS')
            self._event_pause_revision += 1
            self._requested_events_paused = paused
            self._event_capture_control.update(requested_paused=paused,
                state='pausing' if paused else 'resuming', revision=self._event_pause_revision,
                error=None, reason='等待采集线程确认')
            return dict(self._event_capture_control)

    def _publish_event_control(self, **values):
        with self._request_lock:
            if values.get('source_revision', self._request_revision) != self._request_revision:
                return
            if values.get('revision', self._event_pause_revision) < self._event_pause_revision:
                return
            updated = dict(self._event_capture_control, **values)
            if updated == self._event_capture_control:
                return
            self._event_capture_control = updated
            self.events.put(('event_capture_control', dict(updated)))

    def _advance_event_pause(self, source_revision=None, *, publish_only=False):
        """The collection thread alone changes the producer and statistics owner."""
        session = self.session
        if source_revision is None:
            source_revision = self._request_revision
        observer = getattr(session, 'observer', None)
        owner = (session, observer, probe_cursor_lifetime(observer))
        changed = (self._event_control_owner is None or any(
            current is not old for current, old in zip(owner, self._event_control_owner)))
        with self._request_lock:
            self._event_control_source_revision = source_revision
            revision, requested = self._event_pause_revision, self._requested_events_paused
        supported = not _android_recovering(session) and getattr(session, 'event_pause_supported', False)
        def actual_paused():
            actual = getattr(getattr(session, 'observer', None), 'capture_paused', None)
            return actual if type(actual) is bool else bool(getattr(session, 'events_paused', False))
        paused = actual_paused()
        if not supported:
            self._event_control_owner = None
            self._applied_event_pause_revision = -1
            self._publish_event_control(supported=False, requested_paused=requested, paused=paused,
                state='unavailable', revision=revision, source_revision=source_revision,
                error=None, reason='当前事件观察者尚未就绪或不支持暂停')
            return False
        if changed:
            self._event_control_owner = owner
            self._applied_event_pause_revision = -1
        if self._applied_event_pause_revision == revision:
            return False
        # The new producer may already have restored a confirmed pause. Do
        # not issue it again, and never inherit the old producer's receipt.
        if ((revision == 0 and not requested and not paused)
                or (changed and requested == paused == getattr(session, 'events_paused', False))):
            self._applied_event_pause_revision = revision
            self._publish_event_control(supported=True, requested_paused=requested, paused=paused,
                state='paused' if paused else 'running', revision=revision, source_revision=source_revision,
                error=None, reason=None)
            return False
        if publish_only:
            # Do not cross another segment boundary while publishing a read.
            # The next collection turn applies any outstanding user request.
            if changed:
                self._publish_event_control(supported=True, requested_paused=requested, paused=paused,
                    state='pausing' if requested else 'resuming', revision=revision,
                    source_revision=source_revision, error=None, reason='等待采集线程确认')
            return False
        try:
            session.set_events_paused(requested, revision)
        except (ObserverReadRetry, CaptureRetry):
            self._publish_event_control(supported=True, requested_paused=requested,
                paused=actual_paused(), state='pausing' if requested else 'resuming',
                revision=revision, source_revision=source_revision,
                error=None, reason='等待事件前缀确认和原生回调排空')
            return True
        except Exception as exc:
            self._applied_event_pause_revision = revision
            self._publish_event_control(supported=True, requested_paused=requested,
                paused=actual_paused(), state='error', revision=revision,
                source_revision=source_revision, error=str(exc).partition('\n')[0][:200], reason='事件采集控制失败')
            return False
        self._applied_event_pause_revision = revision
        self._publish_event_control(supported=True, requested_paused=requested,
            paused=actual_paused(), state='paused' if session.events_paused else 'running',
            revision=revision, source_revision=source_revision, error=None, reason=None)
        return False

    def set_multiplayer_enabled(self, enabled):
        with self._request_lock:
            self._autochess_enabled = enabled

    def autochess_enabled(self):
        with self._request_lock:
            return self._autochess_enabled

    @property
    def debug_mode(self):
        return self._debug_mode.is_set()

    def set_performance_diagnostics(self, enabled):
        if enabled:
            self._performance_enabled.set()
        else:
            self._performance_enabled.clear()

    def set_debug_mode(self, enabled):
        if enabled:
            self._debug_mode.set()
        else:
            self._debug_mode.clear()

    def _trace_pc_startup(self, record):
        if type(record) is not dict or type(record.get('event')) is not str:
            return
        if (record.get('event') in NATIVE_HOOK_STARTUP_EVENTS or record['event'].startswith('native_prepare_')
                or record.get('provider') == 'arkdps-native-hooks'):
            data = sanitize_native_hook_startup(record)
            if data is None:
                return
            # The startup owner calls from its own thread. Keep file rotation
            # AND stderr I/O off this early-loading thread. A source owner
            # serializes its callbacks; only it advances the dropped counter.
            try:
                self._pc_startup_audit_queue.put_nowait(data)
            except queue.Full:
                self._pc_startup_audit_dropped += 1
            return
        if (self.debug_mode or record.get('event') in PC_STARTUP_KEY_EVENTS
                or record.get('status') in PC_STARTUP_KEY_STATES):
            _write_diagnostic_event('pc-startup', record)

    def _flush_pc_startup_audit(self):
        def emit(record):
            try:
                _write_diagnostic_event('pc-startup', record)
            except Exception:
                pass
            if self._bootstrap_audit is not None:
                try:
                    self._bootstrap_audit(record['event'], record)
                except Exception:
                    # Each diagnostic sink is independent of the other and
                    # can never change source selection or cleanup.
                    pass

        for _ in range(64):
            try:
                record = self._pc_startup_audit_queue.get_nowait()
            except queue.Empty:
                break
            emit(record)
        # Never reset the producer's monotonic counter from this thread. A
        # concurrent overflow will be included in this or the next flush.
        dropped = self._pc_startup_audit_dropped
        previous = self._pc_startup_audit_reported_drops
        if dropped > previous:
            self._pc_startup_audit_reported_drops = dropped
            emit(dict(event=NATIVE_HOOK_STARTUP_OVERFLOW, provider='arkdps-native-hooks',
                utc=datetime.now(timezone.utc).isoformat(timespec='microseconds'),
                dropped_records=dropped - previous, total_dropped_records=dropped,
                diagnostic_records_complete=False))

    def request(self, config, enabled):
        with self._request_lock:
            if self.stop.is_set():
                raise RuntimeError('采集器正在关闭，不能重新连接')
            self._request_revision += 1
            self.effective = (config, enabled)
            self.requests.put((self._request_revision, config, enabled))
            return self._request_revision

    def _retry_connection(self, revision):
        """An old session's recovery cannot supersede a newer user request."""
        with self._request_lock:
            if self.stop.is_set() or revision != self._request_revision:
                return False
            self.requests.put((revision, *self.effective))
            return True

    def _next_request(self):
        with self._request_lock:
            while True:
                request = self.requests.get_nowait()
                if request[0] == self._request_revision:
                    return request

    def _can_retry_owned_input(self, config, enabled, source_options):
        """A same-source rescan retries reads; it does not re-admit old events."""
        from native_pc.native_hook_source import NativeHookEventProbe
        session = self.session
        if (source_options is None or type(config) is not ConnectionConfig or enabled is not True
                or self.native_pc_observer_factory is not None or self.arkframework_root is not None
                or source_options != (config.to_dict(), enabled, self.endpoint,
                                      self.native_pc_observer_factory, self.arkframework_root)
                or session is None or getattr(session, 'closed', True)):
            return False
        observer = getattr(session, 'observer', None)
        if config.platform == 'mumu':
            # Rescanning a healthy live source must not detach and reload the
            # observer in the same process. Resolve the selection again: auto
            # detection can legitimately pick a different Android instance.
            from event_observer import FridaEventObserver
            if (type(observer) is not FridaEventObserver
                    or observer.collector is not getattr(session, 'collector', None)
                    or observer.status != ObserverStatus.READY):
                return False
            try:
                target = resolve_configured(config)
                return observer.owns_android_target(target.adb_path, target.serial)
            except ProcessChanged:
                return False  # A new process needs its own connection and observer.
            except Exception as exc:
                if not can_contain_feature_failure(exc):
                    raise
                return False
        interceptor = _pc_capture_interceptor(config)
        return (interceptor is not None and isinstance(observer, NativeHookEventProbe)
                and observer.interceptor == interceptor
                and observer.collector is getattr(session, 'collector', None)
                and observer.status == ObserverStatus.READY
                and observer.can_restart_in_process is False
                and (NativeHookEventProbe.has_live_owned_transport(observer) is True
                     or NativeHookEventProbe.can_restore_owned_transport(observer) is True))

    def release(self):
        if self.session is None:
            return True
        try:
            self.session.close()
        except Exception as exc:
            self.cleanup_error = f'旧采集会话清理失败（{exc}）。请解决问题后重连观察者。'
            self.events.put(('error', self.cleanup_error))
            return False
        if self.session.cleanup_errors or self.cleanup_error:
            error = '已释放旧会话，保留历史清理异常：' + str(self.session.cleanup_errors or self.cleanup_error)
            self.retired_errors.append(error)
            self.events.put(('warning', error))
        self.session = None
        self._event_control_owner = None
        self.cleanup_error = ''
        self._publish_event_control(supported=False, paused=False, state='unavailable', error=None,
            reason='等待事件观察者就绪', revision=self._event_pause_revision, source_revision=self._request_revision)
        return True

    def event_queue_memory_status(self):
        observer = getattr(getattr(self, 'session', None), 'observer', None)
        read = getattr(observer, 'queue_memory_status', None)
        return read() if callable(read) else None

    def _connect_session(self, adb, serial, runtime, **kwargs):
        # Publishing ownership and admitting the connection are one local
        # commit against close(). Session setup opens no device connection.
        # Once admitted, connect is in flight and shutdown owns its cancellation
        # and release. Never hold this gate across the blocking transport call.
        with self._request_lock:
            if self.stop.is_set():
                raise InterruptedError('采集线程正在关闭，不再建立采集会话')
            if self.session is not None:
                raise RuntimeError('旧采集会话尚未释放')
            kwargs.setdefault('event_queue_memory_mib', self._queue_memory_requested)
            self.session = CollectionSession(adb, serial, **kwargs)
            self.session.enable_lifecycle(runtime)
            session = self.session
        session.connect()
        return session

    def _pc_provider(self, config, enabled, *, explicit_retry=False):
        with self._request_lock:
            if self.stop.is_set():
                raise InterruptedError('采集器正在关闭')
            if self.session is not None:
                raise RuntimeError('旧采集会话尚未释放')
        previous = self.pc_runtime
        cleanup_error = None
        try:
            return self.pc_source.select(enabled=config.platform == 'native_pc' and enabled,
                game_root=config.native_game_root, backend=config.native_pc_event_backend,
                feed_path=config.native_pc_event_feed, explicit_retry=explicit_retry,
                startup_trace=self._trace_pc_startup, admission=self._request_lock,
                cancelled=self.stop.is_set, on_start_error=lambda exc: self.events.put(('warning', str(exc))))
        except PcEventSourceCleanupError as exc:
            cleanup_error = exc
            raise
        finally:
            if previous is not None and previous is not self.pc_runtime:
                self._report_pc_runtime_closed()
            if cleanup_error is not None:
                self._report_pc_cleanup_error(cleanup_error)

    @property
    def pc_runtime(self):
        return self.pc_source.runtime

    def _close_pc_runtime(self):
        if self.pc_runtime is None:
            return True
        try:
            self.pc_source.close()
        except PcEventSourceCleanupError as exc:
            self._report_pc_cleanup_error(exc)
            return False
        self._report_pc_runtime_closed()
        return True

    def _report_pc_cleanup_error(self, exc):
        self.pc_cleanup_error = str(exc)
        self.events.put(('error', self.pc_cleanup_error))

    def _report_pc_runtime_closed(self):
        if self.pc_cleanup_error:
            self.retired_errors.append('已释放 PC 启动加载器，保留历史清理异常：' + self.pc_cleanup_error)
        self._pc_bootstrap_revision = None
        self.pc_cleanup_error = ''
        self._emit_pc_bootstrap(None)

    def _emit_pc_bootstrap(self, value, *, force=False):
        self._flush_pc_startup_audit()
        if force or value != self._last_pc_bootstrap:
            self._last_pc_bootstrap = value
            self.events.put(('native_pc_bootstrap', value))
            if self._bootstrap_audit is not None:
                self._bootstrap_audit('native_pc_bootstrap', value)

    def _pc_observer_recovery_needed(self, session, generation):
        if self.pc_runtime is None:
            return False
        bootstrap = self.pc_runtime.describe()
        self._emit_pc_bootstrap(bootstrap)
        observer_status = getattr(session.observer, 'status', None)
        failed = (session.event_status in ('failed', 'incompatible', 'stopped')
                  or observer_status in (ObserverStatus.FAILED, ObserverStatus.INCOMPATIBLE, ObserverStatus.STOPPED))
        if not failed:
            return False
        return (self.pc_runtime.is_pending or
                (bootstrap['status'] == 'ready' and bootstrap.get('ready_generation') is not None
                 and bootstrap['ready_generation'] != generation))

    def run(self):
        try:
            from capture_cli import json_value

            runtime = BattleRuntime()
            capture_dir = self.directory / 'captures'
            incidents = None
            context = LogContext(self.directory)
            saved_connection_path = self.directory / 'connection.json'
            observed_config, observed_signature, observed_environment = None, None, None
            current_config, current_enabled = None, False

            def header(source, *, debug_mode):
                latest_config, latest_events = (self.effective if current_config is None
                                                else (current_config, current_enabled))
                result = context.header(source, debug_mode=debug_mode)
                data = result['data']
                data['connection_outcomes'] = True
                data['settings'].update(platform=latest_config.platform,
                    auto_detect=latest_config.auto_detect, event_observation=latest_events,
                    adb_configured=bool(latest_config.adb_path), manual_target_configured=bool(latest_config.serial),
                    native_game_root_configured=bool(latest_config.native_game_root))
                if latest_config.platform == 'native_pc':
                    data['settings']['native_pc_event_backend'] = latest_config.native_pc_event_backend
                if latest_config == observed_config and observed_environment is not None:
                    data['environment'] = observed_environment
                elif latest_config != ConnectionConfigStore(saved_connection_path).load().config:
                    data['environment'] = {'platform': latest_config.platform, 'provenance': 'not_observed'}
                return result

            with DesktopCaptureJournal(capture_dir, encoder=json_value, warn=self._warn_capture_log,
                                       header=header, debug_mode=lambda: self.debug_mode, background=True) as journal:
                sampling_observation = last_lifecycle = None
                preserved_read_error = None
                last_transient_transition = {}
                # Per-hit logging is bounded independently of payment.
                from native_pc.internal_entry import pc_ledger_installed
                log_pc_ledger = pc_ledger_installed(ROOT)
                per_hit_written = 0
                contact_generation = None

                def observe_environment(data, config):
                    nonlocal observed_config, observed_signature, observed_environment
                    if not data.get('version_actual'):
                        return
                    data = dict(data, platform=config.platform)
                    signature = tuple(data.get(key) for key in (
                        'version_actual', 'version_expected', 'version_status', 'adb_path', 'selected_serial'))
                    if config == observed_config and signature == observed_signature:
                        return
                    connection_bytes = None
                    try:
                        with saved_connection_path.open('rb') as stream:
                            raw = stream.read(262145)
                        if len(raw) <= 262144 and ConnectionConfig.from_dict(json.loads(raw)) == config:
                            connection_bytes = raw
                    except (OSError, ValueError, RecursionError):
                        pass
                    environment = context.update_environment(data, cache=connection_bytes is not None,
                                                             connection_bytes=connection_bytes)
                    observed_config, observed_signature = config, signature
                    if environment != observed_environment:
                        observed_environment = environment
                        journal.write('environment', environment)
                        _write_diagnostic_event('environment', environment)

                pending_performance = []
                pending_performance_dropped = 0
                retry_timing = None

                def audit(kind, value):
                    nonlocal sampling_observation, last_lifecycle, pending_performance_dropped, per_hit_written
                    nonlocal contact_generation, retry_timing
                    if current_config is not None and current_config.platform == 'mumu':
                        if kind == 'connection_attempt':
                            incidents.reset(current_enabled)
                        elif kind in ('observer_starting', 'observer_waiting', 'observer_ready',
                                      'observer_error', 'observer_snapshot_fallback'):
                            incidents.observe(kind, self.session, value)
                            if (kind == 'observer_error' and incidents.attach and not self.stop.is_set()
                                    and not _android_recovering(self.session)):
                                incidents.lost(self.session, last_lifecycle, connecting=True, detached=True)
                    if (kind == 'native_hook_request_timing' and retry_timing is not None
                            and value.get('op') == 'mark' and value.get('sampling') == 'fresh'):
                        # The next opening already carries its own counter. Include the
                        # worker's start-to-start interval only for an actual paced retry.
                        previous, target, due, actual = retry_timing
                        retry_timing = None
                        value = dict(value, retry_target_ms=round((target - previous) * 1000, 3),
                                     retry_due_ms=round((due - previous) * 1000, 3),
                                     retry_elapsed_ms=round((actual - previous) * 1000, 3))
                    if kind == 'history_notice_error':
                        if type(value) is not dict or value.get('code') != 'saved_notice_failed':
                            return
                        value = dict(code='saved_notice_failed')
                        self.events.put(('warning', HISTORY_NOTICE_FAILED))
                    if kind in ('performance_timing', 'native_performance_timing'):
                        if len(pending_performance) < 8:
                            pending_performance.append((kind, value))
                        else:
                            pending_performance_dropped += 1
                        return
                    if kind == 'connected' and current_config is not None:
                        observe_environment(value.get('diagnostics', {}), current_config)
                    if kind == 'lifecycle_observation':
                        sampling_observation = (value.feed, value.sequence, value.kind, value.reason)
                        if (log_pc_ledger and current_config is not None and current_config.platform == 'native_pc'
                                and contact_generation != (value.feed, value.generation)):
                            contact = _atomic_hp_contact(value)
                            if contact is not None:
                                contact_generation = (value.feed, value.generation)
                                journal.write('atomic_hp_contact', contact)
                        if value.kind != last_lifecycle:
                            transition = (last_lifecycle, value.kind)
                            now = time.monotonic()
                            if (self.debug_mode or 'gap' not in transition or
                                    now - last_transient_transition.get(transition, float('-inf')) >= 30):
                                journal.write('lifecycle_state', {'previous': last_lifecycle, 'state': value.kind})
                                if 'gap' in transition:
                                    last_transient_transition[transition] = now
                            last_lifecycle = value.kind
                    if (log_pc_ledger and current_config is not None and current_config.platform == 'native_pc'
                            and self.debug_mode and per_hit_written < DESKTOP_PER_HIT_LIMIT):
                        if kind == 'lifecycle_observation':
                            batch = (value.events or {}).get('drain')
                        else:
                            batch = value if kind == 'drain' else None
                        hits = _shadow_diagnostics(batch, limit=DESKTOP_PER_HIT_LIMIT - per_hit_written)
                        if hits:
                            per_hit_written += len(hits)
                            journal.write('atomic_settlement_shadow', {'hits': hits})
                            if per_hit_written == DESKTOP_PER_HIT_LIMIT:
                                journal.write('atomic_settlement_shadow_limit', {'retained': per_hit_written})
                    journal.write(kind, value)

                pending_capture_health = []
                pending_attempts = []
                dropped_attempts = 0

                def remember_attempt(outcome, finished_perf, *, failure=None, window=None):
                    # Debug-only counters on the same clock as the request records.
                    # No exception text, addresses, player data or live references.
                    nonlocal dropped_attempts
                    if len(pending_attempts) >= 8:
                        dropped_attempts += 1
                        return
                    row = dict(burst=clock_burst[1], attempt=clock_burst[2], start=read_perf,
                               finish=finished_perf, previous=consume_sequence, outcome=outcome,
                               offered_opening=offered_opening, retry_wait=None)
                    if isinstance(failure, BarrierBusy):
                        detail = getattr(failure, 'window_failure', None)
                        stage = detail.get('stage') if isinstance(detail, dict) else None
                        if stage in ('ordinary_opening', 'guarded_events'):
                            row['stage'] = stage
                    if window:
                        row['native_window'] = window
                    pending_attempts.append(row)
                    return row

                def enqueue_capture_health(value):
                    backend = 'disabled'
                    if current_enabled:
                        backend = 'frida'
                        if current_config.platform == 'native_pc':
                            backend = current_config.native_pc_event_backend
                            if backend == 'native' and current_config.native_pc_event_feed:
                                backend = 'cooperative'
                    pending_capture_health.append(dict(value, platform=current_config.platform,
                        event_backend=backend, observer_status=observer_state[0], lifecycle=sessions.state))

                def flush_capture_health():
                    nonlocal pending_performance_dropped, dropped_attempts
                    for value in pending_capture_health:
                        try:
                            audit('capture_health', value)
                        except Exception:
                            pass  # Health diagnostics cannot stop collection or shutdown.
                    pending_capture_health.clear()
                    for kind, value in pending_performance:
                        journal.write(kind, dict(value, queue_dropped=pending_performance_dropped))
                        pending_performance_dropped = 0
                    pending_performance.clear()
                    if pending_attempts:
                        try:
                            journal.write('native_sample_attempts', dict(version=2,
                                scope='ordinary_active',
                                attempts=list(pending_attempts), dropped=dropped_attempts))
                        except Exception:
                            pass  # Never fail delivery on optional timing evidence.
                        pending_attempts.clear()
                        dropped_attempts = 0

                capture_health = _CaptureHealth(enqueue_capture_health)

                def publish_connection(config):
                    diag = self.session.collector.diagnostics
                    diag_dict = diag.as_dict()
                    observe_environment(diag_dict, config)
                    self.events.put(('diagnostic', diag_dict))
                    text = (diag.message or '已连接PC · 累计快照'
                            if config.platform == 'native_pc' else
                            f'已连接 {diag.selected_serial} · 游戏 {diag.version_actual}')
                    self.events.put(('connection', text))

                self._bootstrap_audit = audit
                regeneration = None
                try:
                    usable = False
                    retry_allowed = True
                    current_target = None
                    current_revision = None
                    pending_attempt = None
                    first_sample_pending = False
                    source_options = None
                    explicit_retry_pending = False
                    session_bootstrap_generation = None
                    last_battle_waiting = None
                    last_observer_state = None
                    endpoint_bound = False
                    retries = 0
                    retry_generation = None
                    last_retry_audit = float('-inf')
                    last_live_frame = prior_clock_point = None
                    ordinary_progress = deque(maxlen=32)
                    feed, sessions = runtime.feed, runtime.sessions
                    last_sampling_rejection = None
                    last_autochess_scene = object()
                    clock_burst = None
                    opening_retry = None
                    initial_config, initial_events = self.effective
                    audit('worker_started', {'platform': initial_config.platform, 'event_observation': initial_events,
                                             'connection_outcomes': True})

                    def recovered_read_error(runtime, feed, sessions, revision, kind, sequence):
                        nonlocal preserved_read_error
                        owner = preserved_read_error
                        if (owner is None or kind not in ('preparing', 'waiting', 'end', 'terminal')
                                or type(sequence) is not int or sequence != sessions.sequence
                                or sessions.state not in {'preparing': ('preparing',), 'waiting': ('waiting',),
                                    'end': ('ended', 'waiting'), 'terminal': ('finalizing',)}.get(kind, ())
                                or revision != self._request_revision
                                or getattr(self.session, 'runtime', None) is not runtime
                                or runtime.feed is not feed or runtime.sessions is not sessions):
                            return None
                        observer = getattr(self.session, 'observer', None)
                        current = (self.session, runtime, feed, sessions, observer,
                                   getattr(observer, '_pipe', None), getattr(observer, '_cursor_lifetime', None))
                        if (revision != owner[1] or not all(a is b for a, b in zip(current, owner[0]))):
                            return None
                        from native_pc.native_hook_source import NativeHookEventProbe
                        if (not isinstance(observer, NativeHookEventProbe)
                                or NativeHookEventProbe.has_live_owned_transport(observer) is not True):
                            return None
                        preserved_read_error = None
                        return ''

                    def publish_collection_presentation(runtime, outcome, *, sample=None,
                            rejection=_PRESENTATION_UNCHANGED, error=None,
                            announce_scene=True, exited=False, publish_lifecycle=True):
                        nonlocal last_sampling_rejection, last_autochess_scene
                        scene_changed, scene = False, None
                        if announce_scene:
                            feed = runtime.feed
                            scene = None if exited else getattr(feed, 'autochess_scene', None)
                            if scene is not None or exited or getattr(feed, 'autochess_exited', False):
                                scene_changed = scene != last_autochess_scene
                                if scene_changed:
                                    last_autochess_scene = scene
                        rejection_changed = (rejection is not _PRESENTATION_UNCHANGED
                                             and rejection != last_sampling_rejection)
                        if rejection_changed:
                            last_sampling_rejection = rejection
                        self.events.put(('collection_presentation', CollectionPresentation(
                            outcome=outcome,
                            lifecycle=runtime.sessions.state if publish_lifecycle else None,
                            scene_changed=scene_changed, scene=scene,
                            rejection_changed=rejection_changed,
                            sampling_rejection=rejection if rejection_changed else None,
                            sample=sample, error=error)))

                    def publish_observer_state():
                        nonlocal last_observer_state
                        pc = current_config.platform == 'native_pc'
                        if not current_enabled:
                            state = ('snapshot_only' if pc else 'disabled', None)
                        elif pc:
                            state = (self.session.event_status, self.session.event_error)
                            observer = self.session.observer
                            provider_status = getattr(observer, 'status', ObserverStatus.READY)
                            if provider_status in (
                                    ObserverStatus.FAILED, ObserverStatus.INCOMPATIBLE, ObserverStatus.STOPPED):
                                error = (self.session.event_error
                                         if observer is not None and getattr(
                                             self.session, '_snapshot_fallback_observer', None) is observer
                                         else getattr(observer, 'error', None) or self.session.event_error)
                                state = (provider_status, error)
                        else:
                            observer = self.session.observer
                            status = getattr(self.session, 'event_status', None)
                            if _android_recovering(self.session):
                                detail = self.session.event_error if status == WAITING_OBSERVER else None
                                state = (WAITING_OBSERVER, detail or '正在恢复本局的逐次记录。')
                            elif status in (WAITING_GAME_INIT, WAITING_OBSERVER):
                                state = (status, self.session.event_error)
                            elif observer is not None:
                                state = (observer.status, observer.error)
                            else:
                                state = ('failed', self.session.event_error)
                        if state != last_observer_state:
                            if (not pc and state[0] != WAITING_OBSERVER
                                    and getattr(getattr(self.session, 'observer', None), 'target_detached', False)):
                                incidents.lost(self.session, runtime.sessions.state, detached=True)
                            last_observer_state = state
                            self.events.put(('observer', state))
                        return state

                    def refresh_capture_scope():
                        nonlocal runtime, feed, sessions, retries, retry_generation, last_live_frame, prior_clock_point
                        runtime = self.session.runtime
                        if feed is runtime.feed and sessions is runtime.sessions:
                            return
                        # Segment generations can start at the same number as
                        # their predecessors. No retry or timestamp crosses feeds.
                        feed, sessions = runtime.feed, runtime.sessions
                        capture_health.reset()
                        retries, retry_generation = 0, None
                        last_live_frame = prior_clock_point = None

                    def after_android_read():
                        # Both successful and retried reads may have installed
                        # a new producer and a new feed in this same session.
                        refresh_capture_scope()
                        state = publish_observer_state()
                        if (state[0] == WAITING_OBSERVER or observer_state[0] == WAITING_OBSERVER
                                or self.session.observer is not read_observer
                                or probe_cursor_lifetime(self.session.observer) is not read_cursor):
                            self._advance_event_pause(current_revision, publish_only=True)
                        return state

                    def bind_observer_endpoint(target):
                        nonlocal endpoint_bound
                        ok, detail = ensure_frida_endpoint(target.adb_path, target.serial, remote=self.endpoint)
                        endpoint_bound = ok
                        self.last_endpoint_check = time.monotonic()
                        audit('frida_endpoint', {'ok': ok, 'detail': detail})
                        self.events.put(('endpoint_warning', '' if ok else '事件端点：' + detail))
                        return ok, detail

                    retry_plan = wait_trace = misses = None
                    while not self.stop.is_set():
                        prior_misses, misses = misses, None
                        if incidents is not None and incidents.jobs:
                            incidents.drain(journal.write)
                        held, opening_retry = opening_retry, None
                        scheduled, retry_plan, retry_timing = retry_plan, None, None
                        previous_wait, wait_trace, rejected_attempt = wait_trace, None, None
                        next_live_read = native_live_start = None
                        clock_retry_delay = None
                        retry_at = opening_progress = None
                        try:
                            revision, config, enabled = self._next_request()
                        except queue.Empty:
                            config = None
                        if (config is not None and revision != current_revision
                                and (config.platform != 'mumu' or usable)
                                and self._can_retry_owned_input(config, enabled, source_options)):
                            # Accept the user's request revision without destroying
                            # its healthy one-shot transport or pending prefix.
                            current_revision = revision
                            usable = retry_allowed = True
                            last_observer_state = None
                            clock_burst = None
                            self.events.put(('connection_source', {
                                'revision': revision, 'platform': config.platform}))
                            if config.platform == 'mumu':
                                # The new request cleared the desktop's old diagnostics.
                                # Republish the verified source without counting a new attempt.
                                publish_connection(config)
                            else:
                                self.events.put(('connection', '正在重试采集'))
                            self.events.put(('scanning', False))
                            self._publish_event_control(source_revision=revision)
                            config = None
                        if config is not None:
                            changed = revision != current_revision
                            current_revision = revision
                            current_config, current_enabled = config, enabled
                            if config.platform == 'mumu' and incidents is None:
                                from mumu_diagnostics import IncidentMonitor
                                incidents = IncidentMonitor(capture_dir)
                            if changed:
                                explicit_retry_pending = True
                                last_lifecycle = None
                                last_transient_transition.clear()
                            current_target = None
                            usable = False
                            retry_allowed = True
                            last_observer_state = None
                            endpoint_bound = False
                            retries = 0
                            last_retry_audit = float('-inf')
                            capture_health.reset()
                            last_live_frame = prior_clock_point = None
                            ordinary_progress.clear()
                            last_battle_waiting = None
                            session_bootstrap_generation = None
                            self.last_connect_attempt = time.monotonic()
                            self.events.put(('connection_source', {
                                'revision': revision, 'platform': config.platform}))
                            last_sampling_rejection = None
                            last_autochess_scene = object()
                            clock_burst = None
                            self.events.put(('sampling_rejection', None))
                            self.events.put(('scanning', True))
                            if self.release():
                                # Polling a pending PC bootstrap continues the same attempt.
                                # A completed attempt may retry under the same request revision.
                                if pending_attempt != revision:
                                    pending_attempt = revision
                                    audit('connection_attempt', {'revision': revision, 'platform': config.platform,
                                                                 'event_observation': enabled, 'connection_outcomes': True})
                                try:
                                    session_kwargs = {'autochess_enabled': self.autochess_enabled,
                                                      'debug_mode': lambda: self.debug_mode,
                                                      'performance_diagnostics': self._performance_enabled.is_set}
                                    pc_provider = self._pc_provider(config, enabled,
                                        explicit_retry=explicit_retry_pending)
                                    explicit_retry_pending = False
                                    if self.pc_runtime is not None:
                                        bootstrap = self.pc_runtime.describe()
                                        self._emit_pc_bootstrap(bootstrap, force=revision != self._pc_bootstrap_revision)
                                        self._pc_bootstrap_revision = revision
                                        if self.pc_runtime.is_pending:
                                            self.events.put(('observer', ('attaching', bootstrap.get('error'))))
                                            self.events.put(('connection', bootstrap.get('error') or
                                                'PC 事件采集正在准备，请先运行 ArkDPS，再启动游戏。'))
                                            self.events.put(('scanning', False))
                                            self.stop.wait(COLLECTION_PERIOD)
                                            continue
                                        session_bootstrap_generation = bootstrap.get('ready_generation')
                                    if config.platform == 'native_pc':
                                        from native_pc_collector import NativePcCollector
                                        collector = NativePcCollector(config.native_game_root, collect_actions=enabled)
                                        collector.allow_event_identity_sampling = self.arkframework_root is None
                                        session_kwargs['collector'] = collector
                                        if pc_provider is not None:
                                            session_kwargs['observer_factory'] = pc_provider
                                        adb, serial = None, None
                                        remote = None if enabled else ''
                                    else:
                                        target = resolve_configured(config)
                                        current_target = target
                                        self.events.put(('diagnostic', target.diagnostics.as_dict()))
                                        if enabled:
                                            # Even a development endpoint can rebind an existing
                                            # ADB route. Prepare it only after acquiring ownership.
                                            session_kwargs['prepare_observer'] = (
                                                lambda target=target: bind_observer_endpoint(target))
                                        adb, serial = target.adb_path, target.serial
                                        remote = self.endpoint if enabled else None
                                    self._connect_session(adb, serial, runtime,
                                        frida_remote=remote, **session_kwargs,
                                        history=self.history, audit=audit, state_dir=self.directory,
                                        on_history_result=lambda result: self.events.put(('history', result)),
                                        log=lambda x: print(x, file=sys.stderr, flush=True))
                                    source_options = (config.to_dict(), enabled, self.endpoint,
                                                      self.native_pc_observer_factory, self.arkframework_root)
                                    if self.stop.is_set():
                                        continue
                                    publish_connection(config)
                                    usable = True
                                    pending_attempt = None
                                    first_sample_pending = True
                                    audit('capture_connected', {})
                                except Exception as exc:
                                    pending_attempt = None
                                    diag = getattr(exc, 'diagnostics', None)
                                    if diag is None and self.session is not None:
                                        diag = getattr(self.session.collector, 'diagnostics', None)
                                    diag_dict = diag.as_dict() if diag is not None else {}
                                    if not (self.stop.is_set() and isinstance(exc, InterruptedError)):
                                        audit('connection_failed', {'revision': revision, 'platform': config.platform,
                                              'code': diag_dict.get('code'), 'error_type': type(exc).__name__,
                                              'win32_error': (diag_dict.get('details') or {}).get(
                                                  'win32_error', getattr(exc, 'winerror', None))})
                                        if config.platform == 'mumu':
                                            incidents.lost(self.session, last_lifecycle, exc, connecting=True)
                                    if diag:
                                        observe_environment(diag_dict, config)
                                        self.events.put(('diagnostic', diag_dict))
                                    retry_allowed = getattr(diag, 'code', None) not in CONNECTION_ACTION_REQUIRED_CODES
                                    self.events.put(('error', str(exc)))
                                    self.release()
                            self.events.put(('scanning', False))
                        if (not usable and self.pc_runtime is not None
                                and self._pc_bootstrap_revision == current_revision):
                            # Startup telemetry must not wait for the five-second
                            # connection retry or alter its owner/arming boundary.
                            self._emit_pc_bootstrap(self.pc_runtime.describe())
                        if usable and self.session is not None:
                            self._advance_event_pause(current_revision)
                            if self._pc_observer_recovery_needed(self.session, session_bootstrap_generation):
                                # Reauthentication waits until the old observer
                                # has released its session and script. A changed
                                # authenticated generation can repair a fallback
                                # session; an unchanged healthy bootstrap cannot
                                # spin on a permanently incompatible probe.
                                usable = False
                                retry_allowed = True
                                self.last_connect_attempt = time.monotonic()
                                if self.release():
                                    self.events.put(('observer', ('attaching', None)))
                                    self._retry_connection(current_revision)
                                self.stop.wait(COLLECTION_PERIOD)
                                continue
                            # Attachment can be confirmed in the lobby, before any battle sample.
                            refresh_capture_scope()
                            observer_state = publish_observer_state()
                            read_observer = getattr(self.session, 'observer', None)
                            read_cursor = probe_cursor_lifetime(read_observer)
                            waiting_before_read = observer_state[0] == WAITING_OBSERVER
                            consume_sequence = sessions.sequence
                            native_clock_owner = (self.pc_runtime
                                if current_config.native_pc_event_backend == 'native' else None)
                            clock_retry = (not getattr(self.session, 'events_paused', False)
                                and current_config.platform == 'native_pc' and current_enabled
                                and (current_config.native_pc_event_backend == 'frida'
                                     or (current_config.native_pc_event_backend == 'native'
                                         and not current_config.native_pc_event_feed
                                         and self.pc_source.backend == 'native'
                                         and native_clock_owner is not None
                                         and getattr(self.session.observer, 'runtime', None) is native_clock_owner
                                         and getattr(self.session.observer, 'status', None) == ObserverStatus.READY))
                                and self.native_pc_observer_factory is None and self.arkframework_root is None
                                and getattr(self.session.observer, 'native_clock_busy_retry', False) is True
                                and getattr(self.session.observer, 'contract', None) is NATIVE_PC_CONTRACT)
                            precise_clock = (clock_retry and native_clock_owner is not None
                                             and sys.platform == 'win32' and sys.version_info >= (3, 11))
                            if clock_retry:
                                owner = (current_revision, self.session, self.session.observer, runtime, feed, sessions,
                                         native_clock_owner)
                                if clock_burst is not None and (self.stop.is_set() or current_revision != self._request_revision):
                                    clock_burst = None
                                    continue
                                same_owner = (clock_burst is not None and owner[0] == clock_burst[0][0]
                                    and all(left is right for left, right in zip(owner[1:], clock_burst[0][1:])))
                                read_perf = time.perf_counter()
                                if same_owner:
                                    if previous_wait is not None:
                                        previous_wait['checked'] = read_perf
                                    if read_perf - clock_burst[1] >= NATIVE_BUSY_BUDGET:
                                        clock_burst = None
                                        self.stop.wait(COLLECTION_PERIOD)
                                        continue
                                    clock_burst = (owner, clock_burst[1], clock_burst[2] + 1)
                                    if scheduled is not None:
                                        retry_timing = (*scheduled, read_perf)
                                else:
                                    clock_burst = (owner, read_perf, 1)
                            else:
                                clock_burst = None
                            started = time.monotonic()
                            sampling_observation = None
                            acquisition_state = sessions.state
                            anchor = (getattr(sessions, 'latest_sample', None)
                                      if clock_retry and native_clock_owner is not None else None)
                            clock_point = _ordinary_clock_point(anchor)
                            offered_opening = False
                            trace_attempt = (self.debug_mode and self._performance_enabled.is_set()
                                             and _ordinary_clock_point(anchor, include_transitions=True) is not None)
                            try:
                                # Reuse only the successful opening on the next
                                # scheduled attempt. The ordinary 200 ms backoff,
                                # short-burst deadline and attempt cap still apply.
                                if (held is not None and clock_retry and not self.stop.is_set()
                                        and current_revision == self._request_revision == held[0][0]
                                        and all(a is b for a, b in zip(owner[1:], held[0][1:]))
                                        and sessions.sequence == held[1] and sessions.state == 'playing'
                                        and time.perf_counter() <= held[2]):
                                    offered_opening = True
                                    with feed.retry_guarded_opening(held[3]):
                                        sample = self.session.read()
                                else:
                                    sample = self.session.read()
                                finished = time.monotonic()
                                if trace_attempt:
                                    remember_attempt('sample' if sample else 'no_sample', time.perf_counter())
                                if clock_point or ordinary_progress:
                                    _record_ordinary_progress(ordinary_progress, clock_point, _ordinary_clock_point(sample))
                                if current_config.platform == 'mumu' and current_enabled:
                                    # A successful retry can supply its first sample immediately.
                                    observer_state = after_android_read()
                                prior_clock_point = clock_point if sample else None
                                observed_feed, observed_sequence, observed_kind, _ = (
                                    sampling_observation or (None, None, None, None))
                                current_preparation = (sample is None and observed_kind == 'preparing'
                                    and observed_feed == feed.id and type(observed_sequence) is int
                                    and observed_sequence == sessions.sequence and sessions.state == 'preparing'
                                    and getattr(self.session, 'runtime', None) is runtime and runtime.feed is feed
                                    and runtime.sessions is sessions
                                    and current_revision == self._request_revision)
                                publish_collection_presentation(runtime, 'sample', sample=sample if sample else None,
                                    rejection=None if sample or current_preparation else _PRESENTATION_UNCHANGED,
                                    error=recovered_read_error(runtime, feed, sessions, current_revision,
                                        observed_kind, observed_sequence) if current_preparation else None)
                                if sample:
                                    if first_sample_pending:
                                        first_sample_pending = False
                                        audit('first_sample', {})
                                    preserved_read_error = None
                                    if sample.get('state') == 2 and sample.get('frame') is not None:
                                        frame = (sample.get('battle_id'), sample['frame'])
                                        if frame != last_live_frame:
                                            if (precise_clock and sessions.state == 'playing'
                                                    and _ordinary_clock_point(sample, include_transitions=True)
                                                    and sample['speed'] > 0):
                                                native_live_start = read_perf
                                            else:
                                                next_live_read = started + COLLECTION_PERIOD
                                        last_live_frame = frame
                                capture_health.observe(now=finished, started=started,
                                    generation=sessions.generation,
                                    active=(current_revision == self._request_revision and sessions.state == 'playing'
                                            and observer_state[0] != WAITING_OBSERVER),
                                    captured=sample.get('captured_monotonic') if sample else None)
                            except CaptureRetry as exc:
                                finished = time.monotonic()
                                if trace_attempt:
                                    finished_perf = time.perf_counter()
                                if current_config.platform == 'mumu' and current_enabled:
                                    # A wait can also start or end without a battle sample.
                                    observer_state = after_android_read()
                                lifecycle = runtime.sessions.state
                                rejection = _PRESENTATION_UNCHANGED
                                # A failed read may already have consumed a native
                                # pre-observer frame. Never accelerate that path.
                                if (clock_retry and self.session is owner[1]
                                        and self.session.observer is owner[2]
                                        and self.session.runtime is runtime and runtime.feed is feed
                                        and runtime.sessions is sessions and sessions.sequence == consume_sequence
                                        and (owner[6] is None or (self.pc_runtime is owner[6]
                                            and self.pc_source.backend == 'native'
                                            and getattr(self.session.observer, 'runtime', None) is owner[6]
                                            and getattr(self.session.observer, 'status', None) == ObserverStatus.READY))
                                        and sampling_observation is None
                                        and not self.stop.is_set() and current_revision == self._request_revision
                                        and _native_clock_busy(exc)):
                                    now_perf = time.perf_counter()
                                    paced = (precise_clock and lifecycle == 'playing'
                                             and getattr(sessions, 'latest_sample', None) is anchor)
                                    target = _ordinary_retry_target(prior_clock_point, clock_point, exc) if paced else None
                                    burst, attempt = clock_burst[1:]
                                    previous = prior_misses
                                    if previous and not previous.matches(owner, consume_sequence, clock_point):
                                        previous = None
                                    starts = previous.starts if previous and previous.burst == burst else ()
                                    # Starting earlier must not buy a third admission that
                                    # the normal plan would have had no time left to start.
                                    charge = (max(0., previous.original_retry - read_perf)
                                              if starts and previous.original_retry is not None else 0.)
                                    if target is not None:
                                        misses = _OrdinaryMisses(owner, consume_sequence, clock_point, burst,
                                                                 (*starts, read_perf))
                                    if (attempt < NATIVE_BUSY_ATTEMPTS and
                                            now_perf + charge + NATIVE_BUSY_REST < burst + NATIVE_BUSY_BUDGET):
                                        clock_retry_delay = NATIVE_BUSY_REST
                                        if target is None and paced:
                                            opening_progress = _ordinary_opening_progress(anchor, started, exc)
                                            if opening_progress is not None:
                                                target = _ordinary_crossing_delay(exc)
                                        if target is not None:
                                            latest = burst + NATIVE_BUSY_BUDGET - NATIVE_WAKE_MARGIN
                                            retry_at = min(read_perf + target, latest)
                                            if (misses and attempt == 1 and previous and len(previous.starts) >= 2
                                                    and _phase_is_stable(ordinary_progress, clock_point,
                                                                         retry_at - previous.burst)):
                                                original = retry_at
                                                retry_at = _avoid_repeated_phase(
                                                    (*previous.starts, read_perf), now_perf + NATIVE_BUSY_REST, original)
                                                if retry_at < original:
                                                    misses = replace(misses, original_retry=original)
                                            clock_retry_delay = max(NATIVE_BUSY_REST, retry_at - now_perf)
                                    if (native_clock_owner is not None and lifecycle == 'playing'
                                            and isinstance(exc.__cause__, NativeClockBusy)
                                            and getattr(exc.__cause__, 'retry_opening', None) is not None):
                                        expiry = now_perf + (clock_retry_delay or COLLECTION_PERIOD) + COLLECTION_MIN_REST
                                        opening_retry = owner, consume_sequence, expiry, exc.__cause__.retry_opening
                                observed_feed, observed_sequence, observed_kind, observed_reason = (
                                    sampling_observation or (None, None, None, None))
                                current_observation = observed_feed == feed.id and observed_sequence == sessions.sequence
                                if isinstance(exc, MappingRetry):
                                    preserved_read_error = None
                                    reason = str(exc).partition('\n')[0].strip()[:200]
                                    rejection = dict(code='mapping_unavailable',
                                                     reason=reason or '归属证据尚未确认')
                                elif (current_config.platform == 'native_pc' and current_observation
                                        and observed_kind == 'scope_unavailable'
                                        and observed_reason == NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED):
                                    rejection = dict(code='mapping_unavailable',
                                        reason='卫戍小局的阶段和玩家身份尚未确认',
                                        scope_code=NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED)
                                elif current_observation and observed_kind in ('preparing', 'waiting', 'end', 'terminal'):
                                    # _read_lifecycle reports successfully consumed non-sample
                                    # observations as retries. A gap or an old state is not proof.
                                    rejection = None
                                recovered = (recovered_read_error(runtime, feed, sessions, current_revision,
                                    observed_kind, observed_sequence) if current_observation
                                    and rejection is None and not isinstance(exc, MappingRetry) else None)
                                publish_collection_presentation(runtime, 'retry', rejection=rejection, error=recovered)
                                code = _capture_retry_code(exc, observed_kind if current_observation else None,
                                                           observed_reason if current_observation else None)
                                cause = _capture_retry_cause(exc) if code == 'read_failed' else None
                                mismatch = cause.reason if isinstance(cause, PairMismatch) else None
                                active = (current_revision == self._request_revision and observer_state[0] != WAITING_OBSERVER
                                          and (lifecycle == 'playing' or
                                          code in ('mapping_unavailable', 'autochess_scope_unverified')))
                                # An independent bracket can also be rejected
                                # when the opening failed. Preserve both facts.
                                window = (sanitize_native_window(getattr(exc.__cause__, 'native_window', None))
                                          if isinstance(exc.__cause__, NativeClockBusy) else None)
                                if trace_attempt:
                                    rejected_attempt = remember_attempt(
                                        code, finished_perf, failure=exc.__cause__, window=window)
                                capture_health.observe(now=finished, started=started,
                                    generation=sessions.generation, active=active, code=code,
                                    native_window=window, pair_mismatch=mismatch)
                                # A blocked first acquisition has no accepted clock for stale
                                # reporting. Record only typed failures, never an ordinary
                                # lifecycle wait or initialization, under the same throttle.
                                first_read_failure = (lifecycle != 'playing'
                                    and current_revision == self._request_revision
                                    and observer_state[0] not in (WAITING_GAME_INIT, WAITING_OBSERVER)
                                    and sessions.latest_sample is None
                                    and (sampling_observation is None or current_observation and observed_kind == 'gap')
                                    and code in ('observer_retry', 'callback_busy', 'native_clock_busy',
                                                 'event_barrier_busy', 'read_failed'))
                                if (observer_state[0] != WAITING_OBSERVER
                                        and (lifecycle == 'playing' or isinstance(exc, MappingRetry) or first_read_failure)):
                                    # Keep the log throttle, never carry unreported
                                    # failures into another battle's count.
                                    if retry_generation != sessions.generation:
                                        retries = 0
                                        retry_generation = sessions.generation
                                    retries += 1
                                    now = time.monotonic()
                                    if now - last_retry_audit >= 5:
                                        reason = code if first_read_failure else str(exc).partition('\n')[0].strip()
                                        if reason.startswith('observer ') and ' request failed:' in reason:
                                            reason = reason.partition(':')[0]
                                        audit('capture_retry', {
                                            'error_type': type(exc).__name__,
                                            'code': code, 'window_failure': barrier_failure_context(exc),
                                            **({'before_first_sample': True} if first_read_failure else {}),
                                            **({'pair_mismatch': mismatch} if mismatch else {}),
                                            'native_window': window,
                                            **({'retry_target_ms': round((retry_at - read_perf) * 1000, 2)}
                                               if retry_at is not None else {}),
                                            'reason': reason[:200], 'count': retries,
                                            'duration_ms': round((now - started) * 1000, 1),
                                            'monotonic': now})
                                        retries = 0
                                        last_retry_audit = now
                            except BattleChanged as exc:
                                if current_config.platform == 'mumu' and (
                                        isinstance(exc, ProcessChanged) or not _android_recovering(self.session)):
                                    incidents.lost(self.session, acquisition_state, exc)
                                preserved_read_error = None
                                capture_health.reset()
                                publish_collection_presentation(runtime, 'error', error=str(exc),
                                    announce_scene=isinstance(exc, ProcessChanged),
                                    exited=isinstance(exc, ProcessChanged), publish_lifecycle=False)
                                usable = False
                                self.last_connect_attempt = time.monotonic()
                                # A deferred observer start can fail inside read().
                                # Respect the same admission policy as connect().
                                diag = getattr(exc, 'diagnostics', None)
                                retry_allowed = getattr(diag, 'code', None) not in CONNECTION_ACTION_REQUIRED_CODES
                                if retry_allowed:
                                    self._retry_connection(current_revision)
                                else:
                                    self.events.put(('diagnostic', diag.as_dict()))
                                    self.release()
                            except Exception as exc:
                                capture_health.reset()
                                if current_config.platform == 'mumu' and not _android_recovering(self.session):
                                    incidents.lost(self.session, acquisition_state, exc)
                                preserve = getattr(self.session, 'preserve_host_stream_gap', None)
                                try:
                                    preserve_source = callable(preserve) and preserve(exc) is True
                                except Exception:
                                    preserve_source = False
                                observer = getattr(self.session, 'observer', None)
                                preserved_read_error = ((self.session, runtime, feed, sessions, observer,
                                    getattr(observer, '_pipe', None), getattr(observer, '_cursor_lifetime', None)),
                                    current_revision) if preserve_source else None
                                audit('capture_error', {'error_type': type(exc).__name__,
                                      'code': 'host_gap_source_preserved' if preserve_source else None,
                                      'reason': str(exc).partition('\n')[0][:200],
                                      'cursor_failure': getattr(exc, 'cursor_failure', None),
                                      'window_failure': barrier_failure_context(exc),
                                      'stream_gap_failure': getattr(exc, 'stream_gap_failure', None),
                                      'monotonic': time.monotonic()})
                                publish_collection_presentation(runtime, 'error', error=str(exc),
                                    announce_scene=False, publish_lifecycle=False)
                                diag = getattr(exc, 'diagnostics', None)
                                if diag is None:
                                    diag = getattr(self.session.collector, 'diagnostics', None)
                                if diag is not None:
                                    self.events.put(('diagnostic', diag.as_dict()))
                                retry_allowed = getattr(diag, 'code', None) not in CONNECTION_ACTION_REQUIRED_CODES
                                # A host evidence failure closes event coverage,
                                # not an independently verified one-shot native
                                # input. Unknown/failed transport stays fatal.
                                usable = preserve_source
                            finally:
                                anchor = None  # Do not retain a previous battle while disconnected.
                            if clock_retry_delay is None:
                                clock_burst = None
                            if usable:
                                battle_waiting = runtime.feed.battle_waiting
                                if battle_waiting is not None and battle_waiting != last_battle_waiting:
                                    last_battle_waiting = battle_waiting
                                    self.events.put(('battle_waiting', battle_waiting))
                        if (self.arkframework_root is not None and current_enabled
                                and current_config.platform == 'native_pc'):
                            if regeneration is None:
                                from native_pc.arkframework_replay import RegenerationRecorder
                                regeneration = RegenerationRecorder(
                                    self.arkframework_root / 'battle_timeline.json',
                                    capture_dir / f'{journal.run}.arkframework')
                            regeneration.poll_reporting(time.monotonic(), audit)
                        if (usable and current_enabled and current_target is not None
                                and observer_state[0] not in (WAITING_GAME_INIT, WAITING_OBSERVER)
                                and not waiting_before_read and read_observer is not None
                                and self.session.observer is read_observer
                                and probe_cursor_lifetime(read_observer) is read_cursor
                                and not _android_recovering(self.session)
                                and time.monotonic() - self.last_endpoint_check >= 5):
                            started = time.monotonic()
                            observer = self.session.observer
                            # ADB may still accept TCP while the device-side route is
                            # stale. Only a live attached observer permits the fast path.
                            observer_ready = observer is not None and observer.status == ObserverStatus.READY
                            check = keep_frida_endpoint if endpoint_bound and observer_ready else ensure_frida_endpoint
                            ok, detail = check(current_target.adb_path, current_target.serial,
                                               remote=self.endpoint)
                            endpoint_bound = ok
                            finished = time.monotonic()
                            self.last_endpoint_check = finished
                            audit('frida_keepalive', {'ok': ok, 'detail': detail,
                                  'duration_ms': round((finished - started) * 1000, 1),
                                  'monotonic': finished})
                            self.events.put(('endpoint_warning', '' if ok else '事件端点保活：' + detail))
                        if (not usable and retry_allowed and current_config is not None
                                and time.monotonic() - self.last_connect_attempt >= 5):
                            self.last_connect_attempt = time.monotonic()
                            self._retry_connection(current_revision)
                        # Pace successful live reads start-to-start, with a short
                        # rest even if capture took longer than the whole period.
                        # Idle, paused and retry paths keep their existing backoff.
                        if (pending_capture_health or pending_performance or pending_attempts) and clock_retry_delay is None:
                            flush_capture_health()  # Keep disk I/O out of a pending native burst.
                        if retry_at is not None:
                            now_perf = time.perf_counter()
                            delay = max(NATIVE_BUSY_REST, retry_at - now_perf)
                            retry_plan = (read_perf, retry_at, now_perf + delay)
                            _wait_for_native_retry(self.stop, delay)
                        elif native_live_start is not None:
                            _wait_for_native_cadence(self.stop, native_live_start)
                        else:
                            delay = (clock_retry_delay if clock_retry_delay is not None else
                                     COLLECTION_PERIOD if next_live_read is None else
                                     max(COLLECTION_MIN_REST, next_live_read - time.monotonic()))
                            if clock_retry_delay is not None and rejected_attempt is not None:
                                now_perf = time.perf_counter()
                            self.stop.wait(delay)
                        if clock_retry_delay is not None and rejected_attempt is not None:
                            # A late wake may never send another mark, and an
                            # offered opening can avoid a new fresh RPC entirely.
                            # Keep the wait with its rejection until the burst
                            # flush. No clock read or I/O on ordinary success.
                            wait_trace = rejected_attempt['retry_wait'] = dict(
                                start=now_perf, target=retry_at, due=now_perf + delay,
                                woke=time.perf_counter(), checked=None)
                            if retry_at is not None and opening_progress is not None:
                                wait_trace['opening_frames'], wait_trace['opening_seconds'] = opening_progress
                finally:
                    # Session shutdown writes final audit records; keep its sink open.
                    # A transient cleanup failure gets one retry before the sink closes.
                    journal.close_deadline = self._journal_deadline
                    flush_capture_health()
                    if incidents is not None:
                        incidents.drain(journal.write, closing=True)
                    if not self.release():
                        self.release()
                    if not self._close_pc_runtime():
                        self._close_pc_runtime()
                    self._flush_pc_startup_audit()
                    config, enabled = self.effective
                    if regeneration is not None and enabled and config.platform == 'native_pc':
                        regeneration.poll_reporting(time.monotonic(), audit, force=True)
                    self.pending_history_count = len(runtime.pending_history)
                    audit('worker_stopped', {'pending_history_count': self.pending_history_count,
                        'cleanup_ok': not bool(self.cleanup_error or self.pc_cleanup_error or self.retired_errors)})
            self.deferred_log_close = journal.deferred_close
        except Exception as exc:
            self.events.put(('worker_error', str(exc)))
            traceback.print_exc(file=sys.stderr)

    def _warn_capture_log(self, message):
        # The last write may fail after the bridge's final event drain. Retain
        # its status separately so a backlog cannot hide it from the quit reply.
        self.capture_log_warning = message
        self.events.put(('warning', message))
        if self.stop.is_set():
            _write_diagnostic_event('capture-log', dict(code='log_incomplete', message='采集日志可能未完整保存。'))

    def request_stop(self, journal_deadline):
        with self._request_lock:
            self._journal_deadline = journal_deadline
            self.stop.set()

    def close(self, *, require_history_saved=False):
        with self._request_lock:
            self.stop.set()
            startup = self.pc_runtime
        if startup is not None:
            startup.cancel()
        if self.thread.ident is not None:
            self.thread.join()  # Never orphan device cleanup on UI exit / pipe EOF.
        else:
            self.release()
            self._close_pc_runtime()
        errors = self.retired_errors + [error for error in (self.cleanup_error, self.pc_cleanup_error) if error]
        if require_history_saved and self.pending_history_count:
            errors.append(f'{self.pending_history_count} 局战绩尚未保存，更新未应用。')
        if errors:
            raise RuntimeError('；'.join(errors))


def _close_collectors(state, worker, started, *, require_history_saved=False):
    deadline = started + BRIDGE_JOURNAL_CLOSE_SECONDS
    # Let the collection thread close its session and journal while the
    # independent FPS producer stops. Each writer keeps ownership of its file.
    request_stop = getattr(worker, 'request_stop', None)
    if request_stop is not None:
        request_stop(deadline)
    try:
        state.close_game_fps(journal_deadline=deadline)
    finally:
        if worker and require_history_saved:
            worker.close(require_history_saved=True)
        elif worker:
            worker.close()

    incomplete = []
    for name, warning in (('captures', getattr(worker, 'capture_log_warning', '')),
                          ('fps', state.game_fps_log_error)):
        if warning:
            incomplete.append(name)
            # Shutdown belongs to the whole process, even before source binding.
            state.add_warning(('帧率记录 · ' if name == 'fps' else '') + warning)
    return dict(incomplete_logs=incomplete) if incomplete else None


def _finish_deferred_logs(state, worker):
    deadline = time.perf_counter() + BRIDGE_JOURNAL_EXIT_SECONDS
    for name, owner in (('fps', state), ('captures', worker)):
        finish = getattr(owner, 'deferred_log_close', None)
        if finish is not None:
            owner.deferred_log_close = None
            _write_diagnostic_event('journal-close', dict(source=name, status=finish(deadline)))


def _drain_worker_events(worker, state):
    """Bound admission, retaining FIFO samples, transitions and archive commits.

    Every admitted sample still updates analysis. This neither coalesces raw
    observations nor refreshes their captured_monotonic. A running producer
    cannot prevent a reply by keeping the queue nonempty. One admitted update
    may finish after the budget; this is not an interruption of that update.
    """
    started = time.perf_counter()
    for index in range(BRIDGE_EVENT_LIMIT):
        if index and time.perf_counter() - started >= BRIDGE_EVENT_BUDGET:
            break
        try:
            event = worker.events.get_nowait()
        except queue.Empty:
            break
        state.accept(*event)


class _ConfigSave:
    """One immutable candidate. Only the stdio owner can publish it."""

    def __init__(self, request_id, op, write, publish):
        self.request_id = request_id
        self.op = op
        self.publish = publish
        self.future = Future()

        def run():
            started = time.perf_counter()
            try:
                write()
            except Exception as exc:
                self.future.set_exception(exc)
            else:
                self.future.set_result(None)
            elapsed = time.perf_counter() - started
            error = self.future.exception()
            if elapsed >= BRIDGE_SLOW_PHASE_SECONDS or error:
                _write_diagnostic_event('config-save', dict(
                    id=request_id, op=op, elapsed_ms=round(elapsed * 1000, 1),
                    error=type(error).__name__ if error else None))

        threading.Thread(target=run, name='ArkDPS config save', daemon=True).start()


def _desktop_chart(snapshot):
    """Project the chart for a requesting WPF peer, leaving the recorded telemetry intact."""
    enemy = snapshot.get('enemy')
    if not enemy:
        return snapshot
    view = enemy.copy()
    view.pop('snapshot_observation', None)
    # chart_v1 fields match EnemyView.ReadChartPoint. Only presence/coverage
    # flags are normalized. Do not round numbers or fill missing HP with zero.
    view['chart_v1'] = [
        (p.get('game_time'), p.get('entered_total_hp'), p.get('total_hp_complete', p.get('hp_complete')) is True,
         p.get('remaining_hp'), p.get('remaining_hp_complete', p.get('hp_complete')) is True,
         p.get('our_effective_damage'), p.get('our_damage_known') is True,
         p.get('our_damage_complete') is not False, p.get('break_before') is True)
        for p in view.pop('series', None) or ()
    ]
    return dict(snapshot, enemy=view)


def serve(input_stream, output, state, worker=None, *, internal_capture=False):
    """Versioned UTF-8 JSON Lines: hello, snapshot/state/error, quit/bye."""
    handshake = False
    compact_chart = False
    pending = None
    timings = TimingWindow(lambda: state.layout.performance_diagnostics,
        lambda kind, data: _write_diagnostic_event(kind, data), source='worker_stdio')
    forced_trace = os.environ.get('ARKDPS_BRIDGE_TRACE') == '1'
    last_reply: tuple[int, str, str, int] | None = None
    while True:
        if not state.layout.performance_diagnostics:
            timings.clear()
        trace = forced_trace or state.layout.debug_mode
        line = input_stream.readline(MAX_MESSAGE + 2)
        if not line:
            return
        delimiter_size = 2 if line.endswith('\r\n') else int(line.endswith('\n'))
        if len(line.encode('utf-8')) - delimiter_size > MAX_MESSAGE:
            raise ValueError('worker 消息长度越界')
        if not line.endswith('\n'):
            # EOF can interrupt a write after the JSON object but before its delimiter.
            return
        cmd = {}
        log_op, request_id = 'unknown', None
        phase = 'request'
        phase_start = started = time.perf_counter()
        response_bytes = None
        quit_requested = False
        cache_response = False

        def diagnostic(event, *, error=None):
            now = time.perf_counter()
            size = '' if response_bytes is None else f' bytes={response_bytes}'
            failure = '' if error is None else f' error={error}'
            try:
                print(f'[bridge] {datetime.now(timezone.utc).isoformat()} op={log_op} id={request_id} '
                      f'phase={phase} event={event} elapsed_ms={(now - started) * 1000:.1f} '
                      f'phase_ms={(now - phase_start) * 1000:.1f}{size}{failure}', file=sys.stderr, flush=True)
            except OSError:
                pass

        def advance(next_phase):
            nonlocal phase, phase_start
            now = time.perf_counter()
            if now - phase_start >= BRIDGE_SLOW_PHASE_SECONDS:
                diagnostic('slow')
            if state.layout.performance_diagnostics:
                timings.add(phase, int((now-phase_start)*1_000_000_000))
            phase, phase_start = next_phase, now
            if trace:
                diagnostic('begin')

        def send(payload):
            advance('write')
            if log_op in BRIDGE_KEY_COMMANDS and not trace:
                diagnostic('reply_ready')
            try:
                output.write(payload + '\n')
                advance('flush')
                output.flush()
            except OSError as exc:
                diagnostic('failed', error=type(exc).__name__)
                return False
            advance('complete')
            if state.layout.performance_diagnostics:
                timings.flush()
            if log_op in BRIDGE_KEY_COMMANDS or trace or time.perf_counter() - started >= BRIDGE_SLOW_PHASE_SECONDS:
                diagnostic('sent')
            return True

        try:
            cmd = json.loads(line)
            if isinstance(cmd, dict):
                request_op, raw_id = cmd.get('op'), cmd.get('id')
                if isinstance(request_op, str) and request_op in BRIDGE_COMMANDS:
                    log_op = request_op
                if type(raw_id) is int:
                    request_id = raw_id
            if log_op in BRIDGE_KEY_COMMANDS or trace:
                diagnostic('received')
            if not isinstance(cmd, dict) or type(cmd.get('version')) is not int or cmd.get('version') != PROTOCOL_VERSION:
                raise ValueError('不支持的 worker 协议版本')
            if request_id is None and ('id' in cmd or last_reply is not None):
                raise ValueError('worker 命令缺少整数编号')
            if request_id is not None and last_reply is not None:
                last_id, last_line, last_payload, last_size = last_reply
                if request_id < last_id:
                    raise ValueError('worker 命令编号已过期')
                if request_id == last_id:
                    if line != last_line:
                        raise ValueError('worker 重试内容与原命令不一致')
                    response_bytes = last_size
                    diagnostic('replay')
                    if not send(last_payload):
                        return
                    continue
            cache_response = request_id is not None
            advance('events')
            if worker:
                _drain_worker_events(worker, state)
            advance('command')
            op = cmd['op']
            if pending and op not in ('snapshot', 'save_status', 'quit'):
                raise ValueError('配置正在保存，请等待确认')
            if op == 'hello':
                handshake = True
                from importlib.metadata import version, PackageNotFoundError
                try:
                    frida_version = version('frida')
                except PackageNotFoundError:
                    frida_version = None
                result = dict(transport='stdio-jsonl', worker='ArkDPS Python', version=PROTOCOL_VERSION,
                              python=sys.version.split()[0], executable=sys.executable, frida=frida_version,
                              request_replay=True, deferred_save=True, game_assets=game_assets().desktop_atlases())
                compact_chart = cmd.get('enemy_chart') == 'chart_v1'
                if compact_chart:
                    result['enemy_chart'] = 'chart_v1'
                if state.native_hook_profile is not None:
                    result['native_hook_candidate'] = state.native_hook_profile
                kind = 'hello'
            elif not handshake:
                raise ValueError('必须先完成 hello 握手')
            elif op == 'quit':
                require_history_saved = cmd.get('require_history_saved', False)
                if type(require_history_saved) is not bool:
                    raise ValueError('require_history_saved 必须是布尔值')
                if pending:
                    if require_history_saved:
                        raise ValueError('配置保存尚未确认，无法更新')
                    _write_diagnostic_event('config-save', dict(id=pending.request_id, status='unconfirmed_exit'))
                result = _close_collectors(state, worker, started, require_history_saved=require_history_saved)
                kind, quit_requested = 'bye', True
            elif op == 'detect':
                if internal_capture:
                    raise ValueError('内部事件候选不连接游戏或模拟器。')
                effective = getattr(worker, 'effective', None)
                config = effective[0] if effective is not None else state.effective_connection
                platform = cmd.get('platform', config.platform)
                if state.native_hook_profile is not None and platform != 'native_pc':
                    raise ValueError('此启动测试候选不支持 MuMu 检测，请选择PC。')
                if platform == 'native_pc':
                    native_root = cmd.get('native_game_root', config.native_game_root)
                    ConnectionConfig.from_dict({'platform': platform, 'native_game_root': native_root})
                    result = ConnectionDiagnostics(
                        status=DetectionStatus.NO_INSTANCE, platform='native_pc',
                        native_game_root=native_root,
                        code='native_root_required' if not native_root else 'native_unavailable',
                        message='PC 无需 ADB 检测；请填写游戏目录并应用连接设置以检查构建和读取权限。',
                        version_expected=None).as_dict()
                elif platform == 'mumu':
                    result = detect_instances(cmd.get('adb') or None,
                                              register_mumu=worker is not None).diagnostics().as_dict()
                else:
                    raise ValueError('platform 必须是 mumu 或 native_pc')
                kind = 'state'
            elif op == 'rescan':
                if worker:
                    config, enabled = worker.effective
                    revision = worker.request(config, enabled)
                    state.expect_connection_request(config, revision)
                result, kind = None, 'state'
            else:
                def begin_save(write, publish):
                    nonlocal pending
                    pending = _ConfigSave(request_id, op, write, publish)

                if op == 'save_status':
                    if (pending is None or type(cmd.get('save_id')) is not int or
                            cmd['save_id'] != pending.request_id):
                        raise ValueError('配置保存编号不匹配')
                    result = None
                elif cmd.get('defer_save') is True and request_id is not None and op != 'snapshot':
                    result = state.command(cmd, commit=begin_save)
                    if pending:
                        # Allow a fast local save to complete in one exchange.
                        wait_futures((pending.future,), timeout=0.015)
                else:
                    result = state.command(cmd)

                if pending and op != 'snapshot':
                    if pending.future.done():
                        finished, pending = pending, None
                        finished.future.result()
                        finished.publish()
                        op = finished.op
                    else:
                        result = dict(pending_save=pending.request_id)
                        op = 'save_status'
                if op == 'connection_apply' and worker:
                    revision = worker.request(state.connection, state.layout.event_observation)
                    state.expect_connection_request(state.connection, revision)
                elif op == 'connection_apply':
                    state.finish_offline_connection()
                elif op == 'multiplayer_enabled' and worker:
                    worker.set_multiplayer_enabled(state.layout.multiplayer_enabled)
                elif op == 'performance_diagnostics' and worker:
                    worker.set_performance_diagnostics(state.layout.performance_diagnostics)
                elif op == 'debug_mode' and worker:
                    worker.set_debug_mode(state.layout.debug_mode)
                elif op == 'event_pause':
                    if worker is None:
                        raise ValueError('离线模式不支持暂停事件采集')
                    state.accept('event_capture_control', worker.request_event_pause(cmd['paused']))
                kind = 'snapshot' if op == 'snapshot' else 'state'
            advance('snapshot')
            if getattr(worker, 'effective', None) is not None:
                state.effective_connection = worker.effective[0]
            snapshot = state.snapshot()
            reply = dict(version=PROTOCOL_VERSION, id=request_id, kind=kind, ok=True,
                         result=result, state=_desktop_chart(snapshot) if compact_chart else snapshot)
        except Exception as exc:
            diagnostic('failed', error=type(exc).__name__)
            reply = dict(version=PROTOCOL_VERSION, id=request_id,
                         kind='error', ok=False, error=str(exc))
        advance('encode')
        encode_error = None
        try:
            payload = json.dumps(reply, ensure_ascii=False, allow_nan=False)
            response_bytes = len(payload.encode('utf-8'))
            if response_bytes > MAX_MESSAGE:
                diagnostic('failed', error='oversize')
                encode_error = 'worker 响应长度越界'
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            diagnostic('failed', error=type(exc).__name__)
            encode_error = 'worker 无法编码响应'
        if encode_error is not None:
            payload = json.dumps(dict(version=PROTOCOL_VERSION, id=request_id, kind='error',
                                      ok=False, error=encode_error), ensure_ascii=False)
            response_bytes = len(payload.encode('utf-8'))
        # A completed command can outlive the parent's wait for its response.
        # Cache the actual reply, including errors, before the first pipe write.
        if cache_response:
            last_reply = (request_id, line, payload, response_bytes)
        if not send(payload) or quit_requested:
            return


def main(*, native_pc_observer_factory=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--fixture', type=Path)
    parser.add_argument('--internal-capture', metavar='SCENARIO')
    parser.add_argument('--adb')
    parser.add_argument('--serial')
    parser.add_argument('--platform', choices=('mumu', 'native_pc'))
    parser.add_argument('--native-game-root')
    parser.add_argument('--native-pc-event-backend', choices=PC_EVENT_BACKENDS)
    parser.add_argument('--native-pc-event-feed', type=native_event_feed_path)
    parser.add_argument('--event-queue-memory-mib', type=event_queue_memory_argument)
    parser.add_argument('--arkframework-root', type=Path)
    parser.add_argument('--no-events', action='store_true')
    parser.add_argument('--debug-mode', action='store_true')
    parser.add_argument('--frida-remote')
    args = parser.parse_args()
    from native_pc.internal_entry import portable_manifest
    manifest = portable_manifest(ROOT)
    from native_pc.internal_entry import native_hook_candidate_profile, native_hook_candidate_arguments
    try:
        hook_profile = native_hook_candidate_profile(ROOT)
        native_hook_candidate_arguments(hook_profile, args)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    if manifest and manifest.get('internal_event_backend') and args.internal_capture is None:
        parser.error('内部候选需要显式选择 --internal-capture，启动方式见随包说明。')
    if args.internal_capture is not None:
        if (not args.offline or args.no_events or any(value is not None for value in
                (args.fixture, args.adb, args.serial, args.platform, args.native_game_root,
                 args.native_pc_event_backend, args.native_pc_event_feed,
                 args.arkframework_root, args.frida_remote))):
            parser.error('--internal-capture requires --offline and excludes live or other fixture options')
        from native_pc.internal_entry import internal_host, internal_state_dir
        try:
            host = internal_host(ROOT)
            args.state_dir = internal_state_dir(ROOT, args.state_dir, desktop=True)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    if args.offline and args.state_dir is None:
        parser.error('--offline requires an isolated --state-dir')
    if args.fixture and not args.offline:
        parser.error('--fixture requires --offline')
    pc_event_override = args.native_pc_event_backend is not None or args.native_pc_event_feed is not None
    if pc_event_override and (args.platform == 'mumu' or args.frida_remote):
        parser.error('PC 事件内核参数只支持 PC 平台')
    instance = None
    if not args.offline:
        instance = socket.socket()
        operation = 'bind'
        try:
            instance.bind(('127.0.0.1', 27380))
            operation = 'listen'
            instance.listen(1)
        except OSError as error:
            instance.close()
            _write_diagnostic_event('listener', {'operation': operation, 'port': 27380,
                'utc': datetime.now(timezone.utc).isoformat(),
                'error_type': type(error).__name__, 'system_error': getattr(error, 'winerror', None) or error.errno})
            raise SystemExit('ArkDPS 无法启动单实例监听；请查看日志。') from error
    output = sys.stdout
    sys.stdout = sys.stderr  # stdout is exclusively the protocol stream
    state = DesktopState(args.state_dir)
    state._event_queue_memory_override = args.event_queue_memory_mib
    if args.debug_mode:
        state.layout = replace(state.layout, debug_mode=True)
    effective_config = replace(
        state.connection, adb_path=args.adb or state.connection.adb_path,
        serial=args.serial or state.connection.serial,
        auto_detect=False if args.serial else state.connection.auto_detect,
        platform=args.platform or ('native_pc' if args.native_game_root is not None or args.arkframework_root is not None
                                   or pc_event_override
                                   else state.connection.platform),
        native_game_root=(args.native_game_root if args.native_game_root is not None
                          else state.connection.native_game_root),
        native_pc_event_backend=args.native_pc_event_backend or state.connection.native_pc_event_backend,
        event_queue_memory_mib=state.event_queue_memory_requested(),
        native_pc_event_feed=(args.native_pc_event_feed if args.native_pc_event_backend == 'native'
                              else args.native_pc_event_feed or state.connection.native_pc_event_feed))
    state.effective_connection = effective_config
    if args.fixture:
        state.accept('sample', json.loads(args.fixture.read_text('utf-8')))
    if args.internal_capture is not None:
        from native_pc.internal_capture import run_internal_capture
        state.effective_connection = replace(effective_config, platform='native_pc', native_pc_event_backend='native')
        state.accept('connection', '内部 PC 事件候选 · 自有测试数据')

        def publish_internal_sample(sample):
            scene = autochess_scene(sample)
            if scene is not None or state._autochess_scene_announced:
                state.accept('autochess_scene', scene)
            state.accept('sample', sample)

        try:
            result = run_internal_capture(host, args.internal_capture, state.directory,
                                          publish=publish_internal_sample)
            if result.get('status') != 'ok':
                state.accept('error', str(result.get('error') or '内部采集未通过'))
            elif state.last is not None:
                state.accept('lifecycle', 'frozen')
        except (OSError, RuntimeError, ValueError) as exc:
            state.accept('error', str(exc))
        state.refresh_history()
    worker = None if args.offline else CollectionWorker(
        state, endpoint=args.frida_remote or DEFAULT_FRIDA_REMOTE,
        arkframework_root=args.arkframework_root,
        native_pc_observer_factory=native_pc_observer_factory)
    if worker:
        revision = worker.request(effective_config,
            False if args.no_events else (True if args.frida_remote is not None else state.layout.event_observation))
        state.expect_connection_request(effective_config, revision)
    try:
        if worker:
            state.start_game_fps()
            worker.thread.start()
        if args.internal_capture is not None:
            serve(sys.stdin, output, state, internal_capture=True)
        else:
            serve(sys.stdin, output, state, worker)
    finally:
        try:
            try:
                _close_collectors(state, worker, time.perf_counter())
            finally:
                _finish_deferred_logs(state, worker)
        finally:
            if instance:
                instance.close()


if __name__ == '__main__':
    main()
