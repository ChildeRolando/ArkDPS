"""Validate canonical HP receipts before reducing any event.

This is a bounded, batch-local proof reader, not a diagnostic join or an event
cache. The producer owns HP flow; the consumer checks references/arithmetic and
continues to own actor, scope, deployment and skill attribution.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field, replace
import re

from atomic_resources import (_detached_finish, MAX_FRAMES, MAX_SAFE, MAX_TARGETS,
                              _integer, _number, _require, component_loss)

MAX_EVENTS = 100000
MAX_ROOTS = 8
PENDING = 'atomic_hp_pending'
COMMIT = 'atomic_hp_commit'
_ORIGINAL_FIELDS = frozenset({
    'sequence', 'frame', 'game_time', 'source', 'kind', 'amount', 'proof', 'target', 'target_uid',
    'target_instance', 'damage_type', 'source_instance_uid', 'source_character_uid', 'native_autochess_scope',
})
_TARGET_OBSERVATIONS = ('enemy_finish', 'enemy_enter', 'enemy_hp', 'enemy_reborn', 'enemy_fake_death')


@dataclass(frozen=True)
class ResourceGap:
    """Coverage decision for one commit. Never a hit, player or amount."""
    sequence: int
    hp: bool
    shield: bool
    missing_observation: bool = False


@dataclass(frozen=True)
class ResourceSource:
    key: str
    instance_uid: int
    character_uid: int | None


@dataclass(frozen=True)
class ResourceDecision:
    """Consumer evidence for a root, independent of the per-hit payment map.

    None means that the player's exposure is unknown. An empty owner tuple
    requires positive exclusion of every affected source in this scope.
    """
    sequence: int
    hp_reconciled: bool
    gap: ResourceGap | None
    sources: tuple[ResourceSource, ...] = ()
    has_identity_evidence: bool = False
    owners: tuple[str, ...] | None = None

    def for_player(self, resolve):
        if not self.sources:
            return self
        owners = set()
        for source in self.sources:
            state, owner, actor_uid = resolve(source)
            if state == 'foreign':
                continue
            if state != 'local' or not owner or not _integer(actor_uid):
                return replace(self, owners=None)
            owners.add(owner)
        return replace(self, owners=tuple(sorted(owners)))


@dataclass
class SettlementBatch:
    """Only consumed after the entire prefix, including all roots, passed."""
    hp: dict = field(default_factory=dict)
    components: dict = field(default_factory=dict)
    gaps: dict = field(default_factory=dict)
    losses: dict = field(default_factory=dict)
    resources: dict = field(default_factory=dict)

    def decision(self, event):
        table = self.resources if event['kind'] == COMMIT else self.components
        return table.get(event['sequence'])


def atomic_hp_provenance(record, resolutions):
    """Derive a consumer-only source flag from the already preflighted batch.

    A numeric override counts even when it equals the old amount. No wire
    field, diagnostic or root control record can supply this decision.
    """
    proof = record.get('proof')
    if not isinstance(proof, dict) or PENDING not in proof:
        return None
    number = record.get('sequence')
    _require(record.get('kind') == 'damage_settlement' and _integer(number)
             and isinstance(resolutions, dict) and number in resolutions,
             'pending hit lacks preflighted HP provenance')
    value = resolutions[number]
    _require(value is None or _number(value, positive=True), 'invalid resolved HP provenance')
    return value is not None


def _scope(record):
    stamp = record.get('native_autochess_scope')
    if stamp is None:
        return None
    _require(isinstance(stamp, dict) and type(stamp.get('protocol_version')) is int
             and stamp['protocol_version'] == 1 and stamp.get('status') == 'available'
             and stamp.get('verified_same_frame') is True
             and isinstance(stamp.get('scope_key'), str) and 0 < len(stamp['scope_key']) <= 256
             and type(stamp.get('phase')) is int and stamp['phase'] in (4, 5, 6)
             and _integer(stamp.get('round'), zero=True)
             and stamp.get('collection_mode') in ('all', 'local')
             and _integer(stamp.get('frame'), zero=True) and _number(stamp.get('game_time'), positive=True)
             and stamp.get('frame') == record.get('frame')
             and stamp.get('game_time') == record.get('game_time'), 'unverified scope')
    return tuple(stamp.get(k) for k in ('scope_key', 'phase', 'round', 'collection_mode'))


def _same_clock_scope(left, right):
    return (left.get('frame') == right.get('frame') and left.get('game_time') == right.get('game_time')
            and _scope(left) == _scope(right))


def _same_raw_record(left, right):
    """Compare raw replay values without coercing booleans to numbers."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_raw_record(left[key], right[key]) for key in left)
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(_same_raw_record(a, b) for a, b in zip(left, right))
    return left == right


