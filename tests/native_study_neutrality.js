'use strict';
// Only Apply is registered by this synthetic host. Use the real study's
// enter/leave, owned intent copy and diagnostic queue, without a live client.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {harness} = require('./event_probe_atomic_ledger_fixture');
const {installOwnedShield} = require('./event_probe_atomic_shield_layers_fixture');
const {applyBlocks} = require('./ledger_resource_flow_fixture');
const root = process.env.ARKDPS_PROBE_FIXTURE_ROOT ?? path.join(__dirname, '..');
const study = fs.readFileSync(path.join(root, 'event_probe_study.js'), 'utf8');
const fixed = x => BigInt(x) << 32n;

function exercise(enabled) {
  let module;
  // The fixture has no study class catalog. Only discovery and installation
  // are stubbed. The runtime must dispatch Apply without test-side calls.
  const markHooks = enabled ? {arkNativeStudy:{
    consider(){}, prepare(){}, install(){}, observer:()=>false,
    open(scope,args){module.open(scope,args);},
    close(scope,result){module.close(scope,result);},
    stop(){return module.stop();},
  }} : {};
  const {f,source,explicit,enemy,writeHp} = harness({main:true,hitEvidence:true,shieldExecute:true,markHooks});
  vm.runInContext('resetDamageSettlementScope()',f.context);
  // The generic Frida stub rejects bigint. The native bridge accepts it.
  // Supply that conversion to the study alone, leaving the C8 fixture intact.
  if (enabled) module = vm.runInContext('((ptr)=>{\n'+study+'\nreturn arkNativeStudy;})',f.context)(f.ptr);
  const target = enemy('enemy_study',801), nil = f.ptr(0);
  f.write(target.add(0x40),fixed(100));
  const held = installOwnedShield(f,[source,explicit,target],{finishWitnesses:true});
  const apply = f.callback('ApplyModifier',f.entity), take = f.callback('OnTakeDamage',f.unitClass);
  const ctx = () => ({threadId:1});
  function enter(mod) {
    const scope = ctx();
    apply.onEnter.call(scope,[target,mod,nil]);
    return scope;
  }
  function hit(actor,type,loss,absorbed) {
    const incoming = loss + absorbed;
    const mod = f.modifier(source,target,incoming,0,type);
    if (actor.isNull()) {f.write(mod,nil); f.write(mod.add(8),0);}
    const scope = enter(mod), unit = ctx();
    take.onEnter.call(unit,[target,mod,nil]);
    applyBlocks(f,{source:actor,explicit,target,mod,incoming,layers:[absorbed],type});
    take.onLeave.call(unit);
    if (loss) writeHp(target,100-loss);
    f.write(mod.add(0x48),fixed(-loss));
    apply.onLeave.call(scope,f.ptr(1));
  }

  const {readEvents,ackEvents} = f.context.rpc.exports;
  const positions = [], acks = [];
  function cursor() {
    positions.push(vm.runInContext(
      '[sequence,epoch,active,eventStore.sequence,eventStore.retainedFloor,eventStore.readThrough,eventStore.acknowledged].join(",")',
      f.context));
  }
  function read(start,end) {
    const data = readEvents(start,end);
    assert.equal(data.error,null);
    assert.equal(data.hp_context_dropped,0);
    const bytes = JSON.stringify([data.events,data.hp_context]);
    const again = readEvents(start,end);
    assert.equal(JSON.stringify([again.events,again.hp_context]),bytes);
    cursor();
    return JSON.parse(bytes);
  }
  function ack(end) {
    const reply = ackEvents(end);
    assert.equal(reply.error,null);
    assert.equal(reply.acknowledged,end);
    assert.equal(JSON.stringify(ackEvents(end)),JSON.stringify(reply));
    acks.push(JSON.stringify(reply));
    cursor();
  }
  hit(source,1,0,20);
  const first = f.mark();
  assert.equal(first.error,null);
  cursor();
  const early = ackEvents(first.sequence);
  assert(early.error && early.acknowledged===0);
  const prefix = read(0,first.sequence);

  const bar = f.modifier(explicit,target,10,0,0);
  f.write(bar.add(0x60),5);
  const outer = enter(bar);
  hit(nil,5,17,8);
  apply.onLeave.call(outer,f.ptr(1));
  const live = held.finish();
  assert.equal(live.late_live_reads,0);
  const last = f.mark();
  assert.equal(last.error,null);
  assert(last.sequence>first.sequence && first.sequence>0);
  cursor();
  assert.deepEqual(read(0,first.sequence),prefix);
  const [events,notes] = read(0,last.sequence);
  ack(first.sequence);
  const tail = read(first.sequence,last.sequence);
  assert.deepEqual([...prefix[0],...tail[0]],events);
  assert.deepEqual([...prefix[1],...tail[1]],notes);
  ack(last.sequence);
  assert.deepEqual(read(last.sequence,last.sequence),[[],[]]);

  const hits = events.filter(e=>e.kind==='damage_settlement');
  assert.deepEqual(hits.map(e=>[e.damage_type,e.source===null]),[[1,false],[5,true]]);
  const commits = events.filter(e=>e.kind==='atomic_hp_commit').map(e=>e.proof.atomic_hp_commit);
  assert.equal(commits.length,2);
  const [barFrame, burstFrame] = commits[1].frames;
  assert.equal(burstFrame.parent_frame_id,barFrame.frame_id);
  assert.equal(burstFrame.event_sequence,hits[1].sequence);
  assert.equal(burstFrame.hp_loss,17);
  assert.deepEqual(commits.map(c=>c.components.flatMap(x=>(x.shield_layers??[]).map(l=>l.absorbed))),[[20],[8]]);
  const studyNotes = notes.filter(n=>n.kind==='native_settlement_study');
  assert.equal(studyNotes.length,enabled?3:0);
  if (enabled) {
    assert.deepEqual(studyNotes.map(n=>[n.id,n.parent,n.end]),[[1,null,2],[4,3,5],[3,null,6]]);
    for (const n of studyNotes) {
      assert.equal(n.role,'apply');
      assert(n.receiver && n.same_refs && n.completed===1 && n.enter && n.exit);
    }
    assert.deepEqual(studyNotes.slice(0,2).map(n=>n.frame_id),hits.map(h=>h.proof.atomic_hp_pending.frame_id));
  }
  // A non-paying request can still have native observations after the last
  // ACK. Simulate that call on the real study/store, with no next event.
  if(enabled){
    const mod=f.modifier(source,target,9,0,1), scope=ctx();
    module.open(scope,[target,mod]);
    assert.equal(module.stop(),null);
    module.close(scope,f.ptr(1));
  }
  assert.deepEqual(read(last.sequence,last.sequence),[[],[]]);
  ack(last.sequence);
  const reply=f.context.rpc.exports.stop();
  if (enabled) {
    const pending=reply.native_study_stop;
    assert.equal(pending.tail.acknowledged,last.sequence);
    assert.equal(pending.tail.sequence,last.sequence);
    assert.equal(pending.tail.eligible,1);
    assert.equal(pending.tail.contexts[0].eventSequence,last.sequence+1);
    assert.equal(pending.tail.contexts[0].context.role,'apply');
    assert.equal(pending.tail.contexts[0].context.end,pending.last_edge);
    if(process.argv.includes('--stop-json'))process.stdout.write(JSON.stringify(pending));
  } else assert(!('native_study_stop' in reply));
  cursor();
  return {positions,acks,early:JSON.stringify(early),bytes:JSON.stringify(events),
    diagnostics:JSON.stringify(notes.filter(n=>n.kind!=='native_settlement_study'))};
}
const plain = exercise(false);
assert.deepEqual(exercise(true),plain);
if(!process.argv.includes('--stop-json'))
  console.log('PASS: Native study leaves C8 events, cursors, repeated reads and ACKs unchanged');
