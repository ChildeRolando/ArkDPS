"""Only callbacks publishing a business fact can demand a full AutoChess stamp."""

import pytest

from test_atomic_accumulator import node


@pytest.mark.parametrize('phase', [4, 5, 255])
def test_proof_edges_preserve_clocks_but_use_only_the_real_publishers_scope(phase):
    sample = node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const {f,source,apply,enemy,writeHp}=harness({main:true,hitEvidence:true,shieldExecute:true,directFrida:true,markHooks:{arkdpsCollectEnemyHpChanges:false}});
const target=enemy('enemy_scope',501),mod=f.modifier(source,target,40,0,1);
f.write(target.add(0x40),50n<<32n);
require('node:vm').runInContext(`
 globalThis.calls=[];
 const readStamp=probeAdapter.stampClock;
 probeAdapter.stampClock=function(x){readStamp.call(this,x);calls.push(x.native_autochess_scope?.phase)};
`,f.context);
const take=f.callback('OnTakeDamage',f.unitClass),out=f.callback('OnAfterOutputDamage',f.entity);
const a={threadId:1},b={threadId:1},c={threadId:1};
apply.onEnter.call(a,[target,mod]);
take.onEnter.call(b,[target,mod]);
writeHp(target,10);
const start=f.context.calls.length, clock=f.context;
const stamps=()=>require('node:vm').runInContext('damageSettlementClock',clock);
const beforeTake=stamps();
take.onLeave.call(b);
const afterTake=stamps();
f.write(mod.add(0x48),-40n<<32n);
out.onEnter.call(c,[source,mod]);
const beforeOutput=stamps();
out.onLeave.call(c);
const afterOutput=stamps();
const end=f.context.calls.length;
f.write(f.machine.add(0x5c),PHASE);
apply.onLeave.call(a);
const closed=f.context.calls.slice();
const m=f.mark(),ev=f.context.rpc.exports.readEvents(0,m.sequence).events;
console.log(JSON.stringify({start,end,clocks:[afterTake!==beforeTake,afterOutput!==beforeOutput],closed,error:m.error,events:ev.map(e=>[e.kind,e.native_autochess_scope?.phase,e.native_autochess_scope?.status]),active:m.active}));
""".replace("PHASE", str(phase)))
    assert sample['clocks'] == [True, True]
    assert sample['active'] == 0
    assert sample['start'] == sample['end'] == 1
    assert sample['closed'][0] == 4
    if phase == 4:
        assert sample['closed'] == [4, 4]
        assert not sample['error']
        assert sample['events'] == [
            ['damage_settlement', 4, 'available'], ['atomic_hp_commit', 4, 'available'],
        ]
    else:
        assert sample['closed'][1] == (5 if phase == 5 else None)
        assert sample['error'] == 'atomic HP root crossed its clock or scope'
        assert sample['events'] == []
