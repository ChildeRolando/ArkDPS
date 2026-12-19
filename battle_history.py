"""Versioned local summaries. One acquisition owner writes; readers get copies."""
from __future__ import annotations

from metrics import timed
from copy import deepcopy
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from threading import RLock

from autochess_context import (MAX_MEMBERSHIPS, PHASE_NAMES, NATIVE_AUTOCHESS_CHARACTER_COUNTERS,
                               native_autochess_scope_id, valid_player_uid)
from boss_catalog import valid_rank_catalog
from event_probe import settlement_failure_samples
from game_assets import row_unit
from source_classification import classify_unmapped_source, DIAGNOSTIC_LABELS
from stats_core import DAMAGE_TYPE_KEYS, DIRECT_SOURCE_POLICY, LEDGER_ONLY_BASIS


POLICIES = {
    'damage': 'native_cumulative_including_overkill',
    'healing': 'native_cumulative_including_overheal',
    'shield_absorbed': 'observed_actual_absorption_only',
    'overkill': 'observed_incoming_value_minus_verified_shield_absorption_minus_actual_hp_at_kill',
    'overkill_by_type': 'observed_overkill_grouped_by_native_damage_type',
    'burst': 'elemental_burst_attributed_to_last_elemental_bar_source',
    'recent': 'cumulative_delta_game_time_window_up_to_5s',
    'engagement': 'observed_events_separate_damage_healing_union_1.5s_tail',
    'ownership': 'verified_statistics_source_to_owner_no_guessing',
}
# Files written before overkill existed keep their original policy map and are
# read with overkill unknown rather than being rejected as unsupported. ARK-25
# records written before per-type grouping are accepted the same way.
PRE_BY_TYPE_POLICIES = {key: value for key, value in POLICIES.items()
                        if key != 'overkill_by_type'}
LEGACY_POLICIES = {key: value for key, value in POLICIES.items()
                   if key not in ('overkill', 'overkill_by_type')}
# The first ARK-25 candidate recorded a policy name that treated the native
# settlement value as post-shield. Keep those files readable instead of
# rejecting them; their stored values are still validated as before.
_PREVIOUS_OVERKILL_POLICY = 'observed_settlement_value_minus_actual_hp_at_kill_after_shield'
DIRECT_SOURCE_POLICIES = {**POLICIES, 'burst': DIRECT_SOURCE_POLICY}
ACCEPTED_POLICIES = (
    POLICIES, DIRECT_SOURCE_POLICIES, PRE_BY_TYPE_POLICIES, LEGACY_POLICIES,
    {**POLICIES, 'overkill': _PREVIOUS_OVERKILL_POLICY},
    {**PRE_BY_TYPE_POLICIES, 'overkill': _PREVIOUS_OVERKILL_POLICY})


def _policies_for(statistics):
    # Old C8 summaries keep their historical policy and their original rows.
    if isinstance(statistics, dict) and statistics.get('source_policy') == DIRECT_SOURCE_POLICY:
        return dict(DIRECT_SOURCE_POLICIES)
    return dict(POLICIES)


_LOCK = RLock()
VALIDATED_HISTORY_CACHE_LIMIT = 128
VALIDATED_HISTORY_CACHE_BYTES = 64 * 1024 * 1024


class HistoryError(ValueError):
    """A failed validation/write; reliable files have not been overwritten."""


def _require(condition, message):
    if not condition:
        raise HistoryError(message)


def _number(value, name, *, nullable=False):
    if nullable and value is None:
        return
    _require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
             f'invalid {name}')


def _effective_window(lane, proof):
    window = proof['window']
    _require(isinstance(window, (list, tuple)) and len(window) == 2, 'invalid effective evidence window')
    for value in window:
        _number(value, 'effective observation endpoint')
    observed = lane.get('observed_damage_window')
    _require(window[0] <= window[1] and (observed is None or isinstance(observed, (tuple, list))
                                        and tuple(window) == tuple(observed)), 'effective window differs')
    return window


def _validate_ledger_evidence(lane, statistics, hp):
    """C8 coverage is a same-hit intersection, never an upgrade to a legacy total."""
    _require(hp['legacy_complete_hits'] == hp['legacy_complete_hp_damage'] == hp['unverified_hp_damage'] == 0,
             'legacy or unverified HP in ledger-only statistics')
    proof = lane.get('effective_evidence')
    _require(isinstance(proof, dict) and set(proof) == {
        'version', 'shield_total_hits', 'verified_hits', 'window', 'stream_complete',
        'unverified_hits', 'unverified_share', 'complete', 'reason'}
        and type(proof['version']) is int and proof['version'] == 2
        and type(proof['stream_complete']) is bool, 'invalid ledger-only effective evidence')
    covered = proof['stream_complete']
    window = _effective_window(lane, proof)
    now = statistics.get('game_time')
    _number(now, 'ledger coverage time')
    _require(window[1] == now if covered else window[1] <= now, 'ledger window outside event coverage')
    hits = lane['observed_hits']
    shield, verified = proof['shield_total_hits'], proof['verified_hits']
    _require(type(shield) is int and type(verified) is int
             and 0 <= verified <= min(shield, hp['canonical_hits'])
             and hp['canonical_hits'] + shield - verified <= hp['observed_hits'],
             'inconsistent same-hit ledger coverage')
    missing = hits - verified
    complete = covered and missing == 0
    _require(lane.get('reason') == proof['reason'] and (
        proof['reason'] is None if complete else isinstance(proof['reason'], str) and proof['reason']),
        'invalid ledger coverage reason')
    for view in (lane, proof):
        _require(view.get('complete') is complete and type(view.get('unverified_hits')) is int
                 and view['unverified_hits'] == missing, 'invalid ledger coverage counts')
    for value in (lane.get('unverified_share'), proof['unverified_share'],
                  lane.get('engagement_effective_damage_unverified_share')):
        _require((type(value) in (int, float) and value == missing / hits) if covered and hits
                 else value is None, 'invalid ledger coverage share')
    _number(lane.get('known_shield_damage'), 'ledger shield damage')
    effective = lane['known_hp_damage'] + lane['known_shield_damage']
    if complete or effective > 0:
        _number(lane.get('effective_damage'), 'ledger effective damage')
        _require(lane['effective_damage'] == effective, 'ledger effective damage differs')
    else:
        _require(lane.get('effective_damage') is None, 'unknown ledger amount promoted to zero')


def _validate_effective_evidence(lane, statistics):
    # Only the consumer can join the two preflighted components. Persisted
    # independent hits must be a subset of both old gaps and canonical HP.
    proof = lane['effective_evidence']
    hp = lane.get('hp_evidence')
    _require(statistics.get('atomic_hp_settlement_version') in (6, 7) and isinstance(hp, dict)
             and lane.get('complete') is False and isinstance(proof, dict)
             and set(proof) == {'version', 'independent_hits', 'unverified_hits', 'window',
                                'unverified_share', 'complete', 'reason'}
             and type(proof['version']) is int and proof['version'] == 1,
             'invalid effective evidence fields')
    window = _effective_window(lane, proof)
    hits = lane['observed_hits']
    gaps = lane.get('unverified_hits')
    independent = proof['independent_hits']
    remaining = proof['unverified_hits']
    _require(type(independent) is int and 0 < independent <= hp['canonical_hits']
             and type(gaps) is int and independent <= gaps <= hits
             and type(remaining) is int and remaining == gaps - independent
             and remaining >= hp['missing_hits'] + hp['unverified_hits'],
             'invalid effective evidence counts')
    share = lane.get('unverified_share')
    covered = share is not None
    now = statistics.get('game_time')
    _number(now, 'effective coverage time')
    _require(window[1] == now if covered else window[1] <= now, 'effective window outside event coverage')
    _require(not covered or type(share) in (int, float) and share == gaps / hits,
             'invalid whole-hit share')
    for value in (proof['unverified_share'], lane.get('engagement_effective_damage_unverified_share')):
        _require((value is None and not covered) or (
            covered and type(value) in (int, float) and value == remaining / hits),
            'invalid effective evidence share')
    complete = covered and remaining == 0
    _require(proof['complete'] is complete and (
        proof['reason'] is None if complete else isinstance(proof['reason'], str) and proof['reason']),
        'invalid effective evidence status')
    _number(lane.get('known_shield_damage'), 'effective shield damage')
    if complete or lane.get('effective_damage') is not None:
        _number(lane.get('effective_damage'), 'effective damage')
        _require(math.isclose(lane['effective_damage'], lane['known_hp_damage'] + lane['known_shield_damage'],
                              rel_tol=1e-12, abs_tol=1e-7), 'effective evidence amount differs')


