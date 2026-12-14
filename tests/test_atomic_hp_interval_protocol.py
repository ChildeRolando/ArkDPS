"""Version two can certify a lethal child without certifying its whole target."""
from copy import deepcopy

import pytest

from atomic_hp import MAX_FRAMES, MAX_TARGETS, atomic_hp_resolutions
from event_probe import event_processing_payload


def _hit(sequence, frame_id, uid='501', pointer='0x10000', cid='enemy_cross_target'):
    return dict(sequence=sequence, frame=30, game_time=1, source='char_test', source_character_uid=101,
                kind='damage_settlement', amount=0, settlement_complete=False, shield_absorbed=None,
                target=cid, target_uid=uid, target_instance=pointer, damage_type=2,
                proof={'atomic_hp_pending': {'version': 1, 'root_frame_id': 1, 'frame_id': frame_id}})


def _finish(sequence):
    return dict(sequence=sequence, frame=30, game_time=1, source=None, kind='enemy_finish', amount=0,
                target='enemy_cross_target', target_instance='501', hp_after=0, finish_reason=2,
                proof={'method': 'Enemy.OnFinish'})


def _target(pointer, uid, verified, before, after, debit):
    return dict(target_instance=pointer, target_uid=uid, verified=verified, hp_before=before, hp_after=after,
                total_hp_debit=debit, total_hp_heal=0, total_maxhp_rebase=0, attributed_hp_debit=debit,
                event_bound_hp_debit=debit, unattributed_hp_debit=0, unbound_hp_debit=0)


def _node(frame_id, parent, sequence, debit, index=1, uid='501'):
    return dict(frame_id=frame_id, parent_frame_id=parent, target_index=index, event_sequence=sequence,
                source='char_test', source_character_uid=101, target_uid=uid, damage_type=2, hp_loss=debit)


def _commit(sequence, targets, frames, intervals):
    body = dict(version=2, root_frame_id=1, complete=True, targets=targets, frames=frames, intervals=intervals)
    return dict(sequence=sequence, frame=30, game_time=1, source=None, kind='atomic_hp_commit', amount=0,
                proof={'method': 'atomic_hp_commit', 'atomic_hp_commit': body})


def _prefix():
    earlier = _hit(1, 2)
    earlier.update(amount=2, hp_after=8)
    owner = _hit(3, 3)
    outer = _hit(4, 1, '502', '0x20000', 'enemy_outer_target')
    targets = [_target('0x20000', '502', True, 100, 95, 5), _target('0x10000', '501', False, 10, None, 10)]
    frames = [_node(1, 0, 4, 5, 0, '502'), _node(2, 1, 1, 2), _node(3, 1, 3, 8), _node(4, 3, None, 0)]
    interval = dict(version=1, frame_id=3, entry_sequence=1, exit_sequence=3, finish_sequence=2,
                    target_cid='enemy_cross_target', hp_before=8, hp_after=0, hp_debit=8, zero_child_frame_ids=[4])
    commit = _commit(5, targets, frames, [interval])
    return [earlier, _finish(2), owner, outer, commit], commit['proof']['atomic_hp_commit'], interval


def _resolve(events):
    return atomic_hp_resolutions(events, 8, 2)


def test_interval_only_changes_its_original_hit_and_preserves_the_wire():
    events, body, _ = _prefix()
    frozen = deepcopy(events)
    resolutions = _resolve(events)
    assert resolutions == {1: None, 3: 8, 4: 5}
    assert events == frozen
    assert body['targets'][1]['verified'] is False and body['targets'][1]['hp_after'] is None
    changed = event_processing_payload(events[2], atomic_hp=resolutions)
    assert changed['amount'] == 8 and changed['settlement_complete'] is False
    assert changed['shield_absorbed'] is None and changed.get('nominal_amount') is None
    assert event_processing_payload(events[0], atomic_hp=resolutions)['amount'] == 2


def test_commit_version_must_match_its_exact_declared_capability():
    events, body, _ = _prefix()
    with pytest.raises(ValueError, match='unsupported commit capability'):
        atomic_hp_resolutions(events, 8, 9)
    with pytest.raises(ValueError, match='ledger original'):
        atomic_hp_resolutions(events, 8, 8)
    with pytest.raises(ValueError, match='invalid root receipt'):
        atomic_hp_resolutions(events, 8, 7)
    with pytest.raises(ValueError, match='invalid root receipt'):
        atomic_hp_resolutions(events, 8, 6)
    with pytest.raises(ValueError, match='invalid root receipt'):
        atomic_hp_resolutions(events, 8, 5)
    with pytest.raises(ValueError, match='invalid root receipt'):
        atomic_hp_resolutions(events, 8, 3)
    with pytest.raises(ValueError, match='invalid root receipt'):
        atomic_hp_resolutions(events, 8, 1)
    del body['intervals']
    body['version'] = 1
    with pytest.raises(ValueError, match='invalid root receipt'):
        _resolve(events)
    assert atomic_hp_resolutions(events, 8, 1) == {1: None, 3: None, 4: 5}


