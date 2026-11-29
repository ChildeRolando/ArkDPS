"""Interleaved same-hit segments must preserve 20 + 1 + 1 once, with real endpoints."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import os

import pytest

from acceptance.verify_live_events import pc_mechanism_evidence
from test_nested_elemental_chain_integration import (
    test_multi_stage_certificates_keep_amounts_owners_and_replay_once as _solo,
    test_solo_and_multiplayer_use_same_certificates_without_same_name_leak as _players)

ROOT=Path(__file__).resolve().parents[1]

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
    report=json.loads(run.stdout)['native_pc']['valid'][0]
    assert report['owned_result']['late_live_reads']==0
    assert len(report['owned_result']['complete'])==12 and all(report['owned_result']['complete'])
    events=[e for e in report['batch']['events'] if e['kind']=='damage_settlement']
    assert [e['amount']for e in events]==[1,1,20] and all(e['settlement_complete']is True for e in events)
    assert pc_mechanism_evidence(events)['nested']['passed']is True

@pytest.mark.parametrize('missing_at',['entry','checkpoint'])
def test_missing_owned_parent_native_delta_stays_a_structural_failure(missing_at):
    run=subprocess.run(['node','tests/event_probe_interleaved_parent_fixture.js'],cwd=ROOT,
        env=dict(os.environ,ARKDPS_INTERLEAVED_OWNED='1',ARKDPS_INTERLEAVED_MISSING_PARENT_REAL=missing_at),
        capture_output=True,text=True,encoding='utf8',timeout=30)
    assert run.returncode!=0
    assert '"complete":false'in run.stderr and 'missing_plan_field'in run.stderr
