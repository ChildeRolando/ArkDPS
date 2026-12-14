"""Cap4 components have independent ownership, arithmetic and unknown states."""
from copy import deepcopy

import pytest

from atomic_components import ComponentResolution
from atomic_hp import MAX_FRAMES, atomic_hp_resolutions, atomic_settlement_resolutions
from event_probe import event_processing_payload
from test_atomic_hp_interval_protocol import _commit, _finish, _hit, _node, _target


def layer(*, before=100, absorbed=10, incoming=40, entry=1, exit=2):
    return dict(version=1, layer_id='0xabc', buff_uid=99, buff_key='shield_test',
                entry_order=entry, exit_order=exit, before=before, after=before-absorbed,
                absorbed=absorbed, incoming=incoming)


def component_prefix(*, finished=False):
    sequence = 2 if finished else 1
    hit = _hit(sequence, 1)
    hit['source_instance_uid'] = 1001
    target = _target('0x10000', '501', True, 30 if finished else 100, 0 if finished else 70, 30)
    receipt = _commit(sequence + 1, [target], [_node(1, 0, sequence, 30, 0)], [])
    fact = dict(version=1, frame_id=1, entry_sequence=0, exit_sequence=sequence,
                target_cid=hit['target'], source_instance_uid=1001,
                nominal=dict(method='shield_incoming', amount=40, cancel_reason=0),
                mitigation=dict(before=80, after=40), shield_layers=[layer()],
                terminal=dict(state='finished' if finished else 'alive', finish_sequence=1 if finished else None))
    body = receipt['proof']['atomic_hp_commit']
    body.update(version=4, components=[fact], component_omitted=0)
    return [*([_finish(1)] if finished else []), hit, receipt], body, fact


def resolve(events, **options):
    return atomic_settlement_resolutions(events, 8, 4, **options)


def test_component_subset_is_independent_and_the_numeric_compatibility_api_remains_unchanged():
    events, _, _ = component_prefix()
    frozen = deepcopy(events)
    hp, facts = resolve(events)
    assert hp == atomic_hp_resolutions(events, 8, 4) == {1: 30}
    assert facts == {1: ComponentResolution(40, 10, (80, 40), 'alive', False)}
    payload = event_processing_payload(events[0], atomic_hp=hp)
    assert payload['amount'] == 30 and payload['settlement_complete'] is False
    assert payload['shield_absorbed'] is None and payload.get('nominal_amount') is None
    assert events == frozen


def test_wire_component_decisions_are_stripped_from_processing_but_the_raw_replay_survives():
    events, _, _ = component_prefix()
    events[0]['damage_components'] = dict(terminal='alive', nominal=9999)
    hp, _ = resolve(events)
    assert 'damage_components' not in event_processing_payload(events[0], atomic_hp=hp)
    assert events[0]['damage_components'] == dict(terminal='alive', nominal=9999)


@pytest.mark.parametrize(('key', 'value'), [
    ('version', True), ('version', 2), ('frame_id', True), ('frame_id', 9),
    ('entry_sequence', False), ('entry_sequence', -1), ('entry_sequence', 1),
    ('exit_sequence', True), ('exit_sequence', 0), ('exit_sequence', 2),
    ('target_cid', 'enemy_other'), ('source_instance_uid', False), ('source_instance_uid', 0),
    ('source_instance_uid', 1002), ('nominal', {'method': 'modifier_return', 'amount': 40, 'cancel_reason': 0}),
    ('nominal', {'method': 'shield_incoming', 'amount': 0, 'cancel_reason': 0}),
    ('mitigation', {'before': 39, 'after': 40}), ('mitigation', {'before': 80, 'after': 41}),
    ('shield_layers', {}), ('shield_layers', ()),
    ('terminal', {'state': 'finished', 'finish_sequence': 1}),
    ('terminal', {'state': 'alive', 'finish_sequence': 1}), ('extra', 0),
])
def test_component_schema_is_strict_before_any_hp_can_be_used(key, value):
    events, _, fact = component_prefix()
    fact[key] = value
    with pytest.raises(ValueError, match='atomic HP:'):
        resolve(events)


