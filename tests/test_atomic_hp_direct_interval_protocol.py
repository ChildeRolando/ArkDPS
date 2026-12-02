"""Capability three certifies a single cross-target call's owned HP window."""
from copy import deepcopy

import pytest

from atomic_hp import MAX_FRAMES, MAX_TARGETS, atomic_hp_resolutions
from event_probe import event_processing_payload
from test_atomic_hp_interval_protocol import _commit, _finish, _hit, _node, _prefix, _target


def direct_prefix(*, terminal=False):
    before, after = 8, 0 if terminal else 3
    owner_sequence = 3 if terminal else 2
    earlier = _hit(1, 2)
    earlier.update(amount=2, hp_after=before)
    owner = _hit(owner_sequence, 3)
    outer = _hit(owner_sequence + 1, 1, '502', '0x20000', 'enemy_outer_target')
    debit = before - after
    targets = [_target('0x20000', '502', True, 100, 95, 5),
               _target('0x10000', '501', False, 10, None, debit + 2)]
    frames = [_node(1, 0, outer['sequence'], 5, 0, '502'),
              _node(2, 1, 1, 2), _node(3, 1, owner_sequence, debit)]
    interval = dict(version=2, frame_id=3, entry_sequence=1, exit_sequence=owner_sequence,
                    finish_sequence=2 if terminal else None, target_cid='enemy_cross_target',
                    hp_before=before, hp_after=after, hp_debit=debit, zero_child_frame_ids=[])
    commit = _commit(outer['sequence'] + 1, targets, frames, [interval])
    body = commit['proof']['atomic_hp_commit']
    body['version'] = 3
    events = [earlier, *([_finish(2)] if terminal else []), owner, outer, commit]
    return events, body, interval


def resolve(events, **options):
    return atomic_hp_resolutions(events, 8, 3, **options)


@pytest.mark.parametrize('terminal', [False, True], ids=['nonlethal', 'terminal'])
def test_direct_window_adopts_only_its_own_original_hit_without_upgrading_other_components(terminal):
    events, body, interval = direct_prefix(terminal=terminal)
    frozen = deepcopy(events)
    owner = events[-3]
    expected = {1: None, owner['sequence']: interval['hp_debit'], events[-2]['sequence']: 5}
    assert resolve(events) == expected
    assert events == frozen
    assert body['targets'][1]['verified'] is False and body['targets'][1]['hp_after'] is None
    processed = event_processing_payload(owner, atomic_hp=expected)
    assert processed['amount'] == interval['hp_debit']
    assert processed['settlement_complete'] is False and processed['shield_absorbed'] is None
    assert all(key not in processed for key in ('nominal_amount', 'hp_before', 'hp_after', 'killed'))
    assert event_processing_payload(events[0], atomic_hp=expected)['amount'] == 2


@pytest.mark.parametrize('kind', [1, 2, 3, 5])
def test_direct_window_preserves_the_original_damage_type(kind):
    events, body, _ = direct_prefix()
    events[1]['damage_type'] = body['frames'][2]['damage_type'] = kind
    assert resolve(events) == {1: None, 2: 5, 3: 5}


def test_capability_three_can_read_the_unchanged_witnessed_terminal_interval_shape():
    events, body, _ = _prefix()
    body['version'] = 3
    assert resolve(events) == {1: None, 3: 8, 4: 5}


def test_one_capability_three_root_can_contain_both_interval_versions():
    events, body, _ = _prefix()
    body['version'] = 3
    body['targets'].append(_target('0x30000', '503', False, 20, None, 5))
    body['frames'].append(_node(5, 1, 5, 5, 2, '503'))
    body['intervals'].append(dict(version=2, frame_id=5, entry_sequence=4, exit_sequence=5,
                                  finish_sequence=None, target_cid='enemy_direct_target',
                                  hp_before=20, hp_after=15, hp_debit=5, zero_child_frame_ids=[]))
    events[-1]['sequence'] = 6
    events.insert(-1, _hit(5, 5, '503', '0x30000', 'enemy_direct_target'))
    assert resolve(events) == {1: None, 3: 8, 4: 5, 5: 5}


def test_capability_three_root_can_report_no_intervals():
    events, body, _ = direct_prefix()
    body['intervals'] = []
    assert resolve(events) == {1: None, 2: None, 3: 5}


@pytest.mark.parametrize('capability', [1, 2])
def test_earlier_capabilities_cannot_accept_a_version_three_root(capability):
    events, _, _ = direct_prefix()
    with pytest.raises(ValueError, match='invalid root receipt'):
        atomic_hp_resolutions(events, 8, capability)


def test_version_two_cannot_accept_a_direct_interval_by_relabelling_only_the_root():
    events, body, _ = direct_prefix()
    body['version'] = 2
    with pytest.raises(ValueError, match='invalid interval fields'):
        atomic_hp_resolutions(events, 8, 2)


