"""V6 total schema counterfactuals; real capture proof has separate fixtures."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_component_integration import reports


def upgraded(report):
    events = deepcopy(report['events'])
    body = next(event['proof']['atomic_hp_commit'] for event in events if event['kind']=='atomic_hp_commit')
    body['version'] = 6
    node = next(node for node in body['frames'] if node['frame_id']==body['root_frame_id'])
    fact = next(fact for fact in body['components'] if fact['frame_id']==node['frame_id'])
    layers = fact['shield_layers'] or []
    refs = [dict(layer_id=layer['layer_id'],entry_order=layer['entry_order'],
                 absorbed_bits=str(int(layer['absorbed']*(1<<32)))) for layer in layers]
    total = sum(int(ref['absorbed_bits']) for ref in refs)
    fact['version'] = 3
    fact['shield_total'] = dict(method='modifier_extra_data',entry_bits='0',return_bits=str(total),
        amount=total/(1<<32),block_count=len(layers),layer_bits=refs)
    hit = next(event for event in events if event['sequence']==node['event_sequence'])
    return events,body,fact,hit


@pytest.mark.parametrize('mode,total', [('formula_gap',0),('partial_shield',10),('full_shield',40),
                                      ('multi_shield',30)])
def test_v6_validates_native_exact_total_including_zero_without_mutating_input(reports,mode,total):
    events,_,_,hit = upgraded(reports['native_pc'][mode])
    original = deepcopy(events)
    _,decisions = atomic_settlement_resolutions(events,8,6)
    decision = decisions[hit['sequence']]
    assert decision.shield == total and decision.shield_total_known is True
    assert decision.shield_total_authority == 'modifier_extra_data'
    assert events == original


@pytest.mark.parametrize('old', [None,0,5,99])
def test_native_total_replaces_older_unknown_or_inconsistent_amount_in_either_direction(reports,old):
    events,_,_,hit = upgraded(reports['native_pc']['partial_shield'])
    hit['shield_absorbed'] = old
    hit['settlement_complete'] = False
    raw = deepcopy(events)
    _,decisions = atomic_settlement_resolutions(events,8,6)
    assert decisions[hit['sequence']].shield == 10
    assert decisions[hit['sequence']].shield_total_known
    assert events == raw


@pytest.mark.parametrize('key,value', [
    ('method','sum_of_layers'),('entry_bits','1'),('entry_bits',0),
    ('return_bits','-1'),('return_bits',True),('return_bits',42949672960),
    ('return_bits','042949672960'),('return_bits','9223372036854775808'),
    ('return_bits','42949672961'),('amount',11),('amount',True),
    ('block_count',True),('block_count',-1),('block_count',8193),('block_count',0),
])
def test_bad_native_endpoint_or_closure_fields_fail_preflight(reports,key,value):
    events,_,fact,_ = upgraded(reports['native_pc']['partial_shield'])
    fact['shield_total'][key] = value
    with pytest.raises(ValueError,match='shield total'):
        atomic_settlement_resolutions(events,8,6)


@pytest.mark.parametrize('key,value', [('layer_id','0x999'),('entry_order',999),
    ('absorbed_bits','42949672961'),('absorbed_bits','0'),('absorbed_bits',True)])
def test_exact_absorption_bits_must_reference_the_actual_closed_layer(reports,key,value):
    events,_,fact,_ = upgraded(reports['native_pc']['partial_shield'])
    fact['shield_total']['layer_bits'][0][key] = value
    with pytest.raises(ValueError,match='shield total'):
        atomic_settlement_resolutions(events,8,6)


@pytest.mark.parametrize('mode', ['missing_total','extra_total','missing_bits','extra_bits','repeated_bits',
                                 'fact1_with_total','fact2_with_total','v5_total','v4_total'])
def test_total_shape_and_exact_capability_are_strict(reports,mode):
    events,body,fact,_ = upgraded(reports['native_pc']['partial_shield'])
    cap = 6
    if mode=='missing_total':
        fact.pop('shield_total')
    elif mode=='extra_total':
        fact['shield_total']['trusted'] = True
    elif mode=='missing_bits':
        fact['shield_total']['layer_bits'] = []
    elif mode=='extra_bits':
        fact['shield_total']['layer_bits'][0]['trusted'] = True
    elif mode=='repeated_bits':
        fact['shield_total']['layer_bits'] *= 2
    elif mode=='fact1_with_total':
        fact['version'] = 1
    elif mode=='fact2_with_total':
        fact['version'] = 2
    elif mode in ('v5_total','v4_total'):
        cap = body['version'] = int(mode[1])
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(events,8,cap)


def test_v6_still_reads_an_unchanged_old_component_without_creating_a_total(reports):
    events = deepcopy(reports['native_pc']['partial_shield']['events'])
    body = next(event['proof']['atomic_hp_commit'] for event in events if event['kind']=='atomic_hp_commit')
    body['version'] = 6
    _,decisions = atomic_settlement_resolutions(events,8,6)
    root = body['root_frame_id']
    node = next(node for node in body['frames'] if node['frame_id']==root)
    decision = decisions[node['event_sequence']]
    assert decision.shield == 10 and decision.shield_total_known is False
    assert decision.shield_total_authority is None


def test_native_zero_is_not_the_same_as_an_empty_layer_lower_bound(reports):
    events,_,fact,hit = upgraded(reports['native_pc']['formula_gap'])
    hit['shield_absorbed'] = None
    _,decisions = atomic_settlement_resolutions(events,8,6)
    assert decisions[hit['sequence']].shield == 0
    fact['version'] = 1
    fact.pop('shield_total')
    _,decisions = atomic_settlement_resolutions(events,8,6)
    assert decisions[hit['sequence']].shield is None
    assert not decisions[hit['sequence']].shield_total_known


def test_native_total_cannot_expand_into_an_elemental_damage_frame(reports):
    events,body,_,hit = upgraded(reports['native_pc']['partial_shield'])
    node = next(node for node in body['frames'] if node['frame_id']==body['root_frame_id'])
    node['damage_type'] = hit['damage_type'] = 5
    with pytest.raises(ValueError,match='shield total'):
        atomic_settlement_resolutions(events,8,6)
