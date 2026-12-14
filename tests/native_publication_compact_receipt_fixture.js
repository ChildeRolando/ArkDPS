'use strict';
// One bounded publication pair. This isolates duplicate ownership/encoding;
// it is not a production callback throughput or game-FPS benchmark.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const {performance}=require('node:perf_hooks');
const c=vm.createContext({});
const root=process.env.ARKDPS_PROBE_FIXTURE_ROOT||'.';
vm.runInContext(fs.readFileSync(root+'/event_probe_store.js','utf8')+'\n'+fs.readFileSync(root+'/native_pc/native_event_runtime/publication.js','utf8')+'\nglobalThis.Journal=ArkdpsPublicationJournal;globalThis.Store=ArkdpsEventStore;',c);
const plain=value=>JSON.parse(JSON.stringify(value));
function projection(store){
 const memberships=Array.from({length:256},(_,i)=>({data_uid:i+1,cid:'char_owned_'+i,player_index:1+i%4,player_uid:'owned-'+i%4,is_token:false,host_uid:null}));
 const mark={sequence:1000,epoch:2000,frame:30,game_time:1,active:0,active_hooks:[],error:null,stopped:false,
  native_capture_scope_mode_epoch:0,native_autochess_context:{scope_key:'owned',memberships}};
 for(let i=0;i<1000;i++)store.append({sequence:i+1,kind:'enemy_hp',amount:1,frame:30,target_uid:String(i%256)});
 return {mark,acknowledged:0,events_after:0,events_through:1000,
  events:store.snapshot(0,1000).events,
  hp_context:[],read_fields:{...mark,enemy_damage_ready:true},terminal_read:null};
}
function run(compact){
 const store=new c.Store(),j=new c.Journal({store:store.view()}),p=projection(store);let returnedCopyCount=0,returnedCopyBytes=0;
 const copy=j.copy;
 j.copy=function(value){returnedCopyCount++;returnedCopyBytes+=JSON.stringify(value).length;return copy.call(this,value);};
 const record={version:1,edge:'leave',ticket:'2000',activity_begin:'3999',activity_end:'4000',closed_after:true,active_after:0};
 const start=performance.now(),receipt=j.publish(record,p,compact),elapsedMs=performance.now()-start;
 const encodedBytes=JSON.stringify(receipt).length;
 const publishCopies=returnedCopyCount,publishCopyBytes=returnedCopyBytes;
 const token=receipt.native_publication.token;
 // Mutating the caller's reducer data, returned receipt or host replies must
 // never modify the retained journal, including compact native publication.
 assert.throws(()=>{p.events[0].amount=999;});p.mark.native_autochess_context.memberships[0].data_uid=999;
 receipt.native_publication.sequence=999;
 const mark=j.mark();assert.equal(mark.native_publication.sequence,1000);
 assert.equal(mark.native_autochess_context.memberships[0].data_uid,1);
 assert(j.ack(1000,()=>{throw Error('unserved ACK');}).error);
 let served=0;const read=j.read({operation:'read',publication_token:token,after:0,through:1000},n=>{served=n;store.served(n);});
 assert.equal(read.events[0].amount,1);assert.equal(served,1000);
 assert.equal(j.ack(1000,n=>store.ack(n)).acknowledged,1000);
 return {mark:plain(mark),read:plain(read),publishCopies,publishCopyBytes,encodedBytes,elapsedMs};
}
const full=run(false),compact=run(true);
assert.deepEqual(compact.mark,full.mark);assert.deepEqual(compact.read,full.read);
assert.equal(full.publishCopies,1);assert.equal(compact.publishCopies,0);
assert(compact.encodedBytes<full.encodedBytes/20);
// Host input cannot select native-only compact publication behaviour.
c.__arkdpsPublicationServed=()=>{};c.rpc={exports:{ackEvents:()=>{throw Error('ACK unavailable');}}};
vm.runInContext('globalThis.hostMark=__arkdpsPublicationRequest({operation:"mark",receiptOnly:true})',c);
assert.equal(c.hostMark.retry,true);
// The wire path can borrow only a journal-owned frozen value. Callers of
// the public API keep independent mutable snapshots and no ACK authority.
const checked=vm.runInContext(`(()=>{
 const j=__arkdpsPublicationJournal,store=new ArkdpsEventStore();
 j.bindStore(store.view());
 const name='damage_settlement_failure_samples';
 const raw=[{sequence:1,reason:'证据✓',copy:{s:'😀',n:42}}];
 const list=j.ownFailureSamples(raw);
 raw[0].copy.n=0;
 const ordinary={frame:1,game_time:1,sequence:0,epoch:1,active:0,active_hooks:[],error:null,stopped:false,
  [name]:list,number:0.25};
 const fields={...ordinary,hp_context_dropped:0};
 const input={mark:ordinary,read_fields:fields,terminal_read:null,events:[],hp_context:[],
  events_through:0,events_after:0,acknowledged:0};
 const origin={version:1,edge:'leave',ticket:'1',activity_begin:'1',activity_end:'2',
               closed_after:true,active_after:0};
 const receipt=j.publish(origin,input,true);
 const command={operation:'mark',sampling:'receipt',publication_token:receipt.native_publication.token,
  forWire:true,receiptOnly:true,checkOpening:true};
 const wire=__arkdpsPublicationRequest(command,true);
 const host=__arkdpsPublicationRequest(command);
 const reference=__arkdpsPublicationRequest(command,true,true);
 const onlyToken=JSON.stringify(reference)===JSON.stringify({retained_opening:command.publication_token});
 const untrusted=__arkdpsPublicationRequest(command,false,true);
 const stale=__arkdpsPublicationRequest({...command,publication_token:'expired'},true,true);
 const notTrue=__arkdpsPublicationRequest(command,1);
 const equal=JSON.stringify(wire)===JSON.stringify(host)&&JSON.stringify(wire)===JSON.stringify(notTrue);
 const fullMark=ownProbeValue({...ordinary,native_publication:receipt.native_publication});
 const fullFields=ownProbeValue(fields);
 const same=JSON.stringify(wire)===JSON.stringify(fullMark.value)&&
            JSON.stringify(j.latest.fields)===JSON.stringify(fullFields.value);
 const identicalCost=fullMark.bytes+fullFields.bytes===j.latest.bytes&&j.metadataBytes===j.latest.bytes;
 host[name][0].copy.n=999;
 notTrue[name].push({sequence:4});
 const isolated=wire[name][0].copy.n===42&&wire[name].length===1&&j.mark()[name][0].copy.n===42;
 const foreign=Object.freeze([{item:{mutable:true}}]);
 const retained=j.own({[name]:foreign});
 foreign[0].item.mutable=false;
 const other=new ArkdpsPublicationJournal();
 const clone=other.own({[name]:list});
 const fallback=retained.value[name]!==foreign&&retained.value[name][0].item.mutable
                &&clone.value[name]!==list&&j.ownFailureSamples([{n:NaN}])===null;
 const missing=__arkdpsPublicationRequest({...command,publication_token:'not-an-issued-token'},true);
 const invalid=j.publish({...origin,ticket:'2'},{...input,read_fields:{...fields,bad:Infinity}},true);
 const snapshotUnchanged=j.marks.length===1&&j.latest.mark===wire&&j.acknowledged===0&&store.readThrough===0;
 const over=new ArkdpsPublicationJournal({maxBytes:j.latest.bytes-1,store:new ArkdpsEventStore().view()});
 const budget=over.publish(origin,input,true);
 if(JSON.rawJSON){
  const bigger=j.ownFailureSamples([{n:JSON.rawJSON('1e20')}]);
  if(j.own({[name]:bigger}).bytes!==ownProbeValue({[name]:bigger}).bytes)throw Error('raw charge changed');
 }
 return {equal,same,identicalCost,isolated,fallback,snapshotUnchanged,onlyToken,
  privateCheck:JSON.stringify(untrusted)===JSON.stringify(wire)&&untrusted!==wire,
  stale:stale.retry===true&&stale.mark_retry_reason==='native_publication_token_expired',
  borrowed:wire===j.latest.mark&&wire[name]===list&&j.latest.fields[name]===list,
  immutable:Object.isFrozen(wire)&&Object.isFrozen(list)&&Object.isFrozen(list[0].copy),
  missing:missing.retry===true,invalid:invalid.retry===true,over:budget.native_publication_failure===true};
})()`,c);
for(const [key,ok]of Object.entries(checked))assert.equal(ok,true,key);
const report={sharedDiagnostics:checked,classification:'offline bounded journal-only encoding comparison',events:1000,memberships:256,
 full:{copies:full.publishCopies,copyBytes:full.publishCopyBytes,engineEncodedBytes:full.encodedBytes,elapsedMs:full.elapsedMs},
 compact:{copies:compact.publishCopies,copyBytes:compact.publishCopyBytes,engineEncodedBytes:compact.encodedBytes,elapsedMs:compact.elapsedMs},
 identicalHostMarkRead:true,unservedAckRejected:true,callerAndReplyMutationIsolated:true};
process.stdout.write(JSON.stringify(report)+'\n');
