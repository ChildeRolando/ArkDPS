'use strict';
const assert=require('node:assert/strict');
const {world}=require('./native_pc_autochess_context_fixture.js');
const fixed=(3000000n<<32n)+37n;
const rows=[];
for(const platform of ['native_pc','mumu'])for(const scenario of ['direct','prepare_then_start','intervening_callback']){
 const f=world({platform,fixtureOptions:{roundResetMethod:true,settlement:true}});
 f.clock(300,fixed);f.mark();f.write(f.center.add(0x3c),2);
 const hook=f.callback('ClearRunTimeData',f.controllerClass);
 function reset(){const call={threadId:1};hook.onEnter.call(call,[f.controller]);f.clock(0,0n);hook.onLeave.call(call);}
 if(scenario!=='direct')f.write(f.machine.add(0x5c),3);
 reset();
 if(scenario!=='direct'){
  if(scenario==='intervening_callback'){
   const skill=f.callback('OnSkillStart',f.character),call={threadId:1};skill.onEnter.call(call,[f.unit('char_shared',10)]);skill.onLeave.call(call);
  }
  f.write(f.machine.add(0x5c),4);reset();
 }
 const mark=f.mark(),batch=f.context.rpc.exports.readEvents(mark.sequence,mark.sequence),point=batch.autochess_round_start;
 if(scenario==='intervening_callback')assert.equal(point,undefined,'intervening callback cannot lend the first reset clock');
 else{
  assert(point,platform+':'+scenario);assert.equal(point.version,3);
  assert.deepEqual(JSON.parse(JSON.stringify(point.previous_clock)),{frame:300,game_time:Number(fixed)/4294967296,native_fixed_time:fixed.toString()});
  assert.notEqual(BigInt(Math.round(point.previous_clock.game_time*4294967296)),fixed,'fixture must distinguish exact raw fixed from Number reconstruction');
  assert.equal(point.frame,0);assert.equal(point.native_fixed_time,'0');
 }
 rows.push({platform,scenario,version:point?.version??null,previous_clock:point?.previous_clock??null});
}
console.log('PASS_ROUND_RESET_PREVIOUS_CLOCK',JSON.stringify(rows));