def _validate_hp_evidence(lane, statistics):
    if not isinstance(lane, dict):
        return
    if 'hp_evidence' not in lane:
        _require('effective_evidence' not in lane, 'effective evidence requires HP evidence')
        return
    _require(type(statistics.get('damage_settlement_version')) is int
             and statistics['damage_settlement_version'] == 8
             and type(statistics.get('atomic_hp_settlement_version')) is int
             and statistics['atomic_hp_settlement_version'] in (3, 4, 5, 6, 7, 8),
             'HP evidence requires capability three through eight')
    evidence = lane['hp_evidence']
    count_fields = ('observed_hits', 'canonical_hits', 'legacy_complete_hits', 'unverified_hits', 'missing_hits')
    amount_fields = ('canonical_hp_damage', 'legacy_complete_hp_damage', 'unverified_hp_damage')
    _require(isinstance(evidence, dict)
             and set(evidence) == {'version', *count_fields, *amount_fields}
             and type(evidence['version']) is int and evidence['version'] == 1,
             'invalid HP evidence fields')
    for field in count_fields:
        _require(type(evidence[field]) is int and evidence[field] >= 0, 'invalid HP evidence ' + field)
    for field in amount_fields:
        _number(evidence[field], 'HP evidence ' + field)
    _require(sum(evidence[field] for field in ('canonical_hits', 'legacy_complete_hits', 'unverified_hits'))
             == evidence['observed_hits'], 'HP evidence hit sum differs')
    _require(type(lane.get('observed_hits')) is int
             and evidence['observed_hits'] + evidence['missing_hits'] == lane['observed_hits'],
             'HP evidence observed hit count differs')
    for prefix in ('canonical', 'legacy_complete', 'unverified'):
        _require(evidence[prefix + '_hits'] != 0 or evidence[prefix + '_hp_damage'] == 0,
                 'HP evidence amount without source hits')
    _number(lane.get('known_hp_damage'), 'HP evidence known HP damage')
    total = math.fsum(evidence[field] for field in amount_fields)
    _require((total == 0) == (lane['known_hp_damage'] == 0)
             and math.isclose(total, lane['known_hp_damage'], rel_tol=1e-12, abs_tol=1e-7),
             'HP evidence HP sum differs')
    if statistics['atomic_hp_settlement_version'] == 8:
        _validate_ledger_evidence(lane, statistics, evidence)
    elif 'effective_evidence' in lane:
        _validate_effective_evidence(lane, statistics)


def _validate_statistics_hp_evidence(statistics):
    ledger_only = statistics.get('atomic_hp_settlement_version') == 8
    if 'source_policy' in statistics:
        _require(ledger_only and statistics['source_policy'] == DIRECT_SOURCE_POLICY, 'invalid ledger source policy')
    if 'resource_coverage' in statistics:
        # These are counts of commits, not hits. An unreconciled resource
        # interval can also have an allocation gap. Neither supplies money.
        coverage = statistics['resource_coverage']
        groups = ('outside_player', 'owner_scoped', 'unresolved')
        _require(ledger_only and isinstance(coverage, dict)
                 and set(coverage) == {'version', 'commits', 'hp_unreconciled', 'allocation_gaps', *groups}
                 and all(type(value) is int and value >= 0 for value in coverage.values())
                 and coverage['version'] == 1 and coverage['commits'] > 0
                 and coverage['hp_unreconciled'] <= coverage['commits']
                 and sum(coverage[key] for key in groups) == coverage['allocation_gaps'] <= coverage['commits'],
                 'invalid ledger resource coverage')
    if 'enemy_rank_catalog' in statistics:
        _require(ledger_only and valid_rank_catalog(statistics['enemy_rank_catalog']), 'invalid enemy rank catalog')
    if 'unapplied_modifiers' in statistics:
        count = statistics['unapplied_modifiers']
        _require(ledger_only and type(count) is int and 0 < count < 2**53, 'invalid unapplied modifier count')
    if ledger_only or statistics.get('hp_settlement_basis') == LEDGER_ONLY_BASIS:
        _require(ledger_only and type(statistics['atomic_hp_settlement_version']) is int
                 and type(statistics.get('damage_settlement_version')) is int
                 and statistics['damage_settlement_version'] == 8
                 and statistics.get('hp_settlement_basis') == LEDGER_ONLY_BASIS, 'invalid ledger-only basis')
    for row in statistics.get('rows', {}).values():
        if ledger_only:
            _require(isinstance(row, dict) and isinstance(row.get('boss_damage'), dict),
                     'missing ledger-only scopes')
        if not isinstance(row, dict):
            continue
        for scope in (row, row.get('boss_damage')):
            if isinstance(scope, dict):
                if ledger_only:
                    lane = scope.get('settled_damage')
                    _require(isinstance(lane, dict) and 'hp_evidence' in lane,
                             'missing ledger-only settlement evidence')
                _validate_hp_evidence(scope, statistics)
                for field in ('settled_damage', 'partial_damage'):
                    _validate_hp_evidence(scope.get(field), statistics)
                settled, partial = scope.get('settled_damage'), scope.get('partial_damage')
                # A partial row may also contain healing. Only these two
                # ledger fields have to mirror the settlement exactly.
                for mirror in (partial, scope):
                    if not isinstance(mirror, dict):
                        continue
                    if mirror is scope and 'hp_evidence' not in mirror and 'effective_evidence' not in mirror:
                        continue
                    if 'effective_evidence' in mirror or isinstance(settled, dict) and 'effective_evidence' in settled:
                        _require(isinstance(settled, dict) and 'hp_evidence' in mirror
                                 and mirror.get('effective_evidence') == settled.get('effective_evidence'),
                                 'mirrored effective evidence differs')
                    if isinstance(settled, dict) and 'hp_evidence' in mirror and 'hp_evidence' in settled:
                        _require(mirror['hp_evidence'] == settled['hp_evidence'], 'mirrored HP evidence differs')


def _date(value):
    _require(isinstance(value, str), 'invalid timestamp')
    try:
        parsed = datetime.fromisoformat(value)
        _require(parsed.utcoffset() is not None, 'timestamp needs timezone')
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise HistoryError(f'invalid timestamp: {value}') from exc


def _intervals(value, end):
    _require(isinstance(value, list), 'invalid snapshot intervals')
    previous = 0
    for interval in value:
        _require(isinstance(interval, list) and len(interval) == 2, 'invalid interval')
        start, stop = interval
        _number(start, 'interval start')
        _number(stop, 'interval end')
        _require(previous <= start <= stop <= end, 'unordered/out-of-range interval')
        previous = stop


