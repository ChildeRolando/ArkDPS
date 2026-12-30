// Same immutable capture, first with the optional PC provider and then with
// the ordinary scalar consumer. The surrounding C++ fixture owns each lease.
const b=ptr(labels.buff),m=ptr(labels.modifier);
function checkIdentity(ok,reason){if(!ok)throw Error(reason);}
function verifyIdentity(mode,enabled){
 const read=()=>probeAdapter.captureBuffIdentity(b,m);
 __arkdpsReplayBegin({version:1,native_view:true,ticket:'1',edge:'entry',checkpoint:0});
 checkIdentity(read()===null,'wrong role');
 __arkdpsReplayPoint('body',()=>{
  checkIdentity(__arkdpsReplayCheckpoint('body',1,read)===null,'wrong checkpoint');
  checkIdentity(probeAdapter.captureBuffIdentity(b.add(1),m)===null,'wrong Buff');
  checkIdentity(probeAdapter.captureBuffIdentity(b,m.add(1))===null,'wrong Modifier');
  const packet=read(),valid=mode==='normal'||mode==='null_source';
  checkIdentity(Boolean(packet)===(valid&&enabled),'unexpected packet '+mode);
  checkIdentity(__nativeOwnedStatus()===0,'speculative lookup changed status');
  if(mode==='concurrent'||mode==='leave')return;
  if(mode==='unicode'){
   const text=str(b.add(0x208).readPointer());
   checkIdentity(text===String.fromCharCode(0x6d4b,0,0xd83d,0xde80,0xdc00)+'re_buff','writeback key');
   return;
  }
  const scope={nativeModifierSource:ptr(labels.source),target:ptr(labels.target),settlementTargetUid:302,
    settlementAnchor:{sourceUid:301,targetUid:302,type:1}};
  const open=()=>atomicShieldBuffOpening(scope,b,m);
  if(mode==='unreadable'||mode==='conflict'){
   let rejected=false;try{open();}catch(e){rejected=true;}
   checkIdentity(rejected&&__nativeOwnedStatus()===(mode==='conflict'?10:5),'wrong scalar failure');return;
  }
  const fast=open(),capture=probeAdapter.captureBuffIdentity;
  let ordinary;
  try{probeAdapter.captureBuffIdentity=()=>null;ordinary=open();}
  finally{probeAdapter.captureBuffIdentity=capture;}
  for(const name of Object.keys(ordinary))checkIdentity(fast[name]===ordinary[name],'identity differs '+name);
  checkIdentity(fast.buffUid===345&&fast.buffKeyRef!=='0x0'&&fast.hasShield===0,'hidden shield');
  if(mode==='null_source')checkIdentity(fast.buffSourceUid===null&&
   fast.buffClass==='0xffffffffffffffff'&&fast.amount===20+1/4294967296,'null actor or exact integers');
  // Only a closure with no intermediate ticket can use the leaf path. A
  // mutable copy of its entry packet must agree with the ordinary validation.
  if(enabled){
   const view=__arkdpsOwnedBuffIdentity(b,m);
   checkIdentity(view.byteLength===89&&view.getUint32(0,true)===2,'v2 packet');
   const match=()=>{
    const v=probeAdapter.decodeBuffIdentity(b,view);
    const complete=v.cancel===0&&v.amount>0&&atomicShieldOpeningValid(scope,false,
     v.buffClass,v.buffUid,v.buffKeyRef,v.hasShield,v.buffSource,v.buffSourceUid,
     v.source,v.sourceUid,v.target,v.targetUid,v.targetType,v.type);
    const compact=probeAdapter.buffLeafIdentityValid(scope,view);
    checkIdentity(complete===compact,'closed and full windows disagree');
    return compact;
   };
   checkIdentity(match(),'ordinary leaf refused');
   const anchor=scope.settlementAnchor;
   delete scope.settlementAnchor;
   checkIdentity(!match(),'missing anchor admitted');
   scope.settlementAnchor=anchor;
   for(const offset of [4,24,53,65,77,81,85]){
    const original=view.getUint32(offset,true);
    for(const trial of [0,1,2,3,4,5,0xffffffff]){view.setUint32(offset,trial,true);match();}
    view.setUint32(offset,original,true);
   }
   for(const flag of [0,1,2,255]){view.setUint8(44,flag);checkIdentity(match()===(flag<2),'shield bit');}
   view.setUint8(44,fast.hasShield);
   for(const offset of [8,16,28,36,45,57,69]){
    const original=view.getBigUint64(offset,true);
    for(const trial of [0n,1n,0x8000000000000000n,0xffffffffffffffffn]){
     view.setBigUint64(offset,trial,true);match();
    }
    view.setBigUint64(offset,original,true);
   }
  }
  scope.settlementTargetUid++;
  let invalid=false;try{open();}catch(e){invalid=e.message==='shield opening changed';}
  checkIdentity(invalid,'fast path skipped ownership validation');
 });
 const result=__arkdpsReplayEnd();
 checkIdentity(result.complete===(mode!=='conflict')&&result.unreadable_reads===(mode==='unreadable'?1:0),'wrong completion '+mode);
}
