'use strict';
// Two different actual owned provenance failures with identical unknown-source reason.
const assert=require('node:assert/strict'),{run}=require('./event_probe_shield_native_chain_fixture');
const cases={getter_replaced:{hotfix:{key:'Modifier',field:'__Hotfix0_get_source'}},
 getter_unavailable:{missingField:'total.source_getter'}};
function reports(){const out={};for(const[name,options]of Object.entries(cases)){
 const r=run('mixed',{owned:true,skill:false,inspectStop:true,...options});
 assert.equal(r.mark.error,null);assert.equal(r.events.length,0);assert.equal(r.mark.sequence,0);
 assert.equal(r.replay.late_live_reads,0);assert.deepEqual(r.replay.owned_read_failures,[]);
 assert.deepEqual(r.replay.projection_failures,[]);assert.deepEqual(r.stopEvidence.before,r.stopEvidence.after);
 const tail=r.stopEvidence.reply.atomic_diagnostic_tail;assert(tail);
 const notes=tail.contexts.filter(row=>row.context.kind==='source_identity_hp_endpoints');assert.equal(notes.length,1);
 const point=notes[0].context;
 assert.equal(point.entry_source_check,name);assert.equal(point.return_source_check,name);
 assert.equal(point.reason,'source_evidence_unavailable');assert.equal(point.source,null);
 assert.equal(point.hp_before,100);assert.equal(point.hp_current,70);assert.equal(point.observed_hp_drop,30);
 assert.equal(point.target_uid,501);assert.equal(notes[0].eventSequence,1);
 assert.equal(tail.sequence,0);assert.equal(tail.acknowledged,0);assert.equal(tail.read_through,0);
 out[name]={tail,point,events:r.events,before:r.stopEvidence.before,after:r.stopEvidence.after,replay:r.replay};
}return out;}
module.exports={reports};if(require.main===module)process.stdout.write(JSON.stringify(reports()));
