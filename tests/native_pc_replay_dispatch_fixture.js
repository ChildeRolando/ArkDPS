'use strict';
// Fixed-boundary fake native provider. This tests fused dispatch ordering and
// cleanup, not native throughput or a substitute business reducer.
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict'),{isProxy}=require('util').types;
const c=vm.createContext({isProxy});
vm.runInContext(`
 let status=0,poison=false,lease=true,live=0,endCalls=0,prefixCalls=0,structuralMarks=0;
function __read(){live++;throw Error('LIVE');}function __pid(){return 1;}function __nativeActive(){return 0;}
function __nativeOwnedLease(ticket){return lease&&ticket==='17';}
function __nativeOwnedStatus(){return status;}
function __nativeOwnedPoint(role,cp){return cp===0?((1<<24)|7):(9<<16);}
function __nativeOwnedRead(role,cp,id,address,size){if(cp!==0||role!=='body'||address!==4096n){status=9;poison=true;return;}status=0;const b=new ArrayBuffer(size);if(size)new Uint8Array(b)[0]=251;return b;}
function __nativeOwnedScalar(role,cp,id,address,kind){if(cp!==0||role!=='body'||address!==4096n||kind!==0){status=9;poison=true;return;}status=0;return 251;}
function __nativeReplayHealthy(){return !poison;}
 function __nativeMarkReplayStructural(){structuralMarks++;}
function header(edge=0,closed=0){const b=new ArrayBuffer(176),v=new DataView(b);v.setBigUint64(0,17n,true);v.setBigUint64(8,9007199254740993n,true);v.setBigUint64(7*8,2n,true);v.setBigUint64(8*8,3n,true);v.setBigUint64(17*8,31n,true);v.setBigUint64(18*8,BigInt(edge),true);v.setBigUint64(19*8,BigInt(closed),true);return b;}
function argumentsBytes(count){const b=new ArrayBuffer(count*8),v=new DataView(b);for(let i=0;i<count;i++)v.setBigUint64(i*8,i===0?0xffffffffffffffffn:BigInt(i),true);return b;}
function rejects(fn){try{fn();return false;}catch(error){return true;}}
`,c);
vm.runInContext(fs.readFileSync('native_pc/native_event_runtime/bridge.js','utf8'),c);
vm.runInContext(`
const originalEnd=__arkdpsReplayEnd;__arkdpsReplayEnd=function(compact){endCalls++;return originalEnd(compact);};
const ignoredReceiver={calls:99},input=argumentsBytes(3),prefix=record=>{prefixCalls++;if(!__arkdpsReplayActive()||record!==__arkdpsReplayRecord())throw Error('prefix moved after End');return Object.freeze({value:__arkdpsReplayPoint('body',()=>ptr(4096).readU8())});};
globalThis.entry=__arkdpsReplayDispatch(header(),function(args){globalThis.receiverKeys=Object.keys(this);globalThis.receiverPlain=Object.getPrototypeOf(this)===Object.prototype;globalThis.receiverDescriptors=Object.fromEntries(['threadId','returnAddress','nativeCaptureInvocation','nativeCaptureModeEpoch'].map(key=>{const d=Object.getOwnPropertyDescriptor(this,key);return [key,{writable:d.writable,enumerable:d.enumerable,configurable:d.configurable}];}));this.calls=1;this.args=args;this.value=__arkdpsReplayPoint('body',()=>ptr(4096).readU8());},ignoredReceiver,input,7,prefix,0xfedcba9876543210n);
const receiver=entry[3];globalThis.receiverInitial={sameInput:receiver===ignoredReceiver,thread:receiver.threadId,address:receiver.returnAddress.toString(),invocation:receiver.nativeCaptureInvocation,mode:receiver.nativeCaptureModeEpoch};receiver.threadId=32;
globalThis.entryFacts={calls:receiver.calls,value:receiver.value,args:receiver.args.map(p=>p.toString()),proxy:isProxy(receiver.args),active:__arkdpsReplayActive(),endCalls,prefixCalls};
const result=0xfedcba9876543210n;
globalThis.leave=__arkdpsReplayDispatch(header(1,1),function(value){this.result=value.toString();},receiver,result,0,prefix);
globalThis.leaveFacts={sameReceiver:leave[3]===receiver,thread:receiver.threadId,result:receiver.result,active:__arkdpsReplayActive(),endCalls,prefixCalls};
globalThis.retained={invocation:entry[0].invocation_id,epoch:entry[0].facts.mode_epoch,scopeEpoch:entry[0].facts.scope_mode_epoch,args:receiver.args.map(p=>p.toString())};
globalThis.failures=[];
function failure(name,operation){const before=endCalls,thrown=rejects(operation);failures.push({name,thrown,ends:endCalls-before,active:__arkdpsReplayActive()});status=0;poison=false;}
 let coerced=0;
 const unusualError={get toString(){coerced++;throw Error('unexpected error formatting');}};
 const beforeCallback=endCalls,beforeCallbackPrefix=prefixCalls;
 globalThis.failedCallback=__arkdpsReplayDispatch(header(1,1),()=>{throw unusualError;},{},0n,0,prefix);
 globalThis.callbackFacts={sameError:failedCallback[6]===unusualError,ends:endCalls-beforeCallback,
  active:__arkdpsReplayActive(),prefixCalls:prefixCalls-beforeCallbackPrefix,coerced};
 globalThis.undefinedCallback=__arkdpsReplayDispatch(header(1,1),()=>{throw undefined;},{},0n,0,prefix);
failure('prefix',()=>__arkdpsReplayDispatch(header(1,1),()=>{},{},0n,0,()=>{throw Error('prefix failed');}));
failure('arguments',()=>__arkdpsReplayDispatch(header(),()=>{},{},argumentsBytes(1),2,prefix,0n));
 globalThis.maskedRead=__arkdpsReplayDispatch(header(),args=>args[1],{},argumentsBytes(3),1,prefix,0n);
 const beforeAllocationMark=structuralMarks,ErrorConstructor=Error;
 Error=function(){throw undefined;};
 try{
  globalThis.markerAfterAllocationFailure=__arkdpsReplayDispatch(header(1,1),()=>{
   try{__arkdpsReplayGap('captured argument unavailable');}catch(ignored){}
  },{},0n,0,prefix);
 }finally{Error=ErrorConstructor;}
 globalThis.nativeAllocationMarks=structuralMarks-beforeAllocationMark;
 const beforeGraphFailure=structuralMarks;
 failure('graph-publication',()=>__arkdpsReplayDispatch(header(1,1),()=>{
  __arkdpsReplayDisallowQueueRecovery();throw Error('graph publication failed');
 },{},0n,0,prefix));
 globalThis.graphFailureMarks=structuralMarks-beforeGraphFailure;
 const countedEnd=__arkdpsReplayEnd;
 __arkdpsReplayEnd=compact=>{countedEnd(compact);throw Error('replay cleanup failed');};
 failure('cleanup',()=>__arkdpsReplayDispatch(header(1,1),()=>{throw Error('callback failed');},{},0n,0,prefix));
 __arkdpsReplayEnd=countedEnd;
const healthy=__nativeReplayHealthy;__nativeReplayHealthy=undefined;
failure('health-missing',()=>__arkdpsReplayDispatch(header(),()=>{throw Error('callback must not run');},{},argumentsBytes(1),1,prefix,0n));__nativeReplayHealthy=healthy;
__nativeReplayHealthy=()=>1;failure('health-type',()=>__arkdpsReplayDispatch(header(),()=>{},{},argumentsBytes(1),1,prefix,0n));__nativeReplayHealthy=healthy;
lease=false;failure('lease',()=>__arkdpsReplayDispatch(header(),()=>{},{},argumentsBytes(1),1,prefix,0n));lease=true;
const beforePoisonPrefix=prefixCalls;
globalThis.poisoned=__arkdpsReplayDispatch(header(1,1),()=>{__nativeOwnedRead('body',99,-1,4096n,1);__nativeOwnedScalar('body',0,-1,4096n,0);},{},0n,0,prefix);
globalThis.poisonFacts={prefixCalls:prefixCalls-beforePoisonPrefix,lastStatus:status,active:__arkdpsReplayActive()};poison=false;status=0;
 globalThis.poisonedThrow=__arkdpsReplayDispatch(header(1,1),()=>{
  __nativeOwnedRead('body',99,-1,4096n,1);throw Error('callback with native poison');
 },{},0n,0,prefix);poison=false;status=0;
const beforeGapPrefix=prefixCalls;
globalThis.caughtGap=__arkdpsReplayDispatch(header(1,1),()=>{try{__arkdpsReplayGap('caught own structure');}catch(ignored){}},{},0n,0,prefix);
globalThis.gapPrefixCalls=prefixCalls-beforeGapPrefix;
const laterHeader=header();new DataView(laterHeader).setBigUint64(8,42n,true);new DataView(laterHeader).setBigUint64(7*8,77n,true);
globalThis.noCallback=__arkdpsReplayDispatch(laterHeader,undefined,undefined,undefined,0,undefined,0x1234n);
globalThis.retainedReceiver={thread:receiver.threadId,address:receiver.returnAddress.toString(),invocation:receiver.nativeCaptureInvocation,mode:receiver.nativeCaptureModeEpoch};
failure('return-address',()=>__arkdpsReplayDispatch(header(),()=>{},{},argumentsBytes(1),1,prefix,0));
globalThis.small=[];for(let count=0;count<=3;count++){
 const args=__arkdpsArguments(argumentsBytes(count),(1<<count)-1),descriptor=count?Object.getOwnPropertyDescriptor(args,'0'):null;
 small.push({count,array:Array.isArray(args),proxy:isProxy(args),keys:Object.keys(args),descriptor:descriptor&&{writable:descriptor.writable,enumerable:descriptor.enumerable,configurable:descriptor.configurable},stable:!count||args[0]===args[0]});
}
globalThis.large=[isProxy(__arkdpsArguments(argumentsBytes(12),4095)),isProxy(__arkdpsArguments(argumentsBytes(16),65535)),isProxy(__arkdpsArguments(argumentsBytes(3),1))];
globalThis.liveCount=live;
`,c);
assert.equal(c.entry[2],true);assert.equal(c.entry[1],undefined);assert.equal(c.entryFacts.calls,1);assert.equal(c.entryFacts.value,251);assert.equal(c.entryFacts.proxy,false);assert.equal(c.entryFacts.active,false);assert.equal(c.entryFacts.endCalls,1);assert.equal(c.entryFacts.prefixCalls,0);
assert.deepEqual(Array.from(c.entryFacts.args),['0xffffffffffffffff','0x1','0x2']);
assert.equal(c.leave[2],true);assert.equal(c.leave[1].value,251);assert.equal(c.leaveFacts.result,'0xfedcba9876543210');assert.equal(c.leaveFacts.active,false);assert.equal(c.leaveFacts.endCalls,2);assert.equal(c.leaveFacts.prefixCalls,1);
assert.equal(c.retained.invocation,'9007199254740993');assert.equal(c.retained.epoch,2);assert.equal(c.retained.scopeEpoch,3);
for(const item of c.failures){assert(item.thrown,item.name);assert.equal(item.active,false,item.name);assert.equal(item.ends,item.name==='lease'?0:1,item.name);}
 assert.equal(c.failedCallback[2],false);assert.equal(c.failedCallback[4],null);assert.equal(c.failedCallback[5],1);
 assert.deepEqual(JSON.parse(JSON.stringify(c.callbackFacts)),{sameError:true,ends:1,active:false,prefixCalls:0,coerced:0});
 assert.equal(c.undefinedCallback[5],1);assert.equal(c.undefinedCallback[6],undefined);
 assert.equal(c.maskedRead[2],false);assert.equal(c.maskedRead[5],undefined);assert.equal(c.maskedRead[7],true);assert.deepEqual(Array.from(c.maskedRead[4].codes),[18]);
 assert.equal(c.markerAfterAllocationFailure[1],undefined);assert.equal(c.markerAfterAllocationFailure[2],false);
 assert.equal(c.markerAfterAllocationFailure[5],undefined);assert.equal(c.markerAfterAllocationFailure[7],true);assert.equal(c.nativeAllocationMarks,1);
 assert.equal(c.graphFailureMarks,1);
