'use strict';
// Native acquisition is a bounded owned-data provider. Production bridge,
// permission decisions, HP observation classes and publication journal run
// unchanged in pinned QuickJS; no game reads or native hook certificates.
let fixtureCase='',fixtureTicket='',fixtureSerial=0,fixturePreviousWhen=null,fixturePreviousRecord=null;
let fixtureHpPacket=null;
function fixtureAssert(value,message){if(!value)throw Error(message);}
const fixtureProvider=Object.freeze(Object.assign(Object.create(null),{
 version:1,__nativeOwnedNumericAddress:true,
 __nativeOwnedLease:ticket=>ticket===fixtureTicket,
 __nativeOwnedRead(){throw Error('unexpected memory read');},
 __nativeOwnedScalar(){throw Error('unexpected scalar read');},
 __nativeOwnedStatus:()=>0,__nativeOwnedPoint:()=>0,
 __nativeOwnedHpObservation:(_hook,_root,prepared)=>prepared,
 __nativeOwnedConsumeHpFailure:()=>0,
 __nativeOwnedGraphCheck(kind,revision,epoch,format){
  fixtureAssert(fixtureCase==='active-owned'&&kind==='scope'&&revision===1&&epoch===0&&format===1,'unexpected graph request');
  return [1,1,0,0,0,1,42];
 },
 __nativeOwnedGraphFailure(){throw Error('unexpected graph failure');}
}));
Object.defineProperty(globalThis,'__nativeOwnedProvider',{value:fixtureProvider,writable:false,configurable:false});
function nativeBindingPoint(_a,_b,inactive){inactive({state:0,frame:0,game_time:0});return null;}
function discardAutoChessBody(){}
function publishNativeCapturePublication(){throw Error('inactive record published a graph');}
function nativeGraphChunks(){return null;}
function checkedScopePrimitives(){return null;}
function checkedGraphProof(){return null;}
const fixtureScopeFields=Object.freeze([
 Object.freeze({slot:0,role:'scope.phase',output:1}),Object.freeze({slot:1,role:'scope.round',output:2}),
 Object.freeze({slot:2,role:'scope.state.open',output:3}),Object.freeze({slot:3,role:'scope.state.close',output:4})]);
function compileCapturedScopeReads(){return fixtureScopeFields;}
function capturedGraphField(_kind,_graph,index,_chunks,role,read){
 fixtureAssert(fixtureScopeFields[index]?.role===role,'unexpected warm read geometry');return read(null);
}
function decodeCapturedScopeField(field){return field.output===2?13:0;}
function noteCapturedScopeRejection(){throw Error('valid owned inactive input rejected');}

const fixtureHpFields=[
 {name:'hp.identity',bytes:16,values:[{kind:'u64',offset:0},{kind:'u32',offset:8}]},
 {name:'hp.before',bytes:8,values:[{kind:'i64',offset:0}]},
 {name:'clock_open',bytes:12,values:[{kind:'u32',offset:0},{kind:'i64',offset:4}]},
 {name:'clock_close',bytes:12,values:[{kind:'u32',offset:0},{kind:'i64',offset:4}]}
].map(field=>Object.freeze({phase:'entry',name:field.name,role:field.name.startsWith('clock')?field.name:'body',
 kind:'bytes',bytes:field.bytes,observation:Object.freeze({name:field.name,values:Object.freeze(field.values.map(Object.freeze))})}));
const fixtureHpContract=Object.freeze({address:'0x1000',fields:Object.freeze(fixtureHpFields)});
function fixtureRecord(cold){
 const bytes=new ArrayBuffer(176),view=new DataView(bytes);fixtureTicket=String(++fixtureSerial);
 view.setBigUint64(0,BigInt(fixtureSerial),true);
 if(cold)view.setBigUint64(88,1n,true);else view.setBigUint64(72,1n,true);
 view.setBigUint64(160,cold&&fixtureSerial%2===0?4n:0n,true);
 return __arkdpsPackedCaptureRecord(bytes);
}
function fixtureInactive(){
 const record=fixtureRecord(fixtureCase==='cold-inactive');__arkdpsReplayBegin(record);
 fixtureAssert(__arkdpsReplayModeRecord()!==record,'mode token aliases record');
 if(fixturePreviousWhen)fixtureAssert(!omitNativeInactiveEvent(fixturePreviousWhen),'previous lease retained permission');
 const when={frame:0,game_time:0};captureValidatedClockSample(when,0n);
 if(fixtureCase==='cold-inactive')prepareCapturedColdBinding(record);
 fixtureAssert(capturedNativeScopePoint(when)===null,'inactive record returned combat scope');
 fixtureAssert(omitNativeInactiveEvent(when),'valid inactive sample rejected');
 fixtureAssert(!omitNativeInactiveEvent({...when}),'same-value copied sample authorized');
 const point=nativeInactiveRecords.get(record);
 fixtureAssert(!rememberNativeInactiveSample({...when},record,{...point}),'copied private point authorized');
 fixtureAssert(!rememberNativeInactiveSample({...when},record,{token:__arkdpsReplayModeRecord(),state:0,frame:0,game_time:0}),'forged point authorized');
 const ended=__arkdpsReplayEnd(true);fixtureAssert(ended&&!omitNativeInactiveEvent(when),'inactive permission survived End');
 fixturePreviousWhen=when;fixturePreviousRecord=record;
}
const fixtureGraph={revision:1,mode_epoch:0,fields:[{root:'absolute',kind:'bytes',bytes:4,
 role:'scope.class',projection:true,observation:{values:[{kind:'u32',offset:0}]}}]};
