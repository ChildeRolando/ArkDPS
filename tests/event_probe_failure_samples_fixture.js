// Bounded diagnostic copies exercise the actual runtime helper without reads.
const assert=require('node:assert/strict');
const vm=require('node:vm');
const path=require('node:path');
const {fixture}=require('./native_pc_frida_probe_fixture.js');
// Only the retired writer creates these samples. The Python reader stays current.
const writer=process.env.ARKDPS_PROBE_FIXTURE_ROOT ?? path.join(__dirname,'..');
const f=fixture({settlement:true,sourcePath:path.join(writer,'event_probe_native_pc.js')});
const result=vm.runInContext(`(()=>{
 const scope={source:'char_test',sourceCharacterUid:301,name:'Entity.ApplyModifier',
  targetHit:{hpBefore:50},settlementObservedHp:{hp_before:50,hp_after:11,real_delta:-40},
  settlementFailureCheckpoint:{nativeAmount:40,cancel:0},targetCommitRejected:true,
  settlementAnchor:{identity:{target:'enemy_test',target_uid:'12',target_instance:'0x123'}},
  mod:{readPointer(){throw new Error('diagnostic performed native read');}}};
 const when={frame:30,game_time:1,settlementScope:damageSettlementScope};
 captureSettlementFailureSample(scope,when,'first rejection');
 const first=damageSettlementQuality();
 scope.settlementObservedHp.hp_after=999;
 for(let n=0;n<50;n++)captureSettlementFailureSample(scope,when,'first rejection');
 const repeated=damageSettlementQuality();
 for(let n=0;n<100;n++)captureSettlementFailureSample({...scope,source:'char_'+n},when,'other rejection');
 const bounded=damageSettlementQuality();
 resetDamageSettlementScope();
 return {first,repeated,bounded,reset:damageSettlementQuality()};
})()`,f.context);
assert.equal(result.first.damage_settlement_failure_samples.length,1);
assert.equal(result.repeated.damage_settlement_failure_samples.length,1);
assert.equal(result.repeated.damage_settlement_failure_samples[0].hp_after,11);
assert.equal(result.bounded.damage_settlement_failure_samples.length,16);
assert.equal(result.reset.damage_settlement_failure_samples.length,0);
// Loading the native journal enables the producer's shared diagnostic path.
// The alternative transport above must keep the same first-only evidence.
vm.runInContext(require('node:fs').readFileSync(
 path.join(writer,'native_pc','native_event_runtime','publication.js'),'utf8'),f.context);
const shared=vm.runInContext(`(()=>{
 const scope={source:'char_test',targetHit:{hpBefore:10},settlementObservedHp:{hp_after:1}};
 const note=reason=>captureSettlementFailureSample(scope,{frame:20,game_time:2,
  settlementScope:damageSettlementScope,native_autochess_scope:{scope_key:'A',round:3}},reason);
 const list=()=>damageSettlementQuality().damage_settlement_failure_samples;
 note('one');
 const initial=list();
 note('one');
 const repeated=list();
 note('two');
 const more=list();
 resetDamageSettlementScope();
 const empty=list();
 note('next battle');
 const next=list();
 return {initial,repeated,more,empty,next};
})()`,f.context);
assert(Object.isFrozen(shared.initial)&&Object.isFrozen(shared.initial[0].native_autochess_scope));
assert.equal(shared.initial,shared.repeated);
assert.equal(shared.initial.length,1);
assert.equal(shared.more.length,2);
assert.equal(shared.empty.length,0);
assert.equal(shared.next.length,1);
assert.notEqual(shared.next,shared.initial);
assert.equal(shared.next[0].reason,'next battle');
assert.equal(shared.initial[0].reason,'one');
process.stdout.write(JSON.stringify(result.bounded));
