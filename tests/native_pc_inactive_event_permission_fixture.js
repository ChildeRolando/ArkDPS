'use strict';
// Reuse strict owned-byte fixtures by compiling private extensions in memory;
// never modify a shared fixture, synthesize a provider brand, or permit live IO.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const root=path.resolve(__dirname,'..');
function run(name,source){const file=path.join(__dirname,name),m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(__dirname);m._compile(source,file);}

// This scope-only fixture slices out mode setup. Restore the actual declaration
// and its fixture's declared initial epoch before exercising the new consumer.
const warm=fs.readFileSync(path.join(__dirname,'native_pc_captured_publication_fixture.js'),'utf8')
 .replace('nativeCaptureModeEpoch=0;', 'const nativeCaptureModeHistory=new Map([[0,"all"]]);nativeCaptureModeEpoch=0;');
const warmBody=String.raw`
const cases=[{name:'none',open:0,close:0,allow:true},{name:'initializing',open:1,close:1,allow:true},
 {name:'state_crossed',open:1,close:2},{name:'combat_zero',open:2,close:2,zero:true},
 {name:'finished',open:3,close:3},{name:'unknown_state',open:-1,close:-1},
 {name:'missing_root',open:1,close:1,missing:true},{name:'changed_root',open:1,close:1,changed:true},
 {name:'clock_crossed',open:1,close:1,clock:true},{name:'missing_graph',open:1,close:1,noGraph:true},
 {name:'wrong_mode',open:1,close:1,wrongMode:true},{name:'missing_token_helper',open:1,close:1,noToken:true}];
globalThis.warmInactiveCases=[];let savedWhen,savedRecord;
for(const test of cases){
 const r=checkRecordView(autoRecord());
 for(const s of r.segments){
  if(s.role==='scope.controller.state.open')new DataView(s.bytes).setInt32(0,test.open,true);
  if(s.role==='scope.controller.state.close')new DataView(s.bytes).setInt32(0,test.close,true);
  if(test.zero&&['scope.clock_open','scope.clock_close','clock_open','clock_close'].includes(s.role)){
   new DataView(s.bytes).setUint32(0,0,true);new DataView(s.bytes).setBigInt64(4,0n,true);
  }
  if(test.changed&&s.role==='scope.singleton.after')new DataView(s.bytes).setBigUint64(0,0x9999n,true);
  if(test.clock&&s.role==='scope.clock_close')new DataView(s.bytes).setBigInt64(4,6n*4294967296n,true);
 }
 if(test.missing)r.segments=r.segments.filter(s=>s.role!=='scope.singleton.after');
 if(test.noGraph)r.facts.scope_revision=999;
 if(test.wrongMode)r.facts.mode_epoch=99;
 const modeHelper=__arkdpsReplayModeRecord;if(test.noToken)__arkdpsReplayModeRecord=undefined;
 __arkdpsReplayBegin(r);const when={frame:test.zero?0:10,game_time:test.zero?0:5};let value,error=null;
 try{value=capturedNativeScopePoint(when);}catch(e){error=e;}
 const allowed=omitNativeInactiveEvent(when);
 if(allowed){
  savedWhen=when;savedRecord=r;
  const point=nativeInactiveRecords.get(r),copy={...when};
  if(!point||rememberNativeInactiveSample(copy,r,{...point})!==false||omitNativeInactiveEvent(copy))throw Error('copied private warm point authorized');
  if(rememberNativeInactiveSample(copy,r,{token:__arkdpsReplayModeRecord(),state:0,frame:when.frame,game_time:when.game_time})!==false)throw Error('forged warm point authorized');
  when.frame++;if(omitNativeInactiveEvent(when))throw Error('changed frame authorized');when.frame--;
  when.game_time++;if(omitNativeInactiveEvent(when))throw Error('changed time authorized');when.game_time--;
 }
 if(omitNativeInactiveEvent({...when,status:'inactive'}))throw Error('ordinary object forged inactive permission');
 const summary=__arkdpsReplayEnd();__arkdpsReplayModeRecord=modeHelper;
 if(allowed!==!!test.allow)throw Error('warm permission '+test.name+' '+allowed+' '+error);
 if(test.zero&&value?.phase!==4)throw Error('real combat zero was suppressed');
 if(omitNativeInactiveEvent(when))throw Error('permission survived outside replay');
 warmInactiveCases.push({case:test.name,allowed,threw:!!error,complete:summary.complete});
}
const other=checkRecordView(autoRecord());__arkdpsReplayBegin(other);
if(omitNativeInactiveEvent(savedWhen))throw Error('cross-record old when authorized');__arkdpsReplayEnd();
__arkdpsReplayBegin(savedRecord);if(omitNativeInactiveEvent(savedWhen))throw Error('same input new lease authorized');__arkdpsReplayEnd();
`;
run('native_pc_captured_publication_fixture.js',warm+'\nvm.runInContext('+JSON.stringify(warmBody)+',context);\nassert.equal(live,0);console.log("PASS_WARM_INACTIVE_PERMISSION",JSON.stringify(context.warmInactiveCases));');