@pytest.mark.parametrize(('key', 'value'), [
    ('version', True), ('version', 0), ('version', 3), ('frame_id', True), ('frame_id', 1),
    ('frame_id', 99), ('entry_sequence', False), ('entry_sequence', -1), ('entry_sequence', 2),
    ('exit_sequence', False), ('exit_sequence', 1), ('exit_sequence', 4),
    ('finish_sequence', 1), ('finish_sequence', False), ('target_cid', 'enemy_other'),
    ('hp_before', False), ('hp_before', 0), ('hp_before', 3), ('hp_before', float('nan')),
    ('hp_after', True), ('hp_after', -1), ('hp_after', 8), ('hp_after', 9),
    ('hp_after', float('inf')), ('hp_debit', 0), ('hp_debit', False), ('hp_debit', 5.000001),
    ('hp_debit', 10**400), ('zero_child_frame_ids', None), ('zero_child_frame_ids', ()),
    ('zero_child_frame_ids', [99]), ('extra', 0),
])
def test_direct_window_rejects_bad_fields_before_any_resolution_can_be_used(key, value):
    events, _, interval = direct_prefix()
    interval[key] = value
    with pytest.raises(ValueError, match='atomic HP:'):
        resolve(events)


@pytest.mark.parametrize('kind', ['enemy_finish', 'enemy_enter', 'enemy_hp', 'enemy_reborn', 'enemy_fake_death'])
def test_nonlethal_window_has_no_same_target_lifecycle_or_hp_observation(kind):
    events, body, interval = direct_prefix()
    events[1]['sequence'] = body['frames'][2]['event_sequence'] = interval['exit_sequence'] = 3
    events[2]['sequence'] = body['frames'][0]['event_sequence'] = 4
    events[-1]['sequence'] = 5
    observation = dict(_finish(2), kind=kind)
    events.insert(1, observation)
    with pytest.raises(ValueError, match='contradictory interval target observation'):
        resolve(events)
    observation['target_instance'] = '503'
    assert resolve(events) == {1: None, 3: 5, 4: 5}


def test_same_target_activity_after_a_direct_window_exit_does_not_reopen_that_window():
    events, body, _ = direct_prefix()
    events[2]['sequence'] = body['frames'][0]['event_sequence'] = 4
    events[-1]['sequence'] = 5
    events.insert(2, dict(_finish(3), kind='enemy_reborn', hp_after=20, amount=20))
    assert resolve(events) == {1: None, 2: 5, 4: 5}


@pytest.mark.parametrize(('key', 'value'), [
    ('finish_sequence', None), ('finish_sequence', False), ('finish_sequence', 1),
    ('finish_sequence', 3), ('zero_child_frame_ids', [4]),
])
def test_terminal_direct_window_still_requires_its_own_fresh_terminal_reference(key, value):
    events, _, interval = direct_prefix(terminal=True)
    interval[key] = value
    with pytest.raises(ValueError, match='atomic HP:'):
        resolve(events)


@pytest.mark.parametrize(('key', 'value'), [
    ('kind', 'enemy_hp'), ('target', 'enemy_other'), ('target_instance', '503'), ('target_uid', '503'),
    ('source', 'char_test'), ('amount', False), ('finish_reason', 0), ('finish_reason', False),
    ('hp_after', 1), ('hp_after', False), ('frame', 31), ('game_time', 1.1),
    ('proof', {'method': 'Enemy.DoFakeDeath'}),
])
def test_terminal_direct_window_rejects_a_changed_raw_terminal_observation(key, value):
    events, _, _ = direct_prefix(terminal=True)
    events[1][key] = value
    with pytest.raises(ValueError, match='atomic HP:'):
        resolve(events)


def test_terminal_direct_window_cannot_borrow_a_finish_from_before_its_entry():
    events, _, interval = direct_prefix(terminal=True)
    interval['entry_sequence'] = events[1]['sequence']
    with pytest.raises(ValueError, match='invalid or repeated interval finish'):
        resolve(events)


def test_terminal_direct_window_rejects_a_second_same_target_lifecycle_in_the_window():
    events, body, interval = direct_prefix(terminal=True)
    events[2]['sequence'] = body['frames'][2]['event_sequence'] = interval['exit_sequence'] = 4
    events[3]['sequence'] = body['frames'][0]['event_sequence'] = 5
    events[-1]['sequence'] = 6
    events.insert(2, dict(_finish(3), kind='enemy_reborn'))
    with pytest.raises(ValueError, match='contradictory interval target observation'):
        resolve(events)


