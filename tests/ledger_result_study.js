'use strict';
// Verify that a result observation can change without authorizing a different payment.
const assert = require('node:assert/strict');
const {run} = require('./ledger_owner_roles_fixture');
function trial(code, options={}) {
  const r=run({study:true,actor:'named',returnCode:code,...options});
  assert.equal(r.mark.error,null);
  assert.equal(r.replay.late_live_reads,0);
  assert.equal(r.ack.acknowledged,r.events.length);
  assert.equal(r.batch.hp_context_dropped,0);
  const notes=r.batch.hp_context.filter(x=>x.kind==='apply_result_study');
  assert.equal(notes.length,r.events.filter(x=>x.kind==='damage_settlement').length);
  for(const n of notes) {
    const e=r.events.find(x=>x.sequence===n.event_sequence);
    assert.equal(n.target_uid,e.target_uid);
    assert.equal(n.frame_id,e.proof.atomic_hp_pending.frame_id);
    assert.equal(r.events.find(x=>x.sequence===n.commit_sequence).kind,'atomic_hp_commit');
  }
  return {notes,events: JSON.stringify(r.events)};
}
const base=trial(1);
const normal=run({actor:'named',returnCode:1});
assert.equal(JSON.stringify(normal.events),base.events);
assert.equal(normal.batch.hp_context.filter(n=>n.kind==='apply_result_study').length,0);
for(const [code,expected] of [[1,1],[0,0],[0x1101,1],[0x1100,0],[3,null],[undefined,null]]) {
  const t=trial(code);
  assert.equal(t.notes[0].completed,expected);
  assert.equal(t.notes[0].entered,'0');
  assert.equal(t.notes[0].returned,String(-25n<<32n));
  assert.equal(t.events,base.events);
}
const [pure]=trial(1,{move:0,layers:[20]}).notes;
assert.deepEqual([pure.completed,pure.before,pure.after,pure.returned],[1,20,0,'0']);
const nested=trial(1,{outer:'same'}).notes;
assert.equal(nested.length,2);
assert.equal(nested.find(n=>n.event_sequence===1).completed,1);
assert.equal(nested.find(n=>n.event_sequence===2).completed,null);
assert.notEqual(nested[0].returned,nested[1].returned);
console.log('PASS: Apply result remains separate from the receipt, HP, identity, and ACK');
