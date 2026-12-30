'use strict';
// Atomic settlement ledger fixture. Unlike the legacy nested fixtures (which
// write target HP straight into memory), every HP/shield movement here goes
// through the real native setters the production probe installs, so the
// attribution stack and the genuine write flow are both observed. It covers
// the four high-risk combinations: same-hit death permutations, three-level
// nesting, an in-modifier MaxHP rebase, and cross-target splash nesting.
const path=require('path');
const vm=require('vm');
const {world}=require('./native_pc_autochess_context_fixture.js');
const fixed=v=>BigInt(Math.round(v*4294967296));

const MLYNAR='char_4064_mlynar', BLAZE='char_1040_blaze2', QIU='char_4082_qiubai';

function harness({platform='native_pc',wire=true,main=false,sourceCid=QIU,explicitCid=BLAZE,nativePcLayout,
                  shieldExecute=false,hitEvidence=false,directFrida=false,outputObserver=true,roundResetMethod=false,markHooks={},token=false}={}){
  const f=world({platform,token,fixtureOptions:{settlement:true,enemyHpState:true,researchHpReference:false,
    shieldExecute,outputObserver,roundResetMethod,nativeSourceCallbacks:hitEvidence,globals:{...markHooks,
      ...(directFrida?{arkdpsAtomicHitEvidence:true}:hitEvidence?{arkdpsAtomicNominalResult:true,arkdpsNativeAsyncCapture:true,arkdpsAtomicHitEvidence:true,
        __arkdpsReplayActive:()=>false,__arkdpsReplayDisallowQueueRecovery:()=>{},__arkdpsReplayRecordFailed:()=>false,__publishCaptureScope:()=>{},__publishCapturePublication:()=>{}}:{}),
      arkdpsAtomicLedgerWire:wire,arkdpsAtomicHpMain:main,arkdpsNativePcEventLayout:nativePcLayout}}});
  f.write(f.roleData[0].add(0x50),f.text(explicitCid));
  f.write(f.roleData[2].add(0x50),f.text(sourceCid));
  if(hitEvidence&&!directFrida){
    f.context.fixtureClasses=Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()]));
    vm.runInContext('nativeCaptureMetadata={classes:fixtureClasses,string_class:fixtureClasses.String,clock,source_reference:nativeSourceReferenceMetadata};',f.context);
  }
  f.clock(30,fixed(1));f.mark();
  const source=f.unit(sourceCid,10),explicit=f.unit(explicitCid,11);
  const characterDataOffset=nativePcLayout?.characterData??0x538;
  f.write(source.add(characterDataOffset).readPointer().add(0x6c),301);
  f.write(explicit.add(characterDataOffset).readPointer().add(0x6c),101);
  if(hitEvidence){
    f.write(f.character.add(0x58),f.unitClass);f.write(f.unitClass.add(0x58),f.entity);
    f.write(f.entity.add(0x58),f.bObject);f.write(f.bObject.add(0x58),f.ptr(0));f.write(f.enemyClass.add(0x58),f.entity);
    f.write(source.add(0x10),f.alloc());f.write(explicit.add(0x10),f.alloc());
    const create=f.modifier;
    f.modifier=(actor,target,...rest)=>{
      const mod=create(actor,target,...rest);f.write(mod.add(0x50),0n);f.write(mod.add(8),actor.add(0x18).readU32());
      f.write(mod.add(0x18),target.add(0x18).readU32());return mod;
    };
  }
  const apply=f.callback('ApplyModifier',f.entity), hp=f.callback('SetHpInternal',f.entity);
  const writeHp=(target,value,{threadId=1}={})=>{
    const setter=hitEvidence?f.callback('SetHpInternal',f.entity):hp;
    const call={threadId};setter.onEnter.call(call,[target]);
    f.write(target.add(0x40),fixed(value));setter.onLeave.call(call);
  };
  const enemy=(cid,uid)=>{const t=f.unit(cid,uid);f.write(t,f.enemyClass);
    f.write(t.add(0x25),1);f.write(t.add(0x26),0);return t;};
  const spawn=(mod,target)=>{const call={threadId:1};apply.onEnter.call(call,[target,mod,f.ptr(0)]);return call;};
  return {f,source,explicit,apply,hp,writeHp,enemy,spawn};
}

function settlements(f){
  const mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
  return shadowHits(batch);
}
function shadowHits(batch){
  const bySequence=new Map(batch.hp_context.filter(note=>note.kind==='atomic_settlement_shadow')
    .map(note=>[note.event_sequence,note]));
  return batch.events.filter(e=>e.kind==='damage_settlement')
    .map(e=>({...e,atomic_settlement:bySequence.get(e.sequence)}));
}
function certs(events){return events.map(e=>({amount:e.amount,complete:e.settlement_complete,
  cert:e.atomic_settlement}));}

