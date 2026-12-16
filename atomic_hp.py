"""Validate canonical HP receipts before reducing any event.

This is a bounded, batch-local proof reader, not a diagnostic join or an event
cache. The producer owns HP flow; the consumer checks references/arithmetic and
continues to own actor, scope, deployment and skill attribution.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import isfinite
import re

MAX_EVENTS = 100000
MAX_ROOTS = 8
MAX_FRAMES = 8192
MAX_TARGETS = 2048
MAX_SAFE = 9007199254740991
PENDING = 'atomic_hp_pending'
COMMIT = 'atomic_hp_commit'
_ORIGINAL_FIELDS = frozenset({
    'sequence', 'frame', 'game_time', 'source', 'kind', 'amount', 'proof', 'target', 'target_uid',
    'target_instance', 'damage_type', 'source_instance_uid', 'source_character_uid', 'native_autochess_scope',
})
_TARGET_OBSERVATIONS = ('enemy_finish', 'enemy_enter', 'enemy_hp', 'enemy_reborn', 'enemy_fake_death')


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


def _require(condition, message):
    if not condition:
        raise ValueError('atomic HP: ' + message)


def _integer(value, *, zero=False):
    return type(value) is int and (0 if zero else 1) <= value <= MAX_SAFE


def _number(value, *, positive=False):
    if type(value) not in (int, float):
        return False
    try:
        return isfinite(value) and (not positive or value >= 0)
    except OverflowError:
        return False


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


def _verify_target_windows(record, body, nodes, hits, fresh_floor):
    """Reconcile disjoint ownership windows for targets outside the root.

    Windows never upgrade a rejected frame. They explain the target's closing
    balance, including transfers by every same-target descendant in a window.
    """
    windows, targets = body['intervals'], body['targets']
    root = body['root_frame_id']
    primary = nodes[root]['target_index']
    _require(type(windows) is list and len(windows) <= len(nodes), 'invalid target window bound')
    if len(targets) == 1:
        _require(not windows, 'unexpected primary target window')
        return
    by_uid = {}
    for index, target in enumerate(targets):
        if target['verified']:
            uid = target['target_uid']
            _require(uid not in by_uid, 'ambiguous verified target UID')
            by_uid[uid] = index
    for index, target in enumerate(targets):
        _require(by_uid.get(target['target_uid'], index) == index, 'target UID aliases another ledger')

    amounts = ('total_hp_debit', 'total_hp_heal', 'total_maxhp_rebase')
    fields = {'version', 'frame_id', 'entry_sequence', 'exit_sequence', 'target_cid',
              'hp_before', 'hp_after', *amounts}
    owners, groups = {}, {}
    for window in windows:
        envelope = type(window) is dict and window.get('version') == 5
        expected = fields | {'closing_frame_id'} if envelope else fields
        _require(type(window) is dict and window.keys() == expected and type(window['version']) is int
                 and window['version'] in (4, 5) and _integer(window['frame_id']), 'invalid target window')
        owner = window['frame_id']
        node = nodes.get(owner)
        _require(node is not None and owner not in owners, 'invalid target window owner')
        index = node['target_index']
        entered, exited = window['entry_sequence'], window['exit_sequence']
        if envelope:
            _require(node['event_sequence'] is None and node['damage_type'] == 0 and node['hp_loss'] == 0
                     and _integer(window['closing_frame_id']), 'invalid observation-only window')
        else:
            _require(node['event_sequence'] == exited, 'target window lacks its original hit')
        _require(index != primary and targets[index]['verified']
                 and _integer(entered, zero=True) and _integer(exited)
                 and fresh_floor <= entered < exited < record['sequence']
                 and isinstance(window['target_cid'], str) and 0 < len(window['target_cid']) <= 128,
                 'target window has no bound owner')
        _require(all(_number(window[k], positive=True) for k in ('hp_before', 'hp_after', *amounts[:2]))
                 and _number(window['total_maxhp_rebase']), 'invalid target window amounts')
        debit, heal, rebase = (window[k] for k in amounts)
        _require(abs(window['hp_before'] - window['hp_after'] - (debit - heal - rebase))
                 <= max(.05, debit * 1e-6), 'target window does not conserve')
        groups.setdefault(index, []).append(window)
        owners[owner] = window

    children, active, owned, witnessed = {}, {}, {}, set()
    for key, node in nodes.items():
        children.setdefault(node['parent_frame_id'], []).append(key)
    stack = [(root, True)]
    while stack:
        key, entering = stack.pop()
        node = nodes[key]
        index = node['target_index']
        if not entering:
            if key in owners:
                _require(key in witnessed, 'target window lacks its own closing witness')
                del active[index]
            continue
        stack.append((key, False))
        stack.extend((child, True) for child in children.get(key, ()))
        if index == primary or not targets[index]['verified']:
            continue
        if index not in active:
            _require(key in owners, 'missing target window')
            active[index] = key
            owned[key] = 0.0
        else:
            _require(key not in owners, 'nested target window')
        owner = active[index]
        window = owners[owner]
        number = node['event_sequence']
        if number is not None:
            _require(window['entry_sequence'] < number <= window['exit_sequence']
                     and hits[number].get('target') == window['target_cid'], 'hit outside target window')
            if key == window.get('closing_frame_id', owner) and number == window['exit_sequence']:
                witnessed.add(owner)
        owned[owner] += node['hp_loss']

    for index, target in enumerate(targets):
        if index == primary or not target['verified']:
            continue
        spans = groups.get(index)
        _require(spans, 'missing verified target windows')
        spans.sort(key=lambda item: item['entry_sequence'])
        hp, through = target['hp_before'], fresh_floor
        for window in spans:
            _require(through <= window['entry_sequence'] and hp == window['hp_before']
                     and window['target_cid'] == spans[0]['target_cid'], 'discontinuous target windows')
            _require(abs(owned[window['frame_id']] - window['total_hp_debit'])
                     <= max(.05, window['total_hp_debit'] * 1e-6), 'target window attribution mismatch')
            hp, through = window['hp_after'], window['exit_sequence']
        _require(hp == target['hp_after'] and all(
            abs(sum(item[k] for item in spans) - target[k]) <= max(.05, abs(target[k]) * 1e-6)
            for k in amounts), 'target windows disagree with ledger')


@dataclass
class _OwnedDebits:
    first: int
    last: int
    total: float = 0
    lethal: int = 0


@dataclass
class _MovementEvidence:
    debits: dict
    linked: dict
    stationary: set
    entry_bounds: dict


def _retirement_reference(check, target, hit, observations, remaining):
    """Validate the detached observations. Only the finish itself pays."""
    _require(check.keys() == {'version', 'sequence', 'target_uid', 'target_cid', 'endpoints', 'writer_hp'}
             and type(check['version']) is int and check['version'] == 1
             and _integer(check['sequence']) and target['verified'] and hit is not None
             and check['target_uid'] == target['target_uid'] and check['target_cid'] == hit.get('target')
             and observations and observations[-1] == check['sequence'], 'unbound or superseded retirement')
    pairs = check['endpoints']
    _require(type(pairs) is list and 0 < len(pairs) <= remaining
             and _number(check['writer_hp']) and check['writer_hp'] == 0
             and all(type(pair) is list and len(pair) == 2
                     and all(_number(hp) and hp == 0 for hp in pair) for pair in pairs),
             'invalid retirement endpoints')
    return check['sequence'], remaining - len(pairs)


def _verify_transfers(record, body, nodes, hits, observed_events, observations, fresh_floor):
    """Replay each actual change under the innermost owner for that target.

    The frame list is in entry order. Its half-open movement spans must nest,
    and original events must close in return order. No endpoint or parent
    residual supplies a missing movement. Work and storage are linear.
    """
    flow = body['transfers']
    _require(type(flow) is list and len(flow) <= MAX_FRAMES, 'invalid transfer bound')
    targets = body['targets']
    # Closing HP, debits, recoveries and MaxHP net adjustment.
    balances = [[t['hp_before'], 0, 0, 0] for t in targets]
    windows = {item['frame_id']: item for item in body['intervals']}
    openings, active, stack = {}, {}, []
    debits, linked, stationary, retired = {}, {}, set(), set()
    # Sequence bounds follow the actual traversal, including nested returns
    # and linked observations, even when a component was omitted for space.
    order, entry_positions, bounds, subjects = [fresh_floor], {}, {}, {}
    last_change = [-1] * len(targets)
    cursor, remaining = 0, MAX_FRAMES

    def advance(stop):
        nonlocal cursor, remaining
        _require(cursor <= stop <= len(flow), 'overlapping transfer spans')
        while cursor < stop:
            item = flow[cursor]
            _require(type(item) is list and len(item) == 5, 'invalid transfer')
            owner, kind, before, after, reference = item
            _require(_integer(owner) and owner in nodes and kind in ('hp', 'rebase', 'finish', 'fake_death')
                     and _number(before, positive=True) and _number(after, positive=True)
                     and (kind not in ('finish', 'fake_death') or before > 0 and after == 0),
                     'invalid transfer movement')
            node = nodes[owner]
            index = node['target_index']
            _require(active.get(index) and active[index][-1] == owner, 'transfer outside its owner')
            _require(owner not in windows or windows[owner]['version'] == 4, 'observation window owns a transfer')
            target = targets[index]
            balance = balances[index]
            if kind == 'finish' and type(reference) is dict:
                reference, remaining = _retirement_reference(
                    reference, target, hits.get(node['event_sequence']),
                    observations.get(target['target_uid']), remaining)
            if target['verified']:
                _require(index not in retired and balance[0] == before, 'disconnected HP transfer')
                if kind == 'finish':
                    _require(reference is not None and node['event_sequence'] is not None,
                             'unbound lethal transfer')
                    retired.add(index)
                balance[0] = after
                if before != after:
                    last_change[index] = cursor
                if kind == 'rebase':
                    balance[3] += after - before
                    _require(before == after or reference is not None, 'unwitnessed MaxHP change')
                elif after > before:
                    balance[2] += after - before
                elif after < before:
                    balance[1] += before - after
                    # The consumer derives the amount, the first and final
                    # debit, and how many times this frame actually hit zero.
                    state = debits.setdefault(owner, _OwnedDebits(cursor, cursor))
                    state.total += before - after
                    state.last = cursor
                    state.lethal += int(after == 0)
            if reference is not None:
                _require(_integer(reference) and order[-1] < reference < record['sequence']
                         and reference not in linked, 'invalid transfer observation order')
                observed = observed_events.get(reference)
                hit = hits.get(node['event_sequence'])
                _require(observed is not None and _same_clock_scope(observed, record)
                         and observed.get('target_instance') == node['target_uid']
                         and observed.get('target_uid', node['target_uid']) == node['target_uid']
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
                order.append(reference)
                linked[reference] = owner
            cursor += 1

    def close():
        node = stack.pop()
        owner, index = node['frame_id'], node['target_index']
        advance(node['hp_span'][1])
        active[index].pop()
        if targets[index]['verified']:
            _require(node['hp_endpoints'][1] == balances[index][0], 'disconnected frame HP closing')
            if last_change[index] < node['hp_span'][0]:
                stationary.add(owner)
            amount = debits[owner].total if owner in debits else 0
            _require(node['hp_loss'] == amount, 'reported HP differs from owned writes')
        if owner in windows:
            window, start, end = windows[owner], openings[owner], balances[index]
            _require(start[0] == window['hp_before'] and end[0] == window['hp_after']
                     and [end[i] - start[i] for i in range(1, 4)] ==
                     [window['total_hp_debit'], window['total_hp_heal'], window['total_maxhp_rebase']],
                     'target window disagrees with transfers')
        if node['event_sequence'] is not None:
            _require(order[-1] < node['event_sequence'], 'disordered transfer owner')
            order.append(node['event_sequence'])
            k = entry_positions[owner]
            bounds[owner] = (order[k - 1], order[k])
        if owner in windows:
            k = entry_positions[owner]
            _require(k < len(order) and order[k - 1] <= window['entry_sequence'] < order[k]
                     and window['exit_sequence'] == order[-1], 'disordered target window')

    for node in nodes.values():
        parent, key, index = node['parent_frame_id'], node['frame_id'], node['target_index']
        span = node['hp_span']
        _require(type(span) is list and len(span) == 2 and all(_integer(n, zero=True) for n in span)
                 and span[0] <= span[1] <= len(flow), 'invalid transfer span')
        while stack and stack[-1]['frame_id'] != parent:
            close()
        _require((stack and stack[-1]['frame_id'] == parent) or (not stack and parent == 0)
                 and span == [0, len(flow)], 'disconnected transfer tree')
        _require(len(stack) < 32, 'excessive transfer depth')
        advance(span[0])
        entry_positions[key] = len(order)
        endpoints = node['hp_endpoints']
        _require(type(endpoints) is list and len(endpoints) == 2
                 and all(n is None or _number(n) for n in endpoints), 'invalid frame HP endpoints')
        if targets[index]['verified']:
            _require(all(_number(n, positive=True) for n in endpoints)
                     and endpoints[0] == balances[index][0], 'disconnected frame HP opening')
            if node['event_sequence'] is not None:
                cid = hits[node['event_sequence']].get('target')
                _require(isinstance(cid, str) and 0 < len(cid) <= 128 and subjects.setdefault(index, cid) == cid,
                         'target identity changed across owners')
        active.setdefault(index, []).append(key)
        if key in windows:
            openings[key] = balances[index].copy()
        stack.append(node)
    while stack:
        close()
    for target, balance in zip(targets, balances):
        if target['verified']:
            _require(balance == [target['hp_after'], target['total_hp_debit'], target['total_hp_heal'],
                                 target['total_maxhp_rebase']], 'target differs from its transfer journal')
    return _MovementEvidence(debits, linked, stationary, bounds)


def _commit(record, pending, resolutions, components, version, observed_events, target_observations,
            used_finishes, component_finishes, fresh_floor):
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
    _require(record.get('source') is None and type(record.get('amount')) is int
             and record['amount'] == 0 and isinstance(body, dict)
             and body.keys() == fields and type(body['version']) is int and body['version'] == version
             and _integer(body['root_frame_id']) and type(body['complete']) is bool, 'invalid root receipt')
    root = body['root_frame_id']
    _require(root in pending, 'receipt has no pending original hits')
    hits, _ = pending[root]
    targets, frames = body['targets'], body['frames']
    _require(type(targets) is list and 0 < len(targets) <= MAX_TARGETS
             and type(frames) is list and 0 < len(frames) <= MAX_FRAMES, 'receipt exceeds bounds')
    for target in targets:
        _target(target, body['complete'])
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
        _require(type(index) is int and 0 <= index < len(targets), 'invalid target index')
        target = targets[index]
        _require(node['source'] is None or isinstance(node['source'], str)
                 and re.fullmatch(r'(?:char|token)_[A-Za-z0-9_#.-]{1,128}', node['source']), 'invalid frame source')
        _require(node['source_character_uid'] is None or type(node['source_character_uid']) is int
                 and 0 <= node['source_character_uid'] <= 0xffffffff, 'invalid actor UID')
        _require(node['target_uid'] is None or isinstance(node['target_uid'], str)
                 and re.fullmatch(r'[1-9][0-9]{0,9}', node['target_uid'])
                 and int(node['target_uid']) <= 0xffffffff, 'invalid frame target UID')
        _require(type(node['damage_type']) is int and -(1 << 31) <= node['damage_type'] < (1 << 31),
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
        _verify_target_windows(record, body, nodes, hits, fresh_floor)
        movement_evidence = _verify_transfers(record, body, nodes, hits, observed_events,
                                              target_observations, fresh_floor)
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
    del pending[root]


def atomic_settlement_resolutions(events, version, commit_version=None, *, accepted_sequence=None,
                                  baseline_sequence=0, receipts=None, retained_after=None):
    """Return HP overrides and trusted component decisions from one preflight.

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
        return {}, {}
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
        atomic_settlement_resolutions(events[:split], version, commit_version, baseline_sequence=retained_after)
        events = events[split:]
    fresh_floor = baseline_sequence if accepted_sequence is None else accepted_sequence
    if commit_version in (2, 3, 4, 5, 6, 7, 8):
        _require(_integer(fresh_floor, zero=True), 'invalid fresh prefix floor')
    pending, resolutions, components, closed_roots = {}, {}, {}, set()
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
            _commit(event, pending, resolutions, components, commit_version, observed_events, target_observations,
                    used_finishes, component_finishes, fresh_floor)
            closed_roots.add(event['proof'][COMMIT]['root_frame_id'])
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
                 and event['sequence'] not in resolutions and event['sequence'] not in hits
                 and frame_id not in frame_ids,
                 'pending roots or frames exceed bounds')
        hits[event['sequence']] = event
        frame_ids.add(frame_id)
    _require(not pending, 'bounded prefix ends before root commit')
    return resolutions, components


def atomic_hp_resolutions(events, version, commit_version=None, *, accepted_sequence=None,
                          baseline_sequence=0, receipts=None):
    """Compatibility API: numeric HP overrides, after the complete preflight."""
    return atomic_settlement_resolutions(events, version, commit_version,
        accepted_sequence=accepted_sequence, baseline_sequence=baseline_sequence, receipts=receipts)[0]
