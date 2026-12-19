"""Elemental provenance, resource accounting and operator credit are separate."""
from copy import deepcopy
import json
from pathlib import Path
from runpy import run_path

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import ROOT_CID, terminal_history_roundtrip


@pytest.fixture(scope='module')
def bursts():
    return node("""
const assert=require('node:assert/strict');
const {run}=require('./tests/ledger_elemental_fixture');
const configs={base:{}, actor:{actor:true}, adjusted:{incoming:49.5}, lethal:{hp:8},
 stationary:{layers:[null,null]}, mixed:{layers:[null,8,3,null]},
 shielded:{layers:[13,50]}, amplified:{incoming:58,layers:[8,20],hp:6}};
for(const key of ['adjusted','lethal','stationary','mixed','shielded','amplified'])
  configs['actor_'+key]={...configs[key],actor:true};
for(const fault of ['no_bar','other_target','no_formula','no_factory','ambiguous','cached','unit_source',
                    'unit_exit','unit_uid','apply_exit','late_extra','no_unit','early_debit'])
  configs[fault]={fault};
for(const fault of ['skip_assignment','foreign_copy','mutated_extra','mutated_value'])
  configs[fault]={fault,layers:[fault==='skip_assignment'?8:null]};
const cases={};
for(const [key,config] of Object.entries(configs)){
  const owned=run(config), direct=run({...config,owned:false});
  assert.equal(JSON.stringify(owned.events),JSON.stringify(direct.events),key);
  assert.equal(owned.replay.late_live_reads,0,key);
  assert.equal(owned.mark.error,null,key);
  assert.equal(owned.ack.acknowledged,owned.events.length,key);
  cases[key]=owned;
}
console.log(JSON.stringify(cases));
""")


def resolve(sample):
    hp, decisions = atomic_settlement_resolutions(sample['events'], 8, 8)
    index, = hp
    return hp[index], decisions.get(index)


@pytest.mark.parametrize('direct', [True, False])
@pytest.mark.parametrize('case,hp,shield,nominal,overkill', [
    ('base', 40, 0, 40, 0), ('adjusted', 49.5, 0, 49.5, 0),
    ('lethal', 8, 0, 40, 32), ('stationary', 40, 0, 40, 0),
    ('mixed', 29, 11, 40, 0), ('shielded', 0, 40, 40, 0), ('amplified', 6, 28, 58, 24),
])
def test_resource_proof_survives_history_and_final_ack(bursts, case, hp, shield, nominal, overkill, tmp_path, direct):
    sample = bursts[('actor' if case == 'base' else 'actor_'+case) if direct else case]
    loss, facts = resolve(sample)
    assert loss == hp and facts.shield == shield and facts.shield_total_known
    assert facts.nominal == nominal and facts.mitigation == (80, nominal)
    assert facts.terminal == ('finished' if overkill else 'alive')
    hit, = [event for event in sample['events'] if event['kind'] == 'damage_settlement']
    assert hit['source'] == (ROOT_CID if direct else None)
    assert hit['amount'] == 0
    terminal_history_roundtrip(sample, tmp_path, capability=8)
    archived = json.loads(next(tmp_path.glob('*.json')).read_bytes())
    tool = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))
    watermark = archived['metadata']['event_source_final_watermark']
    host = {key: watermark[key] for key in tool['IDENTITY']}
    ledger = tool['LedgerAudit']()
    end = sample['mark']['sequence']
    ledger.add(dict(sample['batch'], after=0, through=end, sequence=end, **host))
    comparison = tool['compare_history'](ledger, archived)
    assert comparison['final_ack'] and not comparison['observed_resources_minus_original']
    assert comparison['observed_resources'] == dict(hits=1, hp=hp, observed_shield=shield)
    if direct:
        assert not comparison['assigned_minus_original'] and not comparison['owner_minus_direct_source']
        assert not comparison['unassigned']['hits']
        lane = comparison['assigned_by_owner'][ROOT_CID]
    else:
        assert not comparison['assigned_by_owner']
        assert comparison['assigned_minus_original']['hits'] == -1
        assert comparison['owner_minus_direct_source'] == {'<unattributed>': comparison['assigned_minus_original']}
        assert comparison['unassigned']['hits'] == 1
        assert comparison['unassigned']['hp'] == hp and comparison['unassigned']['shield'] == shield
        lane = ledger.sources['<unattributed>']
    assert lane['hp'] == hp and lane['observed_shield'] == shield and lane['overkill'] == overkill
    assert lane['nominal'] == nominal
    # A missing point of shield cannot be cancelled by a surplus of HP.
    shift = 1 if hp else -1
    ledger.total['observed_shield'] += shift
    ledger.total['hp'] -= shift
    check = tool['compare_history'](ledger, archived)
    assert check['observed_resources_minus_original'] == {'hp': shift, 'observed_shield': -shift}