def test_version_two_can_report_a_root_without_any_certified_intervals():
    events, body, _ = _prefix()
    body['intervals'] = []
    body['complete'] = body['targets'][0]['verified'] = False
    assert _resolve(events) == {1: None, 3: None, 4: None}


def test_full_capacity_root_resolves_every_cross_target_interval_without_changing_events():
    targets = [_target('0x20000', '501', True, 100, 95, 5)]
    root = _node(1, 0, None, 5, 0, '501')
    frames = [root]
    events, intervals, expected = [], [], {}
    frames_per_target, extra = divmod(MAX_FRAMES - 1, MAX_TARGETS - 1)
    for index in range(1, MAX_TARGETS):
        uid, pointer = str(501 + index), hex(0x20000 + index * 0x100)
        cid = f'enemy_cross_target_{index}'
        sibling_hp, lethal_hp = 1 + index % 3, index + 0.5
        targets.append(_target(pointer, uid, False, sibling_hp + lethal_hp, None, sibling_hp + lethal_hp))

        sibling = _hit(len(events) + 1, len(frames) + 1, uid, pointer, cid)
        sibling.update(amount=sibling_hp, hp_after=lethal_hp)
        events.append(sibling)
        frames.append(_node(len(frames) + 1, 1, sibling['sequence'], sibling_hp, index, uid))
        expected[sibling['sequence']] = None

        finish = dict(_finish(len(events) + 1), target=cid, target_instance=uid)
        owner_id = len(frames) + 1
        owner = _hit(finish['sequence'] + 1, owner_id, uid, pointer, cid)
        events.extend((finish, owner))
        frames.append(_node(owner_id, 1, owner['sequence'], lethal_hp, index, uid))
        expected[owner['sequence']] = lethal_hp

        # Fill the frame limit with the lethal calls' own zero-HP children.
        child_count = frames_per_target - 2 + (index <= extra)
        child_ids = list(range(len(frames) + 1, len(frames) + 1 + child_count))
        frames.extend(_node(child_id, owner_id, None, 0, index, uid) for child_id in child_ids)
        intervals.append(dict(version=1, frame_id=owner_id, entry_sequence=sibling['sequence'],
                              exit_sequence=owner['sequence'], finish_sequence=finish['sequence'],
                              target_cid=cid, hp_before=lethal_hp, hp_after=0, hp_debit=lethal_hp,
                              zero_child_frame_ids=child_ids))

    outer = _hit(len(events) + 1, 1, '501', '0x20000', 'enemy_outer_target')
    root['event_sequence'] = outer['sequence']
    expected[outer['sequence']] = 5
    events.extend((outer, _commit(outer['sequence'] + 1, targets, frames, intervals)))

    assert (len(targets), len(frames), len(intervals)) == (MAX_TARGETS, MAX_FRAMES, MAX_TARGETS - 1)
    frozen = deepcopy(events)
    resolved = _resolve(events)
    assert resolved == expected
    for sequence, hp in expected.items():
        original = frozen[sequence - 1]
        payload = event_processing_payload(events[sequence - 1], atomic_hp=resolved)
        assert payload['amount'] == (original['amount'] if hp is None else hp)
    assert events == frozen


@pytest.mark.parametrize(('key', 'value'), [
    ('version', True), ('frame_id', True), ('frame_id', 1), ('frame_id', 2), ('frame_id', 99),
    ('entry_sequence', False), ('entry_sequence', 0), ('entry_sequence', 2), ('entry_sequence', -1),
    ('exit_sequence', 2), ('exit_sequence', 5), ('exit_sequence', True), ('target_cid', 'enemy_other'),
    ('finish_sequence', 1), ('finish_sequence', 3), ('finish_sequence', True),
    ('hp_before', 9), ('hp_after', False), ('hp_after', 1), ('hp_debit', 0), ('hp_debit', 10**400),
    ('zero_child_frame_ids', []), ('zero_child_frame_ids', [4, 4]), ('zero_child_frame_ids', [True]),
    ('zero_child_frame_ids', [99]), ('extra', True),
])
def test_invalid_interval_cannot_produce_any_adoptable_component(key, value):
    events, _, interval = _prefix()
    interval[key] = value
    with pytest.raises(ValueError, match='atomic HP:'):
        _resolve(events)


