'use strict';
// Vary callback return vs actual HP commit independently in the existing world.
const fs=require('fs'),path=require('path'),Module=require('module');
const filename=path.join(__dirname,'event_probe_nested_elemental_chain_fixture.js');
let source=fs.readFileSync(filename,'utf8');source=source.slice(0,source.indexOf('const output={};'));
source=source.replace('fixtureOptions:{settlement:true}','fixtureOptions:{settlement:true,researchHpReference:false}');
source=source.replace(' apply.onLeave.call(outer);',`
 if(fault==='late_parent_uid')f.write(source.add(0x18),99);
 if(fault==='late_target_uid')f.write(target.add(0x18),99);
 if(fault==='late_clock')f.clock(row.frame+1,fixed(row.when));
 if(fault==='late_scope')f.write(f.machine.add(0x5c),5);
 if(fault==='late_delta')f.write(modifier.add(0x48),fixed(-19));
 if(fault==='late_cancel')f.write(modifier.add(0x70),2);
 if(fault==='late_shield_unknown')outer.numericShieldUnknown=true;
 apply.onLeave.call(outer);`);
source+='\nmodule.exports={run,synthetic};';
const mod=new Module(filename,module);mod.filename=filename;mod.paths=Module._nodeModulePaths(__dirname);mod._compile(source,filename);
const {run,synthetic}=mod.exports,result={};
for(const platform of ['native_pc','android']){
 const rows={
  returned_before_hp:{...synthetic(2,'children_before_parent'),name:'returned_before_hp',parentTargetReturnedBeforeHp:true},
  pending_after_hp:{...synthetic(2),name:'pending_after_hp',parentTargetPending:true},
 };
 for(const row of Object.values(rows))for(const step of row.steps)step[0]='char_1040_blaze2';
 result[platform]={};
 for(const [timing,row] of Object.entries(rows)){
  result[platform][timing]={valid:run(platform,row),invalid:{}};
  for(const fault of ['late_parent_uid','late_target_uid','late_clock','late_scope','late_delta','late_cancel',
   'late_shield_unknown','child_hp_discontinuous','child_source_uid','child_record_changed'])
   result[platform][timing].invalid[fault]=run(platform,row,fault);
 }
}
console.log(JSON.stringify(result));
