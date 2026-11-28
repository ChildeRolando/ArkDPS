"""Independent v3 consumer contract; does not pretend to replay live callbacks."""
from copy import deepcopy
import pytest
from acceptance.verify_live_events import pc_mechanism_evidence


def event(sequence, before, after, actor):
    source = 'char_' + actor
    uid = {'grand': 101, 'child': 102, 'root': 103}[actor]
    amount = before - after
    return dict(kind='damage_settlement', sequence=sequence, frame=30, game_time=1,
        source=source, source_character_uid=uid, target='enemy_owned', target_uid='501',
        target_instance='0x418000', damage_type=2, shield_absorbed=0,
        settlement_complete=True, amount=amount, nominal_amount=amount, real_delta=-amount,
        hp_before=before, hp_after=after, cancel_reason=0, target_type=0, killed=False,
        proof=dict(method='Entity.ApplyModifier', settlement_wire_version=2,
            native_modifier_observation=dict(version=1, method='Entity.ApplyModifier', amount=amount),
            target_callback_checkpoint=dict(version=1, method='Unit.OnTakeDamage', returned=True,
                source=source, source_character_uid=uid, target_uid='501', hp_before=before,
                frame=30, game_time=1)),
        native_autochess_scope=dict(protocol_version=1, status='available', verified_same_frame=True,
            frame=30, game_time=1, scope_key='owned_scope', phase=6, round=14, collection_mode='local'))


def tree():
    grand, child, root = event(1, 170, 169, 'grand'), event(2, 180, 170, 'child'), event(3, 200, 180, 'root')
    child['proof']['nested_settlement'] = dict(target_uid='501', parent_real_delta=-10,
        parent_hp_before=180, parent_hp_after=170, child_hp_before=170, child_hp_after=169, child_real_delta=-1)
    def step(e, owner):
        return dict(source=e['source'], source_character_uid=e['source_character_uid'],
            settlement_sequence=e['sequence'], parent_settlement_sequence=owner,
            hp_before=e['hp_before'], hp_after=e['hp_after'], real_delta=e['real_delta'])
    root['proof']['nested_elemental_chain'] = dict(version=3, ordering='parent_before_children',
        target_uid='501', parent_real_delta=-20, parent_hp_before=200, parent_hp_after=180,
        children=[step(child, None), step(grand, 2)])
    return [grand, child, root]


def test_hp_topology_can_invert_commit_order_without_duplicate_damage():
    events = tree()
    result = pc_mechanism_evidence(events)['nested']
    assert result['passed'] is True
    assert sum(e['amount'] for e in events) == 31
    assert {w['parent_sequence'] for w in result['positive_witnesses']} == {2, 3}
    assert [s['settlement_sequence'] for s in events[-1]['proof']['nested_elemental_chain']['children']] == [2, 1]


@pytest.mark.parametrize('fault', ['missing_record', 'duplicate_record', 'duplicate_ref', 'self_parent',
    'wrong_parent', 'disconnected', 'missing_child_proof', 'wrong_child_proof', 'uid', 'target',
    'clock', 'scope', 'shield', 'healing', 'cancel', 'hp', 'reorder', 'extra_field', 'bool_ref',
    'flat_v3', 'v2_inverted', 'missing_return', 'callback_hp', 'parent_delta', 'wrong_type'])
def test_tree_requires_every_real_edge_and_interval(fault):
    events = tree()
    grand, child, root = events
    chain = root['proof']['nested_elemental_chain']
    if fault == 'missing_record': events.remove(grand)
    elif fault == 'duplicate_record': events.append(deepcopy(grand))
    elif fault == 'duplicate_ref': chain['children'].append(deepcopy(chain['children'][0]))
    elif fault == 'self_parent': chain['children'][1]['parent_settlement_sequence'] = 1
    elif fault == 'wrong_parent': chain['children'][1]['parent_settlement_sequence'] = 99
    elif fault == 'disconnected': chain['children'][0]['parent_settlement_sequence'] = 1
    elif fault == 'missing_child_proof': child['proof'].pop('nested_settlement')
    elif fault == 'wrong_child_proof': child['proof']['nested_settlement']['child_hp_after'] = 168
    elif fault == 'uid': grand['source_character_uid'] = 999
    elif fault == 'target': grand['target_uid'] = '502'
    elif fault == 'clock': grand['frame'] += 1
    elif fault == 'scope': grand['native_autochess_scope']['round'] += 1
    elif fault == 'shield': grand['shield_absorbed'] = 1
    elif fault == 'healing': grand['damage_type'] = 4
    elif fault == 'cancel': grand['cancel_reason'] = 1
    elif fault == 'hp': chain['children'][1]['hp_before'] = 171
    elif fault == 'reorder': chain['children'].reverse()
    elif fault == 'extra_field': chain['children'][0]['verified'] = True
    elif fault == 'bool_ref': chain['children'][1]['settlement_sequence'] = True
    elif fault == 'flat_v3': chain['children'][1]['parent_settlement_sequence'] = None
    elif fault == 'v2_inverted':
        chain['version'] = 2
        for s in chain['children']: s.pop('parent_settlement_sequence')
    elif fault == 'missing_return': child['proof']['target_callback_checkpoint']['returned'] = False
    elif fault == 'callback_hp': child['proof']['target_callback_checkpoint']['hp_before'] = 181
    elif fault == 'parent_delta': chain['parent_real_delta'] = -21
    elif fault == 'wrong_type': child['damage_type'] = True
    assert pc_mechanism_evidence(events)['nested']['passed'] is False


@pytest.mark.parametrize('descendants,accepted', [(16, True), (17, False)])
def test_total_descendant_budget_counts_atomic_receipts(descendants, accepted):
    leaves = [event(i + 1, 170 - i, 169 - i, 'grand') for i in range(descendants - 1)]
    child = event(descendants, 180, 170, 'child')
    root = event(descendants + 1, 200, 180, 'root')
    def node(e, parent=None, tree_node=False):
        result = dict(source=e['source'], source_character_uid=e['source_character_uid'],
            settlement_sequence=e['sequence'], hp_before=e['hp_before'], hp_after=e['hp_after'],
            real_delta=e['real_delta'])
        if tree_node:
            result['parent_settlement_sequence'] = parent
        return result
    def proof(e, version, children):
        return dict(version=version, ordering='parent_before_children', target_uid='501',
            parent_real_delta=e['real_delta'], parent_hp_before=e['hp_before'],
            parent_hp_after=e['hp_after'], children=children)
    child['proof']['nested_elemental_chain'] = proof(child, 2, [node(e) for e in leaves])
    root['proof']['nested_elemental_chain'] = proof(root, 3, [node(child, tree_node=True),
        *[node(e, child['sequence'], True) for e in leaves]])
    result = pc_mechanism_evidence([*leaves, child, root])['nested']
    assert result['passed'] is accepted
    if accepted:
        assert sum(e['amount'] for e in [*leaves, child, root]) == 30 + len(leaves)
