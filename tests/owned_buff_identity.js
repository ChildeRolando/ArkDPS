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
  const packet=read(),valid=mode==='normal'||mode==='null_source'||mode==='unicode';
  checkIdentity(Boolean(packet)===(valid&&enabled),'unexpected packet '+mode);
  checkIdentity(__nativeOwnedStatus()===0,'speculative lookup changed status');
  if(mode==='concurrent'||mode==='leave')return;
  const call={shieldBuffRef:b,shieldModifierRef:m,shieldCopyContext:true,bb:ptr(labels.blackboard),
   shieldScope:{nativeModifierSource:ptr(labels.source),target:ptr(labels.target),settlementTargetUid:302}};
  if(mode==='unreadable'||mode==='conflict'){
   let rejected=false;try{atomicShieldComponentIdentity(call,true);}catch(e){rejected=true;}
   checkIdentity(rejected&&__nativeOwnedStatus()===(mode==='conflict'?10:5),'wrong scalar failure');return;
  }
  const fast=atomicShieldComponentIdentity(call,true),ordinary=atomicShieldComponentIdentity(call);
  checkIdentity(JSON.stringify(fast)===JSON.stringify(ordinary),'identity differs');
  const key=mode==='unicode'?String.fromCharCode(0x6d4b,0,0xd83d,0xde80,0xdc00)+'re_buff':'capture_buff';
  checkIdentity(fast.buffUid===345&&fast.buffKey===key&&fast.hasShield===0,'hidden shield');
  if(mode==='null_source')checkIdentity(fast.buffSourceUid===null&&fast.buffSourceClass===null&&
   fast.buffClass==='0xffffffffffffffff'&&fast.amount===20+1/4294967296,'null actor or exact integers');
  call.shieldScope.settlementTargetUid++;
  let invalid=false;try{atomicShieldComponentIdentity(call,true);}catch(e){invalid=e.message==='shield identity changed';}
  checkIdentity(invalid,'fast path skipped ownership validation');
 });
 const result=__arkdpsReplayEnd();
 checkIdentity(result.complete===(mode!=='conflict')&&result.unreadable_reads===(mode==='unreadable'?1:0),'wrong completion '+mode);
}
