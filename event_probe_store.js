// One normalized event store per probe. Transports retain certificates, not events.
'use strict';
function finiteProbeItem(_key,item){
 if(typeof item==='number'&&!Number.isFinite(item))throw Error('non-finite normalized value');
 return item;
}
// Charge normalized JSON conservatively in both the event store and publication journal.
function probeRetentionBytes(text){return text.length*3;}
function ownProbeValue(value,rawValues=null){
 const isRaw=rawValues&&JSON.isRawJSON;
 let raw=false;
 const text=JSON.stringify(value,isRaw?(key,item)=>{
  if(isRaw(item))raw=true;
  return finiteProbeItem(key,item);
 }:finiteProbeItem);
 if(typeof text!=='string')throw Error('invalid normalized value');
 const owned=JSON.parse(text);
 const freeze=item=>{if(item&&typeof item==='object'){for(const child of Object.values(item))freeze(child);Object.freeze(item);}return item;};
 // JSON.rawJSON can expand on reserialization (1e20 becomes 21 digits).
 // Keep the original retention charge but size such pages exactly.
 if(raw)rawValues.add(owned);
 return {value:freeze(owned),bytes:probeRetentionBytes(text)};
}
class ArkdpsEventCapacityError extends Error {}
class ArkdpsEventStore {
 #acknowledged=0;#floor=0;#readThrough=0;#bytes=0;#costs=new WeakMap();#view;
 static #viewCosts=new WeakMap();
 static #rawValues=typeof JSON.isRawJSON==='function'?new WeakSet():null;
 // Only a real view can use the costs of its own frozen JSON values. Each
 // UTF-16 unit costs at most three UTF-8 bytes. Charge the full context
 // wrapper and one separator per value. Unknown costs must fall back to
 // exact measurement, never to a size supplied by a caller or payload.
 static fitsPage(view,events,contexts,budget){
  const costs=ArkdpsEventStore.#viewCosts.get(view);
  if(!costs||'toJSON' in Object.prototype||'toJSON' in Array.prototype)return false;
  for(const event of events){
   if(ArkdpsEventStore.#rawValues?.has(event))return false;
   budget-=costs.get(event)+1;
  }
  for(const item of contexts){
   if(ArkdpsEventStore.#rawValues?.has(item)||!Object.prototype.hasOwnProperty.call(item,'context'))return false;
   budget-=costs.get(item)+1;
  }
  return budget>=0;
 }
 constructor(options={}){
  this.maxEvents=options.maxEvents??100000;this.maxBytes=options.maxBytes??64*1024*1024;
  for(const n of [this.maxEvents,this.maxBytes])if(!Number.isSafeInteger(n)||n<=0)throw Error('invalid event store budget');
  this.events=[];this.contexts=[];
 }
 get acknowledged(){return this.#acknowledged;}
 get retainedFloor(){return this.#floor;}
 get readThrough(){return this.#readThrough;}
 get sequence(){return this.#floor+this.events.length;}
 get retainedBytes(){return this.#bytes;}
 own(value){
  const {value:owned,bytes}=ownProbeValue(value,ArkdpsEventStore.#rawValues);
  if(bytes>this.maxBytes||this.#bytes+bytes>this.maxBytes)throw new ArkdpsEventCapacityError('event store byte budget exceeded');
  this.#costs.set(owned,bytes);return {owned,bytes};
 }
 append(event){
  if(this.events.length>=this.maxEvents)throw new ArkdpsEventCapacityError('event store event budget exceeded');
  if(!event||event.sequence!==this.sequence+1||!Number.isSafeInteger(event.sequence))throw Error('event store sequence gap');
  const {owned,bytes}=this.own(event);this.events.push(owned);this.#bytes+=bytes;return owned;
 }
 appendContext(eventSequence,context){
  if(!Number.isSafeInteger(eventSequence)||eventSequence<=this.#floor||eventSequence>this.sequence+1)
   throw Error('event store context sequence unavailable');
  if(this.contexts.length&&eventSequence<this.contexts[this.contexts.length-1].eventSequence)
   throw Error('event store context sequence regressed');
  const {owned,bytes}=this.own({eventSequence,context});this.contexts.push(owned);this.#bytes+=bytes;return owned;
 }
 snapshot(after,through){
  if(!Number.isSafeInteger(after)||!Number.isSafeInteger(through)||after<this.#floor||after>through||through>this.sequence)
   throw Error('event store range unavailable');
  return Object.freeze({events:Object.freeze(this.events.slice(after-this.#floor,through-this.#floor)),
   hp_context:Object.freeze(this.contexts.filter(item=>after<item.eventSequence&&item.eventSequence<=through))});
 }
 retainedContextSnapshot({maxContexts=33,maxBytes=Math.min(this.maxBytes,3*1024*1024),select=()=>true}={}){
  if(!Number.isSafeInteger(maxContexts)||maxContexts<1||maxContexts>128||
     !Number.isSafeInteger(maxBytes)||maxBytes<1024||maxBytes>this.maxBytes||typeof select!=='function')
   throw Error('invalid diagnostic context snapshot budget');
  const contexts=[];let eligible=0,bytes=1024;
  for(const item of this.contexts){
   if(!select(item.context))continue;eligible++;
   const cost=this.#costs.get(item);
   if(contexts.length<maxContexts&&bytes+cost<=maxBytes){contexts.push(item);bytes+=cost;}
  }
  // This is an inspection of retained owned values, not a served range or a
  // publication certificate. In particular a future context remains future.
  return Object.freeze({version:1,domain:'retained_context_snapshot',sequence:this.sequence,
   acknowledged:this.#acknowledged,read_through:this.#readThrough,eligible,
   omitted:eligible-contexts.length,bytes,contexts:Object.freeze(contexts)});
 }
 served(through){
  if(!Number.isSafeInteger(through)||through<this.#floor||through>this.sequence)throw Error('event store served range unavailable');
  this.#readThrough=Math.max(this.#readThrough,through);
 }
 ack(through){
  if(!Number.isSafeInteger(through)||through<0||through>this.#readThrough)
   return {acknowledged:this.#acknowledged,error:'event acknowledgement exceeds the read watermark'};
  if(through<=this.#acknowledged)return {acknowledged:this.#acknowledged,error:null};
  if(through<=this.#floor)return {acknowledged:this.#acknowledged,error:'discarded events cannot be acknowledged'};
  const countEvents=through-this.#floor;
  let count=0;while(count<this.contexts.length&&this.contexts[count].eventSequence<=through)count++;
  let released=0;
  for(let i=0;i<countEvents;i++)released+=this.#costs.get(this.events[i]);
  for(let i=0;i<count;i++)released+=this.#costs.get(this.contexts[i]);
  if(!Number.isSafeInteger(released)||released<0||released>this.#bytes)throw Error('invalid event store retained prefix');
  // Validate before committing, and do not allocate removed-prefix arrays.
  this.events.copyWithin(0,countEvents);this.events.length-=countEvents;
  this.contexts.copyWithin(0,count);this.contexts.length-=count;
  this.#bytes-=released;
  this.#acknowledged=this.#floor=through;return {acknowledged:this.#acknowledged,error:null};
 }
 discardRetained(){
  // Keep the business sequence monotonic, with no ACK for discarded records.
  this.#floor=this.sequence;
  this.#readThrough=this.#floor;
  this.events.length=0;this.contexts.length=0;this.#bytes=0;
  return this.#floor;
 }
 view(){
  if(!this.#view){const store=this,view=Object.freeze({version:1,
   state:()=>Object.freeze({acknowledged:store.acknowledged,retainedFloor:store.retainedFloor,readThrough:store.readThrough,sequence:store.sequence,
    retainedBytes:store.retainedBytes,eventCount:store.events.length}),
   snapshot:(after,through)=>store.snapshot(after,through),served:through=>store.served(through)});
   ArkdpsEventStore.#viewCosts.set(view,this.#costs);
   this.#view=view;
  }
  return this.#view;
 }
}