@pytest.mark.parametrize(('key', 'value'), [
    ('version', True), ('layer_id', '0x0'), ('layer_id', 'abc'), ('buff_uid', False), ('buff_uid', 0),
    ('buff_key', ''), ('buff_key', 'x'*201), ('entry_order', 0), ('entry_order', True),
    ('exit_order', 1), ('before', float('nan')), ('after', float('inf')), ('after', 101),
    ('absorbed', 0), ('absorbed', False), ('absorbed', 10.02), ('incoming', 9), ('extra', 0),
])
def test_layer_receipts_reject_identity_order_and_arithmetic_errors(key, value):
    events, _, fact = component_prefix()
    fact['shield_layers'][0][key] = value
    with pytest.raises(ValueError, match='atomic HP:'):
        resolve(events)


def test_an_empty_layer_list_does_not_certify_zero_or_support_incoming_nominal():
    events, _, fact = component_prefix()
    fact['shield_layers'] = []
    with pytest.raises(ValueError, match='nominal incoming'):
        resolve(events)
    fact['nominal']['method'] = 'formula_matched_return'
    _, facts = resolve(events)
    assert facts[1].shield is None and facts[1].shield_total_known is False


def test_formula_nominal_requires_its_independent_pair_and_full_shield_can_have_real_incoming():
    events, body, fact = component_prefix()
    fact['nominal']['method'] = 'formula_matched_return'
    fact['shield_layers'] = None
    assert resolve(events)[1][1].nominal == 40
    fact['mitigation'] = None
    with pytest.raises(ValueError, match='independent formula'):
        resolve(events)
    fact['nominal']['method'] = 'shield_incoming'
    fact['shield_layers'] = [layer(absorbed=40)]
    body['frames'][0]['hp_loss'] = 0
    target = body['targets'][0]
    target.update(hp_after=100, total_hp_debit=0, attributed_hp_debit=0, event_bound_hp_debit=0)
    assert resolve(events)[1][1] == ComponentResolution(40, 40, None, 'alive', False)


def test_nominal_can_survive_unknown_hp_topology_while_terminal_cannot():
    events, body, fact = component_prefix()
    body['complete'] = body['targets'][0]['verified'] = False
    body['frames'][0]['hp_loss'] = None
    fact['terminal'] = None
    hp, facts = resolve(events)
    assert hp == {1: None} and facts[1].nominal == 40
    fact['terminal'] = dict(state='alive', finish_sequence=None)
    with pytest.raises(ValueError, match='terminal'):
        resolve(events)


def test_nominal_contradiction_rejects_the_whole_batch_even_for_numeric_hp_api():
    events, _, fact = component_prefix()
    fact['shield_layers'][0]['incoming'] = fact['nominal']['amount'] = fact['mitigation']['after'] = 35
    frozen = deepcopy(events)
    with pytest.raises(ValueError, match='contradicts known effective'):
        atomic_hp_resolutions(events, 8, 4)
    assert events == frozen


def test_a_larger_legacy_shield_is_preserved_and_constrains_nominal():
    events, _, fact = component_prefix()
    events[0]['shield_absorbed'] = 15
    with pytest.raises(ValueError, match='contradicts known effective'):
        resolve(events)
    fact['nominal']['amount'] = fact['mitigation']['after'] = fact['shield_layers'][0]['incoming'] = 50
    assert resolve(events)[1][1].shield == 15


