// One worker owns this journal. Game callbacks only own native capture lanes.
// Publishing a closed prefix never acknowledges it or reads live game memory.
'use strict';
const __arkdpsConsumeSamplingPublication=typeof __arkdpsConsumeSamplingCheckpoint==='function'?__arkdpsConsumeSamplingCheckpoint:null;
class ArkdpsPublicationCapacityError extends Error {}
class ArkdpsPublicationProjectionError extends Error {}
// These finite branch numbers describe rejection, never error text or payloads.
const __arkdpsPublicationFailureCodes=Object.freeze({
 'sampling publication lacks native authority':1,'publication lacks a captured closed leave':2,
 'invalid raw capture ticket':3,'raw capture ticket overflow':4,
 'publication raw prefix regressed or remained open':5,'native publication producer failed or stopped':6,
 'invalid closed publication projection':7,'publication event prefix is incomplete':8,
 'publication event epoch regressed':9,'publication event store unavailable':10,
 'publication does not reference canonical events':11,'publication does not reference canonical contexts':12,
 'publication event sequence gap':13,'invalid publication context sequence':14,
 'invalid terminal publication endpoint':15,'terminal publication changed its final fence':16,
 'terminal publication changed its native binding':17,'publication value exceeds byte budget':18,
 'native publication retention budget exceeded':19,'native publication retained prefix is incomplete':20,
 'non-finite normalized value':21,'invalid normalized value':22,
 'native publication record exceeds page byte budget':23});
