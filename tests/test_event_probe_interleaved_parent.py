"""Interleaved same-hit segments must preserve 20 + 1 + 1 once, with real endpoints."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import os

import pytest

from acceptance.verify_live_events import pc_mechanism_evidence
from multiplayer_battle import MultiplayerBattleStatistics
from test_multiplayer_native_context import consume, context, member, player, stamp
from test_nested_elemental_chain_integration import (
    quality_of,
    test_multi_stage_certificates_keep_amounts_owners_and_replay_once as _solo,
    test_solo_and_multiplayer_use_same_certificates_without_same_name_leak as _players)

ROOT=Path(__file__).resolve().parents[1]
MLYNAR = 'char_4064_mlynar'

@pytest.fixture(scope='module')
def producer():
    result=subprocess.run(['node','tests/event_probe_interleaved_parent_fixture.js'],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf8',timeout=30,check=True)
    return json.loads(result.stdout)

@pytest.mark.parametrize('platform',['native_pc','android'])
def test_each_parent_and_child_debit_is_counted_once_with_observed_outer_endpoints(producer,platform):
    report=producer[platform]['valid'][0]
    events=[e for e in report['batch']['events'] if e['kind']=='damage_settlement']
    assert [e['amount'] for e in events]==[1,1,20]
    assert sum(e['amount'] for e in events)==22
    assert all(e['settlement_complete'] is True for e in events)
    parent=events[-1]
    assert (parent['hp_before'],parent['hp_after'],parent['real_delta'])==(200,178,-20)
    chain=parent['proof']['nested_elemental_chain']
    assert chain['version']==2 and chain['ordering']=='interleaved_parent'
    assert [(s['hp_before'],s['hp_after'],s['real_delta_before'],s['real_delta_after'])
            for s in chain['parent_intervals']]==[(200,190,0,-10),(189,179,-10,-20),(178,178,-20,-20)]
    assert pc_mechanism_evidence(report['batch']['events'])['nested']['passed'] is True
    assert pc_mechanism_evidence(producer[platform]['control']['batch']['events'])['nested']['passed'] is True

@pytest.mark.parametrize('platform',['native_pc','android'])
def test_real_callback_contradictions_never_upgrade_the_parent(producer,platform):
    for name,report in producer[platform]['invalid'].items():
        records=[e for e in report['batch']['events'] if e['kind']=='damage_settlement']
        parent=records[-1]
        assert parent['amount']==0 and parent['settlement_complete'] is False,name
        assert 'nested_elemental_chain' not in parent['proof'],name


def consume_round(report, platform, mode, members, *, phase=4, native_round=13):
    meter = MultiplayerBattleStatistics()
    metadata = dict(platform=platform, stage_id='Activities/ACT3AUTOCHESS/level_act3autochess_m04')
    opening = dict(context(0, phase=phase, native_round=native_round, members=members), collection_mode=mode)
    consume(meter, 0, native=opening, battle_metadata=metadata)
    when = report['mark']['game_time']
    records = deepcopy(report['batch']['events'])
    for event in records:
        event['native_autochess_scope'] = stamp(
            when=event['game_time'], phase=phase, native_round=native_round, collection_mode=mode, frame=event['frame'])
    observed = dict(context(when, phase=phase, native_round=native_round, members=members), collection_mode=mode,
                    frame=report['mark']['frame'])
    quality = quality_of(report, platform)
    result = consume(meter, when, records, native=observed, quality=quality, battle_metadata=metadata)
    assert result['unknown_attribution'] == []
    assert consume(meter, when, records, native=observed, quality=quality, battle_metadata=metadata) == result
    return result


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_interleaved_terminal_parent_damage_enters_boss_ledger_once(producer, platform):
    report = producer[platform]['terminal_parent']
    events = [event for event in report['batch']['events'] if event['kind'] == 'damage_settlement']
    child, parent = events
    assert all(event['native_autochess_scope']['phase'] == 6 and event['native_autochess_scope']['round'] == 15
               for event in events)
    assert all(event['settlement_complete'] is True for event in events)
    assert [(e['damage_type'], e['amount'], e['killed']) for e in events] == [(3, 100, False), (1, 672, True)]
    assert (parent['hp_before'], parent['hp_after'], parent['real_delta']) == (772, 0, -672)
    chain = parent['proof']['nested_elemental_chain']
    assert chain['ordering'] == 'interleaved_parent'
    assert [(s['hp_before'], s['hp_after'], s['real_delta_before'], s['real_delta_after'])
            for s in chain['parent_intervals']] == [(772, 600, 0, -172), (500, 0, -172, -672)]
    assert chain['children'][0]['settlement_sequence'] == child['sequence']
    assert pc_mechanism_evidence(events)['nested']['passed'] is True

    result = consume_round(report, platform, 'local', [member(3, uid=301, cid=MLYNAR)], phase=6, native_round=15)
    own = player(result, 3)
    actor, = own['actor_ledgers']
    boss = own['statistics']['rows'][actor['owner_id']]['boss_damage']
    assert boss['complete'] is True
    assert (boss['observed_hits'], boss['unverified_hits'], boss['effective_damage']) == (2, 0, 772)
    assert boss['effective_damage_by_type'] == {'physical': 672, 'true': 100}
    assert boss['overkill_damage_by_type'] == {'physical': pytest.approx(parent['nominal_amount'] - 672)}


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_interleaved_terminal_parent_rejects_unmatched_final_native_delta(producer, platform):
    report = producer[platform]['terminal_parent_mismatch']
    events = [event for event in report['batch']['events'] if event['kind'] == 'damage_settlement']
    child, parent = events
    assert (child['amount'], child['settlement_complete']) == (100, True)
    assert (parent['amount'], parent['settlement_complete']) == (0, False)
    assert 'nested_elemental_chain' not in parent['proof']


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_interleaved_terminal_auditor_rejects_false_parent_kill_flag(producer, platform):
    records = deepcopy(producer[platform]['terminal_parent']['batch']['events'])
    parent = next(event for event in records if event['proof'].get('nested_elemental_chain'))
    parent['killed'] = False
    assert pc_mechanism_evidence(records)['nested']['passed'] is False


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('mode', ['local', 'all'])
@pytest.mark.parametrize('case,physical', [('between_children', 10), ('between_and_after_children', 20)])
def test_physical_debit_after_initial_true_child_reaches_round_ledger_once(producer, platform, mode, case, physical):
    report = producer[platform]['kazimierz'][case]
    records = report['batch']['events']
    settlements = [event for event in records if event['kind'] == 'damage_settlement']
    assert all(event['source'] == MLYNAR and event['settlement_complete'] is True for event in settlements)
    assert [(event['damage_type'], event['amount'], event['nominal_amount']) for event in settlements] == [
        (3, 1, 1), (3, 1, 1), (1, physical, physical),
    ]
    parent = settlements[-1]
    assert (parent['hp_before'], parent['hp_after'], parent['real_delta']) == (200, 198 - physical, -physical)
    chain = parent['proof']['nested_elemental_chain']
    assert chain['ordering'] == 'interleaved_parent'
    assert [(step['hp_before'], step['hp_after'], step['real_delta_before'], step['real_delta_after'])
            for step in chain['parent_intervals']] == [
        (200, 200, 0, 0), (199, 189, 0, -10), (188, 198 - physical, -10, -physical),
    ]
    assert pc_mechanism_evidence(records)['nested']['passed'] is True

    members = [member(3, uid=301, cid=MLYNAR), member(1, uid=901, cid=MLYNAR)]
    result = consume_round(report, platform, mode, members)
    own = player(result, 3)
    actor, = own['actor_ledgers']
    lane = actor['ledger']
    assert actor['cid'] == MLYNAR and lane['complete'] is True
    assert (lane['observed_hits'], lane['unverified_hits'], lane['observed_damage']) == (3, 0, physical + 2)
    assert lane['effective_damage_by_type'] == {'physical': physical, 'true': 2}
    row = own['statistics']['rows'][actor['owner_id']]
    assert row['partial_damage']['effective_damage_by_type'] == lane['effective_damage_by_type']
    assert all(peer['ledger']['observed_hits'] == 0 for peer in player(result, 1)['actor_ledgers'])


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('damage_type,native_type,actor', [
    ('physical', 1, 'char_4116_blkkgt'), ('arts', 2, 'char_4098_vvana'),
])
def test_parent_and_true_children_on_ordinary_enemy_keep_their_own_actors(
        producer, platform, damage_type, native_type, actor):
    report = producer[platform]['distinct_actors'][damage_type]
    child = 'char_1040_blaze2'
    events = [event for event in report['batch']['events'] if event['kind'] == 'damage_settlement']
    assert [(event['source'], event['damage_type'], event['amount'], event['settlement_complete'])
            for event in events] == [(child, 3, 1, True), (child, 3, 1, True), (actor, native_type, 20, True)]
    assert pc_mechanism_evidence(events)['nested']['passed'] is True
    members = [member(3, uid=301, cid=actor), member(3, uid=101, cid=child)]
    result = consume_round(report, platform, 'local', members)
    lanes = {actor['cid']: actor['ledger'] for actor in player(result, 3)['actor_ledgers']}
    assert len(lanes) == 2
    assert lanes[actor]['effective_damage_by_type'] == {damage_type: 20}
    assert lanes[child]['effective_damage_by_type'] == {'true': 2}
    assert all(lane['complete'] is True and lane['unverified_hits'] == 0 for lane in lanes.values())


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('case', ['wrong_hp', 'wrong_real_delta'])
def test_invalid_physical_debit_preserves_only_independently_verified_true_children(producer, platform, case):
    report = producer[platform]['kazimierz'][case]
    events = [event for event in report['batch']['events'] if event['kind'] == 'damage_settlement']
    assert [(event['damage_type'], event['amount'], event['settlement_complete']) for event in events] == [
        (3, 1, True), (3, 1, True), (1, 0, False),
    ]
    assert 'nested_elemental_chain' not in events[-1]['proof']


@pytest.mark.parametrize('platform',['native_pc','android'])
@pytest.mark.parametrize('fault',['missing','delta','hp','real_start','real_end','amount','uid','clock',
                                'order','duplicate','child_type','child_ref','child_hp','shield','lethal','entry_real','entry_missing'])
def test_independent_consumer_rechecks_every_segment_and_actual_child(producer,platform,fault):
    records=deepcopy(producer[platform]['valid'][0]['batch']['events'])
    parent=next(e for e in records if e.get('proof',{}).get('nested_elemental_chain'))
    chain=parent['proof']['nested_elemental_chain'];segment=chain['parent_intervals'][1]
    child=next(e for e in records if e['sequence']==chain['children'][0]['settlement_sequence'])
    if fault=='missing':chain['parent_intervals'].pop()
    elif fault=='delta':segment['real_delta_after']-=1
    elif fault=='hp':segment['hp_after']-=1
    elif fault=='real_start':chain['parent_intervals'][0]['real_delta_before']=-1
    elif fault=='real_end':chain['parent_intervals'][-1]['real_delta_after']-=1
    elif fault=='amount':parent['amount']+=1
    elif fault=='uid':child['target_uid']='999'
    elif fault=='clock':child['frame']+=1
    elif fault=='order':chain['children'].reverse()
    elif fault=='duplicate':chain['children'][1]=deepcopy(chain['children'][0])
    elif fault=='child_type':child['damage_type']=4
    elif fault=='child_ref':chain['children'][0]['settlement_sequence']=parent['sequence']
    elif fault=='child_hp':child['hp_after']-=1
    elif fault=='shield':parent['shield_absorbed']=1
    elif fault=='entry_real':chain['parent_real_entry']=-1
    elif fault=='entry_missing':chain.pop('parent_real_entry')
    else:parent['killed']=True
    assert pc_mechanism_evidence(records)['nested']['passed'] is False

@pytest.mark.parametrize('platform',['mumu','native_pc'])
def test_same_single_owner_and_multiplayer_ledgers_and_replay_keep_22(producer,platform):
    _solo(producer,platform)
    for mode in ('all','local'):
        _players(producer,'android' if platform=='mumu' else platform,mode)

def test_current_native_field_contract_owns_every_parent_progress_without_late_reads():
    run=subprocess.run(['node','tests/event_probe_interleaved_parent_fixture.js'],cwd=ROOT,
                       env=dict(os.environ,ARKDPS_INTERLEAVED_OWNED='1'),capture_output=True,text=True,encoding='utf8',timeout=30,check=True)
    reports=json.loads(run.stdout)['native_pc']
    report=reports['valid'][0]
    assert report['owned_result']['late_live_reads']==0
    assert len(report['owned_result']['complete'])==12 and all(report['owned_result']['complete'])
    events=[e for e in report['batch']['events'] if e['kind']=='damage_settlement']
    assert [e['amount']for e in events]==[1,1,20] and all(e['settlement_complete']is True for e in events)
    assert pc_mechanism_evidence(events)['nested']['passed']is True
    for report in reports['kazimierz'].values():
        assert report['owned_result'] == {'late_live_reads': 0, 'complete': [True] * 12}
        settlements = [event for event in report['batch']['events'] if event['kind'] == 'damage_settlement']
        assert [event['damage_type'] for event in settlements] == [3, 3, 1]
        assert all(event['settlement_complete'] is True for event in settlements)
        assert pc_mechanism_evidence(settlements)['nested']['passed'] is True
    report = reports['terminal_parent']
    assert report['owned_result'] == {'late_live_reads': 0, 'complete': [True] * 8}
    child, parent = [event for event in report['batch']['events'] if event['kind'] == 'damage_settlement']
    assert (child['amount'], child['killed'], parent['amount'], parent['killed']) == (100, False, 672, True)
    assert pc_mechanism_evidence(report['batch']['events'])['nested']['passed'] is True

@pytest.mark.parametrize('missing_at',['entry','checkpoint'])
def test_missing_owned_parent_native_delta_stays_a_structural_failure(missing_at):
    run=subprocess.run(['node','tests/event_probe_interleaved_parent_fixture.js'],cwd=ROOT,
        env=dict(os.environ,ARKDPS_INTERLEAVED_OWNED='1',ARKDPS_INTERLEAVED_MISSING_PARENT_REAL=missing_at),
        capture_output=True,text=True,encoding='utf8',timeout=30)
    assert run.returncode!=0
    assert '"complete":false'in run.stderr and 'missing_plan_field'in run.stderr