// 1. True children first exhaust the target; the parent's physical debit is 0.
function childrenBeforeParent(){
  const h=harness(),{f,source,explicit,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  const parent=f.modifier(source,target,1500,0,1);
  writeHp(target,1000);
  const outer=spawn(parent,target);
  const lit=f.modifier(explicit,target,1,0,5);writeHp(target,1000);
  const c1=spawn(lit,target);f.write(lit.add(0x48),fixed(-1));writeHp(target,999);apply.onLeave.call(c1);
  const lit2=f.modifier(explicit,target,1,0,5);
  const c2=spawn(lit2,target);f.write(lit2.add(0x48),fixed(-1));writeHp(target,998);apply.onLeave.call(c2);
  f.write(parent.add(0x48),fixed(0));apply.onLeave.call(outer);
  return certs(settlements(f));
}

// 2. Parent debits part of the bar, child interleaves, parent finishes the kill.
function interleavedParentKill(){
  const h=harness(),{f,source,explicit,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9017_achunt',701);
  const parent=f.modifier(source,target,1078.87,0,1);
  writeHp(target,772);
  const outer=spawn(parent,target);
  f.write(parent.add(0x48),fixed(-172));writeHp(target,600);        // parent debit 1
  const child=f.modifier(explicit,target,1,0,3);                     // true child kills
  const c1=spawn(child,target);f.write(child.add(0x48),fixed(-600));writeHp(target,0);apply.onLeave.call(c1);
  f.write(parent.add(0x48),fixed(-672));writeHp(target,0);           // parent finishes
  apply.onLeave.call(outer);
  return certs(settlements(f));
}

// 3. Three-level tree: parent -> middle -> leaf, all same target.
function threeLevelTree(){
  const h=harness(),{f,source,explicit,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  const parent=f.modifier(source,target,20,0,1);
  writeHp(target,200);
  const p=spawn(parent,target);
  f.write(parent.add(0x48),fixed(-5));writeHp(target,195);
  const middle=f.modifier(explicit,target,10,0,3);
  const m=spawn(middle,target);
  f.write(middle.add(0x48),fixed(-4));writeHp(target,191);
  const leaf=f.modifier(explicit,target,3,0,5);
  const l=spawn(leaf,target);
  f.write(leaf.add(0x48),fixed(-3));writeHp(target,188);
  apply.onLeave.call(l);
  f.write(middle.add(0x48),fixed(-4));apply.onLeave.call(m);
  f.write(parent.add(0x48),fixed(-5));writeHp(target,183);
  apply.onLeave.call(p);
  return certs(settlements(f));
}

// 4. The modifier itself rebases MaxHP: HP moves without being damage.
function maxHpRebase(){
  const h=harness(),{f,source,explicit,apply,writeHp,enemy,spawn,hp}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  const attributes=f.alloc(),cache=f.alloc();
  f.write(target.add(0xb0),attributes);f.write(attributes.add(0x68),cache);
  f.write(cache.add(0x18),1);f.write(cache.add(0x20),0n);
  f.write(cache.add(0x28),200n*4294967296n);f.write(cache.add(0x30),1);
  const dirty=f.callback('OnAttributeDirty',f.entity);
  const parent=f.modifier(source,target,50,0,1);
  writeHp(target,100);
  const outer=spawn(parent,target);
  // MaxHP 200 -> 100 rescales HP 100 -> 50 (rebase), then a real 30 debit to 20.
  const dc={threadId:1};dirty.onEnter.call(dc,[target,f.ptr(0),f.ptr(100n*4294967296n)]);
  f.write(cache.add(0x28),100n*4294967296n);writeHp(target,50);dirty.onLeave.call(dc);
  f.write(parent.add(0x48),fixed(-30));writeHp(target,20);
  apply.onLeave.call(outer);
  return certs(settlements(f));
}

// 5. Splash: one parent hits two targets; each target keeps its own ledger.
function crossTargetSplash(){
  const h=harness(),{f,source,explicit,apply,writeHp,enemy,spawn}=h;
  const a=enemy('enemy_9029_acfnc_2',501), b=enemy('enemy_short_501_acfnc',502);
  const parent=f.modifier(source,a,40,0,1);
  writeHp(a,100);writeHp(b,80);
  const outer=spawn(parent,a);
  f.write(parent.add(0x48),fixed(-30));writeHp(a,70);writeHp(b,50);
  apply.onLeave.call(outer);
  return certs(settlements(f));
}

// 6. Interleaved consumption (the real capture loop): read events after each
//    callback batch, i.e. while the root transaction is still open. A child
//    that settles before root close must still carry evidence at read time.
function interleavedRead(platform='native_pc',replaceOriginal=false){
  const h=harness({platform}),{f,source,explicit,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  const read=()=>f.context.rpc.exports.readEvents(0,f.mark().sequence);
  const parent=f.modifier(source,target,20,0,1);
  writeHp(target,200);
  const outer=spawn(parent,target);
  const child=f.modifier(explicit,target,3,0,5);
  const c=spawn(child,target);
  f.write(child.add(0x48),fixed(-3));writeHp(target,197);
  apply.onLeave.call(c);
  const first=read();
  const childHit=first.events.find(e=>e.kind==='damage_settlement');
  if(!childHit)throw Error('missing child hit before root close');
  const original=JSON.stringify(childHit);
  f.context.rpc.exports.ackEvents(childHit.sequence);
  const released=vm.runInContext(`(()=>{
    const tx=atomicTransactions.values().next().value;
    const child=Array.from(tx.frames.values()).find(frame=>frame.parentFrameId!==0);
    const event=child.scope.settlementRecord;
    if(queueSettlementScopes.has(event)||event.sequence>eventStore.acknowledged)return false;
    if(${replaceOriginal}){
      // Even an identical copy with a newly attached queue tag cannot
      // replace the event held by the still-open transaction.
      const copy=Object.freeze({...event});
      queueSettlementScopes.set(copy,child.scope.when.settlementScope);
      child.scope.settlementRecord=copy;
    }
    return true;
  })()`,f.context);
  f.write(parent.add(0x48),fixed(-5));writeHp(target,192);
  apply.onLeave.call(outer);
  const batch=f.context.rpc.exports.readEvents(childHit.sequence,f.mark().sequence);
  return {released,open:vm.runInContext('atomicTransactions.size',f.context),
    first_pending:first.hp_context.length===0, child_unchanged:JSON.stringify(childHit)===original,
    next_has_no_attached_cert:batch.events.every(e=>!('atomic_settlement' in e)),
    notes:batch.hp_context.filter(note=>note.kind==='atomic_settlement_shadow'),
    child_sequence:childHit.sequence};
}

// 7. Sequential root frames on the same thread/target. Every frame after the
//    first must still open a fresh transaction; a closed one may never be
//    reused, or later frames are silently dropped from attribution.
function sequentialFrames(){
  const h=harness(),{f,source,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  writeHp(target,200);let hp=200;const seen=[];let readTo=0;
  for(let i=0;i<4;i++){
    const m=f.modifier(source,target,5,0,1);
    const call=spawn(m,target);
    f.write(m.add(0x48),fixed(-5));hp-=5;writeHp(target,hp);
    apply.onLeave.call(call);
    const mark=f.mark();
    const batch=f.context.rpc.exports.readEvents(readTo,mark.sequence);
    readTo=mark.sequence;
    const ds=shadowHits(batch);
    for(const hit of ds)seen.push({seq:hit.sequence,verified:hit.atomic_settlement?.hp_verified===true});
  }
  return {frames:seen};
}
// 8. A skipped child onLeave must not strand the round: the outer root still
//    closes conservatively and a later frame resumes with a conserved verdict.
function skippedChildLeave(){
  const h=harness(),{f,source,explicit,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  writeHp(target,200);
  const parent=f.modifier(source,target,20,0,1);
  const outer=spawn(parent,target);
  const child=f.modifier(explicit,target,3,0,5);
  spawn(child,target);                        // entered, onLeave never called
  f.write(parent.add(0x48),fixed(-5));writeHp(target,192);
  apply.onLeave.call(outer);
  let readTo=f.mark().sequence;f.context.rpc.exports.readEvents(0,readTo);
  // Advance past the stale threshold and run one clean frame.
  f.clock(500,fixed(12));
  const next=f.modifier(source,target,7,0,1);
  const nextCall=spawn(next,target);
  f.write(next.add(0x48),fixed(-7));writeHp(target,185);
  apply.onLeave.call(nextCall);
  const mark=f.mark();
  const batch=f.context.rpc.exports.readEvents(readTo,mark.sequence);
  const ds=shadowHits(batch);
  const last=ds[ds.length-1];
  return {resumed_verified:last?.atomic_settlement?.hp_verified===true||null};
}

// 9. An unhooked write (direct memory store past the setter hook) must not be
//    silently absorbed. The ledger's independent live anchor catches it, so the
//    frame is NOT certified as conserved.
function unhookedWrite(trailing=false,owned=false){
  const h=harness(),{f,source,enemy}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  h.writeHp(target,200);
  const held=owned?require('./interleaved_parent_owned_callbacks.js').install(f,[source,target],{hpWriters:true}):null;
  const apply=f.callback('ApplyModifier',f.entity), setter=f.callback('SetHpInternal',f.entity);
  const spawn=(modifier,target)=>{const call={threadId:1};apply.onEnter.call(call,[target,modifier,f.ptr(0)]);return call;};
  const writeHp=(target,value)=>{const call={threadId:1};setter.onEnter.call(call,[target]);
    f.write(target.add(0x40),fixed(value));setter.onLeave.call(call);};
  const m=f.modifier(source,target,20,0,1);
  const call=spawn(m,target);
  if(!trailing)f.write(target.add(0x40),fixed(150));
  f.write(m.add(0x48),fixed(-5));writeHp(target,trailing?195:145);
  if(trailing)f.write(target.add(0x40),fixed(145));
  apply.onLeave.call(call);
  const ownedResult=held?.finish();
  const mark=f.mark();
  let batch=f.context.rpc.exports.readEvents(0,mark.sequence),publication;
  if(owned){
    const source=require('node:fs').readFileSync(path.join(__dirname,'..','native_pc/native_event_runtime/publication.js'),'utf8');
    vm.runInContext(source+"\n__arkdpsPublicationJournal.bindStore(eventStore.view());",f.context);
    f.context.fixtureMark=mark;
    publication=vm.runInContext(`(()=>{
      const projection=__arkdpsSnapshotPublication(fixtureMark);
      const journal=__arkdpsPublicationJournal;
      const pub=journal.publish({version:1,edge:'leave',ticket:'1',activity_begin:'2',activity_end:'3',
        closed_after:true,active_after:0},projection);
      const request={operation:'read',publication_token:pub.native_publication.token,after:0,through:fixtureMark.sequence};
      const first=journal.read(request,n=>eventStore.served(n));
      const second=journal.read(request,n=>eventStore.served(n));
      const stable=JSON.stringify(first)===JSON.stringify(second);
      const ack=journal.ack(fixtureMark.sequence,n=>eventStore.ack(n));
      return {stable,ack_clean:!ack.error&&eventStore.events.length===0&&eventStore.contexts.length===0,batch:first};
    })()`,f.context);
    batch=publication.batch;
    delete publication.batch;
  }
  const hit=shadowHits(batch)[0];
  return {unhooked_verified:hit?.atomic_settlement?.hp_verified??null,ledger:hit?.atomic_settlement?.ledger,
    canonical:batch.events.every(event=>!('atomic_settlement' in event)),owned:ownedResult,publication};
}
// 10. A settlement first published by the finalize path (after the root frame
//     closed) must still reach the durable certificate table.
function finalizePublishedCertificate(){
  const h=harness(),{f,source,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  writeHp(target,200);
  const m=f.modifier(source,target,20,0,1);
  const call=spawn(m,target);
  f.write(m.add(0x48),fixed(-5));writeHp(target,195);
  apply.onLeave.call(call);
  const quality=JSON.parse(vm.runInContext('JSON.stringify(atomicLedgerQuality())',f.context));
  const batch=f.context.rpc.exports.readEvents(0,f.mark().sequence);
  const hit=shadowHits(batch)[0];
  return {unpublished:quality.unpublished_frames, has_cert:!!hit?.atomic_settlement};
}

const CASES={children_before_parent:childrenBeforeParent,interleaved_parent_kill:interleavedParentKill,
  three_level_tree:threeLevelTree,max_hp_rebase:maxHpRebase,cross_target_splash:crossTargetSplash,
  sequential_frames:sequentialFrames,skipped_child_leave:skippedChildLeave,
  unhooked_write:unhookedWrite,unhooked_trailing:()=>unhookedWrite(true),unhooked_owned:()=>unhookedWrite(true,true),finalize_published:finalizePublishedCertificate};

function run(name){return {name,...(CASES[name]())};}
module.exports={run,CASES,interleavedRead,harness,shadowHits};
if(require.main===module){
  const out={};
  for(const name of Object.keys(CASES))out[name]=run(name);
  out.interleaved_read=interleavedRead();
  out.interleaved_copy=Object.fromEntries(['native_pc','mumu'].map(name=>[name,interleavedRead(name,true)]));
  process.stdout.write(JSON.stringify(out));
}
