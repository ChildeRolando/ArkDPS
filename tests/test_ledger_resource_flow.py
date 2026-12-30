"""Independent stock branches through owned capture, JS commit and Python reconciliation."""
from copy import deepcopy
import json
from pathlib import Path
from runpy import run_path

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_accumulator import node


@pytest.fixture(scope='module')
def flows():
    return node("""
const assert = require('node:assert/strict');
const {run} = require('./tests/ledger_resource_flow_fixture');
const configs = {
  amplified:{incoming:52}, reduced:{incoming:13}, amplified_lethal:{incoming:63,hp:9},
  clipped:{incoming:9.25,layers:[2.125]}, post_block:{layers:[10,50,20,30]},
  stationary:{layers:[null]}, interrupted:{layers:[null,2,null,4,null,6,10,5]},
  many:{layers:Array.from({length:17},()=>1.125)}, increased_before_shield:{incoming:62,layers:[20,17]},
  no_formula:{incoming:64,fault:'no_formula'}, ambiguous:{incoming:52,fault:'ambiguous'},
  late_entry:{incoming:58,fault:'late_entry'}, late_change:{incoming:62,fault:'late_change'},
  early_debit:{incoming:58,fault:'early_debit'}, late_extra:{incoming:52,fault:'late_extra'},
  amplified_over_pre:{incoming:125}, direct_gain:{pre:32}, shield_gain:{pre:32,layers:[10,40]},
  gain_full:{incoming:128,layers:[null,7,130]}, reduction_lethal:{incoming:22,hp:5,layers:[6,3]},
  gain_back_to_input:{incoming:58,layers:[18]},
  drain:{layers:[12,28,null]},
  retired:{base:77,hp:23,retirement:'twice',layers:[10,null,6]},
  exact:{}, excess_debit:{fault:'excess_debit'}, large:{base:2097152,pre:4194304},
};
for (const fault of ['skip_assignment','foreign_copy','mutated_extra','mutated_value'])
  configs[fault]={layers:[7,50,20],fault};
for (const fault of ['late_entry','early_debit','late_change','late_extra','ambiguous','no_formula'])
  configs['layer_'+fault]={layers:[5,11],incoming:61,fault};
for(const fault of ['stale_buff_source','stale_modifier_source','stale_modifier_target','replaced_key',
                    'replaced_buff','replaced_caster','late_key','nested_stale','nested_no_modifier',
                    'sibling_closed','crossed_buff','crossed_assign','crossed_execute'])configs[fault]={layers:[10],fault};
const cases={};
for (const [name,config] of Object.entries(configs)) {
  const owned=run(config), direct=run({...config,owned:false});
  if(config.layers?.length===1&&config.layers[0]===10){
    const frida=run({...config,owned:false,directFrida:true});
    assert.equal(JSON.stringify(frida.events),JSON.stringify(owned.events),name);
  }
  assert.equal(owned.replay.late_live_reads,0,name);
  assert.equal(JSON.stringify(owned.events),JSON.stringify(direct.events),name);
  assert.equal(owned.mark.error,null,name);
  assert.equal(owned.ack.acknowledged,owned.events.length,name);
  cases[name]=owned;
}
console.log(JSON.stringify(cases));
""")


def receipt(report):
    commit, = [x['proof']['atomic_hp_commit'] for x in report['events'] if x['kind'] == 'atomic_hp_commit']
    fact, = commit['components']
    return fact


def resolve(report):
    hp, facts = atomic_settlement_resolutions(report['events'], 8, 8)
    index, = hp
    return hp[index], facts[index]


@pytest.mark.parametrize('case,loss,shield,writes,stationary', [
    ('amplified', 52, 0, 0, 0), ('reduced', 13, 0, 0, 0),
    ('clipped', 7.125, 2.125, 1, 0), ('stationary', 40, 0, 0, 1),
    ('post_block', 0, 40, 2, 2), ('drain', 0, 40, 2, 1),
    ('interrupted', 13, 27, 5, 3), ('many', 20.875, 19.125, 17, 0),
    ('increased_before_shield', 25, 37, 2, 0),
])
def test_only_positive_assignments_move_the_accumulator(flows, case, loss, shield, writes, stationary):
    sample = flows[case]
    hp, decision = resolve(sample)
    assert hp == loss and decision.shield_total_known and decision.shield == shield
    if writes:
        assert decision.nominal == loss + shield
    total = receipt(sample)['hit_accumulator']
    assert total['apply_return_bits'] == total['unit_return_bits'] == str(int(shield * 2**32))
    assert len(total['blocks']) == writes + stationary == len(sample['observations'])
    for observed, block in zip(sample['observations'], total['blocks']):
        assert observed['entry']['extra'] == block['entry_bits']
        assert observed['exit']['extra'] == block['return_bits']
        assert observed['assignment'] == block.get('absorbed_bits')
    assert sum('absorbed_bits' in b for b in total['blocks']) == writes
    # Log samples carry only a bounded prefix. They never decide payment.
    assert len(sample['batch']['hp_context'][0]['blocks']) <= 4


