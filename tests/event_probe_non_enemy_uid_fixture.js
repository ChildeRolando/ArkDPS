'use strict';
// Actual shared callbacks, including setters and raw nested Apply calls.
const path=require('path');
const {fixture}=require('./native_pc_frida_probe_fixture.js');
const F=1n<<32n;
function run(platform,name){
 const f=fixture({platform,settlement:true,enemyHpState:true,researchHpReference:false,
  sourcePath:path.resolve(platform==='native_pc'?'event_probe_native_pc.js':'event_probe_android2791.js')});
 f.clock(30,F);
 const self=name.startsWith('self_'),source=f.unit('char_domain_source',10),target=self?source:f.unit('char_domain_target',12);
 f.write(target.add(0x40),20n*F);
 const oldId=target.add(0x148).readPointer(),oldClass=target.readPointer();
 const mod=f.modifier(source,target,20,0,1),apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity);
 const outer={threadId:1};apply.onEnter.call(outer,[target,mod]);
 let inner=null,child=null;
 if(name.includes('nested')||name==='cross_thread'||name==='alias'){
  let childTarget=target;
  if(name==='nested_enemy_child'){
   childTarget=f.unit('enemy_child',31);f.write(childTarget,f.enemyClass);f.write(childTarget.add(0x40),50n*F);
  }
  if(name==='nested_potential'){
   f.write(target,f.enemyClass);f.write(target.add(0x148),f.managedString('enemy_transient'));
  }
  if(name==='nested_unknown')f.write(target.add(0x148),f.ptr(0));
  child=name==='alias'?mod:f.modifier(source,childTarget,name==='nested_enemy_child'?40:0,0,1);
  inner={threadId:name==='cross_thread'?2:1};apply.onEnter.call(inner,[childTarget,child]);
  if(name==='nested_enemy_child'){
   const take=f.callback('OnTakeDamage',f.unitClass),hit={threadId:1};take.onEnter.call(hit,[childTarget,child]);
   f.write(child.add(0x48),-40n*F);f.write(childTarget.add(0x40),10n*F);take.onLeave.call(hit);
  }
 }
 if(inner&&['nested_potential','nested_unknown'].includes(name)){
  // The transient observation itself is the guard: do not make an unrelated
  // HP mismatch in the child independently poison this negative scenario.
  apply.onLeave.call(inner);inner=null;f.write(target,oldClass);f.write(target.add(0x148),oldId);
 }
 for(let i=0;i<(name.includes('multiple')?2:1);i++){
  const writer={threadId:1};hp.onEnter.call(writer,[target]);
  f.write(target.add(0x40),BigInt(10-i)*F);hp.onLeave.call(writer);
 }
 if(inner){apply.onLeave.call(inner);f.write(target,oldClass);f.write(target.add(0x148),oldId);}
 const next=name.includes('zero')?0:99;
 f.write(target.add(0x18),next);
 if(name==='zero_restore'){
  const output=f.callback('OnAfterOutputDamage',f.entity),out={threadId:1};
  output.onEnter.call(out,[source,mod]);output.onLeave.call(out);f.write(target.add(0x18),12);
 }
 if(name==='operation_changed')f.write(mod.add(0x68),2);
 if(name==='clock_changed')f.clock(31,F);
 if(name==='target_changed')f.write(mod.add(0x10),f.unit('char_domain_target',99));
 if(name==='class_changed')f.write(target,f.unitClass);
 if(name==='id_changed')f.write(target.add(0x148),f.managedString('char_changed'));
 apply.onLeave.call(outer);
 const mark=f.context.rpc.exports.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {name,platform,independent_input:{target_known_character:true,original_uid:self?10:12,closing_uid:name==='zero_restore'?12:next},
  hp_writer_count:outer.hpWriterCount??0,domain_entry:outer.settlementDomainEntry?.kind,domain_uncertain:outer.settlementDomainUncertain===true,
  mark,batch};
}
const names=['self_positive_multiple','self_zero_multiple','self_nested_zero_multiple','ally_positive','ally_zero','ally_nested_zero_multiple','zero_restore','nested_enemy_child',
 'nested_potential','nested_unknown','cross_thread','alias','operation_changed','clock_changed','target_changed','class_changed','id_changed'];
console.log(JSON.stringify({scope:'actual shared callback owned-memory mechanism, not live reconstruction',rows:['native_pc','android'].flatMap(p=>names.map(n=>run(p,n)))},null,2));
