'use strict';
// Production callbacks over owned memory; no game/process attachment.
const assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os');
const path=require('node:path'),vm=require('node:vm');
const {fixture}=require('./native_pc_frida_probe_fixture.js');
const root=path.resolve(process.env.ARKDPS_PROBE_FIXTURE_ROOT||path.join(__dirname,'..')),platform=process.argv[2]||'native_pc',FP=4294967296n;
const adapter=platform==='native_pc'?'event_probe_native_pc.js':'event_probe_android2791.js';
function world(sourcePath=path.join(root,adapter)){
 const f=fixture({platform,sourcePath,settlement:true,researchHpReference:false});
 f.installSyntheticMitigation({factories:1});
 f.write(f.enemyClass.add(0x58),f.entity);f.write(f.entity.add(0x58),f.bObject);f.write(f.bObject.add(0x58),f.ptr(0));
 const source=f.unit('char_147_shining',10),buff=f.alloc(),bb=f.alloc(),array=f.alloc();
 f.write(buff,f.buffClass);f.write(buff.add(0x18),source);f.write(buff.add(0x27c),1);
 const known=f.managedString('shining_s_2'),unknown=f.managedString('unsupported_owned_shield');
 f.write(buff.add(0x208),known);f.write(bb.add(0x18),1);f.write(bb.add(0x10),array);
 f.write(array.add(0x20),f.managedString('dynamic'));
 const bh=f.callback('OnTakeDamage',f.buffClass),block=f.callback('_AssignDynamicVar',f.blockDamage);
 const plan=f.context.syntheticMitigationPlan,outer=f.hookAt(plan.outer),final=f.hookAt(plan.final);
 const state=expression=>vm.runInContext(expression,f.context);
 function clock(frame){f.clock(frame,BigInt(frame)*FP/30n);const c={threadId:1};bh.onEnter.call(c,[buff,f.ptr(0)]);bh.onLeave.call(c);}
 function target(uid){const p=f.unit('enemy_owned',uid);f.write(p,f.enemyClass);
  f.write(p.add(0x25),1);f.write(p.add(0x26),0);f.write(p.add(0x40),50n*FP);return p;}
 function beginShield(p,unverified=false){
  f.write(buff.add(0x208),unverified?unknown:known);f.write(array.add(0x28),15);
  const mod=f.modifier(f.ptr(0),p,10,0,1),bc={threadId:1},sc={threadId:1};
  bh.onEnter.call(bc,[buff,mod]);block.onEnter.call(sc,[f.ptr(0),bb,mod,f.ptr(0),f.ptr(10n*FP)]);
  return ()=>{f.write(array.add(0x28),5);block.onLeave.call(sc);bh.onLeave.call(bc);};
 }
 function shield(p,unverified=false){beginShield(p,unverified)();}
 function formula(p,threadId=1,sourcePointer=source,hold=false){
  const attack=f.alloc();f.write(attack.add(plan.damageType),1);
  const call={threadId},fc={threadId};outer.onEnter.call(call,[p,sourcePointer,f.ptr(1),f.ptr(0),attack]);
  final.onEnter.call(fc,[attack]);final.onLeave.call(fc,f.ptr(80n*FP));
  if(!hold)outer.onLeave.call(call,f.ptr(40n*FP));
  return {call,finish:()=>outer.onLeave.call(call,f.ptr(40n*FP))};
 }
 function hit(p,threadId=1){
  const mod=f.modifier(source,p,40,0,1),apply=f.callback('ApplyModifier',f.entity),take=f.callback('OnTakeDamage',f.unitClass);
  const ac={threadId},tc={threadId};f.write(p.add(0x40),50n*FP);
  apply.onEnter.call(ac,[p,mod]);take.onEnter.call(tc,[p,mod]);
  f.write(mod.add(0x48),-40n*FP);f.write(p.add(0x40),10n*FP);take.onLeave.call(tc);apply.onLeave.call(ac);
  return JSON.parse(state('JSON.stringify(queue.at(-1))'));
 }
 const diagnostics=()=>JSON.parse(state('JSON.stringify(__arkdpsRetentionDiagnostics())'));
 const cursor=()=>state('JSON.stringify({sequence,ack:eventStore.acknowledged,floor:eventStore.retainedFloor,events:eventStore.events,bytes:eventStore.retainedBytes})');
 return {f,source,clock,target,shield,beginShield,formula,hit,state,diagnostics,cursor,plan};
}