def _target(target, complete):
    fields = {'target_instance', 'target_uid', 'verified', 'hp_before', 'hp_after', 'total_hp_debit',
              'total_hp_heal', 'total_maxhp_rebase', 'attributed_hp_debit', 'event_bound_hp_debit',
              'unattributed_hp_debit', 'unbound_hp_debit'}
    _require(isinstance(target, dict) and target.keys() == fields, 'invalid target fields')
    _require(isinstance(target['target_instance'], str) and 0 < len(target['target_instance']) <= 32,
             'invalid target instance')
    _require(type(target['verified']) is bool, 'invalid target decision')
    uid = target['target_uid']
    _require(uid is None or isinstance(uid, str) and re.fullmatch(r'[1-9][0-9]{0,9}', uid)
             and int(uid) <= 0xffffffff, 'invalid target UID')
    for key in fields - {'target_instance', 'target_uid', 'verified'}:
        value = target[key]
        _require(value is None or _number(value), 'invalid target number')
    if not target['verified']:
        return
    _require(complete and isinstance(target['target_uid'], str) and target['target_uid'].isascii()
             and target['target_uid'].isdecimal() and 0 < int(target['target_uid']) <= 0xffffffff,
             'invalid verified target identity')
    _require(all(_number(target[k], positive=True) for k in fields - {
        'target_instance', 'target_uid', 'verified', 'total_maxhp_rebase'}), 'missing target facts')
    _require(_number(target['total_maxhp_rebase']), 'missing MaxHP fact')
    debit = target['total_hp_debit']
    tolerance = max(.05, abs(debit)*1e-6)
    _require(target['unattributed_hp_debit'] == target['unbound_hp_debit'] == 0,
             'known unattributed or unbound debit')
    _require(abs(target['hp_before'] - target['hp_after'] -
                 (debit - target['total_hp_heal'] - target['total_maxhp_rebase'])) <= tolerance,
             'HP does not conserve')
    _require(abs(target['attributed_hp_debit'] - debit) <= tolerance
             and abs(target['event_bound_hp_debit'] - debit) <= tolerance, 'allocation does not conserve')


def _verify_hit_identity(original, node, target):
    _require(original.get('target_instance') == target['target_instance']
             and original.get('target_uid') == node['target_uid'] == target['target_uid']
             and original.get('source') == node['source']
             and original.get('source_character_uid') == node['source_character_uid']
             and (original.get('source_character_uid') is None
                  or type(original['source_character_uid']) is int)
             and type(original.get('damage_type')) is int
             and original['damage_type'] == node['damage_type']
             and node['damage_type'] in (1, 2, 3, 5), 'verified hit identity changed')