const cold=fs.readFileSync(path.join(__dirname,'native_pc_cold_source_replay_fixture.js'),'utf8');
const cut=cold.indexOf('const record=capture(),binding=reduce(record);');assertCut(cut);
function assertCut(x){if(x<0)throw Error('cold fixture boundary changed');}
const coldBody=String.raw`
const inactiveCases=[];let savedRecord,savedWhen;
for(const test of [{name:'none',state:0,allow:true},{name:'initializing',state:1,allow:true},
 {name:'combat_zero',state:2},{name:'finished',state:3},{name:'unknown_state',state:4},
 {name:'changed_state',state:1,end:2},{name:'missing_root',state:1,missing:true},
 {name:'changed_root',state:1,changed:true},{name:'clock_crossed',state:1,clock:true},
 {name:'unknown_mode',state:1,mode:999}]){
 f.write(f.controller.add(0x228),test.state);f.clock(0,0n);const r=capture();
 if(test.end!==undefined){const s=r.segments.find(s=>s.role==='cold.root_close'&&s.address===f.controller.add(0x228).toString());if(!s)throw Error('close state absent');new DataView(s.bytes).setInt32(0,test.end,true);}
 if(test.missing)r.segments=r.segments.filter(s=>s.role!=='cold.root_close');
 if(test.changed){const s=r.segments.find(s=>s.role==='cold.root_close'&&s.address===f.controller.add(0xe0).toString());if(!s)throw Error('close root absent');s.bytes=new ArrayBuffer(8);
  // Actual native capture marks both sides of this whole-tree guard failed.
  // Partial activity reads cannot borrow links from a failed captured field.
  for(const field of r.fields)if(field.role==='cold.root_open'||field.role==='cold.root_close')field.status='changed_guard';
 }
 if(test.clock){const s=r.segments.find(s=>s.role==='clock_close');new DataView(s.bytes).setBigInt64(4,1n,true);}
 if(test.mode!==undefined)r.facts.mode_epoch=test.mode;
 c.inactiveRecord=r;replaying=true;
 try{vm.runInContext('__arkdpsReplayBegin(inactiveRecord);globalThis.inactiveWhen={frame:0,game_time:0};try{globalThis.inactiveBinding=prepareCapturedColdBinding(inactiveRecord);capturedNativeScopePoint(inactiveWhen);globalThis.permission=probeAdapter.omitInactiveEvent(inactiveWhen);globalThis.spoofPermission=probeAdapter.omitInactiveEvent({...inactiveWhen,status:"inactive"});globalThis.copiedPointPermission=rememberNativeInactiveSample({...inactiveWhen},inactiveRecord,{...nativeInactiveRecords.get(inactiveRecord)});}finally{globalThis.inactiveSummary=__arkdpsReplayEnd();}',c);}
 finally{replaying=false;}
 assert.equal(c.permission,!!test.allow,test.name);assert.equal(c.spoofPermission,false,test.name);assert.equal(c.copiedPointPermission,false,test.name);
 if(test.allow){savedRecord=r;savedWhen=c.inactiveWhen;}
 if(test.name==='combat_zero')assert(c.inactiveBinding,'state2 zero must still run actual cold binding');
 inactiveCases.push({case:test.name,allowed:c.permission,complete:c.inactiveSummary.complete});
}
c.inactiveRecord=savedRecord;c.previousInactiveWhen=savedWhen;replaying=true;
try{vm.runInContext('__arkdpsReplayBegin(inactiveRecord);try{globalThis.staleInactivePermission=probeAdapter.omitInactiveEvent(previousInactiveWhen);prepareCapturedColdBinding(inactiveRecord);capturedNativeScopePoint(previousInactiveWhen);globalThis.reusedInactivePermission=probeAdapter.omitInactiveEvent(previousInactiveWhen);}finally{__arkdpsReplayEnd();}',c);}finally{replaying=false;}
assert.equal(c.staleInactivePermission,false);assert.equal(c.reusedInactivePermission,false,'new lease cannot reuse old cold permission');
assert.equal(late,0);for(const name of methods)P.prototype[name]=original[name];
console.log('PASS_COLD_INACTIVE_PERMISSION',JSON.stringify(inactiveCases));
`;
run('native_pc_cold_source_replay_fixture.js',cold.slice(0,cut)+coldBody);