assert.equal(c.poisoned[2],false);assert.equal(c.poisoned[1],undefined);assert.equal(c.poisonFacts.prefixCalls,0);assert.equal(c.poisonFacts.lastStatus,0);assert.equal(c.poisonFacts.active,false);
 assert.equal(c.poisonedThrow[2],false);assert.equal(c.poisonedThrow[5],undefined);
assert.equal(c.caughtGap[2],false);assert.equal(c.gapPrefixCalls,0);
for(const item of c.small){assert(item.array);assert.equal(item.proxy,false);assert.equal(item.keys.length,item.count);assert(item.stable);if(item.descriptor)assert.deepEqual(JSON.parse(JSON.stringify(item.descriptor)),{writable:true,enumerable:true,configurable:true});}
assert.deepEqual(Array.from(c.large),[true,true,true]);assert.equal(c.liveCount,0);
console.log('PASS_FUSED_REPLAY_DISPATCH fake provider only; single-edge lifecycle/healthy-prefix/End-finally/poison/small-dense/masked-lazy/no live');

assert.equal(c.receiverInitial.sameInput,false);assert.equal(c.receiverInitial.thread,31);assert.equal(c.receiverInitial.address,'0xfedcba9876543210');assert.equal(c.receiverInitial.invocation,'9007199254740993');assert.equal(c.receiverInitial.mode,2);for(const d of Object.values(c.receiverDescriptors))assert.deepEqual(JSON.parse(JSON.stringify(d)),{writable:true,enumerable:true,configurable:true});assert.equal(c.leaveFacts.sameReceiver,true);assert.equal(c.leaveFacts.thread,32);assert.equal(c.noCallback[2],true);assert(c.noCallback[3]);assert.equal(c.noCallback[3].nativeCaptureInvocation,'42');assert.equal(c.noCallback[3].nativeCaptureModeEpoch,77);assert.equal(c.noCallback[3].returnAddress.toString(),'0x1234');assert.equal(c.retainedReceiver.invocation,'9007199254740993');assert.equal(c.retainedReceiver.mode,2);assert.equal(c.retainedReceiver.address,'0xfedcba9876543210');assert.equal(c.retainedReceiver.thread,32);

