'use strict';
const path = require('node:path');
const {fixture} = require('./native_pc_frida_probe_fixture.js');
const {world} = require('./native_pc_autochess_context_fixture.js');
const {install: ownCallbacks} = require('./interleaved_parent_owned_callbacks.js');

const fixed = value => BigInt(Math.round(value * 4294967296));
const actorId = 'char_4010_etlchi';
const sourceRoot = process.env.ARKDPS_PROBE_FIXTURE_ROOT ?? path.join(__dirname, '..');
const sample = {
  targetId: 'enemy_1433_dsbasi', frame: 482, time: 482 / 30,
  maxBefore: 3715, maxAfter: 3640, hpBefore: 3715, hpRebased: 3640,
  hpAfter: 2905.149996191263, nominal: 734.8500038087368, debit: 734.8500038087368,
};
const lethal = {
  ...sample, maxBefore: 3802, maxAfter: 3727, hpBefore: 554,
  hpRebased: 554 * 3727 / 3802, hpAfter: 0, debit: 554 * 3727 / 3802,
};

function run(platform, row, fault = null, owned = false) {
  const fixtureOptions = {
    settlement: true, enemyHpState: true, researchHpReference: false,
    globals: {arkdpsCollectEnemyHpChanges: false},
  };
  const f = owned ? world({platform, fixtureOptions}) : fixture({
    ...fixtureOptions, platform,
    sourcePath: path.join(sourceRoot, platform === 'native_pc' ? 'event_probe_native_pc.js' : 'event_probe_android2791.js'),
  });
  f.write(f.enemyClass.add(0x58), f.entity);
  f.write(f.entity.add(0x58), f.bObject);
  f.write(f.bObject.add(0x58), f.ptr(0));
  if (owned) {
    for (const [index, player] of f.players) f.write(player.add(0x18), f.text(String(index)));
    f.write(f.roleData[3].add(0x50), f.text(actorId));
    f.write(f.roleData[3].add(0x6c), 1010);
    f.write(f.center.add(0x3c), 7);
  }
  f.context.rpc.exports.mark();
  f.clock(row.frame, fixed(row.time));
  const actor = f.unit(actorId, 10);
  const target = f.unit(row.targetId, 12);
  f.write(target, f.enemyClass);
  f.write(target.add(0x25), 1);
  f.write(target.add(0x26), 0);
  f.write(target.add(0x40), fixed(row.hpBefore));
  const attributes = f.alloc(), cache = f.alloc();
  f.write(target.add(0xb0), attributes);
  f.write(attributes.add(0x68), cache);
  f.write(cache.add(0x18), 1);
  f.write(cache.add(0x20), 0n);
  f.write(cache.add(0x28), fixed(row.maxBefore));
  f.write(cache.add(0x30), 1);

  const held = owned ? ownCallbacks(f, [actor, target], {hpWriters: true}) : null;
  const apply = f.callback('ApplyModifier', f.entity);
  const take = f.callback('OnTakeDamage', f.unitClass);
  const dirty = f.callback('OnAttributeDirty', f.entity);
  const setter = f.callback('SetHpInternal', f.entity);
  const modifier = f.modifier(actor, target, row.nominal, 0, 1);
  const outer = {threadId: 1}, hit = {threadId: 1};
  apply.onEnter.call(outer, [target, modifier]);
  take.onEnter.call(hit, [target, modifier]);
  take.onLeave.call(hit);

  // The fixture supplies the callback boundaries and held values. The live
  // archive gives the initial, intermediate and final HP plus the native debit.
  const adjustment = {threadId: 1};
  const ratioSetter = {threadId: fault === 'concurrent_setter' ? 2 : 1};
  const resizedHp = row.hpRebased - (fault === 'fake_rebase' ? 2 : 0);
  if (fault !== 'unobserved_rebase') {
    dirty.onEnter.call(adjustment, [target, f.ptr(0), f.ptr(fixed(row.maxBefore))]);
  }
  setter.onEnter.call(ratioSetter, [target]);
  f.write(cache.add(0x28), fixed(row.maxAfter));
  f.write(target.add(0x40), fixed(resizedHp));
  setter.onLeave.call(ratioSetter);
  if (fault !== 'unobserved_rebase') dirty.onLeave.call(adjustment);

  const damageSetter = {threadId: 1};
  setter.onEnter.call(damageSetter, [target]);
  f.write(target.add(0x40), fixed(row.hpAfter - (fault === 'unmatched_debit' ? 1 : 0)));
  setter.onLeave.call(damageSetter);
  f.write(modifier.add(0x48), fixed(-row.debit));
  apply.onLeave.call(outer);
  const heldResult = held?.finish();
  const mark = f.context.rpc.exports.mark();
  const batch = f.context.rpc.exports.readEvents(0, mark.sequence);
  return {batch, mark, writerAttempts: outer.hpWriterCount, heldResult};
}

const reports = {};
for (const platform of ['native_pc', 'mumu']) {
  reports[platform] = {
    live_shape: run(platform, sample),
    lethal: run(platform, lethal),
  };
  for (const fault of ['unobserved_rebase', 'concurrent_setter', 'fake_rebase', 'unmatched_debit']) {
    reports[platform][fault] = run(platform, sample, fault);
  }
}
reports.native_pc.owned_autochess = run('native_pc', sample, null, true);
process.stdout.write(JSON.stringify(reports));
