"""A target can retire once. Only its final writer can claim the lethal close."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_accumulator import node


@pytest.fixture(scope='module')
def cases():
    return node("""
const {run} = require('./tests/event_probe_component_fixture');
const {harness} = require('./tests/event_probe_atomic_ledger_fixture');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const result={};
for (const name of ['child_finishes','own_finishes','without_finish','during_finish','during_finish_splash']){
  const mode=name==='child_finishes'?name:'own_finishes';
  const terminalFault=name==='without_finish'?'missing_finish':name;
  const options={hitEvidence:true,terminalFault};
  const owned=run(mode,{...options,owned:true}), direct=run(mode,{...options,owned:false});
  assert.equal(JSON.stringify(owned.events),JSON.stringify(direct.events),name);
  assert.equal(owned.mark.error,null);
  if (name==='child_finishes') result.gaps=owned.mark.ledger_coverage.gaps;
  result[name]=owned.events;
}
for (const mode of ['clean','reborn','repeat','after_write','child_exit','different_cid','other_target']){
  const {f,source,explicit,apply,writeHp,enemy,spawn,hp}=harness({
     main:true,hitEvidence:true,shieldExecute:true});
  const target=enemy('enemy_main',510), other=enemy('enemy_other',511);
  const raw=n=>f.write(target.add(0x40),BigInt(n)<<32n);
  raw(40);f.write(other.add(0x40),40n<<32n);
  const first=spawn(f.modifier(source,target,60,0,1),target);
  const writer={threadId:1}, finish=f.callback('OnFinish',f.enemyClass);
  const end=()=>{
    const d={threadId:1};finish.onEnter.call(d,[target,f.ptr(2)]);finish.onLeave.call(d);
  };
  hp.onEnter.call(writer,[target]);raw(0);f.write(target.add(0x158),2);end();
  // The old exception must not be consulted even when the native return
  // arrives after another Apply and the target is already at zero.
  vm.runInContext('globalThis.calls=0; atomicFinishedWriterMatches=()=>{calls++;return false}',f.context);
  f.context.address=target.toString();
  if(mode==='different_cid')
    vm.runInContext("const savedTargetKey=targetKey;targetKey=t=>t.toString()===address?'enemy_reused':savedTargetKey(t)",f.context);
  const unit=mode==='other_target'?other:target;
  const child=spawn(f.modifier(explicit,unit,10,0,1),unit);
  if(mode==='other_target')writeHp(other,30);
  if(mode==='child_exit')raw(10);
  apply.onLeave.call(child);
  if(mode==='child_exit')raw(0);
  if(mode==='different_cid')vm.runInContext('targetKey=savedTargetKey',f.context);
  hp.onLeave.call(writer);
  if(mode==='reborn')vm.runInContext("atomicObserveTargetActivity(address,'post_finish_reborn')",f.context);
  if(mode==='repeat')end();
  if(mode==='after_write')writeHp(target,0);
  apply.onLeave.call(first);
  const mark=f.mark();
  result[mode]={events:f.context.rpc.exports.readEvents(0,mark.sequence).events,calls:f.context.calls};
}
console.log(JSON.stringify(result));
""")


def commit(events):
    body, = (e['proof']['atomic_hp_commit'] for e in events if e['kind'] == 'atomic_hp_commit')
    return body


@pytest.mark.parametrize('case,primary,child', [
    ('child_finishes', (30, 'alive'), (70, 'finished')),
    ('own_finishes', (30, 'finished'), (5, 'alive')),
    ('without_finish', (30, None), (5, 'alive')),
    ('during_finish', (30, 'finished'), (0, None)),
])
def test_only_the_lethal_writer_can_use_the_finish(cases, case, primary, child):
    events = cases[case]
    hp, facts = atomic_settlement_resolutions(events, 8, 8)
    parent, nested = commit(events)['frames']
    for owner, expected in [(parent, primary), (nested, child)]:
        seq = owner['event_sequence']
        assert (hp[seq], facts[seq].terminal if seq in facts else None) == expected
    if case == 'child_finishes':
        assert commit(events)['transfers'] == [[1, 'hp', 100, 70, None], [2, 'finish', 70, 0, 2]]
        assert not any(k.startswith('terminal.') for k in cases['gaps'])


@pytest.mark.parametrize('case', ['clean', 'other_target', 'reborn', 'repeat', 'after_write', 'child_exit', 'different_cid'])
def test_target_retirement_has_no_legacy_zero_child_exception(cases, case):
    sample = cases[case]
    assert sample['calls'] == 0
    events = sample['events']
    hp, facts = atomic_settlement_resolutions(events, 8, 8)
    root, child = commit(events)['frames']
    number = root['event_sequence']
    if case in ('clean', 'other_target'):
        assert hp[number] == 40 and facts[number].terminal == 'finished'
        if case == 'other_target':
            assert hp[child['event_sequence']] == 10 and facts[child['event_sequence']].terminal == 'alive'
    else:
        assert hp.get(number) is None
        assert number not in facts or facts[number].terminal is None


@pytest.mark.parametrize('fault', [
    'borrow', 'unbound', 'invalid_reason', 'contradictory_uid', 'wrong_method',
    'other_identity', 'entry_after_retirement', 'late_exit', 'fake_amount', 'missing_observation',
])
def test_altered_lifecycle_never_authorizes_a_component(cases, fault):
    events = deepcopy(cases['child_finishes'])
    body = commit(events)
    parent, child = body['components']
    by_sequence = {e['sequence']: e for e in events}
    finish = by_sequence[body['transfers'][1][-1]]
    root = by_sequence[body['frames'][0]['event_sequence']]
    if fault == 'borrow':
        parent['terminal'] = child['terminal']
    elif fault == 'unbound':
        body['transfers'][1][-1] = None
        child['terminal'] = None
    elif fault == 'invalid_reason':
        finish['finish_reason'] = 0
        child['terminal'] = None
    elif fault == 'contradictory_uid':
        finish['target_uid'] = '999'
        child['terminal'] = None
    elif fault == 'wrong_method':
        finish['proof']['method'] = 'Unrelated.OnFinish'
        child['terminal'] = None
    elif fault == 'other_identity':
        parent['target_cid'] = root['target'] = 'enemy_reused'
    elif fault == 'entry_after_retirement':
        parent['entry_sequence'] = finish['sequence']
    elif fault == 'late_exit':
        child['exit_sequence'] = root['sequence']
    elif fault == 'fake_amount':
        root['hp_evidence'] = {'loss': 999}
    else:
        events.remove(finish)
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)


def test_original_binding_uses_apply_even_without_the_output_observer():
    runs = node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const cases=[];
for(const directFrida of [false,true])for(const outputObserver of [true,false]){
  require('node:assert/strict').throws(
    ()=>harness({main:true,hitEvidence:true,directFrida:true,markHooks:{__arkdpsRegisterCaptureHook:undefined},shieldExecute:true,outputObserver}),
    /PC ledger requires the Windows x64 native capture worker/);
  const {f,source,spawn,apply,writeHp,enemy}=harness({main:true,hitEvidence:true,directFrida,shieldExecute:true,outputObserver});
  const t=enemy('enemy_check',502);
  writeHp(t,90);
  const p=spawn(f.modifier(source,t,12,0,1),t);
  writeHp(t,78);apply.onLeave.call(p);
  const m=f.mark();
  cases.push({ready:m.enemy_damage_ready, coverage:m.ledger_coverage,
              events:f.context.rpc.exports.readEvents(0,m.sequence).events});
}
console.log(JSON.stringify(cases));
""")
    assert len(runs) == 4
    for observer, run in zip((True, False)*2, runs, strict=True):
        assert run['ready'] and run['coverage']['hits'] == 1
        assert run['coverage']['output_observer'] is observer
        hp, _ = atomic_settlement_resolutions(run['events'], 8, 8)
        assert list(hp.values()) == [12]
        assert [(e['kind'], e['amount']) for e in run['events']] == [
            ('damage_settlement', 0), ('atomic_hp_commit', 0)]