assert.deepEqual(Array.from(c.receiverKeys),['threadId','returnAddress','nativeCaptureInvocation','nativeCaptureModeEpoch']);assert(c.receiverPlain);

// Failure-only safe numeric labels, no address or arbitrary game strings.
vm.runInContext(`globalThis.metadataGap=__arkdpsReplayDispatch(header(1,1),()=>{
 try{__arkdpsReplayGap('unverified cold metadata 0xDEADBEEF:8');}catch(ignored){}
},{},0n,0,prefix);`,c,{filename:'event-probe.js'});
assert.equal(c.entry.length,4);assert.equal(c.leave.length,4);
 assert.equal(c.metadataGap.length,8);assert.equal(c.metadataGap[2],false);assert.equal(c.metadataGap[7],true);
assert.equal(c.metadataGap[4].metadata_read_size,8);
assert.deepEqual(Array.from(c.metadataGap[4].codes),[1]);
assert(c.metadataGap[4].frames.some(f=>f[0]===1&&f[1]>0));
assert(!JSON.stringify(c.metadataGap[4]).includes('DEADBEEF'));
assert.equal(c.caughtGap[4].count,1);

vm.runInContext(`globalThis.pointGap=__arkdpsReplayDispatch(header(1,1),()=>{
 try{__arkdpsReplayGap('missing or ambiguous witness cold.root_close',{role:'cold.root_close',checkpoint:7,field_id:-1});}catch(ignored){}
},{},0n,0,prefix);`,c);
assert.equal(c.pointGap[4].role,'cold.root_close');assert.equal(c.pointGap[4].checkpoint,7);assert.equal(c.pointGap[4].field_id,-1);

