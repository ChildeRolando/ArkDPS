"""Uninstrumented mixed callbacks in the existing actual engine environment."""
from pathlib import Path
import argparse,json
from production_hp_actual_engine_bundle import engine_bundle,ROOT

DISABLE_BUFF_LEAF = 'delete hooks[3].arkdpsBuffLeaf;'


def _atomic_pressure_world(text, *, source_reference=False, hit_evidence=False):
    """Enable the specified v8 profile before the world prepares its metadata."""
    if hit_evidence and not source_reference:
        raise ValueError('per-hit evidence requires the production PC source profile')
    substitutions = (
        ('fixtureOptions:{roundResetMethod:true',
         'fixtureOptions:{shieldExecute:true,researchHpReference:false,roundResetMethod:true'),
        ('globals:{arkdpsNativePcEventLayout:pcLayout}',
         'globals:{arkdpsAtomicHpMain:true,arkdpsAtomicLedgerWire:true,'
         'arkdpsAtomicNominalResult:true,arkdpsNativePcEventLayout:pcLayout}'),
        ('found:setupFound,clock,skillF,mitigationMethods,skillCastStateMethods',
         'found:setupFound,clock,skillF,mitigationMethods,skillCastStateMethods,' +
         ('atomic_shield_copy:atomicShieldCopyMethod!==null,atomic_nominal_result:true'
          if hit_evidence else
          'atomic_shield_copy:atomicHpMain&&atomicShieldCopyMethod!==null,'
          'atomic_nominal_result:atomicNominalResult')),
    )
    if source_reference:
        # The nativeSourceCallbacks fixture delays metadata preparation until
        # the synthetic class graph is ready. The QuickJS shim shares lexical
        # declarations only within its first evaluation, so join those phases.
        substitutions += (
            ('shieldExecute:true,researchHpReference:false,roundResetMethod:true',
             'shieldExecute:true,researchHpReference:false,nativeSourceCallbacks:true,roundResetMethod:true'),
            ('globals:{arkdpsAtomicHpMain:true,arkdpsAtomicLedgerWire:true,',
             ('globals:{arkdpsAtomicHitEvidence:true,' if hit_evidence else 'globals:{') +
             'arkdpsNativeAsyncCapture:true,arkdpsAtomicHpMain:true,arkdpsAtomicLedgerWire:true,'),
            ("const warm=f.mark();assertion.equal(warm.native_autochess_context.status,'available');",
             "const warm=f.mark();assertion.equal(warm.native_autochess_context.status,'available');"
             f"assertion.equal(warm.atomic_hp_settlement_version,{8 if hit_evidence else 5});"
             "assertion.equal(warm.atomic_source_reference_ready,true);"),
            ("""vm.runInContext(source.slice(0, split), context);
    vm.runInContext('probeAdapter.prepareCaptureHook=()=>{};probeAdapter.prepareCaptureMetadata=()=>{};', context);
    vm.runInContext(source.slice(split), context);""",
             """vm.runInContext(source.slice(0, split)+'probeAdapter.prepareCaptureHook=()=>{};probeAdapter.prepareCaptureMetadata=()=>{};'+source.slice(split), context);"""),
        )
    for marker, replacement in substitutions:
        if text.count(marker) != 1:
            raise ValueError(f'Unexpected pressure fixture setup at {marker}')
        text = text.replace(marker, replacement)
    return text


