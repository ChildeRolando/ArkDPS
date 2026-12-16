"""C8 receipts use the hit's accumulator, independently of HP and legacy settlement."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions


ROOT = Path(__file__).resolve().parents[1]


def node(script):
    return json.loads(subprocess.run(
        ['node', '-e', script], cwd=ROOT, capture_output=True, encoding='utf8', check=True, timeout=60,
    ).stdout)


@pytest.fixture(scope='module')
def cases():
    return node("""
const assert=require('node:assert/strict');
const shield=require('./tests/event_probe_atomic_shield_copy_fixture.js');
const nested=require('./tests/event_probe_component_fixture.js');
const cases={};
for(const variant of ['rebase','rebase_chain','rebase_extra','rebase_chain_gap','rebase_heal',
                     'rebase_inherited','rebase_late','rebase_copy_change','rebase_reset',
                     'old_ambiguity','optional_amount_unavailable','lethal_positive','no_assign',
                     'cross_good','cross_change','cross_writer','number','number_missing_return',
                     'during_finish','during_finish_splash','during_finish_bad_signed','during_finish_no_log',
                     'during_finish_no_formula','during_finish_drift','during_finish_missing_point','during_finish_no_copy']){
 const mode=variant.startsWith('cross_')||variant.startsWith('number')?'full':
            variant==='no_assign'?variant:'partial';
 const run=owned=>variant.startsWith('during')?
  nested.run('own_finishes',{owned,hitEvidence:true,terminalFault:variant}):
  shield.run(mode,{owned,hitEvidence:true,variant});
 const held=run(true),direct=run(false);
 assert.equal(JSON.stringify(held.events),JSON.stringify(direct.events),variant);
 assert.equal(held.mark.error,null,variant);
 assert.equal(held.ack.acknowledged,held.events.length,variant);
 cases[variant]=held.events;
}
console.log(JSON.stringify(cases));
""")


def component(events, *, child=False):
    body = next(x['proof']['atomic_hp_commit'] for x in events if x['kind'] == 'atomic_hp_commit')
    assert body['version'] == 8
    owner = next(n for n in body['frames'] if bool(n['parent_frame_id']) is child)
    fact = next(f for f in body['components'] if f['frame_id'] == owner['frame_id'])
    assert fact['version'] == 9 and fact['source_instance_uid'] > 0 and 'closed_target' not in fact
    return fact, owner['event_sequence']


def resolve(events):
    return atomic_settlement_resolutions(events, 8, 8, baseline_sequence=0)


@pytest.mark.parametrize('case,expected_hp,expected_shield', [
    ('rebase', 30, 10), ('rebase_chain', 30, 10), ('rebase_extra', 30, 10), ('rebase_chain_gap', 30, 10),
    ('lethal_positive', 20, 10), ('old_ambiguity', 30, 10), ('optional_amount_unavailable', 30, 10),
    ('number', 0, 40), ('during_finish', 30, 0), ('during_finish_splash', 30, 0),
    ('during_finish_bad_signed', 30, 0), ('during_finish_no_formula', 30, 0), ('during_finish_no_log', 30, 0),
])
def test_hit_total_does_not_require_terminal_formula_writer_count_or_old_output(cases, case, expected_hp, expected_shield):
    events = cases[case]
    fact, index = component(events)
    hit = next(x for x in events if x['sequence'] == index)
    assert not {'settlement_complete', 'killed', 'shield_absorbed'}.intersection(hit)
    assert hit['amount'] == 0 and 'settlement_unknown_reason' not in hit['proof']
    assert fact['hit_accumulator']['apply_return_bits'] == str(expected_shield << 32)
    hp, decisions = resolve(events)
    assert hp[index] == expected_hp
    decision = decisions[index]
    assert decision.shield_total_authority == 'hit_accumulator' and decision.shield_total_known
    assert decision.shield == expected_shield
    if case.startswith('rebase'):
        assert decision.terminal == 'alive'
        commit = next(e for e in events if e['kind'] == 'atomic_hp_commit')['proof']['atomic_hp_commit']
        index_in_flow = fact['terminal']['transfer_index']
        assert commit['transfers'][index_in_flow] == [fact['frame_id'], 'hp', 70, 40, None]
        # Shield completeness still has no dependency on the terminal.
        without = deepcopy(events)
        component(without)[0]['terminal'] = None
        partial = resolve(without)[1][index]
        assert partial.terminal is None and partial.shield_total_known and partial.shield == expected_shield
    if case in ('during_finish_no_formula', 'optional_amount_unavailable'):
        assert decision.nominal is None


@pytest.mark.parametrize('case,lower_bound', [
    ('rebase_inherited', 10), ('rebase_copy_change', 10), ('rebase_reset', 10), ('rebase_late', 10),
    ('rebase_heal', 10), ('no_assign', None), ('number_missing_return', None),
    ('during_finish_missing_point', None), ('during_finish_drift', None), ('during_finish_no_copy', None),
])
def test_missing_or_contradictory_endpoints_never_supply_zero_or_erase_a_layer(cases, case, lower_bound):
    events = cases[case]
    fact, index = component(events)
    hp, decisions = resolve(events)
    assert fact['hit_accumulator'] is None and hp[index] is not None
    decision = decisions[index]
    assert decision.shield == lower_bound
    assert not decision.shield_total_known and decision.shield_total_authority is None


@pytest.mark.parametrize('case,expected_hp', [('cross_good', 0), ('cross_change', None), ('cross_writer', 0)])
def test_child_shield_is_independent_of_hp_interval(cases, case, expected_hp):
    events = cases[case]
    fact, index = component(events, child=True)
    hp, decisions = resolve(events)
    assert hp[index] == expected_hp
    assert decisions[index].shield == 40 and decisions[index].shield_total_known
    # Removing only the accumulator cannot manufacture or invalidate an HP endpoint.
    partial = deepcopy(events)
    component(partial, child=True)[0]['hit_accumulator'] = None
    hp_partial, components = resolve(partial)
    assert hp_partial == hp and components[index].shield == 40 and not components[index].shield_total_known


@pytest.mark.parametrize('field,value', [
    ('apply_entry_bits', '1'), ('unit_entry_bits', '00'), ('unit_return_bits', None),
    ('apply_return_bits', 0), ('apply_return_bits', '-1'), ('unit_input', False),
    ('unit_output', 30.01), ('blocks', []), ('blocks', None),
    ('assign_entry_bits', '1'), ('entry_bits', '1'), ('assign_return_bits', '1'),
    ('absorbed_bits', '0'), ('return_bits', str(11 << 32)),
])
def test_consumer_checks_every_endpoint_and_assignment(cases, field, value):
    events = deepcopy(cases['rebase'])
    receipt = component(events)[0]['hit_accumulator']
    (receipt if field in receipt else receipt['blocks'][0])[field] = value
    with pytest.raises(ValueError):
        resolve(events)


def test_multilayer_accumulator_requires_ordered_continuity_on_both_sides(cases):
    # Exercise the pure component function on held scalars. Two valid layers
    # consume 3 + 7 in order, even if the layer array is in reverse order.
    result = node("""