@pytest.mark.parametrize('case', ['no_bar', 'other_target'])
def test_resource_proof_does_not_supply_an_actor(bursts, case, tmp_path):
    sample = bursts[case]
    loss, facts = resolve(sample)
    assert loss == 40 and facts.nominal == 40
    stats = terminal_history_roundtrip(sample, tmp_path, capability=8)
    assert stats['rows'][ROOT_CID]['settled_damage']['observed_hits'] == 0
    assert stats['settlement_unassigned']['hp'] == 40


@pytest.mark.parametrize('case', ['no_formula', 'no_factory', 'ambiguous', 'early_debit'])
def test_unmatched_formula_preserves_independent_resources(bursts, case):
    hp, facts = resolve(bursts[case])
    assert hp == 40 and facts.shield == 0 and facts.terminal == 'alive'
    assert facts.nominal is facts.mitigation is None


@pytest.mark.parametrize('case', ['cached', 'unit_source', 'unit_exit', 'unit_uid', 'apply_exit',
                                  'late_extra', 'no_unit', 'skip_assignment', 'foreign_copy',
                                  'mutated_extra', 'mutated_value'])
def test_invalid_identity_or_endpoint_does_not_create_a_component(bursts, case):
    events = bursts[case]['events']
    assert all(not event['proof']['atomic_hp_commit']['components']
               for event in events if event['kind'] == 'atomic_hp_commit')
    hp, parts = atomic_settlement_resolutions(events, 8, 8)
    assert not parts
    if case in ('cached', 'unit_source', 'unit_exit', 'unit_uid', 'apply_exit'):
        assert not hp
        assert bursts[case]['mark']['ledger_coverage']['orphan_hp'] == 40
    else:
        assert list(hp.values()) == [32 if case == 'skip_assignment' else 40]


@pytest.mark.parametrize('fault', ['source', 'mode', 'formula_owner', 'old_version', 'no_order',
                                   'missing_unit', 'wrong_type', 'unmatched_return', 'shield', 'clock'])
def test_tampered_resource_proof_is_rejected(bursts, fault):
    events = deepcopy(bursts['base']['events'])
    hit, = [event for event in events if event['kind'] == 'damage_settlement']
    fact, = events[-1]['proof']['atomic_hp_commit']['components']
    nominal = fact['nominal']
    match = nominal['match']
    if fault == 'source':
        hit['source_instance_uid'] = 10
    elif fault == 'mode':
        fact['source_instance_uid'] = 10
    elif fault == 'formula_owner':
        match['source_instance_uid'] = 10
    elif fault == 'old_version':
        fact['version'] = 7
    elif fault == 'no_order':
        del match['unit_return_at']
    elif fault == 'missing_unit':
        fact['hit_accumulator'] = None
    elif fault == 'wrong_type':
        match['damage_type'] = 1
    elif fault == 'unmatched_return':
        del nominal['match']
        nominal['method'] = 'formula_matched_return'
    elif fault == 'shield':
        fact['hit_accumulator']['unit_return_bits'] = '1'
    elif fault == 'clock':
        hit['frame'] += 1
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(events, 8, 8)


@pytest.fixture(scope='module')
def wrapped():
    return node("""
const assert=require('node:assert/strict');
const {run}=require('./tests/ledger_elemental_fixture');
const reports={};
for(const [key,options] of Object.entries({
  lethal:{hp:13}, alive:{layers:[8,4]}, shield:{layers:[15,50]},
  own_write:{fault:'own_write'}, changed_scope:{fault:'changed_scope'},
  retry:{hp:20,fault:'retry'}, parent_retry:{hp:20,fault:'retry',outer:'same'}
})){
  for(const actor of options.fault ? [false] : [false,true]){
    const config={outer:'other',...options,actor};
    const held=run(config), direct=run({...config,owned:false});
    assert.equal(held.replay.late_live_reads,0);
    assert.equal(JSON.stringify(held.events),JSON.stringify(direct.events));
    assert.equal(held.ack.acknowledged,held.events.length);
    assert.equal(held.mark.error,null);
    reports[actor?'actor_'+key:key]=held;
  }
}
console.log(JSON.stringify(reports));
""")