@pytest.mark.parametrize('through_other_target', [False, True])
def test_direct_window_rejects_even_zero_same_target_descendants(through_other_target):
    events, body, _ = direct_prefix()
    if through_other_target:
        body['frames'].append(_node(4, 3, None, 0, 0, '502'))
        body['frames'].append(_node(5, 4, None, 0))
    else:
        body['frames'].append(_node(4, 3, None, 0))
    with pytest.raises(ValueError, match='direct interval has a same-target descendant'):
        resolve(events)


def test_direct_window_can_have_a_descendant_for_an_independent_other_target():
    events, body, _ = direct_prefix()
    body['frames'].append(_node(4, 3, None, 0, 0, '502'))
    assert resolve(events) == {1: None, 2: 5, 3: 5}


@pytest.mark.parametrize('through_other_target', [False, True])
def test_direct_window_cannot_certify_beneath_a_same_target_legacy_fallback_parent(through_other_target):
    events, body, _ = direct_prefix()
    # The raw parent still carries an unverified legacy amount. Its zero
    # tracked debit cannot turn it into an independent child-window witness.
    body['frames'][1]['hp_loss'] = 0
    owner = body['frames'][2]
    if through_other_target:
        body['frames'].insert(2, _node(4, 2, None, 0, 0, '502'))
        owner['parent_frame_id'] = 4
    else:
        owner['parent_frame_id'] = 2
    with pytest.raises(ValueError, match='direct interval has a same-target ancestor'):
        resolve(events)


def test_direct_window_can_be_nested_below_an_independent_other_target():
    events, body, _ = direct_prefix()
    body['frames'].insert(1, _node(4, 1, None, 0, 0, '502'))
    body['frames'][3]['parent_frame_id'] = 4
    assert resolve(events) == {1: None, 2: 5, 3: 5}


@pytest.mark.parametrize('capability', [2, 3])
def test_the_old_witnessed_interval_keeps_its_original_ancestor_rules(capability):
    events, body, _ = _prefix()
    body['version'] = capability
    body['frames'][2]['parent_frame_id'] = 2
    assert atomic_hp_resolutions(events, 8, capability) == {1: None, 3: 8, 4: 5}


@pytest.mark.parametrize(('key', 'value'), [
    ('target_instance', '0x30000'), ('target_uid', '503'), ('source', 'char_other'),
    ('source_character_uid', 102), ('source_character_uid', True), ('damage_type', 3),
    ('damage_type', True),
])
def test_direct_window_cannot_change_the_original_hit_identity(key, value):
    events, _, _ = direct_prefix()
    events[1][key] = value
    with pytest.raises(ValueError, match='verified hit identity changed'):
        resolve(events)


def test_direct_window_terminal_cannot_cross_native_scope():
    events, _, _ = direct_prefix(terminal=True)
    stamp = dict(protocol_version=1, status='available', verified_same_frame=True, scope_key='scope-1',
                 phase=5, round=2, collection_mode='all', frame=30, game_time=1)
    for event in events:
        event['native_autochess_scope'] = deepcopy(stamp)
    assert resolve(events) == {1: None, 3: 8, 4: 5}
    events[1]['native_autochess_scope']['scope_key'] = 'scope-2'
    with pytest.raises(ValueError, match='matching terminal observation'):
        resolve(events)


@pytest.mark.parametrize('watermark', ['accepted', 'baseline'])
@pytest.mark.parametrize('terminal', [False, True])
def test_direct_window_entry_cannot_precede_the_current_prefix(watermark, terminal):
    events, body, interval = direct_prefix(terminal=terminal)
    events[0] = dict(_finish(1), kind='enemy_enter', proof={'method': 'Born'})
    body['frames'].pop(1)
    if watermark == 'accepted':
        options = dict(accepted_sequence=1, receipts={1: deepcopy(events[0])})
    else:
        options = dict(baseline_sequence=1)
        events.pop(0)
    owner_sequence = 3 if terminal else 2
    assert resolve(events, **options) == {owner_sequence: interval['hp_debit'], owner_sequence + 1: 5}
    interval['entry_sequence'] = 0
    with pytest.raises(ValueError, match='interval entry precedes the fresh prefix'):
        resolve(events, **options)


def sibling_prefix():
    events, body, interval = direct_prefix()
    body['frames'][0]['event_sequence'] = events[2]['sequence'] = 4
    events[-1]['sequence'] = 5
    events.insert(2, _hit(3, 4))
    body['frames'].append(_node(4, 1, 3, 2))
    sibling = dict(interval, frame_id=4, entry_sequence=2, exit_sequence=3,
                   hp_before=3, hp_after=1, hp_debit=2)
    body['intervals'].append(sibling)
    return events, body, sibling


def test_disjoint_same_target_direct_windows_can_touch_at_one_sequence_boundary():
    events, _, _ = sibling_prefix()
    assert resolve(events) == {1: None, 2: 5, 3: 2, 4: 5}


