'use strict';
// Add only owned native inputs to the audited-order driver. The real total
// resolver, capture plans, callbacks, reader and business decisions are reused.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const filename=path.resolve(__dirname,'event_probe_shield_total_order_fixture.js');
let driver=fs.readFileSync(filename,'utf8');
const nativeBody=`   if(scheduleFault==='pre_before_unit')modePre();
   {
    const fault=options.emptyActionFault??null;
    const known=[null,'nonempty_outside_buff','header_changed','count_changed','class_changed','closing_class_changed','temporary_scope','snapshot_changed',
     'opening_snapshot_mismatch','missing_close','prior_failure','bad_return','hotfix'];
    assert(known.includes(fault),'Known empty action fault');
    const actions=f.alloc(),snapshot=f.alloc();
    f.write(actions,f.totalArrayClass);f.write(actions.add(8),f.ptr(0));f.write(actions.add(0x10),f.ptr(0));f.write(actions.add(0x18),0);
    f.write(snapshot.add(0x10),f.ptr(0));
    for(const offset of [0,0x10])f.write(snapshot.add(0x20+offset),modifier.add(offset).readPointer());
    for(const offset of [0x30,0x48,0x50])f.write(snapshot.add(0x20+offset),BigInt(modifier.add(offset).readS64().toString()));
    for(const offset of [0x60,0x68,0x70])f.write(snapshot.add(0x20+offset),modifier.add(offset).readS32());
    if(fault==='opening_snapshot_mismatch')f.write(snapshot.add(0x70),1n);
    if(fault==='nonempty_outside_buff'||fault==='count_changed'){
     const node=f.alloc();f.write(node,f.totalClasses.BlockDamage);f.write(actions.add(0x20),node);
     if(fault==='nonempty_outside_buff')f.write(actions.add(0x18),1);
    }
    if(fault==='class_changed')f.write(actions,f.totalClasses.ActionNode);
    if(fault==='hotfix')f.write(f.totalClasses.ActionUtil.add(0xb8).readPointer().add(8),f.ptr(1234));
    if(fault==='prior_failure')stock('lua',[f.ptr(1234)]);
    emptyActionActive=true;
    stock('action_util',[actions,f.ptr(fault==='nonempty_outside_buff'?128:1),f.ptr(0),snapshot],()=>{
     if(fault==='header_changed')f.write(actions.add(8),f.ptr(1234));
     if(fault==='count_changed')f.write(actions.add(0x18),1);
     if(fault==='closing_class_changed')f.write(actions,f.totalClasses.ActionNode);
     if(fault==='temporary_scope')f.write(f.center.add(0x3c),2);
     if(fault==='snapshot_changed')f.write(snapshot.add(0x70),1n);
    },f.ptr(fault==='bad_return'||fault==='nonempty_outside_buff'?0:0x123401));
    if(fault==='temporary_scope')f.write(f.center.add(0x3c),1);
    emptyActionActive=false;
   }
`;
const edits=[
 [" const h=setup(options),{f,source,target}=h,trace=[];", " let emptyActionActive=false;\n const h=setup(options),{f,source,target}=h,trace=[];"],
 ["  if(!(mode==='drop_close'&&label==='execute')){", "  if(!(mode==='drop_close'&&label==='execute')&&!(emptyActionActive&&options.emptyActionFault==='missing_close'&&label==='action_util')){"],
 ["   if(scheduleFault==='pre_before_unit')modePre();",nativeBody]];
const insertion=edits.map(([before,after])=>'once('+JSON.stringify(before)+','+JSON.stringify(after)+');').join('\n');
assert.equal(driver.split('const fixture=new Module(filename,module);').length,2);
driver=driver.replace('const fixture=new Module(filename,module);',insertion+'\nconst fixture=new Module(filename,module);');
const fixture=new Module(filename,module);fixture.filename=filename;fixture.paths=module.paths;fixture._compile(driver,filename);
module.exports=fixture.exports;
if(require.main===module)process.stdout.write(JSON.stringify(module.exports.run(process.argv[2]||'mixed',{
 owned:process.argv.includes('--owned'),emptyActionFault:process.argv[3]?.startsWith('--')?null:process.argv[3]??null})));
