"""Adapt frame-guarded native snapshots to the offline statistics core.

The adapter owns one ``Statistics`` instance per battle session. It consumes
cumulative character counters plus a roster snapshot and produces rows that
carry four damage types, healing, stable source keys, live presence and
verified summon ownership. It never turns a missing field into zero and never
guesses an owner: sources without a reliable mapping are excluded and listed
in diagnostics.
"""
from __future__ import annotations

import math
from copy import deepcopy
from dataclasses import dataclass, field

from autochess_context import (NATIVE_AUTOCHESS_CHARACTER_COUNTERS, lookup_native_actor,
                               native_actor_lookup, native_autochess_event_identity, resolve_native_event_member, verified_roster_token_host)
from character_catalog import load_character_names
from roster import CharacterEntry, RosterSnapshot
from stats_core import ENEMY_STATE_KINDS, Statistics
from atomic_hp import ResourceDecision
from event_stream import EventStream, StreamGap
from event_probe import native_autochess_context_bound, native_autochess_event_baseline
from source_classification import classify_unmapped_source
from terminal_counters import ROW_FIELDS, TerminalCounterResolution

DAMAGE_TYPES = ('physical', 'arts', 'true', 'elemental')
SOURCE_EVENTS = frozenset({
    'damage', 'healing', 'shield_absorbed', 'hp_damage', 'enemy_damage',
    'elemental_bar', 'elemental_burst', 'skill_start', 'skill_end',
})


class AdapterError(RuntimeError):
    pass


class MappingUnavailable(AdapterError):
    """No reliable owner mapping is available; counters must not be published."""


class FrameMismatch(AdapterError):
    """The independently guarded snapshots must be sampled again."""


class PairMismatch(FrameMismatch):
    """Only the failed predicates may leave the acquisition boundary."""

    MESSAGES = {
        'lifecycle_changed': '读取期间生命周期变化',
        'counter_roster_frame': '累计与编队帧不一致',
        'both': '读取期间生命周期变化且累计与编队帧不一致',
        'guard_changed': '累计与编队共同读取期间逻辑帧变化',
    }

    def __init__(self, reason):
        super().__init__(self.MESSAGES[reason])
        self.reason = reason


@dataclass
class OwnerMap:
    owners: dict[str, str] = field(default_factory=dict)
    unknown_token_cids: set[str] = field(default_factory=set)
    ambiguous_cids: set[str] = field(default_factory=set)
    roster_entries: dict[str, CharacterEntry] = field(default_factory=dict)
    unresolved_token_entries: dict[str, set[CharacterEntry]] = field(default_factory=dict)

    def lookup(self, cid: str) -> str | None:
        return self.owners.get(cid)


def build_owner_map(roster: RosterSnapshot) -> OwnerMap:
    """Resolve statistic keys to owners using only the roster's own evidence.

    A token is attributed only when its ``tokenOrHostKey`` and
    ``tokenOrHostUniqueId`` both identify exactly one roster host. Duplicate
    roster rows for one key are collapsed; conflicting ownership is ambiguous.
    """
    non_tokens = [e for e in roster.entries if not e.is_token]
    by_uid: dict[int, list[CharacterEntry]] = {}
    for entry in non_tokens:
        by_uid.setdefault(entry.unique_id, []).append(entry)
    result = OwnerMap()
    for entry in non_tokens:
        previous = result.roster_entries.setdefault(entry.cid, entry)
        # Native counters keyed by prefab cannot separate a map unit and a
        # squad operator if the client gives them the same key.
        if previous.is_predefined != entry.is_predefined:
            result.ambiguous_cids.add(entry.cid)
        result.owners[entry.cid] = entry.cid
    for token in roster.entries:
        if not token.is_token:
            continue
        # A proven map-device namespace stays non-team even if the roster
        # exposes it as a token with no resolvable host (e.g. stage summons
        # such as trap_016_peon). It must not block event coverage.
        if classify_unmapped_source(token.cid) is not None:
            continue
        hosts = by_uid.get(token.host_uid, []) if token.host_uid is not None else []
        hosts = [h for h in hosts if h.cid == token.host_key]
        host_by_key = {(h.cid, h.unique_id): h for h in hosts}
        hosts = list(host_by_key.values())
        cids = {h.cid for h in hosts}
        if len(hosts) != 1 or len(cids) != 1 or not token.host_key:
            result.unknown_token_cids.add(token.cid)
            result.unresolved_token_entries.setdefault(token.cid, set()).add(token)
            continue
        owner = hosts[0].cid
        previous = result.owners.get(token.cid)
        if previous is not None and previous != owner:
            result.ambiguous_cids.add(token.cid)
            result.owners.pop(token.cid, None)
            continue
        if token.cid in result.ambiguous_cids:
            continue
        result.owners[token.cid] = owner
        result.roster_entries.setdefault(token.cid, token)
    for cid in result.ambiguous_cids | result.unknown_token_cids:
        result.owners.pop(cid, None)
    return result


def _character_counter_map(sample):
    # This scope groups only by the client's original counter key. It has no
    # roster ownership and does not attribute a summon to a host.
    return OwnerMap(owners={row['id']: row['id'] for row in sample['rows']})


def _counter(row: dict) -> dict[str, float] | None:
    values = {}
    for kind in ('damage', 'healing'):
        value = row.get(kind)
        if (not isinstance(value, (int, float)) or not math.isfinite(value)
                or value < 0):
            return None
        values[kind] = value
    return values


def _types(row: dict) -> dict[str, float] | None:
    out = {}
    for kind in DAMAGE_TYPES:
        value = row.get(kind)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            return None
        out[kind] = value
    return out


@dataclass
class AdapterUpdate:
    session: str
    game_time: float
    result: dict
    unknown_sources: tuple[str, ...] = ()
    non_team_sources: tuple[str, ...] = ()
    unmapped_tokens: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    roster_frame: int | None = None