def test_same_target_direct_windows_cannot_overlap():
    events, _, sibling = sibling_prefix()
    sibling['entry_sequence'] = 1
    with pytest.raises(ValueError, match='overlapping intervals'):
        resolve(events)


def test_direct_window_cannot_be_nested_under_another_owner_for_the_same_target():
    events, body, _ = sibling_prefix()
    body['frames'][-1]['parent_frame_id'] = 3
    with pytest.raises(ValueError, match='direct interval has a same-target ancestor'):
        resolve(events)


def test_one_terminal_observation_cannot_be_reused_for_two_direct_owners():
    events, body, interval = direct_prefix(terminal=True)
    body['frames'].append(_node(4, 1, 5, 8))
    body['intervals'].append(dict(interval, frame_id=4, exit_sequence=5))
    events[-1]['sequence'] = 6
    events.insert(-1, _hit(5, 4))
    with pytest.raises(ValueError, match='invalid or repeated interval finish'):
        resolve(events)


def test_direct_window_replay_is_exact_and_does_not_create_another_reduction():
    events, _, _ = direct_prefix()
    receipts = {event['sequence']: deepcopy(event) for event in events}
    assert resolve(events, accepted_sequence=events[-1]['sequence'], receipts=receipts) == {}
    events[-1]['proof']['atomic_hp_commit']['intervals'][0]['hp_before'] = 8.0
    with pytest.raises(ValueError, match='accepted raw replay changed'):
        resolve(events, accepted_sequence=events[-1]['sequence'], receipts=receipts)


def test_identical_duplicate_raw_records_resolve_once_but_conflicting_replay_fails():
    events, _, _ = direct_prefix()
    events.insert(2, deepcopy(events[1]))
    assert resolve(events) == {1: None, 2: 5, 3: 5}
    events[2]['amount'] = False
    with pytest.raises(ValueError, match='conflicting replay'):
        resolve(events)


def test_capability_three_full_capacity_mixes_both_interval_shapes_without_mutating_the_wire():
    targets = [_target('0x20000', '501', True, 100, 95, 5)]
    frames = [_node(1, 0, None, 5, 0, '501')]
    events, intervals, expected = [], [], {}
    for index in range(1, MAX_TARGETS):
        uid, pointer, cid = str(501 + index), hex(0x20000 + index * 0x100), f'enemy_direct_{index}'
        witnessed = index % 3 == 0
        terminal = index % 3 != 1
        debit = index + 0.5
        before, after = debit + (0 if terminal else 10), 0 if terminal else 10
        targets.append(_target(pointer, uid, False, before + 1, None, debit + 1))
        earlier = _hit(len(events) + 1, len(frames) + 1, uid, pointer, cid)
        earlier['amount'] = 1
        events.append(earlier)
        expected[earlier['sequence']] = None
        frames.append(_node(len(frames) + 1, 1, earlier['sequence'], 1, index, uid))
        finish = None
        if terminal:
            finish = dict(_finish(len(events) + 1), target=cid, target_instance=uid)
            events.append(finish)
        owner_id = len(frames) + 1
        owner = _hit(len(events) + 1, owner_id, uid, pointer, cid)
        events.append(owner)
        frames.append(_node(owner_id, 1, owner['sequence'], debit, index, uid))
        expected[owner['sequence']] = debit
        children = []
        if witnessed:
            children.append(len(frames) + 1)
            frames.append(_node(children[0], owner_id, None, 0, index, uid))
        intervals.append(dict(version=1 if witnessed else 2, frame_id=owner_id,
                              entry_sequence=earlier['sequence'], exit_sequence=owner['sequence'],
                              finish_sequence=finish['sequence'] if finish else None,
                              target_cid=cid, hp_before=before, hp_after=after, hp_debit=debit,
                              zero_child_frame_ids=children))
    # Extra root-target zero frames exercise the frame cap without relaxing
    # the single-call rule for direct cross-target windows.
    while len(frames) < MAX_FRAMES:
        frames.append(_node(len(frames) + 1, 1, None, 0, 0, '501'))
    outer = _hit(len(events) + 1, 1, '501', '0x20000', 'enemy_outer_target')
    frames[0]['event_sequence'] = outer['sequence']
    expected[outer['sequence']] = 5
    commit = _commit(outer['sequence'] + 1, targets, frames, intervals)
    commit['proof']['atomic_hp_commit']['version'] = 3
    events.extend((outer, commit))
    frozen = deepcopy(events)
    assert (len(targets), len(frames), len(intervals)) == (MAX_TARGETS, MAX_FRAMES, MAX_TARGETS - 1)
    resolutions = resolve(events)
    assert resolutions == expected
    for sequence, hp in expected.items():
        assert event_processing_payload(events[sequence - 1], atomic_hp=resolutions)['amount'] == (
            frozen[sequence - 1]['amount'] if hp is None else hp)
    assert events == frozen