def _resolve_intervals(record, body, nodes, hits, observed_events, target_observations, used_finishes, resolutions,
                       fresh_floor):
    intervals = body['intervals']
    _require(type(intervals) is list and len(intervals) <= len(nodes), 'invalid interval bound')
    if not intervals:
        return
    _require(body['complete'], 'incomplete root has intervals')
    fields = {'version', 'frame_id', 'entry_sequence', 'exit_sequence', 'finish_sequence',
              'target_cid', 'hp_before', 'hp_after', 'hp_debit', 'zero_child_frame_ids'}
    root = body['root_frame_id']
    root_target = nodes[root]['target_index']
    owners, direct_owners, zero_children, target_windows = set(), set(), {}, {}
    unchanged_targets = set()
    allowed = (1, 2, 3) if body['version'] == 7 else (1, 2) if body['version'] in (3, 4, 5, 6) else (1,)
    for interval in intervals:
        _require(isinstance(interval, dict) and interval.keys() == fields
                 and type(interval['version']) is int
                 and interval['version'] in allowed
                 and _integer(interval['frame_id']), 'invalid interval fields')
        direct = interval['version'] in (2, 3)
        unchanged = interval['version'] == 3
        owner = interval['frame_id']
        node = nodes.get(owner)
        _require(node is not None and owner not in owners and node['target_index'] != root_target,
                 'invalid or duplicate interval owner')
        target = body['targets'][node['target_index']]
        hit = hits.get(node['event_sequence'])
        _require(not target['verified'] and target['target_uid'] is not None and hit is not None,
                 'interval lacks a distinct fallback hit')
        _verify_hit_identity(hit, node, target)
        cid = interval['target_cid']
        _require(isinstance(cid, str) and 0 < len(cid) <= 128 and hit.get('target') == cid,
                 'interval target CID changed')
        before, after, debit = (interval[key] for key in ('hp_before', 'hp_after', 'hp_debit'))
        _require(_number(before, positive=True) and _number(after, positive=True)
                 and _number(debit, positive=True) and (direct or after == 0)
                 and debit == before - after == node['hp_loss']
                 and (debit == 0 if unchanged else debit > 0),
                 'interval HP does not conserve')
        if unchanged:
            unchanged_targets.add(node['target_index'])
            # A pure shield hit may have no setter. Its own two readings must
            # agree, without borrowing the root's close (a different enemy).
            _require(before > 0 and before == target['hp_before'] and target['hp_after'] is None
                     and all(target[k] == 0 for k in ('total_hp_debit', 'total_hp_heal', 'total_maxhp_rebase',
                                                      'attributed_hp_debit', 'event_bound_hp_debit',
                                                      'unattributed_hp_debit', 'unbound_hp_debit'))
                     and hit.get('settlement_complete') is True
                     and _number(hit.get('amount')) and hit['amount'] == 0
                     and _number(hit.get('shield_absorbed')) and hit['shield_absorbed'] > 0
                     and all(k not in hit or _number(hit[k]) and hit[k] == before for k in ('hp_before', 'hp_after')),
                     'unchanged interval lacks a pure shield hit')
        entered, exited, number = (interval[key] for key in ('entry_sequence', 'exit_sequence', 'finish_sequence'))
        _require(_integer(entered, zero=True), 'invalid interval entry sequence')
        _require(entered >= fresh_floor, 'interval entry precedes the fresh prefix')
        _require(_integer(exited) and entered < node['event_sequence'] <= exited < record['sequence'],
                 'invalid interval sequence bounds')
        uid = target['target_uid']
        terminal = after == 0
        if terminal:
            _require(_integer(number) and entered < number < node['event_sequence']
                     and number not in used_finishes, 'invalid or repeated interval finish')
            finish = observed_events.get(number)
            proof = finish.get('proof') if finish is not None else None
            _require(isinstance(proof, dict) and finish.get('kind') == 'enemy_finish'
                     and proof.get('method') == 'Enemy.OnFinish'
                     and finish.get('source', False) is None
                     and type(finish.get('amount')) is int and finish['amount'] == 0
                     and type(finish.get('finish_reason')) is int and finish['finish_reason'] != 0
                     and finish.get('target_instance') == uid and finish.get('target_uid', uid) == uid
                     and finish.get('target') == cid and _number(finish.get('hp_after'), positive=True)
                     and finish['hp_after'] == 0 and _integer(finish.get('frame'), zero=True)
                     and _number(finish.get('game_time'), positive=True) and _same_clock_scope(finish, hit),
                     'interval lacks a matching terminal observation')
        else:
            _require(number is None, 'nonlethal interval has a finish reference')
        observations = target_observations.get(uid, ())
        first = bisect_right(observations, entered)
        stop = bisect_right(observations, exited)
        _require((stop - first == 1 and observations[first] == number) if terminal else stop == first,
                 'contradictory interval target observation')
        children = interval['zero_child_frame_ids']
        _require(type(children) is list and (not children if direct else 0 < len(children) <= len(nodes)),
                 'invalid interval children')
        for child in children:
            _require(_integer(child) and child not in zero_children, 'invalid or repeated zero child')
            zero = nodes.get(child)
            _require(zero is not None and zero['target_index'] == node['target_index']
                     and zero['target_uid'] == uid and zero['hp_loss'] == 0 and zero['event_sequence'] is None,
                     'interval zero child changed')
            zero_children[child] = owner
        owners.add(owner)
        if direct:
            direct_owners.add(owner)
        target_windows.setdefault(node['target_index'], []).append((entered, exited, owner))
        if terminal:
            used_finishes.add(number)
        resolutions[node['event_sequence']] = debit

    for windows in target_windows.values():
        windows.sort()
        _require(all(left[1] <= right[0] for left, right in zip(windows, windows[1:])),
                 'overlapping intervals for one target')
    target_starts = {index: [entry for entry, _, _ in windows] for index, windows in target_windows.items()}
    targets = body['targets']
    interval_uids = {targets[index]['target_uid']: index for index in target_windows}
    interval_pointers = {targets[index]['target_instance']: index for index in target_windows}
    for index, target in enumerate(targets):
        _require(interval_uids.get(target['target_uid'], index) == index, 'interval target UID is ambiguous')

    # Frames arrive parent-first, without a required depth-first ordering.
    # Track active owners by target while walking the tree once.
    children_by_parent = {}
    for frame_id, node in nodes.items():
        children_by_parent.setdefault(node['parent_frame_id'], []).append(frame_id)
    active_owners, target_ancestors = {}, {}
    stack = [(root, True)]
    while stack:
        frame_id, entering = stack.pop()
        node = nodes[frame_id]
        index = node['target_index']
        if not entering:
            target_ancestors[index] -= 1
            if frame_id in owners:
                del active_owners[index]
            continue
        if index in unchanged_targets:
            _require(node['hp_loss'] == 0 and node['target_uid'] == targets[index]['target_uid'],
                     'unchanged target has a competing debit or identity')
        if frame_id in direct_owners:
            _require(target_ancestors.get(index, 0) == 0, 'direct interval has a same-target ancestor')
        active_owner = active_owners.get(index)
        if frame_id in zero_children:
            _require(active_owner == zero_children[frame_id], 'interval zero child is not a descendant')
        number = node['event_sequence']
        _require(interval_uids.get(node['target_uid'], index) == index, 'interval frame target changed')
        if number is not None:
            hit = hits[number]
            uid, pointer = hit.get('target_uid'), hit.get('target_instance')
            if ((isinstance(uid, str) and uid in interval_uids)
                    or (isinstance(pointer, str) and pointer in interval_pointers)):
                _require(uid == targets[index]['target_uid'] and pointer == targets[index]['target_instance'],
                         'interval hit target changed')
        if active_owner is not None:
            _require(active_owner not in direct_owners, 'direct interval has a same-target descendant')
            _require(frame_id not in owners and node['hp_loss'] == 0 and number is None
                     and node['target_uid'] == nodes[active_owner]['target_uid'],
                     'interval overlaps another owner or has an unproved descendant')
        if number is not None and index in target_starts:
            position = bisect_left(target_starts[index], number) - 1
            if position >= 0:
                _, exited, window_owner = target_windows[index][position]
                _require(number > exited or window_owner in (frame_id, active_owner),
                         'interval window includes an unrelated target hit')
        if frame_id in owners:
            active_owners[index] = frame_id
        target_ancestors[index] = target_ancestors.get(index, 0) + 1
        stack.append((frame_id, False))
        stack.extend((child, True) for child in children_by_parent.get(frame_id, ()))


