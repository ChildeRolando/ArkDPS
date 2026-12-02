'use strict';
const {run:live}=require('./event_probe_atomic_live_shapes.js');
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const fixed=x=>BigInt(Math.round(x*4294967296));
function interleaved({owned=false,stale=false,cross=false,badstack=false}={}){
 const {f,source,explicit,enemy}=harness({main:true});
 const target=enemy('enemy_fixture',501);f.write(target.add(0x40),fixed(100));
 const held=owned?require('./interleaved_parent_owned_callbacks.js').install(f,[source,explicit,target],{hpWriters:true}):null;
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity);
 const write=value=>{const c={threadId:1};hp.onEnter.call(c,[target]);f.write(target.add(0x40),fixed(value));hp.onLeave.call(c);};
 const parent=f.modifier(source,target,5,0,1),child=f.modifier(explicit,target,7,0,3),p={threadId:1},c={threadId:1};
 apply.onEnter.call(p,[target,parent]);write(95);f.write(parent.add(0x48),fixed(-5));
 apply.onEnter.call(c,[target,child]);write(88);f.write(child.add(0x48),fixed(-7));apply.onLeave.call(c);
 const early=f.context.rpc.exports.readEvents(0,f.mark().sequence),before=JSON.stringify(early.events[0]);
 if(stale){
  f.clock(240,fixed(8));const later=f.modifier(source,target,1,0,1);
  apply.onEnter.call({threadId:1},[target,later]);
  return {early,mark:f.mark()};
 }
 if(cross)f.write(f.machine.add(0x5c),5);
 if(badstack){const extra=f.modifier(explicit,target,1,0,1);apply.onEnter.call({threadId:1},[target,extra]);}
 apply.onLeave.call(p);
 if(cross||badstack)return {early,mark:f.mark()};
 const replay=held?.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 const unchanged=JSON.stringify(batch.events[0])===before;
 const sourceCode=fs.readFileSync(path.join(__dirname,'..','native_pc/native_event_runtime/publication.js'),'utf8');
 vm.runInContext(sourceCode+'\n__arkdpsPublicationJournal.bindStore(eventStore.view());',f.context);
 f.context.mainMark=mark;
 const publication=vm.runInContext(`(()=>{
  const j=__arkdpsPublicationJournal;
  const pub=j.publish({version:1,edge:'leave',ticket:'1',activity_begin:'2',activity_end:'3',closed_after:true,active_after:0},__arkdpsSnapshotPublication(mainMark));
  const request={operation:'read',publication_token:pub.native_publication.token,bounded_read_version:1,after:0,through:mainMark.sequence};
  const a=j.read(request,n=>eventStore.served(n)),b=j.read(request,n=>eventStore.served(n));
  const same=JSON.stringify(a.events)===JSON.stringify(eventStore.events);
  const ack=j.ack(mainMark.sequence,n=>eventStore.ack(n));
  return {stable:JSON.stringify(a)===JSON.stringify(b),same,version:a.partial_damage_version,
   commit_version:a.atomic_hp_settlement_version,page_version:a.bounded_read_version,pending:a.atomic_hp_pending_frames,
   acknowledged:ack.acknowledged,retained:eventStore.events.length,contexts:eventStore.contexts.length};
 })()`,f.context);
 return {early,batch,mark,replay,unchanged,publication};
}
module.exports={interleaved};
if(require.main===module){
 const out={};for(const platform of ['native_pc','mumu'])out[platform]={};
 for(const platform of ['native_pc','mumu'])for(const scenario of ['gravel','etlchi'])out[platform][scenario]={
  adopted:live({scenario,platform,main:true}),fallback:live({scenario,platform,main:true,missingClosingWrite:true}),
  shadow:live({scenario,platform})};
 out.owned={gravel:live({scenario:'gravel',main:true,owned:true}),etlchi:live({scenario:'etlchi',main:true,owned:true}),
  interleaved:interleaved({owned:true})};
 const {run:allocation}=require('./event_probe_atomic_attribution_fixture.js');
 out.allocation=Object.fromEntries(['foreign','foreign_heal','unpublished_zero','root_unpublished']
  .map(scenario=>[scenario,allocation({scenario,main:true})]));
 out.cross=interleaved({cross:true});out.badstack=interleaved({badstack:true});
 out.stale=interleaved({stale:true});console.log(JSON.stringify(out));
}
