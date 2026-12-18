'use strict';
// A setter need not have an ApplyModifier for its own target. Drive actual
// callbacks, including nested wrapper leaves and two instances with one CID.
const {harness}=require('./event_probe_atomic_ledger_fixture');
const {installOwnedShield}=require('./event_probe_atomic_shield_layers_fixture');
const fixed=n=>BigInt(n)<<32n;

function run(steps,{held=true,pay=true,wrap=false,alias=false,edge='normal',scope='known'}={}){
 const {f,source,explicit,enemy}=harness({main:true,hitEvidence:true,shieldExecute:true});
 const a=enemy('enemy_repeat',511), b=enemy('enemy_repeat',alias?511:512), c=enemy('enemy_repeat',513);
 for(const target of [a,b,c])f.write(target.add(0x40),fixed(100));
 if(scope==='npc')f.write(c.add(0x10),f.alloc());
 const attributes=f.alloc(),cache=f.alloc();
 f.write(b.add(0xb0),attributes);f.write(attributes.add(0x68),cache);
 f.write(cache.add(0x18),1);f.write(cache.add(0x20),0n);
 f.write(cache.add(0x28),fixed(100));f.write(cache.add(0x30),1);
 const snapshot=held&&installOwnedShield(f,[source,explicit,a,b,c],{finishWitnesses:true});
 const setter=f.callback('SetHpInternal',f.entity), apply=f.callback('ApplyModifier',f.entity);
 const dirty=f.callback('OnAttributeDirty',f.entity),finish=f.callback('OnFinish',f.enemyClass);
 function begin(callback,...args){
  const ctx={threadId:1};
  callback.onEnter.call(ctx,args);
  return ctx;
 }
 function write(target,value,retire=false){
  const w=begin(setter,target);
  f.write(target.add(0x40),fixed(value));
  if(retire){
   f.write(target.add(0x158),2);
   finish.onLeave.call(begin(finish,target,f.ptr(2)));
  }
  setter.onLeave.call(w);
 }
 if(pay&&scope!=='known')throw Error('an unbound scope has no hit');
 if(edge==='previous'){
  const old=f.modifier(c,a,2,0,71);
  f.write(old.add(0x10),f.ptr(0));
  begin(apply,a,old,f.ptr(0));
  f.clock(240,fixed(8));
 }
 const m=f.modifier(scope==='npc'?c:source,a,5,0,pay?1:71);
 if(scope==='npc'||scope==='missing')f.write(m.add(0x10),f.ptr(0));
 const root=scope==='outside'?null:begin(apply,a,m,f.ptr(0));
 if(edge==='entry')f.clock(31,fixed(1));
 const wrapper=wrap&&begin(setter,b);
 for(const [op,value] of steps){
  if(op==='rebase'){
   const w=begin(dirty,b,f.ptr(0),f.ptr(fixed(100)));
   f.write(cache.add(0x28),fixed(value));
   write(b,value);
   dirty.onLeave.call(w);
  }else if(op==='apply'||op==='unpaid'||op==='apply_other'){
   const target=op==='apply_other'?c:b;
   const mod=f.modifier(explicit,target,10,0,op==='unpaid'?71:1);
   const child=begin(apply,target,mod,f.ptr(0));
   write(target,value);
   f.write(mod.add(0x48),fixed(-10));apply.onLeave.call(child);
  }else if(op==='switch'){
   f.write(b.add(0x18),value);
  }else{
   write(op==='other'?c:b,value,op==='finish');
  }
 }
 if(wrap)setter.onLeave.call(wrapper);
 if(pay)write(a,95);
 if(edge==='exit')f.clock(31,fixed(1));
 if(edge==='round')root.nativeScopeKey='another-round';
 f.write(m.add(0x48),fixed(pay?-5:0));
 if(root&&edge!=='stale')apply.onLeave.call(root);
 else if(root){
  f.clock(240,fixed(8));
  apply.onLeave.call(begin(apply,c,f.modifier(source,c,1,0,1),f.ptr(0)));
 }
 const replay=snapshot?snapshot.finish():null;
 const mark=f.mark(),rpc=f.context.rpc.exports;
 const batch=rpc.readEvents(0,mark.sequence),ack=rpc.ackEvents(mark.sequence);
 return {mark,batch,ack,replay,events:batch.events};
}

module.exports={run};
