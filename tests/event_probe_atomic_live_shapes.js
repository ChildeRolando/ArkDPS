'use strict';
// Reconstructed HP flows with recorded public actor IDs and amounts. These are
// not claims to recover the live native call stack from per-hit diagnostics.
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const fixed=x=>BigInt(Math.round(x*4294967296));
function run({scenario,platform='native_pc',owned=false,wire=true,main=false,missingClosingWrite=false}={}){
 const gravel=scenario==='gravel',sourceCid=gravel?'char_237_gravel':'char_4010_etlchi';
 const {f,source,explicit,enemy}=harness({platform,wire,main,sourceCid,explicitCid:'char_4064_mlynar'});
 const before=gravel?1555:1483.1479094619863;
 const target=enemy(gravel?'enemy_1138_tumor':'enemy_1320_wdrrl_2',501);
 f.write(target.add(0x40),fixed(before));
 const attributes=f.alloc(),cache=f.alloc(),maxBefore=2000;
 if(!gravel){
  f.write(target.add(0xb0),attributes);f.write(attributes.add(0x68),cache);
  f.write(cache.add(0x18),1);f.write(cache.add(0x20),0n);
  f.write(cache.add(0x28),fixed(maxBefore));f.write(cache.add(0x30),1);
 }
 const held=owned?require('./interleaved_parent_owned_callbacks.js').install(f,[source,explicit,target],{hpWriters:true,finishWitnesses:true}):null;
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity);
 const write=value=>{const c={threadId:1};hp.onEnter.call(c,[target]);f.write(target.add(0x40),fixed(value));hp.onLeave.call(c);};
 const parentAmount=gravel?387.36101100454107:497.17000552266836;
 const mod=f.modifier(source,target,gravel?922.3500084578991:parentAmount,0,1),outer={threadId:1};
 apply.onEnter.call(outer,[target,mod]);
 if(gravel){
  const remaining=1167.638988995459,child=f.modifier(explicit,target,remaining,0,3),nested={threadId:1},last={threadId:1};
  write(remaining);f.write(mod.add(0x48),fixed(-parentAmount));
  apply.onEnter.call(nested,[target,child]);hp.onEnter.call(last,[target]);
  f.write(target.add(0x40),fixed(0));f.write(child.add(0x48),fixed(-remaining));f.write(target.add(0x158),2);
  const finish=f.callback('OnFinish',f.enemyClass),death={threadId:1};
  finish.onEnter.call(death,[target,f.ptr(2)]);finish.onLeave.call(death);
  hp.onLeave.call(last);apply.onLeave.call(nested);
 }else{
  const adjusted=before-5.167764942161739,maxAfter=maxBefore*adjusted/before;
  const dirty=f.callback('OnAttributeDirty',f.entity),attribute={threadId:1};
  dirty.onEnter.call(attribute,[target,f.ptr(0),f.ptr(fixed(maxAfter))]);
  f.write(cache.add(0x28),fixed(maxAfter));write(adjusted);dirty.onLeave.call(attribute);
  // Unchanged setters still participate; only actual delta is damage.
  write(adjusted);write(980.8101389971562);write(980.8101389971562);
  f.write(mod.add(0x48),fixed(-parentAmount));
 }
 if(missingClosingWrite)f.write(target.add(0x40),fixed((gravel?0:980.8101389971562)+50));
 apply.onLeave.call(outer);
 const replay=held?.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {events:batch.events,notes:batch.hp_context.filter(n=>n.kind==='atomic_settlement_shadow'),replay,
  ...(main?{batch,mark}:{})};
}
module.exports={run};
if(require.main===module){const out={};for(const scenario of ['gravel','etlchi'])out[scenario]={
 native:run({scenario}),android:run({scenario,platform:'mumu'}),owned:run({scenario,owned:true}),
 off:run({scenario,wire:false}),missing:run({scenario,owned:true,missingClosingWrite:true})};console.log(JSON.stringify(out));}
