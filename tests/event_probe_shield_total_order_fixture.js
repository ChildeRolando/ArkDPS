'use strict';
// The original dev26 fixture is immutable evidence of the bad schedule.
// This new driver changes only synthetic native invocation order in memory;
// all production initialization, native plans, hooks and owned reads remain
// the same. The audited Apply body calls Unit before gameMode pre-apply and
// returns on full cancellation before gameMode pre-apply is ever reached.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const filename=path.resolve(__dirname,'event_probe_shield_total_fixture.js');
// Template literals use LF even when Git checks the fixture out as CRLF.
let source=fs.readFileSync(filename,'utf8').replace(/\r\n?/g,'\n');
function once(before,after){assert.equal(source.split(before).length,2,'Unique stock-order edit: '+before);source=source.replace(before,after);}
once("function run(mode='mixed',options={}){",`function run(mode='mixed',options={}){
 const scheduleFault=options.scheduleFault??null;
 assert([null,'pre_before_unit','missing_post_mode','duplicate_post_mode','post_on_pure'].includes(scheduleFault),'Known stock-order fault');`);
const modePre=`   stock('mode_pre',[h.mode,target,modifier],()=>{
    if(mode==='hotfix')f.write(f.totalClasses.DefaultGameMode.add(0xb8).readPointer().add(0x300),f.ptr(0x1234));
   },f.ptr(0x123401));`;
once(modePre,`   const modePre=()=>{
${modePre}
   };
   if(scheduleFault==='pre_before_unit')modePre();`);
once("   if(mode==='nested_fresh'||mode==='nested_inherit')nestedChild(mode==='nested_inherit'?total:0n);",`   // Apply's own post-Unit cancellation check is not the Unit tail getter.
   stock('cancel',[modifier],()=>{},f.ptr(remaining===0?0x123401:0x123400));
   if(remaining!==0&&scheduleFault!=='pre_before_unit'&&scheduleFault!=='missing_post_mode'){
    modePre();if(scheduleFault==='duplicate_post_mode')modePre();
   }else if(remaining===0&&scheduleFault==='post_on_pure')modePre();
   if(mode==='nested_fresh'||mode==='nested_inherit')nestedChild(mode==='nested_inherit'?total:0n);`);
once("   stock('cancel',[mod],()=>{},f.ptr(0x123400));stock('mode_pre',[h.mode,victim,mod],()=>{},f.ptr(0x123401));",
 "   stock('cancel',[mod],()=>{},f.ptr(0x123400));");
once("   });call(hp,'child_hp',[victim],()=>{f.write(victim.add(0x40),fixed(42));f.write(mod.add(0x48),fixed(-8));});",
 "   });stock('cancel',[mod],()=>{},f.ptr(0x123400));stock('mode_pre',[h.mode,victim,mod],()=>{},f.ptr(0x123401));call(hp,'child_hp',[victim],()=>{f.write(victim.add(0x40),fixed(42));f.write(mod.add(0x48),fixed(-8));});");
once(" return {mode,platform:options.platform??'native_pc',mark,batch,events:batch.events,replay,trace,roots,",
 " return {mode,schedule:'native_unit_then_mode_pre',schedule_fault:scheduleFault,platform:options.platform??'native_pc',mark,batch,events:batch.events,replay,trace,roots,");
const fixture=new Module(filename,module);fixture.filename=filename;fixture.paths=module.paths;fixture._compile(source,filename);
module.exports=fixture.exports;
if(require.main===module)process.stdout.write(JSON.stringify(module.exports.run(process.argv[2]||'mixed',{
 owned:process.argv.includes('--owned')})));
