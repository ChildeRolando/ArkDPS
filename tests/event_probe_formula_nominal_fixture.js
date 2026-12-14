'use strict';
// Synthetic native inputs run the actual formula, modifier and HP callbacks.
// This fixture supplies no component certificate or consumer decision.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const {world} = require('./native_pc_autochess_context_fixture.js');
const fixed = value => BigInt(Math.round(value * 4294967296));

function ownedFormula(f, source, target, plan, nominalResult) {
  const {ownedFields} = require('./native_pc_owned_field_fixture.js');
  const classes = Object.fromEntries([...f.ownedClasses.values()].map(x => [x.name, x.klass.toString()]));
  Object.assign(classes, {Character: f.character.toString(), BObject: f.bObject.toString(),
    Enemy: f.enemyClass.toString(), BattleController: f.controllerClass.toString()});
  for (const actor of [source, target]) f.write(actor.add(0x148).readPointer(), f.ptr(classes.String));
  const metadata = {clock: vm.runInContext('clock', f.context), string_class: classes.String,
    classes, immutable_class_parents: true, attack_type_offset: plan.damageType,
    ...(nominalResult ? {atomic_nominal_result: true} : {}), factory_addresses: []};
  const previousMetadata = vm.runInContext('nativeCaptureMetadata', f.context);
  const h = ownedFields(f, metadata, {reuseBridge: true}), completed = [], argsByCall = new WeakMap(); let serial = 0;
  // Android uses the direct facade; only PC has the production owned adapter.
  const text = fs.readFileSync('event_probe_native_pc.js', 'utf8');
  if (typeof f.context.nativeCapturePlan !== 'function')
    vm.runInContext(text.slice(text.indexOf('function nativeCapturePlan(')), f.context);
  function hook(address, name) {
    const callback = f.hookAt(address);
    const capture = f.context.nativeCapturePlan(name, address, metadata);
    function invoke(edge, call, args, result) {
      if (edge === 'entry') {call.nativeCaptureInvocation = 'formula-' + ++serial; argsByCall.set(call, args);}
      else args = argsByCall.get(call);
      const body = h.captureFields(capture.fields.filter(field => field.phase === edge), args, args, []);
      h.replay({version: 1, edge, checkpoint: 0, invocation_id: call.nativeCaptureInvocation,
        thread_id: call.threadId, segments: body.segments, fields: body.fields,
        facts: {mode_epoch: 0, scope_mode_epoch: 0, parent_checkpoints: []}}, () =>
        callback[edge === 'entry' ? 'onEnter' : 'onLeave'].call(call, edge === 'entry' ? args : result));
      completed.push(f.context.fixtureSummary.complete);
      assert(f.context.fixtureSummary.complete, JSON.stringify(f.context.fixtureSummary));
    }
    return {onEnter(args) {invoke('entry', this, args);}, onLeave(result) {invoke('leave', this, null, result);}};
  }
  return {outer: hook(plan.outer, 'BattleFormula.CalculateDamage'),
    final: hook(plan.final, 'AttackInfo.GetFinalAtk'),
    finish() {const late = h.late(); h.restore(); f.context.fixtureMetadata = previousMetadata;
      vm.runInContext('nativeCaptureMetadata=fixtureMetadata', f.context);
      return {complete: completed, late_live_reads: late};}};
}

