"""Ordered, process-local battle observations and exactly-once archive handoff.

The feed has one acquisition owner. Consumers may queue observations, but must
keep their generation and sequence. Addresses and frames are not battle IDs.
"""
from __future__ import annotations

from metrics import timed
from collections import deque
from contextlib import contextmanager, nullcontext
from copy import copy, deepcopy
from dataclasses import dataclass, replace
import math
import re
import hashlib
import struct
import time
import uuid

from autochess_context import (NATIVE_AUTOCHESS_CHARACTER_COUNTERS, native_autochess_scope_id,
                               native_autochess_event_identity)
from boss_catalog import capture_rank_catalog, valid_rank_catalog
from snapshot_adapter import BattleStatisticsAdapter, FrameMismatch, PairMismatch, AdapterError, MappingUnavailable
from terminal_counters import terminal_counter_resolution
from collector import (BattleBindingChanged, BattleChanged, ProcessChanged, SampleUnavailable,
                       SnapshotGap, UnsupportedVersion, read_counter_roster)
from event_capture import (LiveEventCapture, CaptureRetry, read_event_batch,
                           acknowledge_event_batch, read_terminal_mark, source_attribution_batch,
                           read_pending_scope_prefix, read_partial_scope_prefix, confirm_sampling_mark)
from event_probe import ObserverReadRetry
from event_probe import (CallbackBusyMark, PublicationPending, MuMuAutoChessProbeContract, NativePcProbeContract,
                         MUMU_CONTRACT, MUMU_C8_CONTRACT,
                         android_autochess_event_window, android_autochess_mark_context,
                         atomic_hp_declared, atomic_hp_settlement_capability,
                         annotate_barrier_busy, annotate_pending_handoff_failure, stream_gap_failure_context,
                         autochess_event_mark_context, verified_autochess_event_window,
                         autochess_root_failure, autochess_scope_detail,
                         bind_native_autochess_pair, contract_for, native_autochess_context_bound,
                         native_identity_sampling_mark, TerminalReadRetry,
                         verified_autochess_round_start, autochess_round_start_origin,
                         verified_partial_scope_prefix, retained_successor_head, NativePcBinding,
                         pending_scope_anchor, verified_pending_scope_start,
                         pending_scope_successor, verified_pending_scope_successor,
                         _verified_pending_scope_anchor,
                         settlement_source_quality_clear, settlement_failure_samples,
                         probe_cursor_lifetime, check_cursor_lifetime, terminal_tail_ingest_mark,
                         fresh_terminal_counter_tail)
from event_stream import StreamGap, BarrierBusy, baseline_barrier
from panel_model import team_status
from roster import RosterSnapshot, RosterUnavailable
from tools.stage_global_state.memory import ReadFailure


NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED = 'native_pc_autochess_scope_unverified'
ANDROID_PRESENCE_INTERVAL = 1.
ANDROID_PRESENCE_UNIT_LIMIT = 128
_PAIR_REJECTIONS = (SampleUnavailable, RosterUnavailable, FrameMismatch, ReadFailure)


@dataclass(frozen=True)
class _RejectedPendingPrefix:
    """Host rejection certificate, never source acceptance or another ledger."""
    observer: object
    cursor_lifetime: object
    generation: int
    anchor_sequence: int
    through: int | None
    departure: tuple | None = None

    def __deepcopy__(self, memo):
        # Terminal reducer copies must retain the actual source identity, not
        # clone its transport/locks or mint a different cursor capability.
        return self


def _native_pc_autochess(metadata, stage):
    return (metadata.get('platform') == 'native_pc' and isinstance(stage, str)
            and 'AUTOCHESS' in stage.upper())


def _native_pc_autochess_scope_unavailable(metadata, stage, sample, observer):
    # Complete paired snapshots with an observer still use the established
    # event admission rules. Incomplete native pairs need independent scope
    # evidence before the event path can advance its watermark.
    return (_native_pc_autochess(metadata, stage)
            and (observer is None or 'native_snapshot_witnesses' in sample)
            and not native_autochess_context_bound(sample))


def _use_autochess_character_counters(sample, observer, previous_scope):
    witnesses = sample.get('native_snapshot_witnesses') or {}
    actor_rows = witnesses.get('actor_rows')
    roster = witnesses.get('roster') or {}
    # The event-only optimization skips the roster by design while the
    # observer is starting. A missing observer here is not read-only mode.
    if (observer is not None or previous_scope is not None
            or roster.get('reason') == 'native_event_identity'
            or (actor_rows is not None and actor_rows.get('status') != 'available')):
        return False
    sample['native_counter_scope'] = NATIVE_AUTOCHESS_CHARACTER_COUNTERS
    sample['presence_duration_supported'] = False
    return True


@dataclass(frozen=True)
class NativeAutoChessScene:
    match: tuple
    scope: str
    phase: int
    round: int
    collection_mode: str | None = None


def autochess_scene(sample):
    """Return display identity from a guarded pair, without requiring a drain."""
    if not native_autochess_context_bound(sample):
        return None
    context, metadata = sample['autochess_context'], sample['battle_metadata']
    identity = context['identity']
    roots, separator, _ = identity['scope_key'].rpartition(':autochess:')
    session = sample.get('native_session', sample.get('session'))
    if not (roots and separator and isinstance(session, str)):
        return None
    if metadata.get('platform') == 'android':
        parts = session.split(':')
        if len(parts) != 6 or not parts[0] or not all(p.isascii() and p.isdecimal() for p in parts[1:]):
            return None
        process = parts[:3]
    else:
        parts = session.split(':', 2)
        if len(parts) != 3 or not all(p.isascii() and p.isdecimal() for p in parts[:2]):
            return None
        process = parts[:2]
    match_key = context.get('match_key', roots)
    if not match_key:
        return None
    accounts = tuple(sorted((player['index'], player['uid']) for player in context['players']))
    # The verified game manager and data center survive small-round controller
    # changes. Older PC records remain tied to their guarded battle roots.
    match = (*process, metadata.get('source_build'), metadata['stage_id'], match_key, accounts,
             context.get('self_player_uid'))
    return NativeAutoChessScene(match, native_autochess_scope_id(identity, accounts),
                                context['phase'], context['round'], context.get('collection_mode'))


native_autochess_scene = autochess_scene  # Existing offline fixture entry point.


def _autochess_successor_ends_round(previous, successor):
    if (previous is None or successor is None or previous.match != successor.match
            or previous.scope == successor.scope
            or previous.phase not in (4, 5, 6)
            or previous.collection_mode not in ('local', 'all')
            or successor.collection_mode not in ('local', 'all')):
        return False
    # Defense can hand off to assistance before the shared round clock resets.
    # A boss can also return to same-round BOSS_PREPARE_WAITING (101).
    # This only identifies a candidate scope boundary; the consumer still
    # requires the unchanged observer sequence/epoch and all native fences.
    return (successor.phase == 7 and previous.round == successor.round
            or previous.phase == 4 and successor.phase == 5 and previous.round == successor.round
            or previous.phase == 6 and successor.phase == 101 and previous.round == successor.round
            or successor.phase in (3, previous.phase) and successor.round == previous.round + 1)


def _native_pc_guarded_clock_reset(previous, successor):
    """Recognize the collector's serial change using both independent reads.

    PC sessions include the sampler serial, which increments on clock reset.
    Equal Unity roots alone are insufficient: verify the exact two guarded
    serials, process birth, stage/build and their canonical session digests.
    This identifies a candidate only; source epoch/sequence fences still own
    whether that candidate can finish any event prefix.
    """
    try:
        scenes = [autochess_scene(sample) for sample in (previous, successor)]
        if (None in scenes or scenes[0].match != scenes[1].match
                or scenes[0].phase not in (4, 5, 6) or scenes[1].phase != scenes[0].phase
                or scenes[1].round not in (scenes[0].round, scenes[0].round + 1)
                or scenes[0].scope == scenes[1].scope
                or scenes[0].collection_mode != scenes[1].collection_mode
                or successor['frame'] >= previous['frame']
                or successor['game_time'] >= previous['game_time']):
            return False
        guards = []
        roots = ('controller', 'native', 'logger', 'stats', 'level')
        for sample in (previous, successor):
            meta, guard = sample['battle_metadata'], sample['native_window_guard']
            if (type(sample.get('state')) is not int or sample['state'] != 2
                    or meta['platform'] != 'native_pc' or guard.get('version') != 1
                    or type(guard['version']) is not int or guard.get('source') != 'native_pc_guarded_read'
                    or guard['source_build'] != meta['source_build']
                    or not isinstance(meta['source_build'], str) or not meta['source_build']
                    or type(guard['battle_serial']) is not int or guard['battle_serial'] < 1
                    or guard['process_instance_before'] != guard['process_instance_after']
                    or type(guard['process_instance_before']) not in (list, tuple)
                    or len(guard['process_instance_before']) != 2
                    or any(type(word) is not int or word <= 0 for word in guard['process_instance_before'])
                    or guard['before'] != guard['after']):
                return False
            point = guard['after']
            identity, frame, fixed = point['native_identity'], point['frame'], point['native_fixed_time']
            anchor = sample.get('autochess_snapshot_anchor', sample)
            if (type(identity) is not dict or set(identity) != set(roots)
                    or any(not isinstance(identity[key], str)
                           or re.fullmatch(r'0x[0-9a-fA-F]{1,16}', identity[key]) is None
                           or not 0x10000 <= int(identity[key], 16) <= 0x7fffffffffff
                           or int(identity[key], 16) % 8 for key in roots)
                    or type(frame) is not int or not 0 <= frame <= sample['frame']
                    or not isinstance(fixed, str) or not re.fullmatch(r'[0-9]{1,19}', fixed)
                    or int(fixed) > 0x7fffffffffffffff
                    or int(fixed) / (1 << 32) > sample['game_time']
                    or anchor['frame'] != frame or type(anchor['frame']) is not int
                    or type(anchor['game_time']) not in (int, float)
                    or anchor['game_time'] != int(fixed) / (1 << 32)
                    or point['stage_id'] != meta['stage_id']):
                return False
            digest = hashlib.sha256(struct.pack('<6Q', *[int(identity[key], 16) for key in roots],
                                                guard['battle_serial'])).hexdigest()
            expected_session = ':'.join(map(str, (*guard['process_instance_before'], digest)))
            if (sample.get('native_session', sample['session']) != expected_session
                    or tuple(sample['battle_identity']) != (digest,)):
                return False
            guards.append(guard)
        old, new = guards
        return (new['battle_serial'] == old['battle_serial'] + 1
                and new['process_instance_before'] == old['process_instance_before']
                and new['source_build'] == old['source_build']
                and new['after']['native_identity'] == old['after']['native_identity']
                and new['after']['frame'] < old['after']['frame']
                and int(new['after']['native_fixed_time']) < int(old['after']['native_fixed_time']))
    except (KeyError, ValueError, TypeError, AttributeError, struct.error):
        return False



def _verified_pending_empty_handoff(anchor, latest, successor):
    """Distinguish a real empty serial reset from a legal late zero-output exit."""
    def rejected(message, condition, fence='none'):
        return annotate_pending_handoff_failure(StreamGap(message), condition, fence, anchor, latest, successor)
    origin, _, _ = _verified_pending_scope_anchor(anchor)
    previous, _, _ = _verified_pending_scope_anchor(latest, allow_epoch_advance=True)
    evidence = {key: latest[key] for key in ('before', 'after', 'sequence', 'drain')}
    evidence['pending_scope_start'] = dict(version=1, anchor=anchor, pages=[])
    verified_pending_scope_start(previous, evidence, previous_sequence=anchor['sequence'])
    current, _ = verified_pending_scope_successor(successor)
    old_scene, new_scene = autochess_scene(previous), autochess_scene(current)
    condition = ('old_scene_missing' if old_scene is None else 'new_scene_missing' if new_scene is None
        else 'match_changed' if old_scene.match != new_scene.match
        else 'collection_changed' if old_scene.collection_mode != new_scene.collection_mode
        else 'scope_unchanged' if old_scene.scope == new_scene.scope else None)
    if condition:
        raise rejected('pending empty scope handoff changed its process/match/accounts', condition)
    mark, before, after = latest['after'], successor['before'], successor['after']
    for name, fence in (('latest_after', mark), ('successor_before', before), ('successor_after', after)):
        # Same short-circuit order as the original rejection; the finite label
        # replaces the boolean, so no validation is repeated for diagnostics.
        condition = ('sequence_type' if type(fence.get('sequence')) is not int
            else 'sequence_changed' if fence['sequence'] != anchor['sequence']
            else 'epoch_type' if type(fence.get('epoch')) is not int
            else 'epoch_changed' if fence['epoch'] != mark['epoch']
            else 'active_type' if type(fence.get('active')) is not int
            else 'active_nonzero' if fence['active'] != 0
            else 'active_hooks' if fence.get('active_hooks') != []
            else 'stopped' if fence.get('stopped') is not False
            else 'error' if fence.get('error') is not None
            else 'retry' if fence.get('retry', False) is not False
            else 'terminal' if fence.get('terminal_boundary') is not None
            else 'native_state_type' if type(fence.get('native_battle_state')) is not int
            else 'native_state' if fence['native_battle_state'] != 2
            else 'quiet_boundary' if 'native_quiet_boundary_version' in fence
            else 'deferred_callbacks' if 'native_deferred_callbacks' in fence else None)
        if condition:
            raise rejected('pending empty scope handoff has an unread tail or nonquiet source', condition, name)
    condition = ('frame_changed' if before['frame'] != after['frame']
        else 'game_time_changed' if before['game_time'] != after['game_time']
        else 'native_generation_type' if type(mark.get('native_generation')) is not int else None)
    if condition:
        raise rejected('pending empty scope handoff crossed a source clock', condition,
                       'latest_after' if condition == 'native_generation_type' else 'successor_after')
    reset = _native_pc_guarded_clock_reset(previous, current)
    if reset:
        condition = 'reset_anchor_epoch' if anchor['after']['epoch'] != mark['epoch'] else None
        name = 'anchor_after'
        if condition is None:
            for name, fence in (('successor_before', before), ('successor_after', after)):
                condition = ('reset_generation_type' if type(fence.get('native_generation')) is not int
                    else 'reset_generation_changed' if fence['native_generation'] != mark['native_generation'] + 1
                    else 'reset_identity_changed' if fence.get('native_identity') != mark.get('native_identity')
                    else 'reset_pid_changed' if fence.get('native_process_pid') != mark.get('native_process_pid') else None)
                if condition:
                    break
        if condition:
            raise rejected('pending empty reset lacks a strict source-generation fence', condition, name)
        # No callback was entered during the entire witnessed pre-start fragment.
        # Retained uncertainty must not be silently discarded with that fragment.
        for name, fence in (('anchor_after', anchor['after']), ('latest_after', mark), ('successor_before', before), ('successor_after', after)):
            condition = ('enemy_damage_unknown' if fence.get('enemy_damage_unknown') is not False
                else 'damage_unknown' if fence.get('damage_unknown') is not False
                else 'unlocalized_unknown' if fence.get('damage_settlement_unlocalized_unknown') is not False
                else 'source_issues' if fence.get('damage_settlement_source_issues') != [] else None)
            if condition:
                raise rejected('pending empty reset contains unresolved source evidence', condition, name)
        return 'reset'
    condition = ('successor_round' if not _autochess_successor_ends_round(old_scene, new_scene)
        else 'session_changed' if current['native_session'] != previous['native_session']
        else 'battle_identity_changed' if tuple(current['battle_identity']) != tuple(previous['battle_identity'])
        else 'frame_not_advanced' if current['frame'] <= previous['frame']
        else 'time_not_advanced' if current['game_time'] <= previous['game_time'] else None)
    if condition:
        raise rejected('pending zero-output scope exit is not an independently proved successor', condition)
    for name, fence in (('successor_before', before), ('successor_after', after)):
        condition = ('source_generation_changed' if fence.get('native_generation') != mark.get('native_generation')
            else 'source_identity_changed' if fence.get('native_identity') != mark.get('native_identity')
            else 'settlement_scope_type' if type(fence.get('damage_settlement_scope')) is not int
            else 'settlement_scope_changed' if fence['damage_settlement_scope'] != mark.get('damage_settlement_scope')
            else 'boundary_quality' if not _same_autochess_boundary_quality(previous, mark, fence) else None)
        if condition:
            raise rejected('pending zero-output scope exit changed raw source quality/roots', condition, name)
    return 'scope_end'


def _same_autochess_boundary_quality(sample, reference, fence):
    if atomic_hp_declared(reference, fence):
        capability = atomic_hp_settlement_capability(reference)
        if capability is None or capability != atomic_hp_settlement_capability(fence):
            return False
    if settlement_failure_samples(fence) != settlement_failure_samples(reference):
        return False
    for key in ('quality_contract_version', 'damage_settlement_quality_version',
                'damage_settlement_source_quality_version'):
        if type(fence.get(key)) is not int or fence[key] != 1:
            return False
    for key in ('enemy_damage_ready', 'enemy_damage_unknown', 'damage_settlement_unlocalized_unknown',
                'shield_unknown', 'damage_unknown', 'engagement_unknown', 'skill_unknown',
                'mitigation_ready', 'mitigation_unknown'):
        if type(fence.get(key)) is not bool or fence[key] != reference[key]:
            return False
    for key in ('unknown_sources', 'engagement_unknown_sources'):
        names = fence.get(key)
        if (type(names) is not list or names != reference[key]
                or any(not isinstance(name, str) or not name for name in names)):
            return False
    issues, first = fence['damage_settlement_source_issues'], fence['damage_settlement_first_issue']
    if (type(issues) is not list or issues != reference['damage_settlement_source_issues']
            or first != reference['damage_settlement_first_issue']):
        return False
    if not fence['enemy_damage_unknown']:
        return first is None and settlement_source_quality_clear(fence)
    # The first-issue summary has no scope stamp; its clock can precede a
    # logical-round reset. Its sequence remains bound to this observer prefix.
    if (not isinstance(first, dict) or type(first.get('frame')) is not int
            or first['frame'] < 0
            or type(first.get('game_time')) not in (int, float)
            or not math.isfinite(first['game_time']) or first['game_time'] < 0
            or type(first.get('sequence')) is not int or not 0 <= first['sequence'] <= reference['sequence']
            or not isinstance(first.get('reason'), str) or not first['reason']):
        return False
    if not issues:
        return fence['damage_settlement_unlocalized_unknown']
    # These are retained numeric certificates, not a transport cursor. The
    # producer may retain a prior combat phase's issues on the same controller.
    # Require unchanged, well-formed evidence without reassigning those issues
    # to this scope (or making their numeric metrics complete).
    if len(issues) > 128:
        return False
    fields = {'source', 'source_character_uid', 'frame', 'game_time', 'native_autochess_scope'}
    current = sample['autochess_context']['identity']
    current_scope = tuple(current[key] for key in ('scope_key', 'phase', 'round'))
    for issue in issues:
        if not isinstance(issue, dict) or issue.keys() != fields:
            return False
        cid, uid, frame, when = (issue[key] for key in ('source', 'source_character_uid', 'frame', 'game_time'))
        if (not isinstance(cid, str) or len(cid) > 128
                or not re.fullmatch(r'(?:char|token)_[A-Za-z0-9_#.-]+', cid)
                or type(uid) is not int or not 0 < uid <= 0xffffffff
                or type(frame) is not int or frame < 0
                or type(when) not in (int, float) or not math.isfinite(when)
                or when < 0):
            return False
        scope = native_autochess_event_identity(issue)
        if (scope is None or scope[1] not in (4, 5, 6) or scope[2] < 0
                or issue['native_autochess_scope'].get('collection_mode') not in ('all', 'local')):
            return False
        if (scope == current_scope and
                (frame > sample['frame'] or when > sample['game_time']
                 or frame == sample['frame'] and when != sample['game_time'])):
            return False
    return True


@dataclass(frozen=True)
class BattleObservation:
    feed: str
    sequence: int
    generation: int
    kind: str
    sample: dict | None = None
    roster: object | None = None
    reason: str = ''
    events: dict | None = None
    lifecycle: dict | None = None
    round_reset: dict | None = None
    read_error: dict | None = None
    autochess_successor: dict | None = None


class MappingRetry(CaptureRetry):
    """A guarded frame without reliable owner evidence."""

    def __init__(self, reason, observation):
        super().__init__(reason)
        self.observation = observation


def _terminal_boundary(observer, capture=None, *, deadline=None):
    if observer is None:
        return {'terminal_diagnostic': {'status': 'missing', 'reason': 'no_observer'}}
    try:
        read_tail = getattr(observer, 'read_terminal_tail', None)
        open_capture = (capture is not None and not capture.closed and capture.adapter.event_stream is not None
                        and not capture.adapter.event_stream.closed)
        pending = open_capture and getattr(capture, 'terminal_pending', False)
        def tail():
            result = read_tail(capture.adapter.event_stream.sequence, deadline=deadline)
            contract = capture.contract
            result['probe_contract'] = contract.describe()
            result['drain']['probe_contract'] = contract.describe()
            return result
        if pending:
            if not callable(read_tail):
                raise StreamGap('pending terminal source cannot read its final prefix')
            return tail()
        try:
            # A same-clock independent fence keeps its original meaning even
            # when this observer also supports reading a later event tail.
            mark = read_terminal_mark(observer)
        except Exception:
            ordinary = (open_capture and callable(read_tail)
                and getattr(capture, '_atomic_hp_capability', None) in (4, 5, 6, 7, 8)
                and not capture.adapter._events_only and not capture.adapter._character_counters
                and (capture.contract is MUMU_C8_CONTRACT or
                     ((capture.last_sample or {}).get('battle_metadata') or {}).get('platform') == 'native_pc')
                and 'AUTOCHESS' not in str(((capture.last_sample or {}).get('battle_metadata') or {}).get('stage_id','')).upper())
            if not ordinary:
                raise
            # The strict tail reader must establish its own final packet and
            # complete prefix. A failure here never falls back to a plain mark.
            return tail()
    except Exception as error:
        # Departure remains certain. Record why its optional raw proof failed,
        # without converting a retry, transport fault, or unknown scope to success.
        retry = isinstance(error, TerminalReadRetry) if getattr(capture, 'terminal_pending', False) else isinstance(error, ObserverReadRetry)
        evidence = {'terminal_diagnostic': {'status': 'retry' if retry else 'rejected',
                                         'error_type': type(error).__name__,
                                         'reason': str(error).partition('\n')[0][:240]}}
        raw = getattr(observer, 'last_terminal_response', None)
        if isinstance(raw, dict):
            evidence['terminal_raw_mark'] = deepcopy(raw)
            if isinstance(raw.get('terminal_boundary'), dict):
                evidence['terminal_raw_candidate'] = deepcopy(raw['terminal_boundary'])
        batch = getattr(observer, 'last_terminal_batch', None)
        if isinstance(batch, dict):
            evidence['terminal_raw_drain'] = deepcopy(batch)
        return evidence
    if not isinstance(mark, dict) or mark.get('error') or mark.get('stopped'):
        return {'terminal_diagnostic': {'status': 'rejected', 'reason': 'source_unavailable'}}
    boundary = mark.get('terminal_boundary')
    if not isinstance(boundary, dict):
        return {'terminal_diagnostic': {'status': 'missing', 'reason': 'no_raw_terminal_boundary'},
                'terminal_raw_mark': deepcopy(getattr(observer, 'last_terminal_response', None) or mark)}
    diagnostic = mark.get('terminal_binding')
    return {'terminal_boundary': boundary,
            'terminal_raw_mark': deepcopy(getattr(observer, 'last_terminal_response', None) or mark),
            'terminal_diagnostic': diagnostic if isinstance(diagnostic, dict)
                                   else {'status': 'candidate', 'reason': 'raw_boundary_received'}}


