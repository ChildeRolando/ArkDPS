'use strict';
const assert=require('assert/strict'),vm=require('vm');
const {world}=require('./native_pc_autochess_context_fixture.js');
const {ownedFields}=require('./native_pc_owned_field_fixture.js');
function run(name){
 const f=world({fixtureOptions:{settlement:true,enemyHpState:true}}),c=f.context;
 f.write(f.character.add(0x58),f.unitClass);f.write(f.unitClass.add(0x58),f.entity);f.write(f.entity.add(0x58),f.bObject);
 f.write(f.bObject.add(0x58),f.ptr(0));f.write(f.enemyClass.add(0x58),f.entity);f.mark();
 const enemy=f.unit('enemy_retiring_owned',31);f.write(enemy,f.enemyClass);f.write(enemy.add(0x158),2);f.write(enemy.add(0x40),0n);
 const classes=Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()]));
 Object.assign(classes,{Character:f.character.toString(),BObject:f.bObject.toString(),Enemy:f.enemyClass.toString(),BattleController:f.controllerClass.toString()});
 f.write(enemy.add(0x148).readPointer(),f.ptr(classes.String));
 const h=ownedFields(f,{clock:vm.runInContext('clock',c),string_class:classes.String,
  skill_offsets:vm.runInContext('({...skillF})',c),immutable_class_parents:true,classes});
 const graph=vm.runInContext('const warmFinishGraph=nativeCaptureScopeGraph(nativeAutoCache,nativeAutoStage,clock,1);nativeCaptureScopes.set(1,warmFinishGraph);warmFinishGraph;',c);
 const plan=vm.runInContext('nativeCapturePlan("Enemy.OnFinish",ptr(1),nativeCaptureMetadata)',c);
 const normal=name==='full_combat';f.write(f.machine.add(0x5c),normal||name==='combat_unknown'?4:name==='members_ended'?7:3);
 if(!normal)f.write(f.playerList.add(0x18),0);f.clock(0,0n);
 const args=[enemy,f.ptr(2)],body=h.captureFields(plan.fields.filter(x=>x.phase==='entry'),args,args,[]);
 const guards=h.captureFields(graph.fields.map((x,i)=>({...x,field_id:1000+i})),[],[],[]);
 const record={version:1,edge:'entry',checkpoint:0,invocation_id:'1',thread_id:1,
  segments:[...body.segments,...guards.segments],fields:[...body.fields,...guards.fields],
  facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:1,parent_checkpoints:[]}};
 const change=(role,action)=>{const segment=record.segments.find(s=>s.role===role);assert(segment,role);action(new DataView(segment.bytes));};
 const covering=address=>graph.fields.find(field=>field.guard_side==='after'&&field.kind==='bytes'&&
  BigInt(field.absolute_address)<=BigInt(address)&&BigInt(field.absolute_address)+BigInt(field.bytes)>BigInt(address));
 if(name==='phase_crossed')change('scope.close.3',v=>v.setInt32(0,4,true));
 if(name==='round_crossed')change('scope.close.4',v=>v.setInt32(0,99,true));
 if(name==='state_crossed')change('scope.controller.state.close',v=>v.setInt32(0,3,true));
 if(name==='clock_crossed')change('scope.clock_close',v=>v.setBigInt64(4,1n,true));
 if(name==='topology_changed'){
  const field=covering(f.controller.add(0x2e8).toString());assert(field);change(field.role,v=>v.setBigUint64(Number(BigInt(f.controller.add(0x2e8).toString())-BigInt(field.absolute_address)),0x999999n,true));
 }
 if(name==='missing_header'||name==='missing_member'){
  const field=covering((name==='missing_header'?f.controller.add(0x2e8):f.playerList.add(0x18)).toString());assert(field);
  record.segments=record.segments.filter(s=>s.role!==field.role);
  // Real capture cannot claim an OK complete field after losing its held bytes.
  for(const state of record.fields)if(state.role===field.role)state.status='missing_plan_field';
 }
 if(name==='mode_changed')record.facts.mode_epoch=99;
 if(name==='fake_graph')c.forgedGraph=Object.freeze({...graph});
 if(name==='fake_graph')vm.runInContext('nativeCaptureScopes.set(1,forgedGraph)',c);
 if(process.env.ARKDPS_WARM_FINISH_TYPED==='1')require('./native_pc_warm_graph_provider.js').install(c,record,graph);
 let ownedReads=0;const read=c.__arkdpsOwnedRead;c.__arkdpsOwnedRead=(...args)=>{ownedReads++;return read(...args);};
 const hook=f.callback('OnFinish',f.enemyClass),call={threadId:1,nativeCaptureInvocation:'1'};
 h.replay(record,()=>{
  hook.onEnter.call(call,args);
  c.savedWarmFinishWhen=vm.runInContext('(()=>{const when={frame:0,game_time:0};try{capturedNativeScopePoint(when);}catch(e){};return when;})()',c);
  c.savedWarmFinishPermission=vm.runInContext('probeAdapter.omitInactiveEvent(savedWarmFinishWhen)',c);
  assert.equal(vm.runInContext('probeAdapter.omitInactiveEvent({...savedWarmFinishWhen,status:"inactive"})',c),false);
 });
 const complete=c.fixtureSummary.complete,allowed=c.savedWarmFinishPermission;
 assert.equal(vm.runInContext('probeAdapter.omitInactiveEvent(savedWarmFinishWhen)',c),false,'lease ended');
 h.replay(record,()=>assert.equal(vm.runInContext('probeAdapter.omitInactiveEvent(savedWarmFinishWhen)',c),false,'new lease cannot reuse old sample'));
 hook.onLeave.call(call);const late=h.late();h.restore();const mark=f.mark(),batch=c.rpc.exports.readEvents(0,mark.sequence);
 return {name,allowed,complete,typed_provider:process.env.ARKDPS_WARM_FINISH_TYPED==='1',factory_calls:c.providerCalls??0,factory_statuses:c.providerStatuses??[],provider_failures:c.providerReadFailures??[],late_live_reads:late,owned_reads:ownedReads,scope_fields:graph.fields.length,
  held_segments:body.segments.length+guards.segments.length,sequence:mark.sequence,enemy_state_unknown:mark.enemy_state_unknown,
  events:batch.events.map(e=>({kind:e.kind,frame:e.frame,game_time:e.game_time,scope:e.native_autochess_scope?.status,phase:e.native_autochess_scope?.phase,
   rejection:e.native_autochess_scope?.rejection}))};
}
const names=['full_combat','members_prepare','members_ended','combat_unknown','phase_crossed','round_crossed','state_crossed','clock_crossed','topology_changed','missing_header','missing_member','mode_changed','fake_graph'];
console.log(JSON.stringify({scope:'actual warm field plan + owned bridge + real Enemy.OnFinish; no native DLL/IPC/game',rows:names.map(run)},null,2));