def damage_bundle(source_root=ROOT,options=None,*,disable_buff_leaf=False):
    options=options or {'count':5,'pub_every':1}
    if disable_buff_leaf and not options.get('atomic_pressure'):
        raise ValueError('Buff leaf comparison requires an atomic pressure workload')
    if options.get('source_reference') and not options.get('atomic_pressure'):
        raise ValueError('Source reference requires an atomic pressure workload')
    text=engine_bundle(count=1,source_root=source_root,light=True,
                       ledger_only=bool(options.get('hit_evidence'))).split('\n__ownedSetCallbacks(setter,sourcePrefix,')[0]
    if options.get('shared_store'):
        # The fixture evaluates the producer inside a separate Function. In
        # the PC engine both global scripts see one store class. Loading it
        # twice here isolates #viewCosts and forces exact page sizing even
        # when the real journal has a valid proof for the entire frozen page.
        marker = 'const f=true?__preparedWorld()'
        if text.count(marker) != 1 or (source_root/'event_probe_store.js').read_text(encoding='utf8') not in text:
            raise ValueError('canonical store source is missing')
        text = text.replace(marker, """__files['event_probe_store.js']="'use strict';";
""" + marker)
        marker = 'let publicationCount=0;'
        if text.count(marker) != 1:
            raise ValueError('missing publication journal')
        text = text.replace(marker, """assertion(f.vm.runInContext('ArkdpsEventStore',f.context)===ArkdpsEventStore
 &&ArkdpsEventStore.fitsPage(__arkdpsPublicationJournal.store,[],[],0),'split publication store');
""" + marker)
    if options.get('atomic_pressure'):
        text = _atomic_pressure_world(text, source_reference=options.get('source_reference', False),
                                      hit_evidence=options.get('hit_evidence', False))
        if (options.get('round_mix') or {}).get('skill_start'):
            marker = 'shieldExecute:true,researchHpReference:false,nativeSourceCallbacks:true,'
            if text.count(marker) != 1:
                raise ValueError('Missing owned skill cast setup')
            text = text.replace(marker, 'skillCastState:true,' + marker)
    # The HP helper carries diagnostic counters/timers. Ordinary mixed gates
    # must execute the real callbacks without those measurement wrappers.
    skipped=['if(true){const originalNativeCall=','if(true){const originalArguments=']
    if not options.get('profile'):
        skipped+=['const realStamp=','if(true){const originalScope=']
    text='\n'.join(line for line in text.splitlines() if not any(line.startswith(marker) for marker in skipped) and (options.get('profile') or "f.vm.runInContext('probeAdapter.stampClock=globalThis.observeScope'" not in line))
    if not options.get('profile'):
        wrapper='const sourcePrefix=true?record=>{const start=__monotonicMs();pubActive=true;try{return rawPrefix(record);}finally{pubActive=false;prefixMs+=__monotonicMs()-start;}}:undefined;'
        assert text.count(wrapper)==1
        text=text.replace(wrapper,'const sourcePrefix=rawPrefix;')
    needle='return {context, messages, requests, write, text, managedString, alloc, ptr, clock, callback, unit, modifier,'
    assert text.count(needle)==1
    text=text.replace(needle,'return {ownedMemory:memory,context, messages, requests, write, text, managedString, alloc, ptr, clock, callback, unit, modifier,')
    # The synthetic method addresses are resolved before actual metadata prepare.
    needle="const methods=['readByteArray'";assert text.count(needle)==1
    text=text.replace(needle,"f.installSyntheticMitigation({factories:2,noEvent:true});const methods=['readByteArray'")
    # Fixture adapter methods route every replay read into the actual native lease.
    tail=r'''
for(const name of Object.keys(original).filter(name=>name.startsWith('read'))){const before=original[name];P.prototype[name]=function(...args){return (__arkdpsReplayActive()?NativePointer.prototype[name]:before).apply(this,args);};}
function actorPair(index){
 const uid=301+index*1000;
 const demandSource=f.unit('char_shared',uid),demandTarget=f.unit('enemy_mixed_demand',uid+1);
 for(const actor of [demandSource,demandTarget]){f.write(actor.add(0x148).readPointer(),f.ptr(meta.string_class));f.write(actor.add(0x24),1);f.write(actor.add(0x25),1);f.write(actor.add(0x26),0);f.write(actor.add(0x20),actor===demandSource?1:5);f.write(actor.add(0x40),50n<<32n);f.write(actor.add(0x538),f.roleData[30]);}
 f.write(demandTarget,f.enemyClass);f.write(demandTarget.add(0xb0),attrs);f.write(demandTarget.add(0x360),f.alloc());
 if(index)f.write(demandSource.add(0x10),f.alloc());
 return {source:demandSource,target:demandTarget,uid};
}
const firstPair=actorPair(0),{source:demandSource,target:demandTarget}=firstPair;
const demandMod=f.modifier(demandSource,demandTarget,40,-40,1);f.write(demandMod.add(0x80),80n<<32n);f.write(demandMod.add(0x88),40n<<32n);
const demandAttack=f.alloc();f.write(demandAttack.add(meta.attack_type_offset),1);
const demandBuff=f.alloc(),demandBB=f.alloc(),demandArray=f.alloc(),demandKey=f.managedString('shining_s_2'),demandDynamic=f.managedString('dynamic');
for(const s of [demandKey,demandDynamic])f.write(s,f.ptr(meta.string_class));
f.write(demandBuff,f.buffClass);f.write(demandBuff.add(0x18),demandSource);f.write(demandBuff.add(0x208),demandKey);f.write(demandBuff.add(0x27c),1);f.write(demandBB.add(0x18),1);f.write(demandBB.add(0x10),demandArray);f.write(demandArray.add(0x20),demandDynamic);f.write(demandArray.add(0x28),15);
f.write(demandBuff.add(0x20),301);f.write(demandMod.add(0x18),302);
const demandShieldMod=f.modifier(f.ptr(0),demandTarget,40,0,1);f.write(demandShieldMod.add(0x80),0n);f.write(demandShieldMod.add(0x88),0n);
const methods=f.context.syntheticMitigationPlan;
const hookIds=[0,1,3,5,6,7,8,9,10,11,12,13];
const hooks=[f.callback('ApplyModifier',f.entity),f.callback('OnAfterOutputDamage',f.entity),f.callback('OnTakeDamage',f.unitClass),f.callback('OnTakeDamage',f.buffClass),f.callback('_AssignDynamicVar',f.blockDamage),f.hookAt(methods.outer),f.hookAt(methods.noEvent),f.hookAt(methods.internal),f.hookAt(methods.final),...methods.factories.map(p=>f.hookAt(p)),setter];
const mix=OPTIONS_OBJECT.round_mix;
// Only an unrelated owned member changes. This is never the attacker's
// slot (30), a modifier root, or part of the expected damage amounts.
const memberUpdates=[];
if(OPTIONS_OBJECT.member_changes){
 caps.publication_update_version=1;
 const publish=globalThis.__publishCapturePublication;
 globalThis.__publishCapturePublication=f.context.__publishCapturePublication=graph=>{
  publish(graph);
  memberUpdates.push({revision:graph.revision,retained:graph.chunks.filter(c=>c===null).length});
 };
}
if(mix){hookIds.push(14);hooks.push(dirty);}
if(mix?.recycle){
 hookIds.push(15,16,17);
 hooks.push(f.callback('Born',f.bObject),f.callback('OnRecycle',f.bObject),
  f.callback('_UpdatePlayerSideAndMapLayer',f.enemyClass));
}
if(mix?.skill_start){
 hookIds.push(18,19,20,21);
 hooks.push(f.callback('OnSkillStart',f.character),f.callback('OnSkillFinish',f.character),
  f.callback('OnSkillCastSucceed',f.character),f.callback('OnCastFinish',f.basicSkill));
}
function skillFor(owner){
 if(!mix?.skill_start)return null;
 const activeSkill=f.alloc(),info=f.alloc();
 f.write(activeSkill,f.basicSkill);f.write(info,f.skillData);
 f.write(owner.add(0x3c8),activeSkill);f.write(activeSkill.add(0xa8),owner);
 f.write(activeSkill.add(0xb0),info);f.write(activeSkill.add(0x98),0);
 for(const [offset,value] of [[0x50,'owned_skill'],[0x18,'owned_skill'],[0x10,'Owned Skill']]){
  const label=f.managedString(value);f.write(label,f.ptr(meta.string_class));f.write(info.add(offset),label);
 }
 return activeSkill;
}
const activeSkill=skillFor(demandSource);
const addresses=hooks.map((_,i)=>hookIds[i]===11||hookIds[i]===12?meta.factory_addresses[hookIds[i]-11]:'0x'+(0x9100+i*16).toString(16));
for(let i=0;i<hooks.length;i++){if(hookIds[i]!==13){f.context.demandHook=hooks[i];f.context.demandAddress=f.ptr(addresses[i]);f.vm.runInContext('prepareNativeCaptureHook(demandAddress,demandHook)',f.context);}assertion(hooks[i].arkdpsCaptureContract.complete,'mixed actual contract incomplete '+i);}
const w=(at,value,bytes=8)=>({address:at.toString(),value:'0x'+__arkdpsUnsigned64(BigInt(value)).toString(16),bytes});
const floatBits=value=>{const b=new ArrayBuffer(4),v=new DataView(b);v.setFloat32(0,value,true);return BigInt(v.getUint32(0,true));};
const step=(hook,edge,args=[],result=0n,writes=[])=>({hook:hookIds.indexOf(hook),edge,args:args.map(p=>p.toString()),return_value:'0x'+BigInt.asUintN(64,result).toString(16),writes});
const en=(h,args,ws=[])=>step(h,'entry',args,0n,ws),lv=(h,result=0n,ws=[])=>step(h,'leave',[],result,ws);
const A=[demandTarget,demandMod],O=[demandSource,demandMod],outer=[demandTarget,demandSource,f.ptr(1),f.ptr(0),demandAttack],inner=[demandAttack,f.ptr(0),f.ptr(0),demandTarget],final=[demandAttack];
const reset=[w(demandTarget.add(0x40),50n<<32n),w(demandMod.add(0x48),-40n<<32n)];
const formula=()=>[en(7,outer),en(9,inner),en(10,final),lv(10,80n<<32n),lv(9),lv(7,40n<<32n)];
const settle=(take,outputs=[])=>[en(0,A,reset),en(take,A),en(13,[demandTarget]),lv(13,0n,[w(demandTarget.add(0x40),10n<<32n)]),lv(take),...outputs.flatMap(i=>[en(i,O),lv(i)]),lv(0)];
const routes=[
 [...formula(),...settle(3,[1])],
 [en(8,[demandTarget,demandSource,demandAttack]),en(10,final),lv(10,80n<<32n),lv(8,40n<<32n),...settle(3,[1])],
 [en(5,[demandBuff,demandShieldMod],[w(demandBuff.add(0x18),demandSource.value),w(demandArray.add(0x28),floatBits(15),4)]),en(6,[f.ptr(0),demandBB,demandShieldMod,f.ptr(0),f.ptr(10n<<32n)]),lv(6,0n,[w(demandArray.add(0x28),floatBits(5),4)]),lv(5)],
];
for(const overload of [0,1]){const args=[demandMod,f.ptr(40n<<32n)];if(overload)args.push(f.ptr(60n<<32n));args.push(f.ptr(1),f.ptr(0),demandSource,demandTarget,f.ptr(0),f.ptr(80n<<32n));
 routes.push([en(8,[demandTarget,f.ptr(0),demandAttack]),en(10,final),lv(10,80n<<32n),lv(8,40n<<32n),en(11+overload,args,[w(demandMod.add(0x88),(overload?60n:40n)<<32n)]),lv(11+overload),...settle(3)]);
}
// Independent true parent settlement: a non-player shield produces no legacy
// shield event; its numeric absorption must still certify the enclosing hit.
routes.push([...formula(),en(0,A,[...reset,w(demandMod.add(0x48),-30n<<32n)]),en(3,A),
 en(5,[demandBuff,demandMod],[w(demandBuff.add(0x18),demandTarget.value),w(demandArray.add(0x28),floatBits(15),4)]),
 en(6,[f.ptr(0),demandBB,demandMod,f.ptr(0),f.ptr(10n<<32n)]),lv(6,0n,[w(demandArray.add(0x28),floatBits(5),4)]),lv(5),
 en(13,[demandTarget]),lv(13,0n,[w(demandTarget.add(0x40),20n<<32n)]),lv(3),en(1,O),lv(1),lv(0)]);
if(OPTIONS_OBJECT.atomic_pressure){
 assertion(OPTIONS_OBJECT.callbacks && OPTIONS_OBJECT.route===(mix||OPTIONS_OBJECT.source_conflict?-1:0),'pressure requires actual formula callbacks');
 assertion(meta.atomic_shield_copy && !meta.atomic_shield_total && meta.atomic_nominal_result,'v8 capability 5');
 assertion.equal(hooks[3].arkdpsCaptureContract.buff_identity_demand,1,'Buff identity on demand');
 f.write(demandBuff.add(0xb8),demandBB);f.write(demandBuff.add(0x218),345);
 // Keep every extra Buff pair inside Unit.OnTakeDamage before the HP write.
 const addBuffPairs=(route,pairs)=>{
  assertion(Number.isInteger(pairs)&&pairs>=0&&pairs<=100,'owned Buff pair budget');
  const hp=route.findIndex(step=>step.hook===hookIds.indexOf(13));
  assertion(hp>0 && route[hp-1].hook===hookIds.indexOf(3),'Unit callback must enclose HP');
  route.splice(hp,0,...Array.from({length:pairs},()=>[en(5,[demandBuff,demandMod]),lv(5)]).flat());
 };
 if(!mix)addBuffPairs(routes[0],OPTIONS_OBJECT.buff_pairs);
 else{
  // One owned second of aggregate counts. This is not the observed call order.
  // The unowned result goes through a factory. The later direct formula is
  // authoritative for this hit and must still supply the same nominal bits.
  const amount=f.ptr(40n<<32n);
  const factoryTail=[f.ptr(1),f.ptr(0),demandSource,demandTarget,f.ptr(0),f.ptr(80n<<32n)];
  const factory=[demandMod,amount,...factoryTail],overload=[demandMod,amount,amount,...factoryTail];
  const miss=[demandTarget,demandTarget,f.ptr(0),f.ptr(0),demandAttack];
  const missNoEvent=[demandTarget,demandTarget,demandAttack];
  const attackValue=[en(10,final),lv(10,80n<<32n)];
  routes.length=0;
  for(let i=0;i<mix.apply;i++){
   const quota=rate=>Math.floor((i+1)*rate/mix.apply)-Math.floor(i*rate/mix.apply);
   const hit=[...formula(),...settle(3)];
   addBuffPairs(hit,quota(mix.buff));
   const route=[];
   if(mix.recycle){
    // Already born, not awaiting a tile, no open transaction. Exercise
    // both capture edges without synthesizing a spawn, finish or HP event.
    for(const [hook,rate] of [[15,mix.born],[16,mix.recycle],[17,mix.layer]])
     for(let j=0;j<quota(rate);j++)route.push(en(hook,[demandTarget]),lv(hook));
   }
   if(mix.skill_start){
    for(const [hook,rate] of [[18,mix.skill_start],[20,mix.skill_success],[19,mix.skill_finish],[21,mix.skill_cast]])
     for(let j=0;j<quota(rate);j++)route.push(en(hook,hook===21?[activeSkill,f.ptr(0),f.ptr(0)]:[demandSource]),lv(hook));
   }
   for(let j=1;j<quota(mix.hp);j++)route.push(en(13,[demandTarget]),lv(13));
   // Non-MaxHP notifications do not manufacture a health adjustment.
   for(let j=0;j<quota(mix.dirty);j++)route.push(en(14,[demandTarget,f.ptr(1),f.ptr(0)]),lv(14));
   // A rejected self-target calculation still crosses the full callback
   // boundary. Keep its borrowed attack and NoEvent inside that scope.
   const internal=quota(mix.internal)>1,noEvent=quota(mix.no_event)>1;
   const missed=quota(mix.calculate)>1;
   if(missed)route.push(en(7,miss));
   if(noEvent)route.push(en(8,missNoEvent));
   if(internal)route.push(en(9,inner));
   if(quota(mix.final)>2)route.push(...attackValue);
   if(internal)route.push(lv(9));
   if(quota(mix.internal)>2)route.push(en(9,inner),lv(9));
   if(noEvent)route.push(lv(8));
   if(quota(mix.no_event)>2)route.push(en(8,missNoEvent),lv(8));
   if(missed)route.push(lv(7));
   if(quota(mix.calculate)>2)route.push(en(7,miss),lv(7));
   if(quota(mix.final)>3)route.push(...attackValue);
   route.push(en(8,[demandTarget,f.ptr(0),demandAttack]),...attackValue,lv(8,40n<<32n));
   // The seven-argument wrapper can delegate to its eight-argument overload.
   route.push(en(11,factory,[w(demandMod.add(0x88),40n<<32n)]));
   if(quota(mix.factory)>1)route.push(en(12,overload),lv(12));
   route.push(lv(11));
   if(OPTIONS_OBJECT.member_changes&&(i===0||i===Math.floor(mix.apply/2))){
    // The existing owned producer applies these writes before a hit.
    // Only four bytes, exactly twice in the shared one-second recipe.
    route[0].writes.push(w(f.roleData.at(-1).add(0x6c),i===0?555:194,4));
   }
   routes.push([...route,...hit]);
  }
  // Use the same actors, HP endpoints, callback order and formula bits,
  // rotating real owned objects instead of aliasing one Buff and Modifier.
  // Materialize the recipe before timing. Some steps share their argument
  // or write arrays, so replace each array instead of mutating it in place.
  if(OPTIONS_OBJECT.scatter){
   // The same attack can visit many more distinct Buffs than modifiers.
   // Keep the original allocation and route order when no extra pool is requested.
   // One actor pair per group of hits. Each Modifier keeps its pair for the
   // entire cycle, while a Buff may have a different origin from the attacker.
   const actors=[{...firstPair,skill:activeSkill}];
   for(let i=1;i<(OPTIONS_OBJECT.actor_pool||1);i++){
    const pair=actorPair(i);actors.push({...pair,skill:skillFor(pair.source)});
   }
   let spare;
   const pool=Array.from({length:OPTIONS_OBJECT.buff_pool||OPTIONS_OBJECT.scatter},(_,i)=>{
    let mod,attack,buff,key,blackboard;
    if(i<OPTIONS_OBJECT.scatter){
     const {source,target,uid}=actors[i%actors.length];
     mod=f.modifier(source,target,40,-40,1);
     f.write(mod.add(0x18),uid+1);f.write(mod.add(8),uid);f.write(mod.add(0x80),80n<<32n);f.write(mod.add(0x88),40n<<32n);
     attack=f.alloc();f.write(attack.add(meta.attack_type_offset),1);
     buff=f.alloc();key=f.managedString('shining_s_2');blackboard=f.alloc();
    }else{
     // Each fixture allocation spans two 4 KiB pages. Use both in the
     // extra pool to stay inside the existing 64 MiB owned mapping.
     key=f.managedString('shining_s_2');buff=key.add(0x1000);
     blackboard=spare||f.alloc();spare=spare?null:blackboard.add(0x1000);
    }
    f.write(key,f.ptr(meta.string_class));
    f.write(buff,f.buffClass);f.write(buff.add(0x18),actors[i%actors.length].source);
    f.write(buff.add(0xb8),blackboard);f.write(buff.add(0x208),key);
    f.write(buff.add(0x20),actors[i%actors.length].uid);
    f.write(buff.add(0x218),345+i);f.write(buff.add(0x27c),1);
    return {mod,attack,buff};
   });
   let b=0;
   for(let i=0;i<routes.length;i++){
    const {mod,attack}=pool[i%OPTIONS_OBJECT.scatter],{source,target,skill}=actors[i%actors.length];
    routes[i]=routes[i].map(s=>({...s,
     args:s.args.map(arg=>arg===demandSource.toString()?source.toString():
      arg===demandTarget.toString()?target.toString():
      activeSkill&&arg===activeSkill.toString()?skill.toString():
      arg===demandMod.toString()?mod.toString():
      arg===demandAttack.toString()?attack.toString():
      arg===demandBuff.toString()?pool[b++%pool.length].buff.toString():arg),
     writes:s.writes.map(write=>{
      if(write.address===demandTarget.add(0x40).toString())return {...write,address:target.add(0x40).toString()};
      const offset=BigInt(write.address)-demandMod.value;
      return offset>=0n&&offset<0x98n?{...write,address:mod.add(Number(offset)).toString()}:write;
     })
    }));
   }
  }
 }
}
const hpPadding=OPTIONS_OBJECT.hp_padding??0;assertion(Number.isInteger(hpPadding)&&hpPadding>=0&&hpPadding<=100,'owned HP padding budget');
if(hpPadding)for(const route of routes)route.unshift(...Array.from({length:hpPadding},()=>[en(13,[demandTarget]),lv(13)]).flat());
const sourceConflict=OPTIONS_OBJECT.source_conflict;
if(sourceConflict){
 assertion(OPTIONS_OBJECT.source_reference&&!mix&&OPTIONS_OBJECT.count===3&&OPTIONS_OBJECT.route_count===3,'invalid source control');
 // Three identical hits. Change the cached source UID for one callback edge
 // of the second hit and restore it before the next edge, even at root exit.
 const recipe=routes[0], [hook,edge]=sourceConflict.split('-');
 routes.splice(0,routes.length,...Array.from({length:3},()=>JSON.parse(JSON.stringify(recipe))));
 const index=routes[1].findIndex(s=>s.hook===hookIds.indexOf(hook==='apply'?0:3)&&s.edge===edge);
 assertion(index>=0,'missing source control edge');
 routes[1][index].writes.push(w(demandMod.add(8),302n,4));
 (routes[1][index+1]??routes[2][0]).writes.push(w(demandMod.add(8),301n,4));
}
// Serialize the same owned fixture's explicit cells. Keep scalar Boolean widths.
const blocks=new Map();function demandBlock(at){const base=at&~511n,k=base.toString();if(!blocks.has(k))blocks.set(k,new Uint8Array(512));return [blocks.get(k),Number(at-base)];}
for(const [key,value]of f.ownedMemory){const at=BigInt(key);let bytes;
 if(typeof value==='string'){bytes=new Uint8Array(value.length*2);const v=new DataView(bytes.buffer);for(let i=0;i<value.length;i++)v.setUint16(i*2,value.charCodeAt(i),true);}
 else{const size=typeof value==='bigint'||value&&typeof value.value==='bigint'?8:Number(at%4n)?1:4;bytes=new Uint8Array(size);const v=new DataView(bytes.buffer);if(size===8)v.setBigUint64(0,BigInt.asUintN(64,typeof value==='bigint'?value:value.value),true);else if(size===1)v.setUint8(0,Number(value));else v.setInt32(0,Number(value),true);}
 for(let i=0;i<bytes.length;i++){const [b,off]=demandBlock(at+BigInt(i));b[off]=bytes[i];}
}
for(const [at,value]of memory){const [b,off]=demandBlock(at);b[off]=value;}
const demandRanges=[];for(const [address,bytes]of [...blocks].sort((a,b)=>BigInt(a[0])<BigInt(b[0])?-1:1)){const last=demandRanges.at(-1);if(last&&BigInt(last.address)+BigInt(last.bytes.length)===BigInt(address))last.bytes.push(...bytes);else demandRanges.push({address,bytes:[...bytes]});}
const setup={plans:hooks.map(h=>h.arkdpsCaptureContract),routes,ranges:demandRanges};
const buffLeafAvailable=typeof hooks[3].arkdpsBuffLeaf==='function';
BUFF_LEAF_SWITCH
const buffLeafEnabled=typeof hooks[3].arkdpsBuffLeaf==='function';
let demandJournalMs=0,demandJournalCalls=0;if(OPTIONS_OBJECT.profile){const originalJournal=globalThis.__arkdpsPublishClosedRecord;globalThis.__arkdpsPublishClosedRecord=function(...args){const start=__monotonicMs();try{return originalJournal.apply(this,args);}finally{demandJournalMs+=__monotonicMs()-start;demandJournalCalls++;}};}
__ownedDemandConfigure(JSON.stringify(setup),hooks,sourcePrefix,f.vm.runInContext('__arkdpsRetireCaptureGraphs',f.context));
if(OPTIONS_OBJECT.callbacks && OPTIONS_OBJECT.pub_every<OPTIONS_OBJECT.count){
 __ownedConfigureSampler(JSON.stringify(f.vm.runInContext('nativeSamplingCapturePlan(wireMeta,caps)',f.context)));
}
// Snapshot outside the measured callback interval. The quality helper copies
// nested reasons and samples so the closing state cannot mutate the opening.
const callbackState=()=>f.vm.runInContext('({sequence,epoch,active,captureCallbacks,stacks:stacks.size,activeHooks:activeHooks.size,atomicShieldBuffScopes:atomicShieldBuffScopes.size,...atomicShieldCopyQuality()})',f.context);
const opening=OPTIONS_OBJECT.atomic_pressure?callbackState():null;
// A local consumer. Exercise the real bounded journal, wire serialization,
// served watermark, producer ACK and certificate retirement. Save what was
// delivered so verification never re-reads an acknowledged queue prefix.
// A real consumer does not hold all decoded pages in the probe VM.
// Keep the original heavy harness as a separate pressure control.
const received=[],wireReceipts=OPTIONS_OBJECT.wire_receipts?[]:null,delivery={pages:0,acks:0,through:0};
if(OPTIONS_OBJECT.deliver)globalThis.__ownedDemandDeliver=sequence=>{
 const mark=__arkdpsPublicationRequest({operation:'mark'});
 assertion(!mark.error&&!mark.retry&&mark.sequence===sequence,'unavailable delivery mark');
 const token=mark.native_publication.token;
 let after=delivery.through;
 while(after<sequence){
  const through=Math.min(sequence,after+512);
  const command={operation:'read',publication_token:token,after,through,bounded_read_version:1};
  const wire=JSON.stringify(__arkdpsPublicationRequest(command,true));
  const page=JSON.parse(wire);
  assertion(!page.error&&!page.retry&&page.after===after&&page.through>after&&page.through<=through&&
   page.native_publication.token===token&&page.events.length===page.through-after,'invalid delivery page');
  for(const event of page.events){
   assertion.equal(event.sequence,++after,'non-contiguous delivery');
   if(!wireReceipts)received.push(event);
  }
  if(wireReceipts)wireReceipts.push({wire,token,after:page.after,through:page.through});
  delivery.pages++;
 }
 const ack=__arkdpsPublicationRequest({operation:'ack',sequence});
 assertion(!ack.error&&ack.acknowledged===sequence&&__arkdpsPublicationJournal.acknowledged===sequence,
  'incomplete delivery ACK');
 __arkdpsRetirePublishedPrefix(sequence);
 delivery.acks++;delivery.through=sequence;
};
const before=f.vm.runInContext('sequence',f.context),report=JSON.parse(__ownedDemandRun(OPTIONS));
if(OPTIONS_OBJECT.member_changes)report.member_updates=memberUpdates;
const closing=opening?callbackState():null;
const outcome=f.vm.runInContext('({active,fatal,sequence,events:queue.slice(),mitigation:mitigationDiagnostics(),damage:damageSettlementQuality(),shieldUnknown})',f.context);
if(OPTIONS_OBJECT.deliver){
 if(wireReceipts){
  assertion.equal(wireReceipts.length,delivery.pages);
  for(const record of wireReceipts){
   const page=JSON.parse(record.wire);
   assertion(!page.error&&!page.retry&&page.after===received.length&&page.after===record.after&&
    page.through===record.through&&page.native_publication.token===record.token,'unexpected retained page');
   for(const event of page.events){assertion.equal(event.sequence,received.length+1);received.push(event);}
   assertion.equal(page.through,received.length);
   record.wire=null;
  }
 }
 assertion(!outcome.events.length&&received.length===outcome.sequence,'unacknowledged or missing events');
 outcome.events=received;report.delivery=delivery;
}
if(opening){
 outcome.callback_state={before:opening,after:closing};
 outcome.buff_leaf={available:buffLeafAvailable,enabled:buffLeafEnabled};
}
outcome.events=outcome.events.filter(event=>event.sequence>before);
print(JSON.stringify({kind:'actual_mixed_damage_formula_buff',producer_reader:'capture_read/ReadProcessMemory(GetCurrentProcess)',options:OPTIONS_OBJECT,report,outcome,source_profile:OPTIONS_OBJECT.profile?{scope_ms:scopeMs,scope_inside_publication_ms:scopeInPubMs,prefix_ms:prefixMs,journal_ms:demandJournalMs,journal_calls:demandJournalCalls}:null,scope_fields:scope.fields.length,publication_fields:publication.chunks.reduce((n,c)=>n+c.fields.length,0),excluded:['Game','detours','assembly ingress','IPC','FPS'],initial_sequence:before}));
assertion.equal(report.failure,0,'native transport must remain healthy');assertion.equal(report.fatal,'');assertion.equal(report.producer_error,'');assertion.equal(report.cycles,OPTIONS_OBJECT.count);assertion.equal(report.raw,report.processed);assertion.equal(report.raw,report.closed);assertion.equal(report.raw,report.published,'final publication retained');
assertion.equal(outcome.active,0);assertion.equal(outcome.fatal,null);assertion.equal(outcome.damage.enemy_damage_unknown,!!sourceConflict);assertion.equal(outcome.shieldUnknown,false);
const expected={damage:0,shield:0,factory:0,numeric:0};
if(sourceConflict)expected.damage=2;
else for(let cycle=0;cycle<OPTIONS_OBJECT.count;cycle++){const route=mix?0:OPTIONS_OBJECT.route>=0?OPTIONS_OBJECT.route:cycle%(OPTIONS_OBJECT.route_count??5);if(route===2)expected.shield++;else{expected.damage++;if(route===3||route===4)expected.factory++;if(route===5)expected.numeric++;}}
const damage=outcome.events.filter(e=>e.kind==='damage_settlement'),shield=outcome.events.filter(e=>e.kind==='shield_absorbed');
assertion.equal(damage.length,expected.damage,'nonzero complete damage settlements');assertion.equal(shield.length,expected.shield,'nonzero numeric shield events');
if(OPTIONS_OBJECT.hit_evidence){
 assertion.equal(expected.numeric,0,'ledger workload must carry zero shield');
 for(const event of damage){
  assertion.equal(event.amount,0);
  assertion(!('settlement_complete' in event)&&!('shield_absorbed' in event),'ledger original contains a legacy payout');
 }
 for(const event of outcome.events){
  if(event.kind!=='atomic_hp_commit')continue;
  const ledger=event.proof.atomic_hp_commit,part=ledger.components[0];
  assertion.equal(ledger.version,8);assertion.equal(ledger.frames[0].hp_loss,40);
  assertion.equal(JSON.stringify(ledger.transfers),JSON.stringify([[ledger.root_frame_id,'hp',50,10,null]]));
  assertion.equal(JSON.stringify(ledger.frames[0].hp_span),'[0,1]');
  assertion.equal(JSON.stringify(ledger.frames[0].hp_endpoints),'[50,10]');
  assertion.equal(part.terminal.transfer_index,0);
  assertion.equal(ledger.targets[0].hp_before,50);assertion.equal(ledger.targets[0].hp_after,10);
  assertion.equal(part.nominal.amount,40);assertion.equal(part.hit_accumulator.apply_return_bits,'0');
  assertion.equal(part.version,9);
  assertion.equal(JSON.stringify(part.mitigation),JSON.stringify([String(80n<<32n),String(40n<<32n)]));
 }
}else{
for(const event of damage){const numeric=event.shield_absorbed===10;assertion.equal(event.amount,numeric?30:40);assertion.equal(event.hp_before,50);assertion.equal(event.hp_after,numeric?20:10);assertion.equal(event.nominal_amount,40);assertion.equal(event.settlement_complete,true);assertion.equal(event.mitigation_before,80);assertion.equal(event.mitigation_after,40);}
assertion.equal(damage.filter(event=>event.shield_absorbed===10).length,expected.numeric,'numeric parent absorption certificate');
}
for(const event of shield){assertion.equal(event.amount,10);assertion.equal(event.proof.before,15);assertion.equal(event.proof.after,5);assertion.equal(event.proof.incoming,40);}
const commitCount=OPTIONS_OBJECT.atomic_pressure?expected.damage:0;
if(OPTIONS_OBJECT.atomic_pressure){
 assertion.equal(outcome.events.filter(e=>e.kind==='atomic_hp_commit').length,commitCount);
 const skillCount=mix?.skill_start?['skill_start','skill_success','skill_finish','skill_cast'].reduce(
  (n,k)=>n+Math.floor(OPTIONS_OBJECT.count*mix[k]/mix.apply),0):0;
 assertion.equal(outcome.events.filter(e=>e.kind==='skill_start'||e.kind==='skill_end').length,skillCount);
 assertion.equal(outcome.events.length,damage.length+commitCount+skillCount);
 if(skillCount)assertion.equal(f.vm.runInContext('skillUnknown',f.context),false);
}
const extraFactories=mix?expected.damage:0;
assertion.equal(outcome.mitigation.formula_candidates,expected.damage+extraFactories+(sourceConflict?1:0));assertion.equal(outcome.mitigation.emitted,expected.damage+(OPTIONS_OBJECT.hit_evidence?0:commitCount));assertion.equal(outcome.mitigation.factory_candidates,expected.factory+extraFactories);assertion.equal(outcome.mitigation.factory_emitted,expected.factory);
if(hpPadding)assertion.equal(report.planned_hp_edges,2*hpPadding*OPTIONS_OBJECT.count,'real native planned omissions only');
'''
    if options.get('release_recipe'):
        # Native configure has already copied all routes and ranges and saved
        # their digestible input. No JS callback reads this setup graph.
        marker = "__ownedDemandConfigure(JSON.stringify(setup),hooks,sourcePrefix,f.vm.runInContext('__arkdpsRetireCaptureGraphs',f.context));"
        if tail.count(marker) != 1:
            raise ValueError('missing native recipe handoff')
        tail = tail.replace(marker, marker + '\nroutes.length=0;demandRanges.length=0;blocks.clear();')
    tail = tail.replace('BUFF_LEAF_SWITCH', DISABLE_BUFF_LEAF if disable_buff_leaf else '')
    if options.get('hit_evidence') and 'buff_identity_demand:2' in text:
        marker="buff_identity_demand,1,'Buff identity on demand'"
        assert tail.count(marker)==1
        tail=tail.replace(marker,"buff_identity_demand,2,'Buff identity on demand'")
    if options.get('source_reference'):
        marker = 'const demandAttack=f.alloc();'
        assert tail.count(marker) == 1
        ready = ('globalThis.arkdpsNativeAsyncCapture===true&&!!atomicSourceReferenceClasses'
                 if options.get('hit_evidence') else 'atomicHpCore&&atomicSourceReferenceEnabled()')
        tail = tail.replace(marker, f"""
assertion(meta.source_reference && f.vm.runInContext('{ready}',f.context),'production v8 source mode');
f.write(demandMod.add(8),301);f.write(demandSource.add(0x10),f.alloc());
""" + marker)
        marker = 'const buffLeafAvailable='
        assert tail.count(marker) == 1
        tail = tail.replace(marker, """
for(const i of [0,1,2])for(const phase of ['entry','leave'])for(const role of ['total.source_reference','total.source_getter'])
 assertion.equal(setup.plans[i].fields.filter(v=>v.role===role&&v.phase===phase).length,1,'source proof '+i+' '+phase+' '+role);
""" + marker)
    if 'tick_hits' in options:
        # A schedule can be long. Do not rebuild the options and its array
        # on every reference when constructing a hit or running a callback.
        text += '\nconst __demandOptionsWire=' + json.dumps(json.dumps(options)) + ';\n'
        text += 'const __demandOptions=JSON.parse(__demandOptionsWire);\n'
        return text+tail.replace('OPTIONS_OBJECT','__demandOptions').replace('OPTIONS','__demandOptionsWire')
    return text+tail.replace('OPTIONS_OBJECT',json.dumps(options)).replace('OPTIONS',json.dumps(json.dumps(options)))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source-root',type=Path,default=ROOT);p.add_argument('--output',type=Path,required=True);p.add_argument('--count',type=int,default=5);p.add_argument('--rate',type=int,default=0);p.add_argument('--pause-ms',type=int,default=0);p.add_argument('--route',type=int,default=-1);a=p.parse_args();a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(damage_bundle(a.source_root,{'count':a.count,'rate':a.rate,'pause_ms':a.pause_ms,'route':a.route,'pub_every':100 if a.rate else 1}),encoding='utf-8')