// Every scope reset retires stale owners, without requiring membership binding.
const rounds=world();
for(let round=1;round<=100;round++){
 const before=rounds.cursor();rounds.clock(0);assert.equal(rounds.cursor(),before);
 const empty=rounds.diagnostics();assert.equal(empty.shield_targets,0,'new scope retained old shield targets');assert.equal(empty.shield_unknown_targets,0);assert.equal(empty.formula_threads,0,'new scope retained old formula threads');
 rounds.clock(30);const p=rounds.target(1000+round);rounds.shield(p);rounds.shield(p);rounds.shield(p,true);rounds.formula(p,round);
 const d=rounds.diagnostics();assert.equal(d.shield_frames,1);assert.equal(d.shield_targets,1);
 assert.equal(d.shield_unknown_frames,1);assert.equal(d.shield_unknown_targets,1);assert.equal(d.formula_threads,1);assert.equal(d.formula_candidates,1);
 rounds.f.context.auditTarget=p;assert.equal(rounds.state('shieldTotal(30,auditTarget)'),20);
}
const queued=rounds.diagnostics().event_count;assert.equal(queued,200);
const mark=rounds.f.context.rpc.exports.mark(),read=rounds.f.context.rpc.exports.readEvents(0,mark.sequence);
assert.equal(read.events.length,200);assert.equal(rounds.f.context.rpc.exports.ackEvents(mark.sequence).acknowledged,mark.sequence);
assert.equal(rounds.diagnostics().event_count,0);assert.equal(rounds.diagnostics().event_bytes,0);

// Same-scope/same-frame accumulation and delayed consumers remain valid.
const same=world();same.clock(30);const a=same.target(12),b=same.target(13);
same.formula(a,1);same.formula(b,2);assert.equal(same.diagnostics().formula_threads,2);
const first=same.hit(a,1),second=same.hit(b,2);
for(const e of [first,second]){assert.equal(e.kind,'damage_settlement');assert.equal(e.mitigation_before,80);assert.equal(e.mitigation_after,40);assert.equal(e.shield_absorbed,0);}
same.clock(31);assert.equal(same.diagnostics().formula_threads,0,'frame advance retained old formula threads');
same.shield(a);same.shield(a);same.f.context.auditTarget=a;assert.equal(same.state('shieldTotal(31,auditTarget)'),20);
same.clock(32);same.f.context.auditTarget=a;assert.equal(same.state('shieldTotal(32,auditTarget)'),0);

// An in-flight formula keeps its old owner until its return, then retires it.
const interleaved=world();interleaved.clock(30);const x=interleaved.target(20),y=interleaved.target(21);
interleaved.formula(x,1);const pending=interleaved.formula(x,1,interleaved.source,true);
interleaved.clock(31);interleaved.formula(y,2);assert.equal(interleaved.diagnostics().formula_threads,2);
pending.finish();assert.equal(interleaved.diagnostics().formula_threads,1);
assert.equal(interleaved.state('pendingFormulaDamage.has(1)'),false);
assert.equal(interleaved.hit(y,2).mitigation_before,80);

// A receiver holds a batch object across a scope reset. Retiring its lookup
// must not clear its unconsumed maps or make the old return publish into new scope.
const held=world();held.clock(30);const ht=held.target(30),other=held.target(31);
held.formula(ht,7,held.f.ptr(0));held.formula(other,7,held.f.ptr(0));
const storage=held.f.modifier(held.source,ht,40,0,1);held.f.write(storage.add(0x80),80n*FP);held.f.write(storage.add(0x88),40n*FP);
const args=[storage,held.f.ptr(40n*FP),held.f.ptr(1),held.f.ptr(0),held.source,ht,held.f.ptr(0),held.f.ptr(80n*FP)];
const factory=held.f.hookAt(held.plan.factories[0]),receiver={threadId:7,context:{x8:storage}};
factory.onEnter.call(receiver,platform==='native_pc'?args:args.slice(1));
assert(receiver.factory);const batch=receiver.factory.batch;assert.equal(batch.unowned.size,1);
held.clock(0);assert.equal(held.diagnostics().formula_threads,0);assert.equal(batch.unowned.size,1);
factory.onLeave.call(receiver);assert.equal(batch.unowned.size,1);assert.equal(held.diagnostics().formula_threads,0);