def _retirement_reference(check, target, hit, observations, remaining):
    """Validate the detached observations. Only the finish itself pays."""
    sequence, remaining = _detached_finish(check, target, remaining)
    _require(hit is not None and check['target_cid'] == hit.get('target')
             and observations and observations[-1] == sequence, 'unbound or superseded retirement')
    return sequence, remaining


@dataclass
class _ObservedAllocation:
    owned: float = 0
    bindable: float = 0
    unbound: float = 0
    changed_frame: bool = False


def unverified_debit_conflicts(body, amount_for, *, exact=False):
    """Compare denied C8 declarations to physical debits. Never authorize a payment.

    The producer adds frame amounts in entry order, independently of transfer
    order. A reference is necessary, but not sufficient, for event binding.
    An acknowledged binding failure can lower that subset, never increase it.
    """
    denied = {i: _ObservedAllocation() for i, target in enumerate(body['targets']) if not target['verified']}
    if not denied:
        return {}
    for frame in body['frames']:
        seen = denied.get(frame['target_index'])
        if seen is None:
            continue
        value = amount_for(frame['frame_id'])
        seen.changed_frame |= frame['hp_loss'] != value
        seen.owned += value
        if frame['event_sequence'] is not None:
            seen.bindable += value
        else:
            seen.unbound += value
    conflicts = {}
    for index, seen in denied.items():
        target = body['targets'][index]
        reasons = []
        if seen.changed_frame:
            reasons.append('frame_debit_mismatch')
        if target['attributed_hp_debit'] != seen.owned:
            reasons.append('owner_debit_mismatch')
        bound = target['event_bound_hp_debit']
        if (bound is None or not 0 <= bound <= seen.bindable
                or target['unbound_hp_debit'] == 0 and bound != seen.owned):
            reasons.append('bound_debit_mismatch')
        if exact and (bound != seen.bindable or target['unbound_hp_debit'] != seen.unbound
                      or target['unattributed_hp_debit'] != 0 or target['total_hp_debit'] != seen.owned):
            reasons.append('incomplete_allocation')
        if reasons:
            conflicts[index] = reasons
    return conflicts


def _gap_sources(body, nodes, movements, hits, gap):
    """A partial list must never narrow the scope of the omitted part."""
    if not movements.hp_reconciled or gap.missing_observation or not body.get('observations'):
        return ()
    if unverified_debit_conflicts(body, movements.observed_amount, exact=True):
        return ()
    required = {owner for owner in movements.observed_debits if nodes[owner]['event_sequence'] is None}
    if gap.hp and not required:
        return ()
    # Bind all observed debits/layers by invocation, never by amount or proximity.
    sources, affected = {}, {}
    for item in body['observations']:
        owner = item['frame_id']
        exposed = owner in required or item['shield_layers']
        source = item.get('source_identity')
        if source is None:
            if exposed:
                return ()
            continue
        # A recovery or a stationary observation cannot cause a coverage
        # gap, but a contradictory identity for the same instance can
        # invalidate the evidence used to exclude a debit.
        value = ResourceSource(source['key'], source['instance_uid'], source['character_uid'])
        if sources.setdefault(value.instance_uid, value) != value:
            return ()
        if exposed:
            affected[value.instance_uid] = value
            required.discard(owner)
    if required:
        return ()
    for hit in hits.values():
        uid = hit.get('source_instance_uid')
        if uid is not None and not _integer(uid):
            return ()
        source = sources.get(uid)
        if source and (hit.get('source'), hit.get('source_character_uid')) != (source.key, source.character_uid):
            return ()
    return tuple(affected.values())


