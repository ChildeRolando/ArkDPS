"""Ledger ownership is fixed by the target and writer, not a roster match."""
from copy import deepcopy
import json
from runpy import run_path

import pytest

from atomic_hp import atomic_settlement_resolutions
from atomic_resources import replay_resources, resource_journal
from test_atomic_accumulator import ROOT, node
from test_atomic_hp_interval_integration import ROOT_CID, terminal_history_roundtrip


_audit = run_path(str(ROOT / 'tools/audit_ledger_coverage.py'))
LedgerAudit = _audit['LedgerAudit']
compare_history = _audit['compare_history']
IDENTITY = _audit['IDENTITY']


@pytest.fixture(scope='module')
def roles():
    return node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
const assert=require('node:assert/strict');
const cases={
  single:{}, output:{output:true}, unrecognised:{type:71}, stationary:{move:0},
  idle:{unit:false,write:false}, friendly:{friendly:true}, broken:{fault:'interpreter'},
  visible:{actor:'named'}, anonymous:{actor:'empty',type:5}, foreign_burst:{type:5},
  shield:{layers:[5,8]}, other_shield:{layers:[5,8],type:-7},
  shield_unit:{layers:[5,8],fault:'unit'}, shield_return:{layers:[5,8],fault:'source'},
  returned:{outer:'same'}, earlier:{outer:'same',early:true}, independent:{outer:'cross'},
  interrupted:{outer:'same',fault:'balance',move:-25}, changed:{outer:'same',fault:'uid',move:-25},
  reversed:{type:4,unit:false,move:7}, conflict:{type:4,unit:false,actor:'empty',move:-25,fault:'source'},
};
for(const actor of ['named','npc','empty','stale']){
  cases['gain_'+actor]={actor,type:4,unit:false,move:-25};
  cases['nested_'+actor]={actor,type:4,unit:false,move:-25,outer:'same'};
}
const samples={};
for(const [key,options] of Object.entries(cases)){
  const sample=run(options),direct=run({...options,owned:false});
  assert.equal(sample.mark.error,null,key);
  assert.equal(direct.mark.error,null,key);
  assert.equal(sample.mark.atomic_hp_pending_frames,0,key);
  assert.equal(sample.batch.transactions_open,0,key);
  assert.equal(sample.replay.late_live_reads,0,key);
  assert.equal(sample.ack.acknowledged,sample.events.length,key);
  assert.equal(JSON.stringify(sample.events),JSON.stringify(direct.events),key);
  samples[key]=sample;
}
console.log(JSON.stringify(samples));
""")


def receipt(sample):
    events = sample['events']
    commit, = [e for e in events if e['kind'] == 'atomic_hp_commit']
    assert commit['amount'] == 0
    hp, parts = atomic_settlement_resolutions(events, 8, 8)
    body = commit['proof']['atomic_hp_commit']
    trace = replay_resources(resource_journal(body))
    audit = LedgerAudit()
    audit.add(dict(sample['batch'], after=0, through=len(events), sequence=len(events)))
    assert audit.total['writes'] == len(trace.writes)
    return hp, parts, body, trace


@pytest.mark.parametrize('key', ['single', 'unrecognised', 'output', 'foreign_burst', 'broken', 'reversed'])
def test_non_player_instance_is_an_owner_without_a_payable_hit(roles, key):
    hp, parts, body, trace = receipt(roles[key])
    loss = 7 if key == 'reversed' else 25
    frame, = body['frames']
    assert not hp and not parts and not body['components']
    assert frame['source'] is frame['source_character_uid'] is frame['event_sequence'] is None
    assert body['observations'][0]['source_status'] == 'instance'
    assert trace.writes == [(1, 0, 'hp', 100, 100 - loss, None)]
    assert trace.debits == {1: loss} and trace.withheld == {0}
    assert roles[key]['batch']['ledger_coverage']['orphan_hp'] == loss
    assert not trace.breaks


def test_origin_role_does_not_change_the_journal_or_grant_credit(roles):
    for key in ('single', 'visible', 'anonymous', 'foreign_burst', 'unrecognised'):
        hp, _, _, trace = receipt(roles[key])
        assert trace.writes == [(1, 0, 'hp', 100, 75, None)]
        assert hp == ({1: 25} if key in ('visible', 'anonymous') else {})
    for key in ('idle', 'friendly'):
        assert roles[key]['events'] == []
    hp, parts, _, trace = receipt(roles['stationary'])
    assert not hp and not parts and trace.unchanged == {0}
    assert trace.writes == [(1, 0, 'hp', 100, 100, None)]


@pytest.mark.parametrize('key', ['shield', 'other_shield', 'shield_unit', 'shield_return'])
def test_shield_evidence_keeps_its_own_source_checks(roles, key):
    hp, parts, body, trace = receipt(roles[key])
    conflict = key in ('shield_unit', 'shield_return')
    assert not hp and not parts and trace.debits == {1: 25}
    item, = body['observations']
    assert item['source_status'] == ('conflict' if conflict else 'instance')
    assert trace.absorption == {1: 13}
    assert trace.complete_shields == (set() if conflict else {1})
    assert (item['hit_accumulator'] is None) == conflict


@pytest.mark.parametrize('key', ['returned', 'earlier', 'independent'])
def test_no_parent_credit_for_a_nested_foreign_debit(roles, key):
    hp, _, body, trace = receipt(roles[key])
    assert trace.debits == {1: 10, 2: 25}
    assert [w[0] for w in trace.writes] == ([1, 2] if key == 'earlier' else [2, 1])
    assert len(body['targets']) == (2 if key == 'independent' else 1)
    assert hp == {1: 10 if key == 'independent' else None}
    assert body['frames'][1]['event_sequence'] is None and not trace.breaks


@pytest.mark.parametrize('actor,status', [('named', 'instance'), ('npc', 'instance'),
                                          ('empty', 'explicit_null'), ('stale', 'conflict')])
def test_each_recovery_belongs_to_its_own_writer(roles, actor, status):
    hp, _, body, trace = receipt(roles['gain_' + actor])
    assert not hp and not trace.debits and trace.recoveries == {1: 25}
    assert body['observations'][0]['source_status'] == status
    hp, _, body, trace = receipt(roles['nested_' + actor])
    assert trace.writes == [(2, 0, 'hp', 100, 125, None), (1, 0, 'hp', 125, 115, None)]
    assert trace.recoveries == {2: 25} and trace.debits == {1: 10}
    assert hp == {body['frames'][0]['event_sequence']: 10} and not trace.breaks
    assert body['frames'][1]['event_sequence'] is None
    assert body['observations'][0]['source_status'] == status
    healing = [e['amount'] for e in roles['nested_' + actor]['events'] if e['kind'] == 'healing']
    assert healing == ([25] if actor == 'named' else [])


def test_missing_and_changed_evidence_cannot_certify_a_sibling(roles):
    hp, _, body, trace = receipt(roles['conflict'])
    assert trace.recoveries == {1: 25} and not hp
    assert body['observations'][0]['source_status'] == 'conflict'
    for key in ('changed', 'interrupted'):
        hp, _, _, trace = receipt(roles[key])
        assert all(amount is None for amount in hp.values())
        assert trace.breaks and trace.withheld


@pytest.mark.parametrize('fault', ['owner', 'remove', 'amount', 'closing', 'order', 'credit'])
def test_recovery_cannot_erase_or_move_a_debit(roles, fault):
    events = deepcopy(roles['nested_npc']['events'])
    body = events[-1]['proof']['atomic_hp_commit']
    writes = body['transfers']
    if fault == 'owner':
        writes[0][0] = body['root_frame_id']
    elif fault == 'remove':
        del writes[0]
    elif fault == 'amount':
        writes[0][3] = 124
    elif fault == 'closing':
        body['frames'][1]['hp_endpoints'][1] = 126
    elif fault == 'order':
        writes.reverse()
    elif fault == 'credit':
        body['frames'][1]['event_sequence'] = body['frames'][0]['event_sequence']
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)


@pytest.mark.parametrize('key', ['single', 'shield', 'returned', 'nested_npc', 'independent'])
def test_observed_only_facts_survive_terminal_ack_and_history(roles, key, tmp_path):
    sample = roles[key]
    terminal_history_roundtrip(sample, tmp_path, capability=8)
    saved = json.loads(next(tmp_path.glob('*.json')).read_bytes())
    watermark = saved['metadata']['event_source_final_watermark']
    host = {k: watermark[k] for k in IDENTITY}
    audit = LedgerAudit()
    end = sample['mark']['sequence']
    audit.add(dict(sample['batch'], after=0, through=end, sequence=end, **host))
    check = compare_history(audit, saved)
    assert check['final_ack'] and not check['assigned_minus_original'] and not check['owner_minus_direct_source']
    assert all(owner == ROOT_CID for owner in check['assigned_by_owner'])
    assert audit.total['hp'] == (10 if key in ('nested_npc', 'independent') else 0)
