'use strict';
// Owned synthetic callbacks exercise the production component capture. Native
// values are inputs; this fixture never supplies a component fact or a verdict.
const vm = require('node:vm');
const {harness} = require('./event_probe_atomic_ledger_fixture.js');
const fixed = value => BigInt(Math.round(value * 4294967296));

function recordFormula(f, source, target, amount, before) {
  const plan = f.context.syntheticMitigationPlan, attack = f.alloc();
  f.write(attack.add(plan.damageType), 1);
  const outer = f.hookAt(plan.outer), final = f.hookAt(plan.final);
  const a = {threadId: 1}, b = {threadId: 1};
  outer.onEnter.call(a, [target, source, f.ptr(1), f.ptr(0), attack]);
  final.onEnter.call(b, [attack]); final.onLeave.call(b, f.ptr(fixed(before)));
  outer.onLeave.call(a, f.ptr(fixed(amount)));
}

function run(mode = 'formula_gap', {platform = 'native_pc', nativePcLayout, owned = platform === 'native_pc', terminalFault = null, main = true, hitEvidence = false, directFrida = false} = {}) {
  const {f, source, explicit, enemy} = harness({main, platform, hitEvidence, directFrida,
    shieldExecute: hitEvidence && terminalFault !== 'during_finish_no_copy',
    nativePcLayout: platform === 'native_pc' ? nativePcLayout : undefined});
  f.installSyntheticMitigation();
  const target = enemy('enemy_component_root', 501), other = enemy('enemy_component_child', 502);
  const originalHp = mode === 'own_finishes' ? 30 : 100;
  f.write(target.add(0x40), fixed(originalHp)); f.write(other.add(0x40), fixed(80));
  const fullShield = mode.startsWith('full_shield');
  const shielded = ['partial_shield', 'multi_shield', 'nominal_below_hp_shield'].includes(mode) || fullShield;
  const held = !owned ? null : shielded
    ? require('./event_probe_atomic_shield_layers_fixture.js').installOwnedShield(f, [source, explicit, target, other])
    : require('./interleaved_parent_owned_callbacks.js').install(f,
        [source, explicit, target, other], {hpWriters: true, finishWitnesses: true,
          omitParentCheckpoints: mode === 'parent_gap'});
  const apply = f.callback('ApplyModifier', f.entity), hp = f.callback('SetHpInternal', f.entity);
  const take = f.callback('OnTakeDamage', f.unitClass), finish = f.callback('OnFinish', f.enemyClass);
  const formulaBefore = mode === 'healing_write' ? 200 : 80;
  const skill = kind => vm.runInContext(
    "record('char_4082_qiubai'," + JSON.stringify(kind) + ",1,time()," +
    "{method:'Character.OnSkillCastSucceed'},{skill_key:'component-skill',source_instance_uid:10},301)", f.context);
  skill('skill_start');
  const hasFormula = terminalFault !== 'during_finish_no_formula' && !shielded && !['no_formula', 'bare_final', 'zero_without_layer'].includes(mode);
  const amount = mode === 'nominal_below_hp' ? 20 : mode === 'healing_write' ? 150 : 40;
  if (hasFormula) recordFormula(f, source, target, amount, formulaBefore);
  if (mode === 'formula_ambiguous') recordFormula(f, source, target, amount, formulaBefore);
  const modifier = f.modifier(source, target, amount, 0, 1), outer = {threadId: 1};
  if (terminalFault === 'inherited') f.write(modifier.add(0x50), fixed(3));
  apply.onEnter.call(outer, [target, modifier]);
  // A real target callback returns before a same-target child enters. Missing
  // held parent fields reproduce the old compound gap without altering facts.
  const targetCall = {threadId: 1};
  if ((mode === 'parent_gap' && owned) || mode === 'own_finishes') {
    take.onEnter.call(targetCall, [target, modifier, f.ptr(0)]);
    take.onLeave.call(targetCall);
  }
  let shieldSerial = 1000;
  function shield(absorbed) {
    const incoming = Number(modifier.add(0x30).readS64().toString()) / 4294967296;
    const buff = f.alloc(), bb = f.alloc(), array = f.alloc();
    f.write(buff, f.buffClass); f.write(buff.add(0x18), source);
    f.write(buff.add(0x20), source.add(0x18).readU32());
    f.write(buff.add(0x208), f.text('fixture_component_shield'));
    f.write(buff.add(0x218), ++shieldSerial); f.write(buff.add(0xb8), bb);
    f.write(buff.add(0x27c), 1); f.write(bb.add(0x18), 1); f.write(bb.add(0x10), array);
    f.write(array.add(0x20), f.text('dynamic')); f.write(array.add(0x28), 100);
    const hook = f.callback('OnTakeDamage', f.buffClass), assign = f.callback('_AssignDynamicVar', f.blockDamage);
    const a = {threadId: 1}, b = {threadId: 1};
    hook.onEnter.call(a, [buff, modifier]);
    assign.onEnter.call(b, [f.ptr(0), bb, modifier, f.ptr(0), f.ptr(fixed(absorbed))]);
    f.write(array.add(0x28), 100 - absorbed);
    assign.onLeave.call(b); hook.onLeave.call(a);
    f.write(modifier.add(0x30), fixed(incoming - absorbed));
  }
  if (shielded) shield(fullShield ? 40 : 10);
  if (mode === 'multi_shield') shield(20);
  if (mode === 'full_shield_cancel3') f.write(modifier.add(0x70), 3);
  if (mode === 'zero_without_layer') f.write(modifier.add(0x30), fixed(0));
  const duringFinish = terminalFault?.startsWith('during_finish') === true;
  let finishingWriter;
  const actual = fullShield || mode === 'zero_without_layer' ? 0 : mode === 'nominal_below_hp_shield' ? 40 : mode === 'multi_shield' ? 10
    : mode === 'healing_write' ? 100 : 30;
  if (actual > 0) {
    const write = {threadId: 1}; hp.onEnter.call(write, [target]);
    f.write(target.add(0x40), fixed(originalHp - actual));
    if (!duringFinish) f.write(modifier.add(0x48), fixed(-actual));
    if (mode === 'own_finishes' && terminalFault !== 'missing_finish') {
      f.write(target.add(0x158), 2);
      const death = {threadId: 1}; finish.onEnter.call(death, [target, f.ptr(2)]);
      finish.onLeave.call(death);
    }
    if (duringFinish) finishingWriter = write;
    else hp.onLeave.call(write);
  }
  if (mode === 'healing_write') {
    const heal = {threadId: 1}; hp.onEnter.call(heal, [target]);
    f.write(target.add(0x40), fixed(originalHp)); hp.onLeave.call(heal);
  }
  // The child is not a guessed residual. Its own setter debits real HP.
  if (terminalFault === 'during_finish_splash') {
    const splash = {threadId: 1}, setter = {threadId: 1};
    const split = f.modifier(explicit, other, 5, 0, 2);
    apply.onEnter.call(splash, [other, split]);
    hp.onEnter.call(setter, [other]); f.write(other.add(0x40), fixed(75)); hp.onLeave.call(setter);
    f.write(split.add(0x48), fixed(-5)); apply.onLeave.call(splash);
  }
  const afterFinish = terminalFault === 'same_target_after_finish' || duringFinish;
  const sameTarget = afterFinish || ['child_finishes', 'parent_gap'].includes(mode);
  const childTarget = sameTarget ? target : other;
  const childAmount = mode === 'child_finishes' ? 70 : 5;
  const child = f.modifier(explicit, childTarget, childAmount, 0, 2);
  const inner = {threadId: 1}, write = {threadId: 1};
  apply.onEnter.call(inner, [childTarget, child]);
  if (!afterFinish) hp.onEnter.call(write, [childTarget]);
  if (!afterFinish) f.write(childTarget.add(0x40), fixed(mode === 'child_finishes' ? 0 : sameTarget ? 65 : 75));
  if (!afterFinish) f.write(child.add(0x48), fixed(-childAmount));
  if (mode === 'child_finishes') {
    f.write(childTarget.add(0x158), 2);
    const death = {threadId: 1}; finish.onEnter.call(death, [childTarget, f.ptr(2)]);
    finish.onLeave.call(death);
  }
  if (!afterFinish) hp.onLeave.call(write);
  apply.onLeave.call(inner);
  if (terminalFault === 'during_finish_splash') {
    const next = {threadId: 1};
    apply.onEnter.call(next, [target, f.modifier(explicit, target, 13, 0, 2)]);
    apply.onLeave.call(next);
  }
  if (duringFinish) {
    hp.onLeave.call(finishingWriter);
    f.write(modifier.add(0x48), fixed(terminalFault === 'during_finish_bad_signed' ? -25 : -actual));
  }
  if (terminalFault === 'different_total' || terminalFault === 'during_finish_drift')
    f.write(modifier.add(0x50), fixed(3));
  if (mode === 'bare_final') f.write(modifier.add(0x30), fixed(30));
  if (mode === 'cancel') f.write(modifier.add(0x70), 2);
  if (mode === 'reuse') {
    const reuse = {threadId: 1}; apply.onEnter.call(reuse, [target, modifier]); apply.onLeave.call(reuse);
  }
  if (mode === 'source_uid') f.write(source.add(0x18), 999);
  if (mode === 'target_uid') f.write(target.add(0x18), 999);
  if (mode === 'source_cid') f.write(source.add(0x148), explicit.add(0x148).readPointer());
  if (mode === 'clock') f.clock(31, fixed(1.1));
  if (mode === 'extra_output') {
    const output = f.callback('OnAfterOutputDamage', f.entity);
    for (let i = 0; i < 2; i++) {
      const call = {threadId: 1}; output.onEnter.call(call, [source, modifier]); output.onLeave.call(call);
    }
  }
  if (terminalFault === 'cancel') f.write(modifier.add(0x70), 5);
  if (terminalFault === 'legacy_ambiguous' || terminalFault === 'single_output') {
    const output = f.callback('OnAfterOutputDamage', f.entity);
    for (const value of terminalFault === 'single_output' ? [amount] : [amount, amount + 1]) {
      f.write(modifier.add(0x30), fixed(value));
      const call = {threadId: 1}; output.onEnter.call(call, [source, modifier]); output.onLeave.call(call);
    }
    f.write(modifier.add(0x30), fixed(amount));
  }
  if (terminalFault === 'during_finish_missing_point') vm.runInContext(`
    const originalCapture = probeAdapter.captureTraceRead;
    probeAdapter.captureTraceRead = (role, read) => role === 'hit.accumulator'
      ? {available: false, value: null} : originalCapture(role, read);`, f.context);
  if (terminalFault === 'during_finish_no_space') vm.runInContext(`
    const normalCost = atomicComponentBudgetAfter;
    atomicComponentBudgetAfter = (fact, used, sole) => fact.version === 4
      ? atomicComponentLimit + 1 : normalCost(fact, used, sole);`, f.context);
  if (terminalFault === 'during_finish_no_log') vm.runInContext(
    'recordHpContext = () => false;', f.context);
  if (terminalFault === 'optional_amount') vm.runInContext(`
    const beforeTerminalFault = atomicCaptureComponentFacts;
    atomicCaptureComponentFacts = function(frame, ledger, end) {
      const beforeFp = fp;
      fp = function(address) {
        if (address.equals(frame.scope.mod.add(0x30))) throw Error('optional nominal amount unavailable');
        return beforeFp(address);
      };
      try { return beforeTerminalFault(frame, ledger, end); } finally { fp = beforeFp; }
    };`, f.context);
  apply.onLeave.call(outer);
  skill('skill_end');
  const replay = held?.finish(), mark = f.mark(), batch = f.context.rpc.exports.readEvents(0, mark.sequence);
  const ack = hitEvidence && batch.events.length === mark.sequence ? f.context.rpc.exports.ackEvents(mark.sequence) : null;
  return {mode, platform, replay, mark, batch, events: batch.events, ...(hitEvidence ? {ack} : {}),
    inputs: {nominal: amount, formula_before: hasFormula ? formulaBefore : null, hp: actual,
      shield: shielded ? fullShield ? 40 : mode === 'multi_shield' ? 30 : 10 : null}};
}

module.exports = {run, recordFormula};
if (require.main === module) {
  const nativePcLayout = process.argv[2] ? JSON.parse(process.argv[2]) : undefined;
  const modes = ['formula_gap', 'parent_gap', 'no_formula', 'bare_final', 'partial_shield', 'full_shield',
    'full_shield_cancel3', 'multi_shield',
    'nominal_below_hp', 'nominal_below_hp_shield', 'cancel', 'reuse', 'source_uid', 'target_uid',
    'source_cid', 'clock', 'formula_ambiguous', 'extra_output', 'child_finishes', 'healing_write',
    'own_finishes', 'zero_without_layer'];
  console.log(JSON.stringify(Object.fromEntries(['native_pc', 'mumu'].map(platform => [platform,
    Object.fromEntries(modes.map(mode => [mode, run(mode, {platform, nativePcLayout})]))]))));
}
