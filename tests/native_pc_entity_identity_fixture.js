'use strict';
// Count actual bridge reads, with deliberately different identities at the
// same address in a parent checkpoint, explicit witness and later lease.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {fixture}=require('./native_pc_frida_probe_fixture.js');
const bridge=fs.readFileSync('native_pc/native_event_runtime/bridge.js','utf8');
function checkNative(atomic,sealed){
 const f=fixture({sourcePath:'event_probe_native_pc.js',settlement:true,researchHpReference:false,
  globals:{arkdpsAtomicHpMain:atomic,arkdpsAtomicNominalResult:atomic}}),probe=f.context;
 const b=vm.createContext({__pid:()=>1,ArrayBuffer});
 vm.runInContext(bridge,b);
 const actor=b.ptr(0x20000000000000n);
 let reads=0,code=0,fault=0,current=1,uidFault=0,uidZero=false;
 const provider=Object.assign(Object.create(null),{
  version:1,__nativeOwnedNumericAddress:true,__nativeOwnedLease:()=>true,
  __nativeOwnedPoint:()=>0x1000007,__nativeOwnedStatus:()=>code,
  __nativeOwnedScalar(role,cp,id,address,kind){
   reads++;code=0;
   // Two adjacent synthetic 64-bit labels collide when converted to Number.
   const offset=Number(BigInt(address)&4094n);
   if(offset===0x148&&kind===4)return BigInt(address)+0x800n-0x148n;
   if(offset===0x810&&kind===3)return 6;
   if(offset===0&&kind===4)return f.character.value;
   if(offset===0x538&&kind===4)return BigInt(address)+0x700n-0x538n;
   if(offset===0x700&&kind===4)return f.characterData.value;
   if(offset===0x76c&&kind===2){
    code=uidFault;
    if(code)return undefined;
    return uidZero?0:selected(role,cp,id,address);
   }
   throw Error('unexpected scalar read');
  },
  __nativeOwnedRead(role,cp,id,address,size){
   reads++;code=fault;
   if(code)return undefined;
   assert.equal(size,12);
   const cid='char_'+selected(role,cp,id,address);
   return Uint16Array.from(cid,c=>c.charCodeAt(0)).buffer;
  }
 });
 function selected(role,cp,id,address){
  if(BigInt(address)&1n)return 7;
  return id===7?5:role==='parent.body'?4:cp!==0?3:role==='other'?2:current;
 }
 if(sealed)Object.defineProperty(b,'__nativeOwnedProvider',{value:Object.freeze(provider)});
 else Object.assign(b,provider);
 for(const key of ['__arkdpsReplayActive','__arkdpsOwnedIdentityPoint'])probe[key]=b[key];
 probe.__arkdpsColdClassLineage=klass=>[klass];
 const record={version:1,native_view:true,edge:'entry',ticket:'1',checkpoint:0};
 function expect(p,id){
  const cid='char_'+id;
  assert.equal(probe.entityId(p),cid);
  assert.equal(probe.sourceCharacterUid(p,cid),id);
  assert.equal(probe.targetKey(p),cid);
 }
 b.__arkdpsReplayBegin(record);
 b.__arkdpsReplayPoint('body',()=>{
  expect(actor,1);
  expect(b.ptr(actor.value),1);
  assert.equal(reads,sealed?7:20,'only the sealed body can reuse a successful CID and UID');
  assert.equal(probe.sourceCharacterUid(actor,'enemy_1'),undefined);
  b.__arkdpsReplayPoint('other',()=>expect(actor,2));
  b.__arkdpsReplayCheckpoint('body',1,()=>expect(actor,3));
  b.__arkdpsReplayCheckpoint('parent.body',1,()=>expect(actor,4));
  b.__arkdpsReplayWitness('body',()=>expect(actor,5));
  expect(actor,1);
  for(let i=1;i<=8;i++)expect(actor.add(i*4096),1);
  const before=reads;
  expect(actor.add(8*4096),1);
  assert.equal(reads-before,10,'ninth address stays uncached');
 });
 assert(b.__arkdpsReplayEnd().complete);
 current=6;
 b.__arkdpsReplayBegin(record);
 b.__arkdpsReplayPoint('body',()=>{
  expect(actor,6);
  expect(actor.add(1),7);
  expect(actor,6);
 });
 assert(b.__arkdpsReplayEnd().complete);
 for(uidFault of [0,5,9]){
  uidZero=uidFault===0;
  code=0;
  b.__arkdpsReplayBegin(record);
  b.__arkdpsReplayPoint('body',()=>{
   assert.equal(probe.entityId(actor),'char_6');
   const before=reads;
   for(let i=0;i<2;i++)assert.equal(probe.sourceCharacterUid(actor,'char_6'),undefined);
   assert.equal(reads-before,8,'UID zero and failed identity chains are never reused');
   if(uidFault){
    const failed=reads;
    assert.equal(probe.targetKey(actor),'char_6');
    assert.equal(reads-failed,3,'prior successful CID does not bypass a failed view');
   }
  });
  const summary=b.__arkdpsReplayEnd();
  assert.equal(summary.complete,uidFault!==9);
  assert.equal(summary.unreadable_reads,uidFault===5?2:0);
 }
 for(fault of [5,9]){
  code=0;
  b.__arkdpsReplayBegin(record);
  b.__arkdpsReplayPoint('body',()=>{
   assert.equal(probe.targetKey(actor),null);
   assert.throws(()=>probe.entityId(actor));
  });
  const summary=b.__arkdpsReplayEnd();
  assert.equal(summary.complete,fault===5);
  assert.equal(summary.unreadable_reads,fault===5?2:0);
 }
}
for(const atomic of [false,true])for(const sealed of [false,true])checkNative(atomic,sealed);
for(const platform of ['native_pc','android2791']){
 const f=fixture({platform,sourcePath:'event_probe_'+platform+'.js',settlement:true}),p=f.unit('char_one',1),c=f.context;
 assert.equal(c.entityId(p),'char_one');
 assert.equal(c.sourceCharacterUid(p,'char_one'),1001);
 f.write(p.add(0x148),f.managedString('char_two'));
 f.write(p.add(0x538).readPointer().add(0x6c),1002);
 assert.equal(c.targetKey(p),'char_two');
 assert.equal(c.sourceCharacterUid(p,'char_two'),1002);
}
// A field group belongs to one automatic point of one native view. A miss
// must not become a cached result or mask the scalar route's own failures.
function checkModifier(immutable){
 const b=vm.createContext({__pid:()=>1,ArrayBuffer});
 vm.runInContext(bridge,b);
 let available=false,calls=0,epoch=10,bad=false;
 const provider=Object.assign(Object.create(null),{
  version:1,__nativeOwnedNumericAddress:true,__nativeOwnedLease:()=>true,
  __nativeOwnedPoint:()=>0x1000007,__nativeOwnedStatus:()=>0,
  __nativeOwnedScalar(){throw Error('unexpected scalar');},
  __nativeOwnedRead(){throw Error('unexpected byte read');},
  __nativeOwnedModifierFacts(cp,address){
   calls++;if(!available)return null;
   assert.equal(address,65536);
   const data=new DataView(new ArrayBuffer(56));
   data.setBigUint64(0,0x20000n,true);data.setBigUint64(8,0x30000n,true);
   data.setUint32(32,epoch+cp,true);data.setUint32(52,bad?2:1,true);
   return data.buffer;
  }
 });
 if(immutable)Object.defineProperty(b,'__nativeOwnedProvider',{value:Object.freeze(provider)});
 else Object.assign(b,provider);
 const record={version:1,native_view:true,edge:'entry',ticket:'1',checkpoint:0};
 const m=b.ptr(0x10000),s=b.ptr(0x20000),t=b.ptr(0x30000);
 const point=()=>b.__arkdpsOwnedModifierFacts(m,s,t);
 assert.equal(point(),null);
 b.__arkdpsReplayBegin(record);
 b.__arkdpsReplayPoint('body',()=>{
  assert.equal(point(),null);available=true;
  if(!immutable){assert.equal(point(),null);assert.equal(calls,0);return;}
  const first=point();assert.equal(first.sourceUid,10);assert.equal(first.targetUid,0);
  assert(Object.isFrozen(first));assert.equal(point(),first);assert.equal(calls,2);
  assert.equal(b.__arkdpsOwnedModifierFacts(m,t,t),null);
  assert.equal(b.__arkdpsOwnedModifierFacts(m,null,s),null);
  assert.equal(b.__arkdpsOwnedModifierFacts(m,null,t),first);
  assert.equal(b.__arkdpsOwnedModifierFacts(b.ptr(0x20000000000000n),s,t),null);
  assert.equal(b.__arkdpsReplayWitness('body',point),null);
  assert.equal(b.__arkdpsReplayPoint('other',point),null);
  assert.equal(b.__arkdpsReplayCheckpoint('body',1,point),null);
  assert.equal(b.__arkdpsReplayCheckpoint('parent.body',0,point),null);
  assert.equal(calls,2);
  assert.equal(b.__arkdpsReplayCheckpoint('parent.body',1,point).sourceUid,11);
  assert.equal(b.__arkdpsReplayCheckpoint('parent.body',2,point).sourceUid,12);
  assert.equal(point().sourceUid,10);
 });
 assert(b.__arkdpsReplayEnd().complete);assert.equal(point(),null);
 if(!immutable)return;
 epoch=30;
 b.__arkdpsReplayBegin(record);
 assert.equal(b.__arkdpsReplayPoint('body',point).sourceUid,30);
 assert(b.__arkdpsReplayEnd().complete);
 bad=true;
 b.__arkdpsReplayBegin(record);
 assert.throws(()=>b.__arkdpsReplayPoint('body',point));
 assert.equal(b.__arkdpsReplayEnd().complete,false);
}
checkModifier(true);
checkModifier(false);
console.log('PASS_ENTITY_POINT_IDENTITY');
