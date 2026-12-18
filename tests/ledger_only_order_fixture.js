'use strict';
// Synthetic input controls only the child order and the observed HP writes.
// Do not publish fixtures containing expected payouts as event evidence.
const vm = require('node:vm');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const {harness} = require('./event_probe_atomic_ledger_fixture');
const fixed = amount => BigInt(amount) << 32n;

function run(parentFirst, owners, split, element) {
  const {f, source, explicit, apply, writeHp, enemy, spawn} = harness({
    main: true, hitEvidence: true, shieldExecute: true,
  });
  const target = enemy('enemy_nested', 501), other = enemy('enemy_second', 502);
  f.write(target.add(0x40), fixed(100));
  f.write(other.add(0x40), fixed(100));
  // Record calls even if the runtime catches exceptions in optional observers.
  f.context.retired = [];
  for (const name of ['damageSettlement', 'settleDamage', 'finalizeUnverifiedSettlement',
                      'verifiedTargetSettlement', 'captureParentBeforeNestedSettlement',
                      'beginModifierHpWriter', 'finishModifierHpWriter', 'matchOutputSettlement',
                      'overkillEvidence', 'settleSourcelessBurst', 'atomicHpWrite', 'atomicMaxHpRebase',
                      'atomicFinishedWriterMatches', 'createLegacyShieldFrames', 'noteShield',
                      'shieldTotal', 'shieldContextUnknown', 'noteLegacyShieldUnknown']) {
    assert.equal(vm.runInContext('typeof ' + name, f.context), 'undefined', name);
    vm.runInContext(name + ' = () => { retired.push("' + name + '"); throw Error("retired"); };', f.context);
  }
  let a = 100, b = 100;
  const parent = spawn(f.modifier(source, target, 20, 0, 1), target);
  // Two writes by one owner can straddle multiple independent child writes.
  if (parentFirst) writeHp(target, a -= 8);
  for (let i = 0; i < owners; i++) {
    const actor = i % 2 ? explicit : source;
    const t = split && i % 2 ? other : target;
    const mod = f.modifier(actor, t, 2, 0, element ? 5 : 3);
    const child = spawn(mod, t);
    if (t === target) writeHp(t, a -= 2);
    else writeHp(t, b -= 2);
    apply.onLeave.call(child);
  }
  writeHp(target, a -= parentFirst ? 12 : 20);
  apply.onLeave.call(parent);
  const mark = f.mark(), batch = f.context.rpc.exports.readEvents(0, mark.sequence);
  assert.deepEqual(f.context.retired, []);
  assert.equal(mark.error, null);
  assert.equal(mark.enemy_damage_unknown, false);
  // Exercise the actual embedded journal, including paged redelivery before ACK.
  f.context.testMark = mark;
  const journal = fs.readFileSync('native_pc/native_event_runtime/publication.js', 'utf8');
  const publication = vm.runInContext(journal + `\n(() => {
    const j = __arkdpsPublicationJournal;
    j.bindStore(eventStore.view());
    const pub = j.publish({version:1, edge:'leave', ticket:'1', activity_begin:'2', activity_end:'3',
      closed_after:true, active_after:0}, __arkdpsSnapshotPublication(testMark));
    const fence = pub.native_publication;
    const read = () => j.read({operation:'read', publication_token:fence.token, bounded_read_version:1,
                               after:0, through:testMark.sequence}, n => eventStore.served(n));
    return [fence, read(), read(), j.ack(testMark.sequence, n => eventStore.ack(n))];
  })()`, f.context);
  const [fence, first, replay, ack] = publication;
  assert.equal(fence.bounded_read_version, 1);
  assert.equal(first.atomic_hp_settlement_version, 8);
  assert.equal(mark.ledger_coverage.hits, owners+1);
  assert.equal(JSON.stringify(first.ledger_coverage), JSON.stringify(mark.ledger_coverage));
  assert.equal(JSON.stringify(first.events), JSON.stringify(batch.events));
  assert.equal(JSON.stringify(replay), JSON.stringify(first));
  assert.equal(ack.acknowledged, batch.events.length);
  return batch.events;
}
module.exports = {run};
