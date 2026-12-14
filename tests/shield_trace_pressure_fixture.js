'use strict';
// Diagnostic retention pressure over real producer hooks. The child Apply
// branch is independently pinned stock get_isCancelled(value0) -> early return;
// these children create no HP debit, money amount or made-up complete shield.
// The surrounding positive Block schedule remains the independent native-chain
// fixture. No production authority, state or trace payload is injected.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const fixtureFile=path.resolve(__dirname,'event_probe_shield_native_chain_fixture.js');
let source=fs.readFileSync(fixtureFile,'utf8');
const setupAnchor=' const expected=math.executeBlock(config),h=options.sharedHandle??setup(options),{f,source:actor,target}=h;';
assert.equal(source.split(setupAnchor).length,2,'Unique unmodified producer setup');
source=source.replace(setupAnchor,setupAnchor+`
 if(options.disableTrace)vm.runInContext('atomicShieldTraceEnter=function(){};atomicShieldTraceLeave=function(){};atomicShieldTraceOpen=function(){};atomicShieldTracePublish=function(){return null;};',f.context);
`);
const anchor=" call(applyRva,'apply',[target,original,ptr(0)],()=>{";
assert.equal(source.split(anchor).length,2,'Unique outer native Apply body');
source=source.replace(anchor,anchor+`
  const preludeCancels=options.preludeCancels??0;
  assert(Number.isInteger(preludeCancels)&&preludeCancels>=0&&preludeCancels<=4200);
  for(let i=0;i<preludeCancels;i++){
   // Mechanical observation pressure: independent initialized local copies,
   // known stock read-only cancellation getter, no invented damage frames.
   // This repetition is not claimed as a reachable stock gameplay call graph.
   const copy=alloc();put(copy,math.snapshot(math.modifier({value_bits:math.fixed(40)})));
   role('cancel',[copy],()=>{},ptr(0));
  }
  const pressureCount=options.pressureChildren??0;
  assert(Number.isInteger(pressureCount)&&pressureCount>=0&&pressureCount<=2000);
  const firstFailureAt=options.firstFailureAt??0;assert(Number.isInteger(firstFailureAt)&&firstFailureAt>=0&&firstFailureAt<Math.max(pressureCount,1));
  for(let pressureIndex=0;pressureIndex<pressureCount;pressureIndex++){
   const pressureTarget=f.unit('enemy_trace_pressure_'+pressureIndex,1000+pressureIndex);
   write(pressureTarget,f.enemyClass);write(pressureTarget.add(0x25),1);write(pressureTarget.add(0x26),0);
   write(pressureTarget.add(0x40),math.fixed(100));
   write(pressureTarget.add(0x148).readPointer(),target.add(0x148).readPointer().readPointer());
   const pressureModifier=f.modifier(actor,pressureTarget,0,0,1);
   // One independently visible carried aggregate exercises the first-failure
   // witness. Native value0 Apply still returns before doing any damage.
   put(pressureModifier,math.snapshot(math.modifier({value_bits:0n,extra_bits:pressureIndex===firstFailureAt?math.fixed(1):0n})));
   write(pressureModifier.add(0x10),pressureTarget);write(pressureModifier.add(0x18),1000+pressureIndex);
   // The actual stock Apply checks its own value0 cancellation and returns
   // before Unit.OnTakeDamage. No invented Unit/Buff traversal follows.
   call(applyRva,'pressure_apply',[pressureTarget,pressureModifier,ptr(0)],()=>
    role('cancel',[pressureModifier],()=>{},ptr(1)));
  }
`);
const loaded=new Module(fixtureFile,module);loaded.filename=fixtureFile;loaded.paths=module.paths;loaded._compile(source,fixtureFile);
function run(children=1000,options={}){
 const result=loaded.exports.run('pure',{owned:true,pressureChildren:children,...options});
 result.pressure_domain=options.preludeCancels?'mechanical_readonly_cancel_repetition_not_gameplay_call_graph':'native_zero_apply_fanout';
 return result;
}
module.exports={run};
if(require.main===module){
 const report=run(Number(process.argv[2]??1000));
 const shadow=report.batch.hp_context.find(context=>context.shield_total_trace);
 process.stdout.write(JSON.stringify({events:report.events,trace:shadow?.shield_total_trace,
  capture:shadow?.shield_total_capture,replay:report.replay,unobserved:report.unobserved}));
}
