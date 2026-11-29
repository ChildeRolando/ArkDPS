'use strict';
// Actual shared callbacks over owned raw memory. No native captured replay or IPC claim.
const path = require('path');
const vm = require('vm');
const {world} = require('./native_pc_autochess_context_fixture.js');

function setup(platform) {
 const f = world({platform, fixtureOptions: {settlement: true, enemyHpState: true, roundResetMethod: true}});
 f.mark();
 f.clock(30, 1n << 32n);
 const enemy = f.unit('enemy_old_owned', 31);
 f.write(enemy, f.enemyClass);
 f.write(enemy.add(0x158), 2);
 f.write(enemy.add(0x40), 0n);
 return {f, enemy};
}

function callbackCase(platform, kind) {
 const {f, enemy} = setup(platform);
 const clear = f.callback('ClearRunTimeData', f.controllerClass);
 const boundary = {threadId: 1};
 if (kind === 'clear_nested' || kind === 'after_clear') clear.onEnter.call(boundary, [f.controller]);
 const combat = kind === 'combat_zero' || kind === 'combat_unknown';
 f.write(f.machine.add(0x5c), combat ? 4 : 3);
 if (kind !== 'combat_zero') f.write(f.playerList.add(0x18), 0);
 f.clock(0, 0n);
 if (kind === 'after_clear') clear.onLeave.call(boundary);
 const finish = f.callback('OnFinish', f.enemyClass), call = {threadId: 1};
 finish.onEnter.call(call, [enemy, f.ptr(2)]);
 finish.onLeave.call(call);
 if (kind === 'clear_nested') clear.onLeave.call(boundary);
 const mark = f.mark();
 const batch = f.context.rpc.exports.readEvents(0, mark.sequence);
 return {platform, kind, sequence: mark.sequence, active: mark.active,
  enemy_state_unknown: mark.enemy_state_unknown, records: batch.events.map(event => ({
   sequence: event.sequence, kind: event.kind, frame: event.frame, game_time: event.game_time,
   status: event.native_autochess_scope?.status, phase: event.native_autochess_scope?.phase,
  }))};
}

function permissionCase(platform, fault) {
 const {f} = setup(platform), c = f.context;
 f.write(f.machine.add(0x5c), 3);
 f.write(f.playerList.add(0x18), 0);
 f.clock(0, 0n);
 c.heldCleanupPoint = f.stamp({frame: 0, game_time: 0});
 const issued = vm.runInContext('omitLiveAutoChessInactiveEvent(heldCleanupPoint)', c);
 const copied = vm.runInContext('omitLiveAutoChessInactiveEvent({...heldCleanupPoint})', c);
 if (fault === 'generation') vm.runInContext('nativeGeneration++', c);
 if (fault === 'mode') vm.runInContext("nativeAutoDesiredMode=nativeAutoDesiredMode==='all'?'local':'all'", c);
 if (fault === 'clock') c.heldCleanupPoint.frame++;
 const after = vm.runInContext('omitLiveAutoChessInactiveEvent(heldCleanupPoint)', c);
 return {platform, fault, issued, copied, after};
}

function failedProbeRecovers(platform) {
 const {f} = setup(platform), c = f.context;
 f.write(f.machine.add(0x5c), 3);
 f.write(f.playerList.add(0x18), 0);
 f.clock(0, 0n);
 return {platform, ...vm.runInContext(`(() => {
  const point={frame:0,game_time:0}, original=nativeBindingPoint;
  let recursive=null,failed;
  nativeBindingPoint=function(){recursive=captureLiveAutoChessInactiveSample(point);throw new Error('owned read failure');};
  try { failed=captureLiveAutoChessInactiveSample(point); }
  finally {nativeBindingPoint=original;}
  const released=liveAutoChessInactiveProbing===false;
  const recovered=captureLiveAutoChessInactiveSample(point);
  return {recursive,failed,released,recovered};
 })()`, c)};
}

function crossedHeaderCase(platform, field) {
 const {f, enemy} = setup(platform), c = f.context;
 f.clock(0, 0n);
 const address = field === 'phase' ? f.machine.add(0x5c) : f.center.add(0x3c);
 const replacement = field === 'phase' ? 3 : address.readS32() + 1;
 const prototype = f.ptr(0).constructor.prototype, originalRead = prototype.readS32;
 const originalStamp = f.adapter.stampClock;
 let reads = 0, held = null;
 prototype.readS32 = function (...args) {
  if (this.equals(address) && ++reads === 2) f.write(address, replacement);
  return originalRead.apply(this, args);
 };
 f.adapter.stampClock = function (when) {
  const value = originalStamp.call(this, when);
  held = when;
  return value;
 };
 const finish = f.callback('OnFinish', f.enemyClass), call = {threadId: 1};
 try {
  finish.onEnter.call(call, [enemy, f.ptr(2)]);
  finish.onLeave.call(call);
 } finally {
  prototype.readS32 = originalRead;
  f.adapter.stampClock = originalStamp;
 }
 c.crossedHeaderPoint = held;
 const permitted = vm.runInContext('omitLiveAutoChessInactiveEvent(crossedHeaderPoint)', c);
 const mark = f.mark(), batch = c.rpc.exports.readEvents(0, mark.sequence);
 return {platform, field, reads, permitted, sequence: mark.sequence, active: mark.active,
  enemy_state_unknown: mark.enemy_state_unknown, records: batch.events.map(event => ({
   kind: event.kind, frame: event.frame, game_time: event.game_time,
   status: event.native_autochess_scope?.status,
  }))};
}

const platforms = ['native_pc', 'mumu'];
const result = {
 scope: 'actual shared PC direct-Frida and MuMu callbacks over owned raw memory; not native transport',
 callbacks: platforms.flatMap(platform => ['prepare_empty', 'clear_nested', 'after_clear', 'combat_zero', 'combat_unknown']
  .map(kind => callbackCase(platform, kind))),
 permissions: platforms.flatMap(platform => [null, 'generation', 'mode', 'clock'].map(fault => permissionCase(platform, fault))),
 recovery: platforms.map(failedProbeRecovers),
 crossed_headers: platforms.flatMap(platform => ['phase', 'round'].map(field => crossedHeaderCase(platform, field))),
};
console.log(JSON.stringify(result, null, 2));
