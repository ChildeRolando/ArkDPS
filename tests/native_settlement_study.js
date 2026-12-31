'use strict';
// Run the shipped observer against local numerical fixtures. Every operation
// must be in the declared copy set of this edge. No game or transport.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),vm=require('node:vm');
const root=process.env.ARKDPS_PROBE_FIXTURE_ROOT||path.resolve(__dirname,'..');
const bytes=Buffer.alloc(256*1024),texts=new Map(),notes=[],hooks=[],callbacks=new Map();
let cursor=1024,available=new Set(),masked=new Set();
class P{
 constructor(x){this.n=Number(x);}
 add(n){return new P(this.n+n);}
 isNull(){return !this.n;}
 equals(x){return this.n===x.n;}
 toString(){return '0x'+this.n.toString(16);}
 toInt32(){return this.n|0;}
 readPointer(){return ptr(bytes.readBigUInt64LE(this.n));}
 readByteArray(n){return bytes.buffer.slice(this.n,this.n+n);}
 readU32(){return bytes.readUInt32LE(this.n);}
 readS32(){return bytes.readInt32LE(this.n);}
 readFloat(){return bytes.readFloatLE(this.n);}
 link(k,p){bytes.writeBigUInt64LE(BigInt(p.n),this.n+k);return this;}
 put(k,n){bytes.writeInt32LE(n,this.n+k);return this;}
 fixed(k,n){bytes.writeBigInt64LE(BigInt(n)<<32n,this.n+k);return this;}
}
const ptr=n=>new P(n),nil=ptr(0),make=()=>ptr(cursor+=2048);
function text(s){const p=make();texts.set(p.n,s);return p;}
const actor=id=>make().link(16,make()).put(24,id).put(28,1).put(32,0).link(328,text('entity_'+id));
const target=actor(10).fixed(64,100).fixed(72,0),A=actor(11),B=actor(12),C=actor(13);
const logger=make(),stats=make().link(48,make()),rows=stats.add(48).readPointer(),array=make(),entry=make();
const key=text('char_A'),slotList=make(),slots=make();
A.link(0x538,make().link(80,key));logger.link(48,stats);
rows.link(16,array).put(24,1);array.link(32,key).link(40,entry);
entry.link(48,slotList);slotList.link(16,slots).put(24,2);
const meta={character_data_offset:0x538,string_class:'0x100',terminal_counter_types:{logger:'0x101',stats:'0x102',rows:'0x103',summary:'0x104'}};
const context=vm.createContext({captureAbi:'win64-gp',ptr,str:p=>texts.get(p.n),nativeCaptureMetadata:meta,recordHpContext:n=>notes.push(n),
 hpContextDropped:0,hooks,registerProbeHook:(address,config)=>callbacks.set(config.arkdpsName,config),
 __arkdpsReplayOptional(role,read){
   assert(available.has(role),'attempted undeclared '+role);
   return masked.has(role)?{available:false}:{available:true,value:read()};
 },
 className:k=>k.name,classNamespace:k=>k.ns,api:()=>k=>k.owner??nil,
 expectFields:(k,fields)=>{
   assert(k);
   if(!scales)assert(k.name!=='DamageScale'&&!('<attackType>k__BackingField' in fields));
 },probeAdapter:{diagnosticObserverAvailable:()=>true},
 uniqueMethod:()=>make()});
const moduleCode=fs.readFileSync(path.join(root,'event_probe_study.js'),'utf8');
const scales=process.argv.includes('--scale');
context.arkdpsStudyNativeScale=scales;
const planCode=fs.readFileSync(path.join(root,'event_probe_native_pc.js'),'utf8');
const api=vm.runInContext(moduleCode+'\n'+planCode.slice(planCode.indexOf('function nativeCapturePlan('))+'\narkNativeStudy',context);
const type=(name,ns='Torappu.Battle',owner=null)=>({name,ns,owner,isNull:()=>false});
const Entity=type('Entity'),statsType=type('BattleStats','',type('BattleLogger'));
for(const t of [type('BattleLogger'),type('Projectile'),type('EPController','',Entity),type('Snapshot','',type('Context')),statsType,
    type('CharAdvancedStats','',statsType),...['NoSourceDamage','NoSourceDamageNew','FixedValueDamage',...(scales?['DamageScale']:[])].map(x=>type(x,'',type('Nodes','Torappu.Battle.Action')))])
 api.consider(t,t.name);
api.prepare({Entity,Modifier:type('Modifier'),BObject:type('BObject'),Buff:type('Buff'),
 BuffContainer:type('BuffContainer'),Ability:type('Ability')});api.install();
