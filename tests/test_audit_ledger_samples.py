"""Retained diagnostics can locate a difference, never certify a payment."""
from copy import deepcopy
from itertools import combinations
import json
from pathlib import Path
from runpy import run_path
import subprocess

import pytest

from test_atomic_accumulator import node


tool = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))


@pytest.fixture(scope='module', params=['977888fb358386a3eedc99511faed96ad277ffaa', 'current'],
                ids=['before-unit-proof', 'with-unit-proof'])
def writer(request, tmp_path_factory):
    """Test the same callback inputs on both sides of the v9 proof extension.

    Keep the original source and gaps reproducible without modifying archived
    money or generating a conflict by stripping fields from a new receipt.
    """
    if request.param == 'current':
        return node
    archive = tmp_path_factory.mktemp('ledger-before-unit-proof')
    for part in ('native_pc', 'runtime', 'store', 'autochess'):
        name = f'event_probe_{part}.js'
        data = subprocess.check_output(['git', 'show', f'{request.param}:{name}'],
                                       cwd=Path(__file__).resolve().parents[1], timeout=10)
        (archive / name).write_bytes(data)
    prefix = 'process.env.ARKDPS_PROBE_FIXTURE_ROOT=' + json.dumps(str(archive)) + ';\n'
    return lambda script: node(prefix + script)


@pytest.fixture(scope='module')
def batches(writer):
    return writer("""
const {run}=require('./tests/ledger_resource_flow_fixture');
const out={};
for(const [key,options] of Object.entries({
 same:{}, changed:{incoming:60}, before:{fault:'late_entry',incoming:41},
 during:{fault:'late_entry',incoming:62}, after:{fault:'late_change',incoming:62},
 missing:{fault:'no_formula'}, incomplete:{fault:'late_extra',incoming:52},
 shield:{layers:[2,5]}, lethal:{hp:9,incoming:63},
})){
 const r=run(options);
 out[key]={...r.batch,after:0,through:r.mark.sequence,sequence:r.mark.sequence};
}
console.log(JSON.stringify(out));
""")


@pytest.fixture(scope='module')
def changing_amounts(writer):
    return writer("""
const {harness} = require('./tests/event_probe_atomic_ledger_fixture');
const {installOwnedShield} = require('./tests/event_probe_atomic_shield_layers_fixture');
const fixed = n => BigInt(n) << 32n;
function series(inputs, owned, skip = false) {
  const {f,source,explicit,enemy,writeHp} = harness({
    main:true, hitEvidence:true, shieldExecute:true
  });
  f.installSyntheticMitigation();
  const t = enemy('enemy_sample', 510), api = f.context.rpc.exports;
  let hp = 50000;
  f.write(t.add(0x40),fixed(hp));
  const held = owned && installOwnedShield(f,[source,explicit,t],{finishWitnesses:true});
  const unit = f.callback('OnTakeDamage', f.unitClass);
  const apply = f.callback('ApplyModifier', f.entity);
  const plan = f.context.syntheticMitigationPlan, call = () => ({threadId:1});
  const outer = f.hookAt(plan.outer), last = f.hookAt(plan.final);
  if (skip) require('node:vm').runInContext("recordHpContext=()=>false",f.context);
  for (const [base,entry,output,final] of inputs) {
    if (base !== null) {
      const atk = f.alloc(), a = call(), b = call();
      f.write(atk.add(plan.damageType),1);
      outer.onEnter.call(a,[t,source,f.ptr(1),f.ptr(0),atk]);
      last.onEnter.call(b,[atk]); last.onLeave.call(b,f.ptr(fixed(80)));
      outer.onLeave.call(a,f.ptr(fixed(base)));
    }
    const mod = f.modifier(source,t,base ?? entry,0,1), root = call(), take = call();
    apply.onEnter.call(root,[t,mod]);
    f.write(mod.add(0x30),fixed(entry));
    unit.onEnter.call(take,[t,mod,f.ptr(0)]);
    f.write(mod.add(0x30),fixed(output));
    unit.onLeave.call(take);
    f.write(mod.add(0x30),fixed(final));
    const debit = Math.min(output,final);
    hp -= debit; writeHp(t,hp);
    f.write(mod.add(0x48),fixed(-debit));
    apply.onLeave.call(root);
  }
  const replay = held ? held.finish() : null;
  const mark = f.mark(), end = mark.sequence, batch = api.readEvents(0,end);
  require('node:assert/strict').equal(JSON.stringify(batch),JSON.stringify(api.readEvents(0,end)));
  const ack = api.ackEvents(end);
  return {batch:{...batch,sequence:end,through:end,after:0},ack,replay};
}
const inputs = [
  [9,10,10,10], [10,11,11,11], [9,10,10,10], [31,32,32,32],
  [7,8,10,10], [22,22,23,24], [9,10,10,10], [14,14,14,15],
  [null,12,12,12], [17,17,17,17]
];
console.log(JSON.stringify({
  held:series(inputs,true), direct:series(inputs,false), muted:series(inputs,true,true),
  incomplete:series(Array(10).fill([null,12,12,12]),true),
  one:series(Array(10).fill([9,10,10,10]),true)
}));
""")