// A delayed old shield receiver must not repopulate the new scope from its
// catch path, even when the new scope reuses the same frame and pointer.
const crossing=world();crossing.clock(30);const ct=crossing.target(35),oldScope=crossing.state('damageSettlementScope');
const finishOldShield=crossing.beginShield(ct);crossing.clock(0);crossing.f.write(ct.add(0x18),999);crossing.clock(30);
crossing.shield(ct);finishOldShield();crossing.f.context.auditTarget=ct;crossing.f.context.auditOldScope=oldScope;
assert.equal(crossing.state('shieldTotal(30,auditTarget)'),10);assert.equal(crossing.state('shieldContextUnknown(30,auditTarget)'),false,'old receiver repopulated new shield scope');
assert.equal(crossing.state('shieldTotal(30,auditTarget,auditOldScope)'),0);assert.equal(crossing.state('shieldContextUnknown(30,auditTarget,auditOldScope)'),true);
assert.equal(crossing.diagnostics().shield_unknown_targets,0);assert.equal(crossing.diagnostics().event_count,1);
assert.equal(crossing.state('active'),0);assert.equal(crossing.state('stacks.size'),0);

// Reusing a frame/pointer with a new UID cannot inherit old known/unknown shield.
for(const unknown of [false,true]){
 const w=world();w.clock(30);const p=w.target(40);w.shield(p,unknown);w.clock(0);w.f.write(p.add(0x18),999);w.clock(30);
 w.f.context.auditTarget=p;assert.equal(w.state('shieldTotal(30,auditTarget)'),0);assert.equal(w.state('shieldContextUnknown(30,auditTarget)'),false);
 const e=w.hit(p);assert.equal(e.target_uid,'999');assert.equal(e.shield_absorbed,0);assert.equal(e.settlement_complete,true);
}

// Reading counters must not retire even deliberately held old owners or use
// native APIs/pointer reads, and cannot alter the canonical queue or ACK.
const observed=world();observed.clock(30);observed.formula(observed.target(50),1);observed.shield(observed.target(51));
const liveFormula=observed.formula(observed.target(52),1,observed.source,true);observed.clock(31);
const before=observed.cursor(),nativeCalls=observed.f.apiCalls.length,d1=observed.diagnostics();
assert.equal(d1.formula_threads,1);
const pointerPrototype=Object.getPrototypeOf(observed.f.ptr(0)),saved=new Map();
for(const key of Object.getOwnPropertyNames(pointerPrototype))if(key.startsWith('read')){saved.set(key,pointerPrototype[key]);pointerPrototype[key]=()=>{throw Error('diagnostics read game memory');};}
try{assert.deepEqual(observed.diagnostics(),d1);}finally{for(const[key,value]of saved)pointerPrototype[key]=value;}
assert.equal(observed.cursor(),before);assert.equal(observed.f.apiCalls.length,nativeCalls);
liveFormula.finish();assert.equal(observed.diagnostics().formula_threads,0);
assert.equal(d1.version,1);for(const value of Object.values(d1))assert(Number.isSafeInteger(value)&&value>=0);
assert(!Object.hasOwn(d1,'journal_marks'));assert(!Object.hasOwn(d1,'journal_metadata_bytes'));
if(platform==='native_pc')for(const key of ['scope_graphs','publication_graphs','mode_entries'])assert(Object.hasOwn(d1,key));
else for(const key of ['scope_graphs','publication_graphs','mode_entries'])assert(!Object.hasOwn(d1,key));
const journal=world();journal.clock(30);journal.shield(journal.target(60));
vm.runInContext(fs.readFileSync(path.join(__dirname,'../native_pc/native_event_runtime/publication.js'),'utf8'),journal.f.context);
journal.state(`__arkdpsPublicationJournal.bindStore(eventStore.view());
 const auditPublication=__arkdpsPublicationJournal.publish({version:1,edge:'leave',ticket:'1',
  activity_begin:'2',activity_end:'3',closed_after:true,active_after:0},__arkdpsSnapshotPublication(rpc.exports.mark()));
 if(auditPublication.retry||auditPublication.error)throw Error('owned publication failed');`);
const journalState=journal.state('JSON.stringify({marks:__arkdpsPublicationJournal.marks,metadata:__arkdpsPublicationJournal.metadataBytes})');
const journalCounts=journal.diagnostics();assert.equal(journalCounts.journal_marks,1);assert(journalCounts.journal_metadata_bytes>0);
assert.equal(journal.state('JSON.stringify({marks:__arkdpsPublicationJournal.marks,metadata:__arkdpsPublicationJournal.metadataBytes})'),journalState);

