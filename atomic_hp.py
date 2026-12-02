"""Validate canonical root-close HP receipts before reducing any event.

This is a bounded, batch-local proof reader, not a diagnostic join or an event
cache. The producer owns HP flow; the consumer checks references/arithmetic and
continues to own actor, scope, deployment and skill attribution.
"""
from math import isfinite
import re

MAX_EVENTS = 100000
MAX_ROOTS = 8
MAX_FRAMES = 8192
MAX_TARGETS = 2048
MAX_SAFE = 9007199254740991
PENDING = 'atomic_hp_pending'
COMMIT = 'atomic_hp_commit'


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


def _commit(record, pending, resolutions):
    proof = record.get('proof')
    body = proof.get(COMMIT) if isinstance(proof, dict) else None
    allowed = {'sequence', 'frame', 'game_time', 'source', 'kind', 'amount', 'proof'}
    _require(record.keys() in (allowed, allowed | {'native_autochess_scope'})
             and isinstance(proof, dict) and proof.keys() == {'method', COMMIT}
             and proof['method'] == COMMIT, 'invalid receipt envelope')
    _require(record.get('source') is None and type(record.get('amount')) is int
             and record['amount'] == 0 and isinstance(body, dict)
             and body.keys() == {'version', 'root_frame_id', 'complete', 'targets', 'frames'}
             and type(body['version']) is int and body['version'] == 1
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
    seen = set()
    sums = [0.0] * len(targets)
    referenced = set()
    for node in frames:
        fields = {'frame_id', 'parent_frame_id', 'target_index', 'event_sequence', 'source',
                  'source_character_uid', 'target_uid', 'damage_type', 'hp_loss'}
        _require(isinstance(node, dict) and node.keys() == fields and _integer(node['frame_id'])
                 and node['frame_id'] not in seen, 'invalid or duplicate frame')
        if not seen:
            _require(node['frame_id'] == root and type(node['parent_frame_id']) is int
                     and node['parent_frame_id'] == 0, 'missing root frame')
        else:
            _require(_integer(node['parent_frame_id']) and node['parent_frame_id'] in seen,
                     'frame is disconnected or cyclic')
        seen.add(node['frame_id'])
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
            _require(original.get('target_instance') == target['target_instance']
                     and original.get('target_uid') == node['target_uid'] == target['target_uid']
                     and original.get('source') == node['source']
                     and original.get('source_character_uid') == node['source_character_uid']
                     and (original.get('source_character_uid') is None
                          or type(original['source_character_uid']) is int)
                     and type(original.get('damage_type')) is int
                     and original['damage_type'] == node['damage_type']
                     and type(node['damage_type']) is int and node['damage_type'] in (1, 2, 3, 5),
                     'verified hit identity changed')
        resolutions[number] = hp if target['verified'] else None
    _require(referenced == hits.keys(), 'receipt omits pending hits')
    for index, target in enumerate(targets):
        if target['verified']:
            _require(abs(sums[index] - target['total_hp_debit']) <= max(.05, target['total_hp_debit']*1e-6),
                     'frame sum does not conserve')
    del pending[root]


def atomic_hp_resolutions(events, version, commit_version=None, *, accepted_sequence=None,
                          baseline_sequence=0, receipts=None):
    """Return only numeric HP overrides (None means explicit legacy fallback).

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
        return {}
    _require(isinstance(events, (list, tuple)) and len(events) <= MAX_EVENTS, 'invalid prefix bound')
    _require(type(commit_version) is int and commit_version == 1, 'unsupported commit capability')
    pending, resolutions, closed_roots = {}, {}, set()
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
        proof = event.get('proof')
        has_marker = isinstance(proof, dict) and PENDING in proof
        commit = event.get('kind') == COMMIT
        if not has_marker and not commit:
            continue
        _require(enabled and _integer(event.get('sequence')), 'undeclared atomic HP input')
        _require(_integer(event.get('frame'), zero=True) and _number(event.get('game_time'), positive=True),
                 'invalid atomic event clock')
        if commit:
            _commit(event, pending, resolutions)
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
    return resolutions
