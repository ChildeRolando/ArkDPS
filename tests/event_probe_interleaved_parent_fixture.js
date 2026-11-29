'use strict';
// Actual shared callbacks: parent 10 -> child 1 -> parent 10 -> child 1.
// Native parent checkpoints carry cumulative -10 and -20 independently of HP.
const fs=require('fs'),path=require('path'),Module=require('module');
const file=path.join(__dirname,'event_probe_nested_elemental_chain_fixture.js');
let source=fs.readFileSync(file,'utf8');source=source.slice(0,source.indexOf('const output={};'));
source=source.replace('fixtureOptions:{settlement:true}','fixtureOptions:{settlement:true,enemyHpState:true,researchHpReference:false}');
source=source.replace('f.modifier(source,target,nominal,0,row.type)','f.modifier(source,target,nominal,row.entryReal??0,row.type)');
const initial='  f.write(target.add(0x40),fixed(parentAfter));';
if(!source.includes(initial))throw Error('initial marker');
source=source.replace(initial,`  if(row.interleaved){f.write(modifier.add(0x48),fixed(fault==='parent_real_missing'?0:-10));f.write(target.add(0x40),fixed(190));}
  else f.write(target.add(0x40),fixed(parentAfter));`);
const entry='  apply.onEnter.call(invocation,[target,child,f.ptr(0)]);';
if(!source.includes(entry))throw Error('child marker');
source=source.replace(entry,`  if(row.interleaved&&index===1){
   f.write(modifier.add(0x48),fixed(row.progress==='real'?-19:row.progress==='backward'?-5:-20));
   f.write(target.add(0x40),fixed(row.progress==='hp'?178:179));
  }
${entry}
  const childHit={threadId:invocation.threadId};take.onEnter.call(childHit,[target,child,f.ptr(0)]);`);
source=source.replace('  apply.onLeave.call(invocation);','  take.onLeave.call(childHit);\n  apply.onLeave.call(invocation);');
source=source.replace(' apply.onEnter.call(outer,[target,modifier,f.ptr(0)]);', ` {
 const proto=f.ptr(0).constructor.prototype,read=proto.readS64;
 if(row.entryUnreadable)proto.readS64=function(){if(this.equals(modifier.add(0x48)))throw Error('owned unreadable entry realDelta');return read.call(this);};
 try{apply.onEnter.call(outer,[target,modifier,f.ptr(0)]);}finally{proto.readS64=read;}
 }`);
source=source.replace(" const apply=f.callback('ApplyModifier'", " const heldHarness=process.env.ARKDPS_INTERLEAVED_OWNED==='1'?require('./interleaved_parent_owned_callbacks.js').install(f,[source,explicit,target]):null;\n const apply=f.callback('ApplyModifier'");
source=source.replace(' const mark=f.mark(),batch=', ' const ownedResult=heldHarness?.finish();\n const mark=f.mark(),batch=');
source=source.replace('return {name:row.name,recorded:', 'return {owned_result:ownedResult,name:row.name,recorded:');
source+='\nmodule.exports={run,synthetic,qiu,blaze};';
const owned=new Module(file,module);owned.filename=file;owned.paths=Module._nodeModulePaths(__dirname);owned._compile(source,file);
const {run,synthetic,qiu,blaze}=owned.exports;
const result={};
for(const platform of process.env.ARKDPS_INTERLEAVED_OWNED==='1'?['native_pc']:['native_pc','android']){
 const input={...synthetic(2),name:'parent10_child1_parent10_child1',interleaved:true,
  steps:[[blaze,190,189,1,2],[blaze,179,178,1,2]]};
 result[platform]={valid:[run(platform,input)],invalid:{}};
 for(const fault of process.env.ARKDPS_INTERLEAVED_OWNED==='1'?[]:['parent_real_missing','parent_final_hp_changed','child_source_uid','child_cancelled',
   'child_shield_unknown','cross_thread_hp_write','child_target_cid','child_target_class',
   'child_record_changed','untracked_retarget_same_modifier'])result[platform].invalid[fault]=run(platform,input,fault);
 for(const progress of process.env.ARKDPS_INTERLEAVED_OWNED==='1'?[]:['real','hp','backward'])result[platform].invalid['progress_'+progress]=run(platform,{...input,progress});
 if(process.env.ARKDPS_INTERLEAVED_OWNED!=='1'){
  for(const entryReal of [-1,1])result[platform].invalid['entry_real_'+entryReal]=run(platform,{...input,entryReal});
  result[platform].invalid.entry_real_unreadable=run(platform,{...input,entryUnreadable:true});
 }
 result[platform].control=run(platform,{...synthetic(2),steps:[[blaze,180,179,1,2],[qiu,179,178,1,2]]});
}
console.log(JSON.stringify(result));