def _resolve_transfers(record, body, nodes, hits, observed_events, observations, fresh_floor, resolutions):
    from atomic_resources import execution_owners, replay_transfers

    subjects = {}

    def bind_window(window, node):
        # Only stream provenance belongs here. The resource journal has no
        # damage classification or original event payloads of its own.
        _require(node['damage_type'] is not None, 'target window lacks its opening operation')
        if window['version'] == 5:
            _require(node['damage_type'] == 0, 'invalid observation-only window')
        subjects.setdefault(node['target_index'], window['target_cid'])

    def bind(reference, node, kind, before, after, witness):
        observed = observed_events.get(reference)
        hit = hits.get(node['event_sequence']) if node is not None else None
        uid = witness['target_uid'] if witness is not None else node['target_uid']
        _require(observed is not None and _same_clock_scope(observed, record)
                 and observed.get('target_instance') == uid
                 and observed.get('target_uid', uid) == uid
                 and (witness is None or observed.get('target') == witness['target_cid'])
                 and (hit is None or observed.get('target') == hit.get('target'))
                 and observed.get('source', False) is None
                 and type(observed.get('amount')) is int and observed['amount'] == 0
                 and _number(observed.get('hp_after'), positive=True) and observed['hp_after'] == after,
                 'invalid transfer observation identity')
        proof = observed.get('proof')
        _require(type(proof) is dict, 'missing transfer method')
        if kind == 'finish':
            _require(observed.get('kind') == 'enemy_finish'
                     and proof.get('method') in ('Enemy.OnFinish', 'Entity.OnFinish')
                     and type(observed.get('finish_reason')) is int and observed['finish_reason'] != 0,
                     'wrong transfer finish')
        else:
            methods = (('Entity.OnAttributeDirty',) if kind == 'rebase'
                       else ('Entity.SetHpInternal', 'Entity.SetHpInternalDirectly'))
            _require(kind in ('hp', 'rebase') and observed.get('kind') == 'enemy_hp'
                     and proof.get('method') in methods and _number(observed.get('hp_before'), positive=True)
                     and observed['hp_before'] == before, 'wrong HP transfer observation')

    def retire(reference, target, node, remaining):
        return _retirement_reference(reference, target, hits.get(node['event_sequence']),
                                     observations.get(target['target_uid']), remaining)

    movements = replay_transfers(body, nodes, fresh_floor, record['sequence'], bind, retire,
                                 bind_window=bind_window)
    executions = execution_owners(body, nodes, movements)
    if movements.closed or executions:
        conflicts = unverified_debit_conflicts(body, movements.observed_amount, exact=True)
        for owner in set(movements.closed or ()) | set(executions):
            node = nodes[owner]
            index = node['target_index']
            original = hits[node['event_sequence']]
            _require(index not in conflicts and body['targets'][index]['target_uid'] is not None
                     and (not movements.closed or owner not in movements.closed
                          or original.get('target') == movements.closed[owner][1]),
                     'inconsistent closed HP allocation')
            _verify_hit_identity(original, node, body['targets'][index])
    # Only after all windows, endpoints and allocations have been checked
    # can a registered original receive its own replayed amount, including
    # a certified zero. Unknowns retain their raw writes without a payment.
    for owner, node in nodes.items():
        index, number = node['target_index'], node['event_sequence']
        if number is None:
            continue
        if (not body['targets'][index]['verified'] and owner not in executions
                and not (movements.closed and owner in movements.closed)):
            resolutions[number] = None
            continue
        cid = hits[number].get('target')
        _require(isinstance(cid, str) and 0 < len(cid) <= 128 and subjects.setdefault(index, cid) == cid,
                 'target identity changed across owners')
        resolutions[number] = movements.observed_amount(owner)
    return movements


