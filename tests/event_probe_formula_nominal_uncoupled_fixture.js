'use strict';
// Add callback input schedules to the existing owned formula harness without
// changing its fixture file or synthesizing any component/consumer decision.
const fs=require('node:fs'),Module=require('node:module'),path=require('node:path');
const filename=path.resolve(__dirname,'event_probe_formula_nominal_fixture.js');
let source=fs.readFileSync(filename,'utf8');
function input(before,after){
 if(source.split(before).length!==2)throw Error('formula fixture input point changed: '+before);
 source=source.replace(before,after);
}
input('  const f = world({platform, fixtureOptions:',
 `  const schedule=mode;
  if(mode.startsWith('outputs')||mode.startsWith('before_conflict')||mode==='two_applies')mode=mode.split(':')[1]||'ordinary';
  const f = world({platform, fixtureOptions:`);
input('      formulaFinal.onEnter.call(b, [attack]); formulaFinal.onLeave.call(b, f.ptr(fixed(before)));',
 `      formulaFinal.onEnter.call(b, [attack]); formulaFinal.onLeave.call(b, f.ptr(fixed(before)));
      if(schedule.startsWith('before_conflict')){
        const next={threadId:1};
        if(schedule.startsWith('before_conflict_type'))f.write(attack.add(plan.damageType),2);
        formulaFinal.onEnter.call(next,[attack]);formulaFinal.onLeave.call(next,f.ptr(fixed(before+1)));
        f.write(attack.add(plan.damageType),1);
      }`);
input('    formulaOuter.onLeave.call(a, f.ptr(formulaBits));',
 `    if(schedule.startsWith('before_conflict'))f.context.beforeConflictObserved=!!a.formula?.conflict;
    formulaOuter.onLeave.call(a, f.ptr(formulaBits));`);
input('  f.write(modifier.add(0x30), entryBits); apply.onEnter.call(outer, [target, modifier]);',
 `  f.write(modifier.add(0x30), entryBits); apply.onEnter.call(outer, [target, modifier]);
  let take=null,taken=null;
  if(schedule.startsWith('outputs_target')){
    take=f.callback('OnTakeDamage',f.unitClass);taken={threadId:1};take.onEnter.call(taken,[target,modifier]);
  }`);
input('  f.write(target.add(0x40), fixed(70)); f.write(modifier.add(0x48), fixed(-30)); hp.onLeave.call(write);',
 `  f.write(target.add(0x40), fixed(70)); f.write(modifier.add(0x48), fixed(-30)); hp.onLeave.call(write);
  if(take)take.onLeave.call(taken);`);
input("  apply.onLeave.call(outer); skill('skill_end');",
 `  if(mode==='clock')f.clock(31,fixed(1.1));
  if(schedule.startsWith('outputs')){
    const output=f.callback('OnAfterOutputDamage',f.entity);
    for(const value of schedule.startsWith('outputs_target')?[nominal,nominal]:[nominal,nominal+1]){
      f.write(modifier.add(0x30),fixed(value));
      const out={threadId:1};output.onEnter.call(out,[source,modifier]);output.onLeave.call(out);
    }
    f.write(modifier.add(0x30),returnBits);
  }
  vm.runInContext(\`globalThis.uncoupledInputs=[];
    const captureUncoupledInputs=atomicCaptureComponentFacts;
    atomicCaptureComponentFacts=function(frame,ledger,end){
      if(frame.parentFrameId===0)uncoupledInputs.push({
        output_ambiguous:!!frame.scope.outputAmbiguous,settlement_ambiguous:!!frame.scope.settlementAmbiguous,
        nominal_direct:!!frame.scope.mitigation?.nominalDirect,
        before_known:Number.isFinite(frame.scope.mitigation?.before),
        before_conflict:globalThis.beforeConflictObserved===true,
        own_return_lease:frame.scope.atomicHpReturn===end,
        canonical_original:!!frame.atomicHpEvent});
      return captureUncoupledInputs(frame,ledger,end);
    };\`,f.context);
  apply.onLeave.call(outer);
  if(schedule==='two_applies'){
    const second=f.modifier(source,target,40,0,1),call={threadId:1},setter={threadId:1};
    apply.onEnter.call(call,[target,second]);hp.onEnter.call(setter,[target]);
    f.write(target.add(0x40),fixed(55));f.write(second.add(0x48),fixed(-15));
    hp.onLeave.call(setter);apply.onLeave.call(call);
  }
  skill('skill_end');`);
input('  return {mode, platform, replay, mark, batch, events: batch.events,',
 `  return {mode:schedule, platform, replay, mark, batch, events: batch.events,
    callback_inputs:JSON.parse(vm.runInContext('JSON.stringify(uncoupledInputs)',f.context)),`);
const loaded=new Module(filename,module);loaded.filename=filename;loaded.paths=module.paths;
loaded._compile(source,filename);
const MODES=['ordinary','outputs','outputs_target','before_conflict','before_conflict_type','two_applies',
 'outputs:final_bit_mismatch','outputs:source_uid','outputs:target_uid','outputs:clock','outputs:cancel',
 'outputs:wrong_return_lease','outputs:entry_mismatch','outputs:closing_remainder','outputs:formula_ambiguous',
 'outputs:optional_pair_below_hp','before_conflict:formula_ambiguous','before_conflict:formula_source_uid',
 'before_conflict:formula_target_uid','before_conflict:formula_type'];
function run(mode,options={}){return loaded.exports.run(mode,options);}
function shieldBudget(options={}){
 const file=path.resolve(__dirname,'event_probe_component_fixture.js');
 const raw=fs.readFileSync(file,'utf8'),marker='  apply.onLeave.call(outer);';
 if(raw.split(marker).length!==2)throw Error('component fixture input point changed');
 const input=raw.replace(marker,
  `  vm.runInContext('shieldMitigationEvidence=function(){throw Error("optional pair unavailable");};',f.context);\n`+marker);
 const scope=new Module(file,module);scope.filename=file;scope.paths=module.paths;scope._compile(input,file);
 return scope.exports.run('nominal_below_hp_shield',options);
}
module.exports={run,MODES,shieldBudget};
if(require.main===module){
 const reports={};
 for(const environment of ['native_pc','mumu','owned']){
  const options={platform:environment==='mumu'?'mumu':'native_pc',owned:environment==='owned'};
  for(const mode of MODES)reports[environment+':'+mode]=run(mode,options);
  for(const mode of ['outputs','outputs_target','before_conflict','before_conflict_type'])
   reports[environment+':v4:'+mode]=run(mode,{...options,newFlag:false});
  reports[environment+':v4:optional_shield_budget']=shieldBudget(options);
 }
 process.stdout.write(JSON.stringify(reports));
}