@pytest.mark.parametrize('complete,hp_same,old_shield,expected', [
    (False, True, 10, False), (True, False, 10, False), (True, True, None, False),
    (True, True, 5, False), (True, True, 10, True), (True, True, 15, True),
])
def test_positive_overkill_requires_unchanged_hp_and_a_compatible_original_complete_shield(
        complete, hp_same, old_shield, expected):
    events, _, fact = component_prefix(finished=True)
    hit = events[1]
    hit.update(settlement_complete=complete, amount=30 if hp_same else 0, shield_absorbed=old_shield)
    fact['nominal']['amount'] = fact['mitigation']['after'] = fact['shield_layers'][0]['incoming'] = 50
    hp, facts = resolve(events)
    assert hp == {2: 30}
    assert facts[2].shield_total_known is expected and facts[2].terminal == 'finished'


def test_root_terminal_cannot_borrow_a_same_target_positive_child():
    events, body, fact = component_prefix()
    child = deepcopy(events[0])
    child['proof']['atomic_hp_pending']['frame_id'] = 2
    body['frames'][0].update(event_sequence=2, hp_loss=10)
    body['frames'].append(_node(2, 1, 1, 20, 0))
    events[0]['sequence'] = fact['exit_sequence'] = 2
    events[-1]['sequence'] = 3
    events.insert(0, child)
    with pytest.raises(ValueError, match='positive same-target descendant'):
        resolve(events)
    fact['terminal'] = None
    assert resolve(events)[1][2].nominal == 40


def test_zero_hp_root_cannot_borrow_a_finish_to_certify_lethal_overkill():
    events, body, fact = component_prefix(finished=True)
    body['frames'][0]['hp_loss'] = 0
    body['targets'][0].update(hp_before=0, total_hp_debit=0, attributed_hp_debit=0, event_bound_hp_debit=0)
    with pytest.raises(ValueError, match='component finish'):
        resolve(events)
    fact['terminal'] = None
    assert resolve(events)[1][2].nominal == 40


@pytest.mark.parametrize('activity', ['heal', 'rebase'])
def test_root_closing_hp_after_heal_or_maxhp_rebase_cannot_certify_zero_overkill(activity):
    events, body, fact = component_prefix()
    # These aggregate HP totals conserve, but a hit from 100 to 0 followed
    # by healing/rebase to 100 says nothing about that hit's lethal excess.
    body['targets'][0].update(hp_before=100, hp_after=100, total_hp_debit=100,
        attributed_hp_debit=100, event_bound_hp_debit=100,
        total_hp_heal=100 if activity == 'heal' else 0,
        total_maxhp_rebase=100 if activity == 'rebase' else 0)
    body['frames'][0]['hp_loss'] = 100
    fact.update(nominal=dict(method='formula_matched_return', amount=150, cancel_reason=0),
                mitigation=dict(before=200, after=150), shield_layers=None)
    with pytest.raises(ValueError, match='terminal.*heal or rebase'):
        resolve(events)
    fact['terminal'] = None
    hp, components = resolve(events)
    assert hp == {1: 100}
    assert components[1] == ComponentResolution(150, None, (200, 150), None, False)


@pytest.mark.parametrize('activity', ['heal', 'rebase'])
def test_an_isolated_own_interval_keeps_terminal_evidence_when_another_target_later_heals(activity):
    from test_atomic_hp_direct_interval_protocol import direct_prefix
    events, body, interval = direct_prefix()
    body['targets'][0].update(hp_after=195, total_hp_heal=100 if activity == 'heal' else 0,
                             total_maxhp_rebase=100 if activity == 'rebase' else 0)
    events[1]['source_instance_uid'] = 1001
    fact = dict(version=1, frame_id=3, entry_sequence=interval['entry_sequence'],
                exit_sequence=interval['exit_sequence'], target_cid='enemy_cross_target',
                source_instance_uid=1001, nominal=dict(method='formula_matched_return', amount=10, cancel_reason=0),
                mitigation=dict(before=20, after=10), shield_layers=None,
                terminal=dict(state='alive', finish_sequence=None))
    body.update(version=4, components=[fact], component_omitted=0)
    hp, components = resolve(events)
    assert hp == {1: None, 2: 5, 3: 5}
    assert components == {2: ComponentResolution(10, None, (20, 10), 'alive', False)}