def _commit(record, pending, batch, version, observed_events, target_observations,
            used_finishes, component_finishes, fresh_floor):
    resolutions, components = batch.hp, batch.components
    proof = record.get('proof')
    body = proof.get(COMMIT) if isinstance(proof, dict) else None
    allowed = {'sequence', 'frame', 'game_time', 'source', 'kind', 'amount', 'proof'}
    _require(record.keys() in (allowed, allowed | {'native_autochess_scope'})
             and isinstance(proof, dict) and proof.keys() == {'method', COMMIT}
             and proof['method'] == COMMIT, 'invalid receipt envelope')
    fields = {'version', 'root_frame_id', 'complete', 'targets', 'frames'}
    if version in (2, 3, 4, 5, 6, 7, 8):
        fields.add('intervals')
    if version in (4, 5, 6, 7, 8):
        fields.update(('components', 'component_omitted'))
    if version == 8:
        fields.add('transfers')
        if isinstance(body, dict) and 'omitted_frames' in body:
            fields.add('omitted_frames')
        if isinstance(body, dict) and 'interruptions' in body:
            fields.add('interruptions')
            if 'closed_hp' in body:
                fields.add('closed_hp')
            if 'write_windows' in body:
                fields.add('write_windows')
        if isinstance(body, dict) and 'observations' in body:
            fields.add('observations')
            _require(type(body['observations']) is list and 0 < len(body['observations']) <= MAX_FRAMES,
                     'invalid observation bound')
    _require(record.get('source') is None and type(record.get('amount')) is int
             and record['amount'] == 0 and isinstance(body, dict)
             and body.keys() == fields and type(body['version']) is int and body['version'] == version
             and _integer(body['root_frame_id']) and type(body['complete']) is bool, 'invalid root receipt')
    root = body['root_frame_id']
    # Raw writes survive a missing or ineligible component payload. Each
    # such commit still needs a nonempty, valid journal or an observation.
    _require(root in pending or version == 8 and (
        body['transfers'] or 'observations' in body or 'omitted_frames' in body),
        'receipt has no pending original hits')
    hits = pending[root][0] if root in pending else {}
    targets, frames = body['targets'], body['frames']
    _require(type(targets) is list and 0 < len(targets) <= MAX_TARGETS
             and type(frames) is list and 0 < len(frames) <= MAX_FRAMES, 'receipt exceeds bounds')
    has_denied = allocation_gap = False
    for target in targets:
        _target(target, body['complete'])
        _require(hits or not target['verified'], 'observation cannot authorize a payment')
        if version == 8 and not target['verified']:
            # Negative evidence only. A reported shortfall is never a write.
            has_denied = True
            allocation_gap |= target['unattributed_hp_debit'] != 0 or target['unbound_hp_debit'] != 0
    _require(len({t['target_instance'] for t in targets}) == len(targets), 'duplicate target')
    nodes = {}
    sums = [0.0] * len(targets)
    referenced = set()
    for node in frames:
        fields = {'frame_id', 'parent_frame_id', 'target_index', 'event_sequence', 'source',
                  'source_character_uid', 'target_uid', 'damage_type', 'hp_loss'}
        if version == 8:
            fields.update(('hp_span', 'hp_endpoints'))
        _require(isinstance(node, dict) and node.keys() == fields and _integer(node['frame_id'])
                 and node['frame_id'] not in nodes, 'invalid or duplicate frame')
        if not nodes:
            _require(node['frame_id'] == root and type(node['parent_frame_id']) is int
                     and node['parent_frame_id'] == 0, 'missing root frame')
        else:
            _require(_integer(node['parent_frame_id']) and node['parent_frame_id'] in nodes,
                     'frame is disconnected or cyclic')
        nodes[node['frame_id']] = node
        index = node['target_index']
        if version == 8 and index is None:
            # Only the outer call can bound a transaction without a target.
            # It cannot name a recipient, claim even zero, or bind an event.
            # The movement replay verifies the target-free range itself.
            _require(node['frame_id'] == root and node['source'] is node['source_character_uid'] is None
                     and node['damage_type'] is node['hp_loss'] is node['event_sequence'] is None,
                     'claim on unbound root')
            continue
        _require(type(index) is int and 0 <= index < len(targets), 'invalid target index')
        target = targets[index]
        _require(node['source'] is None or isinstance(node['source'], str)
                 and re.fullmatch(r'(?:char|token)_[A-Za-z0-9_#.-]{1,128}', node['source']), 'invalid frame source')
        _require(node['source_character_uid'] is None or type(node['source_character_uid']) is int
                 and 0 <= node['source_character_uid'] <= 0xffffffff, 'invalid actor UID')
        _require(node['target_uid'] is None or isinstance(node['target_uid'], str)
                 and re.fullmatch(r'[1-9][0-9]{0,9}', node['target_uid'])
                 and int(node['target_uid']) <= 0xffffffff, 'invalid frame target UID')
        # A C8 writer can own resource transfers without a readable operation.
        # Missing classification is never an original (including a zero hit).
        _require(version == 8 and node['event_sequence'] is None and node['damage_type'] is None
                 or type(node['damage_type']) is int and -(1 << 31) <= node['damage_type'] < (1 << 31),
                 'invalid damage type')
        hp = node['hp_loss']
        _require(hp is None or _number(hp, positive=True), 'invalid frame HP')
        if target['verified']:
            _require(node['target_uid'] == target['target_uid'], 'frame target UID changed')
            _require(_number(hp, positive=True), 'missing verified frame HP')
            sums[index] += hp
        number = node['event_sequence']
        if number is None:
            _require(not target['verified'] or hp == 0, 'positive frame has no original event')
            continue
        _require(_integer(number) and number < record['sequence'] and number not in referenced,
                 'invalid or repeated hit reference')
        referenced.add(number)
        original = hits.get(number)
        _require(original is not None and _same_clock_scope(original, record), 'missing or crossed original')
        marker = original['proof'][PENDING]
        _require(marker['frame_id'] == node['frame_id'], 'frame reference changed')
        if target['verified']:
            _verify_hit_identity(original, node, target)
        if version != 8:
            resolutions[number] = hp if target['verified'] else None
    _require(referenced == hits.keys(), 'receipt omits pending hits')
    for index, target in enumerate(targets):
        if target['verified']:
            if version == 8:
                # Same owner order as publication. The independent transfer
                # order (which may sum differently) is verified below.
                _require(sums[index] == target['attributed_hp_debit'] == target['event_bound_hp_debit'],
                         'reported allocation differs from owned debits')
            _require(abs(sums[index] - target['total_hp_debit']) <= max(.05, target['total_hp_debit']*1e-6),
                     'frame sum does not conserve')
    movement_evidence = None
    if version == 8:
        movement_evidence = _resolve_transfers(record, body, nodes, hits, observed_events,
                                               target_observations, fresh_floor, resolutions)
        _require(used_finishes.isdisjoint(movement_evidence.linked), 'observation reused by another root')
    elif version in (2, 3, 4, 5, 6, 7):
        _resolve_intervals(record, body, nodes, hits, observed_events, target_observations, used_finishes, resolutions,
                           fresh_floor)
    if version in (4, 5, 6, 7, 8):
        # This independent component axis shares the one validated HP tree.
        # Nothing is reduced or acknowledged until the whole prefix passes.
        from atomic_components import resolve_components
        components.update(resolve_components(record, body, nodes, hits, resolutions, observed_events,
            target_observations, used_finishes, component_finishes, fresh_floor, movement_evidence))
    if movement_evidence is not None:
        used_finishes.update(movement_evidence.linked)
        # resolve_components already verified every layer has a positive
        # absorption, is uniquely owned and does not belong to an original.
        # A lower bound alone is enough to disprove complete allocation.
        # A truncated write suffix can balance exactly. It has no authority
        # to close HP coverage, even if the retained prefix is stationary.
        hp_gap = not body['complete'] or movement_evidence.hp_gap or allocation_gap
        if has_denied and not hp_gap:
            hp_gap = bool(unverified_debit_conflicts(body, movement_evidence.observed_amount))
        shield_gap = any(item['shield_layers'] for item in body.get('observations', ()))
        loss = component_loss(body, nodes)
        if loss is not None:
            batch.losses[record['sequence']] = loss
        missing = loss is not None and loss.may_hide_observation
        seq = record['sequence']
        has_identity = any('source_identity' in item for item in body.get('observations', ()))
        if hp_gap or shield_gap or missing:
            gap = batch.gaps[seq] = ResourceGap(seq, hp_gap, shield_gap, missing)
            batch.resources[seq] = ResourceDecision(seq, movement_evidence.hp_reconciled, gap,
                _gap_sources(body, nodes, movement_evidence, hits, gap) if has_identity else (), has_identity)
        elif not movement_evidence.hp_reconciled or has_identity:
            batch.resources[seq] = ResourceDecision(seq, movement_evidence.hp_reconciled, None,
                                                    has_identity_evidence=has_identity)
    pending.pop(root, None)