@pytest.mark.parametrize(('key', 'value'), [
    ('kind', 'enemy_hp'), ('target', 'enemy_other'), ('target_instance', '502'), ('target_uid', '502'),
    ('hp_after', False), ('hp_after', 1), ('proof', {'method': 'Entity.OnFinish'}),
    ('finish_reason', False), ('finish_reason', 0), ('source', 'char_test'), ('amount', False),
    ('frame', 31), ('game_time', 1.01),
])
def test_finish_must_be_a_real_matching_enemy_terminal_observation(key, value):
    events, _, _ = _prefix()
    events[1][key] = value
    with pytest.raises(ValueError, match='matching terminal observation'):
        _resolve(events)


@pytest.mark.parametrize(('key', 'value'), [
    ('target_uid', '502'), ('target_instance', '0x99999'), ('target', 'enemy_other'),
    ('source', 'char_other'), ('source_character_uid', 999), ('damage_type', 3),
])
def test_interval_owner_must_match_all_original_attribution(key, value):
    events, _, _ = _prefix()
    events[2][key] = value
    with pytest.raises(ValueError, match='verified hit identity changed|interval target CID changed'):
        _resolve(events)


@pytest.mark.parametrize(('key', 'value'), [
    ('parent_frame_id', 2), ('target_index', 0), ('target_uid', '502'), ('hp_loss', 1),
])
def test_zero_witness_must_be_an_exact_descendant(key, value):
    events, body, _ = _prefix()
    body['frames'][3][key] = value
    if key == 'target_index':
        body['frames'][3]['target_uid'] = '502'
    with pytest.raises(ValueError, match='interval zero child'):
        _resolve(events)


def test_other_same_target_descendants_cannot_hide_a_second_debit():
    events, body, _ = _prefix()
    body['frames'].append(_node(5, 4, None, 1))
    with pytest.raises(ValueError, match='unproved descendant'):
        _resolve(events)


def test_same_target_descendant_cannot_hide_its_debit_behind_an_unverified_target_index():
    events, body, _ = _prefix()
    body['targets'].append(_target('0x30000', '503', False, 10, None, 1))
    body['frames'].append(_node(5, 3, 5, 1, 2, '503'))
    events.insert(-1, _hit(5, 5))
    events[-1]['sequence'] = 6
    with pytest.raises(ValueError, match='interval hit target changed'):
        _resolve(events)


def test_same_target_descendant_cannot_fall_back_to_legacy_hp_inside_an_interval():
    events, body, interval = _prefix()
    events[2]['sequence'] = body['frames'][2]['event_sequence'] = interval['exit_sequence'] = 4
    events[3]['sequence'] = body['frames'][0]['event_sequence'] = 5
    events[-1]['sequence'] = 6
    descendant = _hit(3, 5)
    descendant['amount'] = 2
    body['frames'].append(_node(5, 4, 3, 0))
    events.insert(2, descendant)
    with pytest.raises(ValueError, match='unproved descendant'):
        _resolve(events)


def test_interval_validation_respects_non_depth_first_parent_order():
    events, body, _ = _prefix()
    body['frames'][3]['parent_frame_id'] = 5
    body['frames'].insert(3, _node(5, 3, None, 0, 0, '502'))
    body['frames'].insert(4, _node(6, 1, None, 0, 0, '502'))
    assert _resolve(events) == {1: None, 3: 8, 4: 5}


def test_one_interval_can_use_a_finish_only_in_its_fresh_prefix():
    events, body, _ = _prefix()
    events.pop(0)
    body['frames'].pop(1)
    options = dict(accepted_sequence=2, receipts={2: events[0]})
    with pytest.raises(ValueError, match='interval entry precedes the fresh prefix'):
        atomic_hp_resolutions(events, 8, 2, **options)
    with pytest.raises(ValueError, match='matching terminal observation'):
        _resolve(events[1:])


@pytest.mark.parametrize('watermark', ['accepted', 'baseline'])
def test_interval_entry_cannot_precede_the_fresh_prefix_floor(watermark):
    events, body, interval = _prefix()
    entry = dict(_finish(1), kind='enemy_enter', proof={'method': 'Born'})
    events[0] = entry
    body['frames'].pop(1)
    if watermark == 'accepted':
        options = dict(accepted_sequence=1, receipts={1: entry})
    else:
        options = dict(baseline_sequence=1)
        events.pop(0)
    assert atomic_hp_resolutions(events, 8, 2, **options) == {3: 8, 4: 5}
    interval['entry_sequence'] = 0
    with pytest.raises(ValueError, match='interval entry precedes the fresh prefix'):
        atomic_hp_resolutions(events, 8, 2, **options)