def test_opening_budget_distinguishes_amount_changes_and_preserves_new_reasons(changing_amounts, writer):
    retained = changing_amounts['held']
    direct = changing_amounts['direct']
    assert retained['replay']['late_live_reads'] == 0
    assert retained['batch']['events'] == direct['batch']['events']
    for run in (direct, retained):
        batch = run['batch']
        assert run['ack'] == dict(acknowledged=20, error=None)
        expected = [1, 3, 5, 9, 11, 15, 17] if writer is node else [1, 9, 11, 15, 17, 19]
        assert [note['event_sequence'] for note in batch['hp_context']] == expected
        report = review(batch)
        causes = report['observation_checks']['nominal']
        if writer is node:
            assert causes['formula_conflict'] == dict(total=3, sampled=3, unsampled=0, compared=3,
                                                       before_unit=1, inside_unit=2, after_unit=2)
            assert report['totals']['nominal_hits'] == report['totals']['mitigation_hits'] == 6
            assert report['totals']['nominal'] == 10 + 11 + 10 + 32 + 10 + 17
        else:
            assert causes['formula_conflict'] == dict(total=8, sampled=4, unsampled=4, compared=4,
                                                       before_unit=2, inside_unit=2, after_unit=2)
            assert report['totals']['nominal_hits'] == 1
        assert causes['formula_missing']['sampled'] == 1
        assert report['totals']['effective_hits'] == 10
    muted = changing_amounts['muted']
    assert muted['ack'] == retained['ack'] and not muted['batch']['hp_context']
    assert muted['batch']['events'] == retained['batch']['events']
    assert muted['batch']['ledger_coverage'] == retained['batch']['ledger_coverage']
    without = review(muted['batch'])
    for key in ('totals', 'observed_debits', 'by_target_uid', 'by_source', 'nominal_bounds'):
        assert without[key] == report[key]


def test_suppress_only_comparable_repeats_in_the_discretionary_budget(changing_amounts, writer):
    complete = changing_amounts['one']['batch']
    partial = changing_amounts['incomplete']['batch']
    # Complete receipts still retain the three ordinary opening samples.
    assert len(complete['hp_context']) == (3 if writer is node else 1)
    assert review(complete)['totals']['nominal_hits'] == (10 if writer is node else 0)
    assert len(partial['hp_context']) == 4
    assert review(complete)['totals']['effective_hits'] == review(partial)['totals']['effective_hits'] == 10


def test_only_optional_repeats_yield_room_and_all_sampling_limits_still_hold():
    # Drive the policy independently of finite game-side reasons. Novel
    # causes and retirement retries must beat an already seen transition.
    actual = node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const {f}=harness({main:true,hitEvidence:true,shieldExecute:true});
