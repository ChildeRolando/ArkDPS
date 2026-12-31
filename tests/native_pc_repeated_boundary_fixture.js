'use strict';
// Two actual playing transitions share the production event store and ACK.
const assert=require('node:assert/strict');
const {harness}=require('./event_probe_atomic_ledger_fixture');
const fixed=n=>BigInt(Math.round(n*4294967296));
function run(fault=null,platform='native_pc'){
 const markHooks=platform==='mumu'?{__androidArm64Worker:true,arkdpsAndroidBattleLayout:{
   native:16,nativeOwner:40,logger:224,loggerOwner:24,stats:48,level:352,state:552,
   levelId:24,characterData:0x538,enemyTile:0x360}}:{};
 const {f}=harness({platform,main:true,hitEvidence:true,markHooks});
 const state=f.callback('set_state',f.controllerClass),apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity);
 const mark=()=>f.context.rpc.exports.mark();
 let level=f.level;
 function hit(index,damage){
  const source=f.unit('char_owned_source',10+index),target=f.unit('enemy_owned_target',501+index);
  f.write(source.add(0x10),f.alloc());
  f.write(source.add(0x538).readPointer().add(0x6c),301+index);
  f.write(target,f.enemyClass);f.write(target.add(0x25),1);f.write(target.add(0x26),0);
  f.write(target.add(0x40),fixed(100));
  const modifier=f.modifier(source,target,damage,0,1),a={threadId:1},b={threadId:1};
  apply.onEnter.call(a,[target,modifier,f.ptr(0)]);hp.onEnter.call(b,[target]);
  f.write(target.add(0x40),fixed(100-damage));f.write(modifier.add(0x48),fixed(-damage));
  hp.onLeave.call(b);apply.onLeave.call(a);
 }
 function enter(stage,mutate){
  if(stage==='Owned/OrdinarySecond'){
   level=f.alloc();f.write(level,f.level.readPointer());f.write(f.controller.add(0x160),level);
  }
  f.write(level.add(0x18),f.managedString(stage));f.clock(0,0n);f.write(f.controller.add(0x228),1);
  // Preparation probes cannot fabricate a playing zero or advance generation.
  const preparing=mark(),call={threadId:1};state.onEnter.call(call,[f.controller,f.ptr(2)]);
  f.write(f.controller.add(0x228),2);
  if(mutate)mutate(call);
  state.onLeave.call(call);return {preparing,mark:mark()};
 }
 const firstZero=enter('Owned/OrdinaryFirst');assert.equal(firstZero.mark.initial_boundary.version,1);
 const zeroBatch=platform==='mumu'?f.context.rpc.exports.readEvents(0,0):undefined;
 f.clock(30,fixed(1));hit(0,10);
 const firstMark=mark(),firstBatch=f.context.rpc.exports.readEvents(0,firstMark.sequence);
 const first={zero:firstZero.mark,zeroBatch,mark:firstMark,batch:firstBatch,events:firstBatch.events};
 if(fault!=='unacked')assert.equal(f.context.rpc.exports.ackEvents(firstMark.sequence).acknowledged,firstMark.sequence);
 f.write(f.controller.add(0x228),3);
 const destroy=f.callback('OnDestroy',f.controllerClass),call={threadId:1};
 destroy.onEnter.call(call,[f.controller]);destroy.onLeave.call(call);
 first.terminal_mark=mark();first.terminal_batch=f.context.rpc.exports.readTerminalEvents(firstMark.sequence,firstMark.sequence);
 const secondZero=enter('Owned/OrdinarySecond',()=>{
  if(fault==='event_inside_transition')hit(1,7);
  if(fault==='clock')f.clock(1,fixed(1/30));
  if(fault==='closing_epoch')f.vm.runInContext(`globalThis.savedNativeBinding=nativeBinding;globalThis.initialReads=0;
   nativeBinding=(...args)=>{const result=savedNativeBinding(...args);if(++initialReads===2)epoch++;return result;};`,f.context);
 });
 if(fault==='closing_epoch')f.vm.runInContext('nativeBinding=savedNativeBinding',f.context);
 const second={preparing:secondZero.preparing,zero:secondZero.mark};
 if(!fault){
  assert.equal(secondZero.mark.initial_boundary.version,2);
  assert.equal(secondZero.mark.initial_boundary.sequence,firstMark.sequence);
  f.clock(30,fixed(1));hit(1,20);
  second.mark=mark();second.batch=f.context.rpc.exports.readEvents(firstMark.sequence,second.mark.sequence);
  second.events=second.batch.events;
  assert.equal(f.context.rpc.exports.ackEvents(second.mark.sequence).acknowledged,second.mark.sequence);
  f.write(f.controller.add(0x228),3);
  const call={threadId:1};destroy.onEnter.call(call,[f.controller]);destroy.onLeave.call(call);
  second.terminal_mark=mark();second.terminal_batch=f.context.rpc.exports.readTerminalEvents(second.mark.sequence,second.mark.sequence);
 }
 return {fault,first,second,game_connected:false};
}
module.exports={run};
if(require.main===module)process.stdout.write(JSON.stringify(Object.fromEntries(
 [null,'unacked','event_inside_transition','clock','closing_epoch'].map(fault=>[fault??'valid',run(fault,process.argv[2])]))));
