"""Validate an ordered event stream before submitting it to Statistics.

The producer must provide a barrier taken after the complete baseline and a
monotonic sequence shared by all emitted events and watermarks. A watermark is
valid only after all events through its sequence have been delivered. This
receiver cannot establish those producer guarantees by itself.
"""
from collections.abc import Mapping
from copy import deepcopy
from math import isfinite

from stats_core import ENEMY_STATE_KINDS, Statistics
from deployment_lifecycle import lifecycle_proof
from atomic_components import ComponentResolution, LedgerHit, UnappliedModifier
from atomic_hp import ResourceDecision, atomic_hp_provenance, preflight_settlements
from event_probe import (BarrierBusy, StreamGap, contract_for, event_processing_payload,
                         MUMU_CONTRACT, MUMU_C8_CONTRACT)


_RECORD_SCALARS = frozenset((str, int, float, bool, type(None)))


def reducer_input(event, batch, capability):
    """Bind a preflighted decision once, before any roster-specific projection."""
    payload = event_processing_payload(event, atomic_hp=batch.hp, capability=capability)
    decision = batch.decision(event)
    if capability != 8:
        return atomic_hp_provenance(event, batch.hp), decision, payload
    if event['kind'] == 'damage_settlement':
        seq = event['sequence']
        if seq not in batch.hp:
            raise StreamGap('ledger hit lacks a preflighted receipt')
        hp = batch.hp[seq]
        if type(decision) is UnappliedModifier:
            if hp != 0:
                raise StreamGap('unapplied modifier lacks confirmed zero HP')
        else:
            decision = LedgerHit(seq, event.get('source_instance_uid'), event.get('target_uid'),
                                 event['damage_type'], hp, decision)
    return None, decision, payload


def copy_event_record(record, memo=None):
    """Detach the replay receipt. Most wire fields are immutable JSON scalars."""
    return _copy_record_value(record, {} if memo is None else memo)


def _copy_record_value(value, memo):
    kind = type(value)
    if kind is not dict and kind is not list:
        return deepcopy(value, memo)
    identity = id(value)
    if identity in memo:
        return memo[identity]
    if kind is list:
        result = []
        memo[identity] = result
        for item in value:
            result.append(item if type(item) in _RECORD_SCALARS else _copy_record_value(item, memo))
        return result
    result = {}
    memo[identity] = result
    for key, item in value.items():
        if type(key) is not str:
            key = deepcopy(key, memo)
        result[key] = item if type(item) in _RECORD_SCALARS else _copy_record_value(item, memo)
    return result


class EventReceipts(Mapping):
    """An append-only index of privately owned replay proofs.

    Capture and multiplayer each detach incoming records once. A staged tail
    owns a separate index, but can share the sealed payloads. Public lookups
    return independent values. Internal validators borrow the raw dict only
    for equality checks and must never give those values to a reducer.
    """

    def __init__(self):
        self._records = {}

    def __len__(self):
        return len(self._records)

    def __iter__(self):
        return iter(self._records)

    def __contains__(self, sequence):
        return sequence in self._records

    def __getitem__(self, sequence):
        return copy_event_record(self._records[sequence])

    def __deepcopy__(self, memo):
        result = EventReceipts()
        memo[id(self)] = result
        result._records = self._records.copy()
        return result

    def _append_owned(self, sequence, payload):
        """Transfer an already detached payload. Every retained alias is read-only."""
        if sequence in self._records:
            raise StreamGap('event receipt already accepted')
        self._records[sequence] = payload

    def matches(self, sequence, payload):
        return sequence in self._records and self._records[sequence] == payload

    def preflight_settlements(self, events, version, capability, **bounds):
        # The HP preflight compares nested literal types, not Python equality.
        return preflight_settlements(events, version, capability, receipts=self._records, **bounds)

    def resolve_settlements(self, events, version, capability, **bounds):
        batch = self.preflight_settlements(events, version, capability, **bounds)
        return batch.hp, batch.components


def validate_event_binding(sample, *payloads):
    """Compatibility entry point for recordings without a live probe owner."""
    descriptor = next((p['probe_contract'] for p in payloads
                       if isinstance(p, dict) and 'probe_contract' in p), None)
    contract_for(sample=sample, descriptor=descriptor).validate_binding(sample, *payloads)


