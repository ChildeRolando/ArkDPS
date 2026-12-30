'use strict';
// Reduced TW-8 callback order. The live receipt proves a UID change. The
// reset to zero and the positive-to-positive control are synthetic inputs.
const assert = require('node:assert/strict');
const path = require('node:path');
const vm = require('node:vm');
const {fixture} = require('./native_pc_frida_probe_fixture.js');

const fixed = value => BigInt(Math.round(value * 4294967296));
const token = 'token_10073_morphs_ghost';
const nominal = 2236.2478658573236;

function run(mode, version = 'guarded') {
  const ledger = version === 'ledger';
  const guarded = version === 'guarded' || ledger;
  const f = fixture({
    sourcePath: path.resolve(__dirname, '../event_probe_native_pc.js'),
    settlement: true, enemyHpState: true, nativeSourceCallbacks: true,
    globals: {
      arkdpsNativeAsyncCapture: version !== 'old_v5',
      arkdpsAtomicLedgerWire: version !== 'v7',
      arkdpsAtomicHpMain: version !== 'v7',
      arkdpsAtomicNominalResult: version !== 'v7',
      arkdpsCollectEnemyHpChanges: false, arkdpsAtomicHitEvidence:ledger,
    },
  });
  const rpc = f.context.rpc.exports;
  for (const [type, parent] of [[f.character, f.unitClass], [f.unitClass, f.entity],
    [f.enemyClass, f.entity], [f.entity, f.bObject], [f.bObject, f.ptr(0)]]) {
    f.write(type.add(0x58), parent);
  }
  rpc.mark();
  f.clock(2562, fixed(85.39991855621338));
  const source = f.unit('char_4152_morphs', 91);
  f.write(source.add(0x538).readPointer().add(0x6c), 2147484063);
  f.write(source.add(0x10), f.alloc());
  const target = f.unit(mode === 'enemy' ? 'enemy_real' : token, 115);
  if (mode === 'enemy' || mode === 'masked_enemy') f.write(target, f.enemyClass);
  if (mode === 'not_character') f.write(target, f.unitClass);
  f.write(target.add(0x25), 1);
  f.write(target.add(0x26), 0);
  f.write(target.add(0x40), fixed(1766));
  const mod = f.modifier(source, target, nominal, 0, 2);
  f.write(mod.add(8), 91);
  const apply = f.callback('ApplyModifier', f.entity);
  const take = f.callback('OnTakeDamage', f.unitClass);
  const hp = f.callback('SetHpInternal', f.entity);
  const outer = {threadId: 1}, inner = {threadId: 1};
  apply.onEnter.call(outer, [target, mod]);
  assert.equal(vm.runInContext(ledger?'!!atomicSourceReferenceClasses':'atomicSourceReferenceEnabled()', f.context), guarded);
  if (guarded) {
    assert.equal(outer.atomicSourceReference.status, 'valid');
    assert.equal(outer.atomicSourceReference.fresh, 91);
    assert.equal(outer.atomicSourceReference.cached, 91);
  }
  if (mode === 'hit_uid_changed') f.write(target.add(0x18), 116);
  take.onEnter.call(inner, [target, mod]);
  if (mode === 'retired') {
    assert.equal(outer.settlementDomainEntry.uid, 115);
    assert.equal(outer.targetHit.uid, 115);
    assert.equal(outer.targetHit.hpBefore, 1766);
  }
  if (mode === 'nested') {
    const child = {threadId: 1}, childMod = f.modifier(source, target, 0, 0, 2);
    f.write(childMod.add(8), 91);
    apply.onEnter.call(child, [target, childMod]);
    apply.onLeave.call(child);
  }
  const remaining = mode === 'alive' ? 1 : 0;
  const writer = {threadId: mode === 'cross_thread' ? 2 : 1};
  if (mode !== 'no_writer') hp.onEnter.call(writer, [target]);
  f.write(target.add(0x40), fixed(remaining));
  f.write(mod.add(0x48), fixed(remaining - 1766));
  if (mode !== 'no_writer') hp.onLeave.call(writer);
  if (mode === 'second_writer') {
    const second = {threadId: 1};
    hp.onEnter.call(second, [target]);
    hp.onLeave.call(second);
  }
  if (mode !== 'stable') f.write(target.add(0x18), mode === 'replacement' ? 116 : 0);
  if (mode === 'changed_id') f.write(target.add(0x148), f.managedString('token_changed'));
  if (mode === 'changed_type') f.write(mod.add(0x68), 3);
  if (mode === 'changed_frame') f.clock(2563, fixed(85.43325185775757));
  if (mode === 'source_conflict') f.write(mod.add(8), 92);
  take.onLeave.call(inner);
  if (mode === 'source_conflict') f.write(mod.add(8), 91);
  if (mode === 'restored') {
    // The output callback sees the reset. The same Apply then sees the
    // original UID again. Both observations must reach the domain check.
    const output = f.callback('OnAfterOutputDamage', f.entity), call = {threadId: 1};
    output.onEnter.call(call, [source, mod]);
    output.onLeave.call(call);
    assert.equal(outer.tokenRetired, true);
    f.write(target.add(0x18), 115);
  }
  apply.onLeave.call(outer);

  const mark = rpc.mark();
  assert.equal(mark.partial_damage_version, version === 'v7' ? 7 : 8);
  if (version !== 'v7') assert.equal(mark.atomic_hp_settlement_version, ledger ? 8 : 5);
  if (guarded) assert.equal(mark.atomic_source_reference_ready, true);
  const events = JSON.parse(vm.runInContext('JSON.stringify(queue)', f.context));
  assert(!events.some(e => e.kind === 'damage_settlement'), mode);
  if (ledger && mode === 'enemy') {
    // The enemy UID vanished after a real write. C8 retains the orphan
    // movement but cannot bind it to an original or issue a payment.
    assert.deepEqual(events.map(e => e.kind), ['atomic_hp_commit']);
    const body = events[0].proof.atomic_hp_commit;
    assert.equal(body.targets.length, 1);
    const [balance] = body.targets;
    assert.equal(balance.target_uid, '115');
    assert.equal(balance.verified, false);
    assert.equal(balance.hp_after, null);
    assert.equal(balance.unbound_hp_debit, 1766);
    assert.equal(balance.event_bound_hp_debit, 0);
    assert.deepEqual(body.transfers, [[body.root_frame_id, 'hp', 1766, 0, null]]);
    assert.deepEqual(body.frames.map(row => row.event_sequence), [null]);
    assert.deepEqual(body.observations.map(row => row.frame_id), [body.root_frame_id]);
    assert.deepEqual(body.components, []);
    assert.equal(mark.ledger_coverage.orphan_targets, 1);
    assert.equal(mark.ledger_coverage.orphan_hp, 1766);
  } else {
    assert(!events.some(e => e.kind === 'atomic_hp_commit'), mode);
    if (ledger) assert.equal(events.length, 0, mode);
  }
  if (!ledger && mode === 'retired') {
    assert.equal(outer.hpWriterCount, 1);
    assert.deepEqual(events.map(e => [e.kind, e.source_character_uid, e.target, e.amount]), [
      ['hp_damage', 2147484063, token, nominal], ['damage', 2147484063, token, nominal],
    ]);
    assert.equal(events[1].real_delta, -1766);
    assert.equal(events[1].hp_after, 0);
    assert.equal(events[1].killed, true);
  }
  const allowed = mode === 'stable' || (guarded && mode === 'retired');
  if (ledger) {
    const notes = JSON.parse(vm.runInContext("JSON.stringify(hpContext.map(x=>x.context))", f.context))
      .filter(x=>x.kind==='ledger_non_enemy_unit');
    assert.equal(notes.length, allowed ? 1 : 0, mode);
    assert.equal(mark.ledger_coverage.hits, 0);
    if (allowed) {
      assert.equal(mark.ledger_coverage.non_enemy_calls, 1);
      assert.equal(mark.ledger_coverage.non_enemy_samples, 1);
      const [observed] = notes;
      assert.equal(observed.source, 'char_4152_morphs');
      assert.equal(observed.source_character_uid, 2147484063);
      assert.equal(observed.source_instance_uid, 91);
      assert.equal(observed.target, token);
      assert.equal(observed.target_uid, 115);
      assert.equal(observed.damage_type, 2);
      assert.equal(observed.unit_input, nominal);
      assert.equal(observed.unit_output, nominal);
      assert.equal(observed.real_delta, -1766);
      assert.equal(observed.after_sequence, 0);
      assert.equal(observed.retired, mode === 'retired');
      assert.equal(observed.frame, 2562);
      assert.equal(observed.hp_before, 1766);
      assert.equal(rpc.readEvents(0, 0).hp_context.length, 0);
    }
  }
  assert.equal(mark.enemy_damage_unknown, !allowed, version + ' ' + mode);
  if (allowed) {
    assert.equal(mark.damage_settlement_first_issue, null);
    assert.equal(mark.damage_settlement_unlocalized_unknown, false);
    assert.equal(mark.damage_settlement_failure_samples.length, 0);
  } else {
    assert.equal(mark.damage_settlement_unlocalized_unknown, true, mode);
    if (mode === 'retired') {
      const issue = mark.damage_settlement_first_issue;
      assert.equal(issue.reason, 'unverified enemy settlement domain');
      assert.equal(issue.sequence, events[0].sequence);
      const detail = JSON.parse(mark.damage_settlement_failure_samples[0].failure_detail);
      assert.deepEqual([detail.domain, detail.entry, detail.current], ['uid_changed', 'unrelated', 'unrelated']);
    }
  }
}

for (const version of ['guarded', 'old_v5', 'v7', 'ledger']) {
  run('stable', version);
  run('retired', version);
}
for (const mode of ['enemy', 'masked_enemy', 'not_character', 'alive', 'replacement', 'hit_uid_changed',
  'changed_id', 'changed_type', 'changed_frame', 'no_writer', 'second_writer', 'cross_thread',
  'nested', 'source_conflict', 'restored']) {
  run(mode);
  run(mode,'ledger');
}