@pytest.mark.parametrize('fault', ['stale_buff_source', 'stale_modifier_source', 'stale_modifier_target',
                                   'replaced_key', 'replaced_buff', 'replaced_caster', 'late_key',
                                   'nested_stale', 'nested_no_modifier', 'crossed_buff',
                                   'crossed_assign', 'crossed_execute'])
def test_buff_opening_is_required_but_cannot_prove_a_payment(flows, fault):
    sample = flows[fault]
    hp, result = resolve(sample)
    assert hp == 30
    assert not result.shield_total_known
    assert receipt(sample)['hit_accumulator'] is None
    assert sample['mark']['atomic_shield_copy_diagnostics']['linked_layers'] == 0
    assert sample['mark']['atomic_shield_copy_diagnostics']['pending_buff_windows'] == 0


def test_empty_nested_invocation_releases_its_own_position(flows):
    hp, decision = resolve(flows['sibling_closed'])
    assert hp == 30 and decision.shield_total_known and decision.shield == 10
    diag = flows['sibling_closed']['mark']['atomic_shield_copy_diagnostics']
    assert diag['linked_layers'] == 1 and diag['pending_buff_windows'] == 0


@pytest.mark.parametrize('fault', ['skip_assignment', 'foreign_copy', 'mutated_extra', 'mutated_value', 'late_extra'])
def test_unchanged_callbacks_require_continuous_owned_endpoints(flows, fault):
    sample = flows[fault]
    hp, result = resolve(sample)
    assert hp is not None and not result.shield_total_known
    assert receipt(sample)['hit_accumulator'] is None


@pytest.mark.parametrize('fault', ['changed', 'moved', 'incomplete', 'fake_stationary', 'wrong_incoming'])
def test_preflight_rejects_tampered_changes_and_stationary_observations(flows, fault):
    sample = deepcopy(flows['interrupted'])
    fact = receipt(sample)
    blocks = fact['hit_accumulator']['blocks']
    if fault == 'changed':
        blocks[0]['return_bits'] = '1'
    elif fault == 'moved':
        blocks[0], blocks[1] = blocks[1], blocks[0]
    elif fault == 'incomplete':
        del blocks[0]['return_bits']
    elif fault == 'fake_stationary':
        blocks[1] = blocks[0].copy()
    elif fault == 'wrong_incoming':
        fact['shield_layers'][2]['incoming'] += 1
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(sample)


@pytest.mark.parametrize('case,nominal,hp,terminal', [
    ('amplified', 52, 52, 'alive'), ('reduced', 13, 13, 'alive'),
    ('amplified_over_pre', 125, 125, 'alive'), ('amplified_lethal', 63, 9, 'finished'),
])
def test_confirm_adjusted_formula_before_debit_only(flows, case, nominal, hp, terminal):
    sample = flows[case]
    loss, decision = resolve(sample)
    assert (loss, decision.nominal, decision.terminal) == (hp, nominal, terminal)
    assert decision.shield_total_known and decision.shield == 0
    assert decision.mitigation == (100, nominal)
    proof = receipt(sample)['nominal']['match']
    assert proof['unit_return_at'] == 0
    assert proof['formula_bits'] == proof['entry_bits'] == str(40 << 32)
    assert proof['return_bits'] == str(nominal << 32)


@pytest.mark.parametrize('case,entry,output', [
    ('increased_before_shield', 62, 25), ('gain_full', 128, 0),
    ('gain_back_to_input', 58, 40), ('reduction_lethal', 22, 13),
])
def test_same_unit_transition_can_close_through_the_first_owned_layer(flows, case, entry, output):
    sample = flows[case]
    fact = receipt(sample)
    decision = resolve(sample)[1]
    assert decision.mitigation == (100, entry)
    assert decision.nominal == entry and decision.shield == entry - output
    proof = fact['nominal']['match']
    assert proof['formula_bits'] == proof['entry_bits'] == str(40 << 32)
    assert proof['return_bits'] == str(output << 32) and proof['unit_return_at'] == 0
    assert fact['mitigation'] == [str(100 << 32), str(40 << 32)]