def _validate_multiplayer(payload, battle_id, duration, *, prefix_terminal_time_unknown=False):
    """Bind optional player observations to this frozen battle, never native totals."""
    if payload is None:
        return

    def text(value, maximum):
        return isinstance(value, str) and 0 < len(value) <= maximum

    def reasons(value, name, maximum=64):
        _require(isinstance(value, list) and len(value) <= maximum
                 and all(text(reason, 1024) for reason in value), f'invalid {name}')

    def native_membership_unknowns(value):
        rows = value.get('unknown_memberships')
        _require(isinstance(rows, list) and len(rows) <= MAX_MEMBERSHIPS * 2 + 1,
                 'invalid native unknown_memberships')
        for row in rows:
            _require(isinstance(row, dict) and set(row) <= {
                'row_index', 'origin', 'reason', 'reasons', 'cid', 'data_uid',
                'player_index', 'player_side', 'candidate_player_index'},
                'invalid native unknown membership')
            _require(type(row.get('row_index')) is int and 0 <= row['row_index'] <= MAX_MEMBERSHIPS,
                     'invalid native unknown membership index')
            _require(text(row.get('reason'), 256), 'invalid native unknown membership reason')
            reasons(row.get('reasons'), 'native unknown membership reasons', 16)
            _require(row['reasons'] and row['reason'] == row['reasons'][0],
                     'native unknown membership reasons mismatch')
            if 'origin' in row:
                _require(row['origin'] == 'native_unknown', 'invalid native unknown membership origin')
            if 'cid' in row:
                _require(isinstance(row['cid'], str)
                         and re.fullmatch(r'[A-Za-z0-9_#.-]{1,128}', row['cid']) is not None,
                         'invalid native unknown membership cid')
            for key in ('player_index', 'candidate_player_index'):
                if key in row:
                    _require(type(row[key]) is int and row[key] in range(1, 5),
                             'invalid native unknown membership player index')
            if 'player_side' in row:
                _require(type(row['player_side']) is int and 0 <= row['player_side'] < 1 << 31,
                         'invalid native unknown membership side')
            if 'data_uid' in row:
                _require(type(row['data_uid']) is int and 0 < row['data_uid'] <= 0xffffffff,
                         'invalid native unknown membership UID')

    def native_header(value):
        _require(value.get('collection_mode', 'all') in ('all', 'local'),
                 'invalid native multiplayer collection mode')
        identity = value.get('context_identity')
        _require(isinstance(identity, dict) and set(identity) == {'scope_key', 'phase', 'round'},
                 'invalid native multiplayer context identity')
        root, phase, number = identity['scope_key'], identity['phase'], identity['round']
        _require(text(root, 2048) and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in root),
                 'invalid native multiplayer root scope')
        _require(type(phase) is int and phase in PHASE_NAMES
                 and type(number) is int and 0 <= number < 1 << 31,
                 'invalid native multiplayer phase or round')
        _require(type(value.get('native_phase')) is int and value['native_phase'] == phase
                 and type(value.get('native_round')) is int and value['native_round'] == number,
                 'native multiplayer phase or round mismatch')
        _require(type(value.get('available')) is bool, 'invalid native multiplayer availability')
        expected_kind = ({2: 'prepare', 3: 'prepare', 4: 'defense', 5: 'assist', 6: 'boss'}.get(phase, 'unknown')
                         if value['available'] else 'unknown')
        _require(value.get('scope_kind') == expected_kind, 'native multiplayer scope kind mismatch')
        players = value.get('players')
        _require(isinstance(players, list) and len(players) == 4, 'invalid native multiplayer slots')
        accounts, slots, uids = [], set(), set()
        for player in players:
            _require(isinstance(player, dict), 'invalid native multiplayer player')
            slot, uid = player.get('slot'), player.get('player_uid')
            _require(type(slot) is int and slot in range(1, 5) and slot not in slots,
                     'duplicate or invalid native multiplayer slot')
            slots.add(slot)
            _require(uid is None or valid_player_uid(uid) and uid not in uids,
                     'duplicate or invalid native multiplayer player UID')
            if uid is not None:
                accounts.append((slot, uid))
                uids.add(uid)
            name = player.get('player_name')
            _require(name is None or isinstance(name, str) and len(name) <= 128,
                     'invalid native multiplayer player name')
        _require(accounts, 'native multiplayer has no verified player accounts')
        scope_id = native_autochess_scope_id(identity, accounts)
        _require(value.get('scope') == scope_id, 'native multiplayer scope identity mismatch')
        self_uid = value.get('self_player_uid')
        _require('self_player_uid' in value and (self_uid is None or self_uid in uids),
                 'invalid native multiplayer self UID')
        _require(type(value.get('scope_foreign_events')) is int and value['scope_foreign_events'] >= 0,
                 'invalid native multiplayer foreign count')
        reasons(value.get('reasons'), 'native multiplayer reasons')
        native_membership_unknowns(value)
        return scope_id

    def ledger_numbers(value, *, key='', depth=0):
        _require(depth <= 8, 'native multiplayer metric nesting limit')
        if type(value) in (int, float):
            # A native mitigation pair can represent amplification. Its signed
            # percentage is evidence, while damage/count/rate values stay >=0.
            if key == 'observed_mitigation_rate':
                _require(math.isfinite(value), 'invalid native observed mitigation rate')
            else:
                _number(value, 'native multiplayer ' + key)
            if key.endswith('_hits'):
                _require(type(value) is int, 'invalid native multiplayer hit count')
            if key.endswith('_share'):
                _require(value <= 1, 'invalid native multiplayer unverified share')
        elif isinstance(value, dict):
            _require(len(value) <= 512, 'native multiplayer metric field limit')
            for field, item in value.items():
                _require(isinstance(field, str), 'invalid native multiplayer metric field')
                ledger_numbers(item, key=field, depth=depth + 1)
        elif isinstance(value, (list, tuple)):
            _require(len(value) <= 4096, 'native multiplayer metric array limit')
            for item in value:
                ledger_numbers(item, key=key, depth=depth + 1)
        else:
            _require(value is None or type(value) is bool or isinstance(value, str),
                     'invalid native multiplayer metric')
            if type(value) is bool:
                _require(key == 'complete' or key.endswith(('_complete', '_available', '_stale'))
                         or key == 'terminal_time_known' and value is False and prefix_terminal_time_unknown,
                         'boolean native multiplayer amount')

    def window(value, start, end, name):
        if value is None:
            return
        _require(isinstance(value, (list, tuple)) and len(value) == 2, f'invalid {name}')
        _number(value[0], name + ' start')
        _number(value[1], name + ' end')
        _require(start <= value[0] <= value[1] <= end, f'out-of-range {name}')

    def scope(value, *, compact):
        _require(isinstance(value, dict), 'invalid multiplayer scope')
        settlement_failure_samples(value)
        _require(type(value.get('schema_version')) is int and value['schema_version'] in (1, 2),
                 'unsupported multiplayer schema_version')
        native = value['schema_version'] == 2
        _require(value.get('source_round_id') == battle_id, 'multiplayer battle_id mismatch')
        epoch = value.get('identity_epoch')
        _require(type(epoch) is int and epoch >= 0, 'invalid multiplayer identity_epoch')
        if native:
            scope_id = native_header(value)
        else:
            scope_id = f'{battle_id}:players:{epoch}'
        _require(value.get('round_id') == scope_id, 'multiplayer round_id mismatch')
        _require(value.get('status') == 'ended', 'multiplayer scope not frozen')
        _require(type(value.get('available')) is bool, 'invalid multiplayer availability')
        start, end = value.get('coverage_start'), value.get('game_time')
        _number(start, 'multiplayer coverage_start')
        _number(end, 'multiplayer game_time')
        _require(start <= end <= duration, 'multiplayer time exceeds battle duration')
        if 'expected_player_slots' in value:
            _require(type(value['expected_player_slots']) is int and value['expected_player_slots'] == 4,
                     'invalid multiplayer display slots')
        players = value.get('players')
        _require(isinstance(players, list) and len(players) == 4, 'invalid multiplayer players')
        seen = set()
        actor_uids = set()
        observed = set()
        observed_sides = set()
        for player in players:
            _require(isinstance(player, dict), 'invalid multiplayer player')
            side = player.get('player_side')
            if native:
                _require(side is None or type(side) is int and 0 <= side < 1 << 31,
                         'invalid native multiplayer side')
                slot, uid_key = player['slot'], player['player_uid']
                self_uid = value['self_player_uid']
                _require(player.get('is_local') is ((uid_key == self_uid) if self_uid is not None and uid_key is not None else None),
                         'native multiplayer local UID mismatch')
                reasons(player.get('reasons'), 'native multiplayer player reasons')
            else:
                _require(type(side) is int and 1 <= side <= 4 and side not in seen,
                         'duplicate or invalid multiplayer player_side')
                seen.add(side)
                slot, uid_key = side, side
            _require(player.get('is_local') is None or type(player['is_local']) is bool,
                     'invalid multiplayer local flag')
            _require(type(player.get('coverage_complete')) is bool,
                     'invalid multiplayer coverage flag')
            _require(player.get('status') in ('unknown', 'observed', 'partial'),
                     'invalid multiplayer player status')
            # Schema 1 has no independent native counter witness per player.
            for metric in ('damage', 'dps', 'recent_dps'):
                _require(metric in player and player[metric] is None,
                         'multiplayer native counter has no independent witness')
            for metric in ('observed_damage', 'observed_dps', 'observed_recent_dps'):
                _require(metric in player, 'missing multiplayer observed metric')
                _number(player[metric], 'multiplayer ' + metric, nullable=True)
            for key in ('observed_window', 'observed_recent_window'):
                window(player.get(key), start, end, 'multiplayer ' + key)
            if player['observed_damage'] is None:
                _require(player['observed_dps'] is None and player['observed_recent_dps'] is None
                         and player.get('observed_window') is None
                         and player.get('observed_recent_window') is None
                         and player['coverage_complete'] is False,
                         'multiplayer unknown output has a fabricated rate or coverage')
                _require(player['status'] == 'unknown', 'multiplayer unknown output has a known status')
            else:
                observed.add(slot)
                if type(side) is int and side in range(1, 5):
                    observed_sides.add(side)
                _require(player.get('observed_window') is not None,
                         'multiplayer observed output lacks its game-time window')
            not_collected = (native and value.get('collection_mode') == 'local'
                             and uid_key is not None and uid_key != value['self_player_uid'])
            if not_collected:
                _require(player.get('statistics_status') == 'not_collected'
                         and player['observed_damage'] is None,
                         'uncollected native player has statistics or output')
            else:
                _require('statistics_status' not in player,
                         'collected or unknown native player has an uncollected marker')
            if native and uid_key is None:
                _require(player['observed_damage'] is None and player.get('player_name') is None
                         and player.get('player_side') is None and player['is_local'] is None,
                         'native multiplayer unknown slot has fabricated identity or output')
            if compact:
                _require('statistics' not in player and 'actor_ledgers' not in player,
                         'retired multiplayer scope must be a compact summary')
                continue
            if not_collected:
                _require(player.get('statistics') is None and player.get('actor_ledgers') == [],
                         'uncollected native player has a statistics ledger')
                continue
            if native and uid_key is None:
                _require(player.get('statistics') is None and player.get('actor_ledgers') == []
                         and player['observed_damage'] is None and player['is_local'] is None,
                         'native multiplayer unknown slot has fabricated statistics')
                continue
            stats = player.get('statistics')
            _require(isinstance(stats, dict) and stats.get('session') == f'{scope_id}:{uid_key}',
                     'multiplayer statistics session mismatch')
            unknown_time = (prefix_terminal_time_unknown and stats.get('ended') is False
                            and stats.get('terminal_time_known') is False)
            _require((unknown_time or stats.get('ended') is True
                      and stats.get('terminal_time_known', True) is True)
                     and stats.get('game_time') == end,
                     'multiplayer statistics not frozen at scope endpoint')
            if unknown_time:
                _require(player.get('observed_dps') is None,
                         'unknown terminal time cannot certify player DPS')
            _require(stats.get('totals_complete') is False,
                     'multiplayer native totals cannot be certified')
            rows = stats.get('rows')
            actors = player.get('actor_ledgers')
            _require(isinstance(rows, dict) and isinstance(actors, list),
                     'invalid multiplayer actor rows')
            _validate_statistics_hp_evidence(stats)
            actor_keys = set()
            for actor in actors:
                _require(isinstance(actor, dict), 'invalid multiplayer actor')
                cid, uid = actor.get('cid'), actor.get('source_character_uid')
                valid_cid = (isinstance(cid, str) and re.fullmatch(r'[A-Za-z0-9_#.-]{1,128}', cid) is not None
                             if native else isinstance(cid, str) and bool(cid) and '#' not in cid)
                # Current missing/conflicting membership cannot revoke amounts
                # accepted under an earlier verified witness in this scope.
                # Global UID uniqueness and account/owner binding still apply.
                _require(valid_cid and type(uid) is int and 0 < uid <= 0xffffffff
                         and uid not in actor_uids,
                         'invalid multiplayer actor identity')
                actor_uids.add(uid)
                owner = f'{uid_key}:{cid}#{uid}' if native else f'{cid}#{uid}'
                if native:
                    _require(actor.get('player_uid') == uid_key,
                             'native multiplayer actor account mismatch')
                _require(actor.get('owner_id') == owner and owner in rows and owner not in actor_keys,
                         'multiplayer actor owner mismatch')
                actor_keys.add(owner)
                for alias in ('uid', 'actor_uid', 'unique_id'):
                    if alias in actor:
                        _require(type(actor[alias]) is int and actor[alias] == uid,
                                 'multiplayer actor UID mismatch')
                row = rows[owner]
                _require(isinstance(row, dict) and row.get('cid') == cid
                         and type(row.get('unique_id')) is int and row['unique_id'] == uid
                         and row.get('id') == owner,
                         'multiplayer statistics actor identity mismatch')
                if native:
                    _require(row.get('player_uid') == uid_key, 'native multiplayer row account mismatch')
                _require(row.get('damage') is None and row.get('healing') is None
                         and row.get('counter_snapshot_complete') is False,
                         'multiplayer actor has unwitnessed native counters')
                ledger = actor.get('ledger')
                _require(isinstance(ledger, dict) and ledger == row.get('settled_damage'),
                         'multiplayer actor ledger mismatch')
                if unknown_time:
                    _require(ledger.get('terminal_time_known') is False
                             and ledger.get('observed_dps') is None and row.get('observed_dps') is None,
                             'unknown terminal time cannot certify actor DPS')
                if native:
                    ledger_numbers(ledger)
                    for field, amount in row.items():
                        if field.startswith('observed_'):
                            ledger_numbers(amount, key=field)
                    _require(row.get('observed_damage') == ledger.get('observed_damage'),
                             'native multiplayer row observed damage mismatch')
                for metric in ('observed_damage', 'observed_dps', 'observed_recent_damage',
                               'effective_damage', 'known_hp_damage', 'known_shield_damage'):
                    _number(ledger.get(metric), 'multiplayer actor ' + metric, nullable=True)
                window(ledger.get('observed_damage_window'), start, end, 'multiplayer actor window')
                window(ledger.get('observed_recent_damage_window'), start, end,
                       'multiplayer actor recent window')
            _require(set(rows) == actor_keys, 'multiplayer statistics has an unbound actor owner')
        if 'observed_player_sides' in value:
            sides = value['observed_player_sides']
            _require(isinstance(sides, list) and all(type(s) is int for s in sides)
                     and len(sides) == len(set(sides)) and set(sides) == (observed_sides if native else observed),
                     'invalid multiplayer observed sides')
        if native:
            slots = value.get('observed_player_slots')
            _require(isinstance(slots, list) and all(type(slot) is int for slot in slots)
                     and len(slots) == len(set(slots)) and set(slots) == observed,
                     'invalid native multiplayer observed slots')
        return epoch

    epoch = scope(payload, compact=False)
    previous = payload.get('previous_rounds', [])
    _require(isinstance(previous, list) and len(previous) <= 8,
             'invalid retired multiplayer scopes')
    last_epoch = -1
    native_scopes = {payload.get('scope')} if payload.get('schema_version') == 2 else set()
    last_end = None
    for old in previous:
        old_epoch = scope(old, compact=True)
        _require(last_epoch < old_epoch < epoch, 'unordered retired multiplayer identity epochs')
        if old.get('schema_version') == 2:
            _require(old['scope'] not in native_scopes, 'retired native multiplayer scope collision')
            native_scopes.add(old['scope'])
            _require(old['game_time'] <= payload['coverage_start']
                     and (last_end is None or last_end <= old['coverage_start']),
                     'overlapping native multiplayer scopes')
            last_end = old['game_time']
        last_epoch = old_epoch
    pruned = payload.get('previous_rounds_pruned', 0)
    _require(type(pruned) is int and pruned >= 0, 'invalid retired multiplayer pruned count')