vm.runInContext(`globalThis.autoPointGap=__arkdpsReplayDispatch(header(1,1),()=>{
 __arkdpsReplayPoint('cold.body',()=>{try{__arkdpsReplayGap('unverified cold metadata 0x123:8');}catch(ignored){}});
},{},0n,0,prefix);`,c);
assert.equal(c.autoPointGap[4].field_id,-1);assert.equal(c.autoPointGap[4].role,'cold.body');
for(const reason of ['captured class ancestry cycle','captured class ancestry budget','unverified cold class hierarchy 0x123']){
 c.hierarchyReason=reason;
 vm.runInContext(`globalThis.hierarchyGap=__arkdpsReplayDispatch(header(1,1),()=>{
  try{__arkdpsReplayGap(hierarchyReason);}catch(ignored){}
 },{},0n,0,prefix);`,c);
 assert.equal(c.hierarchyGap[2],false);
 assert.deepEqual(Array.from(c.hierarchyGap[4].codes),[16]);
 assert(!JSON.stringify(c.hierarchyGap[4]).includes('0x123'));
}

vm.runInContext(`
status=0;__arkdpsReplayBegin({version:1,native_view:true,ticket:'17',edge:'entry',checkpoint:0});
__arkdpsReplayRole('body',0,7);
try{__arkdpsReplayCheckpoint('body',9,()=>{throw Error('owned scope exit');});}catch(ignored){}
globalThis.restoredPoint=[__arkdpsReplay.role,__arkdpsReplay.checkpoint,__arkdpsReplay.fieldId];
globalThis.restoredPointEnd=__arkdpsReplayEnd();
`,c);
assert.deepEqual(Array.from(c.restoredPoint),['body',0,7]);assert.equal(c.restoredPointEnd.complete,true);

