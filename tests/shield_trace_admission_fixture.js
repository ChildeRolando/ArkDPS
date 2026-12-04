'use strict';
// Admission/backpressure boundary only. The backlog and byte limit are owned
// fault injections; no game schedule or money authority is established here.
const vm=require('node:vm'),assert=require('node:assert/strict');
const {setup,run}=require('./event_probe_shield_total_trace_fixture');
const state=c=>vm.runInContext('({sequence,acknowledged:eventStore.acknowledged,readThrough:eventStore.readThrough,contexts:hpContext.length,dropped:hpContextDropped,bytes:eventStore.retainedBytes,quota:{...atomicShieldTraceQuota},patterns:atomicShieldTracePatterns.size})',c);
const traces=batch=>batch.hp_context.filter(row=>row.shield_total_trace).map(row=>row.shield_total_trace);
const control=run('pure');
function recover(kind){
 const h=setup(),c=h.f.context;
 if(kind==='count')vm.runInContext("for(let i=0;i<HP_CONTEXT_BUFFER_LIMIT;i++)eventStore.appendContext(1,{kind:'owned_backlog',index:i});",c);
 else vm.runInContext('eventStore.maxBytes=20000;',c);
 const before=state(c),first=run('pure',{sharedHandle:h}),afterFirst=state(c);
 assert.equal(first.batch.error,null);assert.equal(JSON.stringify(first.events),JSON.stringify(control.events));
 const acknowledgement=c.rpc.exports.ackEvents(first.mark.sequence);assert.equal(acknowledgement.error,null);
 vm.runInContext('eventStore.maxBytes=64*1024*1024;',c);
 const afterAck=state(c),second=run('pure',{sharedHandle:h});
 const batch=c.rpc.exports.readEvents(afterAck.sequence,second.mark.sequence);assert.equal(batch.error,null);
 return {before,after_first:afterFirst,first_traces:traces(first.batch),after_ack:afterAck,
  after_second:state(c),second_traces:traces(batch),first_events_unchanged:true,second_events:batch.events.length};
}
const future=setup(),c=future.f.context;
const prior=run('pure',{sharedHandle:future});assert.equal(c.rpc.exports.ackEvents(prior.mark.sequence).error,null);
const beforeFuture=state(c);
vm.runInContext(`
 const ownedPending={scope:{shieldTraceRoot:{edges:[],aliases:new Map(),invocations:new Map(),cost:0,
  truncated:false,unavailable:false,positive:true,modeMask:0,closeMask:0,
  failure:{reason:'identity_changed',stage:'apply'}}}};
 const proposal=atomicShieldTracePublish(ownedPending);
 if(!proposal)throw Error('Missing distinct diagnostic proposal');
 recordHpContext({kind:'atomic_settlement_shadow',root_frame_id:987,shield_total_trace:proposal},false);
 `,c);
const afterFuture=state(c),futureNotes=vm.runInContext('hpContext.map(x=>({eventSequence:x.eventSequence,hasTrace:!!x.context.shield_total_trace}))',c);
const ordinaryFuture=c.rpc.exports.readEvents(afterFuture.sequence,afterFuture.sequence);
assert.equal(ordinaryFuture.error,null);assert.equal(ordinaryFuture.events.length,0);assert.equal(traces(ordinaryFuture).length,0);
const beforeStop=state(c),stopFuture=c.rpc.exports.stop(),afterStop=state(c);
const sameOwned=vm.runInContext('hpContext[0]',c)===stopFuture.atomic_diagnostic_tail.contexts[0];
function rescue(kind){
 const h=setup(),context=h.f.context;
 if(kind==='count')vm.runInContext("for(let i=0;i<HP_CONTEXT_BUFFER_LIMIT;i++)eventStore.appendContext(1,{kind:'owned_backlog',index:i});",context);
 else vm.runInContext('eventStore.maxBytes=20000;',context);
 const first=run('pure',{sharedHandle:h});assert.equal(first.batch.error,null);
 assert.equal(JSON.stringify(first.events),JSON.stringify(control.events));
 const before=state(context),stopped=context.rpc.exports.stop(),after=state(context);
 const unadmitted=stopped.atomic_diagnostic_unadmitted;
 assert(unadmitted&&Object.isFrozen(unadmitted)&&Object.isFrozen(unadmitted.context));
 return {before,after,unadmitted,first_traces:traces(first.batch),first_events_unchanged:true,
  commit_sequences:first.events.filter(event=>event.kind==='atomic_hp_commit').map(event=>event.sequence)};
}
process.stdout.write(JSON.stringify({scope:'Real producer admission/ACK and injected count/byte backpressure; not native game or amount verification.',
 count:recover('count'),bytes:recover('bytes'),rescue_count:rescue('count'),rescue_bytes:rescue('bytes'),
 future:{before:beforeFuture,after:afterFuture,notes:futureNotes,before_stop:beforeStop,after_stop:afterStop,
  ordinary_read_traces:traces(ordinaryFuture),stop:stopFuture,same_owned_reference:sameOwned}}));