def _observer_mark(observer, *, retry_busy=False, with_presence=False, opening=None):
    read = ((observer.mark_with_presence if with_presence else observer.mark) if opening is None
            else lambda: confirm_sampling_mark(observer, opening, with_presence=with_presence))
    try:
        mark = read()
    except CallbackBusyMark:
        if not retry_busy:
            raise
        # Yield the host thread before retrying this same mark. A second busy
        # result leaves the cursor untouched and returns to normal polling.
        time.sleep(.008)
        mark = read()
    if not isinstance(mark, dict):
        raise StreamGap('invalid observer mark')
    if mark.get('error'):
        raise StreamGap(f"observer callback error: {mark['error']}")
    if mark.get('stopped'):
        raise StreamGap('observer stopped')
    if mark.get('retry'):
        raise CaptureRetry(autochess_root_failure(mark) or 'observer clock advanced')
    return mark


def _android_scoped_presence(sample, closing_mark, sample_seq):
    """Admit optional units only at the trusted closing mark's own clock."""
    point = dict(version=1, binding='event_mark', sample_seq=sample_seq, frame=sample['frame'],
                 game_time=sample['game_time'], units=None)
    context = sample['autochess_context']
    identity = context['identity']
    wire = closing_mark.get('native_autochess_presence')
    expected = dict(version=1, frame=point['frame'], game_time=point['game_time'],
        native_fixed_time=closing_mark.get('native_fixed_time'), scope_key=identity['scope_key'],
        phase=identity['phase'], round=identity['round'], collection_mode=context.get('collection_mode'))
    if (not isinstance(wire, dict) or set(wire) != {*expected, 'status', 'units'}
            or wire.get('status') != 'available' or expected['collection_mode'] not in ('local', 'all')
            or type(closing_mark.get('native_battle_state')) is not int or closing_mark['native_battle_state'] != 2
            or any(wire[key] != value or type(wire[key]) is not type(value)
                   for key, value in expected.items())
            or not isinstance(wire['units'], list) or len(wire['units']) > ANDROID_PRESENCE_UNIT_LIMIT):
        return point
    members = {member['data_uid']: member for member in context['memberships'] if not member['is_token']}
    instances, units = set(), []
    for unit in wire['units']:
        if (not isinstance(unit, dict) or set(unit) != {'cid', 'data_uid', 'instance_uid', 'player_side'}
                or not isinstance(unit['cid'], str) or not unit['cid']
                or any(type(unit[key]) is not int or not 0 < unit[key] <= 0xffffffff
                       for key in ('data_uid', 'instance_uid'))
                or type(unit['player_side']) is not int or not 0 <= unit['player_side'] <= 4
                or unit['instance_uid'] in instances):
            return point
        instances.add(unit['instance_uid'])
        member = members.get(unit['data_uid'])
        if (member is not None and member['cid'] == unit['cid'] and member['player_side'] == unit['player_side']
                and (context.get('collection_mode') != 'local' or member['player_uid'] == context['self_player_uid'])):
            units.append(dict(unit))
    point['units'] = units
    return point


_ORDINARY_EVENT_WINDOW_VERSION = 1
_ORDINARY_EVENT_WINDOW_LIMIT = 1024


def _ordinary_event_window_scope(sample, contract):
    if contract not in (MUMU_CONTRACT, MUMU_C8_CONTRACT) or not isinstance(sample, dict):
        return False
    metadata = sample.get('battle_metadata') or {}
    if not isinstance(metadata, dict) or metadata.get('platform') != 'android':
        return False
    stage = metadata.get('stage_id')
    if not isinstance(stage, str) or not stage or 'AUTOCHESS' in stage.upper():
        return False
    if sample.get('state') != 2 or sample.get('native_counter_scope') == 'events_only':
        return False
    if 'autochess_snapshot_anchor' in sample:
        return False
    frame, guard = sample.get('frame'), sample.get('guard')
    return bool(type(frame) is int and frame >= 0 and isinstance(guard, dict)
                and guard.get('complete') is True and type(guard.get('start')) is int
                and guard.get('start') == frame and guard.get('end') == frame)


def _ordinary_event_mark_valid(mark, sample, contract):
    if (not isinstance(mark, dict) or mark.get('error') or mark.get('stopped')
            or mark.get('retry') is True):
        raise StreamGap('ordinary event window mark is unavailable')
    frame, when = mark.get('frame'), mark.get('game_time')
    if (type(frame) is not int or isinstance(frame, bool) or frame < 0
            or type(when) not in (int, float) or isinstance(when, bool)
            or not math.isfinite(when) or when < 0):
        raise StreamGap('ordinary event window mark clock is invalid')
    projected = dict(sample, frame=frame, game_time=when)
    baseline_barrier(mark, projected, mark, contract=contract)


def _ordinary_event_window_bounds_ok(before, sample, after):
    scope = before.get('damage_settlement_scope')
    return bool(
        type(before.get('sequence')) is int and before['sequence'] >= 0
        and type(after.get('sequence')) is int and after['sequence'] >= 0
        and type(before.get('epoch')) is int and before['epoch'] >= 0
        and type(after.get('epoch')) is int and after['epoch'] >= 0
        and before['sequence'] <= after['sequence']
        and before['frame'] <= sample['frame'] <= after['frame']
        and before['game_time'] <= sample['game_time'] <= after['game_time']
        and type(scope) is int and not isinstance(scope, bool) and scope >= 0
        and type(after.get('damage_settlement_scope')) is int
        and not isinstance(after.get('damage_settlement_scope'), bool)
        and after['damage_settlement_scope'] == scope
        and before['epoch'] <= after['epoch']
        and (after['sequence'] == before['sequence'] or after['epoch'] > before['epoch']))


def _ordinary_event_window_ready(before, sample, after, contract):
    if not _ordinary_event_window_scope(sample, contract):
        return False
    try:
        _ordinary_event_mark_valid(before, sample, contract)
        if after is None:
            return before['frame'] <= sample['frame'] and before['game_time'] <= sample['game_time']
        _ordinary_event_mark_valid(after, sample, contract)
    except (BarrierBusy, StreamGap):
        return False
    if contract is MUMU_C8_CONTRACT:
        contract.validate_binding(sample, before, after)
    return _ordinary_event_window_bounds_ok(before, sample, after)


def _read_ordinary_event_window(observer, before, sample, after):
    count = after['sequence'] - before['sequence']
    if count > _ORDINARY_EVENT_WINDOW_LIMIT:
        error = BarrierBusy('ordinary event window exceeds its bounded prefix')
        annotate_barrier_busy(error, 'ordinary_event_window', sample=sample, before=before, after=after)
        raise error
    reader = getattr(observer, 'read_event_window', None)
    try:
        batch = (reader(before['sequence'], after['sequence']) if callable(reader)
                 else observer.read_through(after['sequence']))
    except ObserverReadRetry as exc:
        raise CaptureRetry(str(exc)) from exc
    if not isinstance(batch, dict):
        raise StreamGap('invalid ordinary event window reply')
    if batch.get('error'):
        raise StreamGap(f"observer callback error: {batch['error']}")
    if batch.get('stopped'):
        raise StreamGap('observer stopped')
    if batch.get('retry') is True:
        error = BarrierBusy('ordinary event window read requires retry')
        annotate_barrier_busy(error, 'ordinary_event_window', sample=sample, before=before, after=after)
        raise error
    events = batch.get('events')
    if not isinstance(events, list):
        raise StreamGap('ordinary event window records are missing')
    chosen = {}
    for event in events:
        if not isinstance(event, dict) or type(event.get('sequence')) is not int:
            raise StreamGap('ordinary event window record is invalid')
        sequence = event['sequence']
        if before['sequence'] < sequence <= after['sequence']:
            if sequence in chosen:
                raise StreamGap('ordinary event window has a duplicate sequence')
            chosen[sequence] = event
    if len(chosen) != count:
        raise StreamGap('ordinary event window range is incomplete')
    snapshot_frame = sample['frame']
    baseline, deferred, proof = before['sequence'], False, []
    for sequence in range(before['sequence'] + 1, after['sequence'] + 1):
        event = chosen[sequence]
        frame, when = event.get('frame'), event.get('game_time')
        if (type(frame) is not int or isinstance(frame, bool) or frame < 0
                or type(when) not in (int, float) or isinstance(when, bool)
                or not math.isfinite(when) or when < 0):
            raise StreamGap('ordinary event window record has an invalid clock')
        if not (before['frame'] <= frame <= after['frame']
                and before['game_time'] <= when <= after['game_time']):
            raise StreamGap('ordinary event window record is outside its marks')
        if frame == snapshot_frame:
            error = BarrierBusy('event callback occurred in the snapshot frame')
            annotate_barrier_busy(error, 'ordinary_event_window', sample=sample,
                                  before=before, after=after)
            raise error
        if frame < snapshot_frame:
            if deferred:
                raise StreamGap('ordinary event window record order regressed')
            baseline = sequence
        else:
            deferred = True
        proof.append([sequence, frame, when])
    return baseline, dict(version=_ORDINARY_EVENT_WINDOW_VERSION, events=proof)


def _verify_ordinary_event_window(before, sample, after, proof, *, minimum_sequence=0, contract=MUMU_CONTRACT):
    if (not isinstance(proof, dict) or set(proof) != {'version', 'events'}
            or type(proof.get('version')) is not int or proof['version'] != _ORDINARY_EVENT_WINDOW_VERSION
            or not isinstance(proof.get('events'), list)):
        raise StreamGap('ordinary event window proof is invalid')
    if (type(minimum_sequence) is not int or isinstance(minimum_sequence, bool)
            or minimum_sequence < 0):
        raise StreamGap('ordinary event window baseline bound is invalid')
    if not _ordinary_event_window_ready(before, sample, after, contract):
        raise StreamGap('ordinary event window marks are invalid')
    records = proof['events']
    if (len(records) > _ORDINARY_EVENT_WINDOW_LIMIT
            or len(records) != after['sequence'] - before['sequence']):
        raise StreamGap('ordinary event window prefix length is invalid')
    snapshot_frame = sample['frame']
    baseline, deferred = before['sequence'], False
    for index, record in enumerate(records, 1):
        if not (isinstance(record, list) and len(record) == 3):
            raise StreamGap('ordinary event window proof record is invalid')
        sequence, frame, when = record
        if (type(sequence) is not int or sequence != before['sequence'] + index
                or type(frame) is not int or isinstance(frame, bool) or frame < 0
                or type(when) not in (int, float) or isinstance(when, bool)
                or not math.isfinite(when) or when < 0):
            raise StreamGap('ordinary event window proof record is invalid')
        if not (before['frame'] <= frame <= after['frame']
                and before['game_time'] <= when <= after['game_time']):
            raise StreamGap('ordinary event window proof record is outside its marks')
        if frame == snapshot_frame:
            raise StreamGap('ordinary event window proof contains a snapshot-frame callback')
        if frame < snapshot_frame:
            if deferred:
                raise StreamGap('ordinary event window proof order regressed')
            baseline = sequence
        else:
            deferred = True
    if baseline < minimum_sequence:
        raise StreamGap('ordinary event window baseline regressed')
    return baseline


def _event_barrier(before, sample, after, *, contract=None, capture=None, evidence_window=None):
    try:
        return _event_barrier_checked(before, sample, after, contract=contract, capture=capture,
                                      evidence_window=evidence_window)
    except BarrierBusy as error:
        annotate_barrier_busy(error, 'event_barrier', sample=sample, before=before, after=after,
                              anchor=sample.get('autochess_snapshot_anchor') if isinstance(sample, dict) else None)
        raise


def _event_barrier_with_window(before, sample, after, *, contract=None, capture=None, observer=None):
    try:
        return _event_barrier(before, sample, after, contract=contract, capture=capture), None
    except BarrierBusy:
        if observer is None:
            raise
        resolved = contract or contract_for(observer, sample)
        if not _ordinary_event_window_ready(before, sample, after, resolved):
            raise
        sequence, proof = _read_ordinary_event_window(observer, before, sample, after)
        stream = (capture.adapter.event_stream
                  if capture is not None and not capture.closed else None)
        if stream is not None and not stream.closed and sequence < stream.sequence:
            raise StreamGap('ordinary event window baseline regressed')
        return sequence, proof


def _event_barrier_checked(before, sample, after, *, contract=None, capture=None, evidence_window=None):
    """Keep counter baselines quiescent; bound an established event-only prefix.

    Event-only paths use sequence and ownership proof from their original
    marks. The Android clock window uses an independent root read. The
    same-frame path still requires the established scope and its exact clock.
    """
    if autochess_round_start_origin(sample):
        # The producer retained this real historical zero fence. The native
        # counter witness stays at its actual later read time; it supplies
        # roots, not a pretend zero-time cumulative snapshot.
        return baseline_barrier(before, sample, after, contract=contract)
    contract = contract or contract_for(sample=sample)
    if 'autochess_snapshot_anchor' in sample:
        anchor = sample['autochess_snapshot_anchor']
        if (not isinstance(contract, (MuMuAutoChessProbeContract, NativePcProbeContract))
                or not isinstance(anchor, dict) or sample.get('native_counter_scope') != 'events_only'):
            raise StreamGap('invalid AutoChess event window evidence')
        context, sequence = verified_autochess_event_window(sample, before, after, anchor=anchor)
        if sample['autochess_context'] != context:
            raise StreamGap('AutoChess event window does not match the published scope')
        return sequence
    try:
        return baseline_barrier(before, sample, after, contract=contract)
    except BarrierBusy:
        previous = capture.last_sample if capture is not None else None
        stream = capture.adapter.event_stream if capture is not None else None
        eligible = (isinstance(contract, (NativePcProbeContract, MuMuAutoChessProbeContract))
                    and capture is not None and not capture.closed
                    and capture.baseline_sequence is not None
                    and capture.adapter._events_only and stream is not None and not stream.closed
                    and isinstance(previous, dict) and sample.get('state') == 2
                    and previous.get('state') == 2)
        if not eligible:
            if evidence_window is not None:
                minimum = 0
                if (capture is not None and not capture.closed
                        and capture.baseline_sequence is not None):
                    stream = capture.adapter.event_stream
                    if stream is not None and not stream.closed:
                        minimum = stream.sequence
                return _verify_ordinary_event_window(
                    before, sample, after, evidence_window, minimum_sequence=minimum, contract=contract)
            raise
        # Each original mark independently has all the canonical active/clock/
        # binding checks. Neither mark is rewritten to imitate quiescence.
        opening = baseline_barrier(before, sample, before, contract=contract)
        closing = baseline_barrier(after, sample, after, contract=contract)
        if (opening < stream.sequence or closing < opening or after['epoch'] < before['epoch']
                or (closing > opening and after['epoch'] == before['epoch'])
                or type(before.get('damage_settlement_scope')) is not int
                or type(after.get('damage_settlement_scope')) is not int
                or before['damage_settlement_scope'] < 0
                or after.get('damage_settlement_scope') != before['damage_settlement_scope']):
            raise BarrierBusy('native event boundary regressed or changed settlement scope')
        for mark in (before, after):
            fixed = mark.get('native_fixed_time')
            if (type(mark.get('native_frame')) is not int or mark['native_frame'] != sample['frame']
                    or not isinstance(fixed, str) or not fixed.isascii() or not fixed.isdecimal()
                    or len(fixed) > 20 or int(fixed) > 0x7FFFFFFFFFFFFFFF
                    or int(fixed) / (1 << 32) != sample['game_time']):
                raise BarrierBusy('native event boundary lacks the exact native clock')
        proof = dict(sample)
        bind_native_autochess_pair(proof, before, after)
        current = proof.get('autochess_context') or {}
        prior = previous.get('autochess_context') or {}
        previous_metadata = previous.get('battle_metadata') or {}
        metadata = sample.get('battle_metadata') or {}
        if (not native_autochess_context_bound(proof)
                or prior.get('status') not in ('available', 'partial')
                or current.get('identity') != prior.get('identity')
                or current.get('match_key') != prior.get('match_key')
                or current.get('collection_mode') != prior.get('collection_mode')
                or current.get('self_player_uid') != prior.get('self_player_uid')
                or [(p['index'], p['uid']) for p in current['players']]
                   != [(p['index'], p['uid']) for p in prior['players']]
                or sample.get('native_session', sample.get('session'))
                   != previous.get('native_session', previous.get('session'))
                or metadata.get('source_build') != previous_metadata.get('source_build')
                or sample['frame'] < previous['frame'] or sample['game_time'] < previous['game_time']
                or ('autochess_context' in sample and sample['autochess_context'] != current)):
            raise BarrierBusy('native event-only identity is not the established combat scope')
        return closing


def _closed_callback_epoch_window(mark, before, after):
    """Ordered activity only; callers also prove closed, unchanged output fences.

    Epoch counts callback activity, not events or unread records. A fully
    returned callback can run between independent reads without producing an
    event. Epoch equality is not a substitute for the callers'
    sequence, identity, quality and active-hook checks.
    """
    if not all(isinstance(point, dict) for point in (mark, before, after)):
        return False
    values = [point.get('epoch') for point in (mark, before, after)]
    return (all(type(value) is int and value >= 0 for value in values)
            and values[0] <= values[1] <= values[2])


_FINAL_BOUNDARY_REASONS = frozenset({'missing_accepted_watermark', 'stream_not_open',
    'terminal_pending', 'successor_unverified', 'terminal_unverified'})
_FINAL_BOUNDARY_FLAGS = ('stream_clock_matches_snapshot', 'mark_sequence_matches_stream',
    'before_sequence_matches_stream', 'after_sequence_matches_stream', 'before_active_zero',
    'after_active_zero', 'hooks_empty', 'quality_values_unchanged',
    'native_generation_unchanged', 'scope_unchanged')


def _sanitize_final_boundary_failure(value):
    if (not isinstance(value, dict) or type(value.get('version')) is not int or value['version'] != 1
            or not isinstance(value.get('reason'), str) or value['reason'] not in _FINAL_BOUNDARY_REASONS
            or any(key not in value or value[key] is not None and type(value[key]) is not bool
                   for key in _FINAL_BOUNDARY_FLAGS)):
        return None
    return dict(version=1, reason=value['reason'], **{key: value[key] for key in _FINAL_BOUNDARY_FLAGS})


def _verified_autochess_successor_cursor(previous, mark, successor, evidence, stream, last_game_time, contract,
                                          *, successor_events=None):
    """Prove old closure, allowing only a separately certified current suffix."""
    try:
        build = previous['battle_metadata']['source_build']
        if (not _autochess_successor_ends_round(autochess_scene(previous), autochess_scene(successor))
                or previous['state'] != 2 or successor['state'] != 2
                or previous['native_session'] != successor['native_session']
                or tuple(previous['battle_identity']) != tuple(successor['battle_identity'])
                or previous['battle_metadata']['platform'] != successor['battle_metadata']['platform']
                or not isinstance(build, str) or not build or build != successor['battle_metadata']['source_build']
                or successor['frame'] <= previous['frame']
                or successor['game_time'] <= previous['game_time']):
            return False
        before, after = evidence['before'], evidence['after']
        opening_sequence = end_sequence = stream.sequence
        if evidence['sequence'] != stream.sequence:
            # Do not advance the old cursor or synthesize a mark. The canonical
            # bounded page proof must cover every later sequence and assign it
            # to the successor, using this exact independent source window.
            if (not isinstance(successor_events, dict)
                    or any(successor_events.get(key) != evidence[key]
                           for key in ('before', 'after', 'sequence'))
                    or verified_partial_scope_prefix(successor, successor_events,
                                                     previous_sequence=stream.sequence) is None):
                return False
            end_sequence = evidence['sequence']
            # The pages also cover output produced between the two marks.
            # The opening mark may trail the closing mark inside that suffix.
            opening_sequence = before['sequence']
            if type(opening_sequence) is not int or not stream.sequence <= opening_sequence <= end_sequence:
                return False
        # The proved sequence excludes any old tail. Callback activity may advance
        # without output; the independent window must still be quiet,
        # monotone and closed, with every identity and quality guard unchanged.
        if (type(mark.get('damage_settlement_scope')) is not int or mark['damage_settlement_scope'] < 0
                or type(mark.get('native_generation')) is not int or mark['native_generation'] < 0
                or type(evidence['sequence']) is not int or evidence['sequence'] != end_sequence
                or not _closed_callback_epoch_window(mark, before, after)):
            return False
        for fence, sequence in ((mark, stream.sequence), (before, opening_sequence), (after, end_sequence)):
            if (type(fence.get('active')) is not int or fence['active'] != 0
                    or fence.get('active_hooks') != [] or fence.get('stopped') is not False
                    or fence['error'] is not None or fence.get('retry', False) is not False
                    or fence['terminal_boundary'] is not None
                    or type(fence.get('native_battle_state')) is not int or fence['native_battle_state'] != 2
                    or 'native_quiet_boundary_version' in fence or 'native_deferred_callbacks' in fence
                    or not _same_autochess_boundary_quality(previous, mark, fence)
                    or type(fence.get('damage_settlement_scope')) is not int
                    or fence['damage_settlement_scope'] != mark['damage_settlement_scope']
                    or type(fence.get('native_generation')) is not int
                    or fence['native_generation'] != mark['native_generation']
                    or fence.get('native_identity') != mark['native_identity']
                    or fence.get('sequence') != sequence):
                return False
        if (stream.frame != previous['frame'] or stream.game_time != previous['game_time']
                or last_game_time != stream.game_time
                or before['frame'] < stream.frame or before['game_time'] < stream.game_time
                or before['frame'] == stream.frame and before['game_time'] != stream.game_time
                or autochess_event_mark_context(previous, mark) != previous['autochess_context']
                or baseline_barrier(mark, previous, mark, contract=contract) != stream.sequence):
            return False
        context, sequence = verified_autochess_event_window(successor, before, after,
            anchor=successor.get('autochess_snapshot_anchor'))
        old_scope = previous['autochess_context']['identity']['scope_key']
        return (context == successor['autochess_context'] and sequence == end_sequence
                and int(context['identity']['scope_key'].rsplit(':', 1)[1]) > int(old_scope.rsplit(':', 1)[1]))
    except (KeyError, ValueError, TypeError, AttributeError, StreamGap):
        return False


def _retained_capture_owner(published_capture, mark):
    """The last accepted owner of a published capture, open or closed.

    Closing a capture stops admission and acknowledgement; it does not erase
    the round it last accepted. Requiring an open capture here dropped the one
    reference that can attribute that round's delayed tail, so the next
    partial-prefix proof rejected the whole prefix and the outage lasted until
    an external queue reset. The sample itself is transport-only and is never
    reused to admit new events.
    """
    if published_capture is None or not isinstance(mark, dict):
        return None
    sample = getattr(published_capture, 'last_sample', None)
    if not isinstance(sample, dict) or not sample:
        return None
    return dict(sample=deepcopy(sample), mark=deepcopy(mark))


def _successor_tail_cursor(capture, stream):
    origin = getattr(capture, 'scope_successor_origin_mark', None)
    if origin is not None:
        return dict(sequence=stream.sequence, frame=stream.frame,
                    game_time=stream.game_time, origin_mark=origin)


