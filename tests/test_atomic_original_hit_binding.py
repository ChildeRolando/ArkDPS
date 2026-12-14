"""A selected legacy output recipient cannot own the canonical Apply frame."""
from copy import deepcopy
import json
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions
from atomic_hp import atomic_hp_provenance
from event_probe import event_processing_payload
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_component_integration import root_lane
from test_atomic_hp_interval_integration import ROOT, ROOT_CID, INTERVAL_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary, quality
from test_multiplayer_native_context import consume, context, member, player


@pytest.fixture(scope='module')
def output_hits():
    script = """
const {run:component}=require('./tests/event_probe_component_fixture.js');
const {run:shield}=require('./tests/event_probe_atomic_shield_copy_fixture.js');
const result={};
for(const platform of ['native_pc','mumu','owned']){
 const options={platform:platform==='mumu'?'mumu':'native_pc',owned:platform==='owned'};
 result[platform+':ordinary']=component('formula_gap',{...options,terminalFault:'single_output'});
 for(const mode of ['partial','full'])result[platform+':'+mode]=shield(mode,{...options,variant:'single_output'});
}
process.stdout.write(JSON.stringify(result));
"""
    output = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True,
                            text=True, encoding='utf-8', check=True, timeout=60)
    return json.loads(output.stdout)


@pytest.fixture(scope='module')
def binding_faults():
    script = """
const {run}=require('./tests/event_probe_original_hit_binding_fixture.js');
const result={};
for(const platform of ['native_pc','mumu','owned']){
 const options={platform:platform==='mumu'?'mumu':'native_pc',owned:platform==='owned'};
 for(const fault of ['none','legacy_slot_null','legacy_slot_replaced','missing_owner','bad_owner',
  'wrong_thread','wrong_modifier','wrong_target','wrong_instance','unknown_actor','wrong_scope',
  'wrong_frame','missing_leave','wrong_class','wrong_uid','output_lease_attempt','child_lease_attempt',
  'duplicate','canonical_missing','output_lease_then_close','child_lease_then_close'])result[platform+':'+fault]=run(fault,options);
 result[platform+':v7']=run('none',{...options,main:false});
}
process.stdout.write(JSON.stringify(result));
"""
    output = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True,
                            text=True, encoding='utf-8', check=True, timeout=60)
    return json.loads(output.stdout)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('case,hp,shield', [('ordinary', 30, None), ('partial', 30, 10), ('full', 0, 40)])
def test_the_original_output_record_gets_the_exact_held_apply_frame(output_hits, platform, case, hp, shield):
    report = output_hits[f'{platform}:{case}']
    amounts, components = atomic_settlement_resolutions(report['events'], 8, 4)
    original, = (event for event in report['events'] if event['kind'] == 'damage_settlement'
                 and event['source'] == ROOT_CID)
    assert original['proof']['method'] == 'Entity.OnAfterOutputDamage'
    assert original['proof']['atomic_hp_pending']['frame_id'] == 1
    assert amounts[original['sequence']] == hp
    assert components[original['sequence']].terminal == 'alive'
    assert components[original['sequence']].nominal == 40
    assert components[original['sequence']].shield == shield
    # The raw mixed record remains its original unknown HP placeholder.
    assert original['amount'] == (30 if case == 'ordinary' else 0)
    assert report['mark']['unbound_hp_frames'] == report['mark']['atomic_hp_pending_frames'] == 0
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('case,hp,shield', [('ordinary', 30, 0), ('partial', 30, 10), ('full', 0, 40)])
def test_the_original_output_hit_reaches_one_business_hit_and_ack(output_hits, platform, case, hp, shield):
    report = output_hits[f'{platform}:{case}']
    _, observer, capture, records = ordinary(report, 'mumu' if platform == 'mumu' else 'native_pc')
    frozen = deepcopy(records)
    result = capture.sample()
    lane = root_lane(result)
    assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == shield
    assert lane['observed_damage'] == 40 and lane['observed_hits'] == 1
    if case == 'ordinary':
        assert lane['observed_skill_damage_effective'] == 30
        assert result['rows'][INTERVAL_CID]['settled_damage']['known_hp_damage'] == 5
    observer.records = deepcopy(records)
    assert root_lane(capture.sample()) == lane
    assert records == frozen and observer.acknowledged == report['mark']['sequence']