AUTOCHESS_SNAPSHOT_LABEL = '卫戍快照 · 玩家归属未知'
AUTOCHESS_SNAPSHOT_NOTE = '按角色键记录客户端累计伤害和治疗。玩家归属、回合及整场结果未知。'
_CHARACTER_KEY = re.compile(r'[A-Za-z0-9_#.-]{1,110}')
_STATISTICS_READ_DEFAULTS = (
    ('overkill_damage', None), ('overkill_coverage_complete', False),
    ('overkill_coverage_start', None), ('overkill_coverage_end', None),
)
_ROW_READ_DEFAULTS = (
    ('overkill_damage', None), ('overkill_damage_by_type', None),
    ('overkill_type_complete', False), ('shield_unknown', False),
    ('burst_damage', None), ('burst_overkill', None), ('burst_settlement', None),
    ('burst_count', 0), ('burst_complete', False), ('burst_unknown_reason', None),
    ('effective_damage', None), ('overkill_coverage_complete', False),
    ('overkill_coverage_start', None), ('overkill_coverage_end', None),
    ('presence_seconds', None), ('presence_complete', False), ('recent_overkill_damage', None),
)
_PRESENTATION_STATISTICS_FIELDS = (
    'rows', 'ended', 'totals_complete', 'non_team_sources', 'non_team_output',
    'boss_damage_available', 'boss_damage_reason', 'settlement_unassigned', 'resource_coverage',
    *(key for key, _ in DIAGNOSTIC_LABELS),
)


