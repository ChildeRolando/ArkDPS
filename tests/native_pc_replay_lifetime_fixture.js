'use strict';
// Run only with owned synthetic inputs. Count outstanding weak registrations
// explicitly so the check cannot pass just because Node happened to run GC.
const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm');
const c=vm.createContext({assert});
vm.runInContext(`
let associations=0,allowAbort=false,failed=0;
globalThis.WeakMap=class extends WeakMap{
 set(k,v){if(!super.has(k))associations++;return super.set(k,v);}
 delete(k){if(!super.delete(k))return false;associations--;return true;}
};
globalThis.WeakSet=class extends WeakSet{
 add(k){if(!super.has(k))associations++;return super.add(k);}
 delete(k){if(!super.delete(k))return false;associations--;return true;}
};
function __pid(){return 1;}
function __nativeActive(){return 0;}
function __nativeOwnedLease(t){return t==='17';}
function __nativeOwnedStatus(){return 0;}
function __nativeOwnedRead(){throw Error('unplanned read');}
function __nativeOwnedScalar(){throw Error('unplanned scalar');}
function __nativeOwnedPoint(){throw Error('unplanned point');}
function __nativeReplayResourceAbortAllowed(ticket){return allowAbort&&ticket==='17';}
function __nativeOwnedHpObservation(hook,root,packet){return packet;}
function __nativeOwnedConsumeHpFailure(){failed++;}
function __nativeOwnedGraphCheck(kind,revision,epoch,format){
 assert.deepEqual([kind,revision,epoch,format],['scope',7,5,1]);
 return [1,1,0,5,0,1,42];
}
function __nativeOwnedGraphFailure(){throw Error('unexpected graph failure');}
`,c);
vm.runInContext(fs.readFileSync('native_pc/native_event_runtime/bridge.js','utf8'),c);
vm.runInContext(`
const record={version:1,native_view:true,ticket:'17',edge:'entry',checkpoint:0,facts:{mode_epoch:5}};
const graph={revision:7,mode_epoch:5,fields:[{root:'absolute',kind:'bytes',bytes:4,
 role:'scope.class',projection:true,observation:{values:[{kind:'u32',offset:0}]}}]};
const contract={address:'0x1000',fields:[{phase:'entry',name:'hp.before',role:'body',kind:'bytes',bytes:8,
 observation:{name:'hp.before',values:[{kind:'i64',offset:0}]}}]};
const root=0x3000n;
function args(seed,mask){
 const bytes=new ArrayBuffer(32),view=new DataView(bytes);
 for(let i=0;i<4;i++)view.setBigUint64(8*i,seed+BigInt(i),true);
 return __arkdpsArguments(bytes,mask);
}
function round(abort){
 __arkdpsReplayBegin(record);
 const owner=__arkdpsHpIoToken(),proof=__arkdpsOwnedGraphPrimitives('scope',graph);
 const io=__arkdpsPreparedHpObservation(contract,root,[1,1,0,0,5,0,100n]);
 assert.equal(__arkdpsVerifiedGraphPrimitives(proof,'scope',graph),true);
 assert.equal(__arkdpsIsPreparedHpObservation(io,contract,root),true);
 const lazy=args(31n,13);
 assert.equal(lazy[2].value,33n);
 if(abort){
  allowAbort=false;
  assert.equal(__arkdpsAbortReplayResourceFailure(),false);
 }
 assert.equal(proof.values(0)[0],42);
 assert.equal(io.hp(root),100n);
 if(abort){
  allowAbort=true;
  assert.equal(__arkdpsAbortReplayResourceFailure(),true);
 }else assert.equal(__arkdpsReplayEnd(true),true);
 assert.equal(owner.hp_io_active,false);
 assert.equal(__arkdpsVerifiedGraphPrimitives(proof,'scope',graph),false);
 assert.equal(__arkdpsIsPreparedHpObservation(io,contract,root),false);
 return {proof,io,lazy};
}
const previous=round(false),baseline=associations;
for(let i=0;i<64;i++)round(i%2===0);
assert.equal(associations,baseline,'per-lease associations must not accumulate');
__arkdpsReplayBegin(record);
const fresh=args(51n,15);
assert.equal(Object.getOwnPropertyDescriptor(previous.lazy,'0').value.value,31n);
Object.defineProperty(previous.lazy,'3',{writable:false});
assert.equal(previous.lazy[3].value,34n);
assert.equal(Object.freeze(fresh)[3].value,54n);
assert.throws(()=>previous.lazy[1],/uncaptured native argument 1/);
assert.equal(__arkdpsReplayEnd(true),false);
__arkdpsReplayBegin(record);
assert.throws(()=>previous.proof.flat(),/lease ended/);
assert.throws(()=>previous.io.hp(root),/lease ended/);
assert.equal(__arkdpsReplayEnd(true),false);
__arkdpsReplayBegin(record);
const current=__arkdpsPreparedHpObservation(contract,root,[1,1,0,0,5,0,200n]);
assert.equal(current.hp(root),200n);
const beforeFailed=failed;
for(const receiver of [null,7,{},Object.create(current),new Proxy(current,{})])
 assert.throws(()=>current.hp.call(receiver,root),/foreign HP observation receiver/);
assert.equal(failed,beforeFailed+5);
assert.equal(__arkdpsReplayEnd(true),false);
assert.equal(associations,baseline);
`,c);
console.log('PASS_REPLAY_LIFETIMES');