class BattleFeed:
    """Issue generations at acquisition, before any asynchronous UI queue."""

    def __init__(self):
        self.id = uuid.uuid4().hex
        self.sequence = 0
        self.generation = 0
        self.identity = None
        self.clock = None
        self.frame = None
        self.retired = None
        self.retired_clock = None
        self.retired_session = None
        self.native_session = None
        self.terminal = False
        self._finishing_generation = None
        self._terminal_retry_started = None
        self._terminal_retry_attempts = 0
        self.current_lifecycle = None
        self.autochess_scene = None
        self.autochess_exited = False
        self.stage = None
        self.retired_stage = None
        self.autochess_identity = None
        self._next_android_presence = float('-inf')
        self._android_presence_seq = 0
        self._pending_scope = None
        self._queue_reset_origin = None
        self._sampling_transaction = None
        self._retry_opening = None
        self._acquiring_cursor = None
        self._emitted_cursor = None

    def _emit(self, kind, sample=None, roster=None, reason='', events=None, *, round_reset=None,
              read_error=None, observer=None, autochess_successor=None):
        self.sequence += 1
        lifetime = (self._acquiring_cursor[1] if self._acquiring_cursor is not None
                    and self._acquiring_cursor[0] is observer else probe_cursor_lifetime(observer))
        if observer is not None:
            check_cursor_lifetime(observer, lifetime)
        self._emitted_cursor = self.sequence, observer, lifetime
        memo = None
        if events and getattr(observer, 'transfers_event_records', False):
            records = (events.get('drain') or {}).get('events')
            if type(records) is list:
                # The producer handed off these freshly decoded records. Marks
                # and the rest of the event envelope still need their own copies.
                memo = {id(records): records}
        # Host classification is a projection input, outside the native mark,
        # the original event pages and their acknowledgement.
        # A split publication may already contain next round's first sample.
        # Freeze its host input here, before the head becomes a reference only.
        retained = kind == 'preparing' and 'window_pages' in ((events or {}).get('scope_successor_tail') or {})
        if (kind == 'sample' or retained) and events and atomic_hp_settlement_capability(events.get('drain')) == 8:
            events = dict(events, enemy_rank_catalog=capture_rank_catalog())
        return BattleObservation(self.id, self.sequence, self.generation,
                                 kind, deepcopy(sample), roster, reason, deepcopy(events, memo),
                                 deepcopy(self.current_lifecycle), deepcopy(round_reset), deepcopy(read_error),
                                 deepcopy(autochess_successor))

    @property
    def battle_waiting(self):
        """Use guarded scene evidence, with no update when a read failed."""
        current = self.current_lifecycle
        if current is None:
            return None
        # Settlement can own the flow after the battle singleton is gone.
        return (current['target'] != 'battle_finish' and
                (current['battle'] is None or current['state'] in (0, 1)))

    def gap(self, reason='read_unavailable', *, error=None):
        self.current_lifecycle = None
        detail = (dict(type=type(error).__name__, message=str(error).partition('\n')[0][:240])
                  if error is not None else None)
        # Carry the structured diagnostic the sample layer attached. Without it
        # the capture only proves "a gap happened", not why the frame failed.
        diagnostic = getattr(error, 'diagnostic', None)
        if detail is not None and isinstance(diagnostic, dict) and diagnostic:
            detail['diagnostic'] = deepcopy(diagnostic)
        return self._emit('gap', reason=reason, read_error=detail)

    @staticmethod
    def _leaving_level(scene):
        return (scene.get('transiting') and scene.get('source', '').startswith('level_')
                and scene.get('target') == 'battle_finish')

    def _closing_boundary(self, before, error, *, same_battle, observer, capture):
        """Keep independent lifecycle evidence even when the counters were rejected."""
        after = self.current_lifecycle
        if not after or after is before or 'battle' not in after or self._pending_scope is not None:
            return None
        if after['battle'] is None:
            return self._end_before_reuse('battle_absent', observer=observer, capture=capture)
        if after.get('state') in (0, 1) and after.get('ready') is False:
            return self._end_before_reuse('battle_initializing')
        if not same_battle:
            return None
        if after['battle'] != before['battle']:
            # A changed address alone can be an unstable bracket. Independent
            # ownership loss plus a ready successor confirms displacement.
            if isinstance(error, BattleBindingChanged) and after.get('ready') is True:
                return self._end_before_reuse('replaced')
            return None
        metadata = after.get('metadata') or {}
        if metadata.get('evidence') and metadata.get('stage_id', self.stage) != self.stage:
            return None
        if metadata.get('outcome') == 'abandoned' and metadata.get('evidence'):
            return self._end('finished', observer=observer, capture=capture)
        if after.get('state') == 3:
            return self._finish_without_sample()
        if self._leaving_level(after):
            return self._end('finished', observer=observer, capture=capture)
        return None

    def _finish_without_sample(self):
        # Freeze ordinary publication but keep the first reliable terminal
        # counter/observer window eligible for settlement.
        self._finishing_generation = self.generation
        return self._emit('terminal', reason='finished_snapshot_unavailable')

    def _end_before_reuse(self, reason, *, observer=None, capture=None):
        # An observed absence or initialization permits full address/clock
        # reuse even if the next sample has already passed the previous clock.
        observation = self._end(reason, observer=observer, capture=capture)
        self.retired = self.retired_clock = self.retired_session = None
        return observation

    def _end(self, reason, sample=None, roster=None, *, observer=None, capture=None):
        if self._pending_scope is not None:
            pending = self._pending_scope
            if observer is not None:
                if observer is not pending['observer']:
                    raise CaptureRetry('pending scope observer changed before its departure')
                check_cursor_lifetime(observer, pending['cursor_lifetime'])
            latest = pending['latest']
            held = deepcopy(latest['sample'])
            held['session'] = f'{self.id}:{pending["generation"]}'
            evidence = {key: deepcopy(latest[key]) for key in ('before', 'after', 'sequence', 'drain')}
            evidence.update(pending_scope_start=dict(version=1, anchor=deepcopy(pending['anchor']), pages=[]),
                pending_scope_end=dict(version=1, reason=reason, lifecycle=deepcopy(self.current_lifecycle),
                                       terminal_evidence=_terminal_boundary(observer, capture=None)))
            self.retired, self.retired_clock, self.retired_session = self.identity, self.clock, self.native_session
            self.retired_stage = self.stage
            self.identity = self.clock = self.frame = self.native_session = self.stage = None
            self.autochess_identity = None
            self.terminal = False
            observation = self._emit('sample', held, RosterSnapshot(latest['roster_frame']),
                                     reason=reason, events=evidence, observer=observer)
            return replace(observation, generation=pending['generation'])
        if self.identity is None:
            return self._emit('waiting', reason=reason)
        # FINISHED can precede OnDestroy. Even after the final cumulative pair
        # was consumed, fetch that later raw fence independently for the journal.
        # A capable PC source may still own an unacknowledged late event tail.
        # Read it under its real destroy fence, never as a new counter sample.
        pending = capture is not None and getattr(capture, 'terminal_pending', False)
        if pending:
            now = time.monotonic()
            if self._terminal_retry_started is None:
                self._terminal_retry_started = now
            deadline = self._terminal_retry_started + 2.
            if capture.closed or now >= deadline or self._terminal_retry_attempts >= 20:
                events = {'terminal_diagnostic': dict(status='rejected', reason=(
                    'terminal_tail_capture_closed' if capture.closed else 'terminal_tail_retry_budget_expired'),
                    attempts=self._terminal_retry_attempts)}
            else:
                self._terminal_retry_attempts += 1
                events = _terminal_boundary(observer, capture, deadline=deadline)
                if (events.get('terminal_diagnostic') or {}).get('status') == 'retry':
                    events['terminal_diagnostic']['attempts'] = self._terminal_retry_attempts
                    if time.monotonic() < deadline and self._terminal_retry_attempts < 20:
                        return self._emit('terminal', reason='terminal_tail_pending', events=events)
                    events['terminal_retry_diagnostic'] = deepcopy(events['terminal_diagnostic'])
                    events['terminal_diagnostic'] = dict(status='rejected',
                        reason='terminal_tail_retry_budget_expired', attempts=self._terminal_retry_attempts)
        else:
            events = _terminal_boundary(observer, capture)
        self.retired, self.retired_clock = self.identity, self.clock
        self.retired_session = self.native_session
        self.retired_stage = self.stage
        self.identity = self.clock = self.frame = self.native_session = None
        self.stage = None
        self.terminal = False
        self._terminal_retry_started = None
        self._terminal_retry_attempts = 0
        self.autochess_identity = None
        return self._emit('end', sample, roster, reason=reason, events=events)

    @staticmethod
    def _project_event_window(sample, before, after):
        try:
            context, sequence = verified_autochess_event_window(sample, before, after)
        except BarrierBusy as error:
            annotate_barrier_busy(error, 'project_event_window', sample=sample, before=before, after=after)
            raise
        except StreamGap as error:
            # A failed event-only projection cannot publish the independent
            # counter anchor as though the requested cross-frame view existed.
            raise FrameMismatch(str(error)) from error
        anchor = {key: sample[key] for key in ('frame', 'game_time')}
        # A moved event watermark never re-tags the independently read totals.
        if (any(before[key] != after[key] for key in ('frame', 'game_time', 'sequence', 'epoch'))
                or anchor['frame'] != context['frame'] or anchor['game_time'] != context['game_time']):
            sample.update(rows=[], global_total=None, global_heal=None, sum_damage=None)
        sample.update(frame=context['frame'], game_time=context['game_time'],
                      native_counter_scope='events_only', autochess_context=context,
                      autochess_snapshot_anchor=anchor)
        return sequence

    def _read_marked_snapshot(self, collector, observer, *, before, capture=None):
        metadata = before.get('metadata') or {}
        events = None
        mark = None
        if observer is not None:
            try:
                mark = _observer_mark(observer)
            except (BarrierBusy, CaptureRetry, ObserverReadRetry) as exc:
                raise CaptureRetry(str(exc)) from exc
            except Exception as exc:
                events = {'error': str(exc)}
        # A producer offering scoped membership needs an independent counter
        # anchor only. The offer selects the read shape, never the admission
        # contract: its roots and both marks still have to be proved below.
        scope = mark.get('native_autochess_context') if isinstance(mark, dict) else None
        scoped_window = (before.get('state') == 2 and metadata.get('platform') == 'android'
                         and 'AUTOCHESS' in str(metadata.get('stage_id', '')).upper()
                         and isinstance(scope, dict) and scope.get('status') in ('available', 'partial'))
        if scoped_window:
            sample, roster = collector.read(), None
        else:
            sample, roster = read_counter_roster(collector, defer_split_roster=True)
        if metadata:
            sample['battle_metadata'] = deepcopy(metadata)
        opening_context = (android_autochess_mark_context(sample, mark)
                           if scoped_window and sample.get('state') == 2 else None)
        if opening_context is not None:
            # A separately guarded counter read binds roots; the exact closing
            # producer clock and its event-only prefix supply published time.
            now = time.monotonic()
            presence_enabled = (opening_context['phase'] in (4, 5, 6)
                                and callable(getattr(observer, 'mark_with_presence', None)))
            with_presence = presence_enabled and now >= self._next_android_presence
            if with_presence:
                self._next_android_presence = now + ANDROID_PRESENCE_INTERVAL
                self._android_presence_seq += 1
            try:
                end_mark = _observer_mark(observer, with_presence=with_presence, opening=mark)
            except ObserverReadRetry as exc:
                raise CaptureRetry(str(exc)) from exc
            sequence = self._project_event_window(sample, mark, end_mark)
            if with_presence:
                sample['scoped_presence'] = _android_scoped_presence(sample, end_mark, self._android_presence_seq)
            return (sample, RosterSnapshot(sample['frame']),
                    dict(before=mark, after=end_mark, sequence=sequence))
        if mark is not None and events is None:
            try:
                # Reject before closing the window or issuing a deferred read.
                baseline_barrier(mark, sample, mark, contract=contract_for(observer, sample))
            except BarrierBusy:
                if not _ordinary_event_window_ready(mark, sample, None, contract_for(observer, sample)):
                    raise
            except StreamGap as exc:
                events = {'error': str(exc)}
        if roster is None:
            roster = collector.read_roster()
        if mark is not None and events is None:
            try:
                end_mark = confirm_sampling_mark(observer, mark)
                if end_mark.get('retry'):
                    raise CaptureRetry(autochess_root_failure(end_mark) or 'observer clock advanced')
                bind_native_autochess_pair(sample, mark, end_mark)
                sequence, window = _event_barrier_with_window(
                    mark, sample, end_mark, contract=contract_for(observer, sample),
                    capture=capture, observer=observer)
                events = dict(before=mark, after=end_mark, sequence=sequence)
                if window is not None:
                    events['ordinary_event_window'] = window
            except BarrierBusy:
                raise
            except (CaptureRetry, ObserverReadRetry) as exc:
                raise CaptureRetry(str(exc)) from exc
            except Exception as exc:
                events = {'error': str(exc)}
        return sample, roster, events

    @staticmethod
    def _guarded_events(observer, opening, sample, capture=None):
        mark, opening_error = opening
        try:
            if isinstance(opening_error, (BarrierBusy, CaptureRetry, ObserverReadRetry)):
                raise opening_error
            if opening_error is not None:
                return {'error': str(opening_error)}
            metadata = sample.get('battle_metadata') or {}
            scoped_pc = (sample.get('state') == 2 and metadata.get('platform') == 'native_pc'
                         and 'AUTOCHESS' in str(metadata.get('stage_id', '')).upper()
                         and autochess_event_mark_context(sample, mark) is not None)
            end_mark = _observer_mark(observer, retry_busy=scoped_pc, opening=mark)
            if scoped_pc:
                BattleFeed._project_event_window(sample, mark, end_mark)
            if not isinstance(contract_for(observer), NativePcProbeContract):
                capture = None
            sequence, window = _event_barrier_with_window(
                mark, sample, end_mark, contract=contract_for(observer, sample),
                capture=capture, observer=observer)
            accept = getattr(observer, 'accept_verified_frame', None)
            if callable(accept):
                accept()
            result = dict(before=mark, after=end_mark, sequence=sequence)
            if window is not None:
                result['ordinary_event_window'] = window
            return result
        except (BarrierBusy, CaptureRetry, ObserverReadRetry) as exc:
            annotate_barrier_busy(exc, 'guarded_events', sample=sample, before=mark,
                                  after=locals().get('end_mark'),
                                  cursor=getattr(observer, '_committed_sequence', None))
            reject = getattr(observer, 'reject_unverified_frame', None)
            if callable(reject):
                reason = reject(exc)
                if reason is not None:
                    return {'error': reason}
            raise CaptureRetry(str(exc)) from exc
        except FrameMismatch:
            raise
        except Exception as exc:
            return {'error': str(exc)}

    def _sampling_owner(self, collector, observer):
        from collector import collector_process
        from event_probe import ObserverStatus
        process = collector_process(collector)
        if (observer is None or getattr(observer, 'status', None) != ObserverStatus.READY
                or getattr(observer, 'collector', None) is not collector
                or not getattr(observer, '_sampling_supported', False)
                or process.pid != process.process_instance[0]
                or process.process_alive() is not True):
            return None
        return (observer, probe_cursor_lifetime(observer), tuple(process.process_instance),
                getattr(collector.diagnostics, 'version_actual', None),
                tuple(sorted(observer._mark_options().items())),
                observer.capture_paused, observer._capture_control_revision, observer._capture_control_generation)

    def _cancel_sampling_transaction(self):
        transaction, self._sampling_transaction = self._sampling_transaction, None
        if transaction is not None:
            transaction['observer'].cancel_sampling_confirmation()

    @contextmanager
    def retry_guarded_opening(self, retry):
        """Only the owner's next scheduled read may take the opening once."""
        self._retry_opening = retry
        try:
            yield
        finally:
            self._retry_opening = None

    def _ordinary_opening(self, collector, observer, mark, capture, previous):
        """A fresh ordinary PC mark can rule out a same-frame read, never admit it."""
        if (not isinstance(mark, dict) or not isinstance(previous, dict)
                or not isinstance(self.stage, str) or not self.stage
                or 'AUTOCHESS' in self.stage.upper() or self.autochess_identity
                or self.terminal or self._pending_scope is not None or self._queue_reset_origin is not None
                or not self.native_session or getattr(capture, 'baseline_sequence', None) is None
                or capture.closed or capture.pending or mark.get('native_battle_state') != 2
                or type(mark.get('native_generation')) is not int
                or mark.get('native_stage_id') != self.stage or mark.get('native_session') != self.native_session
                or type(mark.get('frame')) is not int or self.frame is None or mark['frame'] < self.frame
                or type(mark.get('game_time')) not in (int, float)
                or self.clock is None or mark['game_time'] < self.clock
                or any(mark.get(k) != previous.get(k) for k in (
                    'native_battle_state', 'native_stage_id', 'native_session', 'native_identity', 'source_build',
                    'native_generation', 'native_capture_scope_mode_epoch', 'damage_settlement_scope'))
                or callable(getattr(observer, 'reject_unverified_frame', None))):
            return None
        from native_pc.native_hook_source import NativeHookEventProbe
        if (isinstance(observer, NativeHookEventProbe) and observer.collector is collector
                and observer.can_retry_guarded_opening(mark)):
            return mark
        return None

    @staticmethod
    def _note_ordinary_clock(error, mark):
        # Only the fresh mark accepted by _ordinary_opening for this published
        # owner. No snapshot, reusable opening, address or event cursor escapes.
        if mark is not None:
            error.ordinary_retry_clock = (mark['native_session'], mark['native_stage_id'], mark['frame'])

    def _guarded_opening_owner(self, collector, observer, mark, capture, previous):
        # A rejected independent clock owns no sample and no closing request.
        # Never carry it over a change to the published stream or its scope.
        if (self.terminal or self._pending_scope is not None or self._queue_reset_origin is not None
                or capture is None or capture.closed or capture.pending or not previous
                or not self.autochess_identity or mark.get('native_session') != self.native_session
                or mark.get('native_stage_id') != self.stage or mark.get('native_battle_state') != 2
                or any(mark.get(k) != previous.get(k) for k in (
                    'native_generation', 'native_capture_scope_mode_epoch', 'damage_settlement_scope'))
                or any(mark['native_autochess_context'].get(k) != v for k, v in self.autochess_identity.items())):
            return None
        from native_pc.native_hook_source import NativeHookEventProbe
        if not isinstance(observer, NativeHookEventProbe) or not observer.can_retry_guarded_opening(mark):
            return None
        owner = self._sampling_owner(collector, observer)
        if owner is not None and owner[4] == observer._sample_options:
            return owner, self.generation, self.sequence, self.identity, capture, observer._committed_sequence

    def _read_pair(self, collector, before, observer=None, opening=None, *, capture=None):
        transaction = self._sampling_transaction
        guarded_pair = getattr(collector, 'read_guarded_pair', None)
        if transaction is not None:
            # The transaction owns its nested business data. Projection only
            # replaces top-level fields after the closing mark succeeds.
            sample, roster = dict(transaction['sample']), transaction['roster']
            after, events = before, None
        elif guarded_pair is not None:
            sample, roster = guarded_pair(before)
            after, events = before, None
        else:
            collector.bind_battle(before['battle'][0])
            # Retry a busy frame within the original lifecycle bracket.
            deadline = time.monotonic() + .04
            for attempt in range(3):
                try:
                    sample, roster, events = self._read_marked_snapshot(
                        collector, observer, before=before, capture=capture)
                    break
                except _PAIR_REJECTIONS as exc:
                    if (isinstance(exc, (BattleChanged, UnsupportedVersion))
                            and not isinstance(exc, BattleBindingChanged)):
                        raise
                    # The device can reject a pair before returning either half.
                    # Close the bracket even then: only the lifecycle reader can
                    # confirm a departure or a process replacement.
                    self.current_lifecycle = collector.read_lifecycle()
                    raise
                except BarrierBusy as exc:
                    if attempt == 2 or time.monotonic() >= deadline:
                        raise CaptureRetry(str(exc)) from exc
            after = collector.read_lifecycle()
        if hasattr(collector, 'event_capability'):
            sample['event_capability'] = deepcopy(collector.event_capability)
        self.current_lifecycle = after
        lifecycle_changed = before != after
        frames_differ = sample['frame'] != roster.frame
        if lifecycle_changed:
            raise PairMismatch('both' if frames_differ else 'lifecycle_changed')
        if frames_differ:
            raise PairMismatch('counter_roster_frame')
        if tuple(sample['battle_identity']) != tuple(before['battle']):
            raise FrameMismatch('快照不属于当前单例战局')
        if sample.get('state') != before.get('state'):
            raise FrameMismatch('快照战斗状态与生命周期状态不一致')
        if before.get('metadata'):
            sample['battle_metadata'] = deepcopy(before['metadata'])
        now = sample['game_time']
        if not isinstance(now, (int, float)) or not math.isfinite(now) or now < 0:
            raise FrameMismatch('游戏时间无效')
        if opening is not None and observer is not None:
            try:
                events = self._guarded_events(observer, opening, sample, capture)
            except CaptureRetry:
                if getattr(observer, '_confirm_sample_request', None) is not None:
                    if transaction is None:
                        owner = self._sampling_owner(collector, observer)
                        if owner is not None:
                            self._sampling_transaction = dict(observer=observer, owner=owner,
                                started=time.monotonic(), before=deepcopy(before), opening=opening,
                                sample=deepcopy(sample), roster=deepcopy(roster))
                else:
                    self._cancel_sampling_transaction()
                raise
            except Exception:
                self._cancel_sampling_transaction()
                raise
            self._sampling_transaction = None
            if 'autochess_snapshot_anchor' in sample:
                roster = RosterSnapshot(sample['frame'])
        if events and 'before' in events and 'after' in events:
            try:
                if 'autochess_snapshot_anchor' not in sample:
                    bind_native_autochess_pair(sample, events['before'], events['after'])
            except BarrierBusy as exc:
                raise CaptureRetry(str(exc)) from exc
            bind_enemy_scope = getattr(collector, 'bind_enemy_scope', None)
            if callable(bind_enemy_scope):
                bind_enemy_scope(sample)
            self.autochess_scene = autochess_scene(sample)
        metadata = sample.get('battle_metadata') or {}
        stage = metadata.get('stage_id')
        if (metadata.get('platform') == 'android' and self.autochess_scene is None
                and isinstance(stage, str) and 'AUTOCHESS' in stage.upper()):
            if self.autochess_identity is not None and stage == self.stage:
                # A failed optional read cannot downgrade an established
                # event-only prefix, including at a terminal snapshot.
                if sample.get('state') == 3:
                    from collector import SampleUnavailable
                    raise SampleUnavailable('MuMu AutoChess terminal scope is temporarily unverified')
                raise CaptureRetry('MuMu AutoChess scope is temporarily unverified')
            if getattr(observer, 'provides_autochess_context', False):
                sample['autochess_scope_unverified'] = True
                sample['autochess_scope_detail'] = autochess_scope_detail(events)
        return sample, roster, events

    def _drain(self, observer, evidence, sample, *, capture=None):
        reset = self._queue_reset_origin
        if (reset is not None and observer is reset[0]
                and (capture is None or not capture.closed and capture.baseline_sequence is None)
                and sample.get('native_counter_scope') == 'events_only'
                and evidence and not evidence.get('error') and type(evidence.get('sequence')) is int):
            _, reset_cursor, reset_sequence = reset
            check_cursor_lifetime(observer, reset_cursor, phase='pending_prefix')
            if evidence['sequence'] < reset_sequence:
                raise StreamGap('event mark precedes the verified queue reset')
            if evidence['sequence'] > reset_sequence:
                if sample.get('state') != 2:
                    return None
                # An empty baseline read here would skip the retained first page.
                return read_partial_scope_prefix(observer, reset_sequence, evidence, sample,
                                                 cursor_lifetime=reset_cursor)
        if evidence is not None:
            try:
                contract = contract_for(observer, sample)
                native_journal = isinstance(contract, NativePcProbeContract) or contract is MUMU_C8_CONTRACT
                if native_journal and capture is not None and capture.closed:
                    # This battle cannot accept or acknowledge any more events.
                    # Leave the observer available for the next battle's baseline.
                    return None
                if 'error' in evidence:
                    return evidence
                evidence['probe_contract'] = contract.describe()
                if (contract.bounded_reads_required
                        and not (callable(getattr(observer, 'read_through', None))
                                 and callable(getattr(observer, 'commit_events', None)))):
                    raise StreamGap('event probe must support bounded reads and commit acknowledgements')
                scoped = native_journal or sample.get('native_counter_scope') == 'events_only'
                baseline = scoped and (capture is None or capture.baseline_sequence is None)
                evidence['drain'] = read_event_batch(observer, evidence['sequence'], baseline=baseline)
                contract.validate_binding(sample, evidence['drain'])
            except (BarrierBusy, ObserverReadRetry) as exc:
                raise CaptureRetry(str(exc)) from exc
            except CaptureRetry:
                raise
            except Exception as exc:
                return {'error': str(exc)}
        return evidence

    def _pending_scope_drain(self, observer, evidence, sample, roster, *, generation,
                             published_generation, published_capture, published_observer, published_event_mark,
                             cursor_lifetime, capture):
        """Read the current scope; retain compatibility with recorded late anchors."""
        check_cursor_lifetime(observer, cursor_lifetime)
        pending = self._pending_scope
        rejected = getattr(published_capture, 'rejected_pending_prefix', None)
        if (isinstance(rejected, _RejectedPendingPrefix) and observer is rejected.observer
                and cursor_lifetime is rejected.cursor_lifetime):
            if rejected.departure is not None:
                # Absence retired the observed empty interval, not the source
                # tail. Only the same strict empty-successor proof can establish
                # that no unseen record was skipped between those scopes.
                anchor, latest = rejected.departure
                successor = pending_scope_successor(sample, evidence)
                mode = _verified_pending_empty_handoff(anchor, latest, successor)
                result = self._drain(observer, evidence, sample, capture=capture)
                if result is None or result.get('error'):
                    return result, False
                result['pending_scope_superseded'] = dict(version=1, anchor=deepcopy(anchor),
                    latest=deepcopy(latest), successor=successor, mode=mode)
                return result, False
            # A new scope/baseline is not proof that the failed old prefix was
            # consumed. Keep this observer's rejected source range unacked.
            return {'error': 'rejected pending prefix remains unacknowledged'}, False
        if pending is not None:
            if observer is not pending['observer']:
                raise CaptureRetry('pending scope observer unavailable before its prefix committed')
            check_cursor_lifetime(observer, pending['cursor_lifetime'], phase='pending_prefix')
            anchor = pending['anchor']
            if ((sample.get('autochess_context') or {}).get('identity') !=
                    anchor['sample']['autochess_context']['identity']):
                raise CaptureRetry('pending scope exit awaits its retained empty-scope handoff')
            result = read_pending_scope_prefix(observer, anchor, evidence, sample,
                                               cursor_lifetime=pending['cursor_lifetime'])
            if evidence['sequence'] != anchor['sequence']:
                return result, False
            try:
                pending['latest'] = pending_scope_anchor(sample, result, roster.frame, allow_epoch_advance=True)
            except BarrierBusy as error:
                annotate_barrier_busy(error, 'pending_latest', sample=sample,
                                      before=result.get('before'), after=result.get('after'))
                raise
            except StreamGap:
                # The read can await its first event without proving a new empty endpoint.
                pass
            return result, True
        result = self._drain(observer, evidence, sample, capture=capture)
        check_cursor_lifetime(observer, cursor_lifetime)
        stream = published_capture.adapter.event_stream if published_capture is not None else None
        if (generation > published_generation and sample.get('native_counter_scope') == 'events_only'
                and observer is published_observer and stream is not None and isinstance(result, dict)
                and not result.get('error') and isinstance(result.get('drain'), dict)):
            point = result['drain'].get('autochess_round_start')
            if isinstance(point, dict) and type(point.get('sequence')) is int and point['sequence'] > stream.sequence:
                # A new zero is not a receipt that the old prefix was consumed.
                # Legacy zero proofs cannot close that separate clock domain.
                verified_autochess_round_start(sample, result['drain'], result['after'])
                if point.get('version') in (1, 2):
                    raise CaptureRetry('retained old prefix awaits its producer closing clock')
                # Both owners must prove the old range. An open owner can still
                # reduce it; a closed owner can only attest to its retirement.
                retained = _retained_capture_owner(published_capture, published_event_mark)
                if retained is None:
                    raise StreamGap('reset old prefix no longer has an open admitted owner')
                tail_owner = dict(previous_sample=retained['sample'], accepted_mark=retained['mark'])
                if not published_capture.closed:
                    tail_owner['reset_origin'] = deepcopy(result)
                cursor = _successor_tail_cursor(published_capture, stream)
                if cursor is not None:
                    tail_owner['previous_cursor'] = deepcopy(cursor)
                return read_partial_scope_prefix(observer, stream.sequence, result, sample,
                    cursor_lifetime=cursor_lifetime, successor_tail=tail_owner,
                    closed_reset=published_capture.closed), False
        if (generation > published_generation and sample.get('native_counter_scope') == 'events_only'
                and sample.get('state') == 2 and stream is not None
                and observer is published_observer and isinstance(result, dict)
                and not result.get('error') and isinstance(result.get('drain'), dict)
                and 'autochess_round_start' not in result['drain']
                and result.get('sequence', stream.sequence) > stream.sequence):
            # A baseline-only read would discard the new scope's first output.
            # Keep the real independent window and read every retained record
            # after the already accepted cursor before installing this scope.
            # The accepted capture is named as owner so a retained prefix that
            # began with its delayed round tail is proved rather than rejected.
            # Keep the accepted owner across a closed capture: it still proves
            # the delayed tail of the round it last accepted, and losing this
            # reference is what turned a one-frame transition into a long gap.
            owner = _retained_capture_owner(published_capture, published_event_mark)
            result = read_partial_scope_prefix(observer, stream.sequence, result, sample,
                cursor_lifetime=cursor_lifetime, previous=owner)
        # A valid empty combat window is already a usable partial baseline.
        # Waiting for its first output adds an unnecessary cross-scope owner.
        return result, False

    def acquire(self, collector, observer=None, *, published_generation=0,
                preparing_generation=None, published_capture=None, published_observer=None, published_event_mark=None,
                event_sequence_limit=None):
        """Bracket cumulative/roster reads with the live singleton and flow.

        Failed reads are unknown. Only an observed null/destroyed singleton,
        FINISHED state, finish transition, or a new guarded identity ends a
        battle. No polling timeout, empty unit list or transport error does.
        """
        def check_limit(payload):
            if (event_sequence_limit is not None and isinstance(payload, dict)
                    and type(payload.get('sequence')) is int and payload['sequence'] > event_sequence_limit):
                raise StreamGap('event capture control target precedes the acquired source prefix')
        transaction = self._sampling_transaction
        if transaction is not None:
            try:
                valid = (time.monotonic() - transaction['started'] <= 20.0
                         and self._sampling_owner(collector, observer) == transaction['owner'])
            except Exception:
                self._cancel_sampling_transaction()
                raise
            if not valid:
                self._cancel_sampling_transaction()
                transaction = None
        self._acquiring_cursor = observer, probe_cursor_lifetime(observer)
        self.current_lifecycle = None
        self.autochess_scene = None
        self.autochess_exited = False
        opening = transaction['opening'] if transaction is not None else None
        acquire_opening = (transaction is None and getattr(collector, 'read_guarded_pair', None) is not None
                           and observer is not None)
        retry, self._retry_opening = self._retry_opening, None
        continuing = False
        if (retry is not None and acquire_opening and event_sequence_limit is None
                and observer is published_observer and self.generation == published_generation
                and native_identity_sampling_mark(observer, retry[0]) is not None
                and self._guarded_opening_owner(collector, observer, retry[0],
                                                published_capture, published_event_mark) == retry[1]):
            opening = retry[0], None
            continuing = True
        pressure_audit = getattr(observer, 'opening_capture_pressure_audit', nullcontext) if acquire_opening else nullcontext
        with pressure_audit() as classify_pressure:
            if acquire_opening and not continuing:
                # The native backend captures the pair in read_lifecycle(). A mark
                # taken while retrieving its cached result would be too late.
                try:
                    opening = (_observer_mark(observer, retry_busy=self.autochess_identity is not None), None)
                except Exception as exc:
                    opening = (None, exc)
            from collector import NativeClockBusy
            if opening is not None:
                check_limit(opening[0])
            read_with_identity = getattr(collector, 'read_lifecycle_with_event_identity', None)
            identity_mark = (native_identity_sampling_mark(observer, opening[0])
                             if opening is not None and callable(read_with_identity) else None)
            ordinary_mark = None
            if (identity_mark is None and acquire_opening and callable(read_with_identity)
                    and event_sequence_limit is None and observer is published_observer
                    and self.generation == published_generation):
                ordinary_mark = self._ordinary_opening(collector, observer, opening[0],
                                                       published_capture, published_event_mark)
            read_mark = ordinary_mark if ordinary_mark is not None else identity_mark
            try:
                before = (deepcopy(transaction['before']) if transaction is not None else
                          read_with_identity(read_mark) if read_mark is not None else collector.read_lifecycle())
            except BarrierBusy as exc:
                if ordinary_mark is None:
                    raise
                observer.cancel_sampling_confirmation()
                self._note_ordinary_clock(exc, ordinary_mark)
                raise CaptureRetry(str(exc)) from exc
            except NativeClockBusy as exc:
                # Both boundaries failed before any observation was consumed. Keep
                # the earlier opening failure so a typed native busy cannot hide a
                # transport error from the worker's conservative retry classifier.
                if opening is not None and opening[1] is not None:
                    raise exc from opening[1]
                self._note_ordinary_clock(exc, ordinary_mark)
                if (acquire_opening and not continuing and identity_mark is not None
                        and event_sequence_limit is None and observer is published_observer
                        and self.generation == published_generation):
                    owner = self._guarded_opening_owner(collector, observer, identity_mark,
                                                        published_capture, published_event_mark)
                    if owner is not None:
                        exc.retry_opening = identity_mark, owner
                raise
            if classify_pressure is not None:
                # A null battle can also be the first observation of a departure.
                absent = before['battle'] is None
                classify_pressure(waiting=absent and before.get('transiting') is False
                                  and before.get('target') == ''
                                  and self.identity is None and self._pending_scope is None,
                                  recovered=not absent and opening[0] is not None)
        self.current_lifecycle = before
        metadata = before.get('metadata') or {}
        stage = metadata.get('stage_id') if metadata.get('evidence') else None
        stage_changed = bool(stage and stage != self.stage
                             and (self.stage or _native_pc_autochess(metadata, stage)))
        battle = before['battle']
        self.autochess_exited = (isinstance(stage, str) and bool(stage) and 'AUTOCHESS' not in stage.upper()
                                 or battle is None and getattr(collector, 'autochess_absence_is_exit', False))
        if battle is None:
            return self._end_before_reuse('battle_absent', observer=observer, capture=published_capture)
        from collector import collector_process
        process = collector_process(collector)
        identity = (*process.process_instance, process.pid, *battle)
        exiting = self._leaving_level(before)
        if before.get('state') == 3 or exiting:
            if self.generation == preparing_generation:
                return self._end('finished')
            # Windows can still supply a same-frame pair on a verified abandon.
            final_pair = before.get('state') == 3 or (
                exiting and metadata.get('platform') == 'native_pc'
                and metadata.get('outcome') == 'abandoned')
            if self.identity == identity and not stage_changed and final_pair:
                try:
                    if continuing:
                        # Preserve the observed finish but leave the final
                        # prefix open for its own terminal proof.
                        collector.discard_guarded_pair(before)
                        return self._finish_without_sample()
                    sample, roster, events = self._read_pair(
                        collector, before, observer if not self.terminal else None, opening)
                    check_limit(events)
                except (ProcessChanged, UnsupportedVersion):
                    raise
                except (SampleUnavailable, RosterUnavailable, AdapterError, ReadFailure) as exc:
                    boundary = self._closing_boundary(before, exc, same_battle=True,
                                                      observer=observer, capture=published_capture)
                    if boundary is not None:
                        return boundary
                    self.current_lifecycle = before
                    return self._finish_without_sample()
                if sample['session'] == self.native_session and sample['game_time'] >= self.clock:
                    if _native_pc_autochess_scope_unavailable(metadata, stage or self.stage, sample, observer):
                        if self.terminal and self.autochess_identity is not None:
                            return self._emit('waiting', reason='terminal_battle')
                        if (not sample['rows'] or not _use_autochess_character_counters(
                                sample, observer, self.autochess_identity)):
                            return self._emit('scope_unavailable', sample, roster,
                                              reason=NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED, events=events)
                        roster = RosterSnapshot(sample['frame'])
                    capture = published_capture if self.generation == published_generation else None
                    events = self._drain(observer, events, sample, capture=capture)
                    sample['native_session'] = sample['session']
                    sample['session'] = f'{self.id}:{self.generation}'
                    self.terminal = True
                    self.clock = sample['game_time']
                    self.frame = sample['frame']
                    return self._emit('terminal', sample, roster, events=events, observer=observer)
            if self.identity == identity and not stage_changed:
                return self._end('finished', observer=observer, capture=published_capture)
            return self._end('replaced')
        if not before['ready'] or before['transiting']:
            if before.get('state') in (0, 1):
                return self._end_before_reuse('battle_initializing')
            return self.gap('scene_transition')
        if continuing and (identity != self.identity or stage_changed or before.get('state') != 2
                           or not _native_pc_autochess(metadata, stage)
                           or self._guarded_opening_owner(collector, observer, retry[0],
                                                          published_capture, published_event_mark) != retry[1]):
            collector.discard_guarded_pair(before)
            raise CaptureRetry('independent sample crossed the retained opening lifecycle')
        if (opening is not None and isinstance(opening[1], PublicationPending)
                and getattr(observer, '_sample_request', None) is not None
                and observer is published_observer and self.identity == identity
                and self.autochess_identity is not None and not self.terminal
                and before.get('state') == 2 and not stage_changed and _native_pc_autochess(metadata, stage)
                and not callable(getattr(observer, 'reject_unverified_frame', None))):
            # A genuine lifecycle above still catches departures, replacements
            # and FINISHED. This normal combat poll cannot publish without its
            # opening. Consume the report without constructing an unused pair.
            discard = getattr(collector, 'discard_guarded_pair', None)
            if callable(discard):
                discard(before)
                raise CaptureRetry(str(opening[1])) from opening[1]
        try:
            capture = published_capture if published_generation == self.generation else None
            sample, roster, events = self._read_pair(collector, before, observer, opening, capture=capture)
            check_limit(events)
        except CaptureRetry as exc:
            if isinstance(exc.__cause__, BarrierBusy) and self.identity == identity and not stage_changed:
                self._note_ordinary_clock(exc.__cause__, ordinary_mark)
            raise
        except _PAIR_REJECTIONS as exc:
            boundary = self._closing_boundary(before, exc, same_battle=self.identity == identity and not stage_changed,
                                              observer=observer, capture=published_capture)
            if boundary is not None:
                return boundary
            if isinstance(exc, BattleBindingChanged):
                raise FrameMismatch(str(exc)) from exc
            raise
        now = sample['game_time']
        if ((self.terminal or self._finishing_generation == self.generation)
                and not stage_changed and identity == self.identity and
                sample['session'] == self.native_session and now >= self.clock):
            return self._emit('waiting', reason='terminal_battle')
        if (self.identity is None and identity == self.retired
                and sample['session'] == self.retired_session
                and not (stage and self.retired_stage and stage != self.retired_stage)):
            if self.retired_clock is None or now >= self.retired_clock:
                return self._emit('waiting', reason='retired_battle')
        same_native = (self.identity == identity and not stage_changed
                       and self.native_session == sample['session'])
        frame_reset = (metadata.get('platform') == 'native_pc' and self.frame is not None
                       and sample['frame'] < self.frame)
        clock_reset = same_native and self.clock is not None and (now < self.clock or frame_reset)
        if (not clock_reset and published_capture is not None
                and self.generation == published_generation and observer is not None
                and observer is published_observer):
            clock_reset = _native_pc_guarded_clock_reset(published_capture.last_sample or {}, sample)
        context = sample.get('autochess_context') or {}
        native_context_known = context.get('status') in ('available', 'partial')
        context_identity = context.get('identity') if native_context_known else None
        scope_changed = context_identity is not None and context_identity != self.autochess_identity
        scope_unavailable = _native_pc_autochess_scope_unavailable(
            metadata, stage or (self.stage if same_native else None), sample, observer)
        prior_scope = self.autochess_identity if same_native and not clock_reset else None
        # A preparing generation may be ahead of the published capture. Its
        # local read-pair capture is then None, while the authoritative old
        # event coverage has already been closed by source retirement.
        closed_scope = (prior_scope is not None and published_capture is not None
                        and published_capture.closed)
        character_counters = scope_unavailable and _use_autochess_character_counters(
            sample, observer, None if closed_scope else prior_scope)
        new_counter_scope = character_counters and closed_scope
        changed = not same_native or clock_reset or scope_changed or new_counter_scope
        generation = self.generation + int(changed)
        if character_counters:
            roster = RosterSnapshot(sample['frame'])
            scope_unavailable = not sample['rows'] and generation == published_generation
        preparing = (generation > published_generation and roster.present_known
                     and not roster.entries and not sample['rows'])
        if character_counters and generation > published_generation:
            preparing = not any(row['damage'] or row['healing'] for row in sample['rows'])
        elif native_context_known:
            # A proven native combat phase may have no local BattlePlayerData.
            # Its typed actor/player evidence travels on the event interface.
            preparing = context['phase'] not in (4, 5, 6)
        # The round header can advance while the previous combat clock still
        # runs. An accepted old owner distinguishes this from a late attach or
        # same-round defense -> assistance. Do not install that header as a new
        # battle; a real serial/clock reset releases the wait.
        previous = published_capture.last_sample if published_capture is not None else None
        old_scene, new_scene = autochess_scene(previous or {}), autochess_scene(sample)
        awaiting_round_start = (not clock_reset and old_scene is not None and new_scene is not None
            and old_scene.match == new_scene.match and old_scene.phase == new_scene.phase
            and old_scene.phase in (4, 5, 6) and new_scene.round > old_scene.round
            and previous.get('native_session') == sample.get('session')
            and tuple(previous.get('battle_identity', ())) == tuple(sample.get('battle_identity', ())))
        # PREPARE can reset once, then reset again on combat entry. Consume
        # the old prefix at the first reset, while its actual closing clock
        # and the original reducer are still available. No preparation sample
        # becomes a combat origin or a substitute for the old terminal mark.
        if (preparing and new_scene is not None and new_scene.phase == 3
                and _autochess_successor_ends_round(old_scene, new_scene)
                and self._pending_scope is None and not scope_unavailable
                and self.generation == published_generation and not published_capture.closed
                and observer is not None and observer is published_observer
                and events and not events.get('error')
                and 'autochess_prepare_reset' in (events.get('after') or {})):
            stream = published_capture.adapter.event_stream
            if stream is not None and events['sequence'] > stream.sequence:
                from event_probe import verified_scope_reset_tail_origin
                cursor = _successor_tail_cursor(published_capture, stream)
                origin = {k: events[k] for k in ('before', 'after', 'sequence')}
                verified_scope_reset_tail_origin(previous, published_event_mark, sample, origin,
                                                 after=stream.sequence, previous_cursor=cursor)
                owner = dict(previous_sample=previous, accepted_mark=published_event_mark, reset_origin=origin)
                if cursor is not None:
                    owner['previous_cursor'] = cursor
                held = dict(sample, native_session=sample['session'], session=f'{self.id}:{published_generation}')
                bounded = read_partial_scope_prefix(observer, stream.sequence, events, held,
                    cursor_lifetime=self._acquiring_cursor[1], successor_tail=owner)
                observation = self._emit('preparing', held, roster, reason='retained_prepare_tail',
                                         events=bounded, observer=observer)
                return replace(observation, generation=published_generation)
        if awaiting_round_start and observer is published_observer and events and not events.get('error'):
            origin_read = self._drain(observer, events, sample, capture=None)
            if origin_read and not origin_read.get('error'):
                origin = verified_autochess_round_start(sample, origin_read['drain'], origin_read['after'])
                if (origin is not None and published_capture.adapter.event_stream is not None
                        and origin_read['drain']['autochess_round_start']['sequence']
                            == published_capture.adapter.event_stream.sequence):
                    awaiting_round_start = False
                    events = origin_read
        if awaiting_round_start:
            preparing = True
        tail_scope_candidate = (self._pending_scope is None and not clock_reset
            and old_scene is not None and new_scene is not None
            and _autochess_successor_ends_round(old_scene, new_scene)
            and previous.get('native_session') == sample.get('session')
            and tuple(previous.get('battle_identity', ())) == tuple(sample.get('battle_identity', ())))
        if tail_scope_candidate or awaiting_round_start:
            stream = published_capture.adapter.event_stream
            if (observer is published_observer and stream is not None
                    and callable(getattr(observer, 'read_round_start_range', None))
                    and events and not events.get('error') and events.get('sequence', stream.sequence) > stream.sequence):
                bounded = self._drain(observer, events, sample,
                    capture=None if published_capture.closed else published_capture)
                if bounded is None or bounded.get('error'):
                    raise StreamGap('combat successor tail has no verified bounded read')
                tail_sample = deepcopy(sample)
                tail_sample['native_session'] = sample['session']
                tail_sample['session'] = f'{self.id}:{published_generation}'
                tail_owner = None
                retained = (_retained_capture_owner(published_capture, published_event_mark)
                            if tail_scope_candidate else None)
                if retained is not None and not published_capture.closed:
                    tail_owner = dict(previous_sample=retained['sample'],
                                      accepted_mark=retained['mark'])
                    cursor = _successor_tail_cursor(published_capture, stream)
                    if cursor is not None:
                        tail_owner['previous_cursor'] = deepcopy(cursor)
                # A closed consumer cannot ingest another tail. Its last accepted
                # sample can still prove receipts preceding the new owner's first hit.
                bounded = read_partial_scope_prefix(observer, stream.sequence, bounded, tail_sample,
                    cursor_lifetime=self._acquiring_cursor[1], successor_tail=tail_owner,
                    previous=retained if published_capture.closed else None)
                if 'scope_successor_tail' in bounded and tail_owner is not None:
                    observation = self._emit('preparing', tail_sample, roster,
                        reason='awaiting_round_start', events=bounded, observer=observer)
                    return replace(observation, generation=published_generation)
                # The current-scope suffix starts a partial capture in the new generation.
                events, preparing = bounded, False

        # Preparation has no owner baseline. Keep the observer attached and
        # leave the previous prefix for the next accepted combat watermark.
        # A same-controller round reset can still prove the old stream ended
        # at its last accepted watermark, without draining preparation events.
        capture = published_capture if generation == published_generation else None
        pending_handoff = None
        pending = self._pending_scope
        if (pending is not None and not scope_unavailable and context_identity is not None
                and context_identity != pending['anchor']['sample']['autochess_context']['identity']):
            if observer is not pending['observer']:
                raise CaptureRetry('pending scope observer changed before its empty handoff')
            check_cursor_lifetime(observer, pending['cursor_lifetime'])
            check_cursor_lifetime(observer, self._acquiring_cursor[1])
            latest = pending['latest']
            successor = pending_scope_successor(sample, events)
            mode = _verified_pending_empty_handoff(pending['anchor'], latest, successor)
            pending_handoff = dict(version=1, anchor=deepcopy(pending['anchor']),
                                   latest=latest, successor=successor, mode=mode)
        if pending_handoff is not None and pending_handoff['mode'] == 'reset':
            # Only a strict serial/generation reset with no entered callbacks can
            # supersede the witnessed pre-start fragment. The new zero is real.
            events = self._drain(observer, events, sample, capture=None)
            events['pending_scope_superseded'] = pending_handoff
        elif (pending_handoff is None and not preparing and not scope_unavailable
              and 'partial_scope_prefix' not in (events or {})):
            events, pending_empty = self._pending_scope_drain(observer, events, sample, roster,
                generation=generation, published_generation=published_generation,
                published_capture=published_capture, published_observer=published_observer,
                published_event_mark=published_event_mark, cursor_lifetime=self._acquiring_cursor[1], capture=capture)
            preparing = preparing or pending_empty
            if 'scope_successor_tail' in (events or {}):
                held = deepcopy(sample)
                held['native_session'] = sample['session']
                held['session'] = f'{self.id}:{published_generation}'
                observation = self._emit('preparing', held, roster, reason='retained_reset_tail',
                                         events=events, observer=observer)
                return replace(observation, generation=published_generation)
        round_reset = None
        if (clock_reset and not scope_unavailable and observer is not None and observer is published_observer
                and self.generation == published_generation and events is not None and 'sequence' in events):
            drained = events.get('drain') or {}
            if not (drained.get('error') or drained.get('stopped')):
                round_reset = {key: events[key] for key in ('before', 'after', 'sequence')}
        # Keep the original successor marks even on preparation, which does
        # not publish an event drain or advance the acknowledged cursor.
        autochess_successor = None
        if (same_native and not clock_reset and scope_changed and not scope_unavailable
                and self.generation == published_generation and observer is not None
                and observer is published_observer and events and not events.get('error')
                and all(key in events for key in ('before', 'after', 'sequence'))
                and metadata.get('platform') in ('native_pc', 'android')
                and published_capture is not None
                and _autochess_successor_ends_round(
                    autochess_scene(published_capture.last_sample or {}), autochess_scene(sample))):
            autochess_successor = {key: events[key] for key in ('before', 'after', 'sequence')}
        if changed:
            self.generation = generation
            self.terminal = False
            self._terminal_retry_started = None
            self._terminal_retry_attempts = 0
            if stage or not same_native:
                self.stage = stage
        elif stage:
            self.stage = stage
        self.identity, self.clock, self.frame = identity, now, sample['frame']
        self.native_session = sample['session']
        if context_identity is not None:
            self.autochess_identity = deepcopy(context_identity)
        elif not same_native or clock_reset or new_counter_scope:
            self.autochess_identity = None
        sample['native_session'] = sample['session']
        sample['session'] = f'{self.id}:{self.generation}'
        if pending_handoff is not None and pending_handoff['mode'] == 'scope_end':
            pending = self._pending_scope
            latest = pending_handoff['latest']
            held_sample = deepcopy(latest['sample'])
            held_sample['session'] = f'{self.id}:{pending["generation"]}'
            held_events = {key: deepcopy(latest[key]) for key in ('before', 'after', 'sequence', 'drain')}
            held_events.update(pending_scope_start=dict(version=1, anchor=deepcopy(pending['anchor']), pages=[]),
                pending_scope_exit=dict(version=1, successor=pending_handoff['successor'], next_generation=generation))
            observation = self._emit('sample', held_sample, RosterSnapshot(latest['roster_frame']),
                                     events=held_events, observer=observer)
            return replace(observation, generation=pending['generation'])
        if scope_unavailable:
            return self._emit('scope_unavailable', sample, roster,
                              reason=NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED, events=events)
        if preparing:
            reason = 'awaiting_character_output' if character_counters else 'empty_roster'
            return self._emit('preparing', sample, roster, reason=reason, round_reset=round_reset,
                              autochess_successor=autochess_successor)
        return self._emit('sample', sample, roster, events=events, round_reset=round_reset, observer=observer,
                          autochess_successor=autochess_successor)


