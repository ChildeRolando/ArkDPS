"""C8 diagnostics are bounded, independent and reconcile with frozen releases."""
from copy import deepcopy
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys

import pytest

from test_atomic_accumulator import node


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tools/audit_ledger_coverage.py'
tool = run_path(str(SCRIPT))
LedgerAudit = tool['LedgerAudit']


@pytest.fixture(scope='module')
def outside():
    return node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const vm=require('node:vm'), assert=require('node:assert/strict');
function scenario(reject) {
 const {f,enemy,spawn,source,apply,writeHp}=harness({main:true,hitEvidence:true,shieldExecute:true});
 const friend=f.unit('char_ally',501), target=enemy('enemy_control',502);
 const take=f.callback('OnTakeDamage',f.unitClass), rpc=f.context.rpc.exports;
 f.write(friend.add(0x40),400n<<32n);f.write(target.add(0x40),33n<<32n);
 f.context.attempts=0;f.context.reject=reject;
 vm.runInContext(`const realContext=recordHpContext;
 recordHpContext=(note,...rest)=>{
   if(note.kind==='ledger_non_enemy_unit'){
    attempts++;
    if(reject)throw Error('diagnostic storage unavailable');
   }
   return realContext(note,...rest);
 };`,f.context);
 let cursor=0;const batches=[];
 for(let i=1;i<=40;i++){
   const mod=f.modifier(source,friend,11,0,1), owner=spawn(mod,friend), call={threadId:1};
   take.onEnter.call(call,[friend,mod]);
   f.write(mod.add(0x30),5n<<32n);f.write(mod.add(0x48),-5n<<32n);
   take.onLeave.call(call);apply.onLeave.call(owner);
   if(i!==1&&i!==40)continue;
   assert.equal(f.mark().sequence,cursor);
   const control=spawn(f.modifier(source,target,3,0,1),target);
   writeHp(target,i===1?30:27);apply.onLeave.call(control);
   const m=f.mark(),batch=rpc.readEvents(cursor,m.sequence);
   assert.equal(JSON.stringify(batch),JSON.stringify(rpc.readEvents(cursor,m.sequence)));
   batches.push({...batch,after:cursor,through:m.sequence,sequence:m.sequence});
   cursor=rpc.ackEvents(m.sequence).acknowledged;
   assert.equal(cursor,m.sequence);
 }
 vm.runInContext('resetDamageSettlementScope()',f.context);
 return {batches,attempts:f.context.attempts,reset:f.mark().ledger_coverage};
}
console.log(JSON.stringify([scenario(false),scenario(true)]));
""")


def test_non_enemy_unit_samples_stay_outside_the_ledger_even_at_capacity_or_on_error(outside):
    observations = []
    for sample in outside:
        assert sample['attempts'] == 32
        assert 'non_enemy_calls' not in sample['reset']
        audit = LedgerAudit()
        for batch in sample['batches']:
            audit.add(batch)
        result = audit.report()
        assert result['totals']['hits'] == 2 and result['totals']['hp'] == 6
        assert not result['issues']
        assert result['diagnostic_totals']['non_enemy_calls'] == 40
        observations.append(result['non_enemy'])
    for left, right in zip(outside[0]['batches'], outside[1]['batches']):
        assert left['events'] == right['events']
    assert observations[1] == dict(samples=[], unsampled=40, undelivered=0)
    regular = observations[0]
    assert regular['unsampled'] == 8 and regular['undelivered'] == 0
    assert [n['ordinal'] for n in regular['samples']] == list(range(1, 33))
    assert all(n['target'] == 'char_ally' and n['unit_input'] == 11
               and n['unit_output'] == 5 and n['real_delta'] == -5 for n in regular['samples'])


@pytest.mark.parametrize('defect', ['enemy', 'duplicate', 'future', 'decrease', 'cap'])
def test_non_enemy_diagnostics_cannot_hide_missing_or_conflicting_samples(outside, defect):
    first, second = deepcopy(outside[0]['batches'])
    audit = LedgerAudit()
    audit.add(first)
    note = next(x for x in second['hp_context'] if x['kind'] == 'ledger_non_enemy_unit')
    if defect == 'enemy':
        note['target'] = 'enemy_control'
    elif defect == 'duplicate':
        note['ordinal'] = 1
    elif defect == 'future':
        note['after_sequence'] = second['through'] + 1
    elif defect == 'decrease':
        second['ledger_coverage']['non_enemy_calls'] = 0
    else:
        second['ledger_coverage']['non_enemy_samples'] = 33
    with pytest.raises(ValueError, match='non-enemy'):
        audit.add(second)


@pytest.fixture(scope='module')
def captures():
    return node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const vm=require('node:vm');
function run(drop) {
 const {f,enemy,spawn,apply,source,writeHp}=harness({main:true,hitEvidence:true,shieldExecute:true});
 const t=enemy('enemy_coverage',518);
 f.write(t.add(0x40),100n<<32n);
 if (drop) vm.runInContext("recordHpContext=()=>{throw Error('diagnostic failure')}", f.context);
 let cursor=0, batches=[];
 for(let i=1;i<=82;i++){
  const mod=f.modifier(source,t,1,0,i>=81?5:1),call=spawn(mod,t);
  // Type 5 now shares the normal Unit proof. A duplicate Unit still
  // generates a novel binding gap after the ordinary sample cap.
  if(i===82)for(let k=0;k<2;k++){
    const take=f.callback('OnTakeDamage',f.unitClass), unit={threadId:1};
    take.onEnter.call(unit,[t,mod,f.ptr(0)]);take.onLeave.call(unit);
  }
  writeHp(t,100-i);apply.onLeave.call(call);
  if (![2,80,81,82].includes(i)) continue;
  const mark=f.mark(), batch=f.context.rpc.exports.readEvents(cursor,mark.sequence);
  batches.push({...batch, sequence:mark.sequence, after:cursor, through:mark.sequence});
  cursor=f.context.rpc.exports.ackEvents(mark.sequence).acknowledged;
 }
 vm.runInContext("resetDamageSettlementScope()",f.context);
 return {batches,reset:f.mark().ledger_coverage};
}
const flow=require('./tests/ledger_resource_flow_fixture');
const singles={};
for(const [name,options] of Object.entries({
  full:{incoming:63,hp:9}, late:{incoming:58,fault:'early_debit'},
  inconsistent:{layers:[2,5],fault:'late_extra'}, unknown:{fault:'no_formula'}
})){
 const r=flow.run(options);
 singles[name]={...r.batch,sequence:r.mark.sequence,after:0,through:r.mark.sequence};
}
console.log(JSON.stringify({regular:run(false),drop:run(true),singles}));
""")


