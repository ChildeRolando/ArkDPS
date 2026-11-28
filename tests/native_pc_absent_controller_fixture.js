'use strict';
// Real cold-plan geometry and strict same-record replay; no live fallback.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const file=path.join(__dirname,'native_pc_cold_source_replay_fixture.js');
let source=fs.readFileSync(file,'utf8');source=source.slice(0,source.indexOf('const record=capture(),binding=reduce(record);'));
const loop="for(const field of plan.fields){fields.push({...field,status:'ok'});node(field.projection_root,f.ptr(field.absolute_address),field);}";
assert(source.includes(loop));
source=source.replace(loop,"for(const field of plan.fields){const start=fields.length;fields.push({...field,status:'ok'});try{node(field.projection_root,f.ptr(field.absolute_address),field);}catch(error){fields[start].status='field_unreadable';for(const s of segments)if(s.field_id===field.field_id)s.status='unreadable';}}");
const tail=String.raw`
const cp=require('node:child_process'),outdir=process.env.ARKDPS_ABSENT_NATIVE_OUT,exe=process.env.ARKDPS_ABSENT_NATIVE_EXE;
const parent=original.readPointer.call(f.controllerClass.add(0x58)),statics=original.readPointer.call(parent.add(0xb8));
const savedController=original.readPointer.call(statics),cases=[];let savedRecord,savedWhen;
const savedNative=original.readPointer.call(f.controller.add(0x10)),savedLogger=original.readPointer.call(f.controller.add(0xe0)),savedLevel=original.readPointer.call(f.controller.add(0x160)),savedStats=original.readPointer.call(original.readPointer.call(f.controller.add(0xe0)).add(0x30));
for(const test of [{name:'absent',allow:true},{name:'parent_null',parentNull:true},{name:'statics_null',staticsNull:true},
 {name:'parent_unreadable',missingParent:true},{name:'statics_unreadable',missingStatics:true},
 {name:'open_slot_unreadable',missingOpen:true},{name:'close_slot_unreadable',missingClose:true},
 {name:'null_to_present',endController:true},{name:'parent_changed',endParent:true},{name:'statics_changed',endStatics:true},
 {name:'clock_changed',clock:true},{name:'frame_changed',frame:true},{name:'negative_clock',negative:true},
 {name:'unknown_mode',mode:true},{name:'stale_when',staleWhen:true},{name:'missing_token',noToken:true},
 {name:'state0_roots_null',present:true,state:0,nativeNull:true,loggerNull:true,levelNull:true,allow:true},
 {name:'state1_logger_null',present:true,state:1,loggerNull:true,allow:true},
 {name:'state1_level_null',present:true,state:1,levelNull:true,allow:true},
 {name:'state1_native_null',present:true,state:1,nativeNull:true,allow:true},
 {name:'state1_stats_null',present:true,state:1,statsNull:true,allow:true},
 {name:'active2_logger_null',present:true,state:2,loggerNull:true},
 {name:'active2_level_null',present:true,state:2,levelNull:true},
 {name:'state1_to_active2',present:true,state:1,loggerNull:true,endState:2},
 {name:'present_combat',present:true,combat:true}]){
 f.write(f.controllerClass.add(0x58),test.parentNull?f.ptr(0):parent);f.write(parent.add(0xb8),test.staticsNull?f.ptr(0):statics);
 f.write(statics,test.present?savedController:f.ptr(0));f.write(f.controller.add(0x228),test.state??2);f.write(f.machine.add(0x5c),4);f.clock(0,test.negative?-1n:0n);
 f.write(f.controller.add(0x10),test.nativeNull?f.ptr(0):savedNative);f.write(f.controller.add(0xe0),test.loggerNull?f.ptr(0):savedLogger);f.write(f.controller.add(0x160),test.levelNull?f.ptr(0):savedLevel);f.write(savedLogger.add(0x30),test.statsNull?f.ptr(0):savedStats);
 let r=capture();let nativeError=null;
 if(exe){
  const clock=vm.runInContext('clock',c),input={plan:{...plan,schema_version:1,complete:true,abi:'win64-gp',address:'0x1',arg_count:0,arg_mask:0,globals:[],required_projections:[],fields:[...plan.fields,...[[100,'clock_open'],[101,'clock_close']].map(([field_id,role])=>({field_id,role,phase:'checkpoint',root:'absolute',root_index:0,absolute_address:clock.toString(),pointer_offsets:[],offset:0,bytes:12,kind:'bytes',guard_id:0,guard_side:'none',required:true}))]},memory:r.segments.map(s=>({address:s.address,bytes:[...new Uint8Array(s.bytes)]}))};
  fs.writeFileSync(outdir+'/'+test.name+'-input.json',JSON.stringify(input));const run=cp.spawnSync(exe,[],{input:JSON.stringify(input),encoding:'utf8',maxBuffer:16*1024*1024});
  fs.writeFileSync(outdir+'/'+test.name+'-stdout.json',run.stdout||'');assert.equal(run.status,0,run.stderr||String(run.error));const held=JSON.parse(run.stdout);nativeError=held.error;
  r={...r,fields:held.fields,segments:held.segments.map(s=>({...s,bytes:Uint8Array.from(s.bytes).buffer}))};
 }
 const slot=statics.toString(),parentSlot=f.controllerClass.add(0x58).toString(),staticsSlot=parent.add(0xb8).toString();
 if(test.missingOpen||test.missingClose)r.segments=r.segments.filter(s=>!(s.role===(test.missingOpen?'cold.root_open':'cold.root_close')&&s.address===slot));
 if(test.missingParent||test.missingStatics)r.segments=r.segments.filter(s=>!(s.role==='cold.root_open'&&s.address===(test.missingParent?parentSlot:staticsSlot)));
 for(const s of r.segments){if(s.role==='cold.root_close'){
  if(test.endController&&s.address===slot)new DataView(s.bytes).setBigUint64(0,BigInt(savedController.toString()),true);
  if(test.endParent&&s.address===parentSlot)new DataView(s.bytes).setBigUint64(0,0x12345000n,true);
  if(test.endStatics&&s.address===staticsSlot)new DataView(s.bytes).setBigUint64(0,0x12346000n,true);
  if(test.endState!==undefined&&s.address===f.controller.add(0x228).toString()){const view=new DataView(s.bytes);if(s.bytes.byteLength===1)view.setUint8(0,test.endState);else view.setInt32(0,test.endState,true);}
 }if(s.role==='clock_close'){
  if(test.clock)new DataView(s.bytes).setBigInt64(4,1n,true);if(test.frame)new DataView(s.bytes).setUint32(0,1,true);
 }}
 if(test.mode)r.facts.mode_epoch=999;
 c.absentRecord=r;c.absentWhenFrame=test.staleWhen?1:0;c.noAbsentToken=!!test.noToken;replaying=true;
 try{vm.runInContext('{__arkdpsReplayBegin(absentRecord);const savedAbsentToken=__arkdpsReplayModeRecord;if(noAbsentToken)__arkdpsReplayModeRecord=undefined;try{globalThis.absentWhen={frame:absentWhenFrame,game_time:0};globalThis.absentBinding=prepareCapturedColdBinding(absentRecord);capturedNativeScopePoint(absentWhen);globalThis.absentPermission=probeAdapter.omitInactiveEvent(absentWhen);globalThis.absentSpoof=probeAdapter.omitInactiveEvent({...absentWhen,controller_absent:true,status:"inactive"});}finally{globalThis.absentSummary=__arkdpsReplayEnd();__arkdpsReplayModeRecord=savedAbsentToken;}}',c);}finally{replaying=false;}
 assert.equal(c.absentPermission,!!test.allow,test.name+': '+JSON.stringify(c.absentSummary));assert.equal(c.absentSpoof,false,test.name);
 if(test.allow){assert.equal(c.absentBinding,null);assert.equal(c.absentSummary.complete,true);if(exe)assert.equal(nativeError,0);savedRecord=r;savedWhen=c.absentWhen;}
 if(test.combat){assert(c.absentBinding);assert.equal(c.absentBinding.native_autochess_context.status,'available');assert.equal(c.absentSummary.complete,true);}
 if(test.missingOpen||test.missingClose||test.missingParent||test.missingStatics){assert.equal(c.absentSummary.complete,false);assert(c.absentSummary.structural_gaps.length>0);}
 cases.push({case:test.name,allowed:c.absentPermission,complete:c.absentSummary.complete,native_error:nativeError});
}
c.absentRecord=savedRecord;c.oldAbsentWhen=savedWhen;replaying=true;
try{vm.runInContext('__arkdpsReplayBegin(absentRecord);try{globalThis.absentOldPermission=probeAdapter.omitInactiveEvent(oldAbsentWhen);prepareCapturedColdBinding(absentRecord);capturedNativeScopePoint(oldAbsentWhen);globalThis.absentReusedPermission=probeAdapter.omitInactiveEvent(oldAbsentWhen);}finally{__arkdpsReplayEnd();}',c);}finally{replaying=false;}
assert.equal(c.absentOldPermission,false);assert.equal(c.absentReusedPermission,false,'new lease cannot reuse absence');
assert.equal(late,0);for(const name of methods)P.prototype[name]=original[name];
console.log('PASS_ABSENT_CONTROLLER',JSON.stringify({cases,late_reads:late,native_capture:!!exe}));
`;
const m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(__dirname);m._compile(source+tail,file);
