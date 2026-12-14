"""Actual dev.25 pure shield receipts and retained unknown terminal facts.

These original single roots protect wire/amount compatibility. They do not
replace the separately verified full battle skill FSM or invent callbacks.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from atomic_hp import atomic_hp_provenance, atomic_settlement_resolutions
from event_probe import event_processing_payload
from event_stream import EventStream
from stats_core import Statistics


FIXTURE = Path(__file__).parent/'fixtures/atomic/dev25-tw8-components.json'


def wire(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def cases():
    return json.loads(FIXTURE.read_text(encoding='utf-8'))['cases']


def preflight(generation, number):
    case = next(value for value in cases() if (value['generation'],value['hit_sequence']) == (generation,number))
    events = case['events']; before = wire(events)
    hp, components = atomic_settlement_resolutions(events, 8, 4, baseline_sequence=case['baseline_sequence'])
    assert wire(events) == before
    hit = next(event for event in events if event['sequence'] == number)
    return case, hit, hp, components


def test_actual_root_provenance_and_original_event_hashes():
    data = json.loads(FIXTURE.read_text(encoding='utf-8'))
    assert data['source_head'] == 'cf783b36fcd9603f3058c56932bf7f56715de7ed'
    assert data['source_amount_report_sha256'] == '74ef70c7c29c6cdecf44ddeba2199ebcfac8cce6be15ffe074731e7ba8dfba22'
    assert len(data['cases']) == 16
    for case in data['cases']:
        assert sha256(wire(case['events']).encode()).hexdigest() == case['events_sha256']
        assert case['origin']['line'] > 0 and case['origin']['byte_offset'] >= 0
        assert len(case['origin']['jsonl_line_sha256']) == 64
        assert len(case['origin']['complete_prefix_sha256']) == 64
        assert sum(event['kind']=='atomic_hp_commit' for event in case['events']) == 1


@pytest.mark.parametrize('number,layer_count', [(3504,1),(3506,2)])
def test_actual_cancel4_pure_shield_has_its_own_owned_single_or_multiple_layers(number, layer_count):
    case, hit, hp, components = preflight(2, number)
    assert hp == {number: 0}
    decision = components[number]
    assert decision.shield == decision.nominal == 1264.2279630370904
    assert decision.mitigation == (1806.039987564087,1264.2279630370904)
    assert decision.terminal == 'alive' and decision.shield_total_known is True
    assert (hit['source'],hit['source_character_uid'],hit['source_instance_uid']) == ('char_4152_morphs',2147484063,887)
    assert hit['target_uid'] == '1112'
    assert next(entry for entry in case['observed_roster'] if entry['unique_id']==hit['source_character_uid'])['cid'] == hit['source']
    capture = case['shadow'][0]['component_capture']
    assert capture['cancel'] == 4 and capture['details_status'] == 'eligible'
    assert capture['identity_verified'] is True and capture['shield_pending'] == 0
    body = case['events'][-1]['proof']['atomic_hp_commit']
    fact, = body['components']; layers = fact['shield_layers']
    assert len(layers) == layer_count and sum(layer['absorbed'] for layer in layers) == decision.shield
    assert fact['source_instance_uid'] == hit['source_instance_uid']
    assert fact['frame_id'] == body['root_frame_id'] == body['frames'][0]['frame_id']
    assert body['frames'][0]['event_sequence'] == number
    assert body['targets'][0]['target_uid'] == hit['target_uid']
    assert len({layer['layer_id'] for layer in layers}) == layer_count
    assert len({layer['buff_uid'] for layer in layers}) == layer_count
    assert all(layer['version']==2 and layer['source_mode']=='dynamic' and layer['debit_mode']=='absorbed'
               and 0<layer['absorbed']<=layer['before'] and layer['absorbed']<=layer['incoming']
               and layer['absorbed']<=layer['assignment_input'] for layer in layers)
    if layer_count == 2:
        assert layers[1]['incoming'] == layers[0]['incoming']-layers[0]['absorbed']
        assert layers[0]['buff_uid'] == 2630 and layers[1]['buff_uid'] == 2631


MISSING_TERMINALS = [(value['generation'],value['hit_sequence']) for value in cases()
                     if value['purpose'] != 'pure_cancel4_single_layer'
                     and value['purpose'] != 'pure_cancel4_multiple_layers']


@pytest.mark.parametrize('generation,number', MISSING_TERMINALS)
def test_all_fourteen_original_missing_terminals_remain_missing(generation, number):
    case, hit, hp, components = preflight(generation, number)
    assert len(MISSING_TERMINALS) == 14
    decision = components[number]
    assert decision.terminal is None
    body = case['events'][-1]['proof']['atomic_hp_commit']
    frame_id = hit['proof']['atomic_hp_pending']['frame_id']
    fact = next(value for value in body['components'] if value['frame_id']==frame_id)
    assert fact['terminal'] is None
    if case['purpose']=='mixed_missing_terminal':
        assert hp[number] > 0 and decision.shield > 0
        assert decision.shield_total_known is False
        assert hit['settlement_complete'] is False
        assert decision.shield == sum(layer['absorbed'] for layer in fact['shield_layers'])


def test_actual_complete_legacy_hp_survives_an_independently_unverified_canonical_root():
    case, hit, hp, components = preflight(2,4616)
    assert hp == {4616: None} and atomic_hp_provenance(hit,hp) is False
    assert hit['amount'] == 1021.5070366165601 and hit['settlement_complete'] is True
    decision = components[4616]
    assert decision.nominal == 4067.400046467781
    assert decision.mitigation == (5067.400046467781,4067.400046467781)
    assert decision.terminal is None
    body = case['events'][-1]['proof']['atomic_hp_commit']
    assert body['root_frame_id'] == 2131 and body['targets'][0]['verified'] is False
    payload = event_processing_payload(hit,atomic_hp=hp)
    assert payload['amount'] == hit['amount'] and payload['settlement_complete'] is True


@pytest.mark.parametrize('number,hp_expected,shield_expected,complete', [
    (3504,0,1264.2279630370904,True),
    (3506,0,1264.2279630370904,True),
    (3513,106.91180092771538,1157.316162109375,False),
    (4616,1021.5070366165601,0,True),
])
def test_normal_consumer_admits_one_original_hit_without_upgrading_whole_quality(
        number,hp_expected,shield_expected,complete):
    case, hit, hp, components = preflight(2,number)
    raw = deepcopy(case['events'])
    stats = Statistics('dev25-frozen-components',0,event_coverage=True)
    stats.partial_damage_enabled = stats.settlement_enabled = stats.settlement_sides_known = True
    stats.damage_settlement_version = 8; stats.atomic_hp_settlement_version = 4
    stats.register_source(hit['source'],hit['source'])
    stats.snapshot(0,{hit['source']:dict(damage=0,healing=0)})
    stream = EventStream(stats,session=stats.session,baseline_frame=0,baseline_sequence=number-1)
    stats.advance(hit['game_time'])
    stream.accept(None,(),False,False,False,atomic_hp_provenance(hit,hp),components[number],
        session=stats.session,settlement_identity=('local',hit['source'],hit['source_character_uid']),
        replay_record=hit,**event_processing_payload(hit,atomic_hp=hp))
    commit = case['events'][-1]
    stream.accept(session=stats.session,replay_record=commit,**event_processing_payload(commit,atomic_hp=hp))
    stream.watermark(session=stats.session,sequence=commit['sequence'],frame=commit['frame'],game_time=commit['game_time'])
    lane = stats._settlement_row(hit['source'])
    assert lane['known_hp_damage'] == hp_expected and lane['known_shield_damage'] == shield_expected
    assert lane['observed_damage'] == components[number].nominal
    assert lane['observed_hits'] == 1 and lane['unverified_hits'] == int(not complete)
    assert lane['complete'] is complete
    if number==3513:
        assert lane['observed_overkill_damage'] is None
    if number==4616:
        assert lane['hp_evidence']['canonical_hits'] == 0
        assert lane['hp_evidence']['legacy_complete_hits'] == 1
        assert lane['observed_overkill_damage'] == components[number].nominal-hp_expected
    else:
        assert lane['hp_evidence']['canonical_hits'] == 1
    assert case['events'] == raw


@pytest.mark.parametrize('fault', ['actor_instance','layer_absorption_budget','layer_count_budget'])
def test_real_root_rejects_changed_owned_identity_or_excess_layer_budget_before_reduction(fault):
    case, _, _, _ = preflight(2,3506)
    altered = deepcopy(case['events'])
    fact = altered[-1]['proof']['atomic_hp_commit']['components'][0]
    if fault=='actor_instance':
        fact['source_instance_uid'] += 1
    elif fault=='layer_absorption_budget':
        fact['shield_layers'][0]['absorbed'] = fact['shield_layers'][0]['before']+1
    else:
        fact['shield_layers'] = [deepcopy(fact['shield_layers'][0]) for _ in range(8193)]
    before = wire(altered)
    with pytest.raises(ValueError,match='atomic HP'):
        atomic_settlement_resolutions(altered,8,4,baseline_sequence=case['baseline_sequence'])
    assert wire(altered) == before
