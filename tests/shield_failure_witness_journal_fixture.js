'use strict';
// Real producer raw failures and RPCstop. No injected witness or money fact.
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const {run}=require('./event_probe_shield_native_chain_fixture');
function sameFieldDifferentValues(){
 // Reuse the independent oracle's one Probe/Store/driver path and real
 // two-root scalar inputs. No producer source or witness is edited.
 return require('./shield_native_failure_witness_fixture').sameVmSameField();
}
function blockNodeMonitor(){
 const execute=disableWitness=>{let changed=false,fixture;
  const result=run('mixed',{owned:true,inspectStop:true,
   configureActions:({f,node})=>{fixture=f;f.write(node.add(8),f.alloc());
    if(disableWitness)vm.runInContext('atomicShieldFailureWitness=()=>null;',f.context);},
   afterBody:({label,args,f})=>{if(!changed&&label==='block'){
    f.write(args[0].add(0x1c),1);changed=true;}}
  });
  assert(fixture&&changed);assert.equal(result.mark.error,null);assert.equal(result.mark.active,0);
  assert.equal(result.replay.late_live_reads,0);assert.deepEqual(result.replay.owned_read_failures,[]);
  assert.deepEqual(result.replay.projection_failures,[]);return result;
 };
 const result=execute(false),control=execute(true);
 assert.equal(JSON.stringify(result.events),JSON.stringify(control.events));
 result.business_exact=true;return result;
}
function reports(){
 const out={};
 for(const[name,offset]of [['origin_atk',0x80],['origin_value',0x88]]){
  const execute=disableWitness=>{let f,writes=0;
   const report=run('mixed',{owned:true,
    configureActions:({f:fixture})=>{if(disableWitness)vm.runInContext('atomicShieldFailureWitness=()=>null;',fixture.context);},
    afterBuffs:({f:fixture,original})=>{f=fixture;f.write(original.add(offset),123n*4294967296n);writes++;}});
   assert(f);assert.equal(writes,1);assert.equal(report.mark.error,null);assert.equal(report.mark.active,0);
   assert.equal(report.replay.late_live_reads,0);assert.deepEqual(report.replay.owned_read_failures,[]);
   assert.deepEqual(report.replay.projection_failures,[]);return{f,report,writes};
  };
  const {f,report,writes}=execute(false),control=execute(true);
  assert.equal(JSON.stringify(report.events),JSON.stringify(control.report.events),'Witness must not affect any business byte');
  const state=()=>JSON.parse(vm.runInContext('JSON.stringify({sequence:eventStore.sequence,acknowledged:eventStore.acknowledged,read_through:eventStore.readThrough,bytes:eventStore.retainedBytes,contexts:eventStore.contexts.length})',f.context));
  const before=state(),stopped=f.context.rpc.exports.stop(),after=state();assert.deepEqual(after,before);
  const tail=stopped.atomic_diagnostic_tail;assert(tail);
  const notes=tail.contexts.filter(r=>r.context.shield_total_trace?.failure_witness);assert.equal(notes.length,1);
  const note=notes[0],trace=note.context.shield_total_trace;
  assert.equal(trace.selection.reason,'aggregate_changed');assert.equal(trace.selection.stage,'apply');
  assert.equal(trace.failure_witness.check,'root_closing');assert.equal(trace.failure_witness.role,'apply');
  assert.equal(trace.failure_witness.point,'leave');assert.equal(trace.failure_witness.status,'available');
  assert(Object.isFrozen(tail)&&Object.isFrozen(note.context)&&Object.isFrozen(trace.failure_witness));
  // Independently check future EOF with the complete actual producer note.
  // No producer event is removed to manufacture this Store-only condition.
  const c=vm.createContext({});vm.runInContext(fs.readFileSync('event_probe_store.js','utf8')+'\nglobalThis.Store=ArkdpsEventStore;',c);
  const store=new c.Store({maxBytes:4*1024*1024});store.appendContext(1,note.context);
  const s=()=>({sequence:store.sequence,acknowledged:store.acknowledged,read_through:store.readThrough,bytes:store.retainedBytes});
  const futureBefore=s(),future=store.retainedContextSnapshot({maxContexts:33,maxBytes:3*1024*1024}),futureAfter=s();
  assert.deepEqual(futureAfter,futureBefore);assert.equal(store.snapshot(0,0).hp_context.length,0);
  assert.equal(future.contexts[0].eventSequence,1);
  out[name]={offset,writes,before,after,tail,future,futureBefore,futureAfter,
   events:report.events,control_events:control.report.events,replay:report.replay,business_exact:true};
 }
 return out;
}
module.exports={reports,sameFieldDifferentValues,blockNodeMonitor};
if(require.main===module)process.stdout.write(JSON.stringify(process.argv[2]==='same_field'?sameFieldDifferentValues():process.argv[2]==='block_monitor'?blockNodeMonitor():reports()));
