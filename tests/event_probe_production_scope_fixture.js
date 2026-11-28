// Real complete store/AutoChess/platform/shared runtime; synthetic owned stamps only.
const assert = require('node:assert/strict');
const path = require('node:path');
const vm = require('node:vm');
const {fixture} = require('./native_pc_frida_probe_fixture.js');
const platform = process.argv[2] || 'native_pc';
const scenario = process.argv[3] || 'preparation';
const sourcePath = path.join(__dirname, '..', platform === 'native_pc' ? 'event_probe_native_pc.js' : 'event_probe_android2791.js');
const f = fixture({platform, sourcePath, researchHpReference:false});
vm.runInContext(`
 let ownedScopeCase = null;
 probeAdapter.stampClock = when => {
  if (ownedScopeCase === null) return;
  const options = ownedScopeCase;
  const scope = {protocol_version:1,status:'available',verified_same_frame:true,
   scope_key:'owned:autochess:'+options.scope,phase:options.phase,round:options.round,
   frame:when.frame,game_time:when.game_time,collection_mode:'all'};
  Object.assign(scope, options.change || {});
  when.native_autochess_scope = scope;
  // Ordinary objects are deliberately not an authority for native inactivity.
  if (options.fakeInactive) {
   when.native_battle_state = 0;
   when.native_inactive = {version:1,state:0,verified:true};
   when.native_inactive_witness = {version:1,state:0,verified:true};
  }
 };
 globalThis.productionScopeEmit = (kind, options, amount=0) => {
  ownedScopeCase = options;
  const when = time(true);
  return record('char_147_shining',kind,amount,when,{method:'owned-production-boundary'},null);
 };
 globalThis.productionScopeState = () => ({sequence,storeSequence:eventStore.sequence,
  queue:JSON.parse(JSON.stringify(queue)),fatal,stopped});
`, f.context);
function state() { return f.context.productionScopeState(); }
let tick = 0;
function emit(kind, phase, extra={}, amount=0, atZero=false) {
 f.clock(atZero ? 0 : ++tick, atZero ? 0n : BigInt(tick) * 4294967296n);
 return f.context.productionScopeEmit(kind,phase===null?null:{phase,round:2,scope:'2:'+phase,...extra},amount);
}
const kinds = ['damage','hp_damage','damage_settlement','healing','shield_absorbed','skill_start','skill_end',
 'elemental_burst','elemental_bar','enemy_enter','enemy_hp','enemy_fake_death','enemy_reborn','enemy_finish','character_born'];
if (scenario === 'preparation') {
 for (const phase of [0,1,2,3,7,8,9,100,101,102,103,104]) {
  const before=state();
  for (const kind of kinds) {
   const assembled=emit(kind,phase);
   assert.equal(assembled.kind,kind,'omission still returns assembled proof');
   assert.equal(assembled.proof.method,'owned-production-boundary');
   assert.equal(Object.hasOwn(assembled,'sequence'),false);
  }
  const after=state();
  assert.equal(after.sequence,before.sequence,'proven noncombat phase must not allocate sequence');
  assert.equal(after.queue.length,before.queue.length,'proven noncombat events must not enter canonical store');
 }
 emit('damage_settlement',4,{},75);
 assert.equal(state().sequence,1);
 assert.equal(state().queue.length,1);
 assert.equal(state().queue[0].amount,75);
} else if (scenario === 'combat') {
 for (const phase of [4,5,6]) for (const kind of kinds) {
   const assembled=emit(kind,phase);
   assert.equal(assembled.kind,kind,'combat retains assembled proof');
   assert.equal(assembled.proof.method,'owned-production-boundary');
   assert.equal(Object.hasOwn(assembled,'sequence'),true);
  }
 assert.equal(state().sequence,kinds.length*3);
 assert.equal(state().queue.length,kinds.length*3);
 emit('damage',null,{},75);
 assert.equal(state().sequence,kinds.length*3+1,'ordinary non-AutoChess behavior remains');
 assert.equal(Object.hasOwn(state().queue.at(-1),'native_autochess_scope'),false);
} else if (scenario === 'uncertain') {
 const cases=[
  {change:{status:'unknown',verified_same_frame:false}},
  {change:{status:'unknown'}},
  {change:{verified_same_frame:false}},
  {change:{verified_same_frame:1}},
  {change:{protocol_version:2}},
  {change:{protocol_version:true}},
  {change:{frame:999999}},
  {change:{frame:'1'}},
  {change:{game_time:999999}},
  {change:{collection_mode:'bad'}},
  {change:{collection_mode:undefined}},
  {change:{scope_key:''}},
  {change:{round:-1}},
  {change:{round:'2'}},
  {change:{phase:999}},
  {change:{phase:true}},
  {change:{status:'unknown',verified_same_frame:false},fakeInactive:true},
 ];
 for (const extra of cases) {
  const before=state().sequence;emit('enemy_finish',3,extra);
  assert.equal(state().sequence,before+1,'unproved scope must remain visible to strict admission');
 }
 assert.equal(state().queue.length,cases.length);
 vm.runInContext('probeAdapter.omitInactiveEvent=()=>({verified:true})',f.context);
 emit('enemy_finish',3,{change:{status:'unknown',verified_same_frame:false}});
 assert.equal(state().sequence,cases.length+1,'truthy adapter value grants no inactive permission');
} else if (scenario === 'cycles') {
 let expected=0;
 for (let match=0;match<2;match++) for (let round=1;round<=3;round++) {
  for (const kind of ['skill_end','enemy_finish','character_born']) emit(kind,3,{round,scope:match+':'+round+':prep'});
  assert.equal(state().sequence,expected);
  for (const phase of [4,5,6]) {
   emit('damage_settlement',phase,{round,scope:match+':'+round+':'+phase},75);
   expected++;
   assert.equal(state().sequence,expected);
  }
  emit('enemy_finish',7,{round,scope:match+':'+round+':cleanup'});
  assert.equal(state().sequence,expected);
 }
 assert.equal(state().queue.length,18);
 assert(state().queue.every(x=>x.amount===75));
} else if (scenario === 'zero') {
 emit('enemy_finish',3,{},0,true);
 assert.equal(state().sequence,0,'proven noncombat zero remains noncombat');
 emit('character_born',4,{},0,true);
 emit('damage_settlement',4,{},75,true);
 assert.equal(state().sequence,2);
 assert(state().queue.every(x=>x.frame===0&&x.game_time===0));
 emit('enemy_finish',3,{change:{status:'unknown',verified_same_frame:false}},0,true);
 assert.equal(state().sequence,3,'zero alone is no inactivity proof');
} else throw Error('unknown scenario');
assert.equal(state().sequence,state().storeSequence);
assert.equal(state().fatal,null);
assert.equal(state().stopped,false);
console.log(JSON.stringify({result:'PASS',platform,scenario,sequence:state().sequence,
 realSharedRuntime:true,ownedStamps:true,noGame:true,noNativeInactiveProofClaim:true}));