def _record_read_view(raw, *, authenticated=False):
    """Copy only containers receiving defaults; preserve original JSON presence.

    Nested facts are privately shared and never mutated by validation or the
    projections. All public accessors return detached copies. The authenticated
    path reconstructs a view from previously validated bytes.
    """
    if not isinstance(raw, dict):
        return raw
    view = dict(raw)
    if authenticated:
        view['policies'] = _policies_for(raw.get('statistics'))
    original = raw.get('statistics')
    if isinstance(original, dict):
        statistics = view['statistics'] = dict(original)
        for key, default in _STATISTICS_READ_DEFAULTS:
            statistics.setdefault(key, default)
        rows = original.get('rows')
        if isinstance(rows, dict):
            statistics['rows'] = {}
            for owner, original_row in rows.items():
                row = dict(original_row) if isinstance(original_row, dict) else original_row
                if isinstance(row, dict):
                    for key, default in _ROW_READ_DEFAULTS:
                        row.setdefault(key, default)
                statistics['rows'][owner] = row
    return view


def _legacy_totals_complete(stats, sample):
    """Infer cumulative-totals completeness for pre-ARK-24 records.

    Earlier builds cleared every source's ``counter_snapshot_complete`` at the
    battle boundary, so a False flag on an ended record does not by itself mean
    a collection gap. Fall back only on positive evidence: the frozen result is
    ended, no diagnostic reports an unknown/incomplete source, the final native
    sample is a complete FINISHED (state 3) frame, and every row's sources were
    present in that sample with both cumulative counters.
    """
    if stats.get('ended') is not True:
        return False
    if any(stats.get(key) for key, _ in DIAGNOSTIC_LABELS):
        return False
    guard = sample.get('guard')
    guard = guard if isinstance(guard, dict) else {}
    native_rows = sample.get('rows')
    if (sample.get('state') != 3 or guard.get('complete') is not True
            or not isinstance(native_rows, list)):
        return False
    native_ids = {item.get('id') for item in native_rows if isinstance(item, dict)}
    for row in stats['rows'].values():
        if row.get('damage') is None or row.get('healing') is None:
            return False
        if not set(row.get('sources') or ()) <= native_ids:
            return False
    return True


def _native_output(sample):
    """Last native cumulative rows, used only to label unmapped sources."""
    rows = sample.get('rows')
    if not isinstance(rows, list):
        return {}
    return {item.get('id'): item for item in rows if isinstance(item, dict)}


def _legacy_autochess_rows(sample):
    """Project only the last native CID counters from archives predating scoped snapshots."""
    raw = sample.get('rows')
    if not isinstance(raw, list) or not raw:
        return {}
    rows, seen = {}, set()

    def amount(value):
        # Native rows are floats with each typed component at most 1e15.
        return value if type(value) in (int, float) and 0 <= value <= 4e15 else None

    for item in raw:
        cid = item.get('id') if isinstance(item, dict) else None
        if not isinstance(cid, str) or not _CHARACTER_KEY.fullmatch(cid):
            continue
        if cid in seen:
            rows.pop(cid, None)
            continue
        seen.add(cid)
        damage, healing = amount(item.get('damage')), amount(item.get('healing'))
        if damage is None and healing is None:
            continue
        by_type = {key: value for key in DAMAGE_TYPE_KEYS if (value := amount(item.get(key))) is not None}
        rows[cid] = dict(cid=cid, name=cid, damage=damage, healing=healing, damage_by_type=by_type,
                         sources=[cid], counter_snapshot_complete=damage is not None and healing is not None)
    return rows


def _legacy_non_team(stats, native):
    """Move recognised non-team keys out of a pre-ARK-24 unknown list.

    Old records classified nothing, so a known map-device key was written as
    unknown and blocked shares forever. The classification rule is pure over
    the statistic key; output amounts come from the record's final native rows.
    """
    unknown = stats.get('unknown_sources') or []
    if not isinstance(unknown, list):
        return
    blocked = set()
    for key in ('unmapped_tokens', 'ambiguous_sources', 'mapping_conflicts'):
        blocked.update(item for item in stats.get(key) or () if isinstance(item, str))
    remaining, moved, output = [], [], {}
    for cid in unknown:
        if (isinstance(cid, str) and cid not in blocked
                and classify_unmapped_source(cid) is not None):
            moved.append(cid)
            row = native.get(cid) or {}
            damage, healing = row.get('damage'), row.get('healing')
            valid = (isinstance(damage, (int, float)) and damage >= 0
                     and isinstance(healing, (int, float)) and healing >= 0)
            output[cid] = {'damage': damage if valid else None,
                           'healing': healing if valid else None}
        else:
            remaining.append(cid)
    stats['unknown_sources'] = remaining
    stats['non_team_sources'] = sorted(moved)
    stats['non_team_output'] = output


