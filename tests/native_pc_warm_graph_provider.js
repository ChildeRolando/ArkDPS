'use strict';
// Native ABI simulator over held snapshots. The bridge's real graph factory,
// packet validator, private brand and native-provider pinning are NOT replaced.
// C++ execute_read_batch separately owns the same structural-before-guard rule.
const vm=require('vm');
function install(c,record,graph){
 c.providerRecord=record;c.providerGraph=graph;
 vm.runInContext(`
 const providerRawRead=__arkdpsOwnedRead;
 __arkdpsReplayBegin(providerRecord);const providerHeld=__arkdpsReplay;__arkdpsReplayEnd();
 let providerStatus=0,providerFailure=0,providerPoisoned=false;
 globalThis.providerCalls=0;globalThis.providerStatuses=[];globalThis.providerReadFailures=[];
 function providerRead(role,checkpoint,id,address,size){
  const active=__arkdpsReplay;providerHeld.role=role;providerHeld.checkpoint=checkpoint;providerHeld.fieldId=id===undefined||id<0?null:id;
  const before=providerHeld.structural.length;__arkdpsReplay=providerHeld;
  try{const bytes=providerRawRead(BigInt(address),size);providerStatus=0;return bytes;}
  catch(error){providerReadFailures.push({role,address:String(address),size,error:String(error)});providerStatus=providerHeld.structural.length>before||providerHeld.structural.length?9:4;if(providerStatus===9)providerPoisoned=true;return undefined;}
  finally{__arkdpsReplay=active;}
 }
 globalThis.__nativeOwnedLease=ticket=>ticket==='17';
 globalThis.__nativeOwnedStatus=()=>providerStatus;
 globalThis.__nativeReplayHealthy=()=>!providerPoisoned;
 globalThis.__nativeOwnedPoint=(role,checkpoint)=>{
  const point=providerHeld.points.get(role+'\\0'+checkpoint),ids=[...(point?.ids??[])];
  if(ids.length!==1)return Math.min(ids.length,2)*16777216;
  const state=point.states.get(ids[0]);let status=0;
  if(state&&state.status!=='ok')status=__arkdpsStructuralCaptureStatus(state.status)?9:4;
  if(status===9)providerPoisoned=true;return 16777216+status*65536+ids[0];
 };
 globalThis.__nativeOwnedRead=providerRead;
 globalThis.__nativeOwnedScalar=(role,checkpoint,id,address,kind)=>{
  const size=[1,2,4,4,8,8,4][kind],bytes=providerRead(role,checkpoint,id,address,size);if(bytes===undefined)return;
  return new DataView(bytes)[['getUint8','getUint16','getUint32','getInt32','getBigUint64','getBigInt64','getFloat32'][kind]](0,true);
 };
 globalThis.__nativeOwnedGraphFailure=()=>providerFailure;
 globalThis.__nativeOwnedGraphCheck=(kind,revision,mode,format)=>{
  providerCalls++;if(kind!=='scope'||revision!==providerGraph.revision||mode!==providerGraph.mode_epoch||format!==1)throw Error('fixture graph ABI');
  let first=0,firstIndex=0;const packet=[1,providerGraph.fields.length,0,mode];
  for(let index=0;index<providerGraph.fields.length;index++){
   const field=providerGraph.fields[index];let address=BigInt(field.absolute_address),bytes;
   const fieldId=[...providerHeld.points.get(field.role+'\\0'+0).ids][0];
   for(const offset of field.pointer_offsets){bytes=providerRead(field.role,0,fieldId,address+BigInt(offset),8);if(bytes===undefined)break;address=new DataView(bytes).getBigUint64(0,true);}
   address+=BigInt(field.offset);
   if(providerStatus===0){
    if(field.kind==='utf16'){
     const klass=providerRead(field.role,0,fieldId,address,8),lengthBytes=providerRead(field.role,0,fieldId,address+16n,4);
     if(klass&&lengthBytes){const length=new DataView(lengthBytes).getInt32(0,true),text=providerRead(field.role,0,fieldId,address+20n,length*2);
      if(text){bytes=new ArrayBuffer(12+text.byteLength);new Uint8Array(bytes).set(new Uint8Array(klass));new DataView(bytes).setInt32(8,length,true);new Uint8Array(bytes).set(new Uint8Array(text),12);}}
    }else bytes=providerRead(field.role,0,fieldId,address,field.bytes);
   }
   if(providerStatus===9){providerFailure=index;providerStatuses.push(9);return;}
   let status=providerStatus;
   if(!status&&field.comparison&&!matchesRawGuard(new DataView(bytes),field.comparison))status=8;
   if(status&&!first){first=status;firstIndex=index;}
   if(field.projection&&!status){const view=new DataView(bytes);packet.push(index,field.observation.values.length);
    for(const codec of field.observation.values)packet.push(view[({u32:'getUint32',i32:'getInt32',u64:'getBigUint64',i64:'getBigInt64'})[codec.kind]](codec.offset,true));}
  }
  providerStatus=first;if(first){providerFailure=firstIndex;providerStatuses.push(first);return;}
  providerStatuses.push(0);return Object.freeze(packet);
 };
 `,c);
 record.native_view=true;record.ticket='17';
}
module.exports={install};
