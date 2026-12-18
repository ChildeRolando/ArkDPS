'use strict';
// Test-only detour adapter: production field plans capture each real callback
// and TLS-like parent checkpoint, then the production bridge consumes bytes.
const vm=require('vm'),assert=require('assert/strict');
const {ownedFields}=require('./native_pc_owned_field_fixture.js');
function install(f,actors,{hpWriters=false,finishWitnesses=false,omitParentCheckpoints=false,hpScope}={}){
 const c=f.context;
 f.write(f.character.add(0x58),f.unitClass);f.write(f.unitClass.add(0x58),f.entity);
 f.write(f.entity.add(0x58),f.bObject);f.write(f.bObject.add(0x58),f.ptr(0));f.write(f.enemyClass.add(0x58),f.entity);
 const classes=Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()]));
 Object.assign(classes,{Character:f.character.toString(),BObject:f.bObject.toString(),Enemy:f.enemyClass.toString(),BattleController:f.controllerClass.toString()});
 for(const actor of actors)f.write(actor.add(0x148).readPointer(),f.ptr(classes.String));
 const layout=vm.runInContext('({character_data_offset:characterDataOffset,enemy_tile_offset:enemyTileOffset})',c);
 const h=ownedFields(f,{...layout,source_reference:vm.runInContext('nativeSourceReferenceMetadata',c),clock:vm.runInContext('clock',c),string_class:classes.String,
  atomic_shield_copy:vm.runInContext('atomicShieldCopyMethod!==null',c),
  skill_offsets:vm.runInContext('({...skillF})',c),immutable_class_parents:true,classes});
 const graph=vm.runInContext('const interleavedScope=nativeCaptureScopeGraph(nativeAutoCache,nativeAutoStage,clock,700);nativeCaptureScopes.set(700,interleavedScope);interleavedScope;',c);
 const original=f.callback,argumentsByCall=new WeakMap(),plans=new Map(),complete=[];let serial=0;
 f.callback=(name,owner)=>{
  const hook=original(name,owner);
  const label=name==='ApplyModifier'?'Entity.ApplyModifier':name==='OnTakeDamage'&&owner.equals(f.unitClass)?'Unit.OnTakeDamage':
   hpWriters&&owner.equals(f.entity)&&['SetHpInternal','SetHpInternalDirectly','OnAttributeDirty'].includes(name)?'hp.Entity.'+name:
   finishWitnesses&&name==='OnFinish'&&owner.equals(f.enemyClass)?'Enemy.OnFinish':
   finishWitnesses&&name==='OnFinish'&&owner.equals(f.entity)?'Entity.OnFinish':
   finishWitnesses&&['DoFakeDeath','DoReborn'].includes(name)&&owner.equals(f.enemyClass)?'Enemy.'+name:
   finishWitnesses&&name==='OnRecycle'&&owner.equals(f.bObject)?'BObject.OnRecycle':null;
  if(!label)return hook;
  if(!plans.has(label)){c.planLabel=label;plans.set(label,vm.runInContext('nativeCapturePlan(planLabel,ptr(1),nativeCaptureMetadata)',c));}
  const plan=plans.get(label);
  const invoke=(edge,call,args,result)=>{
   if(edge==='entry'){call.nativeCaptureInvocation=String(++serial);argumentsByCall.set(call,args);}
   else args=argumentsByCall.get(call);
   const body=h.captureFields(plan.fields.filter(field=>field.phase===edge),args,args,[]);
   const scope=hpScope&&label.startsWith('hp.')?hpScope(label.slice(3),edge):true;
   const round=scope==='other_round'?vm.runInContext('nativeAutoCache.addresses.round',c):null;
   const saved=round&&h.old.readS32.call(round);
   if(round)f.write(round,saved+1);
   const guard=scope?h.captureFields(graph.fields.map((field,i)=>({...field,field_id:1000+i})),[],[],[]):
    {fields:[],segments:[]};
   if(round)f.write(round,saved);
   const record={version:1,edge,checkpoint:0,invocation_id:call.nativeCaptureInvocation,thread_id:call.threadId,
    segments:[...body.segments,...guard.segments],fields:[...body.fields,...guard.fields],
    facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:scope==='unknown_revision'?701:scope?700:0,
     parent_checkpoints:[],...(!scope?{scope_unavailable:true}:{})}};
   c.callbackThread=call.threadId;
   const parentFields=plan.fields.filter(field=>field.phase==='checkpoint');
   const omit=omitParentCheckpoints&&label==='Entity.ApplyModifier'&&edge==='entry';
   const parents=parentFields.length&&!omit?vm.runInContext('Array.from(activeApplyScopes.get(callbackThread)||[])',c):[];
   for(const parent of parents){
    if(parent===call)continue;
    const checkpoint=record.facts.parent_checkpoints.length+1;
    const parentArgs=argumentsByCall.get(parent);
    const held=h.captureFields(parentFields,args,args,[null,parentArgs[1]],checkpoint);
    record.fields.push(...held.fields);record.segments.push(...held.segments);
    record.facts.parent_checkpoints.push({invocation_id:parent.nativeCaptureInvocation,checkpoint});
   }
   const missingAt=process.env.ARKDPS_INTERLEAVED_MISSING_PARENT_REAL;
   if(label==='Entity.ApplyModifier'&&edge==='entry'&&(missingAt==='entry'&&!parents.length||missingAt==='checkpoint'&&parents.length)){
    const address=(missingAt==='entry'?args[1]:parents[0].mod).add(0x48).toString();
    const missing=record.segments.find(segment=>segment.role===(missingAt==='entry'?'body':'parent.body')&&segment.address===address);
    assert(missing,'actual parent nativeReal field must be held');
    record.segments=record.segments.filter(segment=>segment!==missing);
    for(const state of record.fields)if(state.checkpoint===missing.checkpoint&&state.field_id===missing.field_id)state.status='missing_plan_field';
   }
   h.replay(record,()=>hook[edge==='entry'?'onEnter':'onLeave'].call(call,...(edge==='entry'?[args]:[result])));
   complete.push(c.fixtureSummary.complete);
   if(!c.fixtureSummary.complete&&omitParentCheckpoints)
    assert.deepEqual(Array.from(c.fixtureSummary.structural_gaps),['missing exact parent checkpoint']);
   else assert(c.fixtureSummary.complete,JSON.stringify(c.fixtureSummary));
  };
  return {onEnter(args){return invoke('entry',this,args);},onLeave(result){return invoke('leave',this,undefined,result);}};
 };
 return {finish(){const late=h.late();h.restore();return {complete,late_live_reads:late};}};
}
module.exports={install};
