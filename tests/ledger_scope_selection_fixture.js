'use strict';
// The actual native HP plan selects which records own a warm scope. Supply
// matching owned JS fields for those edges only. Neither version gets a scope
// for free from the target, finish or enclosing Apply.
const assert = require('node:assert/strict');
const {run} = require('./ledger_resource_flow_fixture');
const selections = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
function replay(edges,retirement,replace=-1,override=false){
 let position=0;
 function hpScope(name,edge){
  const index=position++, selected=edges[index];
  assert.equal(selected.name,name);
  assert.equal(selected.edge,edge);
  return index===replace?override:selected.scope_revision!==0;
 }
 const result=run({base:65,hp:25,layers:[null,null],retirement,hpScope});
 assert.equal(position,edges.length);
 assert.equal(result.replay.late_live_reads,0);
 if(override==='other_round'){
  // Even though the original value was restored before the Apply returned,
  // the intervening round changed the epoch. No partial root can leave.
  assert.equal(result.mark.error,'atomic HP root crossed its clock or scope');
  return {events:result.events,ack:result.ack};
 }
 assert.equal(result.mark.error,null);
 assert.equal(result.ack.acknowledged,result.events.length);
 const issue=result.batch.hp_context.find(row=>row.retirement_issue)?.retirement_issue;
 return {events:result.events,gaps:result.batch.ledger_coverage.gaps,issue};
}
const results={};
for(const [group,shapes] of Object.entries(selections)){
 const rows=results[group]={};
 for(const shape of ['inside','notify','wrapped','tree','returned']){
  rows[shape]=replay(shapes[shape],shape);
 }
}
results.removed=selections.tracking.wrapped.flatMap((edge,i)=>edge.scope_revision?
 [replay(selections.tracking.wrapped,'wrapped',i)]:[]);
const notify=selections.tracking.notify;
results.mutated=['unknown_revision','other_round'].map(change=>replay(notify,'notify',notify.length-1,change));
process.stdout.write(JSON.stringify(results));