def validate_native_event_batch(sample, through, batch, *, stream=None):
    """Compatibility name; the selected contract validates a bounded prefix."""
    contract_for(sample=sample, descriptor=batch.get('probe_contract')).validate_batch(
        sample, through, batch, stream=stream)


def baseline_barrier(before, sample, after, *, contract=None):
    """Validate two producer marks surrounding one frame-guarded baseline.

    The producer must increment epoch on *entry* to every relevant callback,
    track callbacks until return, and return marks in the same serialization
    domain as those callbacks. Equal sequence alone does not prove quiescence.
    """
    if contract is None:
        contract = contract_for(sample=sample, descriptor=after.get('probe_contract') if isinstance(after, dict) else None)
    contract.validate_binding(sample, before, after)

    def valid_integer(value):
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    try:
        for mark in (before, after):
            if (not all(valid_integer(mark[k]) for k in ('sequence', 'epoch', 'active', 'frame'))
                    or mark.get('error') or mark.get('stopped')
                    or not isinstance(mark['game_time'], (int, float))
                    or isinstance(mark['game_time'], bool)
                    or not isfinite(mark['game_time']) or mark['game_time'] < 0):
                raise StreamGap('invalid or non-quiescent producer mark')
            if mark['active'] != 0:
                hooks = mark.get('active_hooks') or []
                detail = ', '.join(str(name) for name in hooks[:4])
                raise BarrierBusy('callback is in flight' + (': ' + detail if detail else ''))
        shared_scope = 'damage_settlement_scope' in before and 'damage_settlement_scope' in after
        if (any(before[k] != after[k] for k in ('sequence', 'epoch', 'frame', 'game_time'))
                or (shared_scope and before['damage_settlement_scope'] != after['damage_settlement_scope'])
                or sample['frame'] != after['frame']
                or sample['game_time'] != after['game_time']):
            changed = [key for key in ('sequence', 'epoch', 'frame', 'game_time') if before[key] != after[key]]
            if shared_scope and before['damage_settlement_scope'] != after['damage_settlement_scope']:
                changed.append('damage_settlement_scope')
            changed.extend('snapshot_' + key for key in ('frame', 'game_time') if sample[key] != after[key])
            raise BarrierBusy('baseline crossed an event or game frame (' + ', '.join(changed) + ')')
    except (KeyError, TypeError):
        raise StreamGap('incomplete producer mark or baseline') from None
    return after['sequence']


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
            or not isfinite(when) or when < 0):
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
                or not isfinite(when) or when < 0):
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


def snapshot_cut(sample, mark, contract, window=None):
    """Recover the admitted sequence without inventing a mark at the sample clock."""
    if window is None or 'ordinary_event_window' not in window:
        return baseline_barrier(mark, sample, mark, contract=contract)
    cut = _verify_ordinary_event_window(window.get('before'), sample, mark,
                                        window['ordinary_event_window'], contract=contract)
    if type(window.get('sequence')) is not int or window['sequence'] != cut:
        raise StreamGap('ordinary event window cut changed')
    return cut


