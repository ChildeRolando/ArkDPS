'use strict';
// The native worker discards all retained records before opening a new queue
// generation. A hit without its root receipt must never survive that boundary.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const fixed=n=>BigInt(n)*4294967296n;
const journal=fs.readFileSync(path.join(__dirname,'../native_pc/native_event_runtime/publication.js'),'utf8');

function check(mode){
 const {f,source,writeHp,spawn,apply,enemy}=harness({main:true});
 const run=src=>vm.runInContext(src,f.context);
 run(journal+'\n__arkdpsPublicationJournal.bindStore(eventStore.view());');
 const target=enemy('enemy_fixture',501);
 f.write(target.add(0x40),fixed(100));
 function hit(amount,after){
  const mod=f.modifier(source,target,amount,0,1),owner=spawn(mod,target);
  writeHp(target,after);
  f.write(mod.add(0x48),fixed(-amount));
  apply.onLeave.call(owner);
 }
 if(mode==='receipt'||mode==='hard'){
  // The hit fits, and the next event (its commit) exceeds capacity.
  run('eventStore.maxEvents=1');
  if(mode==='receipt')run('globalThis.__nativeQueueRetentionExhausted=()=>true;');
 }else{
  // C++ has a pending root when its in-flight receivers are retired.
  spawn(f.modifier(source,target,7,0,3),target);
 }
 hit(5,95);
 assert.equal(run('sequence'),1);
 assert.equal(run('queue[0].kind'),'damage_settlement');
 assert.equal(run('atomicHpPendingFrames'),1);
 assert.equal(run('queueRecoveryPending'),mode==='receipt');
 if(mode==='scope'){
  run('resetDamageSettlementScope()');
  assert.equal(run('fatal'),'atomic HP scope reset before root commit');
  return;
 }
 run('globalThis.arkdpsNativeAsyncCapture=true');
 if(mode==='hard'){
  assert.match(run('fatal'),/event budget exceeded/);
  assert.throws(()=>run('__arkdpsResetCaptureQueue()'),/cannot reset/);
  assert.equal(run('queue.length'),1);
  return;
 }
 assert.equal(run('fatal'),null);
 assert.equal(run('__arkdpsResetCaptureQueue()'),1);
 assert.equal(run('__arkdpsResetCaptureQueue()'),1);
 assert.equal(run('fatal'),null);
 assert.equal(run('atomicHpPendingFrames'),0);
 assert.equal(run('atomicTransactions.size'),0);
 assert.equal(run('queueRecoveryPending'),false);
 assert.equal(run('eventStore.retainedFloor'),1);
 assert.equal(run('eventStore.acknowledged'),0);
 assert.equal(run('__arkdpsPublicationJournal.publishedThrough'),1);
 assert.equal(run('eventStore.ack(1).acknowledged'),0);
 assert.throws(()=>run('eventStore.snapshot(0,1)'),/range unavailable/);
 // The owned callback fixture emulates a later invocation after the C++ reset.
 run('globalThis.arkdpsNativeAsyncCapture=false;eventStore.maxEvents=100;');
 hit(4,91);
 const mark=f.mark();
 assert.equal(mark.error,null);
 assert.equal(mark.atomic_hp_pending_frames,0);
 assert.equal(mark.sequence,3);
 const batch=f.context.rpc.exports.readEvents(1,3);
 assert.equal(batch.events.length,2);
 const [hitEvent,receipt]=batch.events;
 assert.equal(hitEvent.sequence,2);
 assert.equal(hitEvent.amount,4);
 assert.equal(receipt.sequence,3);
 assert.equal(receipt.kind,'atomic_hp_commit');
 assert.equal(receipt.proof.atomic_hp_commit.frames.length,1);
 assert.equal(receipt.proof.atomic_hp_commit.frames[0].event_sequence,2);
 assert.equal(f.context.rpc.exports.ackEvents(3).acknowledged,3);
}
for(const mode of ['scope','hard','open','receipt'])check(mode);
