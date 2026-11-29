'use strict';
// Exercise the existing native field plan and held-memory replay, never a game.
const assert=require('node:assert/strict'),vm=require('node:vm');
const {world}=require('./native_pc_autochess_context_fixture.js');
const {ownedFields}=require('./native_pc_owned_field_fixture.js');

function run(kind,closingUid){
 const f=world({fixtureOptions:{settlement:true}}),c=f.context;
 f.write(f.character.add(0x58),f.unitClass);f.write(f.unitClass.add(0x58),f.entity);
 f.write(f.entity.add(0x58),f.bObject);f.write(f.bObject.add(0x58),f.ptr(0));
 f.write(f.enemyClass.add(0x58),f.entity);f.mark();f.clock(30,1n<<32n);
 const source=f.unit('char_shared',11),target=f.unit(kind==='enemy'?'enemy_domain':'char_domain_target',12);
 f.write(source.add(0x538).readPointer().add(0x6c),101);
 if(kind==='enemy')f.write(target,f.enemyClass);
 f.write(target.add(0x40),20n<<32n);
 const classes=Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()]));
 Object.assign(classes,{Character:f.character.toString(),BObject:f.bObject.toString(),
  Enemy:f.enemyClass.toString(),BattleController:f.controllerClass.toString()});
 for(const object of [source,target])f.write(object.add(0x148).readPointer(),f.ptr(classes.String));
 const metadata={clock:vm.runInContext('clock',c),string_class:classes.String,
  skill_offsets:vm.runInContext('({...skillF})',c),skill_wait:null,immutable_class_parents:true,classes};
 const h=ownedFields(f,metadata);
 const scope=vm.runInContext('const domainOwnedGraph=nativeCaptureScopeGraph(nativeAutoCache,nativeAutoStage,clock,1);nativeCaptureScopes.set(1,domainOwnedGraph);domainOwnedGraph;',c);
 const plan=vm.runInContext('nativeCapturePlan("Entity.ApplyModifier",ptr(1),nativeCaptureMetadata)',c);
 const mod=f.modifier(source,target,10,0,1),call={threadId:1,nativeCaptureInvocation:'1'};
 const apply=f.callback('ApplyModifier',f.entity),completeness=[];
 function invoke(edge){
  const args=[target,mod];
  const body=h.captureFields(plan.fields.filter(x=>x.phase===edge),args,args,[]);
  const guards=h.captureFields(scope.fields.map((x,i)=>({...x,field_id:1000+i})),[],[],[]);
  const record={version:1,edge,checkpoint:0,invocation_id:'1',thread_id:1,
   segments:[...body.segments,...guards.segments],fields:[...body.fields,...guards.fields],
   facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:1,parent_checkpoints:[]}};
  h.replay(record,()=>apply[edge==='entry'?'onEnter':'onLeave'].call(call,...(edge==='entry'?[args]:[])));
  completeness.push(c.fixtureSummary.complete);
 }
 invoke('entry');
 f.write(mod.add(0x48),-10n*(1n<<32n));f.write(target.add(0x40),10n<<32n);
 f.write(target.add(0x18),closingUid);invoke('leave');
 const late=h.late();h.restore();
 const mark=f.mark(),batch=c.rpc.exports.readEvents(0,mark.sequence);
 assert.equal(late,0);
 return {kind,closing_uid:closingUid,late_live_reads:late,completeness,
  enemy_damage_unknown:batch.enemy_damage_unknown,
  damage:batch.events.filter(e=>e.kind==='damage'),
  settlements:batch.events.filter(e=>e.kind==='damage_settlement')};
}
console.log(JSON.stringify({scope:'existing native plan and held record only; not real DLL or live replay',
 rows:[run('character',99),run('character',0),run('enemy',99)]}));