class BattleRecord:
    """Validated JSON summary; null and numeric zero retain their meanings."""

    def __init__(self, data, *, _validated_view=None, _cached_index=None):
        # A cache hit owns its index and holds immutable, authenticated bytes.
        # Do not parse hundreds of old ledgers just to sort and search history.
        self._index = _cached_index
        if _cached_index is not None:
            self._encoded, self._payload = data, None
        else:
            view = _validated_view if _validated_view is not None else _record_read_view(data, authenticated=True)
            self._encoded, self._payload = None, (data, view)
        self._statistics_views = None
        self._statistics_lock = RLock()

    def _contents(self):
        if self._payload is None:
            with self._statistics_lock:
                if self._payload is None:
                    raw = json.loads(self._encoded)
                    self._payload = raw, _record_read_view(raw, authenticated=True)
                    self._encoded = None
        return self._payload

    @property
    def _raw_data(self):
        return self._contents()[0]

    @property
    def _data(self):
        return self._contents()[1]

    def _header(self):
        return self._index if self._index is not None else self._data

    def _order(self):
        data = self._header()
        return _date(data['observed_at'] or data['recorded_at']), self.battle_id

    def __deepcopy__(self, memo):
        result = type(self)(deepcopy(self._raw_data, memo))
        memo[id(self)] = result
        return result

    @classmethod
    def from_archive(cls, archive):
        # Only top-level keys change here. The JSON round trip in from_dict
        # detaches all nested values before validation or publication.
        data = archive.copy() if cls is BattleRecord and type(archive) is dict else deepcopy(archive)
        stats = data.get('statistics', {})
        observed = (data.get('last_sample') or {}).get('observed_at')
        if observed is not None:
            _number(observed, 'observed_at')
            try:
                observed = datetime.fromtimestamp(observed, timezone.utc).isoformat()
            except (ValueError, OverflowError, OSError) as exc:
                raise HistoryError('invalid observed_at') from exc
        data.update(schema_version=1, recorded_at=datetime.now(timezone.utc).isoformat(),
                    observed_at=observed, duration=stats.get('game_time'),
                    policies=_policies_for(stats))
        # Older handoffs lack interval history; unknown must not imply full coverage.
        data.setdefault('snapshot_intervals', None)
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data):
        try:
            # Normalize tuples, reject NaN/infinity and non-JSON source objects.
            raw_data = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise HistoryError(f'invalid BattleRecord: {exc}') from exc
        return cls._from_owned_json(raw_data)

    @classmethod
    def _from_owned_json(cls, raw_data):
        # Both callers own a detached JSON tree and reject non-finite
        # numbers throughout the document, including unknown fields.
        try:
            data = _record_read_view(raw_data)
            _require(isinstance(data, dict), 'record must be an object')
            _require(type(data.get('schema_version')) is int and data['schema_version'] == 1,
                     'unsupported BattleRecord schema_version')
            required = {'battle_id', 'generation', 'reason', 'metadata', 'statistics',
                        'last_sample', 'event_status', 'event_error', 'recorded_at',
                        'observed_at', 'duration', 'policies', 'snapshot_intervals'}
            _require(required <= data.keys(), 'missing BattleRecord fields')
            battle_id = data['battle_id']
            _require(isinstance(battle_id, str) and bool(battle_id.strip()), 'invalid battle_id')
            _require(type(data['generation']) is int and data['generation'] > 0, 'invalid generation')
            _require(isinstance(data['reason'], str) and bool(data['reason']), 'invalid reason')
            _date(data['recorded_at'])
            if data['observed_at'] is not None:
                _date(data['observed_at'])
            policies = data['policies']
            expected = _policies_for(data.get('statistics'))
            _require(isinstance(policies, dict)
                     and set(policies) <= set(expected)
                     and all(expected.get(key) == value for key, value in policies.items())
                     and (expected == POLICIES or 'burst' in policies),
                     'unsupported statistics policies')
            data['policies'] = expected
            _number(data['duration'], 'duration')
            metadata = data['metadata']
            _require(isinstance(metadata, dict), 'invalid metadata')
            _require({'stage_id', 'practice', 'outcome', 'evidence'} <= metadata.keys(),
                     'missing metadata fields')
            _require(metadata.get('outcome') in ('victory', 'defeat', 'abandoned', 'unknown'),
                     'invalid outcome')
            _require(metadata.get('practice') is None or type(metadata['practice']) is bool,
                     'invalid practice')
            _require(metadata.get('stage_id') is None or isinstance(metadata['stage_id'], str),
                     'invalid stage_id')
            stats = data['statistics']
            prefix_terminal_time_unknown = (isinstance(stats, dict) and stats.get('ended') is False
                and stats.get('terminal_time_known') is False and data.get('event_status') == 'finished'
                and data.get('event_error') is None
                and metadata.get('event_source_prefix_complete') is True
                and metadata.get('final_counter_status') == 'unknown'
                and metadata.get('final_time_status') == 'unknown')
            _require(isinstance(stats, dict) and (prefix_terminal_time_unknown
                     or stats.get('ended') is True and stats.get('terminal_time_known', True) is True),
                     'statistics not frozen')
            _require(stats.get('session') == battle_id and stats.get('adapter_session') == battle_id,
                     'statistics battle_id mismatch')
            _require(stats.get('game_time') == data['duration'], 'duration mismatch')
            _number(stats['game_time'], 'game_time')
            _number(stats['coverage_start'], 'coverage_start')
            _require(stats['coverage_start'] <= data['duration'], 'coverage starts after end')
            _require(isinstance(stats['rows'], dict), 'invalid statistics rows')
            _validate_statistics_hp_evidence(stats)
            _number(stats['overkill_damage'], 'overkill_damage', nullable=True)
            _require(type(stats['overkill_coverage_complete']) is bool,
                     'invalid overkill_coverage_complete')
            _number(stats['overkill_coverage_start'], 'overkill_coverage_start', nullable=True)
            _number(stats['overkill_coverage_end'], 'overkill_coverage_end', nullable=True)
            if stats['overkill_coverage_start'] is not None:
                _require(stats['overkill_coverage_end'] is not None
                         and 0 <= stats['overkill_coverage_start']
                         <= stats['overkill_coverage_end'] <= data['duration'],
                         'invalid overkill coverage interval')
            for owner, row in stats['rows'].items():
                _require(bool(owner) and isinstance(row, dict), 'invalid owner row')
                if prefix_terminal_time_unknown:
                    _require(row.get('observed_dps') is None,
                             'unknown terminal time cannot certify statistics DPS')
                    for scope in (row, row.get('boss_damage')):
                        if isinstance(scope, dict) and isinstance(scope.get('settled_damage'), dict):
                            lane = scope['settled_damage']
                            _require(lane.get('terminal_time_known') is False and lane.get('observed_dps') is None,
                                     'unknown terminal time cannot certify statistics ledger DPS')
                for metric in ('damage', 'healing', 'shield_absorbed', 'recent_damage',
                               'recent_healing', 'engagement_damage', 'engagement_healing',
                               'active_damage', 'active_healing', 'observed_damage', 'observed_healing',
                               'shield_coverage_start', 'event_coverage_end',
                               'overkill_damage', 'overkill_coverage_start',
                               'overkill_coverage_end', 'burst_damage',
                               'burst_overkill', 'burst_settlement', 'effective_damage',
                               'presence_seconds', 'recent_overkill_damage'):
                    _number(row[metric], metric, nullable=True)
                for scope in (row, row.get('boss_damage')):
                    if isinstance(scope, dict):
                        for metric in ('observed_skill_damage', 'observed_non_skill_damage',
                                       'observed_skill_damage_effective',
                                       'observed_non_skill_damage_effective'):
                            _number(scope.get(metric), metric, nullable=True)
                _number(row['coverage_start'], 'row coverage_start')
                _require(row['coverage_start'] <= data['duration'], 'invalid row coverage start')
                for flag in ('counter_snapshot_complete', 'event_coverage_complete',
                             'overkill_coverage_complete', 'overkill_type_complete',
                             'shield_unknown', 'burst_complete', 'types_available', 'types_stale',
                             'presence_complete'):
                    _require(type(row[flag]) is bool, f'invalid {flag}')
                by_type = row['overkill_damage_by_type']
                _require(by_type is None or
                         (isinstance(by_type, dict) and
                          set(by_type) <= {'physical', 'arts', 'elemental', 'true'}),
                         'invalid overkill damage types')
                if by_type is not None:
                    for value in by_type.values():
                        _number(value, 'overkill damage type')
                if row['overkill_type_complete']:
                    _require(by_type is not None,
                             'overkill type completeness without typed values')
                _require(type(row['burst_count']) is int and row['burst_count'] >= 0,
                         'invalid burst_count')
                _require(row['burst_unknown_reason'] is None
                         or isinstance(row['burst_unknown_reason'], str),
                         'invalid burst_unknown_reason')
                _require(row['present'] is None or type(row['present']) is bool, 'invalid presence')
                _require(isinstance(row['sources'], list) and
                         all(isinstance(s, str) and s for s in row['sources']), 'invalid sources')
                _require(isinstance(row['name'], str), 'invalid name')
                _require(isinstance(row['damage_by_type'], dict), 'invalid damage types')
                for value in row['damage_by_type'].values():
                    _number(value, 'damage type')
                for kind in ('damage', 'healing'):
                    window = row[f'recent_{kind}_window']
                    if window is not None:
                        _intervals([window], data['duration'])
                start, end = row['shield_coverage_start'], row['event_coverage_end']
                if start is not None:
                    _require(end is not None and 0 <= start <= end <= data['duration'],
                             'invalid event coverage interval')
                start, end = row['overkill_coverage_start'], row['overkill_coverage_end']
                if start is not None:
                    _require(end is not None and 0 <= start <= end <= data['duration'],
                             'invalid overkill coverage interval')
            for field in ('unknown_sources', 'unmapped_tokens', 'ambiguous_sources',
                          'mapping_conflicts', 'missing_fields'):
                _require(isinstance(stats[field], list) and
                         all(isinstance(s, str) for s in stats[field]), f'invalid {field}')
            # Optional ARK-24 fields: records written before the totals/rate
            # split lack them, but a present value must never be malformed.
            if 'totals_complete' in stats:
                _require(type(stats['totals_complete']) is bool, 'invalid totals_complete')
            if 'non_team_sources' in stats:
                _require(isinstance(stats['non_team_sources'], list) and
                         all(isinstance(s, str) and s for s in stats['non_team_sources']),
                         'invalid non_team_sources')
            if 'non_team_output' in stats:
                output = stats['non_team_output']
                _require(isinstance(output, dict), 'invalid non_team_output')
                for cid, values in output.items():
                    _require(isinstance(cid, str) and bool(cid) and isinstance(values, dict),
                             'invalid non_team_output entry')
                    _require(set(values) == {'damage', 'healing'},
                             'invalid non_team_output counters')
                    for value in values.values():
                        _number(value, 'non_team_output', nullable=True)
            sample = data['last_sample']
            _require(isinstance(sample, dict) and sample.get('session') == battle_id,
                     'last sample battle_id mismatch')
            _validate_multiplayer(sample.get('multiplayer'), battle_id, data['duration'],
                                  prefix_terminal_time_unknown=prefix_terminal_time_unknown)
            _require(isinstance(data['event_status'], str), 'invalid event_status')
            _require(data['event_error'] is None or isinstance(data['event_error'], str),
                     'invalid event_error')
            if data['snapshot_intervals'] is not None:
                _intervals(data['snapshot_intervals'], data['duration'])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise HistoryError(f'invalid BattleRecord: {exc}') from exc
        return cls(raw_data, _validated_view=data)

    @property
    def battle_id(self):
        return self._header()['battle_id']

    def _normalize_statistics(self):
        """Interpret a validated archive once, without mutating its raw facts."""
        stats = dict(self._data['statistics'])
        sample = self._data['last_sample']
        if 'non_team_sources' not in stats:
            _legacy_non_team(stats, _native_output(sample))
        if 'totals_complete' not in stats:
            complete = _legacy_totals_complete(stats, sample)
            stats['totals_complete'] = complete
            if complete:
                stats['rows'] = {owner: dict(row, counter_snapshot_complete=True)
                                 for owner, row in stats['rows'].items()}
        if self.unverified_autochess_scope and sample.get('native_counter_scope') != NATIVE_AUTOCHESS_CHARACTER_COUNTERS:
            panel = dict(rows=_legacy_autochess_rows(sample), ended=True, totals_complete=False,
                         display_scope_label=AUTOCHESS_SNAPSHOT_LABEL)
        else:
            # Unverified native-character snapshots retain their original counter
            # evidence; a legacy full-result inference cannot upgrade this scope.
            source = self._data['statistics'] if self.unverified_autochess_scope else stats
            panel = {key: source[key] for key in _PRESENTATION_STATISTICS_FIELDS if key in source}
            if self.unverified_autochess_scope:
                panel.update(totals_complete=False, display_scope_label=AUTOCHESS_SNAPSHOT_LABEL)
        return stats, panel

    def _interpreted_statistics(self):
        with self._statistics_lock:
            if self._statistics_views is None:
                self._statistics_views = self._normalize_statistics()
            return self._statistics_views

    def normalized_statistics(self, *, for_panel=False):
        """Return one caller-owned view; missing raw fields remain absent in to_dict."""
        return deepcopy(self._interpreted_statistics()[1 if for_panel else 0])

    def presentation_statistics(self):
        return self.normalized_statistics(for_panel=True)

    @property
    def statistics(self):
        return self.normalized_statistics()

    def statistics_fields(self, fields):
        statistics = self._interpreted_statistics()[0]
        return deepcopy({key: statistics[key] for key in fields if key in statistics})

    @property
    def last_sample(self):
        return deepcopy(self._data['last_sample'])

    @property
    def metadata(self):
        return deepcopy(self._header()['metadata'])

    @property
    def event_status(self):
        return self._data['event_status']

    @property
    def event_error(self):
        return self._data['event_error']

    @property
    def unverified_autochess_scope(self):
        if self._index is not None:
            return self._index['unverified']
        metadata = self._data['metadata']
        if metadata.get('platform') != 'native_pc' or 'AUTOCHESS' not in (metadata['stage_id'] or '').upper():
            return False
        sample = self._data['last_sample']
        players = sample.get('multiplayer') or {}
        # The archive loader has already validated schema 2's scope and player identities.
        return sample.get('native_counter_scope') != 'events_only' or players.get('schema_version') != 2

    def display_metadata(self):
        metadata = self.metadata
        evidence = [metadata.get('evidence')]
        sources = metadata.get('evidence_sources')
        if isinstance(sources, (list, tuple)):
            evidence.extend(sources)
        # This old PC hint also reported True for ordinary actions. Retain the
        # archival evidence, but do not label its mode as an established fact.
        if (metadata.get('platform') == 'native_pc' and any(
                isinstance(value, str) and 'native_pc_squad_loader' in value.split('+')
                for value in evidence)):
            metadata['practice'] = None
        header = self._header()
        return dict(metadata=metadata, duration=header['duration'],
                    recorded_at=header['recorded_at'], observed_at=header['observed_at'])

    @property
    def operator_names(self):
        units = self.display_units()
        return tuple(dict.fromkeys(
            item['name'] for group in units.values() for item in group.values()))

    def _unit_rows(self):
        if self._index is not None:
            return self._index['unit_rows']
        result = dict(units=self._interpreted_statistics()[1]['rows'])
        multiplayer = self._data['last_sample'].get('multiplayer')
        if multiplayer and not self.unverified_autochess_scope:
            player_units = {}
            for player in multiplayer.get('players') or ():
                player_units.update((player.get('statistics') or {}).get('rows') or {})
            result['multiplayer_units'] = player_units
        return result

    def _cache_index(self):
        # Historical formats that require reconstruction keep the existing
        # full read path. Store row_unit inputs so asset labels remain live.
        stats = self._data['statistics']
        if 'non_team_sources' not in stats or 'totals_complete' not in stats:
            return b''
        index = {k: self._data[k] for k in ('battle_id', 'metadata', 'duration', 'recorded_at', 'observed_at')}
        index['unverified'] = self.unverified_autochess_scope
        keys = ('cid', 'unique_id', 'player_uid', 'name')
        index['unit_rows'] = {group: {owner: {k: row[k] for k in keys if k in row}
                                      for owner, row in rows.items()}
                              for group, rows in self._unit_rows().items()}
        return json.dumps(index, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')

    def display_units(self):
        """Current display fields for ordinary and player-scoped archive rows."""
        def fields(rows):
            result = {}
            for owner, row in rows.items():
                unit = row_unit(owner, row)
                result[owner] = dict(cid=unit.native_id, name=unit.name, portrait_id=unit.portrait_id)
            return result

        return {group: fields(rows) for group, rows in self._unit_rows().items()}

    def to_dict(self):
        return deepcopy(self._raw_data)


@dataclass(frozen=True)
class HistoryDiagnostic:
    code: str
    path: str
    message: str


@dataclass(frozen=True)
class HistoryResult:
    records: tuple = ()
    diagnostics: tuple = ()
    written: bool = False
    # Optional catalog from the writer's existing retention scan. `records`
    # remains the operation result (one committed record for save).
    recent: tuple | None = None


def _finite_json_float(token):
    value = float(token)
    _require(math.isfinite(value), 'non-finite JSON number')
    return value


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise HistoryError(f'duplicate JSON key: {key}')
        result[key] = value
    return result


class BattleHistory:
    """Atomic JSON files, durable ID deduplication, and newest-100 read API.

    Retention counts only validated records. Invalid/unknown files stay intact.
    The app's single acquisition owner performs all writes; the lock also
    serializes writers/readers in this process, including separate instances.
    """

    def __init__(self, directory):
        self.directory = Path(directory)
        # Cache validation of exact bytes, never file mtimes or caller-owned
        # mutable records. Retention still reads every file before pruning.
        self._validated_reads = OrderedDict()
        self._validated_read_bytes = 0

    def path_for(self, battle_id):
        _require(isinstance(battle_id, str) and bool(battle_id.strip()), 'invalid battle_id')
        return self.directory / (hashlib.sha256(battle_id.encode('utf-8')).hexdigest() + '.json')

    def _read(self, path):
        raw = path.read_bytes()
        cached = self._validated_reads.get(path)
        # Compare every byte read from disk with the validated revision. This
        # also avoids hashing the entire history at every handoff.
        if cached is not None:
            digest, held, index = cached
            unchanged = held == raw if held else hashlib.sha256(raw).digest() == digest
            if unchanged:
                self._validated_reads.move_to_end(path)
                # Every reader owns its revision, even when only its digest
                # and search index fit in the validation cache.
                if index:
                    return BattleRecord(held or raw, _cached_index=json.loads(index))
                return BattleRecord(json.loads(held or raw))
            self._forget(path)
        parsed = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_keys,
                            parse_float=_finite_json_float, parse_constant=_finite_json_float)
        record = BattleRecord._from_owned_json(parsed)
        _require(self.path_for(record.battle_id) == path, 'filename battle_id mismatch')
        if len(raw) <= VALIDATED_HISTORY_CACHE_BYTES and VALIDATED_HISTORY_CACHE_LIMIT > 0:
            index = record._cache_index()
            if len(raw) + len(index) > VALIDATED_HISTORY_CACHE_BYTES:
                index = b''
            # A scan larger than the byte limit must not evict every
            # validation in directory order. Keep indexing the excess files
            # by digest. Every hit still reads and checks the whole file.
            available = VALIDATED_HISTORY_CACHE_BYTES - self._validated_read_bytes
            held = raw if len(raw) + len(index) <= available else b''
            self._validated_reads[path] = hashlib.sha256(raw).digest(), held, index
            self._validated_read_bytes += len(held) + len(index)
            while (len(self._validated_reads) > VALIDATED_HISTORY_CACHE_LIMIT
                   or self._validated_read_bytes > VALIDATED_HISTORY_CACHE_BYTES):
                self._forget(next(iter(self._validated_reads)))
            # First scan also projects the compact index. Do not retain
            # a materialized ledger for every row of a cold catalog.
            if index:
                return BattleRecord(raw, _cached_index=json.loads(index))
        return record

    def _forget(self, path):
        removed = self._validated_reads.pop(path, None)
        if removed is not None:
            self._validated_read_bytes -= len(removed[1]) + len(removed[2])

    def _scan(self):
        records, diagnostics = [], []
        try:
            paths = list(self.directory.iterdir())
        except FileNotFoundError:
            return records, diagnostics
        except OSError as exc:
            return records, [HistoryDiagnostic('read_failed', str(self.directory), str(exc))]
        for path in paths:
            if path.suffix != '.json':
                continue
            try:
                records.append(self._read(path))
            except (OSError, ValueError, UnicodeError) as exc:
                diagnostics.append(HistoryDiagnostic('invalid_record', str(path), str(exc)))
        records.sort(key=BattleRecord._order, reverse=True)
        return records, diagnostics

    def list_recent(self):
        with _LOCK:
            records, diagnostics = self._scan()
            return HistoryResult(tuple(records[:100]), tuple(diagnostics))

    def get(self, battle_id):
        path = self.path_for(battle_id)
        with _LOCK:
            try:
                return HistoryResult((self._read(path),))
            except FileNotFoundError:
                return HistoryResult()
            except (OSError, ValueError, UnicodeError) as exc:
                return HistoryResult(diagnostics=(HistoryDiagnostic('invalid_record', str(path), str(exc)),))

    @timed('history_save')
    def save(self, record):
        # Revalidate even an exact record, but do not deep-copy its ledger
        # on the way into the same private JSON round trip.
        record = BattleRecord.from_dict(record._raw_data if type(record) is BattleRecord else record.to_dict())
        path = self.path_for(record.battle_id)
        with _LOCK:
            temporary = None
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    existing = self._read(path)
                    before, after = existing.to_dict(), record.to_dict()
                    before.pop('recorded_at')
                    after.pop('recorded_at')
                    _require(before == after, 'battle_id conflict; original record retained')
                    return self._retention(existing, written=False)
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.directory,
                                                 prefix='.battle-', suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    # The validated record above is a fresh, private round trip.
                    # Encode that same raw representation once, without another
                    # deep copy or a Python file write for each JSON token.
                    stream.write(json.dumps(record._raw_data, ensure_ascii=False, allow_nan=False,
                                            sort_keys=True, separators=(',', ':')))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
                temporary = None
                self._read(path)
            except (OSError, ValueError, UnicodeError) as exc:
                raise HistoryError(f'history write failed ({path.name}): {exc}') from exc
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink()
                    except OSError:
                        pass
            return self._retention(record, written=True)

    def _retention(self, record, *, written):
        # Never evict reliable history before a summary has committed and been
        # read back. Duplicate handoffs can retry an earlier failed eviction.
        records, diagnostics = self._scan()
        for old in records[100:]:
            old_path = self.path_for(old.battle_id)
            try:
                old_path.unlink()
                self._forget(old_path)
            except OSError as exc:
                diagnostics.append(HistoryDiagnostic('prune_failed', str(old_path), str(exc)))
        return HistoryResult((record,), tuple(diagnostics), written=written,
                             recent=tuple(records[:100]))
