'use strict';

// Replay the self-owned scene into the existing PC C8 worker fixture. Only the
// fixture's memory, dispatch and end-of-scene signal are simulated here.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {harness} = require('../event_probe_atomic_ledger_fixture');
const {install} = require('../interleaved_parent_owned_callbacks');

function replay(rows) {
  assert(!process.env.ARKDPS_PROBE_FIXTURE_ROOT, 'current C8 writer required');
  const {f, source, explicit, enemy} = harness({main: true, hitEvidence: true, shieldExecute: true});
  const actors = new Map([[10, source], [11, explicit]]);
  const target = enemy('enemy_owned', rows[0][9]);
  const fixed = n => BigInt(n) << 32n;
  const frame = rows[0][7];
  assert(Number.isSafeInteger(frame) && frame > 0 && rows.every(row => row[7] === frame),
         'owned scene crossed frames');
  // Only the frame is observed. The synthetic clock advances at 30 frames/s.
  f.clock(frame, fixed(frame) / 30n);
  const opening = f.mark();
  assert(!opening.error && !opening.retry && !opening.stopped);
  assert.equal(opening.active, 0);
  assert.equal(opening.sequence, 0);
  const hp = target.add(0x40);
  f.write(hp, fixed(rows[0][13]));
  const held = install(f, [source, explicit, target], {hpWriters: true});
  const apply = f.callback('ApplyModifier', f.entity);
  const setter = f.callback('SetHpInternal', f.entity);
  const calls = new Map();
  for (const [, kind, phase, id, parent, , threadId, , ...values] of rows) {
    if (phase === 0) calls.set(id, {receiver: {threadId}});
    const call = calls.get(id);
    if (kind === 7) {
      if (phase === 0) setter.onEnter.call(call.receiver, [target]);
      else {
        f.write(hp, fixed(values[1]));
        setter.onLeave.call(call.receiver);
      }
    } else {
      const [uid, , type, nominal, delta, , parentDelta] = values;
      if (phase === 0) {
        // The extra value is observed on child entry, never copied back
        // from a later parent return or inferred from the target's balance.
        if (parent) f.write(calls.get(parent).modifier.add(0x48), fixed(parentDelta));
        call.modifier = f.modifier(actors.get(uid), target, nominal, delta, type);
        apply.onEnter.call(call.receiver, [target, call.modifier, f.ptr(0)]);
      } else {
        f.write(call.modifier.add(0x48), fixed(delta));
        apply.onLeave.call(call.receiver);
      }
    }
    if (phase === 1) calls.delete(id);
  }
  const evidence = held.finish();
  assert.equal(evidence.late_live_reads, 0);
  assert.deepEqual(evidence.complete, rows.map(() => true));
  const api = f.context.rpc.exports;
  const mark = api.mark(), live = api.readEvents(0, mark.sequence);
  f.write(f.controller.add(0x228), 3);
  const destroy = f.callback('OnDestroy', f.controllerClass), call = {threadId: rows[0][6]};
  destroy.onEnter.call(call, [f.controller]);
  destroy.onLeave.call(call);
  const end = api.mark(), tail = api.readTerminalEvents(0, end.sequence);
  for (const reply of [mark, live, end, tail]) {
    assert(!reply.error && !reply.retry && !reply.stopped);
    assert.equal(reply.partial_damage_version, 8);
    assert.equal(reply.atomic_hp_settlement_version, 8);
    assert.equal(reply.atomic_hp_pending_frames, 0);
  }
  assert.equal(mark.sequence, end.sequence);
  assert.equal(mark.active, 0);
  assert.equal(end.terminal_boundary.sequence, end.sequence);
  assert.equal(end.terminal_boundary.active, 0);
  assert.equal(end.terminal_boundary.frame, rows[0][7]);
  assert.equal(tail.terminal_only, true);
  assert.equal(tail.after, 0);
  assert.equal(tail.through, end.sequence);
  assert.deepEqual(tail.terminal_boundary, end.terminal_boundary);
  assert.deepEqual(tail.events, live.events);
  assert.equal(tail.events.length, end.sequence);
  assert(tail.events.every(event => event.frame === frame));
  const receipt = api.ackEvents(tail.through);
  assert.equal(receipt.error, null);
  assert.equal(receipt.acknowledged, end.sequence);
  return {events: tail.events, terminal_sequence: end.sequence, late_live_reads: evidence.late_live_reads,
          ack: receipt.acknowledged};
}

process.stdout.write(JSON.stringify(replay(JSON.parse(fs.readFileSync(0, 'utf8')))));
