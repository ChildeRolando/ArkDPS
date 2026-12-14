'use strict';
// Genuine SetHpInternal -> Enemy.OnFinish nesting. The final writer is still
// active when OnFinish sees HP zero; lifecycle can retire it before onLeave.
const {harness,shadowHits}=require('./event_probe_atomic_ledger_fixture.js');
const vm=require('node:vm');
const fixed=x=>BigInt(Math.round(x*4294967296));
function run({platform='native_pc',owned=false,wire=true,main=false,fault=null,direct=false,repeat=false,recycle=false,postFinish=null,afterReturn=null,nativePcLayout}={}){
 const {f,source,explicit,enemy}=harness({platform,wire,main,nativePcLayout});
 const target=enemy('enemy_9029_acfnc_2',501);
 const other=afterReturn==='unrelated_recycle'?enemy('enemy_9017_achunt',502):null;
 f.write(target.add(0x40),fixed(1261.131514661247));
 const held=owned?require('./interleaved_parent_owned_callbacks.js').install(f,
  [source,explicit,target,...(other?[other]:[])],{hpWriters:true,finishWitnesses:true}):null;
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback(direct?'SetHpInternalDirectly':'SetHpInternal',f.entity),
  finish=f.callback(postFinish==='fake_death'?'DoFakeDeath':'OnFinish',f.enemyClass);
 const parent=f.modifier(source,target,1500,0,1),child=f.modifier(explicit,target,344.22299949172884,0,3);
 const outer={threadId:1},nested={threadId:1},first={threadId:1},last={threadId:1},death={threadId:1};
 apply.onEnter.call(outer,[target,parent]);
 apply.onEnter.call(nested,[target,child]);hp.onEnter.call(first,[target]);
 f.write(target.add(0x40),fixed(916.9085151695181));f.write(child.add(0x48),fixed(-344.22299949172884));
 hp.onLeave.call(first);apply.onLeave.call(nested);
 const childSequence=f.mark().sequence;
 // Early read/ACK cannot lose the later root's final shadow receipt.
 const early=f.context.rpc.exports.readEvents(0,childSequence);
 if(!main)f.context.rpc.exports.ackEvents(childSequence);
 const attribute={threadId:1};
 const dirty=fault==='attribute'?f.callback('OnAttributeDirty',f.entity):null;
 if(dirty)dirty.onEnter.call(attribute,[target,f.ptr(0),f.ptr(fixed(1500))]);
 if(fault!=='no_writer')hp.onEnter.call(last,[target]);
 f.write(target.add(0x40),fixed(0));f.write(parent.add(0x48),fixed(-916.9085151695181));
 f.write(target.add(0x158),2);
 if(fault==='uid')f.write(target.add(0x18),502);
 if(fault==='target_id')f.write(target.add(0x148),f.managedString('enemy_changed'));
 if(fault==='clock')f.clock(31,fixed(1));
 if(fault==='thread')death.threadId=2;
 if(fault==='prior_superseded')vm.runInContext('enemyHpWrites.values().next().value.superseded=true',f.context);
 if(fault==='nonzero_finish')f.write(target.add(0x40),fixed(10));
 const intervening={threadId:1};
 if(fault==='owner'){
  const alias=f.modifier(explicit,target,1,0,3);
  apply.onEnter.call(intervening,[target,alias]);
 }
 if(fault==='fake_death'){
  // A nonzero fake-death snapshot cannot close the writer. A later zero
  // OnFinish must still refuse that already superseded write.
  f.write(target.add(0x40),fixed(10));
  const fake=f.callback('DoFakeDeath',f.enemyClass),call={threadId:1};
  fake.onEnter.call(call,[target,f.ptr(0)]);fake.onLeave.call(call);
  f.write(target.add(0x40),fixed(0));
 }
 finish.onEnter.call(death,[target,f.ptr(2)]);
 if(postFinish){
  // OnFinish can trigger another modifier before the original HP setter
  // returns. The child enters at the observed terminal HP and spends none.
  const callback={threadId:postFinish==='thread'?2:1};
  const followup=f.modifier(explicit,target,1,0,2);
  const fakeDeath=()=>{
   const hook=f.callback('DoFakeDeath',f.enemyClass),call={threadId:1};
   hook.onEnter.call(call,[target,f.ptr(0)]);
   hook.onLeave.call(call);
  };
  if(postFinish==='fake_after_finish')fakeDeath();
  if(postFinish==='uid')f.write(target.add(0x18),502);
  if(postFinish==='nonzero')f.write(target.add(0x40),fixed(1));
  apply.onEnter.call(callback,[target,followup]);
  if(['setter','setter_then_fake_death','rebase'].includes(postFinish)){
   const setter=postFinish==='rebase'?f.callback('OnAttributeDirty',f.entity):hp;
   const write={threadId:1};
   setter.onEnter.call(write,[target,f.ptr(0),f.ptr(fixed(1500))]);
   setter.onLeave.call(write);
  }
  if(postFinish==='leave_nonzero')f.write(target.add(0x40),fixed(1));
  if(postFinish==='leave_uid')f.write(target.add(0x18),502);
  apply.onLeave.call(callback);
  if(postFinish==='leave_nonzero')f.write(target.add(0x40),fixed(0));
  if(postFinish==='leave_uid')f.write(target.add(0x18),501);
  if(['fake_after_child','setter_then_fake_death'].includes(postFinish))fakeDeath();
  if(postFinish==='uid')f.write(target.add(0x18),501);
  if(postFinish==='nonzero')f.write(target.add(0x40),fixed(0));
 }
 if(repeat){const again={threadId:1};finish.onEnter.call(again,[target,f.ptr(2)]);finish.onLeave.call(again);}
 if(recycle){
  // The pool can erase an instance during OnFinish, before the HP setter
  // returns. OnRecycle removes the borrowed writer from the old lifecycle.
  const pool=f.callback('OnRecycle',f.bObject);pool.onEnter.call({threadId:1},[target]);
  f.write(target.add(0x18),502);f.write(target.add(0x40),fixed(777));
 }
 finish.onLeave.call(death);
 if(fault==='uid'||recycle)f.write(target.add(0x18),501);
 if(fault==='target_id')f.write(target.add(0x148),f.managedString('enemy_9029_acfnc_2'));
 if(fault==='clock')f.clock(30,fixed(1));
 if(fault==='nonzero_finish'||recycle)f.write(target.add(0x40),fixed(0));
 if(fault==='owner')apply.onLeave.call(intervening);
 if(fault!=='no_writer')hp.onLeave.call(last);
 if(dirty)dirty.onLeave.call(attribute);
 if(afterReturn){
  if(['repeat_finish','invalid_finish_reason','fake_death','setter_then_fake_death','reborn'].includes(afterReturn)){
   if(afterReturn==='setter_then_fake_death'){
    const write={threadId:1};
    hp.onEnter.call(write,[target]);hp.onLeave.call(write);
   }
   const hook=afterReturn==='reborn'?f.callback('DoReborn',f.enemyClass):
    afterReturn.includes('finish')?finish:f.callback('DoFakeDeath',f.enemyClass);
   const call={threadId:1};
   hook.onEnter.call(call,[target,f.ptr(afterReturn==='invalid_finish_reason'?3:2)]);hook.onLeave.call(call);
  }else if(['recycle','unrelated_recycle'].includes(afterReturn)){
   const hook=f.callback('OnRecycle',f.bObject);
   hook.onEnter.call({threadId:1},[other??target]);
  }else if(afterReturn==='restore_zero'){
   for(const value of [1,0]){
    const write={threadId:1};
    hp.onEnter.call(write,[target]);
    f.write(target.add(0x40),fixed(value));
    hp.onLeave.call(write);
   }
  }else if(afterReturn.startsWith('child_')){
   const call={threadId:1},modifier=f.modifier(explicit,target,1,0,2);
   if(afterReturn==='child_entry_nonzero')f.write(target.add(0x40),fixed(1));
   apply.onEnter.call(call,[target,modifier]);
   f.write(target.add(0x40),fixed(afterReturn==='child_exit_nonzero'?1:0));
   apply.onLeave.call(call);
   f.write(target.add(0x40),fixed(0));
  }else if(afterReturn==='root_exit_nonzero'){
   // Residual arithmetic alone accepts this sub-tolerance HP difference.
   f.write(target.add(0x40),fixed(0.01));
  }else{
   const setter=afterReturn==='rebase'?f.callback('OnAttributeDirty',f.entity):hp;
   const write={threadId:afterReturn==='foreign_setter'?2:1};
   setter.onEnter.call(write,[target,f.ptr(0),f.ptr(fixed(1500))]);setter.onLeave.call(write);
  }
 }
 apply.onLeave.call(outer);
 const replay=held?.finish();
 const mark=f.mark(),batch=f.context.rpc.exports.readEvents(childSequence,mark.sequence);
 const notes=batch.hp_context.filter(n=>n.kind==='atomic_settlement_shadow');
 const counts=JSON.parse(vm.runInContext('JSON.stringify(atomicLedgerQuality())',f.context));
 const events=main?f.context.rpc.exports.readEvents(0,mark.sequence).events:[...early.events,...batch.events];
 return {platform,owned,replay,mark,notes,events,childSequence,
   legacyUnchanged:batch.events.every(e=>!('atomic_settlement' in e)),counts};
}
function crossTargetFinish(nativePcLayout,intervalCase=null,
 {platform='native_pc',owned=platform==='native_pc',legacySibling=false,skill=false,zeroChild=true}={}){
 const {f,source,explicit,enemy}=harness({main:true,
  nativePcLayout:platform==='native_pc'?nativePcLayout:undefined,platform});
 const a=enemy('enemy_9029_acfnc_2',501),b=enemy('enemy_9017_achunt',502);
 f.write(a.add(0x40),fixed(100));f.write(b.add(0x40),fixed(intervalCase?120:80));
 const held=owned?require('./interleaved_parent_owned_callbacks.js').install(f,[source,explicit,a,b],
  {hpWriters:true,finishWitnesses:true}):null;
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity),
  finish=f.callback('OnFinish',f.enemyClass);
 const parent=f.modifier(source,a,30,0,1),child=f.modifier(explicit,b,80,0,2),
  zero=f.modifier(source,b,1,0,2);
 const outer={threadId:1},nested={threadId:1},followup={threadId:1},first={threadId:1},
  last={threadId:1},death={threadId:1};
 apply.onEnter.call(outer,[a,parent]);hp.onEnter.call(first,[a]);
 f.write(a.add(0x40),fixed(70));f.write(parent.add(0x48),fixed(-30));hp.onLeave.call(first);
 if(intervalCase){
  // Preserve the earlier same-target sibling outside the lethal child. Its
  // observed debit belongs to the root ledger but not the later interval.
  const sibling=f.modifier(explicit,b,40,0,2),call={threadId:1},write={threadId:1};
  apply.onEnter.call(call,[b,sibling]);
  if(legacySibling){
   const take=f.callback('OnTakeDamage',f.unitClass),targetCallback={threadId:1};
   take.onEnter.call(targetCallback,[b,sibling,f.ptr(0)]);take.onLeave.call(targetCallback);
  }
  hp.onEnter.call(write,[b]);
  f.write(b.add(0x40),fixed(80));f.write(sibling.add(0x48),fixed(-40));
  hp.onLeave.call(write);apply.onLeave.call(call);
 }
 // Insert explicit synthetic skill transitions through the real producer
 // journal. The interval's damage hit belongs between these events even
 // though its root receipt is published later.
 const skillEvent=kind=>vm.runInContext(
  "record('char_1040_blaze2',"+JSON.stringify(kind)+",1,time(),"+
  "{method:'Character.OnSkillCastSucceed'},{skill_key:'fixture-skill',source_instance_uid:11},101)",f.context);
 if(skill)skillEvent('skill_start');
 const openUntrackedModifier=threadId=>{
  // Type 4 still occupies the raw target stack, but receives no atomic frame.
  const call={threadId};
  apply.onEnter.call(call,[b,f.modifier(source,b,0,0,4)]);
  if(call.atomicFrameId!==undefined||!call.target?.equals(b))
   throw new Error('expected an untracked ApplyModifier for the lethal target');
  return call;
 };
 let wrapper=intervalCase==='untracked_same_target_parent'?openUntrackedModifier(1):null;
 apply.onEnter.call(nested,[b,child]);
 if(intervalCase==='untracked_foreign_overlap')wrapper=openUntrackedModifier(2);
 if(intervalCase==='recycle_before_finish'){
  // Keep the object's fixture identity stable to test that the lifecycle
  // edge itself rejects the interval, even before its first writer.
  const recycle=f.callback('OnRecycle',f.bObject);
  recycle.onEnter.call({threadId:1},[b]);
 }
 if(intervalCase==='entry_before_finish'){
  // Admit a new birth on the same target address and UID while its interval
  // is open. Only the actual queued entry distinguishes this lifecycle.
  const born=f.callback('Born',f.bObject),birth={threadId:1};
  f.write(b.add(0x25),0);
  f.write(b.add(vm.runInContext('enemyTileOffset',f.context)),f.alloc());
  born.onEnter.call(birth,[b]);f.write(b.add(0x25),1);born.onLeave.call(birth);
 }
 hp.onEnter.call(last,[b]);
 f.write(b.add(0x40),fixed(0));f.write(child.add(0x48),fixed(-80));f.write(b.add(0x158),2);
 finish.onEnter.call(death,[b,f.ptr(2)]);
 if(zeroChild){apply.onEnter.call(followup,[b,zero]);apply.onLeave.call(followup);}
 finish.onLeave.call(death);hp.onLeave.call(last);
 if(intervalCase==='descendant_event'){
  // This later same-target descendant is at zero HP, outside the setter's
  // in-flight zero witness. Its inconsistent native delta retains a normal
  // unverified settlement event without moving HP or opening another writer.
  const modifier=f.modifier(source,b,1,0,2),call={threadId:1};
  apply.onEnter.call(call,[b,modifier]);
  f.write(modifier.add(0x48),fixed(-1));
  apply.onLeave.call(call);
 }
 if(intervalCase==='inside_setter'){
  for(const value of [1,0]){
   const write={threadId:1};
   hp.onEnter.call(write,[b]);f.write(b.add(0x40),fixed(value));hp.onLeave.call(write);
  }
 }
 if(intervalCase==='leave_nonzero')f.write(b.add(0x40),fixed(1));
 if(intervalCase==='leave_uid')f.write(b.add(0x18),503);
 apply.onLeave.call(nested);
 if(skill)skillEvent('skill_end');
 if(wrapper)apply.onLeave.call(wrapper);
 if(intervalCase==='leave_nonzero')f.write(b.add(0x40),fixed(0));
 if(intervalCase==='leave_uid')f.write(b.add(0x18),502);
 // The existing plan cannot observe B at A's exit. A valid child interval
 // remains valid while this later change prevents treating it as root closure.
 if(intervalCase==='after_child')f.write(b.add(0x40),fixed(123));
 apply.onLeave.call(outer);
 const replay=held?.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {replay,mark,batch,events:batch.events,notes:batch.hp_context.filter(n=>n.kind==='atomic_settlement_shadow')};
}
function crossTargetDirect(nativePcLayout,intervalCase='valid',
 {platform='native_pc',owned=platform==='native_pc',legacy=false,skill=true}={}){
 const {f,source,explicit,enemy}=harness({main:true,
  nativePcLayout:platform==='native_pc'?nativePcLayout:undefined,platform});
 const a=enemy('enemy_9029_acfnc_2',501),b=enemy('enemy_9017_achunt',502);
 f.write(a.add(0x40),fixed(100));f.write(b.add(0x40),fixed(120));
 const held=owned?require('./interleaved_parent_owned_callbacks.js').install(f,[source,explicit,a,b],
  {hpWriters:true,finishWitnesses:true}):null;
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity);
 const parent=f.modifier(source,a,30,0,1),child=f.modifier(explicit,b,40,0,2);
 const outer={threadId:1},nested={threadId:1},first={threadId:1},last={threadId:1};
 const originalClass=b.readPointer();
 apply.onEnter.call(outer,[a,parent]);hp.onEnter.call(first,[a]);
 f.write(a.add(0x40),fixed(70));f.write(parent.add(0x48),fixed(-30));hp.onLeave.call(first);
 const skillEvent=kind=>vm.runInContext(
  "record('char_1040_blaze2',"+JSON.stringify(kind)+",1,time(),"+
  "{method:'Character.OnSkillCastSucceed'},{skill_key:'direct-fixture-skill',source_instance_uid:11},101)",f.context);
 if(skill)skillEvent('skill_start');
 apply.onEnter.call(nested,[b,child]);
 if(legacy){
  const take=f.callback('OnTakeDamage',f.unitClass),call={threadId:1};
  take.onEnter.call(call,[b,child,f.ptr(0)]);take.onLeave.call(call);
 }
 hp.onEnter.call(last,[b]);
 f.write(b.add(0x40),fixed(80));f.write(child.add(0x48),fixed(-40));hp.onLeave.call(last);
 if(intervalCase==='same_target_child'){
  const call={threadId:1},modifier=f.modifier(source,b,1,0,2);
  apply.onEnter.call(call,[b,modifier]);apply.onLeave.call(call);
 }
 if(['extra_writer','heal','foreign_writer'].includes(intervalCase)){
  const call={threadId:intervalCase==='foreign_writer'?2:1};
  hp.onEnter.call(call,[b]);
  if(intervalCase==='heal')f.write(b.add(0x40),fixed(90));
  hp.onLeave.call(call);
 }
 if(intervalCase==='rebase'){
  const dirty=f.callback('OnAttributeDirty',f.entity),call={threadId:1};
  dirty.onEnter.call(call,[b,f.ptr(0),f.ptr(fixed(5000))]);dirty.onLeave.call(call);
 }
 if(['recycle','reborn','fake_death'].includes(intervalCase)){
  const hook=intervalCase==='recycle'?f.callback('OnRecycle',f.bObject):
   f.callback(intervalCase==='reborn'?'DoReborn':'DoFakeDeath',f.enemyClass),call={threadId:1};
  hook.onEnter.call(call,[b,f.ptr(2)]);hook.onLeave?.call(call);
 }
 if(intervalCase==='entry'){
  const born=f.callback('Born',f.bObject),call={threadId:1};
  f.write(b.add(0x25),0);
  f.write(b.add(vm.runInContext('enemyTileOffset',f.context)),f.alloc());
  born.onEnter.call(call,[b]);f.write(b.add(0x25),1);born.onLeave.call(call);
 }
 if(intervalCase==='leave_uid')f.write(b.add(0x18),503);
 if(intervalCase==='leave_class')f.write(b,f.entity);
 if(intervalCase==='leave_cid')f.write(b.add(0x148),f.managedString('enemy_changed'));
 if(intervalCase==='leave_clock')f.clock(31,fixed(1));
 if(intervalCase==='leave_hp')f.write(b.add(0x40),fixed(81));
 apply.onLeave.call(nested);
 if(intervalCase==='leave_uid')f.write(b.add(0x18),502);
 if(intervalCase==='leave_class')f.write(b,originalClass);
 if(intervalCase==='leave_cid')f.write(b.add(0x148),f.managedString('enemy_9017_achunt'));
 if(intervalCase==='leave_clock')f.clock(30,fixed(1));
 if(skill)skillEvent('skill_end');
 if(intervalCase==='after_child')f.write(b.add(0x40),fixed(123));
 apply.onLeave.call(outer);
 const replay=held?.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {replay,mark,batch,events:batch.events,notes:batch.hp_context.filter(n=>n.kind==='atomic_settlement_shadow')};
}
module.exports={run,crossTargetFinish,crossTargetDirect};
if(require.main===module){
 const reports={};
 for(const platform of ['native_pc','mumu']){
  reports[platform]={valid:run({platform}),repeated:run({platform,repeat:true}),direct:run({platform,direct:true}),
   recycle:run({platform,recycle:true}),off:run({platform,wire:false}),
   invalid:Object.fromEntries(['uid','target_id','clock','thread','prior_superseded','nonzero_finish','no_writer','owner','fake_death','attribute']
    .map(fault=>[fault,run({platform,fault})]))};
 }
 reports.owned=run({owned:true});
 reports.postFinish={
  native_pc:run({postFinish:'zero'}),mumu:run({platform:'mumu',postFinish:'zero'}),
  direct:run({direct:true,postFinish:'zero'}),off:run({wire:false,postFinish:'zero'}),
  owned:run({owned:true,main:true,postFinish:'zero'}),
  ...(process.argv[2]?{owned_pc_2801:run({owned:true,main:true,postFinish:'zero',nativePcLayout:JSON.parse(process.argv[2])})}:{}),
  invalid:Object.fromEntries(['thread','uid','nonzero','setter','rebase','fake_death','fake_after_finish',
   'fake_after_child','setter_then_fake_death']
   .map(fault=>[fault,run({main:true,postFinish:fault})])),
 };
 reports.postFinishBadExit=Object.fromEntries(['leave_nonzero','leave_uid'].map(fault=>[fault,
  run({main:true,owned:true,postFinish:fault,nativePcLayout:process.argv[2]?JSON.parse(process.argv[2]):undefined})]));
 reports.afterReturn=Object.fromEntries([
  'repeat_finish','invalid_finish_reason','fake_death','reborn','recycle','unrelated_recycle',
  'setter','foreign_setter','rebase','setter_then_fake_death','restore_zero',
  'child_entry_nonzero','child_exit_nonzero','child_zero','root_exit_nonzero',
 ].map(afterReturn=>[afterReturn,
  run({main:true,owned:true,postFinish:'zero',afterReturn,nativePcLayout:process.argv[2]?JSON.parse(process.argv[2]):undefined})]));
 reports.crossTarget=crossTargetFinish(process.argv[2]?JSON.parse(process.argv[2]):undefined);
 reports.crossTargetIntervals=Object.fromEntries([
  'valid','after_child','leave_nonzero','leave_uid','inside_setter',
  'untracked_same_target_parent','recycle_before_finish','untracked_foreign_overlap',
  'entry_before_finish','descendant_event',
 ].map(intervalCase=>[intervalCase,
  crossTargetFinish(process.argv[2]?JSON.parse(process.argv[2]):undefined,intervalCase)]));
 console.log(JSON.stringify(reports));
}