@pytest.mark.parametrize('fault', ['late_entry', 'early_debit', 'late_change', 'late_extra', 'ambiguous', 'no_formula'])
def test_independent_incoming_survives_an_unproved_adjustment(flows, fault):
    sample = flows['layer_' + fault]
    loss, decision = resolve(sample)
    assert loss == 45 and decision.shield == 16 and decision.nominal == 61
    assert 'match' not in receipt(sample)['nominal'] and decision.mitigation is None


@pytest.mark.parametrize('fault', ['missing', 'identity', 'after_hp', 'unit', 'output', 'formula', 'pair', 'accumulator'])
def test_adjusted_layer_rechecks_its_chain_on_readback(flows, fault):
    sample = deepcopy(flows['increased_before_shield'])
    fact = receipt(sample)
    match = fact['nominal']['match']
    if fault == 'missing':
        del fact['nominal']['match']
    elif fault == 'identity':
        match['target_uid'] = '982'
    elif fault == 'after_hp':
        match['unit_return_at'] = 1
    elif fault == 'unit':
        fact['hit_accumulator']['unit_input'] += 1
    elif fault == 'output':
        match['return_bits'] = str(62 << 32)
    elif fault == 'formula':
        fact['mitigation'][1] = str(62 << 32)
    elif fault == 'pair':
        fact['mitigation'] = None
    else:
        fact['hit_accumulator'] = None
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(sample)


@pytest.mark.parametrize('case,pre,after', [
    ('amplified_over_pre', 100, 125), ('direct_gain', 32, 40), ('shield_gain', 32, 40),
])
def test_formula_sign_is_an_outcome_not_a_binding_rule(flows, case, pre, after):
    sample = flows[case]
    fact = receipt(sample)
    assert fact['version'] == 9 and fact['source_instance_uid'] > 0
    assert fact['mitigation'] == [str(pre << 32), str(40 << 32)]
    assert resolve(sample)[1].mitigation == (pre, after)


@pytest.mark.parametrize('case', ['amplified_over_pre', 'shield_gain'])
@pytest.mark.parametrize('fault', ['rounded', 'zero', 'changed_formula', 'old_pair', 'trailing', 'no_nominal'])
def test_preflight_checks_the_formula_points_before_reducing_a_signed_pair(flows, case, fault):
    sample = deepcopy(flows[case])
    fact = receipt(sample)
    if fault == 'old_pair':
        fact.update(version=5, mitigation=dict(before=32, after=fact['nominal']['amount']))
    elif fault == 'no_nominal':
        fact['nominal'] = None
    elif fault == 'changed_formula':
        fact['mitigation'][1] = str((40 << 32) + 1)
    elif fault == 'trailing':
        fact['mitigation'].append('1')
    else:
        fact['mitigation'][0] = '0' if fault == 'zero' else str(2**53 + 1)
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(sample)


def test_original_component_version_still_accepts_only_its_own_pair(flows):
    sample = deepcopy(flows['exact'])
    receipt(sample).update(version=5, mitigation=dict(before=100, after=40))
    assert resolve(sample)[1].mitigation == (100, 40)
    receipt(sample)['mitigation'] = [str(100 << 32), str(40 << 32)]
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(sample)


@pytest.mark.parametrize('case', ['no_formula', 'ambiguous', 'late_entry', 'early_debit', 'late_change', 'late_extra'])
def test_ledger_does_not_infer_a_formula_from_a_return_or_a_debit(flows, case):
    loss, decision = resolve(flows[case])
    assert loss > 0 and decision.nominal is decision.mitigation is None
    assert decision.shield_total_known is (case != 'late_extra')


@pytest.mark.parametrize('fault', ['late', 'missing', 'contradiction', 'unsupported', 'swapped'])
def test_formula_transition_must_match_both_native_points_before_first_debit(flows, fault):
    sample = deepcopy(flows['amplified_lethal'])
    fact = receipt(sample)
    match = fact['nominal']['match']
    if fault == 'late':
        match['unit_return_at'] = 1
    elif fault == 'missing':
        del match['unit_return_at']
    elif fault == 'contradiction':
        fact['hit_accumulator']['unit_input'] = 63
    elif fault == 'unsupported':
        fact['hit_accumulator'] = None
    else:
        match['formula_bits'] = str(41 << 32)
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(sample)


