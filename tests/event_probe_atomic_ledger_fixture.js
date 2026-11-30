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

function harness(){
  const f=world({platform:'native_pc',fixtureOptions:{settlement:true,enemyHpState:true,researchHpReference:false,
    globals:{arkdpsAtomicLedgerWire:true}}});
  f.write(f.roleData[0].add(0x50),f.text(BLAZE));
  f.write(f.roleData[2].add(0x50),f.text(QIU));
  f.clock(30,fixed(1));f.mark();
  const source=f.unit(QIU,10),explicit=f.unit(BLAZE,11);
  f.write(source.add(0x538).readPointer().add(0x6c),301);
  f.write(explicit.add(0x538).readPointer().add(0x6c),101);
  const apply=f.callback('ApplyModifier',f.entity), hp=f.callback('SetHpInternal',f.entity);
  const writeHp=(target,value,{threadId=1}={})=>{
    const call={threadId};hp.onEnter.call(call,[target]);
    f.write(target.add(0x40),fixed(value));hp.onLeave.call(call);
  };
  const enemy=(cid,uid)=>{const t=f.unit(cid,uid);f.write(t,f.enemyClass);
    f.write(t.add(0x25),1);f.write(t.add(0x26),0);return t;};
  const spawn=(mod,target)=>{const call={threadId:1};apply.onEnter.call(call,[target,mod,f.ptr(0)]);return call;};
  return {f,source,explicit,apply,hp,writeHp,enemy,spawn};
}

function settlements(f){
  const mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
  return batch.events.filter(e=>e.kind==='damage_settlement');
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
function interleavedRead(){
  const h=harness(),{f,source,explicit,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  let readTo=0;const observed=[];
  const read=()=>{
    const mark=f.mark(),batch=f.context.rpc.exports.readEvents(readTo,mark.sequence);
    for(const e of batch.events)if(e.kind==='damage_settlement')observed.push(e);
    readTo=mark.sequence;
  };
  const parent=f.modifier(source,target,20,0,1);
  writeHp(target,200);
  const outer=spawn(parent,target);
  const child=f.modifier(explicit,target,3,0,5);
  const c=spawn(child,target);
  f.write(child.add(0x48),fixed(-3));writeHp(target,197);
  apply.onLeave.call(c);
  read();                          // child published while root still open
  f.write(parent.add(0x48),fixed(-5));writeHp(target,192);
  apply.onLeave.call(outer);
  read();
  const final=f.context.rpc.exports.readEvents(0,readTo)
    .events.filter(e=>e.kind==='damage_settlement');
  return {
    observed: observed.map(e=>({seq:e.sequence,has_cert:!!e.atomic_settlement,
      verified:e.atomic_settlement?.verified===true,
      provisional:e.atomic_settlement?.provisional===true})),
    resid_read: final.map(e=>({seq:e.sequence,verified:e.atomic_settlement?.verified===true})),
  };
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
    const ds=batch.events.filter(e=>e.kind==='damage_settlement');
    for(const hit of ds)seen.push({seq:hit.sequence,verified:hit.atomic_settlement?.verified===true});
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
  const ds=batch.events.filter(e=>e.kind==='damage_settlement');
  const last=ds[ds.length-1];
  return {resumed_verified:last?.atomic_settlement?.verified===true||null};
}

// 9. An unhooked write (direct memory store past the setter hook) must not be
//    silently absorbed. The ledger's independent live anchor catches it, so the
//    frame is NOT certified as conserved.
function unhookedWrite(){
  const h=harness(),{f,source,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  writeHp(target,200);
  const m=f.modifier(source,target,20,0,1);
  const call=spawn(m,target);
  f.write(target.add(0x40),fixed(150));        // ghost: bypasses SetHpInternal
  f.write(m.add(0x48),fixed(-5));writeHp(target,145);
  apply.onLeave.call(call);
  const batch=f.context.rpc.exports.readEvents(0,f.mark().sequence);
  const hit=batch.events.find(e=>e.kind==='damage_settlement');
  return {unhooked_verified:hit?.atomic_settlement?.verified??null};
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
  const hit=batch.events.find(e=>e.kind==='damage_settlement');
  return {unpublished:quality.unpublished_frames, has_cert:!!hit?.atomic_settlement};
}

// 11. Retained-prefix re-read (round boundary): the same sequences are read
//     twice, with the child's certificate resolving to a final verdict between
//     the two reads. The released form must not change, or the consumer's
//     field-by-field comparison fails and capture stops.
function retainedReread(){
  const h=harness(),{f,source,explicit,apply,writeHp,enemy,spawn}=h;
  const target=enemy('enemy_9029_acfnc_2',501);
  writeHp(target,200);
  const parent=f.modifier(source,target,20,0,1);
  const outer=spawn(parent,target);
  const child=f.modifier(explicit,target,3,0,5);
  const inner=spawn(child,target);
  f.write(child.add(0x48),fixed(-3));writeHp(target,197);
  apply.onLeave.call(inner);
  const upto=f.mark().sequence;
  const first=f.context.rpc.exports.readEvents(0,upto);
  f.write(parent.add(0x48),fixed(-5));writeHp(target,192);
  apply.onLeave.call(outer);                   // child's certificate turns final
  const second=f.context.rpc.exports.readEvents(0,upto);
  const pick=batch=>batch.events.filter(e=>e.kind==='damage_settlement');
  const a=pick(first),b=pick(second);
  return {
    rereread_identical:JSON.stringify(a)===JSON.stringify(b),
    same_sequences:a.map(e=>e.sequence).join(',')===b.map(e=>e.sequence).join(','),
    first_has_cert:a.every(e=>!!e.atomic_settlement),
  };
}

const CASES={children_before_parent:childrenBeforeParent,interleaved_parent_kill:interleavedParentKill,
  three_level_tree:threeLevelTree,max_hp_rebase:maxHpRebase,cross_target_splash:crossTargetSplash,
  sequential_frames:sequentialFrames,skipped_child_leave:skippedChildLeave,
  unhooked_write:unhookedWrite,finalize_published:finalizePublishedCertificate,
  retained_reread:retainedReread};

function run(name){return {name,...(CASES[name]())};}
module.exports={run,CASES,interleavedRead};
if(require.main===module){
  const out={};
  for(const name of Object.keys(CASES))out[name]=run(name);
  out.interleaved_read=interleavedRead();
  process.stdout.write(JSON.stringify(out));
}