const __arkdpsPublicationPageEvents=512;
// Leave space below the 8 MiB pipe limit for worker metadata and IPC framing.
const __arkdpsPublicationPageBytes=6*1024*1024;
function __arkdpsPublicationJsonBytes(value){
 return __arkdpsPublicationTextBytes(JSON.stringify(value));
}
function __arkdpsPublicationTextBytes(text){
 if(!/[^\x00-\x7f]/.test(text))return text.length;
 let bytes=0;
 for(const char of text){
  const point=char.codePointAt(0);
  bytes+=point<0x80?1:point<0x800?2:point<0x10000?3:4;
 }
 return bytes;
}
class ArkdpsPublicationJournal {
 constructor(options={}){
  this.maxEvents=options.maxEvents??100000;
  this.maxBytes=options.maxBytes??64*1024*1024;
  this.maxMarks=options.maxMarks??256;
  for(const n of [this.maxEvents,this.maxBytes,this.maxMarks])
   if(!Number.isSafeInteger(n)||n<=0)throw new Error('invalid publication budget');
  this.store=null;this.marks=[];this.metadataBytes=0;this.publishedThrough=0;
  if(options.store)this.bindStore(options.store);
  this.rawClosed=0n;this.samplingSerial=0n;this.serial=0;this.failure=null;this.failureDiagnostic=null;this.latest=null;
 }
 bindStore(store){
  if(this.store){if(this.store!==store)throw Error('publication event store already bound');return;}
  if(!store||store.version!==1||typeof store.state!=='function'||typeof store.snapshot!=='function'||typeof store.served!=='function')
   throw Error('publication event store unavailable');
  const state=store.state();
  if(!this.integer(state.acknowledged)||!this.integer(state.readThrough)||!this.integer(state.sequence)
     ||state.acknowledged>state.readThrough||state.readThrough>state.sequence||!this.integer(state.retainedBytes))
   throw Error('invalid publication event store');
  this.store=store;this.publishedThrough=state.acknowledged;
 }
 get acknowledged(){return this.store?.state().acknowledged??0;}
 get retainedFloor(){return this.store?.state().retainedFloor??this.acknowledged;}
 get readThrough(){return this.store?.state().readThrough??0;}
 get events(){return this.store?this.store.snapshot(this.retainedFloor,Math.max(this.retainedFloor,this.publishedThrough)).events:[];}
 get contexts(){return this.store?this.store.snapshot(this.retainedFloor,Math.max(this.retainedFloor,this.publishedThrough)).hp_context:[];}
 get bytes(){return this.metadataBytes+(this.store?.state().retainedBytes??0);}
 integer(value){return Number.isSafeInteger(value)&&value>=0;}
 raw(value){
  if(typeof value!=='string'||!/^(0|[1-9][0-9]{0,19})$/.test(value))throw new Error('invalid raw capture ticket');
  const n=BigInt(value);if(n>0xffffffffffffffffn)throw new Error('raw capture ticket overflow');return n;
 }
 // Diagnostic history is append-only within one settlement scope. The
 // producer invalidates its copy on append or reset. Only this journal's
 // own deeply frozen snapshots qualify, not arbitrary frozen input.
 #failureSampleCosts=new WeakMap();
 ownFailureSamples(samples){
  try{
   const owned=ownProbeValue(samples);
   if(owned.bytes>this.maxBytes||!Array.isArray(owned.value)||owned.value.length!==samples.length)return null;
   // A raw number can expand on normalization. The projection receives
   // the normalized array, so measure that precise representation once.
   const bytes=probeRetentionBytes(JSON.stringify(owned.value));
   if(bytes>this.maxBytes)return null;
   this.#failureSampleCosts.set(owned.value,bytes);
   return owned.value;
  }catch(_){return null;} // Keep the ordinary projection's error handling.
 }
 ownProjection(value){
  const desc=value&&Object.getOwnPropertyDescriptor(value,'damage_settlement_failure_samples');
  const samples=desc?.value;
  if(!desc?.enumerable||!Array.isArray(samples)||Object.getPrototypeOf(value)!==Object.prototype||'toJSON' in value)
   return ownProbeValue(value);
  const charge=this.#failureSampleCosts.get(samples);
  if(charge===undefined)return ownProbeValue(value);
  // Keep key order and charge both complete certificates. The temporary
  // null occupies four UTF-16 units in the ordinary retention formula.
  const rest=ownProbeValue({...value,damage_settlement_failure_samples:null});
  return {value:Object.freeze({...rest.value,damage_settlement_failure_samples:samples}),
   bytes:rest.bytes-probeRetentionBytes('null')+charge};
 }
 own(value){
  let owned;
  try{owned=this.ownProjection(value);}catch(error){
   // Projection construction precedes journal commit. Invalid optional data
   // cannot invalidate the retained canonical event prefix.
   throw new ArkdpsPublicationProjectionError('publication projection unavailable');
  }
  if(owned.bytes>this.maxBytes)throw new ArkdpsPublicationProjectionError('publication value exceeds byte budget');
  return owned;
 }
 retry(reason){return {retry:true,error:null,stopped:false,events:[],hp_context:[],
  mark_retry_reason:reason,native_publication_version:1};}
 failed(){return {retry:false,error:this.failure,stopped:false,events:[],hp_context:[],native_publication_failure:true,
  native_publication_diagnostic:this.failureDiagnostic};}
 fail(reason){
  // Preserve the first failure. Diagnostic reads cannot replace it or ACK data.
  if(this.failure)return this.failed();
  this.failure=String(reason);
  const d={version:1,failure_code:9,reason_code:Object.prototype.hasOwnProperty.call(__arkdpsPublicationFailureCodes,this.failure)
    ?__arkdpsPublicationFailureCodes[this.failure]:255,
   store_state_available:false,acknowledged:0,read_through:0,store_sequence:0,store_event_count:0,store_retained_bytes:0,
   published_through:this.publishedThrough,marks_count:this.marks.length,metadata_bytes:this.metadataBytes,
   max_events:this.maxEvents,max_bytes:this.maxBytes,max_marks:this.maxMarks};
  try{
   const s=this.store?.state();
   if(s&&['acknowledged','readThrough','sequence','eventCount','retainedBytes'].every(k=>this.integer(s[k]))){
    Object.assign(d,{store_state_available:true,acknowledged:s.acknowledged,read_through:s.readThrough,
     store_sequence:s.sequence,store_event_count:s.eventCount,store_retained_bytes:s.retainedBytes});
   }
  }catch(_){} // A broken store must not mask the original rejection.
  this.failureDiagnostic=Object.freeze(d);return this.failed();
 }
 terminalVerified(mark,terminal,acknowledged){
  if(terminal==null)return false;
  const boundary=terminal.terminal_boundary;
  if(terminal.terminal_only!==true||terminal.terminal_read_version!==1||terminal.retry!==false
     ||terminal.error||terminal.stopped||terminal.active!==0||!Array.isArray(terminal.active_hooks)
     ||terminal.active_hooks.length!==0||terminal.after!==acknowledged||terminal.through!==mark.sequence
     ||!boundary||!mark.terminal_boundary||JSON.stringify(boundary)!==JSON.stringify(mark.terminal_boundary)
     ||!Array.isArray(terminal.events)||terminal.events.length!==mark.sequence-acknowledged
     ||terminal.events.some((event,i)=>event.sequence!==acknowledged+i+1))
   throw new Error('invalid terminal publication endpoint');
  for(const key of ['sequence','epoch','frame','game_time','damage_settlement_scope'])
   if(boundary[key]!==mark[key]||terminal[key]!==mark[key])throw new Error('terminal publication changed its final fence');
  for(const key of Object.keys(mark))if(key.startsWith('native_')&&key!=='native_publication'
     &&JSON.stringify(terminal[key])!==JSON.stringify(mark[key]))
   throw new Error('terminal publication changed its native binding');
  return true;
 }
 publish(record,projection,receiptOnly=false){
  if(this.failure)return this.failed();
  try{return this.publishChecked(record,projection,receiptOnly);}
  catch(error){
   if(error instanceof ArkdpsPublicationCapacityError&&typeof __nativeQueueRetentionExhausted==='function'
      &&__nativeQueueRetentionExhausted())return this.retry('native_queue_recovery_required');
   if(error instanceof ArkdpsPublicationProjectionError)return this.retry('native_publication_projection_unavailable');
   if(typeof __nativePublicationResourceFailure==='function'&&__nativePublicationResourceFailure(error)===true)
    return this.retry('native_publication_resource_unavailable');
   return this.fail(error?.message||error);
  }
 }
 publishChecked(record,p,receiptOnly=false){
  const sampling=record?.kind==='sampling_checkpoint';
  if(sampling&&(__arkdpsConsumeSamplingPublication===null||!__arkdpsConsumeSamplingPublication(record)))
   throw new Error('sampling publication lacks native authority');
  if(record?.version!==1||(sampling?record.edge!=='checkpoint':record.edge!=='leave')||record.closed_after!==true||record.active_after!==0)
   throw new Error('publication lacks a captured closed leave');
  const ticket=this.raw(record.ticket),begin=this.raw(record.activity_begin),end=this.raw(record.activity_end);
  const sample=sampling?this.raw(record.sampling_serial):0n;
  if(sampling?(ticket<this.rawClosed||end!==begin||sample<=this.samplingSerial):(ticket<=this.rawClosed||end!==begin+1n))
   throw new Error('publication raw prefix regressed or remained open');
  if(!p||p.mark?.retry)return this.retry('native_publication_not_ready');
  if(p.mark?.error||p.mark?.stopped)throw new Error('native publication producer failed or stopped');
  const m=p.mark;
  if(!this.integer(m.sequence)||!this.integer(m.epoch)||!this.integer(m.frame)
     ||m.active!==0||!Array.isArray(m.active_hooks)||m.active_hooks.length!==0
     ||typeof m.game_time!=='number'||!Number.isFinite(m.game_time)||m.game_time<0
     ||!this.integer(p.acknowledged)||p.acknowledged!==this.acknowledged
     ||!this.integer(p.events_after)||p.events_after!==this.publishedThrough||p.events_after<p.acknowledged
     ||p.events_through!==m.sequence
     ||!Array.isArray(p.events)||!Array.isArray(p.hp_context)||!p.read_fields||typeof p.read_fields!=='object')
   throw new Error('invalid closed publication projection');
  if(m.sequence<this.publishedThrough||p.events.length!==m.sequence-p.events_after)
   throw new Error('publication event prefix is incomplete');
  if(this.latest&&m.epoch<this.latest.mark.epoch)throw new Error('publication event epoch regressed');
  if(!this.store)throw Error('publication event store unavailable');
  const retained=this.store.snapshot(this.publishedThrough,m.sequence);
  if(retained.events.length!==p.events.length||retained.events.some((event,i)=>event!==p.events[i]||!Object.isFrozen(event)))
   throw Error('publication does not reference canonical events');
  if(retained.hp_context.length!==p.hp_context.length||retained.hp_context.some((item,i)=>item!==p.hp_context[i]))
   throw Error('publication does not reference canonical contexts');
  let cost=0;
  for(let seq=this.publishedThrough+1;seq<=m.sequence;seq++){
   const event=p.events[seq-p.events_after-1];
   if(event?.sequence!==seq)throw new Error('publication event sequence gap');

  }
  // Repeated publications may have the same event sequence. Late diagnostic
  // contexts must be assigned to a future sequence by the shared producer.
  for(const item of p.hp_context){
   if(!this.integer(item?.eventSequence))throw new Error('invalid publication context sequence');
   if(item.eventSequence<=this.publishedThrough)continue;

  }
  const terminal_verified=this.terminalVerified(m,p.terminal_read,this.retainedFloor);
  const token=ticket.toString()+':'+(this.serial+1);
  const fence={version:1,token,closed_ticket:ticket.toString(),activity_begin:begin.toString(),
   activity_end:end.toString(),sequence:m.sequence,epoch:m.epoch,terminal_verified,
   ...(m.partial_damage_version===8&&[1,2,3,4,5,6,7,8].includes(m.atomic_hp_settlement_version)?{bounded_read_version:1}:{}),
   ...(sampling?{kind:'sampling_checkpoint',sampling_serial:sample.toString(),sample_request:record.publication_request}:{})};
  const mark=this.own({...m,native_publication:fence}),fields=this.own(p.read_fields);
  // The source store owns normalized events and ACK. Retain only certificates.
  // Terminal metadata must not duplicate the entire unacknowledged prefix.
  const terminal=p.terminal_read==null?null:this.own({...p.terminal_read,events:[],hp_context:[]});
  cost+=mark.bytes+fields.bytes+(terminal?.bytes??0);
  let retire=Math.max(0,this.marks.length-this.maxMarks+1),evicted=0;
  for(let i=0;i<retire;i++)evicted+=this.marks[i].bytes;
  while(this.bytes+cost-evicted>this.maxBytes&&retire<this.marks.length)
   evicted+=this.marks[retire++].bytes;
  if(this.store.state().eventCount>this.maxEvents||this.bytes+cost-evicted>this.maxBytes)
    throw new ArkdpsPublicationCapacityError('native publication retention budget exceeded');
  const published={token,mark:mark.value,fields:fields.value,terminal:terminal?.value??null,
   bytes:mark.bytes+fields.bytes+(terminal?.bytes??0)};
  const marks=this.marks.slice(retire);marks.push(published);
  const metadataBytes=this.metadataBytes+cost-evicted;
  const result=receiptOnly?{retry:false,error:null,native_publication:fence,
   native_capture_scope_mode_epoch:m.native_capture_scope_mode_epoch}:this.copy(published.mark);
  // All cloning, array growth and reply allocation precede these ref swaps.
  this.marks=marks;this.metadataBytes=metadataBytes;
  this.latest=published;this.rawClosed=ticket;if(sampling)this.samplingSerial=sample;this.publishedThrough=m.sequence;this.serial++;
  // The native worker only needs this bounded certificate. It never serves
  // this return value to a host: mark/read still use owned journal snapshots.
  return result;
 }
 resetRetained(floor){
  if(this.failure||!this.integer(floor)||floor!==this.retainedFloor||floor<this.publishedThrough)
   throw Error('invalid publication retention reset');
  this.marks.length=0;
  this.metadataBytes=0;
  this.publishedThrough=floor;
  this.latest=null;
 }
 // A served prefix is never re-read: read() requires after >= retainedFloor,
 // which only advances, and through <= mark.sequence. A mark whose sequence
 // the ACKed prefix has passed can therefore never answer another read, and
 // its read_fields copy (memberships, quality, diagnostics) is dead weight
 // carried across rounds and matches. Retire only those, keeping the newest
 // certificate for select()/mark(), and validate before committing.
 retireAcknowledged(acknowledged){
  if(this.failure)return {retired:0,metadata_bytes:this.metadataBytes};
  if(!this.integer(acknowledged))throw Error('invalid publication retirement');
  let keep=this.marks.length?this.marks.length-1:0;
  for(let index=0;index<this.marks.length;++index)
   if(this.marks[index].mark.sequence>=acknowledged){keep=index;break;}
  if(!keep)return {retired:0,metadata_bytes:this.metadataBytes};
  let released=0;
  for(let index=0;index<keep;++index)released+=this.marks[index].bytes;
  const marks=this.marks.slice(keep);
  // Every allocating step precedes both reference swaps.
  this.marks=marks;this.metadataBytes=this.metadataBytes-released;
  return {retired:keep,metadata_bytes:this.metadataBytes};
 }
 copy(value){return JSON.parse(JSON.stringify(value));}
 select(token){
  if(typeof token!=='string')return null;
  return this.marks.find(mark=>mark.token===token)??null;
 }
 mark(){return this.failure?this.failed():this.latest?this.copy(this.latest.mark):this.retry('native_publication_not_ready');}
 read(command,served,forWire=false){
  if(this.failure)return this.failed();
  const pub=this.select(command.publication_token),after=command.after,through=command.through;
  if(!pub)return this.retry('native_publication_token_expired');
  if(!this.integer(after)||!this.integer(through)||after<this.retainedFloor||after>through||through>pub.mark.sequence)
   return this.retry('native_publication_range_unavailable');
  // Only an explicit empty baseline may establish a new initial cursor.
  // Other reads must extend or replay the contiguous prefix actually served.
  if(after>this.readThrough&&!(command.baseline===true&&after===through))
   return this.retry('native_publication_unserved_prefix');
  const bounded=command.bounded_read_version===1;
  if(command.bounded_read_version!==undefined&&(!bounded||pub.mark.native_publication.bounded_read_version!==1
     ||through-after>__arkdpsPublicationPageEvents))return this.retry('native_publication_range_unavailable');
  const terminal=command.operation==='terminal_read';
  const finalThrough=bounded?command.terminal_through:through;
  if(terminal&&(!pub.terminal||finalThrough!==pub.mark.sequence||pub.terminal.retry||pub.terminal.error
     ||pub.terminal.terminal_boundary?.sequence!==finalThrough))return this.retry('native_terminal_publication_not_ready');
  const retained=this.store.snapshot(after,through),entries=retained.events;
  if(entries.length!==through-after||entries.some((entry,i)=>entry.sequence!==after+i+1))
   return this.fail('native publication retained prefix is incomplete');
  const base=terminal?pub.terminal:pub.fields;
  const result=this.copy(base);
  // The worker immediately serializes its reply. Store entries are already
  // deeply frozen, and callers of the in-VM API still receive mutable copies.
  Object.assign(result,{error:null,retry:false,stopped:false,active:0,active_hooks:[],after,through,
   events:[],hp_context:[],native_publication:this.copy(pub.mark.native_publication)});
  if(terminal)Object.assign(result,{terminal_only:true,terminal_read_version:1});
  let count=entries.length,contexts=retained.hp_context.length;
  if(bounded){
   result.bounded_read_version=1;
   const envelope=JSON.stringify(result);
   // Only skip sizing if the entire page provably fits. Near the limit
   // retain the exact byte cut, including every context of the final event.
   if(typeof ArkdpsEventStore==='undefined'||!ArkdpsEventStore.fitsPage?.(
      this.store,entries,retained.hp_context,__arkdpsPublicationPageBytes-envelope.length*3)){
    let bytes=__arkdpsPublicationTextBytes(envelope);
    count=contexts=0;
    for(const entry of entries){
     let end=contexts,added=__arkdpsPublicationJsonBytes(entry)+1;
     while(end<retained.hp_context.length&&retained.hp_context[end].eventSequence<=entry.sequence){
      added+=__arkdpsPublicationJsonBytes(retained.hp_context[end++].context)+1;
     }
     if(bytes+added>__arkdpsPublicationPageBytes)break;
     bytes+=added;count++;contexts=end;
    }
    if(bytes>__arkdpsPublicationPageBytes||(!count&&entries.length))
     return this.fail('native publication record exceeds page byte budget');
    result.through=after+count;
   }
  }
  const page=count===entries.length?entries:entries.slice(0,count);
  const notes=contexts===retained.hp_context.length?retained.hp_context:retained.hp_context.slice(0,contexts);
  result.events=forWire?page:page.map(entry=>this.copy(entry));
  result.hp_context=notes.map(entry=>forWire?entry.context:this.copy(entry.context));
  // Construct the entire owned reply before advancing the producer's served
  // watermark. A publication alone can never authorize ACK.
  if(typeof served!=='function')throw new Error('missing publication served callback');
  served(result.through);
  if(this.store.state().readThrough<result.through)throw Error('publication served owner did not commit');
  return result;
 }
 ack(sequence,commit){
  if(this.failure)return {acknowledged:this.acknowledged,error:this.failure};
  if(!this.integer(sequence)||sequence>this.readThrough)
   return {acknowledged:this.acknowledged,error:'event acknowledgement exceeds the served publication watermark'};
  if(sequence<=this.acknowledged)return {acknowledged:this.acknowledged,error:null};
  if(typeof commit!=='function')throw new Error('missing publication acknowledgement callback');
  const result=commit(sequence);
  if(result?.error||result?.acknowledged!==sequence)return result;
  if(this.acknowledged!==sequence)return {acknowledged:this.acknowledged,error:'event store acknowledgement was not committed'};
  return {acknowledged:this.acknowledged,error:null};
 }
}
const __arkdpsPublicationJournal=new ArkdpsPublicationJournal();
function __arkdpsPublishClosedRecord(record,projection,receiptOnly=false){return __arkdpsPublicationJournal.publish(record,projection,receiptOnly);}
// The worker calls this after an ACK so retired certificates die with the
// prefix they described instead of riding along for the rest of the session.
function __arkdpsRetirePublishedPrefix(acknowledged){return __arkdpsPublicationJournal.retireAcknowledged(acknowledged);}
function __arkdpsPublicationRequest(command,forWire=false,checkOpening=false){
 switch(command.operation){
  case 'mark':{
   if(command.sampling==='receipt'){
    const pub=__arkdpsPublicationJournal.select(command.publication_token);
    // Only the worker's explicit serialization call can borrow the
    // deeply frozen certificate. A host command cannot select this path.
    if(!pub)return __arkdpsPublicationJournal.retry('native_publication_token_expired');
    // Confirm still captures a new point. Admission needs only the exact
    // retained opening token, never a second copy of the opening payload.
    if(forWire===true&&checkOpening===true)
     return {retained_opening:pub.mark.native_publication.token};
    return forWire===true?pub.mark:__arkdpsPublicationJournal.copy(pub.mark);
   }
   return __arkdpsPublicationJournal.mark();
  }
  case 'read':case 'terminal_read':return __arkdpsPublicationJournal.read(command,__arkdpsPublicationServed,forWire);
  case 'ack':return __arkdpsPublicationJournal.ack(command.sequence,sequence=>rpc.exports.ackEvents(sequence));
  default:throw new Error('unknown native publication request');
 }
}
