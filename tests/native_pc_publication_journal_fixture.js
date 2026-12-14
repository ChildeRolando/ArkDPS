'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const root=process.env.ARKDPS_PROBE_FIXTURE_ROOT||path.join(__dirname,'..');
const source=fs.readFileSync(path.join(root,'native_pc/native_event_runtime/publication.js'),'utf8');
const storeSource=fs.readFileSync(path.join(root,'event_probe_store.js'),'utf8');
const context=vm.createContext({__nativePublicationResourceFailure:error=>error?.message==='fixture publication out of memory'});
vm.runInContext(storeSource+'\n'+source+'\nglobalThis.Journal=ArkdpsPublicationJournal;globalThis.Store=ArkdpsEventStore;',context);
let store;
class Journal extends context.Journal {constructor(options={}){const own=new context.Store();super({...options,store:own.view()});this.ownerStore=own;store=own;}}
let checks=0;
function check(condition){assert.ok(condition);checks++;}
function plain(value){return JSON.parse(JSON.stringify(value));}
function journalState(j){return {
 marks:j.marks,latest:j.latest,metadataBytes:j.metadataBytes,publishedThrough:j.publishedThrough,
 rawClosed:j.rawClosed,samplingSerial:j.samplingSerial,serial:j.serial,
 failure:j.failure,failureDiagnostic:j.failureDiagnostic,
 marksValue:JSON.stringify(j.marks),storeState:JSON.stringify(j.ownerStore.view().state())};}
function unchanged(j,before){
 const after=journalState(j);for(const key of Object.keys(before))assert.equal(after[key],before[key],key+' changed before publication commit');
 checks++;
}
function projectionRetry(j,input,mutate){
 const candidate=projection(2,0,3,1),closed=record(2);mutate(candidate);
 const before=journalState(j),result=j.publish(closed,candidate);
 check(result.retry===true&&result.error===null&&result.stopped===false
  &&result.mark_retry_reason==='native_publication_projection_unavailable'&&!result.native_publication_failure);
 unchanged(j,before);
 check(j.failure===null&&j.failureDiagnostic===null&&j.select(input.native_publication.token)===before.latest);
 check(j.ack(2,()=>assert.fail('unserved projection must not ACK')).error!=null&&j.acknowledged===0);
 const recovered=j.publish(closed,projection(2,0,3,1));
 check(!recovered.retry&&recovered.native_publication.token==='2:2'&&j.publishedThrough===2&&j.serial===2);
}
function record(ticket){return {version:1,edge:'leave',ticket:String(ticket),activity_begin:String(ticket*2),
 activity_end:String(ticket*2+1),closed_after:true,active_after:0};}
function projection(sequence,ack=0,epoch=sequence+1,after=ack){
 while(store.sequence<sequence){const n=store.sequence+1;store.append({sequence:n,amount:n,frame:n});}
 const snapshot=store.snapshot(after,sequence);return {
 mark:{sequence,epoch,frame:sequence,game_time:sequence/30,active:0,active_hooks:[],error:null,stopped:false,
  native_generation:1,native_identity:{controller:'0x10000'},native_fixed_time:String(sequence),
  native_autochess_context:{scope_key:'round1',memberships:[{uid:7}]}},
 acknowledged:ack,events_after:after,events_through:sequence,
 events:snapshot.events.slice(),
 hp_context:[],read_fields:{native_generation:1,frame:sequence,game_time:sequence/30,
  baseline_discarded_skill_events_complete:true,autochess_round_start:{sequence:0}},terminal_read:null};}