let fixtureStore;
function fixtureActiveOwned(io){
 const bytes=new ArrayBuffer(32);
 new DataView(bytes).setBigUint64(16,9n,true);
 const args=__arkdpsArguments(bytes,5);
 const proof=__arkdpsOwnedGraphPrimitives('scope',fixtureGraph);
 fixtureAssert(__arkdpsVerifiedGraphPrimitives(proof,'scope',fixtureGraph),'unverified scope');
 const seq=fixtureStore.sequence+1;
 const owned=fixtureStore.append({sequence:seq,proof:{field:proof.values(0)[0],arg:args[2].toInt32()}});
 fixtureStore.retainedTags.set(owned,1);
 fixtureStore.appendContext(seq,{hp:io.hp(0x3000n).toString()});
 const page=fixtureStore.snapshot(seq-1,seq);
 fixtureAssert(page.events[0].proof.field===42&&page.events[0].proof.arg===9&&
               page.hp_context[0].context.hp==='100','owned page changed');
 fixtureStore.served(seq);
 fixtureAssert(!fixtureStore.ack(seq).error&&fixtureStore.retainedBytes===0,'unreleased page');
}
function fixturePreparedHp(){
 const record=fixtureRecord(false);__arkdpsReplayBegin(record);
 fixtureHpPacket=[1,4,0,0,0,0,0x2000n,7,0,100n,0,30,4294967296n,0,30,4294967296n];
 const io=__arkdpsPreparedHpObservation(fixtureHpContract,0x3000n,fixtureHpPacket);
 fixtureAssert(__arkdpsIsPreparedHpObservation(io,fixtureHpContract,0x3000n),'prepared identity rejected');
 fixtureAssert(!__arkdpsIsPreparedHpObservation({},fixtureHpContract,0x3000n),'forged HP object authorized');
 fixtureAssert(io.identity(0x3000n)[1]===7&&io.hp(0x3000n)===100n&&io.clock()[0]===30,'prepared facts changed');
 if(fixtureCase==='active-owned')fixtureActiveOwned(io);
 fixtureAssert(__arkdpsReplayEnd(true),'prepared End rejected');
 fixtureAssert(!__arkdpsIsPreparedHpObservation(io,fixtureHpContract,0x3000n),'old HP lease authorized');
 fixtureHpPacket=null;
}
function fixtureSampling(){
 fixtureTicket=String(++fixtureSerial);
 const record={version:1,kind:'sampling_checkpoint',edge:'checkpoint',native_view:true,
  ticket:fixtureTicket,activity_begin:fixtureTicket,activity_end:fixtureTicket,sampling_serial:fixtureTicket,
  publication_request:fixtureSerial,closed_after:true,active_after:0,facts:{mode_epoch:0,scope_mode_epoch:0}};
 const answer=__arkdpsSamplingDispatch(record,()=>{
  const mark={sequence:0,epoch:fixtureSerial,frame:30,game_time:1,active:0,active_hooks:[],error:null,stopped:false};
  const projection={mark,acknowledged:0,events_after:0,events_through:0,events:[],hp_context:[],
   read_fields:{frame:30,game_time:1,diagnostic:'owned-empty-prefix'},terminal_read:null};
  const receipt=__arkdpsPublicationJournal.publish(record,projection,true);
  fixtureAssert(!receipt.retry&&!receipt.error,'sampling publication failed');return receipt;
 });
 fixtureAssert(answer[1]===true,'sampling End failed');
 fixtureAssert(!__arkdpsConsumeSamplingCheckpoint(record),'sampling authority reused');
}
function __fixtureStart(name){
 fixtureCase=name;
 if(name==='active-owned')fixtureStore=new ArkdpsEventStore();
 nativeCaptureScopes.set(1,Object.freeze({available:true,mode_epoch:0,context:Object.freeze({autochess:true})}));
 if(name==='sampling-publication'){
  const store=new ArkdpsEventStore();__arkdpsPublicationJournal.bindStore(store.view());
 }
}
function __fixtureRound(){
 for(let n=0;n<1000;n++){
  if(fixtureCase==='prepared-hp'||fixtureCase==='active-owned')fixturePreparedHp();
  else if(fixtureCase==='sampling-publication')fixtureSampling();
  else fixtureInactive();
 }
 // Keep one old sample alive deliberately: a later Begin with the exact same
 // input object still has a new mode-token identity and cannot borrow it.
 if(fixturePreviousRecord){
  fixtureTicket=fixturePreviousRecord.ticket;__arkdpsReplayBegin(fixturePreviousRecord);
  fixtureAssert(!omitNativeInactiveEvent(fixturePreviousWhen),'same record new lease borrowed permission');
  fixtureAssert(__arkdpsReplayEnd(true),'reused record End failed');
 }
 fixtureTicket='';
}