console.log(JSON.stringify(require('node:vm').runInContext(`(()=>{
 const frame={scope:{atomicNominalEntryBits:1n,mitigation:{after:1}},
              publishedFact:{hit_accumulator:{unit_input:2,unit_output:2}},
              componentCapture:{amount:2}};
 const calls=[];
 for(let pass=0;pass<2;pass++){
  const report=hitReferenceSamples;
  for(const lane of ['unverified','positive','zero']){
   const positions=[];
   for(let i=0;i<80;i++){
    if(!admitHitObservation(report,lane,frame,{nominal:'example'},i%2===0,i%4===3))continue;
    report[lane]++; positions.push(i);
   }
   calls.push(positions);
  }
  resetDamageSettlementScope();
 }
 return calls;
})()`,f.context)));
""")
    required = [i for i in range(80) if i % 2 == 0 or i % 4 == 3]
    assert actual == [required[:32], [0, 1, 2], [0, 1, 2]] * 2


def review(batch):
    checker = tool['LedgerAudit']()
    checker.add(batch)
    return dict(checker.report(include_observations=True), history=None)


@pytest.mark.parametrize('case,observed', [
    ('before', 'unit_equal'), ('during', 'unit_changed'), ('after', 'unit_changed'),
    ('incomplete', 'unit_missing'), ('missing', 'unit_equal'),
])
def test_all_nominal_gaps_keep_their_own_unit_evidence_without_samples(batches, case, observed, writer):
    batch = batches[case]
    plain = review(dict(batch, hp_context=[]))
    bounds = plain['nominal_bounds']
    assert bounds == review(batch)['nominal_bounds']
    if writer is node and case == 'before':
        assert not bounds['observed']['hits'] and not bounds['by_cause']
        assert plain['totals']['nominal'] == plain['totals']['hp'] == 41
        assert plain['totals']['nominal_hits'] == plain['totals']['mitigation_hits'] == 1
        assert not plain['samples']
        return
    assert bounds['observed'][observed] == bounds['observed']['hits'] == 1
    assert bounds['observed']['effective_known'] == int(case != 'incomplete')
    assert bounds['batches'] == 1 and not bounds['mixed_batches']
    intervals, = bounds['by_cause'].values()
    assert intervals[observed] == [1, 1]
    assert not plain['samples'] and not plain['totals']['nominal_hits']


def test_mixed_causes_report_exact_possible_counts_even_without_an_assignment():
    # Check each bound against every allocation of two arbitrary reasons.
    for n in range(2, 8):
        for changed in range(n + 1):
            for k in range(1, n):
                audit = tool['NominalBounds']()
                for i in range(n):
                    audit.observe(dict(unit_input=2, unit_output=1 if i < changed else 2,
                                       apply_return_bits='0'), 1)
                audit.close({'one': k, 'two': n - k})
                result = audit.report()
                assert result['mixed_batches'] == 1
                for name, size in [('one', k), ('two', n - k)]:
                    possible = [sum(i < changed for i in s) for s in combinations(range(n), size)]
                    bounds = result['by_cause'][name]
                    assert bounds['unit_changed'] == [min(possible), max(possible)]
                    assert bounds['output_equals_hp'] == bounds['unit_changed']
                    assert bounds['output_above_hp'] == [size - max(possible), size - min(possible)]


def test_separate_releases_preserve_stronger_bounds_and_do_not_conflate_absorption():
    audit = tool['NominalBounds']()
    for bits, hp in [('1', 1), ('0', 0), ('0', None)]:
        audit.observe(dict(unit_input=2, unit_output=1, apply_return_bits=bits), hp)
    audit.close({'a': 3})
    first = audit.report()
    audit.close({})
    audit.observe(None, 1)
    audit.close({'b': 1})
    result = audit.report()
    assert first['by_cause'] == {'a': result['by_cause']['a']}
    assert result['batches'] == 2 and not result['mixed_batches']
    assert result['by_cause']['a']['unit_changed'] == [3, 3]
    assert result['by_cause']['b']['unit_changed'] == [0, 0]
    assert result['observed']['effective_known'] == 2
    assert not result['observed']['positive_hp_zero_shield']
    assert not result['observed']['output_equals_hp']
    assert not result['observed']['output_above_hp']
    with pytest.raises(ValueError, match='outside release'):
        audit.close({'a': 1})


@pytest.mark.parametrize('case,changed', [
    ('before', {'before_unit'}), ('during', {'before_unit', 'inside_unit'}),
    ('after', {'inside_unit', 'after_unit'}),
])
def test_disagreement_is_located_per_edge_without_assigning_nominal(batches, case, changed, writer):
    result = review(batches[case])
    report = result['observation_checks']
    assert report['conflicts'] == 0 and report['matched_accumulators'] == 1
    if writer is node and case == 'before':
        commit, = [e['proof']['atomic_hp_commit'] for e in batches[case]['events']
                   if e['kind'] == 'atomic_hp_commit']
        fact, = commit['components']
        match = fact['nominal']['match']
        assert match['formula_bits'] == match['entry_bits'] == str(40 << 32)
        assert match['unit_value_bits'] == match['return_bits'] == str(41 << 32)
        assert report['nominal'] == {}
        assert result['totals']['nominal'] == result['totals']['hp'] == 41
        assert result['totals']['effective_hits'] == result['totals']['nominal_hits'] == 1
        assert tool['reconciled'](result)
        return
    assert report['nominal']['formula_conflict'] == dict(
        total=1, sampled=1, unsampled=0, compared=1, **{k: 1 for k in changed})
    assert result['totals']['effective_hits'] == 1
    assert result['totals']['nominal_hits'] == result['totals']['mitigation_hits'] == 0
    assert tool['reconciled'](result)


@pytest.mark.parametrize('case', ['same', 'changed', 'shield', 'lethal'])
@pytest.mark.parametrize('key,value', [
    ('unit_before', 45), ('unit_after', -1), ('apply_entry', '10'), ('apply_leave', '15'),
    ('unit_entry', 0), ('unit_leave', None), ('frame', 31), ('game_time', True),
    ('source_instance_uid', 999), ('first_debit', False), ('last_debit', 1),
])
def test_conflicts_stop_acceptance_without_changing_verified_money(batches, case, key, value):
    batch = deepcopy(batches[case])
    honest = review(batch)
    note, = batch['hp_context']
    note[key] = value
    result = review(batch)
    check = result['observation_checks']
    assert result['issues']['sample_conflicts'] == check['conflicts'] == 1
    assert check['examples'] == [dict(sequence=note['event_sequence'], commit=note['commit_sequence'],
                                      fields=[key])]
    assert check['matched_accumulators'] == 0 and check['nominal'] == {}
    assert not tool['reconciled'](result)
    for field in ('totals', 'by_target_uid', 'by_source', 'observed_debits', 'through', 'gaps'):
        assert result[field] == honest[field]


@pytest.mark.parametrize('field,value', [
    ('formula', 41), ('formula_bound', False), ('unit_return_at', 9), ('apply_amount', 61),
])
def test_existing_formula_receipt_owns_its_amount_and_order(batches, field, value):
    batch = deepcopy(batches['changed'])
    batch['hp_context'][0][field] = value
    result = review(batch)
    assert result['observation_checks']['examples'][0]['fields'] == [field]
    assert result['totals']['nominal'] == result['totals']['hp'] == 60


@pytest.mark.parametrize('case,reason', [('missing', 'formula_missing'), ('incomplete', 'transition_unproved')])
def test_a_missing_phase_is_not_a_disagreement(batches, case, reason):
    proof = review(batches[case])['observation_checks']
    assert proof['conflicts'] == 0
    assert proof['nominal'][reason] == dict(total=1, sampled=1, unsampled=0, insufficient=1)


@pytest.mark.parametrize('fault,expected', [
    ('absent', dict(total=1, sampled=0, unsampled=1)),
    ('partial', dict(total=1, sampled=1, unsampled=0, insufficient=1)),
    ('conflict', dict(total=1, sampled=1, unsampled=0, conflicts=1)),
])
def test_without_both_receipts_no_inference_about_where_the_change_occurred(batches, fault, expected, writer):
    batch = deepcopy(batches['before'])
    if fault == 'absent':
        batch['hp_context'] = []
    elif fault == 'partial':
        del batch['hp_context'][0]['apply_leave']
    else:
        batch['hp_context'][0]['unit_after'] += 1
    result = review(batch)
    proof = result['observation_checks']
    if writer is node:
        # The mandatory receipt, independent of the observations under test,
        # certifies the amount. Tampering with the optional note fails audit.
        assert proof['nominal'] == {}
        assert result['totals']['nominal'] == result['totals']['hp'] == 41
        assert proof['conflicts'] == int(fault == 'conflict')
        assert tool['reconciled'](result) is (fault != 'conflict')
    else:
        assert proof['nominal']['formula_conflict'] == expected
    assert proof['matched_accumulators'] == 0
    assert proof['incomplete'] == int(fault == 'partial')
    assert result['totals'] == review(batches['before'])['totals']


def test_confirmed_delivery_remains_visible_when_diagnostics_disagree(tmp_path, batches):
    batch = dict(deepcopy(batches['before']), native_generation=1, native_stage_id='test',
                 native_session='owned', source_build='owned')
    end = batch['sequence']
    batch['hp_context'][0]['unit_before'] = 40
    rows = [dict(kind='log_header', data=dict(source='desktop_capture', desktop_run_id='1' * 32,
                                              build=dict(head='a' * 40))),
            dict(kind='lifecycle_observation', data=dict(feed='one', sequence=1, generation=1,
                                                         events=dict(sequence=end, drain=batch))),
            dict(kind='native_hook_request_timing', data=dict(
                op='ack', ack_version=1, ack_cursor=1, ack_same_cursor=True, ack_requested=end, ack_previous=0,
                outcome='success', ack_reply_matches=True, ack_returned=end))]
    path = tmp_path / 'wpf-part-000001.jsonl'
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf8')
    result = tool['audit_capture']([path])
    assert result['delivery']['confirmed_through'] == end and result['totals']['hp'] == 41
    assert result['observation_checks']['conflicts'] == 1 and not tool['reconciled'](result)
