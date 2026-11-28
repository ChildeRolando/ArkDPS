'use strict';
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const {fixture} = require('./native_pc_frida_probe_fixture.js');
const {ownedFields} = require('./native_pc_owned_field_fixture.js');

function run(platform, fault = null, owned = false) {
 const f = fixture({platform, settlement: true, researchHpReference: false,
  sourcePath: path.resolve(platform === 'native_pc' ? 'event_probe_native_pc.js' : 'event_probe_android2791.js')});
 const q = n => BigInt(n) * (1n << 32n);
 f.clock(30, 1n << 32n);
 const actor = f.unit('char_owned_parent', 10), target = f.unit('enemy_owned', 12);
 f.write(target, f.enemyClass); f.write(target.add(0x40), q(100));
 const mod = f.modifier(actor, target, 20, 0, 2);
 const apply = f.callback('ApplyModifier', f.entity), take = f.callback('OnTakeDamage', f.unitClass);
 const output = f.callback('OnAfterOutputDamage', f.entity);
 const outer = {threadId: 1, nativeCaptureInvocation: '1'};
 const hit = {threadId: 1, nativeCaptureInvocation: '2'};
 const call = {threadId: 1, nativeCaptureInvocation: '3'};
 let h, scope, plans;
 if (owned) {
  f.write(f.character.add(0x58), f.unitClass); f.write(f.unitClass.add(0x58), f.entity);
  f.write(f.entity.add(0x58), f.bObject); f.write(f.bObject.add(0x58), f.ptr(0));
  f.write(f.enemyClass.add(0x58), f.entity);
  const stringClass = f.alloc();
  for (const p of [actor, target]) f.write(p.add(0x148).readPointer(), stringClass);
  f.write(f.level.add(0x18).readPointer(), stringClass);
  const meta = {clock: vm.runInContext('clock', f.context), string_class: stringClass.toString(),
   skill_offsets: vm.runInContext('({...skillF})', f.context), immutable_class_parents: true,
   classes: {Character: f.character.toString(), BObject: f.bObject.toString(), Enemy: f.enemyClass.toString(),
    BattleController: f.controllerClass.toString(), LevelData: f.level.readPointer().toString()}};
  h = ownedFields(f, meta);
  const baseline = f.context.rpc.exports.mark(), roots = Object.values(baseline.native_identity).join(':');
  f.context.scopeCache = {autochess: false, identity: baseline.native_identity, roots, scopeGuards: [], addresses: {}};
  scope = JSON.parse(vm.runInContext('JSON.stringify(nativeCaptureScopeGraph(scopeCache,nativeAutoStage,clock,1))', f.context));
  f.context.scopeGraph = scope; vm.runInContext('nativeCaptureScopes.set(1,scopeGraph)', f.context);
  plans = {};
  for (const name of ['Entity.ApplyModifier', 'Unit.OnTakeDamage', 'Entity.OnAfterOutputDamage']) {
   f.context.planName = name;
   plans[name] = vm.runInContext('nativeCapturePlan(planName,ptr(1),nativeCaptureMetadata)', f.context);
  }
 }
 const completeness = [];
 function invoke(name, callback, edge, invocation, args, parent = false) {
  const action = () => callback[edge === 'entry' ? 'onEnter' : 'onLeave'].call(invocation, ...(edge === 'entry' ? [args] : []));
  if (!owned) return action();
  let fields = plans[name].fields.filter(x => x.phase === edge);
  
  const body = h.captureFields(fields, args, args, []);
  const guard = h.captureFields(scope.fields.map((x, i) => ({...x, field_id: 1000 + i})), args, args, []);
  const record = {version: 1, edge, checkpoint: 0, invocation_id: invocation.nativeCaptureInvocation, thread_id: 1,
   segments: [...body.segments, ...guard.segments], fields: [...body.fields, ...guard.fields],
   facts: {mode_epoch: 0, scope_mode_epoch: 0, scope_revision: 1, parent_checkpoints: []}};
  if (parent) {
   let cpFields = plans['Entity.ApplyModifier'].fields.filter(x => x.phase === 'checkpoint');
   if (fault === 'missing_parent_source') cpFields = cpFields.filter(x => !(x.name === 'parent.source.data' && x.offset === 0x6c));
   const cp = h.captureFields(cpFields, args, args, [null, mod], 1);
   record.segments.push(...cp.segments); record.fields.push(...cp.fields);
   record.facts.parent_checkpoints.push({invocation_id: '1', checkpoint: 1});
  }
  h.replay(record, action); completeness.push(f.context.fixtureSummary.complete);
 }
 invoke('Entity.ApplyModifier', apply, 'entry', outer, [target, mod]);
 invoke('Unit.OnTakeDamage', take, 'entry', hit, [target, mod], true);
 invoke('Unit.OnTakeDamage', take, 'leave', hit, [target, mod], true);
 f.write(mod.add(0x48), q(-20));
 f.write(target.add(0x40), q(fault === 'calculated_fallback' ? 75 : 80));
 if (fault !== 'no_output') {
  invoke('Entity.OnAfterOutputDamage', output, 'entry', call, [actor, mod], true);
  invoke('Entity.OnAfterOutputDamage', output, 'leave', call, [actor, mod], true);
 }
 const held = outer.closedOutputSettlement?.evidence;
 const endpoint = held && {...held};
 f.write(target.add(0x40), q(fault === 'revival' ? 90 : 70));
 if (fault === 'source_uid') f.write(actor.add(0x18), 99);
 if (fault === 'target_uid') f.write(target.add(0x18), 99);
 if (fault === 'source_data') f.write(actor.add(0x538), f.unit('char_owned_parent', 50).add(0x538).readPointer());
 if (fault === 'amount') f.write(mod.add(0x30), q(21));
 if (fault === 'real') f.write(mod.add(0x48), q(-19));
 if (fault === 'type') f.write(mod.add(0x68), 1);
 if (fault === 'cancel') f.write(mod.add(0x70), 1);
 if (fault === 'clock') f.clock(31, 2n << 32n);
 if (fault === 'cross_thread') outer.nestedCrossThreadActivity = true;
 if (fault === 'reuse') outer.mitigationModifierReused = true;
 if (fault === 'shield_unknown') outer.numericShieldUnknown = true;
 if (fault === 'duplicate_output') {
  const duplicate = {threadId: 1, nativeCaptureInvocation: '4'};
  invoke('Entity.OnAfterOutputDamage', output, 'entry', duplicate, [actor, mod], true);
  invoke('Entity.OnAfterOutputDamage', output, 'leave', duplicate, [actor, mod], true);
 }
 invoke('Entity.ApplyModifier', apply, 'leave', outer, [target, mod]);
 let late = 0;
 if (owned) {late = h.late(); h.restore();}
 const mark = f.context.rpc.exports.mark();
 return {fault, owned, endpoint, late_live_reads: late, completeness,
  events: f.context.rpc.exports.readEvents(0, mark.sequence).events, failures: mark.damage_settlement_failure_samples};
}
const faults = [null, 'calculated_fallback', 'no_output', 'source_uid', 'target_uid', 'source_data', 'amount',
 'real', 'type', 'cancel', 'clock', 'cross_thread', 'reuse', 'shield_unknown', 'revival', 'duplicate_output'];
const live = Object.fromEntries(['native_pc', 'android'].map(p => [p, faults.map(f => run(p, f))]));
const owned = [null, 'source_uid', 'clock', 'missing_parent_source'].map(f => run('native_pc', f, true));
console.log(JSON.stringify({live, owned}, null, 2));