const sealed=vm.createContext({});
vm.runInContext(`
let vmFailure=false,callFailure=false,nativeHealthy=true,lease=true,unknown=false,rejectCertificate=false,dirty=false;
let unavailable=false,readStatus=0,expectedReadError,samplingOwner;
let certificateCount=0,prefixCount=0;
const firstError={},markers=[];
let pendingGraph=null,publicationFailure=null,scopeFailure=null,candidateRejected=false,wrongConfirmation=false;
function __pid(){return 1;}
function __nativeReplayHealthy(){return nativeHealthy;}
function __nativeReplayVmFailure(){return vmFailure&&lease&&!dirty;}
function __nativeReplayVmCallFailure(){return callFailure;}
function __nativeSamplingCheckpoint(record){return record===samplingOwner;}
function __nativeMarkReplayStructural(...detail){markers.push(detail);}
function __nativeReplayDisallowQueueRecovery(){dirty=true;}
function __nativeCertifyReplayFailure(error){certificateCount++;return (error===firstError||error===undefined||error===expectedReadError)&&!rejectCertificate;}
function __nativeGraphCandidateRejected(){
 if(!candidateRejected||!dirty||pendingGraph!==null)return false;
 candidateRejected=false;dirty=false;return true;
}
function __nativeConfirmGraphCommit(kind,epoch,revision){
 if(wrongConfirmation||!dirty||pendingGraph?.kind!==kind||pendingGraph.graph.mode_epoch!==epoch||pendingGraph.graph.revision!==revision)return false;
 pendingGraph=null;dirty=false;return true;
}
const native=Object.assign(Object.create(null),{version:1,__nativeOwnedNumericAddress:true,
 __nativeOwnedLease(ticket){return lease&&ticket==='17';},__nativeOwnedStatus(){return readStatus;},
 __nativeOwnedPoint(){return (1<<24)|3;},__nativeOwnedScalar(){return 3;},
 __nativeOwnedRead(){if(unavailable){readStatus=8;return undefined;}if(unknown)throw firstError;vmFailure=true;callFailure=true;throw firstError;}});
Object.defineProperty(globalThis,'__nativeOwnedProvider',{value:Object.freeze(native)});
`,sealed);
vm.runInContext(fs.readFileSync('native_pc/native_event_runtime/bridge.js','utf8'),sealed);
vm.runInContext(`
const headerBytes=new ArrayBuffer(176),headerView=new DataView(headerBytes);
headerView.setBigUint64(0,17n,true);headerView.setBigUint64(144,1n,true);headerView.setBigUint64(152,1n,true);
const replay=(after,raw=false)=>{
 vmFailure=false;callFailure=false;
 return __arkdpsReplayDispatch(headerBytes,()=>{
  try{if(raw)native.__nativeOwnedRead();else ptr(4096).readByteArray(1);}catch(ignored){}
  callFailure=false;after?.();
 },{},0n,0,()=>{prefixCount++;});
};
const recovered=replay();
const typed=[recovered[2],recovered[5],recovered[6]===firstError,recovered[7],__arkdpsReplayActive()];
const rawRecovered=replay(undefined,true);
vmFailure=false;callFailure=false;
const rawUncaught=__arkdpsReplayDispatch(headerBytes,()=>native.__nativeOwnedRead(),{},0n,0,()=>{prefixCount++;});
const staleProof=replay(()=>{
 unknown=true;
 try{ptr(4096).readByteArray(1);}catch(ignored){}finally{unknown=false;}
});
unknown=true;const structural=replay();unknown=false;
const missingLease=replay(()=>{lease=false;});lease=true;
function throws(run){try{run();return false;}catch(ignored){return true;}}
const graphRejected=throws(()=>replay(__arkdpsReplayDisallowQueueRecovery));
rejectCertificate=true;const certificateRejected=throws(()=>replay());
globalThis.facts={typed,raw:[rawRecovered[2],rawRecovered[5],rawRecovered[6]],rawUncaught:rawUncaught[6]===firstError,
 staleProof:[staleProof[2],staleProof[5],staleProof[7]],structural:[structural[2],structural[5],structural[7]],
 missingLease:[missingLease[2],missingLease[5],missingLease[7]],graphRejected,certificateRejected,
 certificateCount,prefixCount,markers,dirty};
`,sealed);
assert.deepEqual(JSON.parse(JSON.stringify(sealed.facts)),{
 typed:[false,1,true,null,false],raw:[false,1,null],rawUncaught:true,staleProof:[false,null,true],
 structural:[false,null,true],missingLease:[false,null,true],graphRejected:true,certificateRejected:true,
 certificateCount:4,prefixCount:0,dirty:true,markers:[[3,1,0,0],[3,1,0,0],[3,2,0,0],[2,0,0,0],[3,5,0,0]]
});