class BattleSessions:
    """Live statistics, independent connection state, and archive signals.

    pop_archives transfers independent copies once in this process. The history
    store deduplicates by battle_id for durable idempotence.
    """

    def __init__(self, feed_id):
        self.feed_id = feed_id
        self.sequence = 0
        self.generation = 0
        self.preparing_generation = None
        self.adapter = None
        self.battle_id = None
        self.state = 'waiting'
        self.connection = 'unknown'
        self.reason = ''
        self.metadata = {}
        self.latest_sample = None
        self._archived = False
        self._terminal_seen = False
        self._archives = deque()
        self.capture = None
        self.event_status = 'unavailable'
        self.event_error = None
        self.snapshot_intervals = []
        self._snapshot_open = False
        self._last_event_mark = None
        self.multiplayer = None
        self.multiplayer_error = None
        self.capture_segment_reason = None
        self.capture_segment_native_session = None
        self.capture_segment_queue_floor = None
        self.capture_segment_opening_queue_gap = None
        self._previous_event_watermark = None

    def _consume_multiplayer(self, observation, sequence, drained, mark):
        # The acquisition owner has already accepted this barrier. Player views
        # consume the same ordered prefix and never acquire or acknowledge again.
        try:
            sample = observation.sample or {}
            if sample.get('autochess_scope_unverified'):
                return
            metadata = sample.get('battle_metadata') or {}
            stage = metadata.get('stage_id') or self.metadata.get('stage_id') or ''
            if not isinstance(stage, str) or 'AUTOCHESS' not in stage.upper():
                return
            if self.multiplayer is None:
                from multiplayer_battle import MultiplayerBattleStatistics
                self.multiplayer = MultiplayerBattleStatistics(
                    enemy_rank_catalog=self.adapter.statistics.enemy_rank_catalog)
            self._multiplayer_call('consume', observation.sample, observation.roster, sequence,
                                   drained, mark=mark, round_id=self.battle_id, return_result=False,
                                   terminal=observation.kind == 'terminal',
                                   **({'partial_prefix': observation.events}
                                      if 'partial_scope_prefix' in (observation.events or {}) else {}))
        except Exception as exc:
            self.multiplayer_error = str(exc)

    def _multiplayer_call(self, method, *args, **kwargs):
        if self.multiplayer is None:
            return None
        try:
            return getattr(self.multiplayer, method)(*args, **kwargs)
        except Exception as exc:
            # An optional player projection cannot roll back accepted local
            # events, block their acknowledgment, or prevent the main archive.
            self.multiplayer_error = str(exc)
            if method != 'gap':
                self._multiplayer_call('gap', '玩家统计不可用：' + str(exc))
            return None

    def _multiplayer_result(self):
        return self._multiplayer_call('result')

    def _retain_multiplayer(self):
        if self.latest_sample is not None and self.multiplayer is not None:
            self.latest_sample['multiplayer'] = self._multiplayer_result()

    def _mark_capture_pause_coverage(self):
        self.adapter.statistics.event_coverage_broken = True
        self.adapter.last_result = self.adapter.statistics.result()
        self._multiplayer_call('mark_capture_fragment')
        self._retain_multiplayer()

    def _snapshot_accepted(self):
        now = self.adapter.last_game_time
        if self._snapshot_open:
            self.snapshot_intervals[-1][1] = now
        else:
            self.snapshot_intervals.append([now, now])
            self._snapshot_open = True

    def _events(self, observation, *, project=True):
        evidence = observation.events
        capability = (observation.sample or {}).get('event_capability', {})
        status = capability.get('status')
        if not evidence and self.event_status == 'unavailable' and status in ('failed', 'unavailable'):
            self.event_status, self.event_error = status, capability.get('error')
        if not evidence or self.capture.closed:
            return
        try:
            if evidence.get('error'):
                raise StreamGap(evidence['error'])
            sequence = _event_barrier(evidence['before'], observation.sample, evidence['after'],
                                      contract=contract_for(sample=observation.sample, descriptor=evidence.get('probe_contract')),
                                      capture=self.capture if observation.kind == 'sample' else None,
                                      evidence_window=evidence.get('ordinary_event_window'))
            if sequence != evidence['sequence']:
                raise StreamGap('event observation barrier was altered')
            self.capture.ingest(observation.sample, observation.roster, sequence, evidence['drain'],
                                mark=evidence['after'],
                                allow_late_baseline=observation.kind == 'sample',
                                partial_prefix=evidence if 'partial_scope_prefix' in evidence else None)
            if project:
                self._consume_multiplayer(observation, sequence, evidence['drain'], evidence['after'])
            self._last_event_mark = evidence['after']
            self.event_status = 'recording'
            return True
        except BarrierBusy as error:
            annotate_barrier_busy(error, 'consume_events', sample=observation.sample,
                                  before=evidence.get('before'), after=evidence.get('after'))
            raise
        except Exception as exc:
            self.capture.close()
            self.event_status, self.event_error = 'gap', str(exc)
            if self.multiplayer is not None:
                self._multiplayer_call('gap', str(exc))

    def _metadata(self, sample):
        # Backends may supply confirmed metadata, never guessed from state=3,
        # a lost connection, duration, damage, or presence of operators.
        metadata = sample.get('battle_metadata', {})
        outcome = metadata.get('outcome', 'unknown')
        confirmed = isinstance(metadata.get('evidence'), str) and bool(metadata['evidence'].strip())
        result = {
            'stage_id': metadata.get('stage_id') if confirmed else None,
            'practice': metadata.get('practice') if confirmed and
                        isinstance(metadata.get('practice'), bool) else None,
            'outcome': outcome if confirmed and outcome in
                       ('victory', 'defeat', 'abandoned') else 'unknown',
            'evidence': metadata.get('evidence') if confirmed else None,
        }
        build = metadata.get('source_build')
        platform = metadata.get('platform')
        if confirmed and platform in ('android', 'native_pc') and isinstance(build, str) and build:
            result.update(platform=platform, source_build=build)
        return result

    def _merge_metadata(self, sample):
        incoming = self._metadata(sample)
        if not incoming['evidence']:
            return
        conflicts = set(self.metadata.get('metadata_conflicts', ()))
        for field in ('stage_id', 'practice', 'outcome'):
            unknown = 'unknown' if field == 'outcome' else None
            previous, value = self.metadata.get(field, unknown), incoming[field]
            if field in conflicts or value == unknown:
                continue
            if previous != unknown and previous != value:
                self.metadata[field] = unknown
                conflicts.add(field)
            else:
                self.metadata[field] = value
        evidence = list(self.metadata.get('evidence_sources', ()))
        for source in (self.metadata.get('evidence'), incoming['evidence']):
            if source and source not in evidence:
                evidence.append(source)
        self.metadata['evidence'] = incoming['evidence']
        self.metadata['evidence_sources'] = evidence
        if conflicts:
            self.metadata['metadata_conflicts'] = sorted(conflicts)

    def freeze(self, reason, connection=None):
        if connection is not None:
            self.connection = connection
        self.reason = reason
        self._snapshot_open = False
        if self.adapter is not None and not self._archived:
            self.adapter.on_gap()
            self.state = 'frozen'
        self._close_event_gap(reason)

    def _close_event_gap(self, reason):
        if self.capture is not None and not self.capture.closed:
            self.capture.close()
        if self.event_status in ('ready', 'recording'):
            self.event_status, self.event_error = 'gap', reason
        if self.multiplayer is not None:
            self._multiplayer_call('gap', reason)
            self._retain_multiplayer()

    def _close_unverified_event_end(self):
        if self.event_status == 'recording':
            self._close_event_gap('未取得最终事件水位')

    def _clock_reset_matches_watermark(self, observation, stream):
        evidence = observation.round_reset
        next_sample, previous = observation.sample, self.latest_sample
        if not isinstance(evidence, dict) or observation.generation != self.generation + 1 or not next_sample:
            return False
        try:
            native_serial_reset = _native_pc_guarded_clock_reset(previous, next_sample)
            if (not previous['native_session']
                    or not native_serial_reset and (next_sample['native_session'] != previous['native_session']
                        or tuple(next_sample['battle_identity']) != tuple(previous['battle_identity']))
                    or next_sample['frame'] >= previous['frame']
                    or next_sample['game_time'] >= previous['game_time']):
                return False
            mark = self._last_event_mark
            after = evidence['after']
            before = evidence['before']
            scoped_boundary = (isinstance(self.capture.contract,
                                          (NativePcProbeContract, MuMuAutoChessProbeContract))
                               and isinstance(previous.get('autochess_context'), dict))
            if scoped_boundary:
                if (not _closed_callback_epoch_window(mark, before, after)
                        or any(not _same_autochess_boundary_quality(previous, mark, fence)
                               for fence in (mark, before, after))):
                    return False
                context, through = verified_autochess_event_window(next_sample, before, after,
                    anchor=next_sample.get('autochess_snapshot_anchor'))
                if context != next_sample['autochess_context'] or through != stream.sequence:
                    return False
            elif after['epoch'] != mark['epoch']:
                # Ordinary and legacy providers retain their original contract;
                # AutoChess quality certificates are not available there.
                return False
            if native_serial_reset:
                before = evidence['before']
                if (not isinstance(self.capture.contract, NativePcProbeContract)
                        or type(mark.get('native_generation')) is not int
                        or mark['native_generation'] < 0
                        or any(type(fence.get('native_battle_state')) is not int
                               or fence['native_battle_state'] != 2
                               or fence.get('stopped') is not False or fence.get('error') is not None
                               or fence.get('terminal_boundary') is not None
                               or fence.get('active_hooks') != [] or fence.get('retry', False) is not False
                               or 'native_quiet_boundary_version' in fence
                               or 'native_deferred_callbacks' in fence
                               for fence in (mark, before, after))
                        or any(type(fence.get('native_generation')) is not int
                               or fence['native_generation'] != mark['native_generation'] + 1
                               or fence.get('native_identity') != mark.get('native_identity')
                               or fence.get('native_process_pid') != mark.get('native_process_pid')
                               for fence in (before, after))):
                    return False
                if autochess_event_mark_context(previous, mark) != previous['autochess_context']:
                    return False
            return (baseline_barrier(mark, previous, mark) == stream.sequence
                    and stream.frame == mark['frame'] and stream.game_time == mark['game_time']
                    and (scoped_boundary or baseline_barrier(before, next_sample, after) == stream.sequence)
                    and evidence['sequence'] == stream.sequence)
        except (KeyError, ValueError, TypeError):
            return False

    def _autochess_successor_matches_watermark(self, observation, stream):
        evidence = observation.autochess_successor
        previous, successor = self.latest_sample, observation.sample
        contract = self.capture.contract
        if (not isinstance(evidence, dict) or not isinstance(successor, dict)
                or not isinstance(contract, (NativePcProbeContract, MuMuAutoChessProbeContract))
                or observation.generation != self.generation + 1 or self.capture.closed or self.capture.pending
                or stream.baseline_frame != 0 or self.adapter.statistics.event_coverage_start != 0):
            return False
        return _verified_autochess_successor_cursor(previous, self._last_event_mark, successor,
            evidence, stream, self.adapter.last_game_time, contract, successor_events=observation.events)

    def _accepted_successor_tail_closes_prefix(self, observation, stream):
        """Close an already consumed old prefix, not its missing final counters."""
        receipt = getattr(self.capture, 'scope_successor_window', None)
        evidence, previous = observation.autochess_successor, self.latest_sample
        try:
            if (not isinstance(receipt, dict) or receipt['resetting']
                    or not isinstance(evidence, dict) or observation.generation != self.generation + 1
                    or self.capture.closed or self.capture.pending or stream.closed
                    or stream.baseline_frame != 0 or self.adapter.statistics.event_coverage_start != 0
                    or stream.sequence != receipt['sequence']
                    or stream.frame != receipt['frame'] or stream.game_time != receipt['game_time']
                    or self.adapter.last_game_time != stream.game_time
                    or self._last_event_mark != receipt['mark']
                    or any(self.capture.last_sample.get(key) != previous.get(key) for key in
                           ('frame', 'game_time', 'native_session', 'battle_identity', 'autochess_context'))
                    or not _autochess_successor_ends_round(autochess_scene(previous),
                                                          autochess_scene(observation.sample))):
                return False
            origin = self.capture.scope_successor_origin_mark
            contract = self.capture.contract
            if (not isinstance(contract, (NativePcProbeContract, MuMuAutoChessProbeContract))
                    or baseline_barrier(origin, previous, origin, contract=contract) > stream.sequence):
                return False
            accepted_sample, accepted = receipt['sample'], receipt['mark']
            contract.validate_binding(accepted_sample, accepted)
            if (observation.sample.get('native_session') != accepted_sample.get('native_session')
                    or observation.sample.get('battle_identity') != accepted_sample.get('battle_identity')
                    or type(accepted.get('native_generation')) is not int
                    or type(accepted.get('damage_settlement_scope')) is not int):
                return False
            before, after = evidence['before'], evidence['after']
            if not _closed_callback_epoch_window(accepted, before, after):
                return False
            window_sequence = accepted['sequence']
            if after['sequence'] > window_sequence:
                # Newly published current-scope facts are not an old gap. The
                # existing bounded prefix validator must prove every remaining
                # record belongs to the successor before the old owner closes.
                partial = verified_partial_scope_prefix(observation.sample, observation.events,
                                                        previous_sequence=stream.sequence)
                if partial is None:
                    return False
                window_sequence = after['sequence']
            for fence in (before, after):
                if (type(fence.get('sequence')) is not int or fence['sequence'] != window_sequence
                        or type(fence.get('active')) is not int or fence['active'] != 0
                        or fence.get('active_hooks') != [] or fence.get('stopped') is not False
                        or fence.get('error') is not None or fence.get('retry', False) is not False
                        or fence.get('terminal_boundary') is not None
                        or type(fence.get('native_generation')) is not int
                        or type(fence.get('damage_settlement_scope')) is not int
                        or type(fence.get('native_battle_state')) is not int or fence['native_battle_state'] != 2
                        or 'native_quiet_boundary_version' in fence or 'native_deferred_callbacks' in fence
                        or not _same_autochess_boundary_quality(accepted_sample, accepted, fence)
                        or any(fence.get(key) != accepted.get(key) for key in
                               ('native_generation', 'damage_settlement_scope', 'native_identity',
                                'native_process_pid', 'native_process_created_filetime', 'native_session',
                                'native_stage_id', 'source_build'))
                        or fence['frame'] < accepted['frame']
                        or fence['game_time'] < accepted['game_time']
                        or fence['frame'] == accepted['frame'] and fence['game_time'] != accepted['game_time']):
                    return False
            context, through = verified_autochess_event_window(observation.sample, before, after,
                anchor=observation.sample.get('autochess_snapshot_anchor'))
            old_context = accepted_sample['autochess_context']
            if (through != window_sequence or evidence['sequence'] != through
                    or any(context.get(key) != old_context.get(key) for key in
                           ('identity', 'collection_mode', 'match_key'))):
                return False
            return True
        except (KeyError, TypeError, ValueError, AttributeError):
            return False

    def _finish_at_verified_watermark(self, observation, *, fresh_counters=None, advanced_tail=None):
        if (self.event_status != 'recording' or self._last_event_mark is None or
                self.latest_sample is None):
            if self.event_status == 'recording':
                self._remember_final_boundary_failure(observation, None, 'missing_accepted_watermark')
            return False
        stream = self.adapter.event_stream
        if stream is None or stream.closed or self.adapter.statistics.end_time is not None:
            self._remember_final_boundary_failure(observation, stream, 'stream_not_open')
            return False
        if observation.kind in ('sample', 'preparing'):
            if getattr(self.capture, 'terminal_pending', False):
                self._remember_final_boundary_failure(observation, stream, 'terminal_pending')
                return False
            if self._accepted_successor_tail_closes_prefix(observation, stream):
                self.capture.scope_successor_prefix_closed = True
                self.metadata['final_counter_status'] = 'unknown'
                self.metadata['final_time_status'] = 'unknown'
                self.metadata['event_source_prefix_complete'] = True
                self.adapter.finish(terminal_time_known=False)
                self.event_status, self.event_error = 'finished', None
                self._multiplayer_call('finish', self.adapter.last_game_time,
                                       complete=True, terminal_time_known=False)
                self._retain_multiplayer()
                return True
            if (not self._clock_reset_matches_watermark(observation, stream)
                    and not self._autochess_successor_matches_watermark(observation, stream)):
                self._remember_final_boundary_failure(observation, stream, 'successor_unverified')
                return False
        elif not self._terminal_boundary_matches_watermark(observation, stream, fresh_counters=fresh_counters):
            self._remember_final_boundary_failure(observation, stream, 'terminal_unverified')
            return False
        # The independently verified final source fence also ends the time
        # spent by bodies still deployed at battle end. It is not a retreat
        # callback, and must never be inferred from an ordinary gap/finish().
        if observation.kind not in ('sample', 'preparing'):
            self.adapter.statistics.lifecycle_terminal_watermark = stream.game_time
        self.adapter.statistics.invalidate_rates()
        self.adapter.finish()
        self.event_status, self.event_error = 'finished', None
        if advanced_tail is not None and self.multiplayer is not None:
            # This prefix is already accepted locally. The event-only C8
            # projection needs its original player identity and each hit's
            # own scope, never a new roster, CID snapshot, read or ACK.
            if (fresh_counters is None and native_autochess_context_bound(self.latest_sample)
                    and atomic_hp_settlement_capability(advanced_tail) == 8):
                self._multiplayer_call('consume', self.latest_sample, self.adapter.last_roster,
                    stream.sequence, advanced_tail, mark=advanced_tail, round_id=self.battle_id,
                    terminal=True, return_result=False)
            else:
                self._multiplayer_call('gap', '终局尾部缺少独立的玩家累计修订')
        self._multiplayer_call('finish', self.adapter.last_game_time, complete=True)
        self._retain_multiplayer()
        return True

    def _remember_final_boundary_failure(self, observation, stream, reason):
        """Failure-only comparisons of held data; never another source check."""
        existing = _sanitize_final_boundary_failure(self.metadata.get('final_event_boundary_failure'))
        if existing is not None:
            self.metadata['final_event_boundary_failure'] = existing
            return
        if not isinstance(reason, str) or reason not in _FINAL_BOUNDARY_REASONS:
            reason = 'successor_unverified'
        sample = self.latest_sample if isinstance(self.latest_sample, dict) else {}
        mark = self._last_event_mark if isinstance(self._last_event_mark, dict) else {}
        evidence = observation.autochess_successor or observation.round_reset or observation.events or {}
        if not isinstance(evidence, dict):
            evidence = {}
        before = evidence.get('before') if isinstance(evidence.get('before'), dict) else {}
        after = evidence.get('after') if isinstance(evidence.get('after'), dict) else {}
        def equal_fields(points, keys):
            if not all(isinstance(point, dict) and all(key in point for key in keys) for point in points):
                return None
            return all(all(point[key] == points[0][key] for key in keys) for point in points[1:])
        quality_keys = ('quality_contract_version', 'damage_settlement_quality_version',
                        'damage_settlement_source_quality_version', 'enemy_damage_ready',
                        'enemy_damage_unknown', 'damage_settlement_unlocalized_unknown',
                        'shield_unknown', 'damage_unknown', 'engagement_unknown', 'skill_unknown',
                        'mitigation_ready', 'mitigation_unknown', 'unknown_sources',
                        'engagement_unknown_sources', 'damage_settlement_source_issues',
                        'damage_settlement_first_issue')
        sequence = stream.sequence if stream is not None else None
        self.metadata['final_event_boundary_failure'] = dict(version=1, reason=reason,
            stream_clock_matches_snapshot=(stream.frame == sample.get('frame')
                and stream.game_time == sample.get('game_time')) if stream is not None and sample else None,
            mark_sequence_matches_stream=mark['sequence'] == sequence if 'sequence' in mark and sequence is not None else None,
            before_sequence_matches_stream=before['sequence'] == sequence if 'sequence' in before and sequence is not None else None,
            after_sequence_matches_stream=after['sequence'] == sequence if 'sequence' in after and sequence is not None else None,
            before_active_zero=(type(before['active']) is int and before['active'] == 0) if 'active' in before else None,
            after_active_zero=(type(after['active']) is int and after['active'] == 0) if 'active' in after else None,
            hooks_empty=(before.get('active_hooks') == [] and after.get('active_hooks') == [])
                if 'active_hooks' in before and 'active_hooks' in after else None,
            quality_values_unchanged=equal_fields((mark, before, after), quality_keys),
            native_generation_unchanged=equal_fields((mark, before, after), ('native_generation',)),
            scope_unchanged=equal_fields((before.get('native_autochess_context') or {},
                                         after.get('native_autochess_context') or {}),
                                        ('scope_key', 'phase', 'round', 'collection_mode')))

    def _terminal_boundary_matches_watermark(self, observation, stream, *, fresh_counters=None):
        boundary = (observation.events or {}).get('terminal_boundary')
        if not isinstance(boundary, dict):
            return False
        sample = self.latest_sample
        try:
            mark = self._last_event_mark
            contract = self.capture.contract
            if not contract.terminal_identity_matches(sample, boundary):
                return False
            if fresh_counters is not None:
                # Called only after the original final batch and counter revision
                # succeeded transactionally on this same lifecycle adapter.
                return (mark == boundary
                    and (stream.sequence,stream.frame,stream.game_time) ==
                        (fresh_counters.sequence,fresh_counters.frame,fresh_counters.game_time)
                    and (mark['sequence'],mark['frame'],mark['game_time'],mark['epoch']) ==
                        (fresh_counters.sequence,fresh_counters.frame,fresh_counters.game_time,fresh_counters.epoch))
            if (baseline_barrier(mark, sample, boundary, contract=contract) != stream.sequence or
                    stream.frame != boundary['frame'] or stream.game_time != boundary['game_time']):
                return False
        except (KeyError, ValueError, TypeError):
            return False
        return True

    def _archive(self, reason, *, successor=None):
        """Return whether this call queued a new archive."""
        if self.adapter is None or self._archived:
            return False
        if successor is not None:
            self._finish_at_verified_watermark(successor)
        self._close_unverified_event_end()
        if self.capture is not None and getattr(self.capture, 'terminal_pending', False):
            self.adapter.statistics.invalidate_snapshots()
            self.adapter.types_current.clear()
            self.metadata['final_counter_status'] = 'unknown'
            self.metadata['terminal_pending'] = False
            self.metadata['terminal_tail_error'] = self.metadata.get('terminal_tail_error', 'no verified final source fence')
            self.capture.terminal_pending = False
        unknown_time = getattr(self.capture, 'scope_successor_prefix_closed', False)
        if unknown_time:
            self.adapter.finish(terminal_time_known=False)
        else:
            self.adapter.finish()
        if self.multiplayer is not None:
            self._multiplayer_call('finish', self.adapter.last_game_time,
                                   complete=self.event_status == 'finished',
                                   **({'terminal_time_known': False} if unknown_time else {}))
            self._retain_multiplayer()
        self._archives.append(deepcopy(dict(
            battle_id=self.battle_id, generation=self.generation,
            reason=reason, metadata=self.metadata,
            statistics=self.adapter.result(),
            last_sample=self.latest_sample, event_status=self.event_status,
            event_error=self.event_error, snapshot_intervals=self.snapshot_intervals)))
        self._archived = True
        self.state = 'ended'
        return True

    def queue_recovery_gap(self, queue_reset):
        stream = self.adapter.event_stream if self.adapter is not None else None
        after = stream.sequence if stream is not None else self.capture_segment_queue_floor
        if after is None:
            after = self._previous_event_watermark
        if after is None and self.capture_segment_reason is None and queue_reset['generation'] == 2:
            # A snapshot can publish before the initial queue acquires an event watermark.
            after = 0
        through = queue_reset['sequence']
        if type(after) is int and after < through:
            return dict(after=after, through=through)
        return None

    def next_capture_segment(self, reason, feed_id, *, queue_reset=None, queue_gap=None):
        """Shared live/replay boundary for a partial observation."""
        if (reason not in ('event_capture_paused', 'event_capture_resumed', 'native_event_queue_reset',
                           'mumu_observer_reconnected', 'pc_observer_reconnected')
                or not isinstance(feed_id, str) or not feed_id or feed_id == self.feed_id):
            raise ValueError('invalid capture segment boundary')
        self._close_event_gap(reason)
        segment = self.metadata.setdefault('capture_segment', {})
        segment.update(reason=reason, complete=False)
        if queue_gap is not None:
            segment['queue_gap'] = queue_gap
        archived = self._archive(reason)
        successor = BattleSessions(feed_id)
        successor._archives.extend(self.pop_archives())
        successor.capture_segment_reason = reason
        if reason in ('mumu_observer_reconnected', 'pc_observer_reconnected'):
            # A new Frida session owns a new queue. Its cursor need not
            # reach the previous session's last accepted event.
            successor.capture_segment_native_session = self.latest_sample['native_session']
            return successor
        stream = self.adapter.event_stream if self.adapter is not None else None
        successor._previous_event_watermark = stream.sequence if stream is not None else self._previous_event_watermark
        if queue_reset is not None:
            successor.capture_segment_queue_floor = queue_reset['sequence']
            if not archived:
                # Carry proven loss when this handoff produced no archive to record it.
                opening_gap = self.capture_segment_opening_queue_gap
                if queue_gap is not None:
                    if opening_gap is not None and opening_gap['through'] == queue_gap['after']:
                        queue_gap = dict(after=opening_gap['after'], through=queue_gap['through'])
                    opening_gap = queue_gap
                if opening_gap is not None and opening_gap['through'] == queue_reset['sequence']:
                    successor.capture_segment_opening_queue_gap = opening_gap
        return successor

    def _terminal_update(self, observation):
        if observation.sample is None:
            # A short read during settlement did not consume or lose any
            # events. Keep the queue open for the next guarded read.
            self.metadata['final_sample_error'] = observation.reason
            return
        if observation.sample['session'] != self.battle_id:
            raise ValueError('final sample does not belong to the live battle')
        previous_adapter, previous_capture = self.adapter, self.capture
        previous_status, previous_error = self.event_status, self.event_error
        final_adapter = deepcopy(self.adapter)
        self.capture = deepcopy(self.capture)
        self.capture.adapter = final_adapter
        final_events = False
        pending = getattr(self.capture, 'terminal_pending', False)
        platform = (observation.sample.get('battle_metadata') or {}).get('platform')
        journal = ((isinstance(self.capture.contract, NativePcProbeContract) and platform == 'native_pc')
                   or (self.capture.contract is MUMU_C8_CONTRACT and platform == 'android'))
        capable = (journal
                   and type(((observation.events or {}).get('after') or {}).get('terminal_read_version')) is int
                   and observation.events['after']['terminal_read_version'] == 1)
        try:
            # Accept the last verified event watermark before freezing time.
            # Later same-frame revisions change native counters only.
            if final_adapter.statistics.end_time is None:
                if observation.events:
                    final_adapter.update(
                        observation.sample, observation.roster,
                        **self._source_attribution(observation, final_adapter.event_stream))
                    self.adapter = final_adapter
                    final_events = self._events(observation, project=False)
                if not final_events and not pending:
                    self._close_unverified_event_end()
            defer = pending or (capable and final_events)
            final_adapter.update(observation.sample, observation.roster, terminal=True, defer_finish=defer)
        except (AdapterError, ValueError) as exc:
            self.adapter, self.capture = previous_adapter, previous_capture
            self.event_status, self.event_error = previous_status, previous_error
            self._terminal_gap(str(exc))
        else:
            self.adapter = final_adapter
            if final_events:
                self.event_status = 'recording' if defer else 'finished'
                evidence = observation.events
                # Waiting for Destroy defers finish, not the terminal identity.
                # A settlement screen must not replace the last combat roster.
                self._consume_multiplayer(observation, evidence['sequence'],
                                          evidence['drain'], evidence['after'])
                if not defer:
                    self._multiplayer_call('finish', self.adapter.last_game_time, complete=True)
            if defer:
                self.capture.terminal_pending = True
                self.metadata['terminal_pending'] = True
                self.metadata['terminal_read_version'] = 1
                self.metadata['final_counter_status'] = 'pending'
                self.metadata['native_counter_watermark'] = deepcopy(self._last_event_mark)
            if self.capture is not None:
                self.capture.adapter = self.adapter
            self.latest_sample = deepcopy(observation.sample)
            self._retain_multiplayer()
            self._snapshot_accepted()
            self.metadata.pop('final_sample_error', None)
            self._merge_metadata(observation.sample)

    def _terminal_tail(self, observation):
        """Consume a final source prefix without replaying cached cumulative rows."""
        evidence = observation.events or {}
        if type(evidence.get('terminal_tail_version')) is not int or evidence['terminal_tail_version'] != 1:
            return False
        previous_adapter, previous_capture = self.adapter, self.capture
        previous_mark = self._last_event_mark
        try:
            stream = self.adapter.event_stream
            sample = self.latest_sample
            mark = evidence['after']
            anchor = self._last_event_mark
            later_clock = (mark.get('frame'),mark.get('game_time')) != (sample.get('frame'),sample.get('game_time'))
            fresh_counters = (fresh_terminal_counter_tail(sample, anchor, mark,
                evidence.get('terminal_raw_mark'), evidence['drain']) if later_clock else None)
            if (not (getattr(self.capture, 'terminal_pending', False) or fresh_counters is not None) or self.capture.closed
                    or self.event_status != 'recording' or stream is None or stream.closed
                    or self.adapter.statistics.end_time is not None or sample.get('state') not in ((2,3) if fresh_counters is not None else (3,))
                    or type(evidence.get('read_after')) is not int or evidence['read_after'] != stream.sequence):
                raise StreamGap('terminal tail does not continue an open pending prefix')
            # This private carrier bounds event clocks; it is not a collector
            # snapshot and must not carry old rows, presence or read witnesses.
            endpoint = (dict(session=sample['session'],
                native_session=sample.get('native_session',sample['session']),
                battle_metadata=deepcopy(sample.get('battle_metadata')),
                frame=mark['frame'],game_time=mark['game_time'])
                if fresh_counters is not None else sample)
            if fresh_counters is not None and self.capture.contract is MUMU_C8_CONTRACT:
                # Keep the actual guarded Android roots. Never reconstruct them
                # from the later counter packet being checked.
                endpoint.update(battle_identity=sample['battle_identity'], observer_logger=sample['observer_logger'])
            sequence = evidence['sequence']
            if (type(sequence) is not int or sequence < stream.sequence
                    or baseline_barrier(evidence['before'], endpoint, mark,
                                        contract=self.capture.contract) != sequence
                    or evidence['terminal_boundary'] != mark):
                raise StreamGap('terminal tail final fence changed')
            if (baseline_barrier(anchor, sample, anchor, contract=self.capture.contract) != stream.sequence
                    or type(mark.get('epoch')) is not int or mark['epoch'] < anchor['epoch']
                    or (sequence > stream.sequence and mark['epoch'] <= anchor['epoch'])):
                raise StreamGap('terminal tail regressed from its accepted anchor')
            for key in ('native_frame', 'native_fixed_time', 'native_identity', 'native_generation',
                        'native_process_pid', 'native_stage_id', 'native_session', 'source_build',
                        'native_autochess_context', 'damage_settlement_scope'):
                if fresh_counters is not None and key in ('native_frame','native_fixed_time'):
                    continue
                if (key in anchor) != (key in mark) or (key in anchor and anchor[key] != mark[key]):
                    raise StreamGap('terminal tail changed its independently verified clock or scope')
            drained = evidence['drain']
            if (drained.get('terminal_only') is not True or drained.get('retry')
                    or type(drained.get('active')) is not int or drained['active'] != 0
                    or drained.get('active_hooks') != []
                    or drained.get('after') != stream.sequence or drained.get('through') != sequence):
                raise StreamGap('terminal tail batch has no explicit bounded quiescent proof')
            self.capture.contract.validate_batch(endpoint, sequence, drained, stream=stream)
            ingest_mark = terminal_tail_ingest_mark(
                sample, anchor, mark, evidence.get('terminal_raw_mark'), drained)
            counter_error = None
            try:
                if fresh_counters is None:
                    fresh_counters = terminal_counter_resolution(sample, mark,
                        evidence.get('terminal_raw_mark') or {}, drained)
            except (ValueError, TypeError, OverflowError) as exc:
                # Counter evidence is an optional snapshot axis. Reject its
                # certificate without erasing an independently valid event tail.
                counter_error = str(exc)
            final_adapter = deepcopy(self.adapter)
            final_capture = deepcopy(self.capture)
            final_capture.adapter = final_adapter
            attribution = source_attribution_batch(drained, stream.sequence, sequence)
            final_adapter.bind_terminal_event_sources(sample, final_adapter.last_roster,
                source_events=attribution.get('source_events', ()),
                settlement_version=attribution.get('settlement_version'),
                **({'fresh_counters':fresh_counters} if later_clock else {}))
            physical_sample = final_capture.last_sample
            final_capture.ingest(endpoint, final_adapter.last_roster, sequence, drained, mark=ingest_mark)
            if later_clock:
                final_capture.last_sample = physical_sample
            advanced = sequence != stream.sequence or mark['epoch'] != anchor['epoch']
            counters_applied = False
            if fresh_counters is not None:
                counter_adapter = deepcopy(final_adapter)
                try:
                    counter_adapter.revise_terminal_counters(fresh_counters)
                except (AdapterError, ValueError, OverflowError) as exc:
                    counter_error = str(exc)
                else:
                    final_adapter = counter_adapter
                    final_capture.adapter = final_adapter
                    counters_applied = True
            if (advanced or counter_error is not None) and not counters_applied:
                # These are genuine later callbacks, not a fresh native total.
                final_adapter.statistics.invalidate_snapshots()
                final_adapter.types_current.clear()
            self.adapter, self.capture = final_adapter, final_capture
            self._last_event_mark = mark
            if not self._finish_at_verified_watermark(observation,
                    advanced_tail=drained if advanced else None,
                    fresh_counters=fresh_counters if later_clock and counters_applied else None):
                raise StreamGap('terminal tail does not reach the exact final source fence')
            self.capture.terminal_pending = False
            self.metadata['terminal_pending'] = False
            self.metadata['event_source_final_watermark'] = deepcopy(mark)
            self.metadata['final_counter_status'] = ('verified_at_final_watermark'
                if counters_applied or not advanced and counter_error is None else 'unknown')
            if counters_applied:
                self.metadata['native_counter_watermark'] = deepcopy(mark)
                self.metadata['terminal_counter_source'] = 'BattleController.Destroy.leave'
            if counter_error is not None:
                self.metadata['terminal_counter_error'] = counter_error
            self.metadata['event_source_prefix_complete'] = True
            self.metadata['terminal_ack_status'] = 'pending'
            return True
        except Exception as error:
            self.adapter, self.capture = previous_adapter, previous_capture
            self._last_event_mark = previous_mark
            self._close_event_gap('terminal tail rejected: ' + str(error))
            self.metadata['terminal_tail_error'] = str(error)
            return False

    def terminal_acknowledged(self, confirmed):
        """An accepted final prefix and a confirmed producer ACK are different facts."""
        if not self.metadata.get('event_source_prefix_complete'):
            return
        self.metadata['terminal_ack_status'] = 'confirmed' if confirmed else 'pending'
        self.event_status = 'finished' if confirmed else 'gap'
        self.event_error = None if confirmed else '终局事件确认待重试'
        for archive in self._archives:
            if archive['battle_id'] == self.battle_id:
                archive['metadata']['terminal_ack_status'] = self.metadata['terminal_ack_status']
                archive['event_status'], archive['event_error'] = self.event_status, self.event_error

    def _terminal_gap(self, reason):
        # Close unreliable coverage, but leave the endpoint pending until a
        # reliable terminal pair or confirmed departure supplies the boundary.
        self.adapter.on_gap()
        self._snapshot_open = False
        self._close_event_gap(reason)
        self.metadata['final_sample_error'] = reason

    def _merge_terminal_metadata(self, observation):
        if self.latest_sample is None or not observation.lifecycle:
            return
        identity = observation.lifecycle.get('battle')
        if identity and tuple(identity) == tuple(self.latest_sample.get('battle_identity', ())):
            self._merge_metadata({'battle_metadata': observation.lifecycle.get('metadata') or {}})

    @staticmethod
    def _source_attribution(observation, stream=None, *, capture=None):
        evidence = observation.events or {}
        through = evidence.get('sequence')
        if type(through) is not int:
            return {}
        sample = observation.sample
        drained = evidence.get('drain') or {}
        if stream is not None and stream.closed:
            stream = None
        after = stream.sequence if stream is not None else through
        contract = contract_for(sample=sample, descriptor=evidence.get('probe_contract') or drained.get('probe_contract'))
        if contract.bounded_reads_required:
            try:
                if _event_barrier(evidence['before'], sample, evidence['after'],
                                  contract=contract, capture=capture,
                                  evidence_window=evidence.get('ordinary_event_window')) != through:
                    return {}
                contract.validate_batch(sample, through, drained, stream=stream)
            except BarrierBusy:
                raise
            except (KeyError, StreamGap):
                return {}
        return source_attribution_batch(drained, after, through, sample=sample, mark=evidence.get('after'))

    def preflight_event_window(self, observation):
        evidence = observation.events or {}
        if (observation.sample is None or evidence.get('error') or
                not all(key in evidence for key in ('before', 'after', 'sequence'))):
            return
        try:
            _event_barrier(evidence['before'], observation.sample, evidence['after'],
                           contract=contract_for(sample=observation.sample, descriptor=evidence.get('probe_contract')),
                           capture=self.capture if observation.generation == self.generation else None,
                           evidence_window=evidence.get('ordinary_event_window'))
        except BarrierBusy as error:
            annotate_barrier_busy(error, 'consume_preflight', sample=observation.sample,
                                  before=evidence['before'], after=evidence['after'],
                                  anchor=observation.sample.get('autochess_snapshot_anchor'),
                                  cursor=(self.adapter.event_stream.sequence if self.adapter is not None
                                          and self.adapter.event_stream is not None else None))
            raise
        except (KeyError, StreamGap):
            # Preserve the established fatal/gap handling. This is not a
            # second validator and grants no acceptance of malformed evidence.
            return

    def _verify_closed_reset(self, observation):
        evidence = observation.events or {}
        supplied = 'closed_reset_prefix' in evidence
        drained = evidence.get('drain')
        point = drained.get('autochess_round_start') if isinstance(drained, dict) else None
        if not supplied and not (isinstance(point, dict) and point.get('version') == 3):
            return
        from event_probe import verified_scope_reset_tail_origin, verified_scope_successor_tail
        stream = self.adapter.event_stream if self.adapter is not None else None
        if (observation.kind != 'sample' or observation.generation <= self.generation or self.capture is None
                or not self.capture.closed or stream is None):
            if supplied:
                raise StreamGap('combat successor tail has no accepted owner')
            return
        cursor = _successor_tail_cursor(self.capture, stream)
        if supplied:
            verified_scope_successor_tail(self.capture.last_sample, self._last_event_mark,
                observation.sample, evidence, previous_sequence=stream.sequence,
                previous_cursor=cursor, closed_reset=True)
            return
        if type(point.get('sequence')) is int and point['sequence'] > stream.sequence:
            # A zero from the same reset lineage closes a clock domain, but the
            # cursor before it still needs the raw pages of the retired owner.
            try:
                verified_scope_reset_tail_origin(self.capture.last_sample, self._last_event_mark,
                    observation.sample, evidence, after=stream.sequence, previous_cursor=cursor)
            except StreamGap:
                return
            raise StreamGap('invalid retained reset combat tail')

    def _resolve_successor_head(self, observation):
        evidence = observation.events or {}
        if 'scope_successor_head' not in evidence:
            return observation
        receipt = getattr(self.capture, 'scope_successor_window', None) or {}
        held, head = receipt.get('head', (None, None))
        pause = evidence.get('capture_pause_tail') is True
        reference = (dict(sequence=head['sequence'], scope_successor_head=dict(
            version=1, observation=held.sequence, after=receipt['sequence'])) if head is not None else None)
        if reference is not None and pause:
            reference['capture_pause_tail'] = True
        if (held is None or observation.kind != 'sample' or observation.generation != held.generation + 1
                or self.sequence != held.sequence or observation.sequence != held.sequence + 1
                or self.capture.closed or self._archived or self._terminal_seen
                or self.preparing_generation is not None
                or observation.autochess_successor is not None or observation.round_reset is not None
                or observation.roster != held.roster or observation.lifecycle != held.lifecycle
                or not NativePcBinding._same(observation.sample, dict(held.sample,
                    session=f'{self.feed_id}:{observation.generation}'))
                or not NativePcBinding._same(evidence, reference)):
            raise StreamGap('retained successor head has no matching accepted tail')
        return replace(observation, events=dict(head, capture_pause_tail=True) if pause else head)

    def consume(self, observation, *, record_accepted_tail=None):
        if (observation.feed != self.feed_id or
                observation.sequence <= self.sequence or
                observation.generation < max(self.generation, self.preparing_generation or 0)):
            return False
        if observation.kind not in ('sample', 'terminal', 'gap', 'end', 'waiting', 'preparing', 'scope_unavailable'):
            raise ValueError('unknown observation kind')
        if not getattr(self, '_installing_generation', False):
            observation = self._resolve_successor_head(observation)
        if (not getattr(self, '_installing_generation', False)
                and (observation.kind == 'sample' or 'closed_reset_prefix' in (observation.events or {}))):
            self._verify_closed_reset(observation)
        if 'scope_successor_tail' in (observation.events or {}):
            from event_probe import verified_scope_successor_tail
            evidence = observation.events
            if (observation.generation != self.generation or self.capture is None
                    or self.capture.closed or self.event_status != 'recording'
                    or observation.kind != 'preparing'):
                raise StreamGap('combat successor tail has no accepted owner')
            tx = evidence['scope_successor_tail']
            if (tx['previous_sample'] != self.capture.last_sample or tx['accepted_mark'] != self._last_event_mark
                    or 'reset_origin' not in tx and not _autochess_successor_ends_round(
                        autochess_scene(self.capture.last_sample), autochess_scene(observation.sample))):
                raise StreamGap('combat successor tail changed its accepted owner')
            stream = self.adapter.event_stream
            cursor = _successor_tail_cursor(self.capture, stream)
            verified_scope_successor_tail(self.capture.last_sample, self._last_event_mark,
                observation.sample, evidence, previous_sequence=stream.sequence, previous_cursor=cursor)
            player_prefix_open = self.multiplayer is not None and self.multiplayer.recording_sequence is not None
            roster_matches = (isinstance(observation.roster, RosterSnapshot)
                              and type(observation.roster.frame) is int
                              and observation.roster.frame == observation.sample['frame'])
            if player_prefix_open and not roster_matches:
                raise CaptureRetry('旧尾事件等待同帧编队快照')
            # Stage every mutable reducer and receipt index. EventReceipts
            # shares only already-detached, read-only history across the fork.
            memo = {id(self.capture.observer): self.capture.observer}
            adapter, capture, multiplayer = deepcopy((self.adapter, self.capture, self.multiplayer), memo)
            capture.adapter = adapter
            capture.ingest(observation.sample, observation.roster, evidence['sequence'], evidence['drain'],
                           mark=evidence['after'], successor_tail=evidence)
            if player_prefix_open:
                multiplayer.consume(observation.sample, observation.roster, evidence['sequence'], evidence['drain'],
                    mark=evidence['after'], round_id=self.battle_id, return_result=False, successor_tail=evidence)
            if capture.closed or adapter.event_stream.sequence != evidence['sequence']:
                raise StreamGap('old tail was not accepted by the basic event stream')
            updates = dict(adapter=adapter, capture=capture, multiplayer=multiplayer,
                _last_event_mark=deepcopy(evidence['after']), sequence=observation.sequence,
                state='preparing', connection='connected', reason=observation.reason,
                metadata=dict(self.metadata, final_counter_status='unknown',
                              scope_successor_tail_through=evidence['sequence']))
            if evidence.get('capture_pause_tail') is True:
                # Pause also refreshes the published snapshot and player view.
                paused = copy(self)
                paused.__dict__.update(updates)
                if self.latest_sample is not None:
                    paused.latest_sample = self.latest_sample.copy()
                paused._mark_capture_pause_coverage()
                updates.update(latest_sample=paused.latest_sample, multiplayer_error=paused.multiplayer_error)
            if player_prefix_open and multiplayer.recording_sequence != evidence['sequence']:
                raise StreamGap('old tail was not accepted by the active player projection')
            try:
                head = retained_successor_head(observation.sample, evidence) if roster_matches else None
                if head is not None:
                    # Only the accepted tail supplies this input. The next record
                    # can reference it but cannot substitute a later catalog.
                    if 'enemy_rank_catalog' in evidence:
                        head['enemy_rank_catalog'] = evidence['enemy_rank_catalog']
                    capture.scope_successor_window['head'] = deepcopy((replace(observation, events=None), head))
            except MemoryError:
                # An optional retained window may be much larger than the proved old tail.
                pass
            if record_accepted_tail is not None:
                record_accepted_tail(observation)
            self.__dict__.update(updates)
            return True
        self.preflight_event_window(observation)
        if ((observation.events or {}).get('capture_pause_tail') is True
                and observation.kind not in ('sample', 'terminal')):
            raise ValueError('pause tail has no normal observation proof')
        if observation.kind == 'scope_unavailable':
            self._multiplayer_call('invalidate_presence')
            if observation.generation > self.generation:
                self._archive('new_battle')
                self.preparing_generation = observation.generation
            # A retry within the same generation can still fill the event
            # prefix. Keep its acknowledgment and coverage at the last mark.
            self.state = 'frozen' if self.adapter is not None else 'waiting'
            self.connection = 'connected'
            self.reason = observation.reason
        elif observation.kind == 'preparing':
            if observation.generation <= self.generation:
                return False
            self._archive('new_battle', successor=observation)
            self.preparing_generation = observation.generation
            self.state = 'preparing'
            self.connection = 'connected'
            self.reason = observation.reason
        elif observation.kind == 'sample':
            if 'partial_scope_prefix' in (observation.events or {}):
                stream = self.adapter.event_stream if self.adapter is not None else None
                if stream is None:
                    accepted_sequence = self.capture_segment_queue_floor
                else:
                    accepted_sequence = stream.sequence if observation.generation > self.generation else None
                if accepted_sequence is None:
                    raise StreamGap('partial scope prefix requires an uninitialized event stream and its accepted cursor')
                # Bind the journal's claimed owner before archiving this generation.
                accepted_owner = dict(sample=self.capture.last_sample if self.capture is not None else None,
                                      mark=self._last_event_mark)
                if 'scope_successor_head' in observation.events:
                    receipt = getattr(self.capture, 'scope_successor_window', None) or {}
                    held, head = receipt.get('head', (None, None))
                    if (held is None or receipt['sequence'] != accepted_sequence
                            or head['partial_scope_prefix'] is not observation.events['partial_scope_prefix']):
                        raise StreamGap('retained successor head has no matching accepted tail')
                    tx = head['partial_scope_prefix']
                    checked = verified_partial_scope_prefix(observation.sample, head,
                        previous_sequence=tx['after'], accepted_owner=tx['previous'])
                    if checked['old_through'] != accepted_sequence:
                        raise StreamGap('retained successor head does not follow the accepted split')
                else:
                    verified_partial_scope_prefix(observation.sample, observation.events,
                                                  previous_sequence=accepted_sequence, accepted_owner=accepted_owner)
            pending_fields = {'pending_scope_start', 'pending_scope_exit', 'pending_scope_end',
                              'pending_scope_superseded'} & (observation.events or {}).keys()
            if pending_fields and observation.generation <= self.generation:
                raise StreamGap('pending scope transaction cannot reinitialize an established generation')
            if (len(pending_fields & {'pending_scope_exit', 'pending_scope_end', 'pending_scope_superseded'}) > 1
                    or 'pending_scope_superseded' in pending_fields and 'pending_scope_start' in pending_fields):
                raise StreamGap('conflicting pending scope handoff transactions')
            pending_exit = (observation.events or {}).get('pending_scope_exit')
            pending_end = (observation.events or {}).get('pending_scope_end')
            if pending_end is not None:
                if (not isinstance(pending_end, dict)
                        or set(pending_end) != {'version', 'reason', 'lifecycle', 'terminal_evidence'}
                        or type(pending_end.get('version')) is not int or pending_end['version'] != 1
                        or pending_end['reason'] != observation.reason
                        or pending_end['lifecycle'] != observation.lifecycle
                        or not isinstance(pending_end['terminal_evidence'], dict)):
                    raise StreamGap('invalid pending scope interrupted-end transaction')
                life = observation.lifecycle
                reason = pending_end['reason']
                valid_end = (
                    reason == 'process_changed' and life is None
                    or isinstance(life, dict) and (
                        reason == 'battle_absent' and life.get('battle') is None
                        or reason == 'battle_initializing' and type(life.get('state')) is int and life['state'] in (0, 1)
                        or reason in ('finished', 'replaced') and (life.get('state') == 3
                            or life.get('transiting') is True and life.get('target') == 'battle_finish')))
                start = (observation.events or {}).get('pending_scope_start')
                if not valid_end or not isinstance(start, dict) or start.get('pages') != []:
                    raise StreamGap('pending scope end lacks its original lifecycle departure')
                pending_scope_anchor(observation.sample, observation.events, observation.roster.frame,
                                     allow_epoch_advance=True)
            superseded = (observation.events or {}).get('pending_scope_superseded')
            if superseded is not None:
                if (not isinstance(superseded, dict)
                        or set(superseded) != {'version', 'anchor', 'latest', 'successor', 'mode'}
                        or type(superseded.get('version')) is not int or superseded['version'] != 1
                        or superseded['mode'] not in ('reset', 'scope_end')
                        or _verified_pending_empty_handoff(superseded['anchor'], superseded['latest'], superseded['successor']) != superseded['mode']
                        or pending_scope_successor(observation.sample, observation.events) != superseded['successor']):
                    raise StreamGap('invalid pending scope supersession transaction')
                previous_stream = self.adapter.event_stream if self.adapter is not None else None
                expected = previous_stream.sequence if previous_stream is not None else 0
                if superseded['anchor']['sequence'] != expected:
                    raise StreamGap('pending scope supersession changed its accepted cursor')
            if pending_exit is not None:
                if (not isinstance(pending_exit, dict) or set(pending_exit) != {'version', 'successor', 'next_generation'}
                        or type(pending_exit.get('version')) is not int or pending_exit['version'] != 1
                        or type(pending_exit['next_generation']) is not int
                        or pending_exit['next_generation'] != observation.generation + 1):
                    raise StreamGap('invalid pending zero-output scope exit transaction')
                start = (observation.events or {}).get('pending_scope_start')
                if not isinstance(start, dict) or start.get('pages') != []:
                    raise StreamGap('pending empty scope exit contains an unexpected event prefix')
                latest = pending_scope_anchor(observation.sample, observation.events, observation.roster.frame,
                                              allow_epoch_advance=True)
                if _verified_pending_empty_handoff(start['anchor'], latest, pending_exit['successor']) != 'scope_end':
                    raise StreamGap('pending scope exit cannot discard a reset fragment')
            if observation.generation <= 0 or observation.sample['session'] != f'{self.feed_id}:{observation.generation}':
                raise ValueError('sample does not match its observation generation')
            if observation.generation == self.generation and (
                    self._archived or self._terminal_seen or (self.adapter is not None and
                                       self.adapter.statistics.end_time is not None)):
                return False
            # A guarded new generation retires the old battle even if the new
            # roster cannot yet be mapped. Keep the old adapter for display;
            # its independent archive copy cannot be lost with the new sample.
            event_observation = observation
            if observation.generation > self.generation:
                segment_reason = self.capture_segment_reason
                if (self.capture_segment_native_session is not None
                        and self.capture_segment_native_session != observation.sample.get('native_session')):
                    # The battle changed while the replacement was starting.
                    segment_reason = self.capture_segment_reason = None
                self.capture_segment_native_session = None
                previous_stream = self.adapter.event_stream if self.adapter is not None else None
                rejected_pending = getattr(self.capture, 'rejected_pending_prefix', None)
                pending_bootstrap = (None if segment_reason else verified_pending_scope_start(
                    observation.sample, observation.events,
                    previous_sequence=previous_stream.sequence if previous_stream is not None else None))
                if not getattr(self, '_installing_generation', False):
                    # Build the entire generation with the existing consumer,
                    # while the authoritative old battle remains untouched.
                    # The candidate only reads the old stream/settlement scope;
                    # installation below creates fresh reducers and metadata.
                    candidate = object.__new__(type(self))
                    candidate.__dict__ = self.__dict__.copy()
                    candidate._archives = deque()
                    candidate._archived = True
                    candidate._installing_generation = True
                    try:
                        consumed = candidate.consume(observation)
                    except (MappingUnavailable, BarrierBusy, CaptureRetry, FrameMismatch) as error:
                        # This short-lived receipt proves entry into the already
                        # validated installation, not acceptance of its events.
                        error._generation_install_retry = (self, observation)
                        raise
                    if consumed:
                        if 'scope_successor_head' in (observation.events or {}):
                            stream = candidate.adapter.event_stream
                            if (candidate.event_status != 'recording' or stream is None
                                    or stream.sequence != observation.events['sequence']
                                    or candidate.multiplayer is None or candidate.multiplayer_error is not None
                                    or candidate.multiplayer._sequence != stream.sequence):
                                raise StreamGap('retained successor head was not reduced by both consumers')
                        self._archive('new_battle', successor=observation)
                        archives = self._archives
                        archives.extend(candidate._archives)
                        installed = candidate.__dict__.copy()
                        installed.pop('_installing_generation', None)
                        installed['_archives'] = archives
                        self.__dict__.update(installed)
                    return consumed
                self._archive('new_battle', successor=observation)
                if self.latest_sample is not None:
                    if previous_stream is not None:
                        self._previous_event_watermark = previous_stream.sequence
                        self.capture_segment_queue_floor = None
                    previous_guard = self.latest_sample.get('native_window_guard') or {}
                    current_guard = observation.sample.get('native_window_guard') or {}
                    previous_process = tuple(previous_guard.get('process_instance_before') or ())
                    current_process = tuple(current_guard.get('process_instance_before') or ())
                    if previous_process and current_process and previous_process != current_process:
                        self._previous_event_watermark = self.capture_segment_queue_floor = None
                previous_multiplayer = self.multiplayer
                bootstrap = pending_bootstrap
                bootstrap_error = None
                if (not segment_reason and bootstrap is None and observation.events
                        and isinstance(observation.events.get('drain'), dict)):
                    try:
                        bootstrap = verified_autochess_round_start(observation.sample,
                            observation.events['drain'], observation.events.get('after'))
                    except BarrierBusy:
                        raise
                    except StreamGap as exc:
                        # Keep the independent current snapshot, but never ACK
                        # an advertised historical prefix whose proof failed.
                        bootstrap_error = str(exc)
                # Sessions alone selects generation retirement. The reducer
                # must not silently finish/restart on a malformed same-generation
                # sample or an unannounced clock reset.
                adapter = BattleStatisticsAdapter(lifecycle_managed=True)
                if bootstrap is not None:
                    zero_sample, zero_mark, zero_drain, replay_drain = bootstrap
                    zero_roster = RosterSnapshot(zero_sample['frame'])
                    adapter.update(zero_sample, zero_roster)
                else:
                    adapter.update(observation.sample, observation.roster,
                                   **self._source_attribution(observation))
                # Bind once per generation, before consuming a retained opening
                # or installing player projections. Missing on older captures.
                if ('enemy_rank_catalog' in (observation.events or {})
                        and atomic_hp_settlement_capability(observation.events.get('drain')) == 8):
                    catalog = observation.events['enemy_rank_catalog']
                    adapter.statistics.enemy_rank_catalog = catalog if valid_rank_catalog(catalog) else 'unavailable'
                self.adapter = adapter
                self.capture = LiveEventCapture(None)
                self.capture.adapter = adapter
                if rejected_pending is not None:
                    self.capture.rejected_pending_prefix = rejected_pending
                self.event_status, self.event_error = 'unavailable', None
                self.generation = observation.generation
                self.preparing_generation = None
                self.battle_id = observation.sample['session']
                self._archived = False
                self._terminal_seen = False
                self._last_event_mark = None
                self.multiplayer = None
                if (previous_multiplayer is not None and observation.events
                        and isinstance(observation.events.get('drain'), dict)):
                    from multiplayer_battle import MultiplayerBattleStatistics
                    self.multiplayer = MultiplayerBattleStatistics(
                        enemy_rank_catalog=self.adapter.statistics.enemy_rank_catalog)
                    self.multiplayer.inherit_settlement_scopes(previous_multiplayer, observation.sample)
                self.multiplayer_error = None
                self.metadata = self._metadata(observation.sample)
                if segment_reason:
                    self.metadata['capture_segment'] = dict(reason=segment_reason, complete=False)
                    if self.capture_segment_opening_queue_gap is not None:
                        self.metadata['capture_segment']['opening_queue_gap'] = self.capture_segment_opening_queue_gap
                    self.adapter.statistics.event_coverage_broken = True
                    self.capture_segment_reason = None
                    self.capture_segment_opening_queue_gap = None
                self.snapshot_intervals = []
                self._snapshot_open = False
                if bootstrap is not None:
                    zero_observation = replace(observation, sample=zero_sample, roster=zero_roster,
                        events=dict(before=(observation.events['pending_scope_start']['anchor']['before']
                                            if pending_bootstrap is not None else zero_mark), after=zero_mark,
                                    sequence=zero_mark['sequence'], drain=zero_drain))
                    self._events(zero_observation)
                    adapter.update(observation.sample, observation.roster)
                    event_observation = replace(observation,
                        events=dict(observation.events, drain=replay_drain))
                elif bootstrap_error is not None:
                    event_observation = replace(observation, events={'error': bootstrap_error})
            else:
                self.adapter.update(observation.sample, observation.roster,
                                    **self._source_attribution(observation, self.adapter.event_stream,
                                                              capture=self.capture))
                self._merge_metadata(observation.sample)
            self._events(event_observation)
            self.latest_sample = deepcopy(observation.sample)
            self._retain_multiplayer()
            self._snapshot_accepted()
            self.state = 'playing'
            self.connection = 'connected'
            self.reason = ''
            if pending_exit is not None:
                # Preserve the real late zero-output scope. The existing strict
                # zero-origin/terminal-body rules still decide completeness.
                self._archive('pending_scope_exit')
                self.preparing_generation = pending_exit['next_generation']
                self.state, self.reason = 'preparing', 'pending_scope_exit'
            elif pending_end is not None:
                # This endpoint proves the observed empty interval only. An absent
                # or changed source cannot certify an unread terminal prefix.
                self._archive(pending_end['reason'])
                self.preparing_generation = None
                self.state, self.reason = 'ended', pending_end['reason']
                self.connection = 'disconnected' if pending_end['reason'] == 'process_changed' else 'connected'
        elif observation.kind == 'terminal':
            if (observation.generation != self.generation or self.adapter is None
                    or self._archived):
                return False
            self._terminal_seen = True
            self._merge_terminal_metadata(observation)
            self._terminal_update(observation)
            self.state = 'finalizing'
            self.connection = 'connected'
        elif observation.kind == 'end':
            if self.preparing_generation is not None and observation.generation == self.preparing_generation:
                self.preparing_generation = None
                self.state = 'ended' if self.adapter is not None else 'waiting'
                self.reason = observation.reason
            elif observation.generation != self.generation:
                return False
            else:
                if not self._archived and observation.reason == 'finished':
                    self._merge_terminal_metadata(observation)
                if not self._archived:
                    self._terminal_tail(observation)
                if observation.sample is not None and not self._archived:
                    self._terminal_update(observation)
                if (self.adapter is not None and self.adapter.statistics.end_time is None and
                        not self._finish_at_verified_watermark(observation)):
                    # Preserve native totals and close events at their last watermark.
                    self._close_unverified_event_end()
                    self.adapter.on_end()
                self._archive(observation.reason)
            self.connection = 'disconnected' if observation.reason == 'process_changed' else 'connected'
        elif observation.kind == 'gap':
            self.freeze(observation.reason)
            if observation.reason == 'event_source_failed' and self._terminal_seen:
                # A known endpoint with an irrecoverable event source cannot
                # supply its final fence. Preserve this gap handoff in replay.
                self._archive(observation.reason)
        else:
            self.connection = 'disconnected' if observation.reason == 'process_changed' else 'connected'
        if ((observation.events or {}).get('capture_pause_tail') is True and self.adapter is not None
                and observation.generation == self.generation):
            self._mark_capture_pause_coverage()
        window = getattr(self.capture, 'scope_successor_window', None)
        if window is not None:
            window.pop('head', None)
        self.sequence = observation.sequence
        return True

    def live(self):
        result = dict(battle_id=self.battle_id, state=self.state,
                      connection=self.connection, reason=self.reason,
                      metadata=self.metadata,
                      event_status=self.event_status, event_error=self.event_error,
                      statistics=self.adapter.result() if self.adapter else None)
        if self.multiplayer is not None:
            result['multiplayer'] = self._multiplayer_result()
        return deepcopy(result)

    def pop_archives(self, *, pending_terminal=None):
        # _archive already detached the complete record from live state.
        # An unresolved ACK can still revise its exact final-prefix record.
        # Keep that record here until confirmation or cancellation, rather
        # than saving an immutable pending version before its result arrives.
        if pending_terminal is not None:
            battle_id, final = pending_terminal
            ready, retained = deque(), deque()
            for archive in self._archives:
                metadata = archive['metadata']
                if (archive['battle_id'] == battle_id
                        and metadata.get('terminal_ack_status') == 'pending'
                        and metadata.get('event_source_final_watermark') == final):
                    retained.append(archive)
                else:
                    ready.append(archive)
            self._archives = retained
            return ready
        # Transfer ownership of the list and its records to the caller.
        archives = self._archives
        self._archives = []
        return archives


