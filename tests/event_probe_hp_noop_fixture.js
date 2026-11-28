'use strict';
// An independently captured native HP writer can prove zero consumption too.
const assert=require('node:assert/strict');
const {run}=require('./event_probe_hp_settlement_fixture.js');
const results={};
for(const platform of ['native_pc','mumu']){
 results[platform]={};
 for(const owned of (platform==='native_pc'?[false,true]:[false]))for(const mode of ['positive','target-and-writer']){
  const report=run(mode,owned,true,true,platform,true);
  assert.equal(report.noConsumption,true,platform+':'+mode);
  assert.equal(report.mark.sequence,1,'retain the existing raw observation only');
  assert.equal(report.batch.enemy_damage_unknown,false);
  const [raw]=report.batch.events;
  assert.equal(report.batch.events.length,1);
  assert.equal(raw.kind,'damage','do not invent a damage_settlement hit');
  assert.equal(raw.amount,40,'preserve the existing nominal observation');
  assert.equal(raw.hp_before,1);assert.equal(raw.hp_after,1);assert.equal(raw.real_delta,0);
  results[platform][mode+(owned?':owned':':direct')]=report;
 }
 for(const mode of ['no-writer','multiple-writer','source-uid','uid-change','cross-frame',
  'other-thread','max-hp-dirty','shield-unknown','unclocked-shield','unmatched-delta','foreign-nested','unknown-nested']){
  const report=run(mode,false,true,true,platform,true);
  assert.equal(report.noConsumption,false,'no-op needs the original independent proof: '+mode);
  assert(report.batch.enemy_damage_unknown||report.batch.damage_unknown||
   report.batch.events.some(e=>e.kind==='damage_settlement'&&e.settlement_complete===false),mode);
 }
 for(const mode of (platform==='native_pc'?['changed-entry','changed-guard']:[])){
  const report=run(mode,true,true,true,platform,true);
  assert.equal(report.noConsumption,false,mode);
 }
}
console.log(JSON.stringify(results));
