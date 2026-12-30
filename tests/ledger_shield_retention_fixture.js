'use strict';
// Friendly absorption remains a real event. The per-frame maps used by the
// legacy damage writer have no owner in the C8 assembly.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {harness} = require('./event_probe_atomic_ledger_fixture');

const {f, source, explicit, enemy, spawn, apply} = harness({
  main:true, hitEvidence:true, shieldExecute:true, sourceCid:'char_147_shining',
});
const state = code => vm.runInContext(code, f.context);
const buff = f.alloc(), bb = f.alloc(), array = f.alloc();
f.write(buff, f.buffClass);
f.write(buff.add(0x18), source);
f.write(buff.add(0x27c), 1);
f.write(buff.add(0xb8), bb);
f.write(buff.add(0x218), 500);
f.write(bb.add(0x18), 1);
f.write(bb.add(0x10), array);
f.write(array.add(0x20), f.text('dynamic'));
const buffHook = f.callback('OnTakeDamage', f.buffClass);
const block = f.callback('_AssignDynamicVar', f.blockDamage);
const mod = f.modifier(source, explicit, 10, 0, 1);
const keys = ['shining_s_2', 'unsupported_owned_shield'].map(key => f.text(key));
for (let frame = 31; frame < 35; frame++) {
  f.clock(frame, (BigInt(frame) << 32n) / 30n);
  for (const key of keys) {
    const parent = {threadId:1}, call = {threadId:1};
    f.write(buff.add(0x208), key);
    f.write(array.add(0x28), 15);
    buffHook.onEnter.call(parent, [buff, mod]);
    block.onEnter.call(call, [f.ptr(0), bb, mod, f.ptr(0), f.ptr(10n << 32n)]);
    f.write(array.add(0x28), 5);
    block.onLeave.call(call);
    buffHook.onLeave.call(parent);
  }
}
const amounts = state('queue.filter(e => e.kind === "shield_absorbed").map(e => e.amount)');
assert.deepEqual(Array.from(amounts), [10, 10, 10, 10]);
assert.equal(state('shieldUnknown'), true);
const diag = state('__arkdpsRetentionDiagnostics()');
for (const key of ['shield_frames', 'shield_targets', 'shield_unknown_frames', 'shield_unknown_targets']) {
  assert.equal(diag[key], 0, key);
}
const target = enemy('enemy_shield', 503);
f.write(target.add(0x40), 100n << 32n);
const owner = spawn(f.modifier(source, target, 10, 0, 1), target);
assert.equal(state('!!activeModifiers.get(1).at(-1).unclockedShield'), false);
state('markUnclockedShield(null, null)');
assert.equal(state('!!activeModifiers.get(1).at(-1).unclockedShield'), false);
state('markUnclockedShield(null)');
assert.equal(state('activeModifiers.get(1).at(-1).unclockedShield'), true);
apply.onLeave.call(owner);