class BattleView:
    """A GUI history selection never changes the shared live/HUD selection."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.selected = None

    def show_history(self, record):
        self.selected = deepcopy(record)

    def show_live(self):
        self.selected = None

    def gui(self):
        return deepcopy(self.selected) if self.selected is not None else self.sessions.live()

    def hud(self):
        return self.sessions.live()


class BattleRuntime:
    """Shared collector/statistics path for GUI, HUD and history storage."""

    def __init__(self):
        self.feed = BattleFeed()
        self.sessions = BattleSessions(self.feed.id)
        self.view = BattleView(self.sessions)
        # Frozen handoffs outlive the transport session during in-process rescans.
        self.pending_history = deque()
        # CollectionSession may be rebuilt on rescan. Retain the one-shot
        # automatic replacement budget for each process birth across sessions.
        self.pc_publication_restarts = set()
        self.record = lambda observation: None
        self.record_terminal_ack = None
        self._pending_event_ack = None
        self._accepted_event_observer = None
        self._successor_head_source = None

    def _release_successor_head(self):
        window = getattr(self.sessions.capture, 'scope_successor_window', None)
        if window is not None:
            window.pop('head', None)
        self._successor_head_source = None

    @staticmethod
    def _successor_source(collector, observer):
        from collector import collector_process
        try:
            options = getattr(observer, '_mark_options', None)
            return (collector, observer, probe_cursor_lifetime(observer),
                    tuple(collector_process(collector).process_instance),
                    getattr(observer, '_capture_control_revision', None),
                    getattr(observer, '_capture_control_generation', None),
                    getattr(observer, 'capture_paused', False),
                    tuple(sorted(options().items())) if callable(options) else None)
        except (AttributeError, TypeError, KeyError, ValueError, RuntimeError, OSError):
            return None

    def _terminal_acknowledged(self, confirmed):
        self.sessions.terminal_acknowledged(confirmed)
        # A zero-length terminal window can reuse a confirmed prefix without
        # an RPC. Record the owner's decision separately from transport replies.
        record = self.record_terminal_ack
        if record is not None:
            sessions = self.sessions
            final = sessions.metadata.get('event_source_final_watermark')
            if isinstance(final, dict) and sessions.metadata.get('event_source_prefix_complete') is True:
                record(dict(version=1, feed=sessions.feed_id, generation=sessions.generation,
                            observation=sessions.sequence, through=final.get('sequence'), confirmed=confirmed))

    @property
    def pending_terminal_archive(self):
        pending = self._pending_event_ack
        if (pending is not None and pending[3] is not None
                and self.sessions.metadata.get('terminal_ack_status') == 'pending'
                and self.sessions.metadata.get('event_source_prefix_complete') is True
                and self.sessions.metadata.get('event_source_final_watermark') == pending[3]):
            from event_probe import ReceiptAckOwner, ObserverStatus
            observer = pending[0]
            if (getattr(observer, 'status', None) != ObserverStatus.READY
                    or probe_cursor_lifetime(observer) is not pending[4]
                    or getattr(observer, '_ack_error', None) is not None):
                return None
            if isinstance(observer, ReceiptAckOwner):
                if (len(pending) < 6 or not observer.can_retry_accepted_terminal_ack(
                        pending[1], pending[3], pending[5])):
                    return None
            else:
                from native_pc.native_hook_source import NativeHookEventProbe
                if (not isinstance(observer, NativeHookEventProbe)
                        or not (observer.has_live_owned_transport()
                                or observer.can_retry_owned_ack(pending[1]))):
                    return None
            return self.sessions.battle_id, pending[3]
        return None

    def _retry_accepted_event_ack(self, observer):
        """Retry only an already-ingested prefix on its authorized source."""
        pending = self._pending_event_ack
        if (pending is None or len(pending) < 5 or pending[0] is not observer
                or probe_cursor_lifetime(observer) is not pending[4]):
            return None
        from event_probe import ReceiptAckOwner
        final = pending[3]
        if final is not None:
            if (self.sessions.metadata.get('event_source_prefix_complete') is not True
                    or self.sessions.metadata.get('event_source_final_watermark') != final):
                return None
        if isinstance(observer, ReceiptAckOwner):
            if len(pending) < 6 or pending[5] is None:
                return None
            confirmed = (observer.retry_accepted_ack(pending[1], pending[5]) if final is None
                         else observer.retry_accepted_terminal_ack(pending[1], final, pending[5]))
        else:
            from native_pc.native_hook_source import NativeHookEventProbe
            sample = self.sessions.latest_sample or {}
            if (not isinstance(observer, NativeHookEventProbe) or not observer.can_retry_owned_ack(pending[1])
                    or pending[2] != contract_for(observer, sample).ack_scope(sample, self.sessions.generation)):
                return None
            confirmed = acknowledge_event_batch(observer, pending[1])
        if confirmed is True and self._pending_event_ack is pending:
            if final is not None:
                self._terminal_acknowledged(True)
            self._pending_event_ack = None
        return confirmed

    def settle_event_ack(self, observer):
        """Confirm only the previously admitted prefix before a control boundary."""
        pending = self._pending_event_ack
        if pending is None:
            return True
        confirmed = self._retry_accepted_event_ack(observer)
        if confirmed is not None:
            return confirmed
        if (pending[0] is not observer or len(pending) < 5
                or probe_cursor_lifetime(observer) is not pending[4]):
            raise CaptureRetry('事件确认仍属于旧观察器，不能切换采集片段')
        sample = self.sessions.latest_sample or {}
        contract = contract_for(observer, sample)
        if pending[2] != contract.ack_scope(sample, self.sessions.generation):
            raise CaptureRetry('事件确认仍属于旧战局，不能切换采集片段')
        if contract.ack_mark_required:
            final = pending[3]
            if final is not None:
                checked = observer.read_terminal_tail(pending[1])
                valid = checked.get('after') == final and checked.get('sequence') == pending[1]
            else:
                valid = contract.validate_ack_mark(sample, _observer_mark(observer), pending[1])
            if not valid:
                raise CaptureRetry('原事件前缀尚未取得同源确认')
        confirmed = acknowledge_event_batch(observer, pending[1])
        if confirmed:
            if pending[3] is not None:
                self._terminal_acknowledged(True)
            self._pending_event_ack = None
        return bool(confirmed)

    def control_tail_ready(self, sequence):
        if self.sessions.adapter is None:
            return True  # No earlier host observation segment exists.
        capture = self.sessions.capture
        stream = self.sessions.adapter.event_stream
        return (stream is not None and stream.sequence >= sequence
                and self._pending_event_ack is None and not capture.closed)

    def poll_control_tail(self, collector, observer, sequence, generation, source_owner=None, cursor_lifetime=None):
        """Consume the bounded source prefix through normal scope owners before pausing."""
        if (type(sequence) is not int or sequence < 0
                or source_owner is not None and observer is not source_owner):
            raise StreamGap('event capture control source changed')
        if cursor_lifetime is not None:
            check_cursor_lifetime(observer, cursor_lifetime)
        # A control target is not permission to bypass an existing ACK receipt.
        ack_ready = self.settle_event_ack(observer)
        pending = self._pending_event_ack
        stream = self.sessions.adapter.event_stream if self.sessions.adapter is not None else None
        snapshot_only = (not ack_ready and pending is not None and pending[1] == sequence
                         and stream is not None and stream.sequence >= sequence)
        if not ack_ready and not snapshot_only:
            raise CaptureRetry('accepted event prefix acknowledgement is pending before pause')
        observation = self._acquire(collector, observer, event_sequence_limit=sequence)
        evidence = self.sessions._resolve_successor_head(observation).events or {}
        typed_tail = 'scope_successor_tail' in evidence
        if snapshot_only and (observation.generation != self.sessions.generation
                or evidence.get('sequence') != pending[1]):
            raise CaptureRetry('unconfirmed pause prefix cannot transfer to another battle')
        if (observation.kind not in ('sample', 'terminal') and not (observation.kind == 'preparing' and typed_tail)
                or type(evidence.get('sequence')) is not int or evidence['sequence'] > sequence
                or not isinstance(evidence.get('drain'), dict)):
            raise CaptureRetry('暂停前事件尾部尚无合法的同源归约，保留原输入与队列')
        if cursor_lifetime is not None:
            check_cursor_lifetime(observer, cursor_lifetime)
        # This marker only lowers coverage. Sessions still validates every old
        # tail/new origin/partial prefix and performs its own atomic install.
        observation = replace(observation, events=dict(observation.events, capture_pause_tail=True))
        consumed = self._consume(observation)
        self._acknowledge_observation(observation, observer, consumed)
        return observation

    def begin_capture_segment(self, reason):
        """Seal an observation fragment without inventing a new native battle."""
        if self._pending_event_ack is not None:
            raise CaptureRetry('原事件前缀尚未确认，不能切换采集片段')
        rejected = getattr(self.sessions.capture, 'rejected_pending_prefix', None)
        if rejected is not None:
            accepted = self._accepted_event_observer
            accepted_replacement = (
                accepted is not None and len(accepted) > 2
                and accepted[1] == self.sessions.generation
                and probe_cursor_lifetime(accepted[0]) is accepted[2]
                and (accepted[0] is not rejected.observer
                     or accepted[2] is not rejected.cursor_lifetime)
                and not self.sessions.capture.closed
                and self.sessions.event_status in ('recording', 'finished'))
            if not accepted_replacement:
                raise CaptureRetry('被拒绝的旧事件前缀尚未处理，不能切换采集片段')
        return self._switch_capture_segment(reason)

    def begin_observer_recovery_segment(self, *, native_pc=False):
        """Seal a lost producer's partial coverage after retiring all its rights."""
        if self._pending_event_ack is not None or self._accepted_event_observer is not None:
            raise RuntimeError('旧观察器仍持有逐次事件')
        return self._switch_capture_segment('pc_observer_reconnected' if native_pc else 'mumu_observer_reconnected')

    def begin_queue_recovery_segment(self, observer, previous_cursor, receipt):
        """Close an overflowed cursor after its producer confirmed a new queue."""
        cursor = probe_cursor_lifetime(observer)
        if cursor is None or previous_cursor is None or cursor is previous_cursor:
            raise RuntimeError('原生事件队列恢复未切换游标')
        self.observer_retired(observer)
        gap = self.sessions.queue_recovery_gap(receipt)
        boundary = self._switch_capture_segment('native_event_queue_reset', queue_reset=receipt, queue_gap=gap)
        if gap is not None:
            boundary['queue_gap'] = gap
        self.feed._queue_reset_origin = (observer, cursor, receipt['sequence'])
        return boundary

    def _switch_capture_segment(self, reason, *, queue_reset=None, queue_gap=None):
        previous_feed = self.feed.id
        # Only the host observation namespace changes. Acquired game identities
        # remain untouched, and the existing durable history queue retains ownership.
        feed = BattleFeed()
        sessions = self.sessions.next_capture_segment(reason, feed.id, queue_reset=queue_reset, queue_gap=queue_gap)
        self._release_successor_head()
        self.feed, self.sessions = feed, sessions
        self.view = BattleView(self.sessions)
        self._accepted_event_observer = None
        return dict(reason=reason, previous_feed=previous_feed, feed=self.feed.id)

    def _retire_old_scope_on_install_retry(self, error, observation):
        receipt = getattr(error, '_generation_install_retry', None)
        if hasattr(error, '_generation_install_retry'):
            del error._generation_install_retry
        sessions = self.sessions
        if (not isinstance(receipt, tuple) or len(receipt) != 2
                or receipt[0] is not sessions or receipt[1] is not observation
                or observation.kind != 'sample' or observation.generation <= sessions.generation
                or sessions.adapter is None or sessions._archived):
            return
        # The guarded successor independently retires the old scope. Its new
        # reducers and event prefix remain uncommitted until a complete retry.
        retirement = replace(observation, kind='preparing', events=None,
                             reason='awaiting_generation_install')
        self._consume(retirement)

    @timed('event_consume')
    def _consume(self, observation):
        # Reject an invalid live handoff before journaling it as a consumable
        # observation; replay must not accept a prefix the live owner rejected.
        receipt = self.feed._emitted_cursor
        if receipt is not None and receipt[0] == observation.sequence and receipt[1] is not None:
            check_cursor_lifetime(receipt[1], receipt[2])
        self.sessions.preflight_event_window(observation)
        installing = observation.kind == 'sample' and observation.generation > self.sessions.generation
        old_tail = 'scope_successor_tail' in (observation.events or {})
        if not installing and not old_tail:
            # Existing prefixes, especially terminal tails, retain their
            # journal -> consume -> ACK ordering.
            self.record(observation)
        try:
            # A tail is validated on isolated reducers. Journal it after both
            # accept, while the published owner and producer ACK are unchanged.
            if old_tail:
                consumed = self.sessions.consume(observation, record_accepted_tail=self.record)
            else:
                consumed = self.sessions.consume(observation)
            if installing:
                # A retried new generation has not committed this observation.
                # Recording it earlier lets replay install a generation that
                # live rolled back, then reject its real pending-start retry.
                self.record(observation)
            if consumed and 'scope_successor_head' in (observation.events or {}):
                self.sessions.capture.scope_successor_head_through = observation.events['sequence']
                self.feed.generation = observation.generation
                self.feed.frame = observation.sample['frame']
                self.feed.clock = observation.sample['game_time']
                self.feed.autochess_identity = deepcopy(observation.sample['autochess_context']['identity'])
                self._successor_head_source = None
            if consumed and self.sessions._last_event_mark is not None:
                self.feed._queue_reset_origin = None
            pending = self.feed._pending_scope
            evidence = observation.events or {}
            rejected = getattr(self.sessions.capture, 'rejected_pending_prefix', None)
            superseded = evidence.get('pending_scope_superseded')
            if (consumed and isinstance(rejected, _RejectedPendingPrefix)
                    and rejected.departure is not None and isinstance(superseded, dict)
                    and (superseded['anchor'], superseded['latest']) == rejected.departure
                    and self.sessions.event_status == 'recording'
                    and not self.sessions.capture.closed):
                # Sessions accepted the original empty interval and its strict
                # successor proof. A failed candidate must retain the seal.
                del self.sessions.capture.rejected_pending_prefix
            if consumed and pending is not None and ('pending_scope_start' in evidence or 'pending_scope_superseded' in evidence):
                stream = self.sessions.adapter.event_stream if self.sessions.adapter is not None else None
                if (stream is not None and stream.sequence == evidence['sequence']
                        and stream.frame == observation.sample['frame']
                        and (not self.sessions.capture.closed or 'pending_scope_exit' in evidence
                             or 'pending_scope_end' in evidence)):
                    if 'pending_scope_end' in evidence:
                        # The last empty endpoint is not proof about records
                        # produced after it. Preserve that unresolved departure
                        # across new baselines, with an explicitly unknown tail.
                        self.sessions.capture.rejected_pending_prefix = _RejectedPendingPrefix(
                            observer=pending['observer'], cursor_lifetime=pending['cursor_lifetime'],
                            generation=observation.generation, through=None,
                            anchor_sequence=pending['anchor']['sequence'],
                            departure=(deepcopy(pending['anchor']), deepcopy(pending['latest'])))
                    self.feed._pending_scope = None
                elif ('pending_scope_start' in evidence
                        and observation.generation == pending['generation']
                        and evidence['pending_scope_start']['anchor'] == pending['anchor']
                        and observation.generation == self.sessions.generation
                        and self.sessions.capture is not None and self.sessions.capture.closed
                        and self.sessions.event_status == 'gap'):
                    # The validated transaction established this generation,
                    # but its event coverage was terminally rejected. Retire
                    # only the host handoff; raw source records remain unacked.
                    # Replaying it next poll would reinitialize the generation.
                    self.sessions.capture.rejected_pending_prefix = _RejectedPendingPrefix(
                        observer=pending['observer'], cursor_lifetime=pending['cursor_lifetime'],
                        generation=observation.generation, through=evidence['sequence'],
                        anchor_sequence=pending['anchor']['sequence'])
                    self.feed._pending_scope = None
            return consumed
        except MappingUnavailable as exc:
            self._retire_old_scope_on_install_retry(exc, observation)
            # The native battle and event attachment remain valid while
            # ownership settles. Preserve the queue and the last good view.
            raise MappingRetry(str(exc), observation) from exc
        except (BarrierBusy, CaptureRetry, FrameMismatch) as error:
            self._retire_old_scope_on_install_retry(error, observation)
            raise

    @timed('capture_acquire')
    def _acquire(self, collector, observer, *, event_sequence_limit=None):
        pending = self.feed._pending_scope
        if pending is not None and observer is not None and observer is not pending['observer']:
            # A replacement source cannot certify the retired source's anchor.
            # Absence alone is not retirement: a temporary snapshot-only read
            # must retain the owned prefix for the original source to return.
            self.observer_retired(pending['observer'])
        published_observer = None
        accepted = self._accepted_event_observer
        if (accepted is not None and accepted[1] == self.sessions.generation
                and accepted[0] is observer and len(accepted) > 2
                and probe_cursor_lifetime(observer) is not accepted[2]):
            self.feed._cancel_sampling_transaction()
            self._release_successor_head()
            check_cursor_lifetime(observer, accepted[2], phase='accepted_before_acquisition')
        if (accepted is not None and accepted[1] == self.sessions.generation
                and (len(accepted) < 3 or probe_cursor_lifetime(accepted[0]) is accepted[2])):
            published_observer = accepted[0]
        window = getattr(self.sessions.capture, 'scope_successor_window', None) or {}
        head = window.get('head')
        source = self._successor_head_source
        if head is not None:
            held, evidence = head
            if (source is not None and observer is published_observer and not self.sessions.capture.closed
                    and self.sessions.sequence == held.sequence
                    and held.sequence <= self.feed.sequence <= held.sequence + 1
                    and self._successor_source(collector, observer) == source):
                if self._pending_event_ack is not None:
                    raise CaptureRetry('retained successor head awaits acknowledged old tail')
                if event_sequence_limit is not None and evidence['sequence'] > event_sequence_limit:
                    raise StreamGap('event capture control target precedes the retained successor prefix')
                self.feed._acquiring_cursor = observer, source[2]
                self.feed.current_lifecycle = held.lifecycle
                sample = dict(held.sample, session=f'{held.feed}:{held.generation + 1}')
                self.feed.autochess_scene = autochess_scene(sample)
                self.feed.autochess_exited = False
                reference = dict(sequence=evidence['sequence'], scope_successor_head=dict(
                    version=1, observation=held.sequence, after=window['sequence']))
                # An installation that rolled back must retry the same journal
                # position. No later observation may be displaced by this head.
                self.feed.sequence = held.sequence + 1
                self.feed._emitted_cursor = self.feed.sequence, observer, source[2]
                return replace(held, kind='sample', reason='', sequence=self.feed.sequence,
                               generation=held.generation + 1, events=reference,
                               sample=deepcopy(sample), lifecycle=deepcopy(held.lifecycle))
            self._release_successor_head()
        observation = self.feed.acquire(collector, observer,
                                 published_generation=self.sessions.generation,
                                 preparing_generation=self.sessions.preparing_generation,
                                 published_capture=self.sessions.capture,
                                 published_observer=published_observer,
                                 published_event_mark=self.sessions._last_event_mark,
                                 **({'event_sequence_limit': event_sequence_limit}
                                    if event_sequence_limit is not None else {}))
        if 'window_pages' in ((observation.events or {}).get('scope_successor_tail') or {}):
            self._successor_head_source = self._successor_source(collector, observer)
        else:
            self._successor_head_source = None
        return observation

    def _acknowledge_observation(self, observation, observer, consumed):
        """Release accepted data without turning a lost ack response into a gap."""
        receipt = self.feed._emitted_cursor
        if (receipt is not None and receipt[0] == observation.sequence and receipt[1] is observer
                and probe_cursor_lifetime(observer) is not receipt[2]):
            self._pending_event_ack = self._accepted_event_observer = None
            return
        pending_ack = self._pending_event_ack
        if (pending_ack is not None and len(pending_ack) > 4
                and probe_cursor_lifetime(pending_ack[0]) is not pending_ack[4]):
            pending_ack = None
        identity_sample = observation.sample or self.sessions.latest_sample or {}
        evidence = observation.events or {}
        contract = contract_for(observer, identity_sample, evidence.get('probe_contract'))
        ack_binding = contract.ack_scope(identity_sample, observation.generation)
        if pending_ack is not None and (pending_ack[0] is not observer
                                        or pending_ack[2] != ack_binding):
            # An integer-only ack must never cross a replacement observer,
            # battle identity or a generation whose sequence can restart.
            pending_ack = None
        current_ack = False
        if consumed and observer is not None and self.sessions.event_status in ('recording', 'finished'):
            evidence = observation.events or {}
            if 'scope_successor_head' in evidence:
                # Sessions reconstructed the referenced raw read and attested
                # both reducers before committing this generation.
                evidence = dict(evidence, after=self.sessions._last_event_mark, drain=None)
            stream = self.sessions.adapter.event_stream
            if ('drain' in evidence and stream is not None
                    and stream.sequence == evidence['sequence']
                    and (stream.frame == identity_sample['frame']
                         or evidence.get('terminal_tail_version') == 1
                         and self.sessions.metadata.get('final_counter_status') == 'verified_at_final_watermark'
                         and self.sessions.metadata.get('native_counter_watermark') == evidence.get('after')
                         and (stream.frame,stream.game_time) ==
                             (evidence['after'].get('frame'),evidence['after'].get('game_time'))
                         or 'scope_successor_tail' in evidence
                         and stream.frame == evidence['drain']['events'][-1]['frame'])):
                remember = getattr(observer, 'remember_verified_mark', None)
                is_terminal_tail = evidence.get('terminal_tail_version') == 1
                if callable(remember) and not is_terminal_tail and 'scope_successor_tail' not in evidence:
                    remember(identity_sample, evidence['after'])
                pending_ack = (observer, stream.sequence, ack_binding,
                               deepcopy(evidence['after']) if is_terminal_tail else None, probe_cursor_lifetime(observer))
                self._accepted_event_observer = (observer, observation.generation, probe_cursor_lifetime(observer))
                current_ack = True
        retry_ack = pending_ack is not None
        if retry_ack and not current_ack and contract.ack_mark_required:
            try:
                # Guard a retained terminal ack against an already observed
                # producer reset; commit itself must still be stream-bound.
                final = pending_ack[3] if len(pending_ack) > 3 else None
                if final is not None:
                    checked = observer.read_terminal_tail(pending_ack[1])
                    mark = checked['after']
                    valid = mark == final and checked.get('sequence') == pending_ack[1]
                else:
                    mark = _observer_mark(observer)
                    valid = contract.validate_ack_mark(identity_sample, mark, pending_ack[1])
                if not valid:
                    pending_ack = None
                    retry_ack = False
            except (CaptureRetry, ObserverReadRetry):
                retry_ack = False
            except Exception:
                pending_ack = None
                retry_ack = False
        if retry_ack:
            confirmed = acknowledge_event_batch(pending_ack[0], pending_ack[1])
            if len(pending_ack) > 3 and pending_ack[3] is not None:
                self._terminal_acknowledged(confirmed)
            if confirmed:
                pending_ack = None
                rejected = getattr(self.sessions.capture, 'rejected_pending_prefix', None)
                accepted = self._accepted_event_observer
                if (rejected is not None and accepted is not None and len(accepted) > 2
                        and accepted[0] is observer and accepted[1] == self.sessions.generation
                        and probe_cursor_lifetime(observer) is accepted[2]
                        and (observer is not rejected.observer
                             or accepted[2] is not rejected.cursor_lifetime)
                        and not self.sessions.capture.closed
                        and self.sessions.event_status in ('recording', 'finished')):
                    # Only a genuinely admitted replacement can retire the old
                    # source capability from its own current capture. This ACK
                    # belongs solely to the replacement, never the rejected tail.
                    del self.sessions.capture.rejected_pending_prefix
        if pending_ack is not None and retry_ack and not confirmed:
            from event_probe import ReceiptAckOwner
            if isinstance(pending_ack[0], ReceiptAckOwner):
                receipt = (pending_ack[0].accepted_ack_receipt(pending_ack[1])
                           if pending_ack[3] is None else
                           pending_ack[0].accepted_terminal_ack_receipt(pending_ack[1], pending_ack[3]))
                if receipt is not None:
                    pending_ack = (*pending_ack[:5], receipt)
        self._pending_event_ack = pending_ack

    def poll(self, collector, observer=None, *, prepare_observer=None):
        """Prepare event recovery only after the feed confirms a new battle."""
        stage = 'acknowledge'
        try:
            retried = self._retry_accepted_event_ack(observer)
            pending = self._pending_event_ack
            if (pending is not None and (
                    retried is False and self.sessions.metadata.get('scope_successor_tail_through') == pending[1]
                    or len(pending) > 4 and pending[0] is observer and probe_cursor_lifetime(observer) is pending[4]
                    and getattr(self.sessions.capture, 'scope_successor_head_through', None) == pending[1])):
                # Both sides of an admitted split retain their own issued ACK.
                # A later preparation must not retire its owner mid-retry.
                raise CaptureRetry('accepted combat tail acknowledgement is pending')
            stage = 'acquire'
            observation = self._acquire(collector, observer)
            if (prepare_observer is not None and observation.kind in ('sample', 'scope_unavailable')
                    and observation.generation != self.sessions.generation):
                stage = 'prepare_observer'
                retry, observer = prepare_observer(observation)
                if retry:
                    # Preserve independent native counters before a new
                    # observer barrier can be busy. Player scope must be
                    # certified by the fresh observer's own marks.
                    native = dict(observation.sample,
                                  event_capability=deepcopy(collector.event_capability))
                    metadata = native.get('battle_metadata') or {}
                    if (native.get('native_counter_scope') == 'events_only'
                            and _native_pc_autochess(metadata, metadata.get('stage_id'))):
                        self._consume(replace(observation, kind='scope_unavailable', sample=native,
                                              reason=NATIVE_PC_AUTOCHESS_SCOPE_UNVERIFIED,
                                              events=None, round_reset=None, autochess_successor=None))
                    else:
                        self._consume(replace(observation, sample=native, events=None, autochess_successor=None))
                    stage = 'acquire'
                    observation = self._acquire(collector, observer)
            stage = 'consume'
            consumed = self._consume(observation)
            stage = 'acknowledge'
            self._acknowledge_observation(observation, observer, consumed)
        except BarrierBusy as error:
            annotate_barrier_busy(error, 'runtime_poll', cursor=getattr(observer, '_committed_sequence', None))
            raise CaptureRetry(str(error)) from error
        except CaptureRetry:
            raise
        except ObserverReadRetry as error:
            raise CaptureRetry(str(error)) from error
        except UnsupportedVersion:
            raise
        except (SampleUnavailable, RosterUnavailable, FrameMismatch, ReadFailure) as exc:
            if isinstance(exc, ProcessChanged):
                self.process_changed()
                raise
            if isinstance(exc, BattleChanged):
                self._pending_event_ack = None
                self._accepted_event_observer = None
                self._consume(self.feed.gap('process_changed'))
                raise
            if isinstance(exc, SnapshotGap):
                self._consume(self.feed.gap('read_unavailable', error=exc))
            raise CaptureRetry(str(exc)) from exc
        except Exception as exc:
            diagnostic = stream_gap_failure_context(exc, stage)
            if diagnostic is not None:
                exc.stream_gap_failure = diagnostic
            self._consume(self.feed.gap('read_unavailable', error=exc))
            raise
        return observation

    def process_changed(self):
        self._release_successor_head()
        self._pending_event_ack = None
        self._accepted_event_observer = None
        self.feed.current_lifecycle = None
        self._consume(self.feed._end('process_changed'))

    def disconnected(self, reason):
        self._release_successor_head()
        self._pending_event_ack = None
        self._accepted_event_observer = None
        observation = self.feed.gap(reason)
        self._consume(observation)
        self.sessions.connection = 'disconnected'
        return observation

    def observer_retired(self, observer):
        if self._successor_head_source is not None and self._successor_head_source[1] is observer:
            self._release_successor_head()
        reset = self.feed._queue_reset_origin
        if reset is not None and reset[0] is observer:
            self.feed._queue_reset_origin = None
        pending = self.feed._pending_scope
        if pending is not None and pending['observer'] is observer:
            # Preserve a replayable coverage break, without emitting the held
            # sample as though its unconsumed tail had been verified.
            self.feed._pending_scope = None
            self._consume(self.feed.gap('pending_scope_observer_retired'))
        if self._accepted_event_observer is not None and self._accepted_event_observer[0] is observer:
            self._accepted_event_observer = None
        if self._pending_event_ack is not None and self._pending_event_ack[0] is observer:
            self._pending_event_ack = None

    @staticmethod
    def display_damage_rows(result):
        """Project a statistics result into the published rows, total and completeness flag."""
        total = sum(row['damage'] for row in result['rows'].values()
                    if row['damage'] is not None)
        complete, _, _ = team_status(result)
        rows = []
        for owner, row in result['rows'].items():
            if row['damage'] is None:
                continue
            rows.append(dict(
                id=owner, name=row['name'], damage=row['damage'],
                dps=row['damage'] / result['game_time'] if result['game_time'] else None,
                recent_dps=row['recent_damage'],
                share=(row['damage'] / total if total else 0) if complete else None,
                **{key: row['damage_by_type'].get(key)
                   for key in ('physical', 'arts', 'true', 'elemental')}))
        rows.sort(key=lambda row: row['damage'], reverse=True)
        return rows, total, complete

    @timed('display_sample')
    def display_sample(self):
        """Compatibility projection for the existing prototype window."""
        if self.sessions.latest_sample is None:
            return None
        result = self.sessions.adapter.result()
        sample = deepcopy(self.sessions.latest_sample)
        sample['native_rows'] = deepcopy(sample['rows'])
        sample['rows'], sample['sum_damage'], sample['statistics_complete'] = self.display_damage_rows(result)
        sample['state'] = 3 if result['ended'] else 2
        stream = self.sessions.adapter.event_stream
        sample.update(statistics=result, battle_id=self.sessions.battle_id,
                      lifecycle_state=self.sessions.state,
                      event_status=self.sessions.event_status, event_error=self.sessions.event_error,
                      snapshot_revision=result.get('snapshot_revision'),
                      event_watermark=(dict(sequence=stream.sequence, frame=stream.frame,
                                            game_time=stream.game_time) if stream else None))
        if sample.get('native_counter_scope') == 'events_only':
            sample['enemy_world_scope'] = self.sessions.adapter.enemy_world_scope
        # consume/gap/finish retain the latest detached player projection. The
        # sample copy above already isolates it from this caller; rebuild only
        # when retention was unavailable, preserving optional-result retries.
        if self.sessions.multiplayer is not None and not isinstance(sample.get('multiplayer'), dict):
            sample['multiplayer'] = self.sessions._multiplayer_result()
        return sample