class BattleStatisticsAdapter:
    """One live battle at a time; callers create a new adapter per process."""

    def __init__(self, *, lifecycle_managed=False):
        self.lifecycle_managed = lifecycle_managed
        self._events_only = False
        self._character_counters = False
        self._pending_terminal_clock = None
        self.snapshot_revision = 0
        self.event_stream = None
        self._character_names = load_character_names()
        self.statistics: Statistics | None = None
        self.session: str | None = None
        self.owner_map = OwnerMap()
        self.coverage_start: float | None = None
        self.last_frame: int | None = None
        self.last_game_time: float | None = None
        self.last_result: dict | None = None
        self.last_types: dict[str, dict[str, float]] = {}
        self.types_current: set[str] = set()
        self.unknown_sources: set[str] = set()
        self.non_team_sources: dict[str, tuple[str, str]] = {}
        self.unattributed_output: dict[str, dict[str, float]] = {}
        self.missing_fields: set[str] = set()
        self.session_switches = 0
        self.same_time_changes = 0
        self.mapping_conflicts: set[str] = set()
        self.last_roster_frame: int | None = None
        self.last_roster: RosterSnapshot | None = None
        self.presented_names: dict[str, str] = {}
        self.presence_seconds: dict[str, float] = {}
        self.presence_complete = True
        self.presence_gap = False
        self._native_presence = False
        self.finished_session: str | None = None
        self.source_attribution = False
        self.source_uid_owners: dict[int, set[str]] = {}
        self.source_observed_uids: dict[str, set[int]] = {}
        self.source_aliases: dict[str, str] = {}
        self.settlement_roster: dict[int, set[CharacterEntry]] = {}
        self.settlement_tokens: dict[str, set[CharacterEntry]] = {}
        self.settlement_sides: set[int] = set()
        self.settlement_side: int | None = None
        self.settlement_batch_side: int | None = None
        self.settlement_version = None
        self._world_identity = self._world_accounts = None
        self._world_context = self._world_last_context = None
        self._world_previous_context = None
        self._world_actor_lookup = self._world_previous_actor_lookup = None
        self._world_native_session = None

    @property
    def active(self) -> bool:
        return self.statistics is not None

    def on_gap(self) -> None:
        """Report a collection gap without inventing zeros or rates."""
        if self.statistics is not None:
            if self.statistics.end_time is not None:
                return
            if self.event_stream is not None:
                self.event_stream.stop()
            self.statistics.invalidate_snapshots()
            self.statistics.invalidate_events()
            self.presence_complete = False
            self.presence_gap = True
            self.last_result = self.statistics.result()
            self.types_current.clear()

    def on_event_gap(self) -> None:
        """Close event coverage only; snapshot totals and presence stay valid."""
        if self.statistics is None or self.statistics.end_time is not None:
            return
        if self.event_stream is not None:
            self.event_stream.stop()
        self.statistics.invalidate_events()
        self.types_current.clear()
        self.last_result = self.statistics.result()

    def on_end(self) -> None:
        """Freeze a battle boundary that is not a collection gap.

        A vanished or FINISHED singleton confirms the end; it does not mean a
        read failed. Reliability rules differ by concern: close event coverage
        and stop certifying rate windows, but keep the last complete cumulative
        counters as final totals so settlement and history can share the team
        denominator. A real collection gap must use :meth:`on_gap` instead.
        """
        if self.statistics is None:
            return
        if self.event_stream is not None:
            # The observed boundary does not certify a final enemy watermark.
            self.statistics.mark_enemy_entry_unknown()
            self.statistics.mark_enemy_phase_unknown()
            self.statistics.mark_enemy_state_unknown()
            self.event_stream.stop(complete=True)
        self.statistics.seal_totals()
        self.statistics.invalidate_rates()
        self.types_current.clear()
        self.last_result = self.statistics.result()

    def _freeze(self) -> None:
        if self.statistics is not None and self.last_game_time is not None:
            if self.event_stream is not None:
                self.event_stream.stop()
            try:
                self.statistics.finish(self.last_game_time)
            except ValueError:
                pass
            self.last_result = self.statistics.result()

    def _begin(self, sample: dict, roster: RosterSnapshot) -> None:
        self._pending_terminal_clock = None
        self.snapshot_revision = 0
        self.event_stream = None
        session = sample['session']
        start = sample['game_time']
        events_only = native_autochess_event_baseline(sample)
        character_counters = sample.get('native_counter_scope') == NATIVE_AUTOCHESS_CHARACTER_COUNTERS
        if sample.get('native_counter_scope') == 'events_only' and not events_only:
            raise MappingUnavailable(
                '卫戍身份或阶段尚未取得可靠事件基线；拒绝回退到按角色名累计')
        if character_counters:
            mapping = _character_counter_map(sample)
        else:
            mapping = OwnerMap() if events_only else build_owner_map(roster)
        if not mapping.owners and not events_only:
            raise MappingUnavailable(
                '未能从战局编队建立可靠的统计键归属；拒绝发布累计数据')
        self.owner_map = mapping
        self._events_only = events_only
        self._character_counters = character_counters
        context = sample.get('autochess_context') if events_only else None
        self._world_identity = (tuple(context['identity'][key] for key in ('scope_key', 'phase', 'round'))
                                if context is not None else None)
        self._world_accounts = (self._world_player_accounts(context) if context is not None else None)
        self._world_context = self._world_last_context = deepcopy(context)
        self._world_previous_context = None
        self._world_actor_lookup = native_actor_lookup(self._world_context)
        self._world_previous_actor_lookup = None
        self._world_native_session = sample.get('native_session')
        self.statistics = Statistics(session, start)
        self.session = session
        self.coverage_start = start
        self.last_frame = None
        self.last_game_time = None
        self.last_result = None
        self.presence_seconds = {}
        self.presence_gap = False
        self.presence_complete = sample.get('presence_duration_supported') is not False
        self._native_presence = (sample.get('battle_metadata') or {}).get('platform') == 'native_pc'
        if self._native_presence:
            # PC counters are whole-battle values. Start the presence integral
            # before deployment and output, inside the first game second.
            self.presence_complete = (sample.get('presence_duration_supported') is True
                and roster.present_known and sample.get('state') == 2 and 0 <= start <= 1
                and 0 <= sample['frame'] <= 30 and sample.get('global_total') == sample.get('global_heal') == 0
                and not any(entry.unique_id in roster.present_unique_ids for entry in roster.entries)
                and all(row.get('damage') == row.get('healing') == 0 for row in sample.get('rows', ())))
        self.last_types = {}
        self.types_current = set()
        self.unknown_sources = set(mapping.unknown_token_cids)
        self.non_team_sources = {}
        self.unattributed_output = {}
        self.missing_fields = set()
        self.mapping_conflicts = set()
        self.last_roster = None
        self.presented_names = {}
        self.source_attribution = False
        self.source_uid_owners.clear()
        self.source_observed_uids.clear()
        self.source_aliases.clear()
        self.settlement_roster.clear()
        self.settlement_tokens.clear()
        self.settlement_sides.clear()
        self.settlement_side = self.settlement_batch_side = None
        self.settlement_version = None
        self.last_roster_frame = roster.frame
        self.session_switches += 1

    def start_events(self, zero_origin_sequence=None, /, *, session, frame, sequence, allow_late_baseline=False, retained_zero_origin=False,
                     retained_partial_prefix=None):
        """Start at the guarded frame, normally the initial native baseline."""
        reasons = []
        if self.statistics is None:
            reasons.append('no statistics baseline')
        if self.event_stream is not None:
            reasons.append('event stream already open')
        if session != self.session:
            reasons.append(f'session {session!r} != {self.session!r}')
        if frame != self.last_frame:
            reasons.append(f'frame {frame} != {self.last_frame}')
        late = self.last_game_time != self.coverage_start
        if type(retained_zero_origin) is not bool:
            reasons.append('retained zero origin must be an explicit boolean')
        elif retained_zero_origin and (type(sequence) is not int
                or sequence != (0 if zero_origin_sequence is None else zero_origin_sequence) or late):
            reasons.append('retained native zero origin requires the initial uncommitted prefix')
        if zero_origin_sequence is not None and (not retained_zero_origin or type(zero_origin_sequence) is not int
                or not 0 <= zero_origin_sequence <= 9007199254740991):
            reasons.append('invalid trusted native zero-origin baseline')
        if late and not allow_late_baseline:
            reasons.append(f'time {self.last_game_time} != coverage start {self.coverage_start}')
        partial = retained_partial_prefix
        if partial is not None and (not self._events_only or retained_zero_origin
                or not isinstance(partial, dict) or partial.get('after') != sequence
                or type(partial.get('frame')) is not int or not 0 <= partial['frame'] <= frame
                or type(partial.get('game_time')) not in (int, float)
                or not math.isfinite(partial['game_time']) or not 0 <= partial['game_time'] <= self.last_game_time):
            reasons.append('retained partial prefix requires an event-only bounded initial prefix')
        if self.owner_map.unknown_token_cids and not self.source_attribution:
            reasons.append('unknown token sources: ' + ', '.join(sorted(self.owner_map.unknown_token_cids)))
        if self.owner_map.ambiguous_cids and not self.source_attribution:
            reasons.append('ambiguous sources: ' + ', '.join(sorted(self.owner_map.ambiguous_cids)))
        if self.mapping_conflicts and not self.source_attribution:
            reasons.append('mapping conflicts: ' + ', '.join(sorted(self.mapping_conflicts)))
        if reasons:
            raise ValueError('event barrier does not match the initial baseline: ' + '; '.join(reasons))
        self.statistics.event_coverage = True
        if retained_zero_origin:
            # A verified producer prefix extends event observation back to its
            # real zero fence. Keep every native counter/history read at its
            # actual acquisition time; this creates no zero counter snapshot.
            self.coverage_start = self.statistics.start_time = self.statistics.event_coverage_start = 0
            self.statistics.last_event_time = self.statistics.lifecycle_watermark = 0
            # The initial counter is still a real physical read. It is no
            # longer output before event observation, whose complete prefix
            # now starts at the producer's actual battle inception.
            self.statistics.initial_damage = {}
        try:
            self.event_stream = EventStream(self.statistics, session=session,
                                            baseline_frame=partial['frame'] if partial is not None else 0 if retained_zero_origin else frame,
                                            baseline_sequence=sequence)
            if retained_zero_origin:
                self.event_stream.game_time = 0
            elif partial is not None:
                # A retained event is a real past fact, not a past counter read.
                # Preserve the actual sample and its initial native values.
                start = partial['game_time']
                self.event_stream.game_time = start
                self.statistics.event_coverage_start = self.statistics.last_event_time = start
                self.statistics.lifecycle_watermark = start
                self.statistics.event_coverage_broken = True
                self.statistics.mark_skill_unknown()
        except ValueError:
            self.statistics.event_coverage = False
            raise
        if late:
            self.statistics.start_late_event_coverage()
        self.last_result = self.statistics.result()

    def accept_event(self, hp_evidence=None, damage_components=None, /, *, refresh_result=True, **event):
        if self.event_stream is None:
            raise StreamGap('event stream is unavailable')
        try:
            self._accept_event(hp_evidence, damage_components, **event)
        finally:
            if refresh_result:
                self.last_result = self.statistics.result()

    def _accept_event(self, hp_evidence=None, damage_components=None, /, **event):
        if self._events_only:
            self._accept_world_event(event, hp_evidence, damage_components)
            return
        kind = event.get('kind')
        if kind in ENEMY_STATE_KINDS:
            self.event_stream.accept(None, (), False, False, False, hp_evidence, damage_components, **event)
            return
        if kind == 'atomic_hp_commit':
            if type(damage_components) is ResourceDecision and damage_components.sources:
                damage_components = damage_components.for_player(self._resource_source)
            self.event_stream.accept(None, (), False, False, False, hp_evidence, damage_components, **event)
            return
        source = event.get('source')
        if self.statistics.settlement_enabled:
            if kind == 'damage_settlement':
                self.event_stream.accept(None, (), False, False, source not in self.settlement_tokens, hp_evidence, damage_components,
                    settlement_identity=self._settlement_identity(
                    source, event.get('source_character_uid')), **event)
                return
            if kind in SOURCE_EVENTS:
                identity = self._settlement_identity(source, event.get('source_character_uid'))
                if identity[0] == 'foreign':
                    # Check stream order, then retire a verified other-player
                    # event before CID-based legacy ownership or skill checks.
                    self.event_stream.accept(None, (), False, False, False, hp_evidence, damage_components,
                        settlement_identity=identity, **event)
                    return
                if self.settlement_version in (4, 5, 6, 7, 8):
                    event['settlement_identity'] = identity
                    if identity[0] == 'unknown' and source is not None:
                        # Modern observers provide actor evidence. A matching
                        # prefab alone cannot turn an unknown UID into our hit.
                        event['unresolved_source'] = True
            if kind in ('elemental_bar', 'skill_start', 'skill_end', 'character_born'):
                if (self.settlement_version in (6, 7, 8) and kind != 'elemental_bar'
                        and isinstance(source, str) and source in self.settlement_tokens):
                    # A summon can use its own skill. Its callbacks cannot
                    # start or end the summoning operator's skill window.
                    event['settlement_identity'] = ('summon', None, None)
                else:
                    event['settlement_identity'] = self._settlement_identity(
                        source, event.get('source_character_uid'))
        supplemental = kind in ('hp_damage', 'skill_start', 'skill_end', 'enemy_damage', 'character_born')
        if supplemental and self.event_stream.closed:
            # Supplemental evidence may still be in flight after authoritative
            # coverage ended. Drop it without raising again.
            return
        # Target-side HP evidence is supplemental. An unattributable HP record
        # must not tear down the authoritative damage/engagement stream; the
        # ordered receiver drops it while advancing the shared sequence.
        legacy_damage = kind in ('damage', 'elemental_burst', 'elemental_bar')
        if (self.statistics.settlement_enabled and legacy_damage and
                (source is not None or kind != 'elemental_burst') and
                (not isinstance(source, str) or not source)):
            event['unresolved_source'] = True
            self.event_stream.accept(None, (), False, False, False, hp_evidence, damage_components, **event)
            return
        if not supplemental and kind != 'elemental_burst' and (
                not isinstance(source, str) or not source):
            self.event_stream.stop()
            raise StreamGap('event source is invalid')
        blocked = (self.owner_map.unknown_token_cids | self.owner_map.ambiguous_cids
                   | self.mapping_conflicts)
        owner = self.owner_map.owners.get(source, self.source_aliases.get(source))
        if (self.source_attribution and kind in SOURCE_EVENTS and source is not None
                and (owner is None or source in blocked or owner in blocked)):
            if kind in ('damage', 'healing', 'elemental_bar', 'elemental_burst', 'shield_absorbed'):
                self.unknown_sources.add(source)
            event['unresolved_source'] = True
            self.event_stream.accept(None, (), False, False, False, hp_evidence, damage_components, **event)
            return
        if (not supplemental and source is not None
                and (source in blocked or self.owner_map.owners.get(source) in blocked)):
            self.event_stream.stop()
            raise StreamGap('event source is ambiguous')
        if kind == 'enemy_damage':
            self.event_stream.accept(None, (), False, False, False, hp_evidence, damage_components,
                enemy_damage_owner=owner if source not in blocked and owner not in blocked else None,
                **event)
            return
        verified_skill_end_owner = None
        if owner is not None and source not in self.statistics.owners:
            can_register = not (source in blocked or owner in blocked)
            if not can_register and not supplemental:
                self.event_stream.stop()
                raise StreamGap('event source cannot be registered')
            if can_register and kind == 'skill_end':
                # A character-finish callback may have no matching start or
                # native counter. Resolve it without creating a counter source.
                verified_skill_end_owner = owner
            elif can_register and not self._register(source, owner):
                self.event_stream.stop()
                raise StreamGap('event source cannot be registered')
        self.event_stream.accept(verified_skill_end_owner, (), False, False,
            owner is not None and source not in self.settlement_tokens, hp_evidence, damage_components, **event)

    @staticmethod
    def _world_player_accounts(context):
        return tuple(sorted((row['index'], row['uid']) for row in context['players']))

    @property
    def enemy_world_scope(self):
        """Scope of this shared reducer, including a verified terminal tail."""
        return dict(self._world_context['identity']) if self._world_context is not None else {}

    def _bind_world_context(self, sample, *, end_state):
        context = sample.get('autochess_context')
        if (native_autochess_event_baseline(sample)
                and tuple(context['identity'][key] for key in ('scope_key', 'phase', 'round')) == self._world_identity
                and self._world_player_accounts(context) == self._world_accounts):
            self._world_previous_context = self._world_context
            self._world_previous_actor_lookup = self._world_actor_lookup
            self._world_context = self._world_last_context = deepcopy(context)
            self._world_actor_lookup = native_actor_lookup(self._world_context)
        elif (end_state and self._world_native_session is not None
              and sample.get('native_session') == self._world_native_session):
            # A verified terminal handoff closes the old combat prefix. Its
            # events retain their original scope; END does not retag a backlog.
            self._world_context = self._world_last_context
        else:
            self._world_context = None
            self._world_previous_context = None
            self._world_actor_lookup = self._world_previous_actor_lookup = None

    def _world_event_gap(self, event):
        kind = event.get('kind')
        if kind in ENEMY_STATE_KINDS:
            self.statistics.mark_enemy_state_unknown()
        if kind == 'enemy_enter':
            self.statistics.mark_enemy_entry_unknown()
        elif kind == 'enemy_reborn':
            self.statistics.mark_enemy_phase_unknown()
        if kind in ('damage_settlement', 'enemy_damage', 'elemental_bar', 'elemental_burst'):
            self.statistics.observe_enemy_damage(complete=False)
        if kind in ('elemental_bar', 'elemental_burst') or (kind == 'damage_settlement'
                                                           and event.get('damage_type') == 5):
            self.statistics.record_settlement_bar(event.get('target_uid'), event.get('target'),
                event.get('target_instance'), 'unknown', None, None)

    def _world_settlement_identity(self, event):
        source = event.get('source')
        if source is not None and classify_unmapped_source(source) is not None:
            return 'foreign', None, None
        member = resolve_native_event_member(self._world_context, event, self._world_previous_context,
            lookup=self._world_actor_lookup, previous_lookup=self._world_previous_actor_lookup)
        if member is None:
            return 'unknown', None, None
        actor = member
        if member['is_token']:
            actor = (self._world_actor_lookup or lookup_native_actor)(self._world_context,
                cid=member['host_key'], data_uid=member['host_uid'])
            if actor is None or actor['is_token'] or actor['player_uid'] != member['player_uid']:
                return 'unknown', None, None
        return 'local', f"{actor['player_uid']}:{actor['cid']}#{actor['data_uid']}", actor['data_uid']

    def _accept_world_event(self, event, hp_evidence=None, damage_components=None, /):
        raw = event.get('replay_record') or event
        identity = native_autochess_event_identity(raw)
        payload = {key: value for key, value in event.items() if key != 'native_autochess_scope'}
        if event.get('kind') == 'atomic_hp_commit':
            # The shared HP account consumes only its own scope's coverage
            # decision. Foreign commits still advance the raw cursor.
            skip = self._world_context is None or identity != self._world_identity
            self.event_stream.accept(None, (), skip, True, False, hp_evidence, damage_components, **payload)
            return
        world_kind = event.get('kind') in ENEMY_STATE_KINDS or event.get('kind') in (
            'damage_settlement', 'elemental_bar', 'elemental_burst', 'enemy_damage')
        if (identity != self._world_identity or self._world_context is None or not world_kind):
            self.event_stream.accept(None, (), True, False, False, hp_evidence, damage_components, **payload)
            if world_kind and (identity is None or identity == self._world_identity):
                self._world_event_gap(event)
            return
        if event['kind'] in ENEMY_STATE_KINDS:
            self.event_stream.accept(None, (), False, False, False, hp_evidence, damage_components, **payload)
        elif event['kind'] in ('enemy_damage', 'elemental_burst'):
            # Current native settlements are authoritative; the legacy incoming
            # event is not a second HP deduction.
            self.event_stream.accept(None, (), True, False, False, hp_evidence, damage_components, **payload)
        else:
            self.event_stream.accept(None, (), False, True,
                False, hp_evidence, damage_components, settlement_identity=self._world_settlement_identity(raw), **payload)

    def _resource_source(self, source):
        """Narrow coverage only with a verified roster member or a proven exclusion."""
        key, uid = source.key, source.character_uid
        unknown = ('unknown', None, None)
        if key in self.mapping_conflicts or key in self.owner_map.ambiguous_cids:
            return unknown
        if classify_unmapped_source(key) is not None:
            if (key in self.owner_map.owners or key in self.source_aliases or key in self.unknown_sources
                    or key in self.owner_map.unknown_token_cids
                    or any(self._settlement_host(token) is not None
                           for token in self.settlement_tokens.get(key, ()))):
                return unknown
            return ('foreign', None, None)
        # Unlike a registered hit, an unbound write cannot use a name-only
        # host remap. Both the member key and data UID must agree.
        entries = self.settlement_roster.get(uid)
        if uid is None or not entries or len(entries) != 1:
            return unknown
        entry, = entries
        if entry.cid != key:
            return unknown
        actor = self._settlement_host(entry) if entry.is_token else entry
        if (actor is None or type(actor.player_side) is not int or actor.cid in self.mapping_conflicts
                or actor.cid in self.owner_map.ambiguous_cids):
            return unknown
        return self._settlement_owner(actor, actor_uid=actor.unique_id)

    def _settlement_identity(self, source, uid):
        """Resolve a hit using its UID and the battle's verified player side."""
        unknown = ('unknown', None, None)
        if not isinstance(source, str) or not source:
            return unknown
        if self.settlement_version in (6, 7, 8) and classify_unmapped_source(source) is not None:
            return ('foreign', None, None)
        if uid is None and self.settlement_version in (6, 7, 8):
            # A source key can be shared by several summons. Use it only if
            # their verified hosts agree on both operator and side.
            tokens = self.settlement_tokens.get(source)
            if not tokens or source in self.mapping_conflicts:
                return unknown
            hosts = set()
            for token in tokens:
                if self.settlement_roster.get(token.unique_id) != {token}:
                    return unknown
                host = self._settlement_host(token)
                if host is None or type(host.player_side) is not int:
                    return unknown
                hosts.add(host)
            if len({(host.cid, host.player_side) for host in hosts}) != 1:
                return unknown
            host = next(iter(hosts))
            return self._settlement_owner(host, actor_uid=host.unique_id if len(hosts) == 1 else None)
        if type(uid) is not int or uid <= 0:
            return unknown
        if classify_unmapped_source(source) is not None:
            return ('foreign', None, None)
        entries = self.settlement_roster.get(uid)
        if not entries or len(entries) != 1:
            return unknown
        entry, = entries
        actor = self._settlement_host(entry) if entry.is_token else entry
        if actor is None:
            return unknown
        if entry.cid != source and (source in self.mapping_conflicts
                                    or self.source_aliases.get(source) != actor.cid):
            return unknown
        return self._settlement_owner(actor, actor_uid=actor.unique_id)

    def _settlement_host(self, token):
        return verified_roster_token_host(token, self.settlement_roster.get(token.host_uid) or ())

    def _settlement_owner(self, actor, *, actor_uid):
        if self.settlement_version in (4, 5, 6, 7, 8):
            side = self.settlement_batch_side
        else:
            side = next(iter(self.settlement_sides)) if len(self.settlement_sides) == 1 else None
        if side is None:
            # A roster entry proves identity, even when the active player
            # side for this battle is not yet established.
            return ('unknown', actor.cid, actor_uid)
        if actor.player_side != side and not (actor.is_predefined and actor.player_side is None):
            return ('foreign', None, None)
        return ('local', actor.cid, actor_uid)

    def _register(self, cid: str, owner: str) -> bool:
        if cid in self.owner_map.owners and self.owner_map.owners[cid] != owner:
            self.mapping_conflicts.add(cid)
            return False
        try:
            self.statistics.register_source(cid, owner)
        except ValueError:
            self.mapping_conflicts.add(cid)
            return False
        self.owner_map.owners[cid] = owner
        return True

    def _bind_event_sources(self, roster, roster_map, events):
        # Roles may disappear from the active roster on retreat. Preserve
        # verified ownership evidence within this generation.
        for entry in roster.entries:
            self.settlement_roster.setdefault(entry.unique_id, set()).add(entry)
            if self.settlement_version in (6, 7, 8) and entry.is_token:
                self.settlement_tokens.setdefault(entry.cid, set()).add(entry)
            owner = roster_map.owners.get(entry.cid)
            if owner is not None:
                self.source_uid_owners.setdefault(entry.unique_id, set()).add(owner)
        for event in events:
            if not isinstance(event, dict) or event.get('kind') not in SOURCE_EVENTS:
                continue
            proof = event.get('proof')
            method = (proof['method'] if isinstance(proof, dict) and isinstance(proof.get('method'), str)
                      else event.get('skill_method'))
            if event.get('kind') == 'skill_end' and method == 'BasicSkill.OnCastFinish':
                # Cast state is supplemental actor evidence, not evidence that
                # this native instance contributes to a cumulative source row.
                continue
            source = event.get('source')
            uid = event.get('source_character_uid')
            if not isinstance(source, str) or not source or type(uid) is not int or not 0 < uid <= 0xffffffff:
                continue
            if self._settlement_identity(source, uid)[0] == 'foreign':
                # A foreign instance with the same prefab is not an ownership
                # witness for the local cumulative counter or skill window.
                continue
            self.source_observed_uids.setdefault(source, set()).add(uid)
        for source, uids in self.source_observed_uids.items():
            candidates = [self.source_uid_owners.get(uid, set()) for uid in uids]
            owners = set().union(*candidates)
            known = self.owner_map.owners.get(source, roster_map.owners.get(source))
            if len(owners) > 1 or (known is not None and owners and owners != {known}):
                self.mapping_conflicts.add(source)
            elif len(owners) == 1 and all(candidates):
                self.source_aliases[source], = owners
            elif known is not None or source in self.source_aliases:
                # A cumulative row combines identical native keys. A second,
                # unowned instance cannot be separated from a confirmed one.
                self.mapping_conflicts.add(source)
            if source in self.mapping_conflicts:
                self.statistics.mark_overkill_unknown(source)
                self.statistics.mark_engagement_unknown(source)
                self.statistics.invalidate_source_total(source)

    def _update_event_sources(self, roster, roster_map, events, settlement_version):
        self.source_attribution = True
        if type(settlement_version) is int:
            self.settlement_version = settlement_version
        side = roster.local_player_side if type(roster.local_player_side) is int else None
        if self.settlement_version in (4, 5, 6, 7, 8):
            # Guard changes the controller's side while the previous round is
            # still retiring. Keep the first verified side for this round.
            if self.settlement_side is None:
                self.settlement_side = side
            self.settlement_batch_side = side if side == self.settlement_side else None
            self.statistics.settlement_sides_known = self.settlement_side is not None
        else:
            if side is not None:
                self.settlement_sides.add(side)
            self.statistics.settlement_sides_known = len(self.settlement_sides) == 1
        self._bind_event_sources(roster, roster_map, events)

    def bind_terminal_event_sources(self, sample, roster, *, source_events=(), settlement_version=None,
                                    fresh_counters=None):
        """Use the cached guarded roster for tail identities, never for new counters."""
        if fresh_counters is not None:
            metadata = sample.get('battle_metadata') or {}
            if (type(fresh_counters) is not TerminalCounterResolution or self.statistics is None
                    or self.statistics.end_time is not None or self._events_only or self._character_counters
                    or sample.get('autochess_context')
                    or not (metadata.get('platform') == 'native_pc'
                            or metadata.get('platform') == 'android'
                            and self.statistics.damage_settlement_version == 8
                            and self.statistics.atomic_hp_settlement_version == 8)
                    or 'AUTOCHESS' in str(metadata.get('stage_id','')).upper()
                    or sample.get('session') != self.session or roster is not self.last_roster
                    or roster.frame != sample.get('frame')
                    or (self.last_frame,self.last_game_time) != (sample.get('frame'),sample.get('game_time'))
                    or fresh_counters.frame < self.last_frame or fresh_counters.game_time < self.last_game_time):
                raise FrameMismatch('fresh terminal counter does not continue this open ordinary battle adapter')
            # The old physical sample and roster keep their original clocks.
            # Only the independent certificate stages the existing final point.
            self.last_frame, self.last_game_time = fresh_counters.frame, fresh_counters.game_time
            self._pending_terminal_clock = self.session, self.last_frame, self.last_game_time
            self.statistics.advance(self.last_game_time)
            self.presence_complete = False
        if (self.statistics is None or self.statistics.end_time is not None
                or fresh_counters is None and self._pending_terminal_clock != (sample.get('session'), sample.get('frame'), sample.get('game_time'))
                or roster.frame != sample['frame']):
            raise FrameMismatch('terminal event sources require the pending guarded endpoint')
        if self.source_attribution:
            roster_map = _character_counter_map(sample) if self._character_counters else build_owner_map(roster)
            self._update_event_sources(roster, roster_map, source_events, settlement_version)

    def update(self, sample: dict, roster: RosterSnapshot, *, terminal=False, defer_finish=False,
               source_events=(), source_attribution=False, settlement_version=None) -> AdapterUpdate | None:
        """Apply one cumulative snapshot; returns None for duplicate frames."""
        frame = sample.get('frame')
        if not isinstance(frame, int) or isinstance(frame, bool) or frame != roster.frame:
            raise FrameMismatch('累计快照与编队快照逻辑帧不一致；请重新读取')
        if ('native_snapshot_witnesses' in sample
                and sample.get('native_counter_scope') != NATIVE_AUTOCHESS_CHARACTER_COUNTERS
                and not native_autochess_context_bound(sample)):
            raise MappingUnavailable('原生累计或编队不可用，尚未取得可靠的卫戍事件身份；保留队列重试')
        if (self.statistics is not None and sample.get('session') == self.session
                and sample.get('native_counter_scope') == 'events_only' and not self._events_only):
            raise MappingUnavailable('统计来源已转为按玩家事件归属，等待新的战局代次；拒绝复用按角色名累计')
        metadata = sample.get('battle_metadata') or {}
        native_abandon = (terminal and sample.get('state') == 2
                          and metadata.get('platform') == 'native_pc'
                          and metadata.get('outcome') == 'abandoned'
                          and metadata.get('evidence'))
        end_state = sample.get('state') == 3 or native_abandon
        if defer_finish and not terminal:
            raise FrameMismatch('deferred finish requires a verified terminal snapshot')
        if (defer_finish and self._pending_terminal_clock is not None
                and (sample.get('session'), frame, sample['game_time']) != self._pending_terminal_clock):
            raise FrameMismatch('pending terminal revision must retain its exact battle and endpoint')
        if terminal and (not end_state or self.statistics is None
                         or sample['session'] != self.session or self.last_game_time is None):
            raise FrameMismatch('结算修订必须属于已有观察战局的原生结束状态')
        if terminal and (sample['game_time'] < self.last_game_time or
                         (self.statistics.end_time is not None and
                          sample['game_time'] != self.statistics.end_time)):
            raise FrameMismatch('结算修订不能改变冻结的游戏时间')
        if (self.lifecycle_managed and self.statistics is not None
                and sample['session'] != self.session):
            raise FrameMismatch('lifecycle owner must retire the previous session explicitly')
        if self.statistics is None or sample['session'] != self.session:
            if self.statistics is not None:
                self._freeze()
                self.statistics = None
            self._begin(sample, roster)
        if self._events_only:
            self._bind_world_context(sample, end_state=end_state)
        game_time = sample['game_time']
        settling = self.statistics.end_time is not None
        if settling and (frame != self.last_frame or game_time != self.statistics.end_time
                         or not end_state):
            raise FrameMismatch('结算修订必须属于同局、同帧、同时间的结束快照')
        if not settling and self.last_game_time is not None and not terminal:
            if game_time < self.last_game_time:
                if self.lifecycle_managed:
                    raise FrameMismatch('lifecycle owner must establish a new generation for a clock reset')
                # A battle clock cannot move backwards in one session. Treat it
                # as a new observation session rather than mixing samples.
                self._freeze()
                self.statistics = None
                self._begin(sample, roster)
            elif game_time == self.last_game_time:
                if (not self._events_only and frame == self.last_frame and source_attribution and not self.source_attribution
                        and self.event_stream is None):
                    # A paused battle can expose its first event barrier on
                    # the last native frame. Keep its counters and accept the
                    # paired roster as event-source evidence for that barrier.
                    self._update_event_sources(roster, build_owner_map(roster), (), settlement_version)
                return None
        if self.last_frame is not None and frame == self.last_frame and not terminal and not settling:
            return None
        if self._events_only:
            # Advance only the shared clock. CID rows remain raw diagnostics;
            # they never become a per-player zero or cumulative counter.
            if settling:
                return None
            self.statistics.snapshot(game_time, {})
            if terminal and not defer_finish and self.statistics.end_time is None:
                self.statistics.finish(game_time)
            self.last_frame, self.last_game_time = frame, game_time
            self.last_roster, self.last_roster_frame = roster, roster.frame
            self.presence_complete = False
            self.missing_fields.add('native_player_counters')
            self.snapshot_revision += 1
            self.last_result = self.statistics.result()
            if defer_finish:
                self._pending_terminal_clock = (self.session, frame, game_time)
            return AdapterUpdate(self.session, game_time, self.result(roster),
                                 missing_fields=('native_player_counters',), roster_frame=roster.frame)
        roster_map = _character_counter_map(sample) if self._character_counters else build_owner_map(roster)
        # Prepare only the small ownership index. A rejected cumulative frame
        # must not publish unknown/conflict state or stop the accepted stream.
        ownership = OwnerMap(
            owners=dict(self.owner_map.owners),
            unknown_token_cids=set(self.owner_map.unknown_token_cids),
            ambiguous_cids=set(self.owner_map.ambiguous_cids),
            roster_entries=dict(self.owner_map.roster_entries),
            unresolved_token_entries={cid: set(entries) for cid, entries
                                      in self.owner_map.unresolved_token_entries.items()})
        conflicts = set(self.mapping_conflicts)
        for cid, owner in roster_map.owners.items():
            if cid in ownership.owners and ownership.owners[cid] != owner:
                conflicts.add(cid)
                continue
            ownership.owners.setdefault(cid, owner)
            unresolved = ownership.unresolved_token_entries.get(cid)
            if unresolved and cid not in roster_map.ambiguous_cids:
                # A new deployment with the same prefab cannot explain an old
                # unresolved cumulative contribution. Only the exact retained
                # token/host witness may resolve temporary missing-host data.
                current = {entry for entry in roster.entries if entry.cid == cid and entry.is_token}
                if unresolved <= current:
                    ownership.unknown_token_cids.discard(cid)
                    ownership.unresolved_token_entries.pop(cid, None)
        ownership.unknown_token_cids |= roster_map.unknown_token_cids
        for cid, entries in roster_map.unresolved_token_entries.items():
            ownership.unresolved_token_entries.setdefault(cid, set()).update(entries)
        ownership.ambiguous_cids |= roster_map.ambiguous_cids
        conflicts.update(entry.cid for entry in roster.entries
                         if entry.is_predefined and not entry.is_token
                         and entry.cid in roster_map.ambiguous_cids)
        ownership.roster_entries.update(roster_map.roster_entries)
        blocked = ownership.unknown_token_cids | ownership.ambiguous_cids | conflicts
        attribution = self.source_attribution or source_attribution
        if sample.get('rows') and not attribution and not any(
                isinstance(row.get('id'), str)
                and (owner := ownership.owners.get(row['id'], self.source_aliases.get(row['id']))) is not None
                and row['id'] not in blocked and owner not in blocked
                and _counter(row) is not None for row in sample['rows']):
            # Missing a host is provisional; contradictory positive ownership
            # is not. A rejected counter frame cannot erase a verified clash
            # and later reuse the same cumulative key as if it never occurred.
            self.mapping_conflicts.update(conflicts)
            self.owner_map.ambiguous_cids.update(roster_map.ambiguous_cids)
            raise MappingUnavailable('统计条目存在但无法可靠归属；拒绝发布')
        self.owner_map, self.mapping_conflicts = ownership, conflicts
        if attribution:
            self._update_event_sources(roster, roster_map, source_events, settlement_version)
            blocked = (self.owner_map.unknown_token_cids | self.owner_map.ambiguous_cids
                       | self.mapping_conflicts)
        self.last_roster_frame = roster.frame
        if self.event_stream is not None and blocked and not self.source_attribution:
            self.event_stream.stop()
        counters, types_update = self._counter_rows(sample.get('rows', ()), roster, blocked)
        if not counters and sample.get('rows') and not self.source_attribution:
            raise MappingUnavailable('统计条目存在但无法可靠归属；拒绝发布')
        if terminal:
            if defer_finish:
                if game_time > self.last_game_time:
                    self.statistics.snapshot(game_time, counters)
                changed = self.statistics.revise_pending_totals(game_time, counters)
            elif self.statistics.end_time is None:
                if self.event_stream is not None and self.event_stream.frame != frame:
                    self.statistics.mark_enemy_entry_unknown()
                    self.statistics.mark_enemy_phase_unknown()
                    self.statistics.mark_enemy_state_unknown()
                if game_time > self.last_game_time:
                    self.statistics.snapshot(game_time, counters)
                self.finish(game_time)
            if not defer_finish:
                changed = self.statistics.correct_final_totals(counters)
        elif settling:
            changed = self.statistics.settle_snapshot(counters)
        else:
            self.statistics.snapshot(game_time, counters)
            changed = True
        if (self.last_roster is not None and self.last_game_time is not None
                and game_time > self.last_game_time and not settling):
            delta = game_time - self.last_game_time
            if self.presence_gap:
                self.presence_gap = False
                self.presence_complete = False
            elif self._native_presence and delta > 5:
                # A span larger than a full recent window cannot represent
                # continuous sampling of deployments and removals.
                self.presence_complete = False
            elif self.last_roster.present_known and roster.present_known:
                if self.presence_complete:
                    for owner in self._present_owners(self.last_roster):
                        self.presence_seconds[owner] = self.presence_seconds.get(owner, 0.0) + delta
            else:
                self.presence_complete = False
        if not roster.present_known or sample.get('presence_duration_supported') is False:
            self.presence_complete = False
        if (changed or roster != self.last_roster
                or any(self.last_types.get(cid) != values for cid, values in types_update.items())):
            self.snapshot_revision += 1
        self.last_types.update(types_update)
        self.types_current = set(types_update)
        self.last_roster = roster
        self.last_frame = frame
        self.last_game_time = game_time
        self.last_result = self.statistics.result()
        if defer_finish:
            self._pending_terminal_clock = (self.session, frame, game_time)
        return AdapterUpdate(
            session=self.session, game_time=game_time, result=self.last_result,
            unknown_sources=tuple(sorted(self.unknown_sources)),
            non_team_sources=tuple(sorted(self.non_team_sources)),
            unmapped_tokens=tuple(sorted(self.owner_map.unknown_token_cids)),
            missing_fields=tuple(sorted(self.missing_fields)),
            roster_frame=roster.frame)

    def finish(self, game_time: float | None = None, *, terminal_time_known=True) -> dict:
        if self.statistics is None or self.last_game_time is None:
            return self.last_result or {'rows': {}}
        if self.statistics.end_time is not None:
            self.statistics.seal_totals()
            self.last_result = self.statistics.result()
            return self.last_result
        end = game_time if game_time is not None else self.last_game_time
        if self.event_stream is not None and not self.event_stream.closed:
            if self.event_stream.game_time < end:
                self.statistics.mark_enemy_entry_unknown()
                self.statistics.mark_enemy_phase_unknown()
                self.statistics.mark_enemy_state_unknown()
            if terminal_time_known:
                self.event_stream.stop(complete=True)
            else:
                self.event_stream.stop(complete=True, terminal_time_known=False)
        if terminal_time_known:
            self.statistics.finish(end)
        else:
            self.statistics.invalidate_rates()
        # A frozen battle has no future observation: last reliable cumulative
        # counters are final. A gap-invalidated source stays unknown.
        self.statistics.seal_totals()
        self.last_result = self.statistics.result()
        self.finished_session = self.session
        return self.last_result

    def _counter_rows(self, rows, roster, blocked):
        """One owner/exclusion path for normal and owned terminal snapshots."""
        counters: dict[str, dict[str, float]] = {}
        types_update: dict[str, dict[str, float]] = {}
        roster_keys = {entry.cid for entry in roster.entries}
        for row in rows:
            cid = row.get('id')
            if not isinstance(cid, str) or not cid:
                continue
            owner = self.owner_map.owners.get(cid, self.source_aliases.get(cid))
            if owner is None or cid in blocked or owner in blocked:
                counter = _counter(row)
                if counter is not None:
                    self.unattributed_output[cid] = counter
                # Ambiguous or conflicting keys may still hide team output;
                # only a key with no owner evidence at all can be classified.
                classified = (classify_unmapped_source(cid, roster_keys)
                              if owner is None and cid not in blocked else None)
                if classified is None:
                    self.unknown_sources.add(cid)
                    self.non_team_sources.pop(cid, None)
                else:
                    self.non_team_sources[cid] = classified
                    self.unknown_sources.discard(cid)
                continue
            counter = _counter(row)
            if counter is None:
                self.missing_fields.add(cid)
                continue
            if not self._register(cid, owner):
                continue
            self.non_team_sources.pop(cid, None)
            if self.source_attribution:
                self.unknown_sources.discard(cid)
            counters[cid] = counter
            name = row.get('name')
            if cid == owner and name and name != owner:
                self.presented_names[owner] = name
            damage_types = _types(row)
            if damage_types is not None:
                types_update[cid] = damage_types
        return counters, types_update

    def revise_terminal_counters(self, resolution, /):
        """Apply an independently validated final snapshot, never cached rows."""
        if (type(resolution) is not TerminalCounterResolution or self.statistics is None
                or self.statistics.end_time is not None or resolution.frame != self.last_frame
                or resolution.game_time != self.last_game_time
                or self._pending_terminal_clock != (self.session, resolution.frame, resolution.game_time)):
            raise AdapterError('终局累计证书与当前待关闭端点不符')
        blocked = self.owner_map.unknown_token_cids | self.owner_map.ambiguous_cids | self.mapping_conflicts
        rows = [dict(zip(ROW_FIELDS, fields)) for fields in resolution.rows]
        counters, types = self._counter_rows(rows, self.last_roster, blocked)
        if not counters and rows and not self.source_attribution:
            raise MappingUnavailable('统计条目存在但无法可靠归属；拒绝发布')
        if not self.statistics.sources.keys() <= counters.keys():
            raise AdapterError('终局累计缺少此前已观察的统计键')
        changed = self.statistics.revise_pending_totals(self.last_game_time, counters)
        self.last_types.update(types)
        self.types_current = set(types)
        self.snapshot_revision += 1
        return changed

    @staticmethod
    def _present_owners(roster: RosterSnapshot) -> set[str]:
        if not roster.present_known:
            return set()
        present = roster.present_unique_ids
        return {entry.cid for entry in roster.entries
                if not entry.is_token and entry.unique_id in present}

    def result(self, roster: RosterSnapshot | None = None) -> dict:
        """Return statistics rows enriched with type totals and presence."""
        if self.last_result is None:
            return {'rows': {}}
        result = dict(self.last_result)
        roster = roster if roster is not None else self.last_roster
        present_ids = roster.present_unique_ids if roster else frozenset()
        present_known = roster.present_known if roster else False
        unknown_present: set[int] = set()
        owners_present: dict[str, bool] = {}
        if present_known:
            known_uids = {e.unique_id for e in roster.entries}
            unknown_present = set(present_ids) - known_uids
            for owner in result['rows']:
                owners_present[owner] = any(
                    entry.unique_id in present_ids
                    for entry in roster.entries
                    if entry.cid == owner and not entry.is_token)
        rows = {}
        for owner, row in result['rows'].items():
            enriched = dict(row)
            sources = [cid for cid, mapped in self.statistics.owners.items()
                       if mapped == owner]
            known_types = [self.last_types[cid] for cid in sources
                           if cid in self.last_types]
            enriched['damage_by_type'] = (
                {kind: sum(values[kind] for values in known_types)
                 for kind in DAMAGE_TYPES} if known_types else {})
            burst = enriched.get('burst_added_settlement')
            if burst is not None:
                types = dict(enriched['damage_by_type'])
                types['elemental'] = types.get('elemental', 0.0) + burst
                enriched['damage_by_type'] = types
            enriched['types_available'] = bool(known_types) or burst is not None
            enriched['types_stale'] = ((not sources or any(
                cid not in self.types_current for cid in sources))
                and burst is None)
            enriched['present'] = owners_present.get(owner) if present_known else None
            enriched['presence_seconds'] = (self.presence_seconds.get(owner, 0.0)
                                            if self.presence_complete and present_known else None)
            enriched['presence_complete'] = self.presence_complete
            enriched['sources'] = sorted(
                cid for cid, mapped in self.owner_map.owners.items() if mapped == owner)
            enriched['name'] = (self.presented_names.get(owner)
                                or self._character_names.get(owner)
                                or owner)
            rows[owner] = enriched
        result['rows'] = rows
        result['present_known'] = present_known
        result['unknown_present_unique_ids'] = sorted(unknown_present)
        result['unknown_sources'] = sorted(self.unknown_sources)
        result['non_team_sources'] = sorted(self.non_team_sources)
        result['non_team_output'] = {
            cid: dict(values) for cid, values in sorted(self.unattributed_output.items())
            if cid in self.non_team_sources}
        result['unmapped_tokens'] = sorted(self.owner_map.unknown_token_cids)
        result['ambiguous_sources'] = sorted(self.owner_map.ambiguous_cids)
        result['mapping_conflicts'] = sorted(self.mapping_conflicts)
        result['missing_fields'] = sorted(self.missing_fields)
        # Team totals require every source to be attributed: an unattributable
        # (or ambiguous) source may hide team output, so it overrides the core
        # per-source completeness flag. Classified non-team sources do not.
        result['totals_complete'] = bool(result.get('totals_complete')) and not (
            self.unknown_sources or self.owner_map.unknown_token_cids
            or self.owner_map.ambiguous_cids or self.mapping_conflicts
            or self.missing_fields)
        if self._events_only:
            result['totals_complete'] = False
            result['native_counter_scope'] = 'unavailable'
        elif self._character_counters:
            result['totals_complete'] = False
            result['native_counter_scope'] = NATIVE_AUTOCHESS_CHARACTER_COUNTERS
        result['adapter_session'] = self.session
        result['snapshot_revision'] = self.snapshot_revision
        return result