assert.equal(callbacks.size,scales?11:10);
assert.equal(callbacks.has('DamageScale.Execute'),scales);
function run(name,args,body,ret=ptr(1),threadId=1,frameId=null){
 const scope={threadId,when:{frame:382},atomicFrameId:frameId};
 const cfg=callbacks.get(name);
 const plan=cfg?context.nativeCapturePlan(name,make(),meta):null;
 function phase(s){
  available=plan?new Set(plan.fields.filter(f=>f.phase===s).map(f=>f.role)):new Set(['study.intent']);
 }
 phase('entry');if(cfg)cfg.onEnter.call(scope,args);else api.open(scope,args);
 body?.();phase('leave');if(cfg)cfg.onLeave.call(scope,ret);else api.close(scope,ret);
}
function request(actor,x,domain=0,kind=2,orig=nil){
 return make().link(0,actor).put(8,actor.add(24).readU32()).link(16,target).put(24,10)
  .link(32,orig).put(40,orig.add(24).readU32()).fixed(48,x).put(96,domain).put(100,2).put(104,kind).put(120,1);
}
function execute(m,hp,es,ret){
 run('Entity.DoApplyModifier',[target,m],()=>{
  target.fixed(64,hp).fixed(72,es);m.fixed(72,ret);
 });
}
function log(m,delta){
 run('BattleLogger.LogModifier',[logger,m],()=>{
  const p=stats.n+188;bytes.writeFloatLE(bytes.readFloatLE(p)+delta,p);
 });
}
const ctrl=make().link(24,target),effect=make().put(0x218,700),shot=make().link(0,A).link(8,target).link(16,effect);
if(process.argv.includes('--origins'))target.put(28,2);
const holder=make().link(16,target);
effect.link(16,holder).link(0x208,text('root'));
const ep=request(A,40,5,0),hp=request(nil,65,0,5,B);
run('apply',[target,ep],()=>{
 run('Entity.DoApplyModifier',[target,ep],()=>{
  run('EPController.OnElementBreak',[ctrl,ptr(1)],()=>{
   run('EPController._CreateBrokenBuff',[ctrl],()=>{
    run('Entity.AddBuffById',[target,nil,nil,nil],()=>{
     run('NoSourceDamage.Execute',[nil,nil,nil,shot],()=>{
      run('apply',[target,hp],()=>{
       execute(hp,70,0,-30);log(hp,0);
      },ptr(1),1,100);
     });
    },effect);
   });
   run('BattleLogger.LogEpBreakModifier',[logger,A,ptr(1)],()=>slots.put(32,1));
  });
  ep.fixed(72,-40);
 });
},ptr(1),1,101);
const direct=request(C,25,0,1979);
run('apply',[target,direct],()=>{execute(direct,50,0,-20);log(direct,20);},ptr(1),1,102);
const shield=request(B,50);
run('apply',[target,shield],()=>shield.fixed(48,0),ptr(0),1,103);
const stale=request(nil,20).put(8,42);
run('apply',[target,stale],()=>{execute(stale,50,0,0);log(stale,0);},ptr(1),1,104);
masked.add('study.original');
const absent=request(A,12,0,1,B);
run('apply',[target,absent],()=>{execute(absent,50,0,0);log(absent,0);},ptr(1),1,105);
masked.clear();
const detached=request(A,12);log(detached,0);
assert.equal(context.hpContextDropped,0);
assert.equal(notes.filter(n=>n.role==='apply').length,6);
assert.equal(notes.find(n=>n.role==='award').exit.count,1);
assert.equal(notes.find(n=>n.role==='effect').buff,700);
assert.equal(notes.find(n=>n.role==='break').enter[1],10);
const logs=notes.filter(n=>n.role==='log');
assert.equal(logs[0].enter.source[0],'empty');
assert.equal(logs[0].enter.original[1],12);
assert.equal(logs[2].enter.source[0],'conflict');
assert.equal(logs[3].enter.original[0],'missing');
assert.equal(logs[4].apply,null);
if(process.argv.includes('--chain')){
 // An independent holder, caster, ability owner, triggerer and original source.
 const skill=make().link(80,C).put(88,13).put(128,301);
 const attach=(parent,id,source,tag)=>{
  const child=make().link(16,holder).link(24,source).put(32,source.add(24).readU32())
   .link(40,skill).put(48,13).link(0x208,text(tag)).put(0x218,id);
  const ref=make().link(0,child).put(8,id),list=make().put(24,1).put(28,1);
  run('Buff.AddDerivedBuff',[parent,ref],()=>parent.link(0x270,list));
  return child;
 };
 const level=attach(effect,767,nil,'middle'),leaf=attach(level,825,B,'pulse');
 const shotBody=actor(85).link(256,B).put(264,12);
 leaf.link(56,shotBody).put(64,85);
 const extra=make().link(16,holder).link(24,A).put(32,11).link(0x208,text('independent')).put(0x218,930);
 function tick(buff,method,original,frameId,left){
  const snapshot=make().link(8,target).link(16,buff).link(24,skill);
  const m=request(nil,5,0,5,original);
  run(method+'.Execute',[nil,nil,nil,snapshot],()=>run('apply',[target,m],()=>{
   execute(m,left,0,-5);log(m,0);
  },ptr(1),1,frameId));
 }
 tick(leaf,'NoSourceDamage',B,110,45);
 tick(extra,'FixedValueDamage',nil,111,40);
 tick(leaf,'NoSourceDamage',B,112,35);
 assert.equal(context.hpContextDropped,0);
 assert.equal(notes.filter(r=>r.role==='derive').length,2);
 assert.equal(notes.at(-1).enter.effect.ability.owner[1],13);
}
if(process.argv.includes('--without-hp')){
 // The request may stop before an HP callback. The observer has no authority
 // to distinguish a full shield absorption from rejection or a zero request.
 target.put(28,2);
 const skill=make().link(80,B).put(88,12).put(128,711);
 const source=make().link(16,holder).link(24,B).put(32,12).link(40,skill).put(48,12)
    .link(0x208,text('other')).put(0x218,777);
 const snap=make().link(0,B).link(8,target).link(16,source);
 for(const [i,current,original] of [[900,nil,B],[901,B,nil],[902,nil,C]]){
  const m=request(current,7,0,43,original);
  run('FixedValueDamage.Execute',[nil,nil,nil,snap],()=>run('apply',[target,m],()=>m.fixed(48,0),nil,1,i));
 }
}
if(process.argv.includes('--scale')){
 target.put(28,2);
 const mode=make(),buff=(id,caster)=>make().link(16,holder).link(24,caster).put(32,caster.add(24).readU32())
   .link(0x208,text('same')).put(0x218,id);
 const self=buff(501,A),other=buff(502,B),third=buff(503,C);
 function scale(m,e,next){
  const s=make().link(0,A).link(8,target).link(16,e);
  bytes.copy(bytes,s.n+32,m.n,m.n+124);
  run('DamageScale.Execute',[mode,nil,ptr(2),s],()=>s.fixed(32+48,next));
  m.fixed(48,next);
 }
 function hit(id,opening,changes){
  target.fixed(64,opening).fixed(72,0);
  const m=request(A,8,0,23).put(116,7);
  run('apply',[target,m],()=>{
   for(const [e,next] of changes){
    // Equal outer endpoints cannot exclude activity at an inner boundary.
    if(id===701&&e===other&&process.argv.includes('--accumulator'))m.fixed(80,3);
    scale(m,e,next);
    if(id===701&&e===other&&process.argv.includes('--accumulator'))m.fixed(80,0);
   }
   const loss=Math.min(opening,Number(bytes.readBigInt64LE(m.n+48)>>32n));
   execute(m,opening-loss,0,-loss);log(m,loss);
  },ptr(1),1,id);
 }
 hit(701,80,[[self,12],[other,18],[third,36]]);
 hit(702,17,[[self,12],[other,18]]);
 hit(703,4,[[other,12]]);
 const last=notes.find(r=>r.role==='scale');
 assert.deepEqual(Array.from(last.same_apply_refs),[true,true,true]);
 assert.equal(last.enter.effect.source[1],11);
 assert.equal(last.exit.values[0],String(12n<<32n));
 assert.equal(last.exit.attack,7);
 assert.equal(last.mode.writes_delta,false);
 masked.add('study.scale');hit(704,16,[[other,12]]);masked.clear();
 scale(request(A,8),third,12);
 assert.equal(notes.at(-1).apply,null);
  if(process.argv.includes('--origins')){
   // Same amplifier, different original sources. Counting a break does not
   // turn the amplifier's rate into an intrinsic rate of the mechanism.
   function delayed(active,origin,id){
    const snap=make().link(8,target).link(16,active),m=request(nil,8,0,23,origin);
    target.fixed(64,20);
    run('NoSourceDamage.Execute',[nil,nil,nil,snap],()=>run('apply',[target,m],()=>{
     scale(m,self,12);execute(m,8,0,-12);log(m,12);
    },ptr(1),1,id));
   }
   delayed(effect,nil,705);
   delayed(buff(903,A),A,706);
  }
 assert.equal(context.hpContextDropped,0);
}
if(!scales)assert(!notes.some(r=>Object.hasOwn(r,'extra_bits')));
if(process.argv.includes('--json'))process.stdout.write(JSON.stringify(notes));
else console.log('PASS: '+callbacks.size+' research plans, HP/ES, EP, roles, unowned log and missing data');