def test_snapshots_do_not_leak_and_missing_notes_never_affect_the_ledger(captures):
    regular, drop = captures['regular'], captures['drop']
    assert regular['reset'] == drop['reset'] == dict(
        version=1, hits=0, gaps={}, orphan_targets=0, orphan_hp=0, output_observer=True)
    audit, muted = LedgerAudit(), LedgerAudit()
    for (left, right), hits in zip(zip(regular['batches'], drop['batches']), (2, 80, 81, 82)):
        assert left['events'] == right['events']
        assert not right['hp_context']
        assert left['ledger_coverage'] == right['ledger_coverage']
        assert left['ledger_coverage']['hits'] == hits
        assert left['ledger_coverage']['gaps']['shield.unit_absent'] == min(hits, 81)
        audit.add(left)
        muted.add(right)
    report = audit.report()
    assert report['samples'] == 5 and muted.notes == 0
    assert report['totals'] == muted.total
    assert report['totals']['hp'] == report['totals']['overkill_hits'] == 82
    assert report['totals']['effective_hits'] == 0
    assert report['diagnostic_totals']['gaps']['shield.unit_binding'] == 1
    assert 'shield.domain' not in report['diagnostic_totals']['gaps']
    assert report['gaps'] == dict(shield=82, nominal=82, mitigation=82)
    assert len(report['examples']) == 32


def test_a_sample_cannot_use_an_unsampled_reason_from_a_previous_release(captures):
    *prior, last = deepcopy(captures['regular']['batches'])
    audit = LedgerAudit()
    for batch in prior:
        audit.add(batch)
    note, = last['hp_context']
    assert note['gaps']['shield'] == 'unit_binding'
    assert last['ledger_coverage']['gaps']['shield.unit_absent'] == 81
    note['gaps']['shield'] = 'unit_absent'
    with pytest.raises(ValueError, match='sample cause outside release'):
        audit.add(last)