const vm=require('node:vm');
const h=require('./tests/event_probe_atomic_ledger_fixture.js')
 .harness({main:true,hitEvidence:true,shieldExecute:true});
const exercise=()=>{
 const bits=x=>BigInt(x)<<32n;
 const block=(start,n)=>({open:bits(start),assignOpen:bits(start),assignClose:bits(start),
                           absorbed:bits(n),close:bits(start+n)});
 const rows=[block(0,3),block(3,7)],end={};
 const ref={units:1,unitAttempts:1,applyOpen:0n,unitOpen:0n,unitClose:bits(10),applyClose:bits(10),
            unitInput:40,unitOutput:30,executions:2,assignments:2,rows};
 const hit={proof:{method:'Entity.ApplyModifier'}};
 for(const field of ['amount','settlement_complete','shield_absorbed','killed'])
  Object.defineProperty(hit,field,{get(){throw Error('legacy field accessed: '+field)}});
 const frame={scope:{atomicHpReturn:end,hitReference:ref},atomicHpEvent:hit,atomicHpDebit:30,
              atomicShieldDebit:10,componentCapture:{identity_verified:true},damageType:2};
 const layers=[{version:2,entry_order:3,incoming:37,absorbed:7},{version:2,entry_order:1,incoming:40,absorbed:3}];
 const close=()=>hitAccumulatorReceipt(frame,layers,end);
 const good=close();
 rows[1].assignOpen=0n;
 const broken=close();
 rows[1].assignOpen=bits(3);
 rows.reverse();
 return {good,broken,swapped:close()};
};
console.log(JSON.stringify(vm.runInContext('('+exercise+')()',h.f.context)));
""")
    assert result['broken'] is None and result['swapped'] is None
    assert result['good']['blocks'][1]['entry_bits'] == str(3 << 32)
    events = deepcopy(cases['rebase'])
    fact, index = component(events)
    fact['hit_accumulator'] = result['good']
    original = fact['shield_layers'][0]
    first = dict(original, before=3, assignment_input=3, absorbed=3)
    second = dict(original, before=7, assignment_input=7, absorbed=7, layer_id='0xabcdef',
                  buff_uid=701, incoming=37, entry_order=3, exit_order=4)
    fact['shield_layers'] = [second, first]
    assert resolve(events)[1][index].shield_total_known
    fact['hit_accumulator']['blocks'].reverse()
    with pytest.raises(ValueError):
        resolve(events)
