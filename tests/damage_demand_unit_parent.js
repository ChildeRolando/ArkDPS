'use strict';
// Replay both checkpoint policies through the production callbacks and owned
// bridge. Omitting a checkpoint never changes the lexical callback parent.
const assert = require('node:assert/strict');
const {scenario} = require('./damage_demand_branches.js');

assert(!process.env.DEMAND_BASELINE && !process.env.DEMAND_DIRECT, 'current owned replay required');

function replay(kind, trace, options) {
 const evidence = {points: [], ...options};
 const result = scenario(kind, trace, false, evidence);
 // Each scenario has its own vm context, including the quality report.
 return {result: JSON.parse(JSON.stringify(result)), ...evidence};
}

let pairs = 0, omitted = 0, rejected = 0;
for (const trace of [false, true]) {
 for (const kind of ['normal', 'nested_plain', 'nested_reentrant', 'receiver_other',
                     'token_nested', 'amiya_nested', 'nested_elemental', 'cross_frame', 'missing_target_uid']) {
  const before = replay(kind, trace, {omitEntry: false});
  const after = replay(kind, trace, {omitEntry: true});
  assert.deepEqual(after.result, before.result, kind + ': events, quality and owned read results');
  assert.deepEqual(after.contexts, before.contexts, kind + ': HP diagnostics');
  assert.equal(after.points.length, before.points.length);
  const nested = kind.includes('nested');
  assert.deepEqual(before.points[0].owners, nested ? ['1', '4'] : ['1']);
  for (const [i, original] of before.points.entries()) {
   const point = after.points[i];
   if (original.edge === 'leave') {
    assert.deepEqual(point, original, kind + ': return witnesses unchanged');
    continue;
   }
   assert(original.fields > 0 && original.segments > 0);
   assert.equal(original.lookups, 0, kind + ': no entry parent reads even when supplied');
   assert.deepEqual(point, {edge: 'entry', stackParent: original.stackParent,
                            owners: [], fields: 0, segments: 0, lookups: 0});
   omitted += original.owners.length;
  }
  pairs++;
  const {events, unknown, statuses, rejected: failed} = after.result;
  if (kind === 'missing_target_uid') {
   assert(failed && statuses.at(-1).edge === 'entry');
   assert(statuses.at(-1).summary.structural_gaps.includes('missing captured read body'));
   continue;
  }
  assert(statuses.every(step => step.complete));
  if (kind !== 'cross_frame') assert.equal(after.contexts.length > 0, trace, kind + ': HP tracing');
  const verified = events.filter(event => event.kind === 'damage_settlement' && event.settlement_complete);
  if (kind === 'nested_reentrant') {
   assert(unknown && verified.length === 0);
   assert.equal(after.result.firstIssue.reason, 'reused output modifier');
   assert.deepEqual(events.map(event => event.kind), ['damage', 'damage']);
  } else if (kind === 'receiver_other') {
   assert(unknown && events[0].kind === 'damage' && events[0].target === 'enemy_receiver');
   assert.equal(events[0].hp_before, undefined);
   assert.deepEqual(verified.map(event => event.amount), [10], 'independent next hit still settles');
  } else if (kind === 'cross_frame') {
   assert(unknown && events.length === 0);
  } else {
   assert.equal(unknown, false);
   assert.deepEqual(verified.map(event => event.amount), nested ? [10, 40] : [40]);
  }
 }

 // Dropping only the inner owner must fail even if an outer checkpoint has
 // the identical Modifier address. Current body fields cannot replace it.
 for (const kind of ['normal', 'nested_plain', 'nested_reentrant']) {
  for (const fault of ['dropOwner', 'dropOwnerUid']) {
   // The reused-modifier branch rejects ownership before inspecting the UID.
   if (kind === 'nested_reentrant' && fault === 'dropOwnerUid') continue;
   const {result, points} = replay(kind, trace, {omitEntry: true, [fault]: true});
   const end = result.statuses.at(-1), point = points.at(-1);
   assert(result.rejected && end.full === 'Unit.OnTakeDamage' && end.edge === 'leave');
   assert(point.lookups > 0 && result.events.length === 0);
   const owners = kind === 'normal' ? ['1'] : ['1', '4'];
   assert.deepEqual(point.owners, fault === 'dropOwner' ? owners.slice(0, -1) : owners);
   assert.deepEqual(end.summary.structural_gaps, [fault === 'dropOwner'
    ? 'missing exact parent checkpoint' : 'missing captured read parent.body']);
   rejected++;
  }
 }
}
console.log(JSON.stringify({kind:'unit_entry_parent_replay', pairs, omitted, rejected}));