function run(mode = 'ordinary', {platform = 'native_pc', owned = platform === 'native_pc',
  main = true, newFlag = true, nativePcLayout} = {}) {
  const f = world({platform, fixtureOptions: {settlement: true, enemyHpState: true,
    researchHpReference: false, globals: {arkdpsAtomicLedgerWire: true, arkdpsAtomicHpMain: main,
      arkdpsAtomicNominalResult: newFlag, arkdpsNativePcEventLayout: nativePcLayout}}});
  const cid = 'char_4082_qiubai', childCid = 'char_1040_blaze2';
  f.write(f.roleData[0].add(0x50), f.text(childCid)); f.write(f.roleData[2].add(0x50), f.text(cid));
  f.clock(30, fixed(1)); f.mark();
  const source = f.unit(cid, 10), childSource = f.unit(childCid, 11);
  const dataOffset = nativePcLayout?.characterData ?? 0x538;
  f.write(source.add(dataOffset).readPointer().add(0x6c), 301);
  f.write(childSource.add(dataOffset).readPointer().add(0x6c), 101);
  const enemy = (id, uid, hp) => {const actor = f.unit(id, uid); f.write(actor, f.enemyClass);
    f.write(actor.add(0x25), 1); f.write(actor.add(0x26), 0); f.write(actor.add(0x40), fixed(hp)); return actor;};
  const target = enemy('enemy_component_root', 501, 100), other = enemy('enemy_component_child', 502, 80);
  f.installSyntheticMitigation();
  const plan = f.context.syntheticMitigationPlan;
  const held = owned ? require('./interleaved_parent_owned_callbacks.js').install(f,
    [source, childSource, target, other], {hpWriters: true, finishWitnesses: true}) : null;
  const formulaOwned = owned ? ownedFormula(f, source, target, plan, main && newFlag === true) : null;
  const formulaOuter = formulaOwned?.outer ?? f.hookAt(plan.outer), formulaFinal = formulaOwned?.final ?? f.hookAt(plan.final);
  const before = mode === 'amplified' ? 20 : mode === 'missing_before' ? null : 80;
  // A large exact Q32 value lets one changed low bit retain the same JS number.
  const nominal = mode === 'final_bit_mismatch' ? 4194304 : mode === 'optional_pair_below_hp' ? 20 : 40;
  const formulaBits = fixed(nominal), entryBits = mode === 'entry_mismatch' ? fixed(nominal + 1) : formulaBits;
  const returnBits = mode === 'closing_remainder' ? fixed(nominal - 1) :
    mode === 'final_bit_mismatch' ? formulaBits + 1n : entryBits;
  function formula() {
    const attack = f.alloc(); f.write(attack.add(plan.damageType), 1);
    const a = {threadId: 1}, b = {threadId: 1};
    formulaOuter.onEnter.call(a, [target, source, f.ptr(1), f.ptr(0), attack]);
    if (before !== null) {
      if (mode === 'before_type') f.write(attack.add(plan.damageType), 2);
      formulaFinal.onEnter.call(b, [attack]); formulaFinal.onLeave.call(b, f.ptr(fixed(before)));
      if (mode === 'before_type') f.write(attack.add(plan.damageType), 1);
    }
    if (mode === 'formula_source_uid') f.write(source.add(0x18), 90);
    if (mode === 'formula_target_uid') f.write(target.add(0x18), 590);
    if (mode === 'formula_type') f.write(attack.add(plan.damageType), 2);
    formulaOuter.onLeave.call(a, f.ptr(formulaBits));
    if (mode === 'formula_source_uid') f.write(source.add(0x18), 10);
    if (mode === 'formula_target_uid') f.write(target.add(0x18), 501);
  }
  if (mode !== 'no_formula') formula();
  if (mode === 'formula_ambiguous') formula();
  const formulaReplay = formulaOwned?.finish();
  const skill = kind => vm.runInContext("record('" + cid + "'," + JSON.stringify(kind) +
    ",1,time(),{method:'Character." + (kind === 'skill_start' ? 'OnSkillCastSucceed' : 'OnSkillFinish') +
    "'},{skill_key:'formula-nominal-skill',source_instance_uid:10},301)", f.context);
  skill('skill_start');
  if (mode === 'reused_source_uid') f.write(source.add(0x18), 90);
  if (mode === 'reused_target_uid') f.write(target.add(0x18), 590);
  const apply = f.callback('ApplyModifier', f.entity), hp = f.callback('SetHpInternal', f.entity);
  const modifier = f.modifier(source, target, nominal, 0, 1), outer = {threadId: 1};
  f.write(modifier.add(0x30), entryBits); apply.onEnter.call(outer, [target, modifier]);
  const write = {threadId: 1}; hp.onEnter.call(write, [target]);
  f.write(target.add(0x40), fixed(70)); f.write(modifier.add(0x48), fixed(-30)); hp.onLeave.call(write);
  // An actual independently written cross-target child leaves the old parent
  // whole-settlement certificate incomplete while canonical HP stays exact.
  const child = f.modifier(childSource, other, 5, 0, 2), nested = {threadId: 1}, childWrite = {threadId: 1};
  apply.onEnter.call(nested, [other, child]); hp.onEnter.call(childWrite, [other]);
  f.write(other.add(0x40), fixed(75)); f.write(child.add(0x48), fixed(-5));
  hp.onLeave.call(childWrite); apply.onLeave.call(nested);
  f.write(modifier.add(0x30), returnBits);
  if (mode === 'source_uid') f.write(source.add(0x18), 90);
  if (mode === 'target_uid') f.write(target.add(0x18), 590);
  if (mode === 'return_type') f.write(modifier.add(0x68), 2);
  if (mode === 'cancel') f.write(modifier.add(0x70), 2);
  if (mode === 'flags') f.write(modifier.add(0x60), 1);
  if (mode === 'legacy_ambiguous') vm.runInContext(`
    const originalNominalCapture = atomicCaptureComponentFacts;
    atomicCaptureComponentFacts = function(frame, ledger, end) {
      if (frame.parentFrameId === 0) frame.scope.outputAmbiguous = true;
      return originalNominalCapture(frame, ledger, end);
    };`, f.context);
  if (mode === 'optional_read') vm.runInContext(`
    const originalNominalCapture = atomicCaptureComponentFacts;
    atomicCaptureComponentFacts = function(frame, ledger, end) {
      const originalFp = fp;
      fp = function(address) {if (address.equals(frame.scope.mod.add(0x30))) throw Error('missing optional amount'); return originalFp(address);};
      try {return originalNominalCapture(frame, ledger, end);} finally {fp = originalFp;}
    };`, f.context);
  if (mode === 'optional_pair' || mode === 'optional_pair_below_hp') vm.runInContext(`
    mitigationEvidence = function() {throw Error('optional mitigation pair unavailable');};`, f.context);
  if (mode === 'wrong_return_lease') vm.runInContext(`
    const originalNominalCapture = atomicCaptureComponentFacts;
    atomicCaptureComponentFacts = function(frame, ledger, end) {
      const lease = frame.scope.atomicHpReturn;
      frame.scope.atomicHpReturn = null;
      try {return originalNominalCapture(frame, ledger, end);} finally {frame.scope.atomicHpReturn = lease;}
    };`, f.context);
  apply.onLeave.call(outer); skill('skill_end');
  const applyReplay = held?.finish(), mark = f.mark(), batch = f.context.rpc.exports.readEvents(0, mark.sequence);
  const replay = owned ? {complete: [...formulaReplay.complete, ...applyReplay.complete],
    late_live_reads: formulaReplay.late_live_reads + applyReplay.late_live_reads} : null;
  return {mode, platform, replay, mark, batch, events: batch.events,
    inputs: {nominal, formula_before: before, hp: 30, shield: null, source_instance_uid: 10,
      target_uid: '501', damage_type: 1, formula_bits: String(formulaBits),
      entry_bits: String(entryBits), return_bits: String(returnBits)}};
}

module.exports = {run};
if (require.main === module) console.log(JSON.stringify(run(process.argv[2] ?? 'ordinary')));
