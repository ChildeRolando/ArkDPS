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


@pytest.mark.parametrize('case,hp,shield,nominal,overkill', [
    ('base', 40, 0, 40, 0), ('actor', 40, 0, 40, 0), ('adjusted', 49.5, 0, 49.5, 0),
    ('lethal', 8, 0, 40, 32), ('stationary', 40, 0, 40, 0),
    ('mixed', 29, 11, 40, 0), ('shielded', 0, 40, 40, 0), ('amplified', 6, 28, 58, 24),
])
def test_resource_proof_survives_history_and_final_ack(bursts, case, hp, shield, nominal, overkill, tmp_path):
    sample = bursts[case]
    loss, facts = resolve(sample)
    assert loss == hp and facts.shield == shield and facts.shield_total_known
    assert facts.nominal == nominal and facts.mitigation == (80, nominal)
    assert facts.terminal == ('finished' if overkill else 'alive')
    hit, = [event for event in sample['events'] if event['kind'] == 'damage_settlement']
    assert hit['source'] == (ROOT_CID if case == 'actor' else None)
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
    assert comparison['final_ack'] and not comparison['assigned_minus_original']
    lane = comparison['assigned_by_owner'][ROOT_CID]
    assert lane['hp'] == hp and lane['observed_shield'] == shield and lane['overkill'] == overkill
    assert lane['nominal'] == nominal
    assert bool(comparison['owner_minus_direct_source']) == (case != 'actor')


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
        fact['source_mode'] = 'instance'
    elif fault == 'formula_owner':
        match['source_instance_uid'] = 10
    elif fault == 'old_version':
        fact['version'] = 7
        del fact['source_mode']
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