@pytest.mark.parametrize('case,hp,shield', [('ordinary', 30, 0), ('partial', 30, 10), ('full', 0, 40)])
def test_output_owner_binding_survives_full_history_and_raw_replay(output_hits, tmp_path, case, hp, shield):
    result = terminal_history_roundtrip(output_hits[f'native_pc:{case}'], tmp_path)
    lane = root_lane(result)
    assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == shield
    assert lane['observed_hits'] == 1 and lane['observed_damage'] == 40


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('fault', ['legacy_slot_null', 'legacy_slot_replaced'])
def test_main_uses_one_canonical_event_even_if_the_legacy_slot_changes(binding_faults, platform, fault):
    baseline = binding_faults[f'{platform}:none']
    report = binding_faults[f'{platform}:{fault}']
    assert report['events'] == baseline['events']
    assert report['batch']['hp_context'] == baseline['batch']['hp_context']
    assert report['mark']['unbound_hp_frames'] == 0
    assert report['owner_return_cleared'] is True
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['parent_complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('fault', ['missing_owner', 'bad_owner', 'wrong_thread', 'wrong_modifier',
    'wrong_target', 'wrong_instance', 'unknown_actor', 'wrong_scope', 'wrong_frame', 'missing_leave',
    'wrong_class', 'wrong_uid'])
def test_unverified_proxy_preserves_raw_hit_and_reports_real_unbound_hp(binding_faults, platform, fault):
    report = binding_faults[f'{platform}:{fault}']
    original, = (event for event in report['events'] if event.get('kind') == 'damage_settlement'
                 and event.get('source') == ROOT_CID)
    assert original['proof']['method'] == 'Entity.OnAfterOutputDamage' and original['amount'] == 30
    assert 'atomic_hp_pending' not in original['proof']
    amounts, facts = atomic_settlement_resolutions(report['events'], 8, 4)
    assert original['sequence'] not in amounts and original['sequence'] not in facts
    assert report['mark']['unbound_hp_frames'] == 1
    assert report['mark']['enemy_damage_unknown'] is True
    assert report['owner_return_cleared'] is True
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['parent_complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('fault,source,hp', [('output_lease_attempt', ROOT_CID, 30),
                                           ('child_lease_attempt', INTERVAL_CID, 5)])