def test_version_two_denies_intervals_on_incomplete_roots():
    events, body, _ = _prefix()
    body['complete'] = body['targets'][0]['verified'] = False
    with pytest.raises(ValueError, match='incomplete root'):
        _resolve(events)


def test_interval_duplicates_never_resolve_twice():
    events, body, interval = _prefix()
    body['intervals'].append(deepcopy(interval))
    with pytest.raises(ValueError, match='duplicate interval owner'):
        _resolve(events)


def test_finish_cannot_cross_autochess_scope_even_when_its_clock_matches():
    events, _, _ = _prefix()
    stamp = dict(protocol_version=1, status='available', verified_same_frame=True, scope_key='scope-1',
                 phase=5, round=2, collection_mode='all', frame=30, game_time=1)
    for event in events:
        event['native_autochess_scope'] = deepcopy(stamp)
    assert _resolve(events)[3] == 8
    events[1]['native_autochess_scope']['scope_key'] = 'scope-2'
    with pytest.raises(ValueError, match='matching terminal observation'):
        _resolve(events)


@pytest.mark.parametrize('kind', ['enemy_finish', 'enemy_enter', 'enemy_hp', 'enemy_reborn', 'enemy_fake_death'])
def test_interval_rejects_other_target_lifecycle_observations_in_its_window(kind):
    events, body, interval = _prefix()
    events[2]['sequence'] = body['frames'][2]['event_sequence'] = interval['exit_sequence'] = 4
    events[3]['sequence'] = body['frames'][0]['event_sequence'] = 5
    events[-1]['sequence'] = 6
    contradiction = dict(_finish(3), kind=kind)
    events.insert(2, contradiction)
    with pytest.raises(ValueError, match='contradictory interval target observation'):
        _resolve(events)
    contradiction['target_instance'] = '503'
    assert _resolve(events) == {1: None, 4: 8, 5: 5}


def test_lifecycle_after_the_owned_interval_exit_does_not_change_its_resolution():
    events, body, _ = _prefix()
    events[3]['sequence'] = body['frames'][0]['event_sequence'] = 5
    events[-1]['sequence'] = 6
    events.insert(3, dict(_finish(4), kind='enemy_reborn', amount=10, hp_after=10))
    assert _resolve(events) == {1: None, 3: 8, 5: 5}


def _sibling_interval_prefix():
    events, body, interval = _prefix()
    events[-1]['sequence'] = 7
    events[-1:-1] = [_finish(5), _hit(6, 5)]
    body['frames'].extend([_node(5, 1, 6, 8), _node(6, 5, None, 0)])
    sibling = dict(interval, frame_id=5, finish_sequence=5, entry_sequence=3, exit_sequence=6,
                   zero_child_frame_ids=[6])
    body['intervals'].append(sibling)
    return events, body, sibling


def test_distinct_sibling_intervals_can_touch_at_a_sequence_boundary():
    events, _, _ = _sibling_interval_prefix()
    assert _resolve(events) == {1: None, 3: 8, 4: 5, 6: 8}


def test_same_target_sibling_interval_windows_cannot_overlap():
    events, _, sibling = _sibling_interval_prefix()
    sibling['entry_sequence'] = 2
    with pytest.raises(ValueError, match='overlapping intervals'):
        _resolve(events)


def test_same_target_ancestor_intervals_cannot_overlap_even_with_disjoint_windows():
    events, body, _ = _sibling_interval_prefix()
    body['frames'][4]['parent_frame_id'] = 3
    with pytest.raises(ValueError, match='interval overlaps another owner'):
        _resolve(events)


def test_two_roots_cannot_reuse_the_same_finish():
    events, _, _ = _prefix()
    second_hit = _hit(6, 12)
    second_hit['proof']['atomic_hp_pending']['root_frame_id'] = 11
    second_commit = deepcopy(events[-1])
    second_commit['sequence'] = 7
    body = second_commit['proof']['atomic_hp_commit']
    body['root_frame_id'] = 11
    body['targets'][0]['verified'] = False
    body['frames'] = [_node(11, 0, None, 0, 0, '502'), _node(12, 11, 6, 8), _node(13, 12, None, 0)]
    body['intervals'][0].update(frame_id=12, exit_sequence=6, zero_child_frame_ids=[13])
    with pytest.raises(ValueError, match='repeated interval finish'):
        _resolve([*events, second_hit, second_commit])