@pytest.mark.parametrize('direct', [False, True])
@pytest.mark.parametrize('case,loss,shield', [('lethal', 13, 0), ('alive', 28, 12), ('shield', 0, 40)])
def test_secondary_target_wrapper_observes_but_never_spends(wrapped, case, loss, shield, tmp_path, direct):
    report = wrapped['actor_'+case if direct else case]
    events = report['events']
    hp, decisions = atomic_settlement_resolutions(events, 8, 8)
    body = events[-1]['proof']['atomic_hp_commit']
    root, bar, burst = body['frames']
    window, = body['intervals']
    assert bar['event_sequence'] is None and bar['hp_loss'] == 0
    assert window['version'] == 5 and window['frame_id'] == bar['frame_id']
    assert window['closing_frame_id'] == burst['frame_id']
    assert window['exit_sequence'] == burst['event_sequence']
    assert hp == {root['event_sequence']: 3, burst['event_sequence']: loss}
    assert decisions[burst['event_sequence']].shield == shield
    assert decisions[burst['event_sequence']].nominal == 40
    stats = terminal_history_roundtrip(report, tmp_path, capability=8)
    owner = stats['rows'][ROOT_CID]['settled_damage']
    other = stats['settlement_unassigned']
    assert owner['observed_hits'] == int(direct) and other['hits'] == int(not direct)
    assert owner['known_hp_damage'] == (loss if direct else 0)
    assert owner['known_shield_damage'] == (shield if direct else 0)
    assert other['hp'] == (0 if direct else loss) and other['shield'] == (0 if direct else shield)
    assert sum(r['settled_damage']['known_hp_damage'] for r in stats['rows'].values()) + other['hp'] == 3 + loss


@pytest.mark.parametrize('case', ['own_write', 'changed_scope', 'retry', 'parent_retry'])
def test_secondary_target_wrapper_rejects_ambiguous_ownership(wrapped, case):
    batch = wrapped[case]['batch']
    hp, _ = atomic_settlement_resolutions(batch['events'], 8, 8)
    body = batch['events'][-1]['proof']['atomic_hp_commit']
    root, _, burst = body['frames']
    assert not body['intervals'] and hp[burst['event_sequence']] is None
    assert hp[root['event_sequence']] == (None if case == 'parent_retry' else 3)
    if case in ('retry', 'parent_retry'):
        assert batch['ledger_coverage']['retired_writes'] == {'returned': 1}
        row, = [n['retired_write'] for n in batch['hp_context'] if 'retired_write' in n]
        assert row['frame_id'] == (root['frame_id'] if case == 'parent_retry' else None)


@pytest.mark.parametrize('fault', ['root', 'self', 'missing', 'unknown_type', 'changed_type',
                                   'exit', 'entry', 'transfer', 'legacy', 'another_target'])
def test_observation_window_must_close_with_a_real_descendant(wrapped, fault):
    events = deepcopy(wrapped['alive']['events'])
    body = events[-1]['proof']['atomic_hp_commit']
    root, bar, burst = body['frames']
    window, = body['intervals']
    if fault == 'root':
        window['closing_frame_id'] = root['frame_id']
    elif fault == 'self':
        window['closing_frame_id'] = bar['frame_id']
    elif fault == 'missing':
        del window['closing_frame_id']
    elif fault == 'unknown_type':
        bar['damage_type'] = 99
    elif fault == 'changed_type':
        bar['damage_type'] = 1
    elif fault == 'exit':
        window['exit_sequence'] = root['event_sequence']
    elif fault == 'entry':
        window['entry_sequence'] = burst['event_sequence']
    elif fault == 'transfer':
        # Even a stationary setter would turn this wrapper into a writer.
        body['transfers'].insert(1, [bar['frame_id'], 'hp', 72, 72, None])
        root['hp_span'][1] += 1
        bar['hp_span'][1] += 1
    elif fault == 'legacy':
        window['version'] = 4
        del window['closing_frame_id']
    elif fault == 'another_target':
        window['target_cid'] = 'enemy_other'
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(events, 8, 8)
