"""Frozen dev.24 gaps stay unknown after the producer is repaired.

These are original single-root scalars, not synthetic native callbacks. Full
battle skill-window replay is separate; the consumer checks isolate one hit.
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


FIXTURE = Path(__file__).parent/'fixtures/atomic/dev24-tw8-components.json'


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def case(number):
    data = json.loads(FIXTURE.read_text(encoding='utf-8'))
    return next(value for value in data['cases'] if value['hit_sequence'] == number)


def preflight(number):
    data = case(number); events = data['events']; before = wire(events)
    hp, components = atomic_settlement_resolutions(events, 8, 4, baseline_sequence=data['baseline_sequence'])
    assert wire(events) == before
    hit = next(event for event in events if event['sequence'] == number)
    return data, hit, hp, components


def test_frozen_component_fixture_provenance_and_raw_root_hashes():
    data = json.loads(FIXTURE.read_text(encoding='utf-8'))
    assert data['source_head'] == '3bfd62615a1df68ff502edc2784047e72ccf8bfc'
    assert data['source_window_sha256'] == 'ee4cee744d683b0f9ecbdaf224e22c6716dbe88e692b1b523ad34e36f2af4dc2'
    for value in data['cases']:
        assert sha256(wire(value['events']).encode()).hexdigest() == value['events_sha256']
        assert value['origin']['line'] in (1869, 1876, 1892, 701)
        assert len(value['origin']['jsonl_line_sha256']) == 64
        assert value['origin']['complete_prefix_sha256'] in (
            '4873ac1c9439e4c9d403ca7a9a4043c98914e895bc991a48db256c729f2e943e',
            'a79d726e470f5fdd64a090f41b3e63e1393df1c8f4417ce380afd47f4fe52040')
        assert sum(event['kind'] == 'atomic_hp_commit' for event in value['events']) == 1


@pytest.mark.parametrize('number,shield', [(3215, 210.77203369140625), (3233, 421.5440673828125)])
def test_original_pure_shield_amount_survives_without_retroactive_new_proof(number, shield):
    data, hit, hp, components = preflight(number)
    assert hp == {number: 0} and components == {}
    assert hit['source_character_uid'] == 2147484063
    assert hit['target_uid'] == '1275'
    assert hit['shield_absorbed'] == shield
    assert hit['settlement_complete'] is False
    body = data['events'][-1]['proof']['atomic_hp_commit']
    assert body['components'] == [] and body['component_omitted'] == 0
    assert body['targets'][0]['verified'] is True
    payload = event_processing_payload(hit, atomic_hp=hp)
    assert payload['amount'] == 0 and payload['shield_absorbed'] == shield
    assert payload.get('nominal_amount') is None
    assert payload['settlement_complete'] is False


def test_original_mixed_receipt_keeps_exact_owned_v2_shield_nominal_and_hp():
    data, hit, hp, components = preflight(3249)
    assert hp == {3249: 106.91180092771538}
    decision = components[3249]
    assert decision.nominal == 1264.2279630370904
    assert decision.shield == 1157.316162109375
    assert decision.mitigation == (1806.039987564087, 1264.2279630370904)
    assert decision.terminal is None and decision.shield_total_known is False
    body = data['events'][-1]['proof']['atomic_hp_commit']
    fact = body['components'][0]; layer = fact['shield_layers'][0]
    assert fact['frame_id'] == body['root_frame_id'] == 1398
    assert fact['source_instance_uid'] == hit['source_instance_uid'] == 1076
    assert layer['version'] == 2
    assert (layer['source_mode'], layer['debit_mode']) == ('dynamic', 'absorbed')
    assert layer['before'] == layer['assignment_input'] == layer['absorbed'] == 1157.316162109375
    assert layer['after'] == 0 and layer['incoming'] == decision.nominal


def test_original_post_finish_max_hp_change_does_not_retroactively_certify_hp():
    data, hit, hp, components = preflight(4596)
    assert hp == {4596: None}
    decision = components[4596]
    assert decision.nominal == 3755.400043606758
    assert decision.mitigation == (4755.400043606758, 3755.400043606758)
    assert decision.shield is decision.terminal is None
    assert decision.shield_total_known is False
    body = data['events'][-1]['proof']['atomic_hp_commit']
    assert body['targets'][0]['verified'] is False
    assert body['frames'][0]['hp_loss'] == 1446.4021544521675
    assert data['shadow'][0]['ledger']['hp_discontinuity_cause'] == 'post_finish_max_hp_setter'
    assert hit['proof']['nested_settlement_detail']['reason'] == 'missing_parent_checkpoint'
    payload = event_processing_payload(hit, atomic_hp=hp)
    assert payload['amount'] == 0 and payload['settlement_complete'] is False
    assert atomic_hp_provenance(hit, hp) is False


@pytest.mark.parametrize('number,hp_expected,shield_expected,nominal_expected', [
    (3215, 0, 210.77203369140625, None),
    (3233, 0, 421.5440673828125, None),
    (3249, 106.91180092771538, 1157.316162109375, 1264.2279630370904),
    (4596, 0, 0, 3755.400043606758),
])
def test_normal_event_consumer_preserves_old_shield_and_unknown_axes(
        number, hp_expected, shield_expected, nominal_expected):
    data, hit, hp, components = preflight(number)
    before = deepcopy(data['events'])
    stats = Statistics('dev24-frozen-components', 0, event_coverage=True)
    stats.partial_damage_enabled = stats.settlement_enabled = stats.settlement_sides_known = True
    stats.damage_settlement_version = 8; stats.atomic_hp_settlement_version = 4
    stats.register_source(hit['source'], hit['source'])
    stats.snapshot(0, {hit['source']: dict(damage=0, healing=0)})
    stream = EventStream(stats, session=stats.session, baseline_frame=0, baseline_sequence=number-1)
    stats.advance(hit['game_time'])
    payload = event_processing_payload(hit, atomic_hp=hp)
    stream.accept(None, (), False, False, False, atomic_hp_provenance(hit, hp), components.get(number),
                  session=stats.session, settlement_identity=('local', hit['source'], hit['source_character_uid']),
                  replay_record=hit, **payload)
    # This control record follows the original hit and cannot add a second hit.
    commit = data['events'][-1]
    stream.accept(session=stats.session, replay_record=commit,
                  **event_processing_payload(commit, atomic_hp=hp))
    lane = stats._settlement_row(hit['source'])
    assert lane['known_hp_damage'] == hp_expected
    assert lane['known_shield_damage'] == shield_expected
    assert lane['observed_damage'] == nominal_expected
    assert lane['observed_hits'] == lane['unverified_hits'] == 1
    assert lane['complete'] is False
    assert lane['observed_overkill_damage'] is None
    assert lane['hp_evidence']['canonical_hits'] == int(number != 4596)
    assert lane['hp_evidence']['unverified_hits'] == int(number == 4596)
    assert data['events'] == before
