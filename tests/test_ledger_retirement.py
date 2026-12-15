"""Fatal payment is immutable. A notification has no ownership of the next life."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_accumulator import node
from test_ledger_lifecycle import commit


@pytest.fixture(scope='module')
def cases():
    return node("""
const assert=require('node:assert/strict');
const {run}=require('./tests/ledger_resource_flow_fixture');
const result={};
for(const retirement of ['inside','notify','twice','wrapped','unobserved','uid','uid_exit','cid',
    'open','close','return','foreign','nested','rewrite','rewrite_restore','concurrent','after',
    'repeat','missing_exit','missing_return','bare_order','fake','reborn','recycle']){
  const options={base:65,hp:25,layers:[null,null],retirement};
  const held=run(options), direct=run({...options,owned:false});
  assert.equal(held.replay.late_live_reads,0,retirement);
  assert.equal(JSON.stringify(held.events),JSON.stringify(direct.events),retirement);
  assert.equal(held.mark.error,null,retirement);
  assert.equal(held.ack.acknowledged,held.events.length,retirement);
  result[retirement]={events:held.events,gaps:held.batch.ledger_coverage.gaps,
    issue:held.batch.hp_context.find(x=>x.retirement_issue)?.retirement_issue};
}
console.log(JSON.stringify(result));
""")


@pytest.mark.parametrize('case', ['inside', 'notify', 'twice', 'wrapped'])
def test_one_owned_debit_even_with_multiple_callbacks_and_wrappers(cases, case):
    events = cases[case]['events']
    body = commit(events)
    transfer, = body['transfers']
    assert transfer[:4] == [1, 'finish', 25, 0]
    assert transfer[4] == dict(version=1, sequence=1, target_uid='501', target_cid='enemy_flow',
                               endpoints=[[0, 0]] * (2 if case == 'twice' else 1), writer_hp=0)
    assert not cases[case]['gaps']
    hp, parts = atomic_settlement_resolutions(events, 8, 8)
    assert hp == {2: 25} and parts[2].nominal == 65 and parts[2].terminal == 'finished'
    assert parts[2].shield == 0 and parts[2].mitigation == (100, 65)
    assert atomic_settlement_resolutions(events + [events[-1]], 8, 8) == (hp, parts)
    receipts = {e['sequence']: e for e in events}
    assert atomic_settlement_resolutions(events, 8, 8, accepted_sequence=3, receipts=receipts) == ({}, {})
    for stop in range(1, len(events)):
        with pytest.raises(ValueError, match='atomic HP'):
            atomic_settlement_resolutions(events[stop:], 8, 8, baseline_sequence=stop)


@pytest.mark.parametrize('case,reason', [
    ('uid', 'uid'), ('uid_exit', 'uid'), ('cid', 'cid'),
    ('open', 'hp'), ('close', 'hp'), ('return', 'hp'),
])
def test_failed_boundary_identifies_the_field_without_paying_it(cases, case, reason):
    assert cases[case]['issue'] == {'reason': reason, 'hp': 2**-32 if reason == 'hp' else None}
    assert 'issue' not in cases['notify']
    assert 'issue' not in cases['rewrite_restore']


def test_endpoints_are_not_a_claim_about_an_unobservable_interior(cases):
    # Direct store/restore without any setter callback is indistinguishable.
    # It must neither change the prior lethal debit nor add a recovery.
    assert cases['unobserved'] == cases['notify']
    target, = commit(cases['notify']['events'])['targets']
    assert target['total_hp_debit'] == 25 and target['total_hp_heal'] == target['total_maxhp_rebase'] == 0


@pytest.mark.parametrize('case,reason', [
    ('uid', 'retirement_open'), ('uid_exit', 'retirement_close'), ('cid', 'retirement_open'),
    ('open', 'retirement_open'), ('close', 'retirement_close'), ('return', 'retirement_return'),
    ('foreign', 'post_finish_max_hp_setter'), ('nested', 'retirement_order'),
    ('rewrite', 'post_finish_hp_setter'), ('rewrite_restore', 'post_finish_hp_setter'),
    ('concurrent', 'post_finish_hp_setter'), ('after', 'post_finish_max_hp_setter'),
    ('repeat', 'post_finish_repeated'), ('missing_exit', 'retirement_order'),
    ('missing_return', 'retirement_order'), ('bare_order', 'retirement_order'),
    ('fake', 'post_finish_fake_death'), ('reborn', 'post_finish_reborn'),
    ('recycle', 'post_finish_recycled'),
])
def test_first_conflict_blocks_payment_even_if_the_final_hp_is_zero(cases, case, reason):
    events, gaps = cases[case]['events'], cases[case]['gaps']
    target, = commit(events)['targets']
    assert not target['verified'] and gaps['hp.' + reason] == 1
    assert gaps['nominal.hp_unverified'] == 1 and 'nominal.formula_conflict' not in gaps
    hp, parts = atomic_settlement_resolutions(events, 8, 8)
    assert list(hp.values()) == [None]
    assert all(p.nominal is None and p.terminal is None for p in parts.values())


@pytest.mark.parametrize('fault', [
    'empty', 'version', 'uid', 'cid', 'wrong_finish', 'missing', 'open', 'close', 'bool', 'writer',
    'excess', 'trailing', 'other_kind', 'activity', 'duplicate', 'replay',
])
def test_recheck_retirement_before_reduction(cases, fault):
    original = cases['notify']['events']
    events = deepcopy(original)
    body = commit(events)
    transfer, = body['transfers']
    check = transfer[4]
    if fault == 'empty':
        check['endpoints'] = []
    elif fault == 'version':
        check['version'] = True
    elif fault == 'uid':
        check['target_uid'] = '100'
    elif fault == 'cid':
        check['target_cid'] = 'enemy_changed'
    elif fault == 'wrong_finish':
        check['sequence'] = 2
    elif fault == 'missing':
        del check['endpoints']
    elif fault in ('open', 'close', 'bool'):
        check['endpoints'][0][int(fault == 'close')] = False if fault == 'bool' else 2**-32
    elif fault == 'writer':
        check['writer_hp'] = 2**-32
    elif fault == 'excess':
        check['endpoints'] *= 8193
    elif fault == 'trailing':
        check['amount'] = 25
    elif fault == 'other_kind':
        transfer[1] = 'hp'
    elif fault == 'activity':
        # Even with component evidence omitted, the finish is superseded.
        body.update(components=[], component_omitted=1)
        events[-1]['sequence'] = 4
        events.insert(-1, dict(kind='enemy_reborn', target_instance='501', sequence=3))
    elif fault == 'duplicate':
        body['transfers'].append(deepcopy(transfer))
        body['frames'][0]['hp_span'][1] += 1
    else:
        check['endpoints'][0][0] = False
        with pytest.raises(ValueError, match='accepted raw replay changed'):
            atomic_settlement_resolutions(events, 8, 8, accepted_sequence=3,
                                          receipts={e['sequence']: e for e in original})
        return
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)


@pytest.fixture(scope='module')
def nested():
    return node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const output={};
for(const mode of ['other','same','active','unwind','late','reused','failed','thread','released']){
 const {f,source,explicit,apply,writeHp,enemy,spawn,hp}=harness({main:true,hitEvidence:true,shieldExecute:true});
 const context=()=>({threadId:1}), first=enemy('enemy_one',510), target=enemy('enemy_two',511);
 const enter=(unit,actor=source)=>spawn(f.modifier(actor,unit,64,0,1),unit);
 const raw=(unit,val)=>f.write(unit.add(0x40),BigInt(val)<<32n);
 raw(first,100);raw(target,40);
 const parent=enter(first);writeHp(first,90);
 const child=enter(target,explicit);
 const writer=context(),d=context(),n=context();
 const finish=f.callback('OnFinish',f.enemyClass),dirty=f.callback('OnAttributeDirty',f.entity);
 hp.onEnter.call(writer,[target]);raw(target,0);f.write(target.add(0x158),2);
 finish.onEnter.call(d,[target,f.ptr(2)]);finish.onLeave.call(d);
 const same=mode==='same'||mode==='active';
 const nested=mode==='active'?enter(target):null;
 dirty.onEnter.call(n,[target,f.ptr(0),f.ptr(100n<<32n)]);
 if(!nested){
   const peer=enter(same?target:first);
   if(!same)writeHp(first,85);
   apply.onLeave.call(peer);
 }
 if(mode==='failed')raw(target,7);
 if(mode==='unwind')hp.onLeave.call(writer);
 dirty.onLeave.call(n);
 if(nested)apply.onLeave.call(nested);
 if(mode==='late')dirty.onLeave.call(n);
 if(mode==='thread')writer.threadId=2;
 if(mode==='reused')f.write(target.add(0x18),512);
 if(mode!=='released'&&mode!=='unwind')hp.onLeave.call(writer);
 if(mode==='failed')raw(target,0);
 if(mode==='reused')f.write(target.add(0x18),511);
 apply.onLeave.call(child);
 if(mode==='released')hp.onLeave.call(writer);
 writeHp(first,same?80:75);
 apply.onLeave.call(parent);
 const mark=f.mark();
 if(mark.error)throw Error(mark.error);
 output[mode]={events:f.context.rpc.exports.readEvents(0,mark.sequence).events,gaps:mark.ledger_coverage.gaps};
}
console.log(JSON.stringify(output));
""")


@pytest.mark.parametrize('case', ['other', 'same', 'late', 'active', 'unwind', 'reused', 'failed', 'thread', 'released'])
def test_only_the_original_owner_can_close_the_retired_window(nested, case):
    # Target 510 pays 10 before the nested call and another 10 afterwards.
    # A different source owns target 511. A third call may be interleaved.
    events = nested[case]['events']
    body = commit(events)
    hp, parts = atomic_settlement_resolutions(events, 8, 8)
    root, child, peer = (frame['event_sequence'] for frame in body['frames'])
    assert hp[root] == 20
    assert hp[peer] == (0 if case == 'same' else None if case == 'active' else 5)
    if case in ('other', 'same', 'late'):
        # A duplicate leave is discarded by capture admission before reduction.
        assert hp[child] == 40 and parts[child].terminal == 'finished'
        assert len(body['intervals']) == 1 and body['intervals'][0]['total_hp_debit'] == 40
        assert body['transfers'][1][4]['endpoints'] == [[0, 0]]
    else:
        assert hp[child] is None and not body['intervals']
