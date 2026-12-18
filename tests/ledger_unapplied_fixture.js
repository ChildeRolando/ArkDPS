'use strict';
// Exercise the ordinary callback path, including an attempt inside an owned
// terminal setter and another attempt after that transaction has closed.
const {harness} = require('./event_probe_atomic_ledger_fixture');
const {installOwnedShield} = require('./event_probe_atomic_shield_layers_fixture');
const fixed = n => BigInt(Math.round(n * 4294967296));
const call = () => ({threadId: 1});

function run({study=false, returnCode, value = 0, hp = 60, type = 1, fault = '', owned = true, outputObserver = true,
              mixed = false, nested = false, repeats = 1, takeUnit = false,
              cancelReason = 0, children = 0, debit = 0, friendly = false, grandchild = ''} = {}) {
  const {f, source, explicit, enemy, writeHp} = harness({
    main: true, hitEvidence: true, shieldExecute: fault !== 'missing_observer', outputObserver,
    markHooks:{arkdpsStudyApplyResults:study},
  });
  f.installSyntheticMitigation();
  const target = enemy('enemy_stationary', 501);
  f.write(target.add(0x40), fixed(hp));
  const others = friendly ? [explicit] :
    Array.from({length: children}, (_, i) => enemy('enemy_independent', 510 + i));
  const third = grandchild === 'other' ? enemy('enemy_independent', 600) : null;
  if (third) f.write(third.add(0x40), fixed(71));
  for (const other of others) f.write(other.add(0x40), fixed(82));
  const held = owned && installOwnedShield(f, friendly ? [source, explicit, target] :
    [source, explicit, target, ...others, ...(third ? [third] : [])], {finishWitnesses: true});
  const apply = f.callback('ApplyModifier', f.entity), take = f.callback('OnTakeDamage', f.unitClass);
  function start(actor, kind, amount, bad = '') {
    function formula() {
      const plan = f.context.syntheticMitigationPlan, attack = f.alloc();
      const outer = f.hookAt(plan.outer), final = f.hookAt(plan.final), a = call(), b = call();
      f.write(attack.add(plan.damageType), kind);
      outer.onEnter.call(a, [target, actor, f.ptr(1), f.ptr(0), attack]);
      if (bad !== 'missing_pre') {
        final.onEnter.call(b, [attack]);
        final.onLeave.call(b, f.ptr(fixed(80)));
      }
      outer.onLeave.call(a, f.ptr(fixed(amount)));
    }
    if (bad !== 'missing_formula') formula();
    if (bad === 'duplicate') formula();
    const mod = f.modifier(actor, target, amount, 0, kind), root = call();
    if (bad === 'dirty_entry') f.write(mod.add(0x50), 1n);
    if (bad === 'delta_entry') f.write(mod.add(0x48), -1n);
    apply.onEnter.call(root, [target, mod]);
    return {root, mod};
  }
  function attempt(actor) {
    const {root, mod} = start(actor, type, value, fault);
    if (fault === 'dirty_entry') f.write(mod.add(0x50), 0n);
    if (fault === 'delta_entry') f.write(mod.add(0x48), 0n);
    if (fault === 'dirty_return') f.write(mod.add(0x50), 1n);
    if (fault === 'delta_return') f.write(mod.add(0x48), -1n);
    if (fault === 'changed') f.write(mod.add(0x30), fixed(value) + 1n);
    if (fault === 'cancel') f.write(mod.add(0x70), 4);
    if (fault === 'seen_unit' || takeUnit) {
      const unit = call();
      take.onEnter.call(unit, [target, mod, f.ptr(0)]);
      for (const other of others) {
        const child = call(), receiver = fault === 'same_subject' ? target : other;
        const different = f.modifier(actor, receiver, 0, 0, 0);
        apply.onEnter.call(child, [receiver, different]);
        if (grandchild) {
          const inner = call(), subject = third || target;
          apply.onEnter.call(inner, [subject, f.modifier(actor, subject, 0, 0, 0)]);
          apply.onLeave.call(inner);
        }
        apply.onLeave.call(child);
      }
      if (fault === 'unit_changed') f.write(mod.add(0x30), fixed(value + 1));
      take.onLeave.call(unit);
      if (fault === 'unit_changed') f.write(mod.add(0x30), fixed(value));
      if (fault === 'twice') {
        const second = call();
        take.onEnter.call(second, [target, mod, f.ptr(0)]);
        take.onLeave.call(second);
      }
      if (debit) {
        writeHp(target, hp - debit);
        f.write(mod.add(0x48), fixed(-debit));
      }
      if (cancelReason) f.write(mod.add(0x70), cancelReason);
    }
    if (fault === 'writer') writeHp(target, hp);
    if (fault === 'hidden_debit') { writeHp(target, hp - 1); writeHp(target, hp); }
    if (fault === 'nested') {
      const child = start(explicit, 3, 0);
      apply.onLeave.call(child.root);
    }
    apply.onLeave.call(root,returnCode===undefined?undefined:f.ptr(returnCode));
  }
  if (mixed || nested) {
    const {root, mod} = start(source, 1, hp + 8), unit = call(), w = call();
    take.onEnter.call(unit, [target, mod, f.ptr(0)]);
    take.onLeave.call(unit);
    const setter = f.callback('SetHpInternal', f.entity), finish = f.callback('OnFinish', f.enemyClass);
    setter.onEnter.call(w, [target]);
    f.write(target.add(0x40), 0n);
    f.write(target.add(0x158), 2);
    const closing = call();
    finish.onEnter.call(closing, [target, f.ptr(2)]);
    finish.onLeave.call(closing);
    if (nested) attempt(explicit);
    setter.onLeave.call(w);
    f.write(mod.add(0x48), fixed(-hp));
    apply.onLeave.call(root);
  }
  if (!nested || mixed) for (let i = 0; i < repeats; ++i) attempt(source);
  const replay = held ? held.finish() : null;
  const mark = f.mark(), batch = f.context.rpc.exports.readEvents(0, mark.sequence);
  const ack = f.context.rpc.exports.ackEvents(mark.sequence);
  return {events: batch.events, batch, mark, ack, replay};
}
module.exports = {run};
