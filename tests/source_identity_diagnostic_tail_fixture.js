'use strict';
// Actual producer endpoint and stop selector over owned callback replay.
// This does not attach a game or execute the pinned PE.
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const {run}=require('./event_probe_shield_native_chain_fixture');
let fixture;
const report=run('mixed',{owned:true,staleSource:true,skill:false,afterBuffs:({f})=>{fixture=f;}});
assert(fixture);assert.equal(report.mark.error,null);
assert.equal(report.events.length,0);
assert.equal(report.replay.late_live_reads,0);
assert.equal(report.replay.owned_read_failures.length,0);
assert.equal(report.replay.projection_failures.length,0);
const state=()=>JSON.parse(vm.runInContext('JSON.stringify({sequence:eventStore.sequence,acknowledged:eventStore.acknowledged,read_through:eventStore.readThrough,bytes:eventStore.retainedBytes,contexts:eventStore.contexts.length})',fixture.context));
const before=state(),stopped=fixture.context.rpc.exports.stop(),after=state();
assert.deepEqual(after,before,'stop inspection must preserve business/store watermarks');
assert.equal(before.sequence,0);assert.equal(before.acknowledged,0);assert.equal(before.read_through,0);
const producerTail=stopped.atomic_diagnostic_tail;
assert(producerTail);
const sourceRows=producerTail.contexts.filter(row=>row.context.kind==='source_identity_hp_endpoints');
assert.equal(sourceRows.length,1);
const note=sourceRows[0];
assert.equal(note.eventSequence,1);assert.equal(note.context.kind,'source_identity_hp_endpoints');
assert.equal(note.context.source,null);assert.equal(note.context.target_uid,501);
assert.equal(note.context.hp_before,100);assert.equal(note.context.hp_current,70);
assert.equal(note.context.observed_hp_drop,30);assert.equal(note.context.hp_identity_verified,true);
assert.equal(note.context.entry_cached_uid,10);assert.equal(note.context.entry_fresh_uid,11);
assert.equal(note.context.return_cached_uid,10);assert.equal(note.context.return_fresh_uid,11);
assert(Object.isFrozen(producerTail)&&Object.isFrozen(note)&&Object.isFrozen(note.context));
// Independently cover EOF with only this actual producer row. The real mixed
// schedule also emits a negative trace marker; it is preserved above, not
// deleted to manufacture a source-only production result.
const c=vm.createContext({});
vm.runInContext(fs.readFileSync('event_probe_store.js','utf8')+'\nglobalThis.Store=ArkdpsEventStore;',c);
const store=new c.Store({maxBytes:4*1024*1024});store.appendContext(1,note.context);
const sourceState=()=>({sequence:store.sequence,acknowledged:store.acknowledged,read_through:store.readThrough,bytes:store.retainedBytes});
const sourceBefore=sourceState(),tail=store.retainedContextSnapshot({maxContexts:33,maxBytes:3*1024*1024}),sourceAfter=sourceState();
assert.deepEqual(sourceAfter,sourceBefore);assert.equal(store.snapshot(0,0).hp_context.length,0);
assert.equal(tail.contexts.length,1);assert.equal(tail.contexts[0].eventSequence,1);
assert(Object.isFrozen(tail)&&Object.isFrozen(tail.contexts[0].context));
process.stdout.write(JSON.stringify({tail,producer_stop_tail:producerTail,before,after,source_before:sourceBefore,source_after:sourceAfter,events:report.events,source_keys:Object.keys(note.context).sort(),
 readonly_future_eof:true,domain:'Actual producer owned callback replay and store; not game, not PE execution'}));
