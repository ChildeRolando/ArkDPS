'use strict';
// Source-contract oracle: actual plan and bridge over owned bytes, not C++ IPC.
const assert=require('assert/strict'),vm=require('vm');
const {world}=require('./native_pc_autochess_context_fixture.js');
const {ownedFields}=require('./native_pc_owned_field_fixture.js');
function run(fault){
 const f=world({fixtureOptions:{settlement:true}}),c=f.context;
 f.write(f.character.add(0x58),f.unitClass);f.write(f.unitClass.add(0x58),f.entity);f.write(f.entity.add(0x58),f.bObject);f.write(f.bObject.add(0x58),f.ptr(0));f.write(f.enemyClass.add(0x58),f.entity);
 f.mark();f.clock(30,1n<<32n);
 const source=f.unit('char_shared',11),data=source.add(0x538).readPointer();f.write(data.add(0x6c),101);
 const target=f.unit('enemy_1007_slime',12);f.write(target.add(0x40),10n<<32n);
 const classes=Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()]));
 Object.assign(classes,{Character:f.character.toString(),BObject:f.bObject.toString(),Enemy:f.enemyClass.toString(),BattleController:f.controllerClass.toString()});
 const stringClass=classes.String;for(const p of [source,target])f.write(p.add(0x148).readPointer(),f.ptr(stringClass));
 const metadata={clock:vm.runInContext('clock',c),string_class:stringClass,skill_offsets:vm.runInContext('({...skillF})',c),skill_wait:null,immutable_class_parents:true,classes};
 const h=ownedFields(f,metadata);const scope=vm.runInContext('const actorGraph=nativeCaptureScopeGraph(nativeAutoCache,nativeAutoStage,clock,1);nativeCaptureScopes.set(1,actorGraph);actorGraph;',c);
 const plans={};for(const name of ['Entity.ApplyModifier','Unit.OnTakeDamage']){c.planName=name;plans[name]=vm.runInContext('nativeCapturePlan(planName,ptr(1),nativeCaptureMetadata)',c);}
 const mod=f.modifier(source,target,10,0,1),outer={threadId:1,nativeCaptureInvocation:'1'},hit={threadId:1,nativeCaptureInvocation:'2'};
 const apply=f.callback('ApplyModifier',f.entity),take=f.callback('OnTakeDamage',f.unitClass);
 function invoke(name,callback,edge,call,parents=[]){
  let fields=plans[name].fields.filter(x=>x.phase===edge);
  if(fault==='missing_source'&&edge==='entry'&&name==='Entity.ApplyModifier')fields=fields.filter(x=>!(x.name==='source.data'&&x.offset===0x6c));
  const body=h.captureFields(fields,[target,mod],[target,mod],[]);
  const guards=h.captureFields(scope.fields.map((x,i)=>({...x,field_id:1000+i})),[],[],[]);
  const record={version:1,edge,checkpoint:0,invocation_id:call.nativeCaptureInvocation,thread_id:1,segments:[...body.segments,...guards.segments],fields:[...body.fields,...guards.fields],facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:1,parent_checkpoints:[]}};
  for(const p of parents){const cp=h.captureFields(plans[name].fields.filter(x=>x.phase==='checkpoint'),[],[],[null,mod],1);record.fields.push(...cp.fields);record.segments.push(...cp.segments);record.facts.parent_checkpoints.push({invocation_id:p.nativeCaptureInvocation,checkpoint:1});}
  h.replay(record,()=>callback[edge==='entry'?'onEnter':'onLeave'].call(call,...(edge==='entry'?[[target,mod]]:[])));
  return c.fixtureSummary.complete;
 }
 const entryComplete=invoke('Entity.ApplyModifier',apply,'entry',outer);
 invoke('Unit.OnTakeDamage',take,'entry',hit,[outer]);invoke('Unit.OnTakeDamage',take,'leave',hit,[outer]);
 f.write(mod.add(0x48),-10n*(1n<<32n));f.write(target.add(0x40),0n);f.write(target.add(0x18),99);
 if(fault==='target_identity'){
  const changed=f.managedString('enemy_changed');f.write(changed,f.ptr(stringClass));
  f.write(target.add(0x148),changed);
 }
 if(fault==='source_uid')f.write(data.add(0x6c),102);
 if(fault==='clock')f.clock(31,1n<<32n);
 const leaveComplete=invoke('Entity.ApplyModifier',apply,'leave',outer);
 assert.equal(h.late(),0);h.restore();const mark=f.mark();
 const batch=c.rpc.exports.readEvents(0,mark.sequence);
 assert(!batch.events.some(event=>event.kind==='damage_settlement'&&event.settlement_complete===true));
 assert.equal(mark.enemy_damage_unknown,true);
 const localized=fault===null||fault==='target_identity';
 assert.equal(mark.damage_settlement_unlocalized_unknown,!localized);
 assert.equal(mark.damage_settlement_source_issues.length,localized?1:0);
 assert.equal(entryComplete,fault!=='missing_source');
 assert.equal(leaveComplete,true);
 return {fault,entryComplete,leaveComplete,late_live_reads:h.late(),unknown:mark.enemy_damage_unknown,unlocalized:mark.damage_settlement_unlocalized_unknown,issues:mark.damage_settlement_source_issues};
}
const results=[null,'target_identity','source_uid','clock','missing_source'].map(run);
console.log(JSON.stringify({scope:'actual nativeCapturePlan + JS ownedFields/bridge, not C++ transport',results},null,2));