def test_an_open_owner_or_parent_checkpoint_does_not_supply_its_own_return_lease(
        binding_faults, platform, fault, source, hp):
    report = binding_faults[f'{platform}:{fault}']
    original, = (event for event in report['retained'] if event.get('kind') == 'damage_settlement'
                 and event.get('source') == source)
    assert original['amount'] == hp and 'atomic_hp_pending' not in original['proof']
    assert report['mark']['enemy_damage_unknown'] is True
    assert report['open'] is True and report['mark']['active'] > 0
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['parent_complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
def test_duplicate_is_fatal_before_allocating_a_second_original_hit(binding_faults, platform):
    report = binding_faults[f'{platform}:duplicate']
    original, = (event for event in report['retained'] if event.get('kind') == 'damage_settlement'
                 and event.get('source') == ROOT_CID)
    assert original['proof']['atomic_hp_pending']['frame_id'] == 1
    assert report['mark']['error'] == 'atomic HP frame emitted multiple original hits'
    assert report['mark']['sequence'] == 3 and report['events'] == []
    assert report['owner_return_cleared'] is True


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('fault,source,hp', [('output_lease_then_close', ROOT_CID, 30),
                                           ('child_lease_then_close', INTERVAL_CID, 5)])
def test_rejected_lease_then_normal_close_never_republishes_or_upgrades_the_original(
        binding_faults, platform, fault, source, hp):
    report = binding_faults[f'{platform}:{fault}']
    original, = (event for event in report['events'] if event.get('kind') == 'damage_settlement'
                 and event.get('source') == source)
    assert original['amount'] == hp and 'atomic_hp_pending' not in original['proof']
    assert report['mark']['enemy_damage_unknown'] is True
    assert report['mark']['unbound_hp_frames'] == 1
    _, observer, capture, records = ordinary(report, 'mumu' if platform == 'mumu' else 'native_pc')
    frozen = deepcopy(records)
    result = capture.sample()
    assert result['rows'][source]['settled_damage']['known_hp_damage'] == hp
    assert result['rows'][source]['settled_damage']['observed_hits'] == 1
    assert records == frozen and observer.acknowledged == report['mark']['sequence']
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['parent_complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
def test_missing_canonical_reference_cannot_borrow_the_valid_legacy_slot(binding_faults, platform):
    report = binding_faults[f'{platform}:canonical_missing']
    assert report['mark']['unbound_hp_frames'] == 1
    assert report['mark']['enemy_damage_unknown'] is True
    with pytest.raises(ValueError, match='pending|original'):
        atomic_settlement_resolutions(report['events'], 8, 4)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
def test_default_v7_keeps_the_output_event_and_nonmain_shadow_shape(binding_faults, platform):
    report = binding_faults[f'{platform}:v7']
    assert report['mark']['partial_damage_version'] == 7
    assert 'atomic_hp_settlement_version' not in report['mark']
    assert all(event['kind'] != 'atomic_hp_commit' and 'atomic_hp_pending' not in event['proof']
               for event in report['events'])
    original, = (event for event in report['events'] if event.get('kind') == 'damage_settlement'
                 and event.get('source') == ROOT_CID)
    assert original['proof']['method'] == 'Entity.OnAfterOutputDamage' and original['amount'] == 30
    assert all('component_capture' not in note for note in report['batch']['hp_context'])


@pytest.mark.parametrize('mode', ['local', 'all'])
@pytest.mark.parametrize('owner', [1, 3])
@pytest.mark.parametrize('case,hp,shield', [('ordinary', 30, 0), ('partial', 30, 10), ('full', 0, 40)])
def test_output_binding_preserves_player_uid_and_original_skill_order(output_hits, mode, owner, case, hp, shield):
    report = output_hits[f'native_pc:{case}']
    events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    for event in events:
        event['native_autochess_scope']['collection_mode'] = mode
    members = [member(owner, uid=301, cid=ROOT_CID), member(3, uid=101, cid=INTERVAL_CID),
               member(3 if owner == 1 else 1, uid=999, cid=ROOT_CID)]
    native = lambda when: dict(context(when, root=identity['scope_key'], phase=identity['phase'],
        native_round=identity['round'], members=members), collection_mode=mode)
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), quality=quality(report))
    result = consume(meter, 1, events, native=native(1), quality=quality(report))
    actors = {(index, row['actor_uid']): row['ledger'] for index in (1, 2, 3, 4)
              for row in player(result, index)['actor_ledgers']}
    if mode == 'all' or owner == 3:
        lane = actors[owner, 301]
        assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == shield
        assert lane['observed_hits'] == 1 and lane['observed_damage'] == 40
        if case == 'ordinary':
            assert lane['observed_skill_damage_effective'] == 30
    else:
        assert not any(lane['observed_hits'] for key, lane in actors.items() if key[1] == 301)
    assert all(lane['observed_hits'] == 0 for key, lane in actors.items() if key[1] == 999)
    assert consume(meter, 1, events, native=native(1), quality=quality(report)) == result


@pytest.mark.parametrize('case,hp', [('ordinary', 35), ('partial', 30), ('full', 0)])
def test_shared_world_consumes_the_same_original_without_player_meters(output_hits, case, hp):
    report = output_hits[f'native_pc:{case}']
    _, _, capture, _ = ordinary(report, 'native_pc')
    adapter = capture.adapter; stats = adapter.statistics
    stats.advance(1)
    identity = report['events'][0]['native_autochess_scope']
    adapter._events_only = True
    adapter._world_context = context(1, root=identity['scope_key'], phase=identity['phase'],
        native_round=identity['round'], members=[member(3, uid=301, cid=ROOT_CID), member(3, uid=101, cid=INTERVAL_CID)])
    adapter._world_previous_context = None
    adapter._world_actor_lookup = adapter._world_previous_actor_lookup = None
    adapter._world_identity = (identity['scope_key'], identity['phase'], identity['round'])
    amounts, components = atomic_settlement_resolutions(report['events'], 8, 4)
    for event in report['events']:
        adapter.accept_event(atomic_hp_provenance(event, amounts), components.get(event['sequence']),
            session=stats.session, replay_record=event, **event_processing_payload(event, atomic_hp=amounts))
    assert not stats.settled and not stats.settled_boss
    assert sum(row['amount'] for row in stats.result()['enemy_damage']['by_uid'].values()) == hp