function read(j,p,after,through,operation='read',served=()=>{}){
 return j.read({operation,publication_token:p.native_publication.token,after,through},n=>{served(n);j.ownerStore.served(n);});
}
{
 const j=new Journal(),p=projection(2);j.ownerStore.appendContext(2,{hp:10});p.hp_context=j.ownerStore.snapshot(0,2).hp_context;
 const m=j.publish(record(1),p);
 check(!m.retry&&m.native_publication.closed_ticket==='1');
 check(j.ack(2,()=>{throw Error('must not commit');}).error!=null);
 // A hostile old mutable reducer buffer cannot alter an already published fact.
 assert.throws(()=>{p.events[1].amount=900;});p.mark.native_autochess_context.memberships[0].uid=999;assert.throws(()=>{p.hp_context[0].context.hp=0;});
 const served=[],first=read(j,m,0,2,'read',n=>served.push(n));
 check(first.events[1].amount===2&&first.hp_context[0].hp===10);
 const command={operation:'read',publication_token:m.native_publication.token,after:0,through:2};
 const wire=j.read(command,n=>j.ownerStore.served(n),true);
 assert.deepEqual(plain(wire),plain(first));
 assert.equal(wire.events[0],p.events[0]);
 assert.equal(wire.hp_context[0],p.hp_context[0].context);
 assert.throws(()=>{wire.hp_context[0].hp=0;});
 const host=plain(wire);host.events[0].amount=900;host.hp_context[0].hp=0;
 check(read(j,m,0,2).events[0].amount===1&&read(j,m,0,2).hp_context[0].hp===10);
 check(j.mark().native_autochess_context.memberships[0].uid===7);
 first.events[0].amount=1000;
 check(read(j,m,0,2).events[0].amount===1);
 check(plain(served).join(',')==='2');
 check(j.ack(3,()=>{throw Error('must not commit');}).error!=null);
 const wrong=j.ack(2,()=>({acknowledged:1,error:'source rejected'}));
 check(wrong.error&&j.acknowledged===0&&j.events.length===2);
 check(j.ack(2,n=>j.ownerStore.ack(n)).acknowledged===2&&j.events.length===0);
 // Cumulative ACK retries must not call the reducer again.
 check(j.ack(2,()=>{throw Error('duplicate ACK');}).acknowledged===2);
 check(read(j,m,0,2).retry===true);
}
{
 const j=new Journal(),a=j.publish(record(1),projection(2));
 // Continuous game activity after a captured closed prefix cannot erase it.
 const open={...record(2),closed_after:false,active_after:4};
 check(j.publish(open,projection(3)).native_publication_failure===true&&j.failure!=null);
 // A structural producer failure seals the journal rather than ACKing old data.
 check(read(j,a,0,2).native_publication_failure&&j.ack(0,()=>({acknowledged:0})).error);
}
{
 const j=new Journal(),a=j.publish(record(1),projection(2));
 const b=j.publish(record(3),projection(4,0,5,2));
 check(read(j,a,0,2).events.length===2);
 check(read(j,b,2,4).events.map(x=>x.sequence).join(',')==='3,4');
 check(read(j,a,0,3).retry===true);
 check(j.read({operation:'read',publication_token:'invented',after:0,through:0},()=>{}).retry===true);
 check(j.publishedThrough===4&&j.readThrough===4);
 const baseline=read(j,b,4,4);
 check(baseline.events.length===0&&baseline.autochess_round_start.sequence===0);
 // Same normalized sequence can have later independent clocks/scopes.
 const p=projection(4,0,8,4);p.mark.frame=10;p.read_fields.frame=10;
 const c=j.publish(record(5),p);
 check(c.native_publication.token!==b.native_publication.token&&read(j,b,4,4).frame===4&&read(j,c,4,4).frame===10);
}
{
 const j=new Journal(),p=projection(2);
 p.mark.damage_settlement_scope=1;
 p.mark.terminal_boundary={sequence:2,epoch:p.mark.epoch,frame:2,game_time:p.mark.game_time,damage_settlement_scope:1,scope:'old'};
 p.terminal_read={...p.mark,retry:false,error:null,terminal_read_version:1,
  after:0,through:2,events:p.events,terminal_only:true};
 const m=j.publish(record(1),p);
 check(m.native_publication.terminal_verified===true);
 check(read(j,m,0,1,'terminal_read').retry===true);
 const batch=read(j,m,0,2,'terminal_read');
 check(batch.terminal_only&&batch.terminal_read_version===1&&batch.events.length===2&&batch.terminal_boundary.scope==='old');
 check(j.ack(2,n=>j.ownerStore.ack(n)).acknowledged===2);
}
{
 const j=new Journal(),p=projection(0);
 p.terminal_read={terminal_boundary:{sequence:0},retry:false};
 check(j.publish(record(1),p).native_publication_failure&&j.failure==='invalid terminal publication endpoint');
}
{
 const j=new Journal({maxMarks:2}),a=j.publish(record(1),projection(0));
 j.publish(record(2),projection(0));j.publish(record(3),projection(0));
 check(read(j,a,0,0).mark_retry_reason==='native_publication_token_expired');
 check(j.marks.length===2);
}
for(const mutate of [
 p=>p.events.splice(0,1),p=>p.events[1]={...p.events[1],sequence:1},p=>p.acknowledged=1,p=>p.mark.active=1,
 p=>p.mark.epoch=-1,p=>p.mark.game_time=Infinity,p=>p.events[1]={...p.events[1],amount:NaN},
 p=>p.mark.sequence=3,p=>p.hp_context=[{eventSequence:-1,context:{}}]
 ,p=>p.events_after=1,p=>p.events_through=1
]){
 const j=new Journal(),p=projection(2);mutate(p);
 check(j.publish(record(1),p).native_publication_failure===true&&j.failure!=null&&j.events.length===0&&j.readThrough===0);
}
{
 const j=new Journal(),p=projection(1);p.mark.error='shared producer queue overflow';
 const failed=j.publish(record(1),p);
 check(failed.native_publication_failure&&failed.retry===false&&failed.error==='native publication producer failed or stopped');
 check(j.mark().native_publication_failure&&j.ack(0,()=>{throw Error('failed stream ACK');}).error);
}
{
 const j=new Journal({maxEvents:1});
 check(j.publish(record(1),projection(2)).native_publication_failure&&j.events.length===0);
 const small=new Journal({maxBytes:100});
 const smallInput=projection(1),smallState=journalState(small),smallResult=small.publish(record(1),smallInput);
 check(smallResult.retry&&smallResult.mark_retry_reason==='native_publication_projection_unavailable'&&small.events.length===0);
 unchanged(small,smallState);small.maxBytes=4096;
 check(small.publish(record(1),smallInput).native_publication.closed_ticket==='1');
 const fenceBudget=new Journal({maxBytes:650});
 const fenceInput=projection(0),fenceState=journalState(fenceBudget),fenceResult=fenceBudget.publish(record(1),fenceInput);
 check(fenceResult.retry&&fenceResult.mark_retry_reason==='native_publication_projection_unavailable'&&fenceBudget.bytes===0);
 unchanged(fenceBudget,fenceState);fenceBudget.maxBytes=4096;
 check(fenceBudget.publish(record(1),fenceInput).native_publication.closed_ticket==='1');
}
for(const mutate of [
 p=>p.read_fields.payload='x'.repeat(4096),
 p=>p.mark.native_autochess_context.memberships[0].optional=NaN,
 p=>{const cyclic={};cyclic.self=cyclic;p.read_fields.optional=cyclic;}
]){
 const j=new Journal({maxBytes:4096}),first=j.publish(record(1),projection(1));
 projectionRetry(j,first,mutate);
}
for(const stage of ['copy','marks_slice','marks_push']){
 const j=new Journal({maxMarks:1}),first=j.publish(record(1),projection(1));
 const candidate=projection(2,0,3,1),closed=record(2),before=journalState(j);
 const originalCopy=j.copy,originalSlice=j.marks.slice;
 const oom=()=>{throw Error('fixture publication out of memory');};
 if(stage==='copy')j.copy=oom;
 else if(stage==='marks_slice')j.marks.slice=oom;
 else j.marks.slice=function(...args){const staged=originalSlice.apply(this,args);staged.push=oom;return staged;};
 let result;
 try{result=j.publish(closed,candidate);}
 finally{j.copy=originalCopy;delete j.marks.slice;}
 check(result.retry===true&&result.mark_retry_reason==='native_publication_resource_unavailable'
  &&result.error===null&&!result.native_publication_failure);
 unchanged(j,before);
 check(j.select(first.native_publication.token)===before.latest&&j.failure===null&&j.failureDiagnostic===null);
 check(j.ack(2,()=>assert.fail('staging failure must not ACK')).error!=null&&j.acknowledged===0);
 const recovered=j.publish(closed,candidate);
 check(recovered.native_publication.token==='2:2'&&j.marks.length===1&&j.publishedThrough===2
  &&j.rawClosed===2n&&j.serial===2&&j.failure===null);
 check(j.select(first.native_publication.token)===null);
}
{
 const j=new Journal(),m=j.publish(record(1),projection(2));
 check(read(j,m,1,2).mark_retry_reason==='native_publication_unserved_prefix');
 check(j.ack(2,()=>{throw Error('must not skip unserved prefix');}).error!=null&&j.events.length===2);
 check(read(j,m,2,2).retry===true);
 const baseline=j.read({operation:'read',publication_token:m.native_publication.token,after:2,through:2,baseline:true},n=>j.ownerStore.served(n));
 check(baseline.events.length===0&&j.readThrough===2);
 check(j.ack(2,n=>j.ownerStore.ack(n)).acknowledged===2);
}
{
 const j=new Journal(),m=j.publish(record(1),projection(1));
 assert.throws(()=>read(j,m,0,1,'read',()=>{throw Error('served failed');}));
 check(j.readThrough===0&&j.ack(1,()=>{throw Error('unexpected commit');}).error!=null);
 // Full unsigned native tickets are strings, never rounded through doubles.
 const wide=record(1);wide.ticket='18446744073709551615';wide.activity_begin='18446744073709551613';wide.activity_end='18446744073709551614';
 const q=new Journal(),published=q.publish(wide,projection(0));
 check(published.native_publication.closed_ticket==='18446744073709551615');
}
function atomicProjection(j,values,notes=[]){
 for(const value of values)j.ownerStore.append(value);
 for(const [sequence,note] of notes)j.ownerStore.appendContext(sequence,note);
 const p=projection(values.length);
 p.hp_context=j.ownerStore.snapshot(0,values.length).hp_context;
 const capability={partial_damage_version:8,atomic_hp_settlement_version:1};
 Object.assign(p.mark,capability,{damage_settlement_scope:1});
 Object.assign(p.read_fields,capability);
 p.mark.terminal_boundary={sequence:p.mark.sequence,epoch:p.mark.epoch,frame:p.mark.frame,
  game_time:p.mark.game_time,damage_settlement_scope:1};
 p.terminal_read={...p.mark,retry:false,terminal_only:true,terminal_read_version:1,
  after:0,through:values.length,events:p.events};
 return j.publish(record(1),p);
}
{
 // The bounded wire path measures only the envelope when the store proves
 // the full page fits. A view-shaped object cannot supply that proof.
 const j=new Journal(),shared={label:'雪💧\ud800'},event={sequence:1,shared,again:shared,
  ...JSON.parse('{"key":1,"key":2}'),wireBytes:0};
 let conversions=0;
 const m=atomicProjection(j,[event],[[1,{toJSON(){conversions++;return shared;}}],[1,shared]]);
 event.key=3;shared.label='changed';
 const command={operation:'read',publication_token:m.native_publication.token,bounded_read_version:1,after:0,through:1};
 const serve=n=>j.ownerStore.served(n),retained=j.ownerStore.retainedBytes;
 const records=new Set([...j.ownerStore.events,...j.ownerStore.contexts.map(v=>v.context)]);
 const json=vm.runInContext('JSON',context),stringify=json.stringify;
 let calls=0;
 json.stringify=function(value,...rest){
  if(records.has(value))calls++;
  return stringify(value,...rest);
 };
 try{
  const fast=j.read(command,serve,true);
  assert.equal(calls,0);
  assert.equal(conversions,1);
  assert.equal(fast.events[0].key,2);
  assert.equal(fast.events[0].shared.label,'雪💧\ud800');
  assert.deepEqual(plain(fast.hp_context),[{label:'雪💧\ud800'},{label:'雪💧\ud800'}]);
  const view=j.store;
  j.store=Object.freeze({...view,fitsPage:()=>true,wireBytes:()=>0});
  const legacy=j.read(command,serve,true);
  assert.equal(calls,3);
  assert.equal(JSON.stringify(fast),JSON.stringify(legacy));
  assert.equal(j.ownerStore.retainedBytes,retained);
  j.store=view;
 }finally{json.stringify=stringify;}
 check(j.ack(1,n=>j.ownerStore.ack(n)).acknowledged===1&&j.ownerStore.retainedBytes===0);
}
if(typeof JSON.rawJSON==='function'){
 // A normalized numeric lexeme can expand beyond three times the input.
 // Either an event or a context with raw JSON needs exact measurement.
 for(const contextOnly of [false,true]){
  const raw=JSON.rawJSON('1e20'),j=new Journal();
  const m=atomicProjection(j,[{sequence:1,n:contextOnly?1:raw}],[[1,{n:contextOnly?raw:1}]]);
  const original=context.__arkdpsPublicationJsonBytes;
  let measured=0;
  context.__arkdpsPublicationJsonBytes=value=>{measured++;return original(value);};
  try{
   const page=j.read({operation:'read',publication_token:m.native_publication.token,
    bounded_read_version:1,after:0,through:1},n=>j.ownerStore.served(n),true);
   check(measured===2&&(contextOnly?page.hp_context:page.events)[0].n===1e20);
  }finally{context.__arkdpsPublicationJsonBytes=original;}
 }
}
{
 // A frozen lookalike does not inherit an owner's byte proof.
 const j=new Journal(),m=atomicProjection(j,[{sequence:1}]);
 j.ownerStore.events[0]=Object.freeze({sequence:1,wireBytes:1,bytes:1,data:'x'.repeat(6*1024*1024)});
 const page=j.read({operation:'read',publication_token:m.native_publication.token,
  bounded_read_version:1,after:0,through:1},n=>j.ownerStore.served(n),true);
 check(page.native_publication_failure&&j.readThrough===0&&j.acknowledged===0);
}
{
 // A missing context is not a zero-byte value. Preserve the exact path's
 // rejection before serving anything, even though the wrapper is owned.
 const j=new Journal(),m=atomicProjection(j,[{sequence:1}],[[1,undefined]]);
 assert.throws(()=>j.read({operation:'read',publication_token:m.native_publication.token,
  bounded_read_version:1,after:0,through:1},n=>j.ownerStore.served(n),true));
 check(j.readThrough===0&&j.ack(1,()=>assert.fail('missing context must not ACK')).error!=null);
}
{
 // Measure the old exact cutoff including both per-entry separators.
 // A single byte of UTF-8 context over budget must reject its whole event.
 function page(data){
  const j=new Journal(),m=atomicProjection(j,[{sequence:1,kind:'伤害'}],[[1,{data}]]);
  const result=j.read({operation:'read',publication_token:m.native_publication.token,
   bounded_read_version:1,after:0,through:1},n=>j.ownerStore.served(n),true);
  return {result,j};
 }
 const padding=6*1024*1024-Buffer.byteLength(JSON.stringify(page('').result))-2;
 const data='💧'.repeat(Math.floor(padding/4))+'x'.repeat(padding%4);
 const exact=page(data),over=page(data+'x');
 check(exact.result.through===1&&exact.j.readThrough===1);
 check(over.result.native_publication_failure&&over.j.readThrough===0&&over.j.acknowledged===0);
}
{
 const j=new Journal();
 // Each shaped value fits a page. Together they would exceed the pipe even
 // without count overflow; their shadow notes follow the same watermarks.
 const data='x'.repeat(4194304);
 const m=atomicProjection(j,[{sequence:1,data},{sequence:2,data}],[[1,{note:'a'}],[2,{note:'b'}]]);
 const request={operation:'terminal_read',publication_token:m.native_publication.token,
  bounded_read_version:1,terminal_through:2,after:0,through:2};
 const serve=n=>j.ownerStore.served(n);
 check(m.native_publication.bounded_read_version===1);
 check(j.read({...request,terminal_through:1},serve).retry===true&&j.readThrough===0);
 const first=j.read(request,serve);
 check(first.through===1&&first.terminal_boundary.sequence===2&&first.events.length===1);
 check(first.hp_context.length===1&&first.hp_context[0].note==='a'&&j.readThrough===1);
 const wire=j.read(request,serve,true);
 check(wire.through===1&&wire.events.length===1&&wire.hp_context.length===1&&j.readThrough===1);
 check(wire.events[0]===j.ownerStore.events[0]&&wire.hp_context[0]===j.ownerStore.contexts[0].context);
 check(Object.isFrozen(wire.events[0])&&Object.isFrozen(wire.hp_context[0]));
 check(first.events[0]!==wire.events[0]&&first.hp_context[0]!==wire.hp_context[0]);
 check(Buffer.byteLength(JSON.stringify(first))<=6*1024*1024);
 check(j.ack(2,()=>{throw Error('cannot ACK before closing page');}).error!=null);
 const last=j.read({...request,after:1},serve);
 check(last.through===2&&last.terminal_boundary.sequence===2&&last.events.length===1);
 check(last.hp_context.length===1&&last.hp_context[0].note==='b');
 check(Buffer.byteLength(JSON.stringify(last))<=6*1024*1024);
 check(j.ack(2,n=>j.ownerStore.ack(n)).acknowledged===2);
}
{
 const j=new Journal(),m=atomicProjection(j,[{sequence:1,data:'界'.repeat(2100000)}]);
 const page=j.read({operation:'read',publication_token:m.native_publication.token,
  bounded_read_version:1,after:0,through:1},n=>j.ownerStore.served(n));
 check(page.native_publication_failure&&j.readThrough===0);
 check(j.ack(1,()=>{throw Error('unprocessable page must not ACK');}).error!=null);
}
// An ACKed prefix can never be served again, so its certificates retire.
{
 const j=new Journal(),first=j.publish(record(1),projection(1));
 check(read(j,first,0,1).events.length===1);
 j.ack(1,n=>j.ownerStore.ack(n));
 const before=j.metadataBytes,retired=j.retireAcknowledged(1);
 check(retired.retired===0&&j.marks.length===1&&j.metadataBytes===before,
  'the newest certificate must survive retirement');
 const second=j.publish(record(2),projection(2,1,3,1));
 check(!second.retry&&j.marks.length===2);
 const released=j.retireAcknowledged(2);
 check(released.retired===1&&j.marks.length===1&&j.metadataBytes===j.marks[0].bytes,
  'an ACKed certificate must retire its retained bytes');
 check(j.select(first.native_publication.token)===null&&j.select(second.native_publication.token)===j.latest,
  'retirement keeps the current certificate readable');
 check(j.retireAcknowledged(2).retired===0,'retirement must be idempotent');
 check(j.retireAcknowledged(0).retired===0,'an empty acknowledged prefix retires nothing');
 check(j.failure===null&&j.latest!==null);
}
// Retirement never manufactures a failure or rewrites journal state.
{
 const j=new Journal(),m=j.publish(record(1),projection(0));
 const before=journalState(j);
 assert.throws(()=>j.retireAcknowledged('1'));
 assert.throws(()=>j.retireAcknowledged(-1));
 unchanged(j,before);
 check(j.failure===null&&j.failureDiagnostic===null&&j.select(m.native_publication.token)===before.latest);
}
// A failed journal rejects retirement without touching its retained prefix.
{
 const j=new Journal(),p=projection(0);p.mark.error='shared producer queue overflow';
 check(j.publish(record(1),p).native_publication_failure===true);
 const before=journalState(j);
 check(j.retireAcknowledged(1).retired===0);
 unchanged(j,before);
}
process.stdout.write(JSON.stringify({checks,live_reads:0,live_calls:0})+'\n');