class EventStream:
    def __init__(self, statistics: Statistics, *, session, baseline_frame,
                 baseline_sequence, retain_owned_replay_records=False):
        if (session != statistics.session or not statistics.baseline_ready
                or not statistics.event_coverage or statistics.event_coverage_end is not None
                or not self._nonnegative_int(baseline_frame)
                or not self._nonnegative_int(baseline_sequence)):
            raise ValueError('a covered baseline and its ordered barrier are required')
        self.statistics = statistics
        self.session = session
        self.baseline_sequence = baseline_sequence
        self.baseline_frame = baseline_frame
        self.sequence = baseline_sequence
        self.frame = baseline_frame
        self.game_time = statistics.now
        self.received = EventReceipts()
        # The scoped multiplayer receiver already detached each raw record
        # from the transport. Its private receipt stores only read that copy.
        self._retain_owned_replay_records = retain_owned_replay_records
        self.closed = False

    @staticmethod
    def _nonnegative_int(value):
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    def stop(self, *, complete=False, terminal_time_known=True):
        if not self.closed:
            if terminal_time_known:
                self.statistics.invalidate_events(self.game_time, complete=complete)
            else:
                self.statistics.invalidate_events(self.game_time, complete=complete,
                                                  terminal_time_known=False)
            self.closed = True

    def _fail(self, message):
        self.stop()
        raise StreamGap(message)

    def _record_receipt(self, sequence, frame, game_time, payload, replay_record):
        if replay_record is None or not self._retain_owned_replay_records:
            payload = copy_event_record(payload)
        self.received._append_owned(sequence, payload)
        self.sequence = sequence
        self.frame = frame
        self.game_time = game_time

    def _observe_unresolved_source(self, source, source_keys, kind, amount, target_instance, *, damage_type):
        for key in source_keys or (source,):
            self.statistics.observe_unresolved_source(kind, key, amount, target_instance,
                                                      damage_type=damage_type)

    def _mark_settlement_skill_unassigned(self, source, source_keys, method, reason):
        for key in source_keys or (source,):
            self.statistics.mark_settlement_skill_unassigned(key, method, reason)

    def accept(self, verified_skill_end_owner=None, unresolved_source_keys=(), skip_scope=False, world_only=False, verified_body_source=False, hp_evidence=None, damage_components=None, /, *, session, sequence, frame,
               game_time, source, kind, amount,
               target=None, real_delta=None, hp_before=None, hp_after=None,
               killed=None, target_type=None, damage_type=None,
               cancel_reason=None, shield_absorbed=None, target_instance=None,
               target_uid=None, enemy_damage_owner=None,
               skill_key=None, skill_id=None, skill_name=None, skill_reason=None,
               skill_method=None, skill_wait_for_end=None, source_instance_uid=None, actor_lifecycle=None, skill_cast_invocation=None,
               phase_total_hp=None, phase_count=None, phase_from_birth=None,
               enemy_entry_attributes=None, enemy_birth_proof=None, elemental_bar_birth=None, finish_reason=None, enemy_max_hp=None, enemy_regen_ticks=None,
               mitigation_before=None, mitigation_after=None,
               source_character_uid=None, unresolved_source=False, settled_after_nested_kill=False,
               settlement_complete=None, nominal_amount=None, settlement_identity=None,
               replay_record=None):
        if self.closed:
            raise StreamGap('event stream is closed')
        payload = replay_record
        if payload is None:
            payload = (session, frame, game_time, source, kind, amount,
                       target, real_delta, hp_before, hp_after, killed,
                       target_type, damage_type, cancel_reason, shield_absorbed,
                       target_instance, target_uid, enemy_damage_owner,
                       skill_key, skill_id, skill_name, skill_reason, skill_method, skill_wait_for_end,
                       phase_total_hp, phase_count, phase_from_birth, enemy_entry_attributes, enemy_birth_proof, elemental_bar_birth,
                       finish_reason, enemy_max_hp, enemy_regen_ticks, mitigation_before, mitigation_after,
                       source_character_uid, unresolved_source, settled_after_nested_kill,
                       settlement_complete, nominal_amount, settlement_identity, source_instance_uid, actor_lifecycle, skill_cast_invocation)
        if session != self.session or not self._nonnegative_int(sequence):
            self._fail('session or sequence is invalid')
        if sequence <= self.sequence:
            if self.received.matches(sequence, payload):
                return
            self._fail('event replay conflicts or precedes baseline')
        if sequence != self.sequence + 1:
            self._fail('event sequence gap')
        if (not self._nonnegative_int(frame) or frame < self.frame
                or not isinstance(game_time, (int, float)) or isinstance(game_time, bool)
                or not isfinite(game_time) or game_time < self.game_time
                or (frame == self.frame and game_time != self.game_time)):
            self._fail('event clock is out of order')
        if type(skip_scope) is not bool:
            self._fail('invalid consumer scope decision')
        if type(world_only) is not bool:
            self._fail('invalid world reducer decision')
        if type(verified_body_source) is not bool:
            self._fail('invalid consumer body-source decision')
        if hp_evidence is not None and (type(hp_evidence) is not bool or kind != 'damage_settlement'
                or type(self.statistics.damage_settlement_version) is not int
                or self.statistics.damage_settlement_version != 8):
            self._fail('invalid consumer HP evidence decision')
        ledger_hit = kind == 'damage_settlement' and self.statistics.atomic_hp_settlement_version == 8
        if ledger_hit or type(damage_components) in (LedgerHit, UnappliedModifier):
            decision = damage_components
            if (not ledger_hit or self.statistics.damage_settlement_version != 8
                    or type(decision) not in (LedgerHit, UnappliedModifier) or hp_evidence is not None
                    or type(amount) is not int or amount != 0
                    or (sequence, source_instance_uid, target_uid, damage_type) != (
                        decision.sequence, decision.source_instance_uid, decision.target_uid, decision.damage_type)):
                self._fail('invalid consumer ledger hit binding')
        if type(damage_components) is UnappliedModifier:
            # This positional-only decision cannot be supplied by the original.
            # Retain order and deduplication without observing a deployment,
            # starting a skill, altering an elemental bar or paying a hit.
            if not skip_scope and (not settlement_identity or settlement_identity[0] != 'foreign'):
                self.statistics.unapplied_modifiers += 1
            self._record_receipt(sequence, frame, game_time, payload, replay_record)
            return
        if kind == 'atomic_hp_commit':
            if (type(self.statistics.damage_settlement_version) is not int
                    or self.statistics.damage_settlement_version != 8 or source is not None
                    or type(amount) not in (int, float) or amount != 0):
                self._fail('undeclared atomic HP receipt')
            # Only the local preflight and scope resolver supply this positional
            # decision. The wire cannot assert coverage, ownership or payment.
            decision = damage_components
            if decision is not None and (type(decision) is not ResourceDecision
                    or self.statistics.atomic_hp_settlement_version != 8 or decision.sequence != sequence):
                self._fail('invalid consumer resource decision')
            if not skip_scope and self.statistics.atomic_hp_settlement_version == 8:
                self.statistics.observe_resource_commit(decision, world_only=world_only)
            self._record_receipt(sequence, frame, game_time, payload, replay_record)
            return
        if not ledger_hit and damage_components is not None and (type(damage_components) is not ComponentResolution
                or kind != 'damage_settlement' or self.statistics.damage_settlement_version != 8
                or self.statistics.atomic_hp_settlement_version not in (4, 5, 6, 7)):
            self._fail('invalid consumer component decision')
        if skip_scope:
            # This record belongs to another native phase/round, or its scope
            # cannot be proved. Consume its protocol receipt without letting
            # old elemental bars, skills or amounts touch this scoped core.
            # Positional-only: a producer field cannot select this path.
            self._record_receipt(sequence, frame, game_time, payload, replay_record)
            return
        if (self.statistics.settlement_enabled and settlement_identity
                and settlement_identity[0] == 'foreign'):
            # The roster/UID proved this event belongs to another player.
            # It shares the global sequence, but no local skill activation or
            # local legacy damage/HP account can validate its actor evidence.
            elemental_burst = (kind == 'elemental_burst'
                               or kind == 'damage_settlement' and damage_type == 5)
            if kind == 'elemental_bar':
                self.statistics.record_settlement_bar(target_uid, target, target_instance,
                                                       'foreign', None, None, sequence=sequence, frame=frame, game_time=game_time, birth=elemental_bar_birth)
            elif elemental_burst and not ledger_hit:
                for uid, bar in tuple(self.statistics.settlement_bars.items()):
                    if uid == target_uid or bar[1] == target_instance:
                        self.statistics.discard_settlement_bar(uid)
            self._record_receipt(sequence, frame, game_time, payload, replay_record)
            return
        ignore_unmatched_native_cast = False
        native_cast = (skill_method or target_instance) == 'BasicSkill.OnCastFinish'
        skill_actor = (settlement_identity[2] if settlement_identity and settlement_identity[0] == 'local'
                       else source_character_uid if not self.statistics.settlement_enabled else None)
        retired_skill = (kind in ('skill_start', 'skill_end') and settlement_identity
            and settlement_identity[0] == 'local' and self.statistics.deployment_lifecycle.is_retired(
                settlement_identity[1], settlement_identity[2], source_instance_uid))
        try:
            if skill_cast_invocation is not None and (type(skill_cast_invocation) is not int
                    or not 0 < skill_cast_invocation <= 9007199254740991
                    or type(source_instance_uid) is not int or source_instance_uid <= 0
                    or (skill_method or target_instance) not in ('BasicSkill.OnCastFinish', 'Character.OnAfterSkill', 'Character.OnSkillFinish', 'Character.SwitchOutFromSkillState')):
                raise ValueError('invalid native skill invocation')
            if native_cast and not retired_skill:
                self.statistics._validate_skill_cast_state(
                    kind, 'BasicSkill.OnCastFinish', skill_reason, skill_wait_for_end, skill_key, skill_id)
                if self.statistics.settlement_enabled:
                    state, owner, actor = settlement_identity or ('unknown', None, None)
                    matches = (state == 'local' and actor is not None
                               and self.statistics._native_cast_window_matches(
                                   self.statistics.settlement_skill_active.get((owner, actor)),
                                   source, skill_key, skill_id, actor))
                    if matches and source_instance_uid is not None:
                        matches = self.statistics.settlement_skill_active[(owner, actor)].get('deployment') in (None, source_instance_uid)
                    effect_ended = (owner, actor, source_instance_uid, skill_cast_invocation, frame, game_time) in self.statistics.completed_skill_cast_invocations
                    if not matches and effect_ended:
                        ignore_unmatched_native_cast = True
                    if not matches and not effect_ended:
                        identity = (owner, actor)
                        before_observed_activation = (
                            state == 'local' and identity in self.statistics.settlement_skill_initial_pending
                            and identity not in self.statistics.settlement_skill_active)
                        typed_unmatched = (state == 'local' and type(actor) is int and actor > 0
                                           and type(source_instance_uid) is int and source_instance_uid > 0)
                        if typed_unmatched and skill_wait_for_end is True:
                            self.statistics.settlement_skill_deployment_unknown.add((owner, actor, source_instance_uid))
                            current = self.statistics.settlement_skill_active.get((owner, actor))
                            other_body = current is not None and current.get('deployment') not in (None, source_instance_uid)
                            if not before_observed_activation and not other_body:
                                self.statistics.mark_settlement_skill_cast_unmatched(owner, actor)
                        if skill_wait_for_end is False or before_observed_activation or typed_unmatched:
                            ignore_unmatched_native_cast = True
                        else:
                            raise ValueError('native cast state has no matching actor activation')
            terminal = lifecycle_proof(actor_lifecycle, kind=kind, actor=skill_actor,
                instance=source_instance_uid, frame=frame, game_time=game_time) == 'finish'
            terminal = terminal and actor_lifecycle['reason'] == skill_reason
            if self.statistics.settlement_enabled and settlement_identity and settlement_identity[0] == 'local':
                if (kind in ('damage_settlement', 'healing') or kind == 'damage' and self.statistics.legacy_observation_mode) and verified_body_source:
                    self.statistics.deployment_lifecycle.note_body_output(settlement_identity[1], settlement_identity[2],
                        source_instance_uid, game_time)
                self.statistics.deployment_lifecycle.observe(settlement_identity[1], settlement_identity[2],
                    source_instance_uid, kind, game_time,
                    actor_lifecycle if kind != 'skill_end' or isinstance(actor_lifecycle, dict)
                        and actor_lifecycle.get('reason') == skill_reason else None, frame=frame,
                    expected_finish=kind == 'skill_end' and (skill_method or target_instance) == 'BattleController.OnCharacterFinished')
            if retired_skill:
                pass
            elif kind == 'character_born':
                pass
            elif self.statistics.settlement_enabled and kind == 'damage_settlement':
                state, owner, actor = settlement_identity or ('unknown', None, None)
                if ledger_hit:
                    self.statistics.record_ledger_hit(
                        game_time, state, owner, actor, source, target, damage_components, world_only=world_only)
                else:
                    self.statistics.record_damage_settlement(
                        game_time, state, owner, actor, source, target, target_uid, target_instance, amount, shield_absorbed,
                        settlement_complete, damage_type, nominal_amount, mitigation_before, mitigation_after,
                        killed=killed, settled_after_nested_kill=settled_after_nested_kill,
                        world_only=world_only, hp_evidence=hp_evidence, damage_components=damage_components)
            elif world_only and kind == 'elemental_bar':
                # The ordinary settlement-bar reducer below owns the witness;
                # a shared world has no actor engagement or legacy damage row.
                pass
            elif settlement_identity == ('summon', None, None):
                # A proven summon skill never opens a host skill window.
                pass
            elif ignore_unmatched_native_cast:
                # A passive return or a return from an unobserved initial
                # activation leaves the current actor's skill state unchanged.
                pass
            elif unresolved_source:
                self._observe_unresolved_source(source, unresolved_source_keys,
                    kind, amount, target_instance, damage_type=damage_type)
            elif (skill_method == 'BasicSkill.OnCastFinish' and self.statistics.settlement_enabled
                  and (settlement_identity is None or settlement_identity[0] != 'local')):
                # New native state evidence must not upgrade a different actor
                # merely because its CID still resolves to the same owner.
                self._observe_unresolved_source(source, unresolved_source_keys,
                    kind, amount, target_instance, damage_type=damage_type)
            elif kind == 'enemy_enter':
                self.statistics.record_enemy_entry(
                    frame, game_time, source, amount, target, target_instance,
                    enemy_entry_attributes)
            elif kind == 'enemy_reborn':
                self.statistics.record_enemy_reborn(
                    frame, game_time, source, amount, target, target_instance,
                    hp_before, hp_after, phase_total_hp, phase_count, phase_from_birth)
            elif kind == 'enemy_damage':
                if not self.statistics.settlement_enabled:
                    self.statistics.record_enemy_damage(
                        source, enemy_damage_owner, damage_type, amount, target,
                        target_uid, target_instance)
            elif (kind not in ENEMY_STATE_KINDS and not
                  (self.statistics.settlement_enabled and kind in ('skill_start', 'skill_end'))):
                self.statistics.event(
                    f'{self.session}:{sequence}', game_time, source, kind, amount,
                    target=target, real_delta=real_delta, hp_before=hp_before,
                    hp_after=hp_after, killed=killed, target_type=target_type,
                    damage_type=damage_type, cancel_reason=cancel_reason,
                    shield_absorbed=shield_absorbed, target_instance=target_instance,
                    skill_key=skill_key, skill_id=skill_id, skill_name=skill_name,
                    skill_reason=skill_reason, skill_method=skill_method,
                    skill_wait_for_end=skill_wait_for_end,
                    skill_actor=skill_actor, skill_deployment=source_instance_uid, skill_terminal=terminal,
                    skill_cast_invocation=skill_cast_invocation,
                    skill_frame=frame if kind in ('skill_start', 'skill_end') else None,
                    verified_skill_end_owner=verified_skill_end_owner,
                    mitigation_before=mitigation_before, mitigation_after=mitigation_after,
                    settled_after_nested_kill=settled_after_nested_kill)
            if (self.statistics.settlement_enabled and settlement_identity and not ignore_unmatched_native_cast and not retired_skill
                    and kind in ('skill_start', 'skill_end') and settlement_identity[0] == 'local'
                    and settlement_identity[2] is not None):
                _state, owner, actor = settlement_identity
                self.statistics.record_settlement_skill(
                    owner, actor, source, kind, game_time, key=skill_key, skill_id=skill_id,
                    name=skill_name, method=skill_method or target_instance, reason=skill_reason,
                    wait_for_end=skill_wait_for_end, frame=frame, deployment=source_instance_uid, terminal=terminal, invocation=skill_cast_invocation)
                if (skill_cast_invocation is not None and (skill_method or target_instance) in
                        ('Character.OnSkillFinish', 'Character.SwitchOutFromSkillState')):
                    self.statistics.completed_skill_cast_invocations.add((owner, actor, source_instance_uid,
                        skill_cast_invocation, frame, game_time))
        except (ValueError, TypeError, OverflowError) as exc:
            # Supplemental evidence can fail without losing ordered damage.
            if kind == 'enemy_enter':
                self.statistics.clear_settlement_bar(target_instance, 'enemy_enter')
                self.statistics.mark_enemy_entry_unknown()
                self.statistics.mark_enemy_state_unknown()
            elif kind == 'enemy_reborn':
                self.statistics.clear_settlement_bar(target_instance, 'enemy_reborn')
                self.statistics.mark_enemy_phase_unknown()
                self.statistics.mark_enemy_state_unknown()
            elif kind == 'enemy_damage':
                self.statistics.observe_enemy_damage(complete=False)
            elif self.statistics.settlement_enabled and kind in ('damage', 'elemental_burst', 'elemental_bar'):
                if isinstance(source, str) and source:
                    self.statistics.mark_overkill_unknown(source)
                if kind == 'elemental_bar':
                    self.statistics.record_settlement_bar(target_uid, target, target_instance, 'unknown', None, None,
                        sequence=sequence, frame=frame, game_time=game_time, birth=elemental_bar_birth)
            elif kind in ('skill_start', 'skill_end') and (self.statistics.settlement_enabled or native_cast):
                typed_actor = (settlement_identity and settlement_identity[0] == 'local'
                    and type(settlement_identity[2]) is int and settlement_identity[2] > 0
                    and type(source_instance_uid) is int and source_instance_uid > 0)
                if typed_actor:
                    self.statistics.mark_settlement_skill_cast_unmatched(settlement_identity[1], settlement_identity[2])
                else:
                    if native_cast:
                        self._observe_unresolved_source(source, unresolved_source_keys,
                            kind, amount, target_instance, damage_type=damage_type)
                    if self.statistics.settlement_enabled:
                        self._mark_settlement_skill_unassigned(source, unresolved_source_keys,
                            skill_method or target_instance, skill_reason)
            elif self.statistics.settlement_enabled and kind == 'damage_settlement':
                self.statistics.settlement_stream_incomplete = True
                self.statistics.observe_enemy_damage(complete=False)
            elif kind != 'hp_damage':
                self._fail(f'event is invalid or cannot be attributed: {exc}')
        else:
            if self.statistics.settlement_enabled and settlement_identity:
                state, owner, actor = settlement_identity
                if kind == 'elemental_bar':
                    self.statistics.record_settlement_bar(target_uid, target, target_instance, state, owner, actor,
                        sequence=sequence, frame=frame, game_time=game_time, birth=elemental_bar_birth)
                elif (kind in ('skill_start', 'skill_end') and state == 'unknown'
                      and not ignore_unmatched_native_cast):
                    self._mark_settlement_skill_unassigned(source, unresolved_source_keys,
                        skill_method or target_instance, skill_reason)
            if self.statistics.settlement_enabled and kind in ('enemy_enter', 'enemy_fake_death',
                                                               'enemy_reborn', 'enemy_finish'):
                self.statistics.clear_settlement_bar(target_instance, kind, birth_proof=enemy_birth_proof)
            if kind in ENEMY_STATE_KINDS:
                try:
                    self.statistics.record_enemy_state(
                        sequence, kind, frame, game_time, source, amount, target, target_instance,
                        hp_before=hp_before, hp_after=hp_after, phase_total_hp=phase_total_hp,
                        phase_count=phase_count, phase_from_birth=phase_from_birth,
                        finish_reason=finish_reason, enemy_max_hp=enemy_max_hp,
                        enemy_regen_ticks=enemy_regen_ticks)
                except (ValueError, TypeError, OverflowError):
                    self.statistics.mark_enemy_state_unknown()
        self._record_receipt(sequence, frame, game_time, payload, replay_record)

    def watermark(self, *, session, sequence, frame, game_time):
        if self.closed:
            raise StreamGap('event stream is closed')
        if (session != self.session or not self._nonnegative_int(sequence)
                or sequence != self.sequence or not self._nonnegative_int(frame)
                or frame < self.frame
                or not isinstance(game_time, (int, float)) or isinstance(game_time, bool)
                or not isfinite(game_time) or not self.game_time <= game_time <= self.statistics.now
                or (frame == self.frame and game_time != self.game_time)):
            self._fail('watermark does not match the delivered stream')
        self.frame = frame
        self.game_time = game_time
        self.statistics.mark_boss_watermark(game_time)
        self.statistics.lifecycle_watermark = game_time
