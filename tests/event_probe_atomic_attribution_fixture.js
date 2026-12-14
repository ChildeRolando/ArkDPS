'use strict';
// Conservation and frame/event attribution are distinct readiness facts.
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const vm=require('node:vm');
const fixed=x=>BigInt(Math.round(x*4294967296));
function run({scenario='owned',platform='native_pc',owned=false,wire=true,main=false}={}){
 const {f,source,explicit,enemy}=harness({platform,wire,main});
 const target=scenario.startsWith('friendly')?explicit:enemy('enemy_9029_acfnc_2',501),foreign=f.unit('enemy_external_source',31);
 if(scenario.startsWith('friendly')){
  f.write(f.character.add(0x58),f.unitClass);f.write(f.unitClass.add(0x58),f.entity);
  f.write(f.entity.add(0x58),f.bObject);f.write(f.bObject.add(0x58),f.ptr(0));
 }
 f.write(target.add(0x40),fixed(100));
 const held=owned?require('./interleaved_parent_owned_callbacks.js').install(f,[source,explicit,foreign,target],{hpWriters:true}):null;
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity);
 const write=value=>{const call={threadId:1};hp.onEnter.call(call,[target]);f.write(target.add(0x40),fixed(value));hp.onLeave.call(call);};
 const mod=f.modifier(source,target,5,0,scenario==='root_unpublished'?0:1),outer={threadId:1};
 apply.onEnter.call(outer,[target,mod]);write(95);f.write(mod.add(0x48),fixed(-5));
 const untracked=scenario.startsWith('foreign'),unsupported=scenario.startsWith('unpublished')||scenario==='root_unpublished';
 const child=f.modifier(untracked?foreign:explicit,target,7,0,unsupported?0:1),nested={threadId:1};
 apply.onEnter.call(nested,[target,child]);
 const end=scenario==='foreign_heal'?102:scenario.endsWith('_zero')?95:['foreign_tiny','unpublished_tiny'].includes(scenario)?94.999:88;
 write(end);f.write(child.add(0x48),fixed(end-95));apply.onLeave.call(nested);
 if(scenario.startsWith('allocation_')){
  f.context.badAllocation=scenario==='allocation_nonfinite'?NaN:6;
  vm.runInContext('atomicTransactions.values().next().value.frames.values().next().value.atomicHpDebit=badAllocation',f.context);
 }
 if(scenario==='duplicate'){
  const second=f.modifier(explicit,target,3,0,1),call={threadId:1};
  apply.onEnter.call(call,[target,second]);write(85);f.write(second.add(0x48),fixed(-3));apply.onLeave.call(call);
  vm.runInContext(`(()=>{const tx=atomicTransactions.values().next().value;
   const children=Array.from(tx.frames.values()).filter(frame=>frame.parentFrameId!==0);
   children[0].scope=children[1].scope;})()`,f.context);
 }
 if(scenario.startsWith('binding_')){
  f.context.bindingField={binding_source:'source',binding_uid:'source_character_uid',binding_type:'damage_type',binding_sequence:'sequence',binding_kind:'kind',binding_time:'game_time',binding_scope:'native_autochess_scope'}[scenario];
  f.context.bindingValue={binding_source:'char_other',binding_uid:999,binding_type:3,binding_sequence:1.5,binding_kind:'healing',binding_time:2,
   binding_scope:{protocol_version:1,status:'available',verified_same_frame:true,scope_key:'foreign',phase:4,round:99,collection_mode:'local'}}[scenario];
  // Fault injection affects only the held reference, never the frozen event.
  vm.runInContext(`(()=>{const tx=atomicTransactions.values().next().value;
    const frame=Array.from(tx.frames.values()).find(frame=>frame.parentFrameId!==0);
    frame.scope.settlementRecord={...frame.scope.settlementRecord,[bindingField]:bindingValue};
    if(bindingField!==undefined)queueSettlementScopes.set(frame.scope.settlementRecord,frame.scope.when.settlementScope);})()`,f.context);
 }
 if(scenario==='friendly_unknown')f.write(target,f.ptr(0));
 apply.onLeave.call(outer);
 const replay=held?.finish(),batch=f.context.rpc.exports.readEvents(0,f.mark().sequence);
 return {events:batch.events,notes:batch.hp_context.filter(n=>n.kind==='atomic_settlement_shadow'),replay,
  quality:JSON.parse(vm.runInContext('JSON.stringify(atomicLedgerQuality())',f.context)),
  ...(main?{batch,mark:f.mark()}:{}),
  dropped:batch.hp_context_dropped,transactionsOpen:vm.runInContext('atomicLedgerQuality().transactions_open',f.context)};
}
module.exports={run};
if(require.main===module){const reports={};for(const platform of ['native_pc','mumu'])reports[platform]=Object.fromEntries(
 ['owned','foreign','foreign_tiny','foreign_zero','foreign_heal','unpublished','unpublished_tiny','unpublished_zero','duplicate','allocation_residual','allocation_nonfinite','root_unpublished','friendly','friendly_unknown',
  'binding_source','binding_uid','binding_type','binding_sequence','binding_kind','binding_time','binding_scope','binding_detached'].map(scenario=>[scenario,run({scenario,platform})]));
 reports.owned=Object.fromEntries(['owned','foreign','unpublished','unpublished_zero'].map(scenario=>[scenario,run({scenario,owned:true})]));
 reports.off=run({wire:false});
 reports.offCases=Object.fromEntries(['native_pc','mumu'].map(platform=>[platform,Object.fromEntries(
  ['owned','foreign','foreign_tiny','foreign_zero','foreign_heal','unpublished','unpublished_zero','friendly','friendly_unknown']
   .map(scenario=>[scenario,run({scenario,platform,wire:false})]))]));
 console.log(JSON.stringify(reports));}
