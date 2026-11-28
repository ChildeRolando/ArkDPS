'use strict';
// Extend the existing owned callback world, not the business reducer. All
// ordinary children receive a real Unit target callback and named source.
const fs=require('fs'),path=require('path'),Module=require('module'),assert=require('assert/strict');
const filename=path.join(__dirname,'event_probe_nested_elemental_chain_fixture.js');
const original=fs.readFileSync(filename,'utf8');
let source=original.slice(0,original.indexOf('const output={};'));
source=source.replace('fixtureOptions:{settlement:true}','fixtureOptions:{settlement:true,researchHpReference:false}');
const marker="  f.write(child.add(0x48),fixed(hpAfter-hpBefore+(last&&fault==='child_real_changed'?1:0)));";
assert(source.includes(marker));
source='let returnAfterHp=false;\n'+source;
source=source.replace(marker,"  const taken=type!==5&&!(hpAfter===hpBefore&&fault==='zero_without_output_and_target')?{threadId:invocation.threadId}:null;if(taken){take.onEnter.call(taken,[target,child,f.ptr(0)]);if(!returnAfterHp)take.onLeave.call(taken);}\n"+marker);
source=source.replace('  apply.onLeave.call(invocation);', "  if(taken&&returnAfterHp)take.onLeave.call(taken);\n  if(hpAfter===hpBefore&&!['zero_without_output','zero_without_output_and_target'].includes(fault)){const output=f.callback('OnAfterOutputDamage',f.entity),returned={threadId:invocation.threadId};output.onEnter.call(returned,[childSource,child]);output.onLeave.call(returned);}\n  apply.onLeave.call(invocation);");
source=source.replace("if(last&&fault==='child_record_changed'){", "if(last&&['child_record_changed','child_type_changed','child_ref_changed','child_uid_changed'].includes(fault)){");
source=source.replace("{amount:invocation.settlementRecord.amount+1});", "fault==='child_type_changed'?{damage_type:3}:fault==='child_ref_changed'?{sequence:1}:fault==='child_uid_changed'?{source_character_uid:999}:{amount:invocation.settlementRecord.amount+1});");
source+='\nmodule.exports={run,synthetic,qiu,blaze,setReturnAfterHp:value=>returnAfterHp=value};';
const mod=new Module(filename,module);mod.filename=filename;mod.paths=Module._nodeModulePaths(__dirname);mod._compile(source,filename);
const {run,synthetic,blaze,qiu,setReturnAfterHp}=mod.exports;
const row=(name,types,order='parent_before_children')=>{
 const value=synthetic(types.length,order);value.name=name;
 value.steps=value.steps.map((step,i)=>[types[i]===5?step[0]:i%2?blaze:qiu,...step.slice(1),types[i]]);
 return value;
};
const output={};
for(const platform of ['native_pc','android'])for(const afterHp of [false,true]){
 setReturnAfterHp(afterHp);
 const cases={
  elemental_control:row('elemental_control',[5,5]),
  mixed:row('mixed',[5,2]),ordinary_then_elemental:row('ordinary_then_elemental',[2,5]),
  two_ordinary:row('two_ordinary',[1,3]),three_ordinary:row('three_ordinary',[1,2,3]),
  same_actor:{...row('same_actor',[2,3]),steps:[[qiu,180,179,1,2],[qiu,179,178,1,3]]},
  children_first_mixed:row('children_first_mixed',[2,5],'children_before_parent'),
  single_ordinary:row('single_ordinary',[2]),
  single_children_first:row('single_children_first',[2],'children_before_parent'),
  terminal_child:{...row('terminal_child',[2,3]),parent:[200,180,20],steps:[[blaze,180,179,1,2],[qiu,179,0,200,3]]},
  zero_after:{...row('zero_after',[2,3]),steps:[[blaze,180,179,1,2],[qiu,179,179,0,3]]},
  zero_before:{...row('zero_before',[2,3]),steps:[[qiu,180,180,0,2],[blaze,180,179,1,3]]},
  zero_only:{...row('zero_only',[2]),steps:[[qiu,180,180,0,2]]},
 };
 const valid=Object.fromEntries(Object.entries(cases).map(([name,input])=>[name,run(platform,input)]));
 valid.zero_without_output=run(platform,cases.zero_after,'zero_without_output');
 const faults=['child_real_changed','child_hp_discontinuous','child_cancelled','child_overlaps',
  'child_source_pointer','child_source_cid','child_source_uid','child_source_instance','child_target_cid','child_target_class',
  'child_shield_unknown','child_record_changed','child_type_changed','child_ref_changed','child_uid_changed','child_wrong_scope',
  'cross_thread_hp_write','untracked_retarget_same_modifier','parent_real_missing','parent_final_hp_changed'];
 const invalid=Object.fromEntries(faults.map(fault=>[fault,run(platform,cases.mixed,fault)]));
 invalid.chain_limit=run(platform,row('over_limit',Array(17).fill(2)));
 invalid.unproved_zero=run(platform,cases.zero_after,'zero_without_output_and_target');
 output[platform+(afterHp?'_after_hp':'')]={valid,invalid};
}
process.stdout.write(JSON.stringify(output));