// Interrupt after each committed reset stage, then retry the real producer
// reset. The discard floor stays monotonic and is never promoted to an ACK.
// This is a JS transaction control; actual OOM identity is tested by C++.
for(const stage of ['discard','journal','contexts']){
 const w=world();w.clock(30);const p=w.target(70);
 for(let n=0;n<3;n++)w.shield(p);
 w.f.context.rpc.exports.readEvents(0,1);assert.equal(w.f.context.rpc.exports.ackEvents(1).acknowledged,1);
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../native_pc/native_event_runtime/publication.js'),'utf8'),w.f.context);
 w.f.context.auditResetStage=stage;
 w.state(`__arkdpsPublicationJournal.bindStore(eventStore.view());
  const resetPublication=__arkdpsPublicationJournal.publish({version:1,edge:'leave',ticket:'1',
   activity_begin:'2',activity_end:'3',closed_after:true,active_after:0},__arkdpsSnapshotPublication(rpc.exports.mark()));
  if(resetPublication.retry||resetPublication.error)throw Error('reset publication unavailable');
  globalThis.auditStageOriginal=auditResetStage==='discard'?eventStore.discardRetained:
   auditResetStage==='journal'?__arkdpsPublicationJournal.resetRetained:resetCaptureContexts;
  globalThis.auditStageOnce=true;
  globalThis.auditStageWrapper=function(...args){
   const result=auditStageOriginal.apply(this,args);
   if(auditStageOnce){auditStageOnce=false;throw Error('owned reset interruption');}return result;
  };
  if(auditResetStage==='discard')eventStore.discardRetained=auditStageWrapper;
  else if(auditResetStage==='journal')__arkdpsPublicationJournal.resetRetained=auditStageWrapper;
  else resetCaptureContexts=auditStageWrapper;
  globalThis.arkdpsNativeAsyncCapture=true;`);
 try{
  assert.throws(()=>w.state('__arkdpsResetCaptureQueue()'),/owned reset interruption/);
  assert.equal(w.state('eventStore.acknowledged'),1);
  assert.equal(w.state('__arkdpsResetCaptureQueue()'),3);assert.equal(w.state('__arkdpsResetCaptureQueue()'),3);
  assert.equal(w.state('eventStore.acknowledged'),1);assert.equal(w.state('eventStore.retainedFloor'),3);
  assert.equal(w.state('sequence'),3);assert.equal(w.state('__arkdpsPublicationJournal.publishedThrough'),3);
  assert.equal(w.state('queue.length'),0);assert.equal(w.state('__arkdpsPublicationJournal.marks.length'),0);
  assert.equal(w.state('fatal'),null);assert.equal(w.state('stopped'),false);
 }finally{
  w.state(`if(auditResetStage==='discard')delete eventStore.discardRetained;
   else if(auditResetStage==='journal')delete __arkdpsPublicationJournal.resetRetained;
   else resetCaptureContexts=auditStageOriginal;`);
 }
}

// Force a real reset during source initialization, before the later helper
// definitions/listener installation. This catches declaration-order regressions.
const tempParent=path.resolve(os.tmpdir()),temp=fs.mkdtempSync(path.join(tempParent,'arkdps-retention-startup-'));
assert.equal(path.dirname(temp),tempParent);
try{
 const frozen=process.env.ARKDPS_PROBE_FIXTURE_ROOT;
 const pc=platform==='native_pc';
 const files=[adapter,'event_probe_runtime.js','event_probe_autochess.js','event_probe_store.js'];
 if(pc||frozen)files.push('event_probe_legacy.js');
 for(const file of files){
  const mumu=!pc&&!frozen&&['event_probe_runtime.js','event_probe_store.js'].includes(file);
  let source=pc&&!frozen?require('./legacy_probe_inputs').archivedProbe(file):
      fs.readFileSync(path.join(root,mumu?'mumu':'',file),'utf8');
  if(file==='event_probe_runtime.js'){
   assert.equal(source.split('function resetDamageSettlementScope(){').length,2);
   source=source.replace('function resetDamageSettlementScope(){','resetDamageSettlementScope();\nfunction resetDamageSettlementScope(){');
  }
  fs.writeFileSync(path.join(temp,file),source);
 }
 const early=world(path.join(temp,adapter));assert.equal(early.state('damageSettlementScope'),1);assert.equal(early.diagnostics().formula_threads,0);
}finally{assert.equal(path.dirname(temp),tempParent);fs.rmSync(temp,{recursive:true,force:true});}
console.log(JSON.stringify({status:'PASS_RETENTION_LIFETIME',platform,rounds:100,canonical_events:queued,
 delayed_formula_consumers:true,inflight_batch_preserved:true,pointer_reuse_isolated:true,diagnostics_pure:true,journal_counters:true,reset_interruption_idempotent:true,eager_reset:true}));
