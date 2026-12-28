"""Publish verified Windows counters through the shared battle lifecycle."""

import hashlib
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import struct
import time

from collector import NativeClockBusy, ProcessChanged, SampleUnavailable, SnapshotGap, UnsupportedVersion
from connection import ConnectionDiagnostics, DetectionStatus, VersionStatus
from enemy_telemetry import EnemyTelemetry, NativeEnemyObservations, _load_enemy_db, native_enemy_view
from event_probe import BarrierBusy, annotate_barrier_busy, native_autochess_context_bound
from metrics import timed
from native_pc.probe_native_pc import ApiFailure, BUILD_ID
from native_pc.probe_native_pc_actions import capture_actions
from native_pc.probe_native_pc_battle import NativePcBattleProbe, ResearchFailure
from native_pc.probe_native_pc_enemies import capture_enemies
from native_pc.probe_native_pc_flow import FlowPlan, capture_game_flow, finish_transition
from native_pc.probe_native_pc_presence import capture_presence
from native_pc.probe_native_pc_roster import capture_roster
from native_pc.probe_native_pc_rows import capture_character_rows
from native_pc.probe_native_pc_stage_spawns import capture_stage_spawns
from roster import CharacterEntry, RosterSnapshot
from source_classification import classify_unmapped_source


SNAPSHOT_ONLY = 'PC 事件观察尚未连接，当前显示原生累计统计。'
ENEMY_SAMPLE_INTERVAL = 1.0
ENEMY_MAX_AGE = 2.5
STAGE_PLAN_RETRY_INTERVAL = 1.0
STAGE_PLAN_RECHECK_INTERVAL = 5.0
ACTION_JOURNAL_SAMPLE_INTERVAL = 1.0

# Use the worker's existing opt-in, once-per-second timing window. The probes
# themselves stay standalone. Nesting under native_pc_independent accounts
# for optional work even on attempts rejected by the final clock guard.
capture_character_rows = timed('native_pc_actor_rows')(capture_character_rows)
capture_presence = timed('native_pc_presence')(capture_presence)
capture_enemies = timed('native_pc_enemies')(capture_enemies)
capture_game_flow = timed('native_pc_game_flow')(capture_game_flow)
capture_stage_spawns = timed('native_pc_stage_spawns')(capture_stage_spawns)
capture_actions = timed('native_pc_actions')(capture_actions)
capture_roster = timed('native_pc_roster')(capture_roster)


def _flow(report):
    return report.get('game_flow') if report.get('game_flow_status') == 'available' else None


@timed('native_pc_ordinary_reject')
def _ordinary_opening_error(mark, raw):
    # Calls count fully guarded early rejections. Duration covers only
    # diagnostic construction, not the work avoided or the rejected window.
    error = BarrierBusy('ordinary counters already crossed the opening frame')
    return annotate_barrier_busy(error, 'ordinary_opening', before=mark, sample=raw)


def _capture_fields(read, context, *, event_identity_only=False, counters_outside_event_frame=False):
    fields = {}
    for key, capture in (('actor_rows', capture_character_rows), ('roster', capture_roster),
                         ('presence', capture_presence)):
        if key == 'actor_rows' and counters_outside_event_frame:
            fields.update(actor_rows=None, actor_rows_status='not_requested',
                          actor_rows_reason='outside_opening_event_frame')
            continue
        if event_identity_only and key in ('roster', 'presence'):
            fields.update({key: None, f'{key}_status': 'not_requested',
                           f'{key}_reason': 'native_event_identity'})
            continue
        if key == 'presence':
            checkpoint = context.get('before_presence')
            if checkpoint is not None and checkpoint():
                return dict(fields, skipped_presence=True)
            context = dict(context, compact_presence=True)
        try:
            fields.update(capture(read, context))
        except (ApiFailure, ResearchFailure) as error:
            reason = (error.reason if isinstance(error, ResearchFailure)
                      else f'{error.operation}({error.code})')
            fields.update({key: None, f'{key}_status': 'unavailable',
                           f'{key}_reason': reason})
    return fields


def _roster(sample):
    raw = sample['roster']
    side = raw['local_side']
    presence = sample.get('presence')
    present_known = (sample.get('presence_status') == 'available'
                     and presence is not None and presence['local_side'] == side)
    present = (frozenset(unit['data_uid'] for unit in presence['entities']
                         if unit['player_side'] == side and unit['borned']
                         and not unit['is_disappeared']) if present_known else frozenset())
    return RosterSnapshot(
        frame=sample['frame'], local_player_side=side,
        entries=tuple(CharacterEntry(cid=entry['id'], unique_id=entry['unique_id'],
                                    is_token=entry['is_token'], is_predefined=entry['is_predefined'],
                                    host_key=entry['host_key'], host_uid=entry['host_uid'],
                                    player_side=entry['side']) for entry in raw['entries']),
        present_unique_ids=present, present_known=present_known,
    )