@pytest.mark.parametrize('change', ['duplicate', 'overlap', 'disconnect', 'identity'])
def test_layer_continuity_is_checked_across_the_entire_root(change):
    events, body, fact = component_prefix()
    child = deepcopy(events[0])
    child['proof']['atomic_hp_pending']['frame_id'] = 2
    body['frames'][0].update(event_sequence=2, hp_loss=25)
    body['frames'].append(_node(2, 1, 1, 5, 0))
    events[0]['sequence'] = fact['exit_sequence'] = 2
    events[-1]['sequence'] = 3
    events.insert(0, child)
    fact['terminal'] = None
    second = deepcopy(fact)
    second.update(frame_id=2, exit_sequence=1)
    fact['shield_layers'] = [layer(before=90, entry=3, exit=4)]
    second['shield_layers'] = [layer()]
    body['components'].append(second)
    assert resolve(events)[1][1].shield == 10
    if change == 'duplicate':
        fact['shield_layers'] = deepcopy(second['shield_layers'])
    elif change == 'overlap':
        fact['shield_layers'][0]['entry_order'] = 1
    elif change == 'disconnect':
        fact['shield_layers'][0].update(before=89, after=79)
    else:
        fact['shield_layers'][0]['buff_uid'] = 100
    with pytest.raises(ValueError, match='shield layer'):
        resolve(events)


def test_omitted_components_preserve_hp_and_do_not_create_certificates():
    events, body, _ = component_prefix()
    body.update(components=[], component_omitted=1)
    assert resolve(events) == ({1: 30}, {})
    body['component_omitted'] = 2
    with pytest.raises(ValueError, match='component bound'):
        resolve(events)


def test_accepted_raw_replay_is_checked_and_yields_no_second_component_decision():
    events, _, _ = component_prefix()
    assert resolve(events, accepted_sequence=2, receipts={e['sequence']: e for e in events}) == ({}, {})
    changed = deepcopy(events)
    changed[0]['nominal_amount'] = 999
    with pytest.raises(ValueError, match='accepted raw replay changed'):
        resolve(changed, accepted_sequence=2, receipts={e['sequence']: e for e in events})


def test_full_frame_capacity_and_utf8_component_budget_do_not_reduce_hp_capacity():
    target = _target('0x10000', '501', True, MAX_FRAMES, 0, MAX_FRAMES)
    frames, events, facts = [], [], []
    for index in range(1, MAX_FRAMES + 1):
        number = MAX_FRAMES if index == 1 else index - 1
        hit = _hit(number, index)
        hit['source_instance_uid'] = 1001
        events.append(hit)
        frames.append(_node(index, 0 if index == 1 else 1, number, 1, 0))
        facts.append(dict(version=1, frame_id=index, entry_sequence=0, exit_sequence=number,
                          target_cid=hit['target'], source_instance_uid=1001,
                          nominal=None, mitigation=None, shield_layers=None, terminal=None))
    events.sort(key=lambda hit: hit['sequence'])
    control = _commit(MAX_FRAMES + 1, [target], frames, [])
    body = control['proof']['atomic_hp_commit']
    body.update(version=4, components=facts, component_omitted=0)
    events.append(control)
    hp, components = resolve(events)
    assert len(hp) == len(components) == MAX_FRAMES and sum(hp.values()) == MAX_FRAMES
    # The ASCII form is below 2 MiB. The same bounded CID length in UTF-8
    # exceeds that budget; the producer must omit component facts, not HP.
    for fact in facts:
        fact['target_cid'] = '敌' * 100
    for hit in events[:-1]:
        hit['target'] = '敌' * 100
    with pytest.raises(ValueError, match='component byte budget'):
        resolve(events)
    body.update(components=facts[:1000], component_omitted=MAX_FRAMES - 1000)
    hp, components = resolve(events)
    assert len(hp) == MAX_FRAMES and len(components) == 1000