def test_identity_coverage_amounts_and_same_hit_intersection(captures):
    for name, batch in captures['singles'].items():
        audit = LedgerAudit()
        audit.add(batch)
        report = audit.report()
        assert report['totals']['hits'] == 1 and report['samples'] == 1
        assert report['totals']['effective_hits'] == int(name != 'inconsistent')
        assert report['totals']['overkill'] == (54 if name == 'full' else 0)
        assert report['by_target_uid']['501']['hp'] == report['totals']['hp']
        if name == 'inconsistent':
            assert report['totals']['observed_shield'] == 7
            assert report['diagnostic_totals']['gaps']['shield.endpoint_conflict'] == 1
        elif name in ('unknown', 'late'):
            assert not report['gaps']['shield']
            reason = 'formula_missing' if name == 'unknown' else 'unit_order'
            assert report['diagnostic_totals']['gaps']['nominal.' + reason] == 1


@pytest.mark.parametrize('fault', ['missing', 'axis', 'count', 'origin', 'duplicate', 'orphan', 'pending',
                                   'amount', 'version', 'start', 'rollback', 'different_scope'])
def test_never_certify_tampered_or_mixed_inputs(captures, fault):
    batch, second, _, _ = deepcopy(captures['regular']['batches'])
    coverage = batch['ledger_coverage']
    note = batch['hp_context'][0]
    if fault == 'missing':
        del batch['ledger_coverage']
    elif fault == 'axis':
        coverage['gaps']['hp.identity'] = coverage['gaps'].pop('shield.unit_absent')
    elif fault == 'count':
        coverage['hits'] += 1
    elif fault == 'origin':
        note['commit_sequence'] += 2
    elif fault == 'duplicate':
        batch['hp_context'].append(note)
    elif fault == 'orphan':
        coverage['orphan_hp'] = -1
    elif fault == 'pending':
        batch['transactions_open'] = 1
    elif fault == 'amount':
        batch['events'][1]['proof']['atomic_hp_commit']['transfers'][0][3] -= 0.01
    elif fault == 'version':
        batch['atomic_hp_settlement_version'] = 7
    elif fault == 'start':
        batch['after'] += 1
    elif fault == 'rollback':
        second = batch
    elif fault == 'different_scope':
        second['damage_settlement_scope'] += 1
    audit = LedgerAudit()
    with pytest.raises(ValueError):
        audit.add(batch)
        audit.add(second)


@pytest.mark.parametrize('ack', [True, False])
def test_frozen_journal_separates_delivery_from_business_evidence(captures, tmp_path, ack):
    batch = dict(captures['singles']['full'], native_generation=1, native_stage_id='test',
                 native_session='owned', source_build='owned')
    end = batch['sequence']
    rows = [dict(kind='log_header', data=dict(source='desktop_capture', desktop_run_id='1' * 32,
                                              build=dict(head='a' * 40))),
            dict(kind='lifecycle_observation', data=dict(feed='one', sequence=1, generation=1,
                                                         events=dict(sequence=end, drain=batch)))]
    if ack:
        rows.append(dict(kind='native_hook_request_timing', data=dict(op='ack', ack_version=1, ack_cursor=1,
                         ack_same_cursor=True, ack_requested=end, ack_previous=0, outcome='success',
                         ack_reply_matches=True, ack_returned=end)))
    path = tmp_path / 'wpf-case-part-000001.jsonl'
    raw = ''.join(json.dumps(row) + '\n' for row in rows).encode()
    path.write_bytes(raw)
    proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(SCRIPT), str(tmp_path)],
                          cwd=tmp_path, encoding='utf8', capture_output=True, timeout=20)
    assert proc.returncode == (0 if ack else 1), proc.stderr
    result = json.loads(proc.stdout)
    assert result['delivery']['confirmed_through'] == (end if ack else 0)
    assert result['history'] is None and result['totals']['effective'] == 9
    assert result['totals']['overkill'] == 54 and path.read_bytes() == raw
    with pytest.raises(ValueError, match='unexpected capture identity'):
        tool['audit_capture']([path], expected_head='b' * 40)
    second = tmp_path / 'wpf-case-part-000002.jsonl'
    rows[0]['data']['desktop_run_id'] = '2' * 32
    second.write_text(json.dumps(rows[0]), encoding='utf8')
    with pytest.raises(ValueError, match='mixed'):
        tool['audit_capture']([path, second])