const runtime=fs.readFileSync('event_probe_runtime.js','utf8');
const recordFailureHandler=runtime.slice(runtime.indexOf('function enqueueEvent('),runtime.indexOf('function omitNonCombatEvent('));
vm.runInContext('let fatal=null,stopped=false,queueRecoveryPending=false,sequence=12;globalThis.arkdpsNativeAsyncCapture=true;'+recordFailureHandler,sealed);
vm.runInContext(`
rejectCertificate=false;vmFailure=false;callFailure=false;unavailable=true;
function essentialRead(){
 try{ptr(4096).readByteArray(1);}catch(error){
  expectedReadError=error;
  try{reportEventRecordFailure(error);}catch(original){return original===error;}
 }
 return false;
}
const held=__arkdpsReplayDispatch(headerBytes,essentialRead,{},0n,0,()=>{prefixCount++;});
globalThis.essential=[held[2],held[5],held[6]===expectedReadError,fatal,prefixCount];
const optional=__arkdpsReplayDispatch(headerBytes,()=>{
 try{ptr(4096).readByteArray(1);}catch(ignored){}
},{},0n,0,()=>{prefixCount++;});
globalThis.optional=[optional[2],optional[5],fatal,prefixCount];
globalThis.arkdpsNativeAsyncCapture=false;
const legacy=__arkdpsReplayDispatch(headerBytes,essentialRead,{},0n,0,()=>{prefixCount++;});
globalThis.legacy=[legacy[2],legacy[5],fatal,prefixCount];
globalThis.arkdpsNativeAsyncCapture=true;
unavailable=false;readStatus=0;fatal=null;
const invariant=__arkdpsReplayDispatch(headerBytes,()=>{
 reportEventRecordFailure(Error('event store sequence gap'),true);
},{},0n,0,()=>{prefixCount++;});
globalThis.invariant=[invariant[5],fatal];
fatal=null;
function invalidAmount(amount){
 let caught=null;
 const result=__arkdpsReplayDispatch(headerBytes,()=>{
  try{enqueueEvent('char_owned','damage',amount,{frame:10,game_time:1},null);}
  catch(error){caught=error;expectedReadError=error;}
 },{},0n,0,()=>{});
 return [result[2],result[5],result[6]===caught,caught?.message,sequence,fatal];
}
globalThis.invalid=[invalidAmount(-1),invalidAmount(NaN)];
globalThis.arkdpsNativeAsyncCapture=false;
globalThis.invalidLegacy=invalidAmount(-1);
samplingOwner={kind:'sampling_checkpoint',edge:'checkpoint',native_view:true,version:1,ticket:'17'};
nativeHealthy=false;
const marksBeforeSampling=markers.length;
const sampling=__arkdpsSamplingDispatch(samplingOwner,()=>{throw Error('unhealthy checkpoint projected');});
const rejectedSample=throws(()=>__arkdpsSamplingDispatch({...samplingOwner},()=>{}));
lease=false;
const rejectedLease=throws(()=>__arkdpsSamplingDispatch(samplingOwner,()=>{}));
globalThis.sampling=[sampling[0],sampling[1],markers.length-marksBeforeSampling,rejectedSample,rejectedLease];
globalThis.samplingFaults=markers.slice(marksBeforeSampling);
`,sealed);
for(const [key,expected] of Object.entries({
 essential:[false,1,true,null,0],optional:[true,null,null,1],legacy:[true,null,'Error: native owned unreadable 8',2],
 invariant:[null,'event store sequence gap'],sampling:[null,true,1,true,true],
 invalid:[[false,1,true,'invalid amount',12,null],[false,1,true,'invalid amount',12,null]],
 invalidLegacy:[true,null,false,'invalid amount',12,null]
}))assert.deepEqual(JSON.parse(JSON.stringify(sealed[key])),expected,key);
assert.deepEqual(JSON.parse(JSON.stringify(sealed.samplingFaults)),[[1,31,0,-1]]);