@pytest.mark.parametrize('case,loss,absorbed,nominal,overkill', [
    ('retired', 23, 16, 77, 38),
    ('amplified_lethal', 9, 0, 63, 54), ('clipped', 7.125, 2.125, 9.25, 0),
    ('drain', 0, 40, 40, 0), ('many', 20.875, 19.125, 40, 0),
    ('early_debit', 58, 0, None, 0), ('no_formula', 64, 0, None, 0),
    ('amplified_over_pre', 125, 0, 125, 0), ('shield_gain', 0, 40, 40, 0),
    ('gain_full', 0, 128, 128, 0), ('reduction_lethal', 5, 9, 22, 8),
])
def test_receipt_to_terminal_history_with_independent_audit(flows, case, loss, absorbed, nominal, overkill, tmp_path):
    from test_atomic_hp_interval_integration import ROOT_CID, terminal_history_roundtrip
    from test_independent_effective_coverage import view
    tool = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))

    sample = flows[case]
    stats = terminal_history_roundtrip(sample, tmp_path, capability=8)
    archived = json.loads(next(tmp_path.glob('*.json')).read_bytes())
    # Match the ordinary producer envelope used in the terminal replay.
    watermark = archived['metadata']['event_source_final_watermark']
    host = {key: watermark[key] for key in tool['IDENTITY']}
    ledger = tool['LedgerAudit']()
    end = sample['mark']['sequence']
    ledger.add(dict(sample['batch'], after=0, through=end, sequence=end, **host))
    totals = ledger.report()['totals']
    if case == 'retired':
        assert totals['writes'] == totals['retirement_writers'] == 1
        assert totals['retirement_notifications'] == 2
    comparison = tool['compare_history'](ledger, archived)
    assert comparison['final_ack'] and not comparison['assigned_minus_original']
    assert not comparison['owner_minus_direct_source']
    assert comparison['assigned_by_owner'][ROOT_CID]['overkill'] == overkill
    incomplete = comparison['incomplete_by_owner'][ROOT_CID]
    assert 'effective' not in incomplete and ('nominal' in incomplete) is (nominal is None)
    # Even identical global amounts expose a change of recipient.
    renamed = deepcopy(ledger)
    renamed.sources['other'] = renamed.sources.pop(ROOT_CID)
    moved = tool['compare_history'](renamed, archived)
    assert not moved['assigned_minus_original']
    assert moved['owner_minus_direct_source'][ROOT_CID]['hits'] == 1
    assert moved['owner_minus_direct_source']['other']['hits'] == -1
    assert tool['differences']({}, ledger.total)['hits'] == -1
    watermark['native_session'] += '-other'
    with pytest.raises(ValueError):
        tool['compare_history'](ledger, archived)
    lane = stats['rows'][ROOT_CID]['settled_damage']
    if case in ('amplified_over_pre', 'shield_gain', 'gain_full'):
        assert 'mitigation' not in incomplete
        assert lane['observed_mitigation_before'] == totals['mitigation_before'] < nominal
        assert lane['observed_mitigation_after'] == totals['mitigation_after'] == nominal
    assert totals['hp'] == lane['known_hp_damage'] == loss
    assert totals['observed_shield'] == lane['known_shield_damage'] == absorbed
    assert totals['effective_hits'] == lane['effective_evidence']['verified_hits'] == 1
    assert totals['nominal_hits'] == lane['nominal_hits'] == int(nominal is not None)
    assert totals['nominal'] == (nominal or 0)
    assert totals['overkill_hits'] == lane['overkill_matched_hits'] == 1
    assert totals['overkill'] == lane['overkill_damage'] == overkill
    owner = next(r for r in view(stats)['entries'] if r['owner_id'] == ROOT_CID)
    assert owner['value'] == loss + absorbed and not owner['incomplete']


def test_a_single_fixed_point_unit_is_not_a_rounding_allowance(flows):
    sample = flows['excess_debit']
    hp, decision = resolve(sample)
    assert hp == 40 + 2**-32
    assert decision.terminal == 'alive'
    assert decision.nominal is decision.mitigation is None
    assert not decision.shield_total_known and decision.shield is None


@pytest.mark.parametrize('fault', ['understated_unit', 'understated_nominal', 'rounded_bits'])
def test_no_old_tolerance_on_raw_c8_resource_proofs(flows, fault):
    sample = deepcopy(flows['large' if fault == 'rounded_bits' else 'exact'])
    fact = receipt(sample)
    assert fact['nominal'] and fact['hit_accumulator']
    if fault == 'understated_unit':
        fact['nominal'] = fact['mitigation'] = None
        fact['hit_accumulator']['unit_output'] -= 2**-32
    else:
        match = fact['nominal']['match']
        if fault == 'understated_nominal':
            fact['nominal']['amount'] -= 2**-32
            fact['mitigation'] = fact['hit_accumulator'] = None
        raw = int(match['formula_bits']) + (1 if fault == 'rounded_bits' else -1)
        assert float(raw) / 2**32 == fact['nominal']['amount']
        for key in ['formula_bits', 'entry_bits', 'return_bits']:
            match[key] = str(raw)
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(sample)
