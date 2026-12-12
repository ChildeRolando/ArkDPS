'use strict';
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('event_probe_native_pc.js','utf8');
const modeSource=source.slice(source.indexOf('const nativeCaptureColdBindings='),source.indexOf('const probeAdapter='))+source.slice(source.indexOf('function nativeCapturePlan('));
const context=vm.createContext({});vm.runInContext(modeSource,context);
const auto=fs.readFileSync('event_probe_autochess.js','utf8');
vm.runInContext(auto.slice(auto.indexOf('function autoCollectionMode('),auto.indexOf('function autoEventOwner(')),context);
vm.runInContext(`
nativeCaptureModeEpoch=0;nativeAutoDesiredMode='all';nativeCaptureModeHistory=new Map([[0,'all']]);nativeAutoEffective={scope_key:'old',mode:'all'};
nativeCaptureMetadata={};nativeCapturePublications=new Map();active=0;activeHooks=new Map();
__arkdpsReplayActive=()=>false;setAutoChessMode=enabled=>nativeAutoDesiredMode=enabled?'all':'local';
function rejected(body){try{body();return false;}catch(e){return true;}}
globalThis.installed=installCaptureMode(false,{version:1,mode_epoch:1});
globalThis.oldEffective=nativeAutoEffective.mode;
globalThis.duplicateEpochRejected=rejected(()=>installCaptureMode(true,{version:1,mode_epoch:1}));
globalThis.skippedEpochRejected=rejected(()=>installCaptureMode(true,{version:1,mode_epoch:3}));
arkdpsNativeAsyncCapture=true;nativeCapturePlan=()=>({});__arkdpsReplayActive=()=>true;__arkdpsReplayRecord=()=>({facts:{mode_epoch:0}});__arkdpsReplayGap=reason=>{globalThis.gap=reason;throw Error(reason);};__arkdpsReplayPoint=(_role,body)=>body();
const callback={arkdpsName:'Entity.ApplyModifier',onEnter(){globalThis.ran=true;globalThis.usedDesired=nativeAutoDesiredMode;}};prepareNativeCaptureHook({toString:()=> '0x1'},callback);
callback.onEnter();globalThis.oldDesired=usedDesired;globalThis.restoredDesired=nativeAutoDesiredMode;
__arkdpsReplayRecord=()=>({facts:{mode_epoch:1}});callback.onEnter();globalThis.newDesired=usedDesired;
probeAdapter={supportsAutoChessAllDefense:true,captureCollectionMode:capturedCollectionMode};
__arkdpsReplayRecord=()=>({facts:{mode_epoch:0,scope_mode_epoch:1}});
nativeAutoEffective={scope_key:'old',mode:'all'};
globalThis.sameScope=withCapturedMode(__arkdpsReplayRecord(),()=>autoCollectionMode('old',4));
globalThis.newScope=withCapturedMode(__arkdpsReplayRecord(),()=>autoCollectionMode('new',4));
globalThis.assistScope=withCapturedMode(__arkdpsReplayRecord(),()=>autoCollectionMode('assist',5));
// Reading a captured preference supplies a value; it must not temporarily
// mutate the surrounding callback's independently selected record mode.
withCapturedMode(__arkdpsReplayRecord(),()=>{
 globalThis.scopeArgument=capturedCollectionMode(desired=>{globalThis.scopeReadAmbient=nativeAutoDesiredMode;return desired;});
 globalThis.scopeReadThrew=rejected(()=>capturedCollectionMode(()=>{throw Error('read failed');}));
 globalThis.scopeAfterThrow=nativeAutoDesiredMode;
});
__arkdpsReplayRecord=()=>({facts:{mode_epoch:0,scope_mode_epoch:99}});
globalThis.latchedUnknownScopeRejected=rejected(()=>autoCollectionMode('assist',5));
__arkdpsReplayRecord=()=>({facts:{mode_epoch:99}});globalThis.unknownEpochRejected=rejected(()=>callback.onEnter());
__arkdpsReplayActive=()=>false;arkdpsNativeAsyncCapture=false;
for(let i=2;i<256;i++)installCaptureMode(true,{version:1,mode_epoch:i});globalThis.historyBoundRejected=rejected(()=>installCaptureMode(false,{version:1,mode_epoch:256}));
`,context);
assert.equal(context.installed.mode_epoch,1);assert.equal(context.installed.desired_mode,'local');assert.equal(context.oldEffective,'all');
for(const key of ['duplicateEpochRejected','skippedEpochRejected','unknownEpochRejected','latchedUnknownScopeRejected','scopeReadThrew','historyBoundRejected'])assert.equal(context[key],true,key);
assert.equal(context.scopeArgument,'local');assert.equal(context.scopeReadAmbient,'all');assert.equal(context.scopeAfterThrow,'all');
assert.equal(context.sameScope,'all');assert.equal(context.newScope,'local');assert.equal(context.assistScope,'all');assert.equal(context.ran,true);assert.equal(context.oldDesired,'all');assert.equal(context.newDesired,'local');assert.equal(context.restoredDesired,'local');assert.equal(context.gap,'captured mode epoch unavailable');