def _duration_membership_verified(raw, roster):
    if not roster.present_known or type(roster.local_player_side) is not int:
        return False
    side = roster.local_player_side
    local = {}
    for entry in roster.entries:
        if entry.player_side == side:
            previous = local.setdefault(entry.unique_id, entry)
            if previous != entry:
                return False
    for unit in raw['presence']['entities']:
        if unit['player_side'] != side or not unit['borned'] or unit['is_disappeared']:
            continue
        entry = local.get(unit['data_uid'])
        if unit.get('inited') is not True:
            return False
        if entry is None:
            # Known map devices do not contribute to a squad operator's time.
            if not classify_unmapped_source(unit.get('id')):
                return False
        elif (unit.get('id'), unit.get('is_token'), unit.get('is_predefined')) != (
                entry.cid, entry.is_token, entry.is_predefined):
            return False
    return True


class NativePcCollector:
    """Own the read handle and stage the pair acquired under one frame guard."""

    enemy_frame_bound = True
    autochess_absence_is_exit = True
    allow_event_identity_sampling = True

    def __init__(self, game_root, *, probe_factory=None, collect_actions=True, event_identity_only=False):
        self.game_root = Path(game_root).expanduser() if game_root else None
        self._next_scoped_presence = float('-inf')
        self._scoped_presence_seq = 0
        self.probe_factory = probe_factory or NativePcBattleProbe
        self._flow_plan = FlowPlan()
        self.collect_actions = collect_actions
        self.event_identity_only = event_identity_only
        self.process = None
        self._pending = None
        self._enemy_battle = None
        self._enemy_snapshot = None
        self._enemy_snapshot_pair = self._enemy_view_scope = self._enemy_scoped_snapshot = None
        self._enemy_catalog = None
        self._enemy_observations = NativeEnemyObservations()
        self._enemy_events = EnemyTelemetry(None)
        self._next_enemy = float('-inf')
        self._stage_plan_scope = None
        self._stage_plan_candidate = None
        self._stage_plan_confirmed = None
        self._next_stage_plan = float('-inf')
        self._next_action_journal = float('-inf')
        self._optional_attempt = self._optional_recovery = None
        self.event_capability = dict(status='unavailable', error=SNAPSHOT_ONLY)
        self.diagnostics = ConnectionDiagnostics(platform='native_pc', version_expected=BUILD_ID,
            native_game_root=str(self.game_root) if self.game_root is not None else None)

    def connect(self, *, locate=False):
        if self.process is not None:
            raise RuntimeError('PC 采集器已连接')
        if self.game_root is None:
            self.diagnostics.status = DetectionStatus.ERROR
            self.diagnostics.code = 'native_root_required'
            self.diagnostics.error = '尚未选择 PC 游戏目录。请在「连接设置」中选择启动器或游戏文件夹，再点「应用设置并重连」。'
            raise SampleUnavailable(self.diagnostics.error)
        try:
            self.process = self.probe_factory(self.game_root)
            self._flow_plan = FlowPlan()
        except ResearchFailure as exc:
            diag = self.diagnostics
            diag.details = dict(reason=exc.reason, **(exc.diagnostic or {}))
            diag.status = DetectionStatus.ERROR
            diag.code = 'native_unavailable'
            if exc.status == 'unsupported_build':
                diag.code = 'native_unsupported_build'
                diag.version_status = VersionStatus.INCOMPATIBLE
                diag.error = '游戏版本校验未通过。请确认选中了正在玩的游戏目录，再检查 ArkDPS 是否有更新。'
                raise UnsupportedVersion(diag.error, diagnostics=diag) from exc
            if diag.details.get('win32_error') == 5 and exc.status == 'process_access_failed':
                diag.code = 'native_permission_denied'
                diag.error = 'Windows 拒绝了读取游戏的请求。请确认 ArkDPS 正以管理员身份运行，再重新连接。'
            elif exc.reason == 'process_not_unique':
                diag.status = DetectionStatus.NO_INSTANCE
                diag.error = '无法确定要连接的游戏。请确认游戏目录选对了，并且只打开一个《明日方舟》PC 窗口。'
            else:
                diag.error = '暂时读不到 PC 游戏数据。请等游戏进入大厅后再重新连接。'
            raise SampleUnavailable(diag.error) from exc
        diag = self.diagnostics
        diag.status = DetectionStatus.READY_UNIQUE
        diag.code, diag.error = None, ''
        diag.connection_ok = True
        diag.version_status = VersionStatus.COMPATIBLE
        diag.version_actual = self.process.build['source_build']
        diag.version_expected = diag.version_actual
        diag.native_game_root = str(self.game_root.resolve())
        diag.process_pid = self.process.pid
        diag.process_created_filetime = self.process.process_instance[1]
        diag.message = 'PC 已连接 · 只读累计统计'
        diag.details = {'build': self.process.build, 'fixed_module_bytes_match': True}

    def observer_binding(self, **values):
        # Legacy callers explicitly request the sampler's next-state prediction.
        return self.observer_binding_with_scope(**values, allow_reset_prediction=True)[0]

    def observer_binding_with_scope(self, *, frame, game_time, native_identity, native_stage_id,
                                    native_process_pid, native_fixed_time,
                                    generation_binding=None, allow_reset_prediction=False):
        """Name a probe mark for independent validation by the guarded sample.

        The opening mark precedes the native read. It predicts the sampler's
        next serial using the same transition rule, without updating its state.
        The capture barrier then requires the independently sampled identity,
        exact clock and both marks to agree before any event is accepted.
        """
        process = self.process
        if process is None or not process.process_alive():
            raise ProcessChanged('PC 游戏进程已退出，无法确认事件归属。')
        if (type(native_process_pid) is not int or native_process_pid != process.pid
                or not isinstance(native_identity, dict)
                or set(native_identity) != {'controller', 'native', 'logger', 'stats', 'level'}):
            raise SnapshotGap('PC 事件来源 的进程或战局根无效。')
        roots = []
        for key in ('controller', 'native', 'logger', 'stats', 'level'):
            value = native_identity[key]
            if not isinstance(value, str) or re.fullmatch(r'0x[0-9a-fA-F]{1,16}', value) is None:
                raise SnapshotGap('PC 事件来源 的战局根格式无效。')
            address = int(value, 16)
            if not 0x10000 <= address <= 0x00007FFFFFFFFFFF or address % 8:
                raise SnapshotGap('PC 事件来源 的战局根范围无效。')
            roots.append(address)
        if (type(frame) is not int or not 0 <= frame <= 0xFFFFFFFF
                or type(game_time) not in (int, float) or not math.isfinite(game_time)
                or not 0 <= game_time <= 864000
                or not isinstance(native_fixed_time, str)
                or re.fullmatch(r'[0-9]{1,20}', native_fixed_time) is None
                or int(native_fixed_time) > 0x7FFFFFFFFFFFFFFF
                or int(native_fixed_time) / (1 << 32) != game_time
                or not isinstance(native_stage_id, str) or not native_stage_id):
            raise SnapshotGap('PC 事件来源 的原始逻辑时钟或关卡无效。')
        identity = tuple(roots)
        birth = tuple(process.process_instance)
        build = self.diagnostics.version_actual
        if generation_binding is not None:
            if (generation_binding['identity'] != identity or generation_binding['stage'] != native_stage_id
                    or generation_binding['process_instance'] != birth or generation_binding['source_build'] != build):
                raise RuntimeError('PC 事件来源 已确认世代的进程、根或关卡改变')
            serial = generation_binding['serial']
            if (process._identity != identity or process._stage_id != native_stage_id
                    or process._serial != serial):
                raise SampleUnavailable('PC 已确认事件世代不属于当前独立战局，请等待新世代')
        else:
            current = process._last_clock
            historical = (current is not None and
                          (frame < current[0] or int(native_fixed_time) < current[1]))
            changed = (process._identity is not None and
                       (process._identity != identity or process._stage_id != native_stage_id))
            if not allow_reset_prediction and changed:
                raise SampleUnavailable('PC 首次事件标记不属于当前独立战局，请重采')
            if not allow_reset_prediction and historical:
                # A first asynchronous publication may lag forever. Its clock
                # cannot predict a reset: propose the current independently
                # sampled serial, without committing any generation mapping.
                serial = process._serial
            else:
                serial = process.battle_serial_for(identity, frame, int(native_fixed_time), native_stage_id)
        words = (*identity, serial)
        digest = hashlib.sha256(struct.pack(f'<{len(words)}Q', *words)).hexdigest()
        session = ':'.join(map(str, (*birth, digest)))
        binding = dict(native_session=session, source_build=build)
        scope = dict(identity=identity, stage=native_stage_id, process_instance=birth,
                     serial=serial, native_session=session, source_build=build,
                     sampler_confirmed=(process._identity == identity and process._stage_id == native_stage_id
                                        and process._serial == serial))
        return binding, scope

    def observer_boot_ready(self):
        if self.process is None:
            raise SampleUnavailable('PC 采集器尚未连接。')
        ready = self.process.observer_boot_ready()
        self.observer_boot_reason = None if ready else getattr(self.process, 'observer_boot_reason', None)
        self.diagnostics.details['observer_boot'] = dict(ready=ready, reason=self.observer_boot_reason)
        return ready

    def locate_lifecycle(self):
        if self.process is None:
            raise SampleUnavailable('PC 采集器尚未连接')

    def read_lifecycle_with_event_identity(self, mark):
        if (self.allow_event_identity_sampling and mark is not None
                and 'AUTOCHESS' not in str(mark.get('native_stage_id')).upper()):
            process = self.process
            roots = getattr(process, '_identity', None)
            last = getattr(process, '_last_clock', None)
            if (not roots or len(roots) != 5 or last is None or mark.get('native_stage_id') != process._stage_id
                    or mark.get('source_build') != self.diagnostics.version_actual
                    or mark.get('native_identity') != dict(zip(
                        ('controller', 'native', 'logger', 'stats', 'level'), map(hex, roots)))
                    or type(mark.get('frame')) is not int or mark['frame'] < last[0]
                    or type(mark.get('game_time')) not in (int, float) or mark['game_time'] < last[1] / (1 << 32)):
                mark = None
        return self.read_lifecycle(event_identity_mark=mark if self.allow_event_identity_sampling else None)

    @timed('native_pc_independent')
    def read_lifecycle(self, *, event_identity_mark=None):
        self._rollback_optional()
        self._pending = None
        self._enemy_snapshot_pair = None
        self.locate_lifecycle()
        try:
            extra_reader = self._capture
            if event_identity_mark is not None:
                def extra_reader(read, context):
                    return self._capture(read, context, event_identity_mark=event_identity_mark)
            report = self.process.sample(extra_reader=extra_reader)
        except BaseException:
            self._rollback_optional()
            raise
        status = report['status']
        if status != 'sample_available':
            self._rollback_optional()
        if status == 'waiting_for_battle' and report.get('reason') == 'singleton_is_null':
            self._reset_enemy_observation()
            self._reset_stage_plan()
            self._next_action_journal = float('-inf')
            return dict(battle=None, state=None, ready=False, transiting=False, source='', target='')
        if status in ('process_exited', 'process_changed'):
            self._optional_recovery = None
            self._reset_stage_plan()
            raise ProcessChanged('PC 游戏进程已变化，正在重新连接。')
        if status == 'sample_retry' and report.get('reason') == 'frame_or_lifecycle_changed':
            error = NativeClockBusy('PC 战局正在准备或跨帧重试（frame_or_lifecycle_changed）')
            if type(report.get('diagnostic')) is dict:
                error.native_window = report['diagnostic'].get('native_window')
            raise error
        if status in ('waiting_game_init', 'battle_not_ready', 'sample_retry'):
            raise SampleUnavailable(f'PC 战局正在准备或跨帧重试（{report.get("reason")}）')
        if status != 'sample_available':
            self._reset_stage_plan()
            diagnostic = report.get('diagnostic')
            detail = (f'{diagnostic["api"]}({diagnostic["win32_error"]})'
                      if isinstance(diagnostic, dict) and 'api' in diagnostic and 'win32_error' in diagnostic
                      else report.get('reason'))
            # Keep the structured values on the exception itself. The message
            # stays a plain string so existing callers and logs are unchanged.
            raise SnapshotGap(f'PC 采样暂不可用（{detail}）',
                              diagnostic=diagnostic if isinstance(diagnostic, dict) else None)
        raw = report['sample']
        # The probe can see a reset while the roster is unavailable. Keep that
        # boundary even if the next publishable frame has caught up to the old one.
        window_guard = raw.get('native_window_guard')
        if window_guard is not None:
            try:
                roots = window_guard['before']['native_identity']
                if (window_guard.get('version') != 1 or window_guard.get('source') != 'native_pc_guarded_read'
                        or window_guard['before'] != window_guard['after']
                        or window_guard['process_instance_before'] != window_guard['process_instance_after']
                        or tuple(window_guard['process_instance_before']) != self.process.process_instance
                        or window_guard['source_build'] != self.diagnostics.version_actual
                        or window_guard['battle_serial'] != raw['battle_serial']
                        or set(roots) != {'controller', 'native', 'logger', 'stats', 'level'}):
                    raise ValueError('guarded native identity changed')
                identity_words = (*[int(roots[key], 16) for key in ('controller', 'native', 'logger', 'stats', 'level')],
                                  raw['battle_serial'])
            except (KeyError, TypeError, ValueError) as error:
                raise SnapshotGap('PC 原始采样守卫不完整或身份冲突') from error
        else:
            identity_words = (*self.process.battle_identity, raw['battle_serial'])
        if event_identity_mark is not None and raw.get('opening_frame_crossed') is True:
            # No fields from a rejected frame can enter the feed. This still
            # requires the independent probe's closing root, clock and process
            # checks above. Cancellation consumes no event cursor or deadline.
            if window_guard is None:
                raise SnapshotGap('PC 跨帧快照缺少独立采样守卫')
            raise _ordinary_opening_error(event_identity_mark, raw)
        identity = hashlib.sha256(struct.pack(f'<{len(identity_words)}Q', *identity_words)).hexdigest()
        battle = (identity,)
        stage_id = raw.get('stage_id') if raw.get('stage_status') == 'available' else None
        plan_scope = ((battle, stage_id) if isinstance(stage_id, str) and stage_id
                      and stage_id.strip() == stage_id else None)
        if plan_scope != self._stage_plan_scope:
            self._reset_stage_plan(plan_scope)
        if ('stage_spawns_status' in raw and raw['stage_spawns_status'] != 'available'):
            self._invalidate_stage_plan()
        flow = _flow(raw)
        abandoned = (raw['battle_state'] == 2 and raw.get('battle_result') == 0
                     and finish_transition(flow, stage_id))
        evidence = 'native_pc_guarded_memory'
        if abandoned:
            evidence += '+native_pc_game_flow'
        # The squad page hint also read True during a confirmed ordinary action.
        # Keep mode unknown until it can be established for the actual battle.
        metadata = dict(evidence=evidence, platform='native_pc',
                        source_build=self.diagnostics.version_actual, stage_id=stage_id, practice=None,
                        outcome='abandoned' if abandoned else raw.get('outcome'))
        lifecycle = dict(battle=battle, state=raw['battle_state'], ready=True, transiting=abandoned,
                         source=flow['source_scene'].casefold() if abandoned else '',
                         target='battle_finish' if abandoned else '', metadata=metadata)
        self._pending = (lifecycle, report)
        return lifecycle

    def _capture(self, read, context, *, event_identity_mark=None):
        advanced = False
        bound = (event_identity_mark is not None
                 and event_identity_mark.get('native_stage_id') == context.get('stage_id')
                 and all(int(event_identity_mark['native_identity'][root], 16) == context.get(field)
                         for root, field in (('controller', 'battle_controller'), ('logger', 'battle_logger'),
                                             ('stats', 'battle_stats'), ('level', 'level_data'))))
        if bound:
            frame, when = event_identity_mark.get('frame'), event_identity_mark.get('game_time')
            current_frame, current_time = context.get('frame'), context.get('game_time')
            same_tick = (current_frame, current_time) == (frame, when)
            # The opening mark belongs to this call. At higher game speeds
            # several ticks can pass before the independent snapshot starts.
            # This selects its read plan only; the closing proof owns admission.
            advanced = (type(frame) is int and type(current_frame) is int
                         and type(when) in (int, float) and type(current_time) in (int, float)
                         and current_frame > frame and current_time > when
                         and context.get('battle_state') == 2
                         and context.get('battle_native') == int(event_identity_mark['native_identity']['native'], 16))
            bound = same_tick or advanced
        event_identity = ((self.event_identity_only or bound) and context.get('stage_status') == 'available'
                          and 'AUTOCHESS' in str(context.get('stage_id', '')).upper())
        flow = None
        if (advanced and not event_identity and context.get('stage_status') == 'available'
                and context.get('stage_id') and 'AUTOCHESS' not in context['stage_id'].upper()
                and event_identity_mark.get('native_battle_state') == 2):
            # The ordinary contract requires an exact opening frame. A
            # crossed opening can never certify these counters. Still observe
            # real departures, including state-2 transitions to battle_finish.
            flow = capture_game_flow(read, context, self._flow_plan)
            if (_flow(flow) or {}).get('transiting') is False:
                return dict(flow, opening_frame_crossed=True)
        scope = (tuple(context.get(key) for key in (
            'battle_controller', 'battle_logger', 'battle_stats', 'level_data', 'stage_id')),
            context.get('frame'), context.get('game_time'))
        recovery, self._optional_recovery = self._optional_recovery, None
        recovering = (
            recovery is not None and recovery[0] == scope[0]
            and all(type(current) in (int, float) and type(previous) in (int, float)
                    and current >= previous for current, previous in zip(scope[1:], recovery[1:]))
        )
        check_clock = None
        stage = context.get('stage_id')
        if (not recovering and flow is None and context.get('battle_state') == 2
                and context.get('stage_status') == 'available' and stage
                and 'AUTOCHESS' not in stage.upper()):
            check_clock = context.get('clock_already_crossed')
        if event_identity:
            # The independent PC event envelope owns the account/actor table.
            # Skip the redundant legacy identity walks. Retain actor counters
            # for the existing initial-skill baseline check and diagnostics;
            # the event-only adapter never splits them into player amounts.
            # The shared event window discards counters if its opening mark
            # already precedes this frame. A full character walk here only
            # extends the independent clock bracket and can starve that window.
            fields = _capture_fields(read, context, event_identity_only=True,
                                     counters_outside_event_frame=advanced)
        else:
            # The callback only vetoes a read. A successful checkpoint cannot
            # authorize a sample or bypass the final clock and lifetime proof.
            core = context
            if check_clock is not None and any(self._display_due(time.monotonic(), event_identity)):
                core = dict(context, before_presence=check_clock)
            fields = _capture_fields(read, core)
        if recovering:
            # A rejected expensive optional read must not make every retry
            # expensive. One ordinary core/flow attempt precedes its next try.
            fields.update(flow if flow is not None else capture_game_flow(read, context, self._flow_plan))
            return fields
        # Keep the original scheduling point. A task that became due during
        # the core walk can still run on this attempt.
        now = time.monotonic()
        opening = (event_identity_mark or {}).get('native_autochess_context') or {}
        if (event_identity and bound and context.get('battle_state') == 2
                and opening.get('phase') in (4, 5, 6) and opening.get('status') == 'available'
                and isinstance(opening.get('players'), list) and 1 <= len(opening['players']) <= 4
                and now >= self._next_scoped_presence
                and self._next_scoped_presence < self._next_enemy):
            # One optional read per second. A rejected tick must get a cheap
            # retry, and a presence sample never delays the next enemy deadline.
            self._scoped_presence_seq += 1
            try:
                fields.update(capture_presence(read, context))
                fields['scoped_presence_seq'] = self._scoped_presence_seq
            finally:
                self._next_scoped_presence = time.monotonic() + 1.0
            presence = fields.get('presence')
            if opening.get('collection_mode') == 'local' and presence:
                self_index = opening.get('self_player_index')
                members = opening.get('memberships') or ()
                local = {(m['data_uid'], m['cid'], m['player_side']) for m in members
                         if isinstance(m, dict) and type(self_index) is int
                         and type(m.get('player_index')) is int and m['player_index'] == self_index
                         and type(m.get('data_uid')) is int and isinstance(m.get('cid'), str)
                         and type(m.get('player_side')) is int}
                presence['entities'] = [u for u in presence['entities']
                                        if (u['data_uid'], u['id'], u['player_side']) in local]
            fields.update(capture_game_flow(read, context, self._flow_plan))
            return fields
        enemy_due, plan_due, action_due = self._display_due(now, event_identity)
        if enemy_due or plan_due or action_due:
            # Both veto points own the same retry slot and roll back together.
            self._stage_optional(scope)
            if fields.get('skipped_presence') or (check_clock is not None and check_clock()):
                return fields
        if enemy_due:
            self._next_enemy = now + ENEMY_SAMPLE_INTERVAL
            fields.update(capture_enemies(read, context))
        fields.update(flow if flow is not None else capture_game_flow(read, context, self._flow_plan))
        # Keep the original priority and field order, one witness per slot.
        if not enemy_due and plan_due:
            interval = (STAGE_PLAN_RECHECK_INTERVAL if self._stage_plan_confirmed
                        else STAGE_PLAN_RETRY_INTERVAL)
            self._next_stage_plan = now + interval
            try:
                fields.update(capture_stage_spawns(read, context))
            except (ApiFailure, ResearchFailure):
                fields.update(stage_spawns_status='unavailable', stage_spawns=None,
                              stage_spawns_reason='optional_stage_plan_read_failed')
        elif not enemy_due and action_due:
            self._next_action_journal = now + ACTION_JOURNAL_SAMPLE_INTERVAL
            try:
                fields.update(capture_actions(read, context))
            except (ApiFailure, ResearchFailure):
                fields.update(actions_status='unavailable', actions=None,
                              actions_reason='optional_action_journal_read_failed')
        return fields

    def _display_due(self, now, event_identity):
        return (now >= self._next_enemy, now >= self._next_stage_plan,
                self.collect_actions and not event_identity and now >= self._next_action_journal)

    def _stage_optional(self, scope):
        self._optional_attempt = ((self._next_enemy, self._next_stage_plan, self._next_action_journal),
                                  self._stage_plan_scope, scope)

    def _rollback_optional(self):
        attempt, self._optional_attempt = self._optional_attempt, None
        if attempt is not None:
            deadlines, plan_scope, scope = attempt
            self._next_enemy, plan_deadline, self._next_action_journal = deadlines
            if plan_scope == self._stage_plan_scope:
                self._next_stage_plan = plan_deadline
            self._optional_recovery = scope

    def _reset_stage_plan(self, scope=None):
        self._stage_plan_scope = scope
        self._stage_plan_candidate = self._stage_plan_confirmed = None
        self._next_stage_plan = float('-inf')

    def _invalidate_stage_plan(self, candidate=None):
        self._stage_plan_candidate = candidate
        self._stage_plan_confirmed = None
        self._next_stage_plan = min(self._next_stage_plan,
                                    time.monotonic() + STAGE_PLAN_RETRY_INTERVAL)

    def _observe_stage_plan(self, raw):
        if self._stage_plan_scope is None or 'stage_spawns_status' not in raw:
            return
        payload = raw.get('stage_spawns')
        try:
            if (raw['stage_spawns_status'] != 'available' or not isinstance(payload, dict)
                    or type(payload.get('schema_version')) is not int or payload['schema_version'] != 1
                    or payload.get('scope') != 'current_stage_waves_spawn_structure'
                    or not isinstance(payload.get('spawn_actions'), list)):
                raise ValueError('unavailable stage structure')
            plan = dict(fixed_count=payload.get('scheduled_counted_spawn_count'),
                        conditional_actions=payload.get('conditional_spawn_action_count'),
                        branches_present=payload.get('branch_container_present'))
            if (any(type(plan[key]) is not int or plan[key] < 0
                    for key in ('fixed_count', 'conditional_actions'))
                    or type(plan['branches_present']) is not bool):
                raise ValueError('invalid stage structure counters')
            # Include all action positions, IDs and flags, not just the total.
            # The independent read-cost field is deliberately outside this hash.
            signature = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False)
        except (ValueError, TypeError):
            self._invalidate_stage_plan()
            return
        previous = self._stage_plan_candidate
        if previous is None or previous[0] != signature:
            self._invalidate_stage_plan((signature, raw['frame']))
        elif raw['frame'] > previous[1]:
            self._stage_plan_confirmed = (raw['frame'], plan)
            self._next_stage_plan = max(self._next_stage_plan,
                                        time.monotonic() + STAGE_PLAN_RECHECK_INTERVAL)

    def _with_stage_plan(self, view, frame):
        confirmed = self._stage_plan_confirmed
        plan = (dict(confirmed[1]) if confirmed is not None and type(frame) is int
                and frame >= confirmed[0] else None)
        return dict(view, stage_plan=plan)

    def _reset_enemy_observation(self):
        self._enemy_battle = None
        self._enemy_snapshot = None
        self._enemy_snapshot_pair = self._enemy_view_scope = self._enemy_scoped_snapshot = None
        self._optional_recovery = None
        self._next_enemy = float('-inf')
        self._enemy_observations.reset()
        self._enemy_events.reset()

    def _take_guarded_report(self, lifecycle):
        pending, self._pending = self._pending, None
        if pending is None or pending[0] is not lifecycle:
            self._rollback_optional()
            raise SnapshotGap('PC 的同帧累计及编队数据已失效')
        report = pending[1]
        raw = report['sample']
        missing = [key for key in ('actor_rows', 'roster')
                   if raw.get(f'{key}_status') != 'available' or raw.get(key) is None]
        event_candidate = bool(missing and raw.get('stage_status') == 'available'
                               and 'AUTOCHESS' in str(raw.get('stage_id', '')).upper())
        if missing and not event_candidate:
            self._rollback_optional()
            key = missing[0]
            raise SnapshotGap(f'PC 同帧数据不完整（{raw.get(f"{key}_reason", key)}）')
        self._observe_stage_plan(raw)
        battle = lifecycle['battle']
        if self._enemy_battle != battle:
            self._reset_enemy_observation()
            self._enemy_battle = battle
        if 'enemies_status' in raw:
            observed = time.monotonic()
            self._enemy_snapshot = (observed, raw['frame'], raw['game_time'], raw)
            self._next_enemy = max(self._next_enemy, observed + ENEMY_SAMPLE_INTERVAL)
        return report, missing

    def discard_guarded_pair(self, lifecycle):
        """Consume an already-read report and its optional sampling deadlines."""
        self._take_guarded_report(lifecycle)
        self._optional_attempt = None

    def read_guarded_pair(self, lifecycle):
        report, missing = self._take_guarded_report(lifecycle)
        raw = report['sample']
        rows = [] if 'actor_rows' in missing else raw['actor_rows']
        # BattlePlayerData is a legacy witness, not the AutoChess account table.
        # A candidate still needs the existing independent event binding before
        # the adapter can accept it; an empty roster never certifies ownership.
        roster = RosterSnapshot(raw['frame']) if missing else _roster(raw)
        sample = dict(session=':'.join(map(str, (*self.process.process_instance, *lifecycle['battle']))),
                      frame=raw['frame'], game_time=raw['game_time'], battle_identity=lifecycle['battle'],
                      state=raw['battle_state'], speed=raw.get('speed_level'), paused=raw.get('paused'),
                      presence_duration_supported=_duration_membership_verified(raw, roster),
                      rows=rows, global_total=raw['total_damage'], global_heal=raw['total_heal'],
                      sum_damage=sum(row['damage'] for row in rows),
                      damage_basis='client character counters; includes overkill; excludes healing',
                      read_ms=report.get('acquisition', {}).get('duration_ms'),
                      observed_at=time.time(), captured_monotonic=time.monotonic())
        if 'native_window_guard' in raw:
            sample['native_window_guard'] = deepcopy(raw['native_window_guard'])
        if missing:
            sample['native_counter_scope'] = 'events_only'
            if raw.get('presence_status') in ('available', 'unavailable'):
                presence = raw.get('presence') or {}
                units = presence.get('entities')
                point = None
                if (raw.get('presence_status') == 'available'
                        and presence.get('scope') == 'unit_manager_characters_membership'
                        and isinstance(units, list)):
                    point = [dict(cid=u['id'], data_uid=u['data_uid'], instance_uid=u['instance_uid'],
                                  player_side=u['player_side']) for u in units if u['inited'] and u['borned']
                             and not u['is_disappeared'] and not u['is_token']]
                sample['scoped_presence'] = dict(frame=raw['frame'], game_time=raw['game_time'], units=point)
                if 'scoped_presence_seq' in raw:
                    sample['scoped_presence']['sample_seq'] = raw['scoped_presence_seq']
            sample['native_snapshot_witnesses'] = {
                key: dict(status=raw.get(f'{key}_status'), reason=raw.get(f'{key}_reason'))
                for key in ('actor_rows', 'roster')}
        if self.collect_actions and 'actions_status' in raw:
            sample['native_action_journal'] = dict(status=raw['actions_status'],
                                                   reason=raw.get('actions_reason'),
                                                   snapshot=raw.get('actions'))
        self._enemy_snapshot_pair = sample if 'enemies_status' in raw else None
        self._optional_attempt = None
        return sample, roster

    @staticmethod
    def _event_scope_key(identity):
        if (isinstance(identity, dict) and set(identity) == {'scope_key', 'phase', 'round'}
                and isinstance(identity['scope_key'], str) and identity['scope_key']
                and type(identity['phase']) is int and type(identity['round']) is int
                and identity['round'] >= 0):
            return identity['scope_key'], identity['phase'], identity['round']
        return ()

    def bind_enemy_scope(self, sample):
        """Bind only this pair's native observation after both host marks passed."""
        paired, self._enemy_snapshot_pair = self._enemy_snapshot_pair, None
        if paired is sample and native_autochess_context_bound(sample):
            self._enemy_scoped_snapshot = (
                self._event_scope_key(sample['autochess_context']['identity']), self._enemy_snapshot)

    def read_enemies(self, *, game_time, frame=None, our_damage=None, event_scope=None, **events):
        saved = self._enemy_snapshot
        if event_scope is not None:
            key = self._event_scope_key(event_scope)
            if key != self._enemy_view_scope:
                self._enemy_observations.reset()
                self._enemy_events.reset()
                self._enemy_view_scope = key
            if not key:
                return self._with_stage_plan(native_enemy_view(
                    {'enemies_reason': 'native_enemy_scope_unverified'},
                    frame=frame, game_time=game_time, catalog={}), frame)
            committed = self._enemy_scoped_snapshot
            saved = committed[1] if committed is not None and committed[0] == key else None
        if saved is None:
            raw = ({'enemies_reason': 'native_enemy_scope_unverified'} if event_scope is not None else {})
            snapshot = native_enemy_view(raw, frame=None, game_time=None, catalog={})
            projected = self._enemy_events.sample_native_snapshot(
                None, frame=frame, game_time=game_time, **events)
            return self._with_stage_plan(projected if projected is not None else snapshot, frame)
        observed, enemy_frame, enemy_time, raw = saved
        if frame is None or game_time is None or frame < enemy_frame or game_time < enemy_time:
            self._enemy_observations.note_gap()
            return self._with_stage_plan(native_enemy_view({'enemies_reason': 'enemy_sample_stale'},
                                         frame=enemy_frame, game_time=enemy_time, catalog={}), frame)
        if time.monotonic() - observed > ENEMY_MAX_AGE:
            self._enemy_observations.note_gap()
            snapshot = native_enemy_view({'enemies_reason': 'enemy_sample_stale'},
                                         frame=enemy_frame, game_time=enemy_time, catalog={})
            projected = self._enemy_events.sample_native_snapshot(
                None, frame=frame, game_time=game_time, **events)
            return self._with_stage_plan(projected if projected is not None else snapshot, frame)
        if self._enemy_catalog is None and raw.get('enemies_status') == 'available':
            self._enemy_catalog = _load_enemy_db() or {}
        snapshot = self._enemy_observations.observe(
            raw, frame=enemy_frame, game_time=enemy_time, catalog=self._enemy_catalog or {})
        projected = self._enemy_events.sample_native_snapshot(
            snapshot, frame=frame, game_time=game_time, **events)
        return self._with_stage_plan(projected if projected is not None else snapshot, frame)

    def close(self):
        self._pending = None
        self._optional_attempt = self._optional_recovery = None
        self._next_action_journal = float('-inf')
        self._reset_stage_plan()
        self._reset_enemy_observation()
        if self.process is not None:
            self.process.close()
            self.process = None
