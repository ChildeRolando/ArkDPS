'use strict';
// Real disk ABI: Buff borrows the original Modifier&, Execute owns Snapshot&,
// and _AssignDynamicVar receives a second, by-value Modifier stack copy.
const vm=require('node:vm');
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const {installOwnedShield}=require('./event_probe_atomic_shield_layers_fixture.js');
const fixed=n=>BigInt(Math.round(n*4294967296));
function run(mode='partial',{owned=false,platform='native_pc',main=true,variant=null,hitEvidence=false}={}){
 const h=harness({platform,main,hitEvidence,shieldExecute:mode==='layout'?{badOffset:true}:true}),{f,source,explicit}=h;
 if(mode==='layout')return {mark:f.mark()};
 const lethal=variant==='lethal_positive';
 const target=h.enemy('enemy_copy_shield',501);f.write(target.add(0x40),fixed(lethal?20:100));
 const outer=variant?.startsWith('cross_')?h.enemy('enemy_parent',502):null;
 const held=owned?installOwnedShield(f,[source,explicit,target,...(outer?[outer]:[])],{finishWitnesses:lethal}):null;
 const apply=f.callback('ApplyModifier',f.entity),buffHook=f.callback('OnTakeDamage',f.buffClass);
 if(!main){
  let installed=true;try{f.callback('Execute',f.blockDamage);}catch(e){installed=false;}
  return {mark:f.mark(),execute_installed:installed,replay:held?.finish()};
 }
 const execute=f.callback('Execute',f.blockDamage),assign=f.callback('_AssignDynamicVar',f.blockDamage);
 let parentMod,outerCall;
 if(outer){
  f.write(outer.add(0x40),fixed(60));
  parentMod=f.modifier(source,outer,5,0,2);outerCall={threadId:1};apply.onEnter.call(outerCall,[outer,parentMod]);
 }
 const mod=f.modifier(source,target,40,0,2),root={threadId:1};
 const oracle=hitEvidence?require('./shield_native_branch_oracle.js').executeBlock({
  modifier:{damage_type:2,extra_bits:variant==='rebase_inherited'?fixed(2):0n},
  blackboard:{dynamic:mode==='full'?50:10}}):null;
 if(oracle)f.write(mod.add(0x50),BigInt(oracle.initial.extra));
 apply.onEnter.call(root,[target,mod]);
 const take=variant?f.callback('OnTakeDamage',f.unitClass):null,takeCall={threadId:1};
 if(take)take.onEnter.call(takeCall,[target,mod]);
 const buff=f.alloc(),bb=f.alloc(),array=f.alloc(),node=f.alloc(),snapshot=f.alloc();
 f.write(buff,f.buffClass);f.write(buff.add(0x18),mode==='source_null'?f.ptr(0):source);
 f.write(buff.add(0x20),mode==='source_null'?0:source.add(0x18).readU32());
 f.write(buff.add(0xb8),bb);f.write(buff.add(0x208),f.text('copy_shield'));f.write(buff.add(0x218),700);
 f.write(buff.add(0x27c),mode==='hidden_ui'?0:1);f.write(node,f.blockDamage);
 f.write(node.add(0x18),1);f.write(node.add(0x19),0);f.write(node.add(0x1a),0);
 f.write(bb.add(0x18),1);f.write(bb.add(0x10),array);f.write(array.add(0x20),f.text('dynamic'));
 f.write(array.add(0x28),50);
 const setModifier=(p,value,cancel=0)=>{
  f.write(p,source);f.write(p.add(0x10),target);f.write(p.add(0x30),fixed(value));
  f.write(p.add(0x48),0n);f.write(p.add(0x60),0);f.write(p.add(0x68),2);f.write(p.add(0x70),cancel);
 };
 const snapshotModifier=snapshot.add(0x20);setModifier(snapshotModifier,40);
 if(oracle){
  f.write(snapshotModifier.add(0x50),BigInt(oracle.initial.extra));
  f.write(array.add(0x28),oracle.blackboard_before.dynamic);
 }
 f.write(snapshot.add(0x10),buff);
 if(mode==='snapshot_buff')f.write(snapshot.add(0x10),f.alloc());
 const parent={threadId:1};buffHook.onEnter.call(parent,[buff,mod]);
 const exec={threadId:mode==='thread'?2:1};execute.onEnter.call(exec,[node,bb,f.ptr(0),snapshot]);
 if(mode==='nested_apply'){
  const nested=f.modifier(source,target,10,0,2),inner={threadId:1};
  apply.onEnter.call(inner,[target,nested]);apply.onLeave.call(inner);
 }
 if(mode==='overlap'){
  const inner={threadId:1};execute.onEnter.call(inner,[node,bb,f.ptr(0),snapshot]);execute.onLeave.call(inner);
 }
 if(mode==='nested_buff'){
  const nestedBuff=f.alloc(),nestedBb=f.alloc(),nestedArray=f.alloc(),nestedSnapshot=f.alloc();
  f.write(nestedBuff,f.buffClass);f.write(nestedBuff.add(0x18),source);f.write(nestedBuff.add(0xb8),nestedBb);
  f.write(nestedBuff.add(0x20),source.add(0x18).readU32());
  f.write(nestedBuff.add(0x208),f.text('other_copy_shield'));f.write(nestedBuff.add(0x218),701);f.write(nestedBuff.add(0x27c),1);
  f.write(nestedBb.add(0x18),1);f.write(nestedBb.add(0x10),nestedArray);f.write(nestedArray.add(0x20),f.text('dynamic'));f.write(nestedArray.add(0x28),50);
  f.write(nestedSnapshot.add(0x10),nestedBuff);setModifier(nestedSnapshot.add(0x20),40);
  const nestedParent={threadId:1},nestedCall={threadId:1};buffHook.onEnter.call(nestedParent,[nestedBuff,mod]);
  execute.onEnter.call(nestedCall,[node,nestedBb,f.ptr(0),nestedSnapshot]);
  f.write(nestedArray.add(0x28),40);setModifier(nestedSnapshot.add(0x20),30);execute.onLeave.call(nestedCall);
  setModifier(mod,30);buffHook.onLeave.call(nestedParent);
 }
 const absorbed=oracle?Number(oracle.absorbed_bits)/4294967296:mode==='full'?40:mode==='quantized'?0.1:10;
 const remaining=oracle?Number(oracle.final.value)/4294967296:40-absorbed;
 if(mode!=='no_assign'){
  const copy=f.modifier(source,target,40,0,2),call={threadId:exec.threadId};
  if(oracle)f.write(copy.add(0x50),BigInt(oracle.assign_copy.extra));
  assign.onEnter.call(call,[node,bb,copy,f.ptr(oracle?BigInt(oracle.resource_bits):fixed(50)),f.ptr(fixed(absorbed))]);
  f.write(array.add(0x28),oracle?oracle.blackboard_after.dynamic:Math.fround(50-absorbed));
  if(variant==='rebase_copy_change')f.write(copy.add(0x50),fixed(1));
  assign.onLeave.call(call);
 }else f.write(array.add(0x28),50-absorbed);
 const blockedCancel=variant?.startsWith('number')?4:3;
 setModifier(snapshotModifier,mode==='snapshot_amount'||variant==='number_wrong_amount'?remaining+1:remaining,mode==='full'?blockedCancel:0);
 if(oracle)f.write(snapshotModifier.add(0x50),BigInt(oracle.final.extra));
 if(mode==='snapshot_source'||variant==='number_snapshot_source')f.write(snapshotModifier,explicit);
 if(mode==='node_class')f.write(node,f.entity);
 if(mode==='buff_uid')f.write(buff.add(0x218),701);
 execute.onLeave.call(exec);
 setModifier(mod,mode==='writeback'?remaining+1:remaining,mode==='full'?blockedCancel:0);
 if(oracle)f.write(mod.add(0x50),variant==='rebase_reset'?0n:BigInt(oracle.final.extra));
 if(mode==='buff_source_changed')f.write(buff.add(0x18),explicit);
 if(mode==='missing_clock')vm.runInContext('globalThis.copySavedRead=probeAdapter.captureRead;probeAdapter.captureRead=(role,read)=>{if(role==="clock_close")throw Error("missing Buff close clock");return copySavedRead(role,read);};',f.context);
 if(mode!=='unclosed'&&variant!=='number_missing_return')buffHook.onLeave.call(parent);
 if(mode==='missing_clock')vm.runInContext('probeAdapter.captureRead=copySavedRead;',f.context);
 let hpStart=100;
 if(variant?.startsWith('rebase')){
  const attributes=f.alloc(),cache=f.alloc();
  f.write(target.add(0xb0),attributes);f.write(attributes.add(0x68),cache);
  f.write(cache.add(0x18),1);f.write(cache.add(0x20),0n);
  f.write(cache.add(0x28),fixed(100));f.write(cache.add(0x30),1);
  const dirty=f.callback('OnAttributeDirty',f.entity),dc={threadId:1};
  dirty.onEnter.call(dc,[target,f.ptr(0),f.ptr(fixed(100))]);
  f.write(cache.add(0x28),fixed(70));h.writeHp(target,70);dirty.onLeave.call(dc);
  hpStart=70;
  if(variant==='rebase_chain'||variant==='rebase_chain_gap'){
   for(const next of [100,70,100,70]){
    const adj={threadId:1};
    dirty.onEnter.call(adj,[target,f.ptr(0),f.ptr(fixed(hpStart))]);
    f.write(cache.add(0x28),fixed(next));h.writeHp(target,next);dirty.onLeave.call(adj);
    hpStart=next;
    if(variant==='rebase_chain_gap'&&next===100)h.writeHp(target,100);
   }
  }
  if(variant==='rebase_extra')h.writeHp(target,70);
  if(variant==='rebase_heal')h.writeHp(target,80);
 }
 if(variant==='cross_writer')h.writeHp(target,100);
 if(variant==='cross_change')f.write(target.add(0x40),fixed(99));
 const hp=mode==='full'?0:lethal?20:remaining;
 if(lethal){
  take.onLeave.call(takeCall);
  const writer={threadId:1},death={threadId:1},sibling={threadId:1};
  const setter=f.callback('SetHpInternal',f.entity),finish=f.callback('OnFinish',f.enemyClass);
  setter.onEnter.call(writer,[target]);f.write(target.add(0x40),fixed(0));f.write(target.add(0x158),2);
  finish.onEnter.call(death,[target,f.ptr(2)]);finish.onLeave.call(death);
  apply.onEnter.call(sibling,[target,f.modifier(explicit,target,5,0,2)]);apply.onLeave.call(sibling);
  setter.onLeave.call(writer);f.write(mod.add(0x48),fixed(-hp));
 }else{
  if(hp>0){h.writeHp(target,hpStart-hp);f.write(mod.add(0x48),fixed(-hp));}
  if(take)take.onLeave.call(takeCall);
 }
 if(variant==='rebase_late')f.write(mod.add(0x50),0n);
 // The numeric shield checkpoint is already closed. The enclosing target
 // callback may subsequently alter cancellation or expose legacy outputs.
 if(variant==='late_number')f.write(mod.add(0x70),4);
 if(variant==='late_unknown')f.write(mod.add(0x70),5);
 if(variant==='old_ambiguity'||variant==='single_output'){
  const output=f.callback('OnAfterOutputDamage',f.entity);
  for(const value of variant==='single_output'?[remaining]:[remaining,remaining+1]){
   f.write(mod.add(0x30),fixed(value));
   const call={threadId:1};output.onEnter.call(call,[source,mod]);output.onLeave.call(call);
  }
  f.write(mod.add(0x30),fixed(remaining));
 }
 if(variant==='final_uid')f.write(source.add(0x18),11);
 if(variant==='optional_amount_unavailable')vm.runInContext(`
  const beforeComponentFault=atomicCaptureComponentFacts;
  atomicCaptureComponentFacts=function(frame,ledger,end){
   const beforeFp=fp;
   fp=function(address){
    if(address.equals(frame.scope.mod.add(0x30)))throw Error('unavailable component closing amount');
    return beforeFp(address);
   };
   try{return beforeComponentFault(frame,ledger,end);}finally{fp=beforeFp;}
  };`,f.context);
 apply.onLeave.call(root);
 if(outer){
  h.writeHp(outer,55);f.write(parentMod.add(0x48),fixed(-5));apply.onLeave.call(outerCall);
 }
 const replay=held?.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 const ack=hitEvidence&&batch.events.length===mark.sequence?f.context.rpc.exports.ackEvents(mark.sequence):null;
 return {mode,variant,platform,mark,batch,events:batch.events,replay,ack,
  callback_pipeline:{target:!!take,output_ambiguous:!!root.outputAmbiguous,settlement_ambiguous:!!root.settlementAmbiguous},
  copies_distinct:!mod.equals(snapshotModifier),inputs:{nominal:40,shield:absorbed,hp}};
}
function capacity({count=8192,unicode=false}={}){
 const h=harness({main:true,shieldExecute:true}),{f,source}=h;
 const target=h.enemy('enemy_copy_capacity',501);f.write(target.add(0x40),fixed(100));
 const apply=f.callback('ApplyModifier',f.entity),buffHook=f.callback('OnTakeDamage',f.buffClass),execute=f.callback('Execute',f.blockDamage);
 const nominal=10000,mod=f.modifier(source,target,nominal,0,2),root={threadId:1};apply.onEnter.call(root,[target,mod]);
 const buff=f.alloc(),bb=f.alloc(),array=f.alloc(),node=f.alloc(),snapshot=f.alloc(),copy=snapshot.add(0x20);
 f.write(buff,f.buffClass);f.write(buff.add(0x18),source);f.write(buff.add(0xb8),bb);
 f.write(buff.add(0x208),f.text(unicode?'盾'.repeat(200):'copy_capacity'));f.write(buff.add(0x218),700);f.write(buff.add(0x27c),0);
 f.write(node,f.blockDamage);f.write(bb.add(0x18),1);f.write(bb.add(0x10),array);
 f.write(node.add(0x18),1);f.write(node.add(0x19),0);f.write(node.add(0x1a),0);
 f.write(array.add(0x20),f.text('dynamic'));f.write(array.add(0x28),nominal);f.write(snapshot.add(0x10),buff);
 f.write(copy,source);f.write(copy.add(0x10),target);f.write(copy.add(0x48),0n);
 f.write(copy.add(0x60),0);f.write(copy.add(0x68),2);f.write(copy.add(0x70),0);
 const parent={threadId:1};buffHook.onEnter.call(parent,[buff,mod]);
 for(let index=0;index<count;index++){
  f.write(copy.add(0x30),fixed(nominal-index));
  const call={threadId:1};execute.onEnter.call(call,[node,bb,f.ptr(0),snapshot]);
  f.write(array.add(0x28),nominal-index-1);f.write(copy.add(0x30),fixed(nominal-index-1));
  execute.onLeave.call(call);
 }
 f.write(mod.add(0x30),fixed(nominal-count));buffHook.onLeave.call(parent);
 h.writeHp(target,95);f.write(mod.add(0x48),fixed(-5));apply.onLeave.call(root);
 const mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {mark,batch,events:batch.events};
}
function friendly({owned=false,ownAttack=false}={}){
 const h=harness({main:true,shieldExecute:true,sourceCid:'char_147_shining'}),{f,source,explicit}=h;
 const attacker=ownAttack?source:h.enemy('enemy_shield_attacker',601),target=explicit;
 const held=owned?installOwnedShield(f,[source,explicit,attacker]):null;
 const apply=f.callback('ApplyModifier',f.entity),buffHook=f.callback('OnTakeDamage',f.buffClass),
  execute=f.callback('Execute',f.blockDamage),assign=f.callback('_AssignDynamicVar',f.blockDamage);
 const mod=f.modifier(attacker,target,40,0,1),root={threadId:1};apply.onEnter.call(root,[target,mod]);
 const buff=f.alloc(),bb=f.alloc(),array=f.alloc(),node=f.alloc(),snapshot=f.alloc();
 f.write(buff,f.buffClass);f.write(buff.add(0x18),source);f.write(buff.add(0xb8),bb);f.write(buff.add(0x208),f.text('shining_s_2'));
 f.write(buff.add(0x218),701);f.write(buff.add(0x27c),1);f.write(node,f.blockDamage);
 f.write(node.add(0x18),1);f.write(node.add(0x19),0);f.write(node.add(0x1a),0);
 f.write(bb.add(0x18),1);f.write(bb.add(0x10),array);f.write(array.add(0x20),f.text('dynamic'));f.write(array.add(0x28),50);
 const parent={threadId:1},exec={threadId:1},leaf={threadId:1};buffHook.onEnter.call(parent,[buff,mod]);
 execute.onEnter.call(exec,[node,bb,f.ptr(0),snapshot]);
 const copy=f.modifier(attacker,target,40,0,1);assign.onEnter.call(leaf,[node,bb,copy,f.ptr(fixed(50)),f.ptr(fixed(10))]);
 f.write(array.add(0x28),40);assign.onLeave.call(leaf);execute.onLeave.call(exec);buffHook.onLeave.call(parent);
 f.write(mod.add(0x30),fixed(30));f.write(mod.add(0x48),fixed(-30));apply.onLeave.call(root);
 const replay=held?.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {mark,batch,events:batch.events,replay};
}
// The real action reads one named float slot, passes that input and actual
// absorption as FP args3/4, then writes a float to the dynamic slot. Fixed
// input and incoming-debt output deliberately are not one conserved counter.
function resource(mode='fixed_first',{owned=false,platform='native_pc'}={}){
 const signatures={fp_byref:{fpByRef:true},fp_size:{wrongFpSize:true},fp_name:{wrongFpName:true},fp_namespace:{wrongFpNamespace:true},fp_reference:{notFpValue:true}};
 const h=harness({main:true,platform,shieldExecute:signatures[mode]??true}),{f,source,explicit}=h;
 if(signatures[mode])return {mark:f.mark()};
 const target=h.enemy('enemy_resource_shield',501);f.write(target.add(0x40),fixed(100));
 const held=owned?installOwnedShield(f,[source,explicit,target]):null;
 const apply=f.callback('ApplyModifier',f.entity),buffHook=f.callback('OnTakeDamage',f.buffClass),
  execute=f.callback('Execute',f.blockDamage),assign=f.callback('_AssignDynamicVar',f.blockDamage);
 let nominal=40,steps=[{source:'fixed',before:50,amount:10}];
 if(mode==='dynamic')steps=[{source:'dynamic',before:50,amount:10}];
 if(mode==='fixed_reset'){nominal=100;steps=[{source:'fixed',before:20,amount:20},{source:'fixed',before:30,amount:30}];}
 if(mode==='dynamic_fixed'){nominal=100;steps=[{source:'dynamic',before:50,amount:10},{source:'fixed',before:30,amount:20}];}
 if(mode==='fixed_dynamic'||mode==='mixed_gap'){
  nominal=100;steps=[{source:'fixed',before:50,amount:10},{source:'dynamic',before:mode==='mixed_gap'?39:40,amount:20}];
 }
 if(['debt','debt_no_assign','debt_wrong_output','debt_wrong_ulp'].includes(mode))steps=[{source:'dynamic',before:25,amount:25,debt:true}];
 if(mode==='fixed_debt')steps=[{source:'fixed',before:25,amount:25,debt:true}];
 if(mode==='debt_positive')steps=[{source:'dynamic',before:50,amount:40,debt:true}];
 if(mode==='both_flags')steps=[{source:'dynamic',before:50,amount:10,both:true}];
 if(mode==='large_absorb'||mode==='large_absorb_wrong_ulp'){
  nominal=1000;steps=[{source:'dynamic',before:1000000,amount:599.21875}];
 }
 if(mode==='large_debt'||mode==='large_debt_wrong_ulp'){
  nominal=100000012;steps=[{source:'dynamic',before:25,amount:25,debt:true}];
 }
 if(mode==='negative_input')steps=[{source:'fixed',before:Math.fround(.005),amount:.005,debt:true,input:-.004}];
 if(mode==='overspend_input')steps=[{source:'fixed',before:1,amount:1,input:.995}];
 if(mode==='negative_after')steps=[{source:'fixed',before:1,amount:1}];
 if(mode==='wrong_input')steps=[{source:'fixed',before:50,amount:10,input:49.9}];
 if(mode==='dynamic_missing')steps=[{source:'dynamic',before:50,amount:10}];
 if(mode==='small_reset'){
  nominal=.0078125;steps=[{source:'dynamic',before:.00390625,amount:.001953125,debt:true},
   {source:'dynamic',before:.00390625,amount:.001953125}];
 }
 if(mode==='same_sign_ulp_reset'){
  nominal=100;steps=[{source:'dynamic',before:50,amount:10},
   {source:'dynamic',before:40.000003814697266,amount:10}];
 }
 if(mode==='v1_v2_continuous'||mode==='v1_v2_reset'){
  nominal=100;steps=[{source:'dynamic',before:50,amount:10,noAssign:true},
   {source:'dynamic',before:mode==='v1_v2_reset'?40.000003814697266:40,amount:10}];
 }
 const mod=f.modifier(source,target,nominal,0,2),root={threadId:1};apply.onEnter.call(root,[target,mod]);
 const buff=f.alloc(),bb=f.alloc(),array=f.alloc(),node=f.alloc(),snapshot=f.alloc(),snapshotModifier=snapshot.add(0x20);
 f.write(buff,f.buffClass);f.write(buff.add(0x18),source);f.write(buff.add(0xb8),bb);f.write(buff.add(0x208),f.text('resource_shield'));
 f.write(buff.add(0x218),700);f.write(buff.add(0x27c),0);f.write(node,f.blockDamage);f.write(snapshot.add(0x10),buff);
 f.write(bb.add(0x10),array);const keys=[];
 const slot=(key,value)=>{
  let index=keys.indexOf(key);if(index<0){index=keys.length;keys.push(key);f.write(array.add(0x20+24*index),f.text(key));}
  f.write(array.add(0x28+24*index),Math.fround(value));f.write(bb.add(0x18),keys.length);
 };
 const modifier=(p,value)=>{
  f.write(p,source);f.write(p.add(0x10),target);f.write(p.add(0x30),fixed(value));f.write(p.add(0x48),0n);
  f.write(p.add(0x60),0);f.write(p.add(0x68),2);f.write(p.add(0x70),value===0?3:0);
 };
 // Fixed-only first execution has no dynamic key at all. Other cases can
 // retain an unrelated dynamic output while the value input resets.
 if(!['fixed_first','fixed_debt','fixed_no_assign','dynamic_missing'].includes(mode))slot('dynamic',777);
 let remaining=nominal,total=0;const trace=[];
 const parent={threadId:1};buffHook.onEnter.call(parent,[buff,mod]);
 for(const step of steps){
  const before=Math.fround(step.before),incoming=remaining,amount=Number(fixed(step.amount))/4294967296;
  const input=Number(fixed(step.input??before))/4294967296;
  slot(mode==='dynamic_missing'?'value':step.source==='fixed'?'value':'dynamic',before);
  f.write(node.add(0x18),step.source==='dynamic'?1:0);f.write(node.add(0x19),step.debt?1:0);f.write(node.add(0x1a),step.source==='fixed'||step.both?1:0);
  modifier(snapshotModifier,incoming);const call={threadId:1};execute.onEnter.call(call,[node,bb,f.ptr(0),snapshot]);
  let after=Math.fround(input-(step.debt?incoming:amount));
  if(mode==='debt_wrong_output')after=Math.fround(input-amount);
  if(mode.endsWith('wrong_ulp')){
   const bits=new DataView(new ArrayBuffer(4));bits.setFloat32(0,after,true);bits.setUint32(0,bits.getUint32(0,true)+1,true);after=bits.getFloat32(0,true);
  }
  if(mode==='negative_after')after=-.005;
  const skip=mode==='fixed_no_assign'||mode==='debt_no_assign'||step.noAssign;
  if(!skip){
   const copy=f.modifier(source,target,incoming,0,2),leaf={threadId:1};
   let assignNode=node;if(mode==='different_node_assign'){assignNode=f.alloc();f.write(assignNode,f.blockDamage);}
   assign.onEnter.call(leaf,[assignNode,bb,copy,f.ptr(fixed(input)),f.ptr(fixed(amount))]);
   slot('dynamic',after);assign.onLeave.call(leaf);
  }else slot('dynamic',after);
  remaining=Number(fixed(incoming-amount))/4294967296;total+=amount;modifier(snapshotModifier,remaining);
  if(mode==='mode_changed')f.write(node.add(0x19),1);
  if(mode==='fixed_input_changed')slot('value',before+1);
  execute.onLeave.call(call);trace.push({before,input,incoming,amount,after,source:step.source,debt:!!step.debt,noAssign:!!step.noAssign});
 }
 modifier(mod,remaining);buffHook.onLeave.call(parent);
 f.context.resourceFrameId=root.atomicFrameId;
 const frame=JSON.parse(vm.runInContext('JSON.stringify((()=>{const tx=atomicTransactions.get(atomicTxKey(null,1)),frame=tx.frames.get(resourceFrameId);return {debit:frame.atomicShieldDebit,layers:atomicShieldComponentFacts(frame),issue:frame.shieldComponentIssue??null};})())',f.context));
 const hp=Math.min(30,remaining);if(hp>0){h.writeHp(target,100-hp);f.write(mod.add(0x48),fixed(-hp));}
 apply.onLeave.call(root);
 const replay=held?.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {mode,mark,batch,events:batch.events,replay,frame,trace,inputs:{nominal,shield:total,hp}};
}
module.exports={run,capacity,friendly,resource};
if(require.main===module){
 const result={};
 for(const platform of ['native_pc','mumu'])for(const mode of ['partial','full','quantized','no_assign','hidden_ui','source_null','writeback','snapshot_amount','snapshot_source','snapshot_buff','node_class','buff_uid','buff_source_changed','thread','nested_apply','overlap','nested_buff','missing_clock','unclosed','layout'])
  result[platform+':'+mode]=run(mode,{platform});
 for(const mode of ['partial','full','quantized','no_assign','hidden_ui','source_null','writeback','snapshot_source','snapshot_buff','buff_uid','nested_apply','overlap','nested_buff'])
  result['owned:'+mode]=run(mode,{owned:true});
 result.legacy=run('partial',{main:false});
 result.friendly=friendly();result.owned_friendly=friendly({owned:true});
 result.own_friendly=friendly({ownAttack:true});result.owned_own_friendly=friendly({owned:true,ownAttack:true});
 process.stdout.write(JSON.stringify(result));
}
