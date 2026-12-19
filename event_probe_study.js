// Private PC study. Loaded only in explicitly requested research sessions.
// All reads are declared, optional copies in the existing replay transport.
// No credentials, verdicts, event emission, actor cache or payment callbacks.
const arkNativeStudy=(()=>{
 const scales=globalThis.arkdpsStudyNativeScale===true;
 const wanted={
  'Entity.DoApplyModifier':['execute',2,2,3],
  'BattleLogger.LogModifier':['log',1,2,3],
  'EPController.OnElementBreak':['break',1,2,3],
  'BattleLogger.LogEpBreakModifier':['award',2,3,7],
  'EPController._CreateBrokenBuff':['create',2,1,1],
  'Entity.AddBuffById':['effect',4,4,13],
  'NoSourceDamage.Execute':['action',3,4,9],
  'NoSourceDamageNew.Execute':['action',3,4,9],
  'FixedValueDamage.Execute':['action',3,4,9],
  'Buff.AddDerivedBuff':['derive',1,2,3]
 };
 const types=new Map(),stacks=new Map(),methods=[];
 const paths={
  BattleLogger:'Torappu.Battle.BattleLogger',EPController:'Torappu.Battle.Entity.EPController',
  NoSourceDamage:'Torappu.Battle.Action.Nodes.NoSourceDamage',
  NoSourceDamageNew:'Torappu.Battle.Action.Nodes.NoSourceDamageNew',
  Snapshot:'Torappu.Battle.Context.Snapshot',CharAdvancedStats:'Torappu.Battle.BattleLogger.BattleStats.CharAdvancedStats',
  BattleStats:'Torappu.Battle.BattleLogger.BattleStats',
  Projectile:'Torappu.Battle.Projectile',
  FixedValueDamage:'Torappu.Battle.Action.Nodes.FixedValueDamage'
 };
 if(scales){
  paths.DamageScale='Torappu.Battle.Action.Nodes.DamageScale';
  wanted['DamageScale.Execute']=['scale',3,4,13];
 }
 let serial=0;
 const full=(k,depth=0)=>{
  const ns=classNamespace(k);
  if(ns)return ns+'.'+className(k);
  if(depth>=3)return '';
  const owner=api('il2cpp_class_get_declaring_type','pointer',['pointer'])(k);
  return owner.isNull()?'':full(owner,depth+1)+'.'+className(k);
 };
 function consider(k,n){
  if(!Object.prototype.hasOwnProperty.call(paths,n)||full(k)!==paths[n])return;
  if(types.has(n))throw Error('ambiguous study class '+n);
  types.set(n,k);
 }
 function prepare(found){
  if(!probeAdapter.diagnosticObserverAvailable())throw Error('native study requires diagnostic copies');
  for(const n of Object.keys(paths))if(!types.has(n))throw Error('missing study class '+n);
  expectFields(found.Modifier,{'<elementType>k__BackingField':0x88,'<deltaType>k__BackingField':0x74,sharedFlagMask:0x4c});
  if(scales){
   expectFields(found.Modifier,{m_value:64,extraData:96,'<applyWay>k__BackingField':124,'<attackType>k__BackingField':132});
   expectFields(types.get('DamageScale'),{_isOneMinus:48,_isStackable:49,_isValidStackCnt:50,_cachedDeltaValueToBBKey:56});
  }
  expectFields(found.BObject,{'<instanceUid>k__BackingField':0x18,'<side>k__BackingField':0x1c,'<playerSide>k__BackingField':0x20});
  expectFields(found.Entity,{m_es:0x48});
  expectFields(found.Buff,{m_container:16,m_source:24,m_ability:40,m_sourceProjectile:56,m_derivedBuffs:0x270,
   '<key>k__BackingField':0x208,'<instanceUid>k__BackingField':0x218});
  expectFields(found.BuffContainer,{'<owner>k__BackingField':16});
  expectFields(found.Ability,{m_owner:80,'<abilityUniqueId>k__BackingField':128});
  expectFields(types.get('Projectile'),{m_source:0x100});
  expectFields(types.get('EPController'),{m_owner:0x18});
  expectFields(types.get('Snapshot'),{source:0x10,target:0x18,buff:0x20,ability:0x28,modifier:0x30});
  expectFields(types.get('BattleLogger'),{m_stats:0x30});
  expectFields(types.get('BattleStats'),{charAdvancedStats:0x30,totalDamage:0xbc});
  expectFields(types.get('CharAdvancedStats'),{outputEpBreakCnt:0x30});
  for(const [name,[role,count]] of Object.entries(wanted)){
   const [type,method]=name.split('.');
   const address=uniqueMethod(types.get(type)??found[type],method,count);
   if(methods.some(m=>m.address.equals(address)))throw Error('shared study method');
   methods.push({name,role,address});
  }
 }
 // Rare EP break only. Read the native rows at the entry and exit of the
 // counter writer. An absent row is never a fabricated starting value of zero.
 function counters(meta){
  const t=meta.terminal_counter_types;
  if(!t)throw Error('EP observation requires verified stats layout');
  const obj=(path,bytes,children=[],max_visits=1,extra={})=>({kind:'object',pointer_offsets:path,offset:0,bytes,max_visits,children,...extra});
  const list=(element_bytes,max_count,max_visits,children)=>({kind:'array',pointer_offsets:[],offset:0,bytes:0,
   count_offset:24,items_offset:16,data_offset:32,element_bytes,max_count,max_visits,children});
  const array=(n)=>obj([16],32,[],n,{allow_null:true});
  const values=obj([48],32,[array(128),list(4,16,128,[])],128);
  const stat=obj([8],56,[values],128,{gate:'exact',expected_class:t.summary});
  const key={kind:'utf16',pointer_offsets:[0],offset:0,bytes:0,max_visits:128,max_units:110,expected_class:meta.string_class,children:[]};
  const rows=obj([48],32,[array(1),list(16,128,1,[obj([],16,[key,stat],128)])],1,{gate:'exact',expected_class:t.rows});
  const root=obj([],56,[obj([48],56,[rows],1,{gate:'exact',expected_class:t.stats})],1,{gate:'exact',expected_class:t.logger});
  const nodes=[null];
  function fill({children,...node},i){
   const at=nodes.length;nodes[i]={...node,child_begin:at,child_count:children.length};
   nodes.push(...children.map(()=>null));children.forEach((c,j)=>fill(c,at+j));
  }
  fill(root,0);return nodes;
 }
 function plan(name,address,meta){
  const [role,,arg_count,arg_mask]=wanted[name],fields=[];
  const projections=role==='award'?counters(meta):[];
  for(const phase of ['entry','leave']){
   const root=phase==='entry'?'arg':'entry_ref';
   const field=(label,index,path,offset,bytes,extra={})=>fields.push({field_id:fields.length+1,phase,
    name:'study.'+label,role:'study.'+label,root,root_index:index,pointer_offsets:path,offset,bytes,
    kind:'bytes',guard_id:0,guard_side:'none',required:false,...extra});
   const actor=(label,index,path)=>field(label,index,path,16,20);
   const buff=(label,index,path,detail)=>{
    field(label+'Base',index,path,16,detail?52:32);
    field(label+'Info',index,path,0x208,20);
    field(label+'Key',index,[...path,0x208],0,0,{kind:'utf16',expected_class:meta.string_class,max_units:128});
    field(label+'Holder',index,[...path,16],16,8);
    actor(label+'Owner',index,[...path,16,16]);
    actor(label+'Caster',index,[...path,24]);
    if(detail){
     field(label+'Skill',index,[...path,40],80,52);
     actor(label+'Agent',index,[...path,40,80]);
     actor(label+'Projectile',index,[...path,56]);
     field(label+'Launch',index,[...path,56],256,12);
     actor(label+'Launcher',index,[...path,56,256]);
    }
   };
   if(role==='execute'||role==='log'){
    field('modifier',1,[],0,124);
    actor('target',1,[16]);actor('source',1,[0]);actor('original',1,[32]);
    if(role==='execute')field('balances',0,[],64,16);
    else {
     field('stats',0,[],48,8);field('total',0,[48],188,4);
     if(phase==='entry'){
      field('keyRef',1,[0],0x148,8);
      field('key',1,[0,0x148],0,0,{kind:'utf16',expected_class:meta.string_class,max_units:110});
     }
    }
   }else if(role==='break'||role==='create'){
    field('owner',0,[],24,8);actor('target',0,[24]);
   }else if(role==='award'){
    actor('source',1,[]);
    field('actorData',1,[],meta.character_data_offset,8);
    field('actorId',1,[meta.character_data_offset],80,8);
    field('key',1,[meta.character_data_offset,80],0,0,{kind:'utf16',expected_class:meta.string_class,max_units:110});
    field('counts',0,[],0,0,{kind:'projection_tree',projection_root:0});
   }else if(role==='effect'){
    actor('target',0,[]);
    if(phase==='leave'){
     field('buff',0,[],0x208,20,{root:'return_value'});
     field('rootKey',0,[0x208],0,0,{root:'return_value',kind:'utf16',expected_class:meta.string_class,max_units:128});
    }
   }else if(role==='action'){
    field('snapshot',3,[],0,32);
    actor('from',3,[0]);actor('to',3,[8]);buff('active',3,[16],true);
   }else if(role==='scale'){
    // The snapshot is an unboxed value. Its embedded modifier is a copy,
    // not the Apply argument. Only the diagnostic stream receives these.
    field('scale',3,[],0,32+124);
    buff('active',3,[16],false);
    if(phase==='entry'){
     field('scaleMode',0,[],48,16);
     field('scaleCache',0,[56],0,0,{kind:'utf16',expected_class:meta.string_class,max_units:128});
    }
   }else if(role==='derive'){
    buff('parent',0,[],true);buff('child',1,[0],false);
    field('ref',1,[],0,12);field('derived',0,[],0x270,8);
    field('length',0,[0x270],24,8);
   }
  }
  return {schema_version:1,complete:false,raw_collection:'all',name,address:address.toString(),abi:'win64-gp',
   profile:'diagnostic_observer',arg_count,arg_mask,globals:[],fields,projections,
   max_bytes:projections.length?1048576:4096,max_reads:projections.length?65536:64,required_projections:[]};
 }
 // Optional witness reads have no fallback to live state. Cross-callback
 // comparison uses copied numbers or opaque identities, never borrowed data.
 function read(label,body){
  const result=__arkdpsReplayOptional('study.'+label,body);
  return result.available?result.value:null;
 }
 const view=(p,n)=>new DataView(p.readByteArray(n));
 const pointer=(p,i)=>ptr(p.getBigUint64(i,true));
 const uid=(p)=>p?.isNull()?null:p;
 function actor(label,p,cached){
  if(!p)return ['missing'];
  if(p.isNull())return [cached==null||cached===0?'empty':'conflict'];
  return read(label,()=>{
   const v=view(p.add(16),20),id=v.getUint32(8,true);
   if(!id||v.getBigUint64(0,true)===0n||cached!=null&&id!==cached)return ['conflict'];
   return ['ok',id,v.getInt32(12,true),v.getInt32(16,true)];
  })??['missing'];
 }
 // The receiver of an effect, its recorded source and its ability's owner
 // are different roles. A failed optional copy never substitutes a neighbour.
 function evidence(label,p,detail=false){
  if(!uid(p))return null;
  const info=read(label+'Info',()=>view(p.add(0x208),20));
  if(!info)return null;
  const key=pointer(info,0);
  const out={uid:info.getUint32(16,true),key:uid(key)?read(label+'Key',()=>str(key)):null};
  const base=read(label+'Base',()=>view(p.add(16),detail?52:32));
  if(!base)return out;
  const container=pointer(base,0);
  const holder=uid(container)?read(label+'Holder',()=>container.add(16).readPointer()):null;
  out.owner=actor(label+'Owner',holder);
  out.cached=base.getUint32(16,true);
  out.source=actor(label+'Caster',pointer(base,8),out.cached);
  if(detail){
   const projectile=pointer(base,40);
   out.projectile=actor(label+'Projectile',projectile,base.getUint32(48,true));
   if(out.projectile[0]==='ok'){
    const launch=read(label+'Launch',()=>view(projectile.add(256),12));
    out.launcher=launch?actor(label+'Launcher',pointer(launch,0),launch.getUint32(8,true)):['missing'];
   }
   // Ability.instanceUid is its owner's cached UID, not abilityUniqueId.
   const ability=pointer(base,24),cached=base.getUint32(32,true);
   const data=uid(ability)?read(label+'Skill',()=>view(ability.add(80),52)):null;
   out.ability=data?{id:data.getUint32(48,true),owner:actor(label+'Agent',pointer(data,0),data.getUint32(8,true)),
     same_owner:cached>0&&data.getUint32(8,true)===cached}:
     {owner:[uid(ability)?'missing':cached?'conflict':'empty']};
  }
  return out;
 }
 function modifierValues(v,scope,entry){
   const i=x=>v.getInt32(x,true),u=x=>v.getUint32(x,true);
   // Already in this owned unboxed copy. The slot can be inherited or
   // overwritten. It is an observation, never a shield payment.
   if(scales&&scope){
    const raw=v.getBigInt64(80,true).toString();
    if(entry)scope.extra_bits=[raw,null];
    else if(scope.extra_bits)scope.extra_bits[1]=raw;
   }
   return {ids:[0,16,32].map(k=>pointer(v,k)),way:scales?i(108):null,attack:scales?i(116):null,
    values:[v.getBigInt64(48,true).toString(),v.getBigInt64(72,true).toString(),
     i(96),i(100),i(104),i(120),u(60),i(112),u(8),u(24),u(40)]};
 }
 function modifier(p,row,entry){
  return read(row.role==='apply'?'intent':'modifier',()=>modifierValues(view(p,124),
    row.role==='log'?null:row,entry));
 }
 function scaleSample(node,args){
  const r=node.r;
  if(args){
   node.snapshot=args[3];
   r.source_type=args[2].toInt32();
   r.mode=read('scaleMode',()=>{
    const mode=view(node.receiver.add(48),16),key=pointer(mode,8);
    const cache=key.isNull()?'':read('scaleCache',()=>str(key));
    return {one_minus:mode.getUint8(0),stackable:mode.getUint8(1),valid_stacks:mode.getUint8(2),
     writes_delta:typeof cache==='string'?cache.length>0:null};
   });
  }
  const v=read('scale',()=>view(node.snapshot,156));
  if(!v)return null;
  const m=modifierValues(new DataView(v.buffer,v.byteOffset+32,124),r,!!args);
  const active=pointer(v,16);
  if(args){
   node.ids=m.ids;node.active=active;
  }else{
   r.same_refs=m.ids.map((p,i)=>!!node.ids&&p.equals(node.ids[i]));
   r.same_effect=!!node.active&&active.equals(node.active)&&!active.isNull();
  }
  return {values:m.values,way:m.way,attack:m.attack,effect:evidence('active',active)};
 }
 function counter(logger,key,element){
  if(!key||element<1||element>16)return null;
  return read('counts',()=>{
   const stats=logger.add(48).readPointer(),rows=stats.add(48).readPointer();
   const n=rows.add(24).readS32(),items=rows.add(16).readPointer();
   if(n<0||n>128||n>0&&items.isNull())return null;
   let found=null;
   for(let i=0;i<n;i++){
    const pair=items.add(32+i*16);
    if(str(pair.readPointer())!==key)continue;
    if(found)return null;
    const row=pair.add(8).readPointer(),list=row.add(48).readPointer();
    const length=list.add(24).readS32(),array=list.add(16).readPointer();
    if(length<element||length>16||array.isNull())return null;
    const value=array.add(32+4*(element-1)).readS32();
    if(value<0)return null;
    found={row,stats,value};
   }
   return found;
  });
 }
 function sample(node,args,result){
  const r=node.r,role=r.role,entry=args!==null,p=node.receiver;
  if(role==='scale')return scaleSample(node,args);
  if(role==='apply'||role==='execute'||role==='log'){
   const m=modifier(node.mod,r,entry);
   if(!m)return null;
   if(entry){node.ids=m.ids;node.request=m.values;}
   else r.same_refs=m.ids.map((v,i)=>!!node.ids&&v.equals(node.ids[i]));
   if(m.values[2]!==0&&m.values[2]!==5)return null;
   const [s,t,o]=m.ids;
   if(role==='apply'){
    if(entry)r.receiver=p.equals(t);
    if(scales){
     if(entry){r.way=m.way;r.attack=m.attack;}
     else r.route_stable=m.way===r.way&&m.attack===r.attack;
    }
    return m.values;
   }
   const a={values:m.values,source:actor('source',s,m.values[8]),
            target:actor('target',t,m.values[9]),original:actor('original',o,m.values[10])};
   if(role==='execute'){
    a.receiver=t.equals(p);
    a.balances=read('balances',()=>{
     const v=view(p.add(64),16);return [v.getBigInt64(0,true).toString(),v.getBigInt64(8,true).toString()];
    });
   }else{
    if(entry&&a.source[0]==='ok'){
     const q=read('keyRef',()=>s.add(0x148).readPointer());
     r.entity_key=uid(q)?read('key',()=>str(q)):null;
    }
    const stats=read('stats',()=>p.add(48).readPointer());
    if(entry)node.stats=stats;
    else r.same_stats=!!uid(stats)&&!!node.stats&&stats.equals(node.stats);
    a.global=uid(stats)?read('total',()=>stats.add(188).readFloat()):null;
   }
   return a;
  }
  if(role==='break'||role==='create'){
   if(entry&&role==='break')r.element=args[1].toInt32();
   const owner=read('owner',()=>p.add(24).readPointer());
   return actor('target',owner);
  }
  if(role==='award'){
   if(entry){node.character=args[1];r.element=args[2].toInt32();}
   const c=node.character,s=actor('source',c);
   const data=s[0]==='ok'?read('actorData',()=>c.add(nativeCaptureMetadata.character_data_offset).readPointer()):null;
   const ref=uid(data)?read('actorId',()=>data.add(80).readPointer()):null;
   const key=uid(ref)?read('key',()=>str(ref)):null;
   const counts=counter(p,key,r.element);
   if(entry)node.counts=counts;
   else r.same_row=!!counts&&!!node.counts&&node.counts.row.equals(counts.row)&&node.counts.stats.equals(counts.stats);
   return {actor:s,key,count:counts?.value??null};
  }
  if(role==='effect'){
   if(entry){r.source_empty=args[2].isNull();r.ability_empty=args[3].isNull();}
   else{
    const info=uid(result)?read('buff',()=>view(result.add(0x208),20)):null;
    const key=info?pointer(info,0):null;
    r.buff=info?.getUint32(16,true)??null;
    r.key=uid(key)?read('rootKey',()=>str(key)):null;
   }
   return actor('target',p);
  }
  if(role==='derive'){
   if(entry)node.ref=args[1];
   const ref=read('ref',()=>view(node.ref,12));
   const list=read('derived',()=>p.add(0x270).readPointer());
   const length=uid(list)?read('length',()=>[list.add(24).readS32(),list.add(28).readS32()]):
    list?[0,0]:null;
   if(entry)node.list=list;
   else r.same_list=!!list&&!!node.list&&(node.list.isNull()||node.list.equals(list));
   return {parent_buff:evidence('parent',p,true),child_buff:ref?evidence('child',pointer(ref,0)):null,
    cached:ref?.getUint32(8,true)??null,length};
  }
  if(entry)node.snapshot=args[3];
  const v=read('snapshot',()=>view(node.snapshot,32));
  if(!v)return null;
  const effect=evidence('active',pointer(v,16),true);
  return {source:actor('from',pointer(v,0)),target:actor('to',pointer(v,8)),
    buff:effect?.uid??null,effect,ability_empty:pointer(v,24).isNull()};
 }
 function enter(scope,role,args,name){
  const thread=scope.threadId;
  let stack=stacks.get(thread);
  if(!stack){stack=[];stacks.set(thread,stack);}
  const parent=stack.at(-1);
  if(role==='effect'&&!stack.some(x=>x.r.role==='create')){
   if(!stack.length)stacks.delete(thread);
   return;
  }
  const r={kind:'native_settlement_study',version:1,id:++serial,role,thread,parent:parent?.r.id??null};
  const node=scope.nativeStudy={r,receiver:args[0]};
  stack.push(node);
  if(role==='action'||role==='scale')r.method=name;
  if(role==='execute'||role==='log'||role==='apply'||role==='scale'){
   if(role!=='scale')node.mod=args[1];
   if(role!=='apply'){
    let a=null;
    for(let i=stack.length-2;i>=0;i--)if(stack[i].r.role==='apply'){a=stack[i];break;}
    r.apply=a?.r.id??null;
    if(role!=='scale')r.same_request=!!a?.mod&&a.mod.equals(node.mod);
    node.applyIds=a?.ids;
   }
  }
  r.enter=sample(node,args,null);
  if(node.applyIds&&node.ids)r.same_apply_refs=node.ids.map((v,i)=>v.equals(node.applyIds[i]));
 }
 function leave(scope,result){
  const node=scope.nativeStudy;if(!node)return;
  const r=node.r,stack=stacks.get(r.thread);
  if(stack?.pop()!==node){stacks.delete(r.thread);throw Error('study scope mismatch');}
  if(!stack.length)stacks.delete(r.thread);
  r.end=++serial;
  r.exit=sample(node,null,result);
  if(node.request&&![0,5].includes(node.request[2])&&!r.exit&&!node.child)return;
  if(r.role==='apply'||r.role==='execute'||r.role==='scale'){
   const value=result.toInt32()&255;
   r.completed=value<=1?value:null;
   if(r.role==='apply'){
    r.frame=scope.when?.frame??null;
    r.frame_id=scope.atomicFrameId??null; // C8 cross-reference only
   }
  }
  if(stack.length)stack.at(-1).child=true;
  recordHpContext(r);
 }
 function open(scope,args,role='apply',name){
  try{enter(scope,role,args,name);}catch(_){hpContextDropped++;}
 }
 function close(scope,result){
  try{leave(scope,result);}catch(_){hpContextDropped++;}
 }
 function install(){
  for(const {address,name,role} of methods){
   hooks.push(registerProbeHook(address,{arkdpsName:name,
    onEnter(args){open(this,args,role,name);},onLeave(result){close(this,result);}}));
  }
 }
 function stop(){
  // The owner has quiesced before the stop reply is issued. Capture no
  // second copy of an unacknowledged business range or partial call stack.
  if(stacks.size||eventStore.acknowledged!==sequence||eventStore.retainedFloor!==sequence||
     eventStore.readThrough!==sequence||!damageSettlementScope||hpContextDropped)return null;
  const tail=eventStore.retainedContextSnapshot({maxContexts:64,maxBytes:128*1024,
   select:note=>note.kind==='native_settlement_study'});
  return {scope:damageSettlementScope,last_edge:serial,tail};
 }
 return {consider,prepare,observer:n=>Object.prototype.hasOwnProperty.call(wanted,n),plan,install,open,close,stop};
})();