const abortOwner=vm.createContext({});
vm.runInContext(`
 let allowResourceAbort=false,expectedResourceTicket='17';
 function __pid(){return 1;}function __nativeActive(){return 0;}
 function __nativeReplayResourceAbortAllowed(ticket){return allowResourceAbort&&(ticket===null||ticket===expectedResourceTicket);}
 function __nativeOwnedLease(ticket){return ticket==='17';}
 function __nativeOwnedStatus(){return 0;}
 function __nativeOwnedRead(){}function __nativeOwnedScalar(){}function __nativeOwnedPoint(){}
`,abortOwner);
vm.runInContext(fs.readFileSync('native_pc/native_event_runtime/bridge.js','utf8'),abortOwner);
vm.runInContext(`
 const abortRecord={version:1,native_view:true,ticket:'17',edge:'entry',checkpoint:0};
 __arkdpsReplayBegin(abortRecord);const escaped=__arkdpsHpIoToken();
 const denied=__arkdpsAbortReplayResourceFailure();
 const preserved=__arkdpsReplayActive()&&escaped.hp_io_active;
 allowResourceAbort=true;
 expectedResourceTicket='18';
 const wrongTicketDenied=__arkdpsAbortReplayResourceFailure()===false&&__arkdpsReplayActive()&&escaped.hp_io_active;
 expectedResourceTicket='17';
 globalThis.__nativeReplayResourceAbortAllowed=()=>false;
 const retired=__arkdpsAbortReplayResourceFailure();
 const revoked=!__arkdpsReplayActive()&&escaped.hp_io_active===false;
 __arkdpsReplayBegin(abortRecord);
 try{__arkdpsReplayGap('native owned structural status');}catch(ignored){}
 const dirtyDenied=__arkdpsAbortReplayResourceFailure()===false&&__arkdpsReplayActive();
 __arkdpsReplayEnd(true);
 __arkdpsReplayBegin(abortRecord);const unsafe=__arkdpsHpIoToken();unsafe.queueRecoveryUnsafe=true;
 const unsafeDenied=__arkdpsAbortReplayResourceFailure()===false&&__arkdpsReplayActive()&&unsafe.hp_io_active;
 __arkdpsReplayEnd(true);
 globalThis.abortFacts=[denied,preserved,wrongTicketDenied,retired,revoked,dirtyDenied,unsafeDenied,__arkdpsAbortReplayResourceFailure()];
`,abortOwner);
assert.deepEqual(JSON.parse(JSON.stringify(abortOwner.abortFacts)),[false,true,true,true,true,true,true,true]);

const graphAdapter=fs.readFileSync('event_probe_native_pc.js','utf8');
const scopeCommit=graphAdapter.slice(graphAdapter.indexOf('function commitNativeCaptureScope('),graphAdapter.indexOf('function publishNativeCaptureScope('));
const publicationCommit=graphAdapter.slice(graphAdapter.indexOf('function commitNativeCapturePublication('),graphAdapter.indexOf('function publishNativeCapturePublication('));
vm.runInContext(scopeCommit+publicationCommit,sealed);
vm.runInContext(`
lease=true;nativeHealthy=true;readStatus=0;dirty=false;
headerView.setBigUint64(19*8,1n,true);
let nativeCaptureScopes=new Map(),nativeCapturePublications=new Map();
let nativeCaptureScopeRevision=0,nativeCapturePublicationRevision=0;
function publishGraph(kind,graph,failure){
 if(failure!==null){candidateRejected=failure==='clean';throw firstError;}
 pendingGraph={kind,graph};
}
globalThis.__publishCaptureScope=graph=>publishGraph(1,graph,scopeFailure);
globalThis.__publishCapturePublication=graph=>publishGraph(2,graph,publicationFailure);
function scope(revision){
 const graph={mode_epoch:2,revision},scopes=new Map(nativeCaptureScopes);scopes.set(revision,graph);
 commitNativeCaptureScope({graph,scopes});
}
function publication(revision){
 const graph={mode_epoch:2,revision},publications=new Map(nativeCapturePublications);publications.set(revision,graph);
 commitNativeCapturePublication({graph,publications});
}
const dispatch=(callback,prefix=()=>{})=>__arkdpsReplayDispatch(headerBytes,callback,{},0n,0,prefix);
const markedBeforeGraph=markers.length;
const cleanCommit=dispatch(()=>{scope(1);publication(1);throw firstError;});
globalThis.graphFollowedByOrdinaryFailure=[cleanCommit[5],cleanCommit[6]===firstError,dirty,markers.length-markedBeforeGraph];

const oldPublications=nativeCapturePublications;
publicationFailure='clean';
const cleanRejection=dispatch(()=>{},()=>{scope(2);publication(2);});
globalThis.graphCleanRejection=[cleanRejection[5],cleanRejection[6]===firstError,dirty,nativeCaptureScopeRevision,
 nativeCapturePublicationRevision,nativeCapturePublications===oldPublications,markers.length-markedBeforeGraph];
publicationFailure=null;
const cleanRetry=dispatch(()=>publication(2));
globalThis.graphCleanRetry=[cleanRetry[2],dirty,nativeCaptureScopeRevision,nativeCapturePublicationRevision];

scopeFailure='clean';
const oldScopes=nativeCaptureScopes;
samplingOwner={kind:'sampling_checkpoint',edge:'checkpoint',native_view:true,version:1,ticket:'17'};
const sampleRetry=__arkdpsSamplingDispatch(samplingOwner,()=>{
 try{scope(3);}catch(ignored){}return {partial:true};
});
globalThis.graphSampleRetry=[sampleRetry[0],sampleRetry[1],dirty,nativeCaptureScopes===oldScopes];

scopeFailure='unknown';
const unknownRejection=dispatch(()=>scope(3));
globalThis.graphUnknownRejection=[unknownRejection[5],unknownRejection[7],dirty,markers.at(-1)];
scopeFailure=null;dirty=false;wrongConfirmation=true;
const wrongCommit=dispatch(()=>publication(3));
globalThis.graphWrongConfirmation=[wrongCommit[5],wrongCommit[7],dirty,markers.at(-1)];
`,sealed);
for(const [key,expected] of Object.entries({
 graphFollowedByOrdinaryFailure:[1,true,false,0],
 graphCleanRejection:[1,true,false,2,1,true,0],graphCleanRetry:[true,false,2,2],
 graphSampleRetry:[null,true,false,true],graphUnknownRejection:[null,true,true,[2,1,0,0]],
 graphWrongConfirmation:[null,true,true,[2,2,0,0]]
}))assert.deepEqual(JSON.parse(JSON.stringify(sealed[key])),expected,key);

