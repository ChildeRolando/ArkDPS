'use strict';
// Invoke the real producer with an explicit Apply owner at its legal return
// and at deliberately wrong callback leases. Never supply canonical facts.
const vm=require('node:vm');
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const {installOwnedShield}=require('./event_probe_atomic_shield_layers_fixture.js');
const fixed=n=>BigInt(Math.round(n*4294967296));

function run(fault='none',{platform='native_pc',owned=false,main=true}={}){
 const h=harness({platform,main}),{f,source,explicit}=h;
 const target=h.enemy('enemy_binding_root',501),other=h.enemy('enemy_binding_child',502);
 f.write(target.add(0x40),fixed(100));f.write(other.add(0x40),fixed(80));
 const held=owned?installOwnedShield(f,[source,explicit,target,other]):null;
 const apply=f.callback('ApplyModifier',f.entity),output=f.callback('OnAfterOutputDamage',f.entity);
 const mod=f.modifier(source,target,40,0,1),outer={threadId:1};
 const skill=kind=>vm.runInContext("record('char_4082_qiubai',"+JSON.stringify(kind)+",1,time(),"+
  "{method:'Character.OnSkillCastSucceed'},{skill_key:'binding-skill',source_instance_uid:10},301)",f.context);
 skill('skill_start');apply.onEnter.call(outer,[target,mod]);
 h.writeHp(target,70);f.write(mod.add(0x48),fixed(-30));
 f.context.bindingRoot=outer;f.context.bindingFault=fault;
 vm.runInContext(`
  globalThis.bindingAttempts=[];
  const pendingBeforeBindingFault=atomicOutputPendingFrame;
  atomicOutputPendingFrame=function(owner,out,target,identity,type,when){
   const savedMod=out.mod;
   if(bindingFault==='wrong_modifier')out.mod=ptr(0);
   if(bindingFault==='wrong_target')target=ptr(0);
   try{return pendingBeforeBindingFault(owner,out,target,identity,type,when);}finally{out.mod=savedMod;}
  };
  const publishBeforeBindingFault=damageSettlement;
  damageSettlement=function(recipient,target,real,when,options={}){
   if(recipient.modifierScope!==bindingRoot)return publishBeforeBindingFault(recipient,target,real,when,options);
   const saved={tid:bindingRoot.tid,mod:bindingRoot.mod,target:bindingRoot.target,
    nativeSourceInstanceUid:bindingRoot.nativeSourceInstanceUid,sourceCharacterUid:bindingRoot.sourceCharacterUid,
    nativeScopeKey:bindingRoot.nativeScopeKey,atomicFrameId:bindingRoot.atomicFrameId,
    atomicHpReturn:bindingRoot.atomicHpReturn,sourceClass:bindingRoot.settlementAnchor?.sourceClass,
    targetUid:bindingRoot.settlementAnchor?.targetUid};
   let selected=options;
   if(bindingFault==='missing_owner')selected={...options,atomicOwner:null};
   if(bindingFault==='bad_owner')selected={...options,atomicOwner:{}};
   if(bindingFault==='wrong_thread')bindingRoot.tid=2;
   if(bindingFault==='wrong_instance')bindingRoot.nativeSourceInstanceUid=999;
   if(bindingFault==='unknown_actor')bindingRoot.sourceCharacterUid=null;
   if(bindingFault==='wrong_scope')bindingRoot.nativeScopeKey='foreign-scope';
   if(bindingFault==='wrong_frame')bindingRoot.atomicFrameId=999;
   if(bindingFault==='missing_leave')bindingRoot.atomicHpReturn=null;
   if(bindingFault==='wrong_class')bindingRoot.settlementAnchor.sourceClass=ptr(1);
   if(bindingFault==='wrong_uid')bindingRoot.settlementAnchor.targetUid=999;
   let event;
   try{
    event=publishBeforeBindingFault(recipient,target,real,when,selected);
    if(bindingFault==='duplicate')publishBeforeBindingFault(recipient,target,real,when,selected);
    bindingAttempts.push({event:!!event,pending:!!event?.proof?.atomic_hp_pending,sequence:event?.sequence??null});
   }finally{
    for(const key of ['tid','mod','target','nativeSourceInstanceUid','sourceCharacterUid','nativeScopeKey','atomicFrameId','atomicHpReturn'])bindingRoot[key]=saved[key];
    if(bindingRoot.settlementAnchor){bindingRoot.settlementAnchor.sourceClass=saved.sourceClass;bindingRoot.settlementAnchor.targetUid=saved.targetUid;}
   }
   return event;
  };
  const exitBeforeLegacyFault=atomicFrameExit;
  atomicFrameExit=function(scope,end){
   if(scope===bindingRoot){
    if(bindingFault==='legacy_slot_null')scope.settlementRecord=null;
    if(bindingFault==='legacy_slot_replaced')scope.settlementRecord={...scope.settlementRecord,amount:9999};
    if(bindingFault==='canonical_missing'){
     const frame=atomicTransactions.get(atomicTxKey(scope.when,scope.tid))?.frames.get(scope.atomicFrameId);
     if(frame)frame.atomicHpEvent=null;
    }
   }
   return exitBeforeLegacyFault(scope,end);
  };`,f.context);
 const emitOutput=()=>{const call={threadId:1};output.onEnter.call(call,[source,mod]);output.onLeave.call(call);return call;};
 const child=f.modifier(explicit,other,5,0,2),inner={threadId:1};
 apply.onEnter.call(inner,[other,child]);h.writeHp(other,75);f.write(child.add(0x48),fixed(-5));
 const childAttempt=fault==='child_lease_attempt'||fault==='child_lease_then_close';
 if(!childAttempt)apply.onLeave.call(inner);
 if(['output_lease_attempt','child_lease_attempt','output_lease_then_close','child_lease_then_close'].includes(fault))vm.runInContext(`const matchBeforeOutputAttempt=matchOutputSettlement;
  matchOutputSettlement=function(out,owner,source){
   const matched=matchBeforeOutputAttempt(out,owner,source);
   damageSettlement(out,out.target,out.real,out.when,{identity:out.settlementIdentity,type:out.settlementType,atomicOwner:bindingRoot});
   return matched;
  };`,f.context);
 if(childAttempt){
  const call={threadId:1};output.onEnter.call(call,[explicit,child]);output.onLeave.call(call);
  if(fault==='child_lease_then_close')apply.onLeave.call(inner);
 }else emitOutput();
 const open=fault==='child_lease_attempt'||fault==='output_lease_attempt';
 if(!open){
  if(fault==='child_lease_then_close'){
   vm.runInContext('matchOutputSettlement=matchBeforeOutputAttempt;',f.context);emitOutput();
  }
  apply.onLeave.call(outer);skill('skill_end');
 }
 const retained=JSON.parse(vm.runInContext('JSON.stringify(queue.slice())',f.context));
 const attempts=JSON.parse(vm.runInContext('JSON.stringify(bindingAttempts)',f.context));
 const replay=held?.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {fault,platform,main,replay,mark,batch,events:batch.events,retained,attempts,open,
  owner_return_cleared:outer.atomicHpReturn==null};
}
module.exports={run};
