'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const c=vm.createContext({});
vm.runInContext(fs.readFileSync('event_probe_store.js','utf8')+'\nglobalThis.Store=ArkdpsEventStore;',c);
const store=new c.Store({maxBytes:4*1024*1024});
for(let sequence=1;sequence<=4;sequence++)store.append({sequence,kind:'owned-test'});
store.served(4);assert.equal(store.ack(4).acknowledged,4);
const context={kind:'atomic_settlement_shadow',version:1,root_frame_id:1,
 shield_total_trace:{version:1,domain:'instrumented_edges_only',edges:[]}};
store.appendContext(5,context);
const before={sequence:store.sequence,ack:store.acknowledged,served:store.readThrough,bytes:store.retainedBytes};
const tail=store.retainedContextSnapshot({select:note=>note.shield_total_trace!==undefined});
assert.equal(tail.contexts.length,1);assert.equal(tail.contexts[0].eventSequence,5);
assert.equal(store.snapshot(4,4).hp_context.length,0);
assert(Object.isFrozen(tail)&&Object.isFrozen(tail.contexts)&&Object.isFrozen(tail.contexts[0].context));
assert.deepEqual({sequence:store.sequence,ack:store.acknowledged,served:store.readThrough,bytes:store.retainedBytes},before);
for(let i=1;i<64;i++)store.appendContext(5,{...context,root_frame_id:i+1});
const limited=store.retainedContextSnapshot({maxContexts:2,maxBytes:2048});
assert(limited.contexts.length<=2&&limited.bytes<=2048&&limited.omitted===64-limited.contexts.length);
for(const options of [{maxContexts:0},{maxContexts:129},{maxBytes:1023},{maxBytes:5000000},{select:7}])
 assert.throws(()=>store.retainedContextSnapshot(options));
store.append({sequence:5,kind:'owned-test'});store.served(5);assert.equal(store.ack(5).acknowledged,5);
assert.equal(store.retainedBytes,0);assert.equal(store.contexts.length,0);
assert.equal(tail.contexts[0].eventSequence,5);
process.stdout.write(JSON.stringify({tail,limited_count:limited.contexts.length,omitted:limited.omitted,
 unchanged_money_watermarks:true,released_only_after_actual_event_read_and_ack:true}));
