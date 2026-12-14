'use strict';
const assert=require('node:assert/strict'),vm=require('node:vm');
const {run}=require('./event_probe_shield_native_chain_fixture');

function report(diagnostics,options={}){
 const plans=new Map();let c;
 const value=run(options.caseName??'mixed',{owned:true,skill:false,inspectStop:true,...options,diagnostics,
  onSharedReady({handle}){
   c=handle.f.context;const original=c.nativeCapturePlan;
   c.nativeCapturePlan=(...args)=>{const plan=original(...args);plans.set(args[0],plan);return plan;};
  }});
 const fields=[...plans.values()].flatMap(plan=>plan.fields);
 const state=vm.runInContext('({enabled:atomicDiagnostics,roots:atomicShieldTracePatterns.size,witness:atomicShieldTraceUnadmitted,sourceSamples:atomicSourceEndpointSamples})',c);
 return JSON.parse(JSON.stringify({events:value.events,mark:value.mark,replay:value.replay,stop:value.stopEvidence.reply,
  captures:value.batch.hp_context.filter(row=>row.shield_total_capture).map(row=>row.shield_total_capture),
  traces:value.batch.hp_context.filter(row=>row.shield_total_trace),state,
  fields:fields.map(field=>({name:field.name,role:field.role})),hookNames:[...plans.keys()]}));
}

const enabled=report(true),disabled=report(false),bad=report('1');
assert.deepEqual(disabled.events,enabled.events,'Diagnostics must not change business events or proof amounts');
assert.deepEqual(bad.events,disabled.events,'Only literal true enables diagnostics');
assert(enabled.traces.length>0&&enabled.fields.some(field=>field.name.startsWith('trace.')));
for(const result of [disabled,bad]){
 assert.equal(result.state.enabled,false);assert.equal(result.traces.length,0);
 assert(!result.fields.some(field=>field.name.startsWith('trace.')),'No diagnostic capture fields');
 assert.equal(result.state.roots,0);assert.equal(result.state.witness,null);assert.equal(result.state.sourceSamples,0);
 assert(!('atomic_diagnostic_tail'in result.stop));assert(!('atomic_diagnostic_unadmitted'in result.stop));
 assert.equal(result.mark.atomic_shield_total_ready,true);assert.equal(result.mark.atomic_shield_chain_ready,true);
 assert.equal(result.mark.atomic_source_reference_ready,true);
 assert.equal(result.captures[0].status,'verified');assert.equal(result.captures[0].amount,10);
 assert(result.fields.some(field=>field.name==='support.reentry_depth'),'Business chain capture remains');
 assert.equal(result.replay.late_live_reads,0);assert.deepEqual(result.replay.owned_read_failures,[]);
 assert.deepEqual(result.replay.projection_failures,[]);assert(result.replay.complete.every(Boolean));
}
// Negative business evidence must still reject with diagnostics disabled.
const faulty=report(false,{missingField:'support.reentry_depth'});
assert(faulty.captures.every(capture=>capture.status!=='verified'));
assert(faulty.events.filter(event=>event.kind==='atomic_hp_commit').every(event=>
 event.proof.atomic_hp_commit.components.every(component=>!component.shield_total)));
const matrix=[];
for(const options of [{caseName:'pure'},{caseName:'zero_resource'},{caseName:'negative'},
 {wrongContextCopy:true},{wrongRefWriteback:true},{staleSource:true},{virtualFault:'target_ignore'}]){
 const on=report(true,options),off=report(false,options);
 assert.deepEqual(off.events,on.events,'Diagnostic mode changed business for '+JSON.stringify(options));
 assert(!off.fields.some(field=>field.name.startsWith('trace.')));assert.equal(off.traces.length,0);
 matrix.push({options,events:off.events,diagnostic_fields:on.fields.length-off.fields.length});
}
process.stdout.write(JSON.stringify({enabled,disabled,bad,faulty,matrix}));