// The producer's real failure reporter must not turn a downstream error in an
// already-native-failed record into a permanent producer fatal. Native proof,
// the current lease and all structural guards remain independently required.
const producerRuntime=fs.readFileSync('event_probe_runtime.js','utf8');
const reporter=producerRuntime.slice(producerRuntime.indexOf('function reportEventRecordFailure('),
 producerRuntime.indexOf('function omitNonCombatEvent('));
vm.runInContext(`fatal=null;globalThis.arkdpsNativeAsyncCapture=true;`+reporter+`
scopeFailure=null;publicationFailure=null;dirty=false;lease=true;nativeHealthy=true;
unknown=false;unavailable=false;wrongConfirmation=false;vmFailure=false;callFailure=false;
const secondaryError=new TypeError('secondary after native conversion failure');
const afterNativeFailure=dispatch(()=>{
 try{ptr(4096n).readByteArray(8);}catch(ignored){}
 reportEventRecordFailure(secondaryError);
});
globalThis.secondaryNativeFailureFacts=[fatal,afterNativeFailure[5],afterNativeFailure[6]===firstError];
fatal=null;vmFailure=false;callFailure=false;
dispatch(()=>reportEventRecordFailure(secondaryError));
globalThis.unprovenSecondaryFatal=fatal!==null;
fatal=null;vmFailure=false;callFailure=false;
dispatch(()=>{
 try{ptr(4096n).readByteArray(8);}catch(ignored){}
 try{__arkdpsReplayGap('same record structure');}catch(ignored){}
 reportEventRecordFailure(secondaryError);
});
globalThis.structuralSecondaryFatal=fatal!==null;
fatal=null;vmFailure=false;callFailure=false;dirty=false;
try{dispatch(()=>{
 try{ptr(4096n).readByteArray(8);}catch(ignored){}
 __arkdpsReplayDisallowQueueRecovery();
 reportEventRecordFailure(secondaryError);
});}catch(ignored){}
globalThis.unsafeSecondaryFatal=fatal!==null;
fatal=null;vmFailure=false;callFailure=false;dirty=false;
dispatch(()=>{
 try{ptr(4096n).readByteArray(8);}catch(ignored){}
 lease=false;
 reportEventRecordFailure(secondaryError);
});
globalThis.revokedSecondaryFatal=fatal!==null;
lease=true;fatal=null;vmFailure=false;callFailure=false;
globalThis.retiredSecondaryRejected=__arkdpsClaimEventRecordFailure(secondaryError)===false;
dispatch(()=>reportEventRecordFailure(firstError));
globalThis.nextRecordSecondaryFatal=fatal!==null;
`,sealed);
assert.deepEqual(JSON.parse(JSON.stringify(sealed.secondaryNativeFailureFacts)),[null,1,true]);
for(const key of ['unprovenSecondaryFatal','structuralSecondaryFatal','unsafeSecondaryFatal',
 'revokedSecondaryFatal','retiredSecondaryRejected','nextRecordSecondaryFatal'])assert.equal(sealed[key],true,key);