const transaction=vm.createContext({assert});vm.runInContext(modeSource,transaction);
vm.runInContext(`
nativeCaptureModeEpoch=3;nativeAutoDesiredMode='all';nativeCaptureModeHistory=new Map([[3,'all']]);
nativeAutoEffective={scope_key:'old',mode:'all'};nativeAutoCache=null;nativeAutoStage=null;nativeAutoBodyCache=null;
nativeCaptureMetadata={string_class:'0x1'};globalThis.clock=0;arkdpsNativeAsyncCapture=true;
__arkdpsReplayActive=()=>false;
const oldScope={revision:5,mode_epoch:3},oldPublication={mode_epoch:3,binding:{native_identity:{controller:'0x2',native:'0x3',logger:'0x4',stats:'0x5',level:'0x6'}}};
nativeCaptureScopes.set(5,oldScope);nativeCaptureScopeRevision=5;
nativeCapturePublications.set(8,oldPublication);nativeCapturePublicationRevision=8;
const scopes=nativeCaptureScopes,publications=nativeCapturePublications,history=nativeCaptureModeHistory;
function retained(){
 assert.equal(nativeCaptureScopes,scopes);assert.equal(nativeCapturePublications,publications);assert.equal(nativeCaptureModeHistory,history);
 assert.equal(nativeCaptureScopes.size,1);assert.equal(nativeCapturePublications.size,1);assert.equal(history.size,1);
 assert.equal(nativeCaptureScopeRevision,5);assert.equal(nativeCapturePublicationRevision,8);
 assert.equal(nativeCaptureModeEpoch,3);assert.equal(nativeAutoDesiredMode,'all');
}
const target={version:1,mode_epoch:4},snapshot=snapshotPublicationGuards;
let fault='draft',calls=[];
snapshotPublicationGuards=guards=>{if(fault==='draft')throw Error(fault);return snapshot(guards);};
__publishCaptureScope=graph=>{
 retained();calls.push([graph.mode_epoch,graph.revision]);
 if(fault==='scope')throw Error(fault);
};
__publishCapturePublication=graph=>{
 retained();calls.push([graph.mode_epoch,graph.revision]);
 if(fault==='publication')throw Error(fault);
};
globalThis.attempts=[];
for(const stage of ['draft','scope','publication']){
 fault=stage;calls=[];assert.throws(()=>installCaptureMode(false,target),new RegExp(stage));retained();
 attempts.push(calls);
}
fault='';calls=[];globalThis.retry=installCaptureMode(false,target);attempts.push(calls);
assert.equal(nativeCaptureScopes.get(5),oldScope);assert.equal(nativeCapturePublications.get(8),oldPublication);
assert.equal(nativeCaptureScopes.get(6).mode_epoch,4);assert.equal(nativeCapturePublications.get(9).mode_epoch,4);
assert.equal(nativeCaptureModeHistory.get(3),'all');assert.equal(nativeCaptureModeHistory.get(4),'local');
__arkdpsReplayActive=()=>true;
assert.equal(withCapturedMode({facts:{mode_epoch:3}},()=>nativeAutoDesiredMode),'all');
assert.equal(nativeAutoDesiredMode,'local');
`,transaction);
assert.deepEqual(JSON.parse(JSON.stringify(transaction.attempts)),[[],[[4,6]],[[4,6],[4,9]],[[4,6],[4,9]]]);
assert.deepEqual(JSON.parse(JSON.stringify(transaction.retry)),{version:1,mode_epoch:4,desired_mode:'local',desired_mode_bit:0,effective_mode:'all'});
console.log('PASS_CAPTURE_MODE_HISTORY entry-pinned old/new epoch, bounded history, transactional failure/retry; no live access');