def preflight_settlements(events, version, commit_version=None, *, accepted_sequence=None,
                          baseline_sequence=0, receipts=None, retained_after=None):
    """Return amounts, component decisions and unallocated resource gaps.

    A complete bounded prefix is validated first. No raw record is changed and
    no money is reduced until every pending hit has a matching root receipt.
    """
    enabled = type(version) is int and version == 8
    if not enabled:
        _require(commit_version is None, 'commit capability contradicts settlement version')
        # Keep historical iterable/format handling with its original owner.
        # Do not consume a legacy generator or add new legacy prefix limits.
        if isinstance(events, (list, tuple)):
            for event in events:
                if not isinstance(event, dict):
                    continue
                proof = event.get('proof')
                _require(event.get('kind') != COMMIT
                         and not (isinstance(proof, dict) and PENDING in proof), 'undeclared atomic HP input')
        return SettlementBatch()
    _require(isinstance(events, (list, tuple)) and len(events) <= MAX_EVENTS, 'invalid prefix bound')
    _require(type(commit_version) is int and commit_version in (1, 2, 3, 4, 5, 6, 7, 8), 'unsupported commit capability')
    if retained_after is not None:
        # A proved two-scope prefix contains old receipts below the new
        # baseline. Check them under their own cursor, never the head's, and
        # discard their decisions. No pending root or interval may span it.
        _require(accepted_sequence is None and _integer(retained_after, zero=True)
                 and _integer(baseline_sequence) and retained_after < baseline_sequence < retained_after + len(events),
                 'invalid retained scope split')
        split = baseline_sequence - retained_after
        _require(all(isinstance(event, dict) and _integer(event.get('sequence')) and event['sequence'] == number
                     for number, event in enumerate(events, retained_after + 1)), 'invalid retained scope sequence')
        preflight_settlements(events[:split], version, commit_version, baseline_sequence=retained_after)
        events = events[split:]
    fresh_floor = baseline_sequence if accepted_sequence is None else accepted_sequence
    if commit_version in (2, 3, 4, 5, 6, 7, 8):
        _require(_integer(fresh_floor, zero=True), 'invalid fresh prefix floor')
    batch = SettlementBatch()
    pending, closed_roots = {}, set()
    observed_events, target_observations, used_finishes = {}, {}, set()
    component_finishes = {}
    previous = None
    for event in events:
        _require(isinstance(event, dict), 'invalid event')
        if enabled and accepted_sequence is not None:
            _require(_integer(event.get('sequence')), 'invalid replay sequence')
            if event['sequence'] <= accepted_sequence:
                if event['sequence'] > baseline_sequence:
                    _require(isinstance(receipts, dict)
                             and _same_raw_record(receipts.get(event['sequence']), event),
                             'accepted raw replay changed')
                continue
        if previous is not None and event.get('sequence') == previous.get('sequence'):
            _require(_same_raw_record(event, previous), 'conflicting replay')
            continue
        previous = event
        kind = event.get('kind')
        if commit_version in (2, 3, 4, 5, 6, 7, 8) and kind in _TARGET_OBSERVATIONS and _integer(event.get('sequence')):
            number = event['sequence']
            if kind == 'enemy_finish' or (commit_version in (7, 8) and kind == 'enemy_hp'):
                _require(number not in observed_events, 'repeated terminal observation')
                observed_events[number] = event
            for uid in {value for value in (event.get('target_instance'), event.get('target_uid'))
                        if isinstance(value, str)}:
                observations = target_observations.setdefault(uid, [])
                _require(not observations or observations[-1] < number, 'disordered interval target observation')
                observations.append(number)
        proof = event.get('proof')
        has_marker = isinstance(proof, dict) and PENDING in proof
        commit = kind == COMMIT
        if commit_version == 8:
            _require(kind not in ('damage', 'hp_damage', 'elemental_burst', 'enemy_damage'),
                     'legacy damage event in ledger stream')
        if commit_version == 8 and kind == 'damage_settlement':
            # C8 registers identity and order only. A missing root, a legacy
            # payout or even a forged zero must not authorize a second basis.
            _require(has_marker and type(event.get('amount')) is int and event['amount'] == 0
                     and event.keys() <= _ORIGINAL_FIELDS
                     and proof.keys() <= {'method', 'settlement_wire_version', PENDING,
                                         'native_autochess_token_host', 'native_autochess_character_form'}
                     and proof.get('method') == 'Entity.ApplyModifier'
                     and type(proof.get('settlement_wire_version')) is int and proof['settlement_wire_version'] == 2,
                     'ledger original lacks binding or carries a legacy settlement')
        if not has_marker and not commit:
            continue
        _require(enabled and _integer(event.get('sequence')), 'undeclared atomic HP input')
        _require(_integer(event.get('frame'), zero=True) and _number(event.get('game_time'), positive=True),
                 'invalid atomic event clock')
        if commit:
            _commit(event, pending, batch, commit_version, observed_events, target_observations,
                    used_finishes, component_finishes, fresh_floor)
            root = event['proof'][COMMIT]['root_frame_id']
            _require(root not in closed_roots, 'duplicate root receipt')
            closed_roots.add(root)
            continue
        marker = proof[PENDING]
        _require(event.get('kind') == 'damage_settlement' and isinstance(marker, dict)
                 and marker.keys() == {'version', 'root_frame_id', 'frame_id'}
                 and type(marker['version']) is int and marker['version'] == 1
                 and _integer(marker['root_frame_id']) and _integer(marker['frame_id']), 'invalid pending marker')
        _require(_number(event.get('amount'), positive=True), 'invalid original HP placeholder')
        root = marker['root_frame_id']
        _require(root not in closed_roots, 'closed root was reused')
        hits, frame_ids = pending.setdefault(root, ({}, set()))
        frame_id = marker['frame_id']
        _require(len(pending) <= MAX_ROOTS and len(hits) < MAX_FRAMES
                 and event['sequence'] not in batch.hp and event['sequence'] not in hits
                 and frame_id not in frame_ids,
                 'pending roots or frames exceed bounds')
        hits[event['sequence']] = event
        frame_ids.add(frame_id)
    _require(not pending, 'bounded prefix ends before root commit')
    return batch


def atomic_settlement_resolutions(events, version, commit_version=None, *, accepted_sequence=None,
                                  baseline_sequence=0, receipts=None, retained_after=None):
    """Compatibility API for callers asking only about original hits."""
    batch = preflight_settlements(events, version, commit_version, accepted_sequence=accepted_sequence,
                                  baseline_sequence=baseline_sequence, receipts=receipts,
                                  retained_after=retained_after)
    return batch.hp, batch.components


def atomic_hp_resolutions(events, version, commit_version=None, *, accepted_sequence=None,
                          baseline_sequence=0, receipts=None):
    """Compatibility API: numeric HP overrides, after the complete preflight."""
    return atomic_settlement_resolutions(events, version, commit_version,
        accepted_sequence=accepted_sequence, baseline_sequence=baseline_sequence, receipts=receipts)[0]
