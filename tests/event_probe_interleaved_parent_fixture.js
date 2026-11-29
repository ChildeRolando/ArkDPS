'use strict';
// Actual shared callbacks: parent 10 -> child 1 -> parent 10 -> child 1.
// Native parent checkpoints carry cumulative -10 and -20 independently of HP.
const fs=require('fs'),path=require('path'),Module=require('module');
const file=path.join(__dirname,'event_probe_nested_elemental_chain_fixture.js');
let source=fs.readFileSync(file,'utf8');source=source.slice(0,source.indexOf('const output={};'));
source=source.replace('fixtureOptions:{settlement:true}','fixtureOptions:{settlement:true,enemyHpState:true,researchHpReference:false}');
source=source.replace('f.modifier(source,target,nominal,0,row.type)','f.modifier(source,target,nominal,row.entryReal??0,row.type)');
source=source.replace("f.unit('enemy_9029_acfnc_2',501)","f.unit(row.targetCid??'enemy_9029_acfnc_2',501)");
source=source.replace(' f.clock(row.frame,fixed(row.when));f.mark();',` if(row.bossRound){
  f.write(f.machine.add(0x5c),6);f.write(f.center.add(0x3c),15);
 }
 f.clock(row.frame,fixed(row.when));f.mark();`);
source=source.replace(' if(!childFirst){',' if(!childFirst&&!row.childBeforeParentDebit){');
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
  if(row.childBeforeParentDebit&&index===1){
   f.write(modifier.add(0x48),fixed(row.progress==='real'?-9:-10));
   f.write(target.add(0x40),fixed(hpBefore));
  }
${entry}
  const childHit={threadId:invocation.threadId};take.onEnter.call(childHit,[target,child,f.ptr(0)]);`);
source=source.replace('  apply.onLeave.call(invocation);','  take.onLeave.call(childHit);\n  apply.onLeave.call(invocation);');
const closeParent=' apply.onLeave.call(outer);';
source=source.replace(closeParent,` if(row.childBeforeParentDebit){
  f.write(modifier.add(0x48),fixed(parentReal));
  f.write(target.add(0x40),fixed(steps.at(-1)[2]+parentReal+10));
 }
 if(row.outerClose){
  const [hp,real]=row.outerClose;
  f.write(target.add(0x40),fixed(hp));f.write(modifier.add(0x48),fixed(real));
 }
${closeParent}`);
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
const mlynar='char_4064_mlynar';
function childThenInterleaved(finalDebit,progress,{actor=mlynar,childActor=actor,type=1,targetCid='trap_196_cnnon'}={}){
 const secondChildHp=progress==='hp'?188:189;
 return {...synthetic(2),name:'parent_debit_after_initial_true_child',actor,type,
  targetCid,parentTargetReturnedBeforeHp:true,childBeforeParentDebit:true,progress,
  parent:[200,190-finalDebit,10+finalDebit],
  steps:[[childActor,200,199,1,3],[childActor,secondChildHp,secondChildHp-1,1,3]]};
}
// The archive supplies the opening HP and nominal amount. This synthetic
// ordering supplies the missing native accumulator and per-callback HP.
const terminalParent={...synthetic(1),name:'interleaved_parent_kills_boss_after_true_child',
 actor:mlynar,type:1,targetCid:'enemy_9017_achunt',bossRound:true,
 parent:[772,600,1078.8750297569204],steps:[[mlynar,600,500,100,3]],outerClose:[0,-672]};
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
 result[platform].terminal_parent=run(platform,terminalParent);
 result[platform].kazimierz={
  between_children:run(platform,childThenInterleaved(0)),
  between_and_after_children:run(platform,childThenInterleaved(10)),
  ...(process.env.ARKDPS_INTERLEAVED_OWNED==='1'?{}:{
   wrong_hp:run(platform,childThenInterleaved(10,'hp')),
   wrong_real_delta:run(platform,childThenInterleaved(10,'real'))
  })
 };
 if(process.env.ARKDPS_INTERLEAVED_OWNED!=='1'){
  result[platform].terminal_parent_mismatch=run(platform,{...terminalParent,outerClose:[0,-671]});
  const enemy={childActor:blaze,targetCid:'enemy_9029_acfnc_2'};
  result[platform].distinct_actors={
   physical:run(platform,childThenInterleaved(10,undefined,{...enemy,actor:'char_4116_blkkgt'})),
   arts:run(platform,childThenInterleaved(10,undefined,{...enemy,actor:'char_4098_vvana',type:2}))
  };
 }
}
console.log(JSON.stringify(result));
