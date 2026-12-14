'use strict';
// Actual audited array order is Block -> IsZero -> Finish -> optional suffix.
// Extend cold stand-in metadata and native callback inputs, never certificates.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const filename=path.resolve(__dirname,'event_probe_shield_total_order_fixture.js');
let driver=fs.readFileSync(filename,'utf8');
const metadata=`
  const actionRows=[
   ['IsBlackboardZero',14150,0x10ec3b0,0x10ec240,0],
   ['FinishBuff',14273,0x10fedf0,0x10fecc0,0],
   ['SwitchMode',14411,0x111ab60,0x111a940,0],
   ['CreateEffect',14423,0x1110ce0,0x1110490,0x18],
   ['FinishBuffsById',14275,0x10ff980,0x10ff690,0],
   ['SetSharedFlag',14813,0x11c48e0,0x11c47c0,0]
  ];
  for(const [name,index,allowed,execute,gate]of actionRows){
   const klass=totalClass('Torappu.Battle.Action.Nodes.'+name,name);
   write(klass.add(0x18),text(''));totalDeclaring.set(klass.toString(),nodes);write(klass.add(0x58),totalClasses.ActionNode);
   totalField(klass,'__Hotfix0_get_allowedSource',gate);
   if(name==='IsBlackboardZero'||name==='SetSharedFlag')totalField(klass,'__Hotfix0_Execute',8);
   const blob=alloc();write(klass.add(0xb8),blob);for(let i=0;i<0x200;i+=8)write(blob.add(i),ptr(0));
   totalMethod(klass,'get_allowedSource',0,allowed);totalMethod(klass,'Execute',3,execute);
   for(const [slot,rva]of [[4,allowed],[5,0x1095430],[6,execute]]){
    write(klass.add(0x140+slot*16),ptr(0x1000+rva));write(klass.add(0x148+slot*16),ptr(0));
   }
   classes[classes.indexOf(klass)]=ptr(0);while(classes.length<=index)classes.push(ptr(0));classes[index]=klass;
  }
  totalField(totalClasses.IsBlackboardZero,'_var',0x10,false);
  totalField(totalClasses.IsBlackboardZero,'_noVarShowWarning',0x18,false);
  totalField(totalClasses.SetSharedFlag,'_sharedFlagIndex',0x10,false);
  for(const [name,offset]of [['__Hotfix0_SetSharedFlag',0x1d0],['__Hotfix1_SetSharedFlag',0x1d8]])totalField(modifierClass,name,offset);
  totalMethod(modifierClass,'SetSharedFlag',1,0x953b20);
  {const meta=methodTables.get(modifierClass.toString()),row=alloc();meta.records.push(row);
   write(row,ptr(0x1000+0x953c30));write(row.add(0x18),text('SetSharedFlag'));write(row.add(0x20),modifierClass);methods.set(row.toString(),1);
   meta.records.forEach((m,i)=>write(meta.table.add(i*8),m));write(modifierClass.add(0x120),meta.records.length);}
  const blackboard=totalClass('Torappu.Blackboard','Blackboard');write(blackboard.add(0x58),ptr(0));
  for(const [name,offset]of Object.entries({__Hotfix0_GetFpOrDefault:0xf0,__Hotfix0_TryGetFP:0xb0,__Hotfix0__TryGetNumber:0x160}))totalField(blackboard,name,offset);
  const bbblob=alloc();write(blackboard.add(0xb8),bbblob);for(let i=0;i<0x200;i+=8)write(bbblob.add(i),ptr(0));
  for(const [name,argc,rva]of [['GetFpOrDefault',3,0x2379e60],['TryGetFP',2,0x237a910],['_TryGetNumber',2,0x237b0b0]])totalMethod(blackboard,name,argc,rva);
  classes[classes.indexOf(blockDamage)]=ptr(0);classes[14516]=blockDamage;
`;
const edits=[
 ["  const totalArrayClass=klass('ActionNode[]','Torappu.Battle.Action',{});",metadata+"\n  const totalArrayClass=klass('ActionNode[]','Torappu.Battle.Action',{});"],
 [" const h=setup(options),{f,source,target}=h,trace=[];",` const arrayKind=options.arrayKind??'finish';
 assert(['finish','switch_effect','finishbyid_effect','block_only'].includes(arrayKind));
 const sourceType=options.sourceType??1,predicateOutcome=options.predicateOutcome??false;
 const executesBlock=((sourceType>>>0)&63)===(sourceType>>>0);
 const fault=options.arrayFault??null;
 const h=setup(options),{f,source,target}=h,trace=[];
 let actionPhase=null;`],
 ["  if(!(mode==='drop_close'&&label==='execute')){", "  if(!(mode==='drop_close'&&label==='execute')&&!(fault==='missing_action_return'&&label==='action_util'&&actionPhase==='array')&&!(options.setFlagFault==='missing_return'&&label==='set_flag_dispatch')){"],
 [" const damage=mode==='zero_lethal'||large?30:nominal-amounts.reduce((a,b)=>a+b,0)",
  " const damage=mode==='zero_lethal'||options.lethal===true||large?30:executesBlock?nominal-amounts.reduce((a,b)=>a+b,0):nominal"],
 ["originalHp=mode==='zero_lethal'?30:100","originalHp=mode==='zero_lethal'||options.lethal===true?30:100"],
 ["if(mode==='zero_lethal'){","if(mode==='zero_lethal'||options.lethal===true){"],
 ["       const resource=large?10000000:50;","       const resource=large?10000000:predicateOutcome?absorbed:50;"],
 ["       const actions=f.alloc();f.write(actions,f.totalArrayClass);f.write(actions.add(0x18),1);f.write(actions.add(0x20),node);",`       const actions=f.alloc(),predicate=f.alloc();f.write(predicate,f.totalClasses.IsBlackboardZero);
       f.write(predicate.add(0x10),f.text('dynamic'));f.write(predicate.add(0x18),0);f.write(bb,f.totalClasses.Blackboard);
       const names=options.singleSuffix?[options.singleSuffix]:arrayKind==='block_only'?[]:['FinishBuff',...(arrayKind==='switch_effect'?['SwitchMode','CreateEffect']:arrayKind==='finishbyid_effect'?['FinishBuffsById','CreateEffect']:[])];
       assert(names.every(name=>['FinishBuff','SwitchMode','CreateEffect','FinishBuffsById'].includes(name)));
       const firstAllowed=names[0]==='FinishBuff'?1:63;
       const suffix=names.map(name=>{const value=f.alloc();f.write(value,f.totalClasses[name]);return value;});
       const allnodes=arrayKind==='block_only'?[node]:[node,predicate,...suffix];f.write(actions,f.totalArrayClass);f.write(actions.add(8),f.ptr(0));f.write(actions.add(0x10),f.ptr(0));
       f.write(actions.add(0x18),allnodes.length);allnodes.forEach((value,j)=>f.write(actions.add(0x20+j*8),value));
       const suffixClass=f.totalClasses[options.faultClass??names.at(-1)];
       const mutateSuffix=phase=>{
        if(fault==='suffix_allowed_'+phase)f.write(suffixClass.add(0xb8).readPointer().add((options.faultClass??names.at(-1))==='CreateEffect'?0x18:0),f.ptr(0x1234));
        for(const slot of [4,5,6])if(fault==='suffix_slot'+slot+'_'+phase)f.write(suffixClass.add(0x140+slot*16),f.ptr(0xdead000));
       };
       mutateSuffix('enter');
       if(fault==='prior_failure')stock('lua',[f.ptr(1234)]);`],
 ["        stock('action_util',[actions,f.ptr(1),bb,snapshot],()=>{","        stock('action_util',[actions,f.ptr(sourceType),bb,snapshot],()=>{"],
 ["const work=()=>call(execute,'execute',[node,bb,f.ptr(1),snapshot]","const work=()=>call(execute,'execute',[node,bb,f.ptr(sourceType),snapshot]"],
 ["         if(dispatch)call(dispatch,'dispatch',[f.ptr(6),node,bb,f.ptr(1),snapshot],work,f.ptr(1));else work();",`         assert(dispatch,'Real generic slot6 dispatch installed');actionPhase='array';
         const allowed=(value,mask)=>trace.push({event:'native_getter',label:'allowed_source',node:value.toString(),mask});
         allowed(node,63);
         if(executesBlock){
          trace.push({event:'native_check_execute',label:'block_condition',previous:true,result:true});
          if(fault==='dispatch_order')call(dispatch,'predicate_early',[f.ptr(6),predicate,bb,f.ptr(sourceType),snapshot],()=>{},f.ptr(0));
          call(dispatch,'block_dispatch',[f.ptr(6),node,bb,f.ptr(sourceType),snapshot],work,f.ptr(0x123401));
          if(arrayKind!=='block_only'){
          allowed(predicate,63);trace.push({event:'native_check_execute',label:'predicate_condition',previous:true,result:true});
          let actualPredicate=predicate,actualBB=bb,actualSource=sourceType;
          if(fault==='node_substitution'){actualPredicate=f.alloc();f.write(actualPredicate,f.totalClasses.IsBlackboardZero);}
          if(fault==='wrong_bb'){actualBB=f.alloc();f.write(actualBB,f.totalClasses.Blackboard);}
          if(fault==='wrong_source')actualSource=sourceType===1?0:1;
          if(fault!=='missing_predicate')call(dispatch,'predicate_dispatch',[f.ptr(6),actualPredicate,actualBB,f.ptr(actualSource),snapshot],()=>{
           if(fault==='snapshot_changed')f.write(snapshot.add(0x70),total+1n);
          },f.ptr(fault==='predicate_nonbool'?2:predicateOutcome?0x123401:0x123400));
          if(fault==='snapshot_changed')f.write(snapshot.add(0x70),total);
          if(fault==='duplicate_predicate')call(dispatch,'predicate_duplicate',[f.ptr(6),predicate,bb,f.ptr(sourceType),snapshot],()=>{},f.ptr(0));
          allowed(suffix[0],firstAllowed);
          if(((sourceType>>>0)&firstAllowed)!==(sourceType>>>0))trace.push({event:'native_error_path',label:'allowed_mismatch',node:suffix[0].toString()});
          else{
           trace.push({event:'native_check_execute',label:'finish_condition',previous:predicateOutcome,result:predicateOutcome});
           if(predicateOutcome||fault==='false_then_dispatch')call(dispatch,'suffix_dispatch',[f.ptr(6),suffix[0],bb,f.ptr(sourceType),snapshot],()=>{},f.ptr(0x123401));
          }
          }
         }else trace.push({event:'native_error_path',label:'allowed_mismatch',node:node.toString()});
         mutateSuffix('exit');
         if(fault==='header_changed')f.write(actions.add(8),f.ptr(0x1234));
         if(fault==='count_changed')f.write(actions.add(0x18),allnodes.length-1);
         if(fault==='array_reordered')f.write(actions.add(0x20),predicate);
         if(fault==='node_changed'){const substitute=f.alloc();f.write(substitute,f.totalClasses[names.at(-1)]);f.write(actions.add(0x20+(allnodes.length-1)*8),substitute);}`],
 ["        },f.ptr(1));\n        if(mode==='recalc_reset'){","        },f.ptr(fault==='return_nonbool'?2:fault==='return_true'?0x123401:executesBlock&&(arrayKind==='block_only'||predicateOutcome&&((sourceType>>>0)&firstAllowed)===(sourceType>>>0))?0x123401:0x123400));actionPhase=null;\n        if(mode==='recalc_reset'){"],
 ["    actual_assignment_bits:amounts.map(value=>String(fixed(value)))});","    actual_assignment_bits:executesBlock?amounts.map(value=>String(fixed(value))):[]});"],
 ["inputs:{nominal,hp:damage,shield:amounts.reduce((a,b)=>a+b,0),terminal:","inputs:{arrayKind,sourceType,predicateOutcome,executesBlock,arrayFault:fault,nominal,hp:damage,shield:executesBlock?amounts.reduce((a,b)=>a+b,0):0,terminal:"],
 ["terminal:mode==='zero_lethal'?'finished':'alive'","terminal:mode==='zero_lethal'||options.lethal===true?'finished':'alive'"]
];
edits.push(
 ["  call(apply,'apply',[target,modifier,f.ptr(0)],()=>{",`  const setFlagHelper=(position,boundBuff=null)=>{
   if(options.setFlagPosition!==position)return;
   const helperFault=options.setFlagFault??null,index=options.setFlagIndex??31;
   const flags=(options.setFlagInitial??0x80000000)>>>0,carry=BigInt(options.setFlagCarryBits??String(fixed(7)));
   const actions=f.alloc(),snapshot=f.alloc(),node=f.alloc(),bb=f.alloc();
   f.write(actions,f.totalArrayClass);f.write(actions.add(8),f.ptr(0));f.write(actions.add(0x10),f.ptr(0));f.write(actions.add(0x18),1);f.write(actions.add(0x20),node);
   f.write(node,f.totalClasses.SetSharedFlag);f.write(node.add(0x10),index);f.write(node.add(0x11),index>>>8);
   f.write(bb,f.totalClasses.Blackboard);f.write(bb.add(0x18),0);f.write(bb.add(0x10),f.ptr(0));
   f.write(snapshot.add(0x10),boundBuff??f.ptr(0));setModifier(snapshot.add(0x20),remaining,carry);zeroFlags(snapshot.add(0x20));f.write(snapshot.add(0x5c),flags);
   const gates={node_allowed:[f.totalClasses.SetSharedFlag,0],node_execute:[f.totalClasses.SetSharedFlag,8],
    modifier_int:[f.totalClasses.Modifier,0x1d0],modifier_ushort:[f.totalClasses.Modifier,0x1d8]};
   const alter=phase=>{
    for(const [key,[klass,offset]]of Object.entries(gates))if(helperFault===key+'_'+phase)f.write(klass.add(0xb8).readPointer().add(offset),f.ptr(0x1234));
    for(const slot of [4,5,6])if(helperFault==='slot'+slot+'_'+phase)f.write(f.totalClasses.SetSharedFlag.add(0x140+slot*16),f.ptr(0xdead000));
   };
   if(helperFault==='prior_failure')stock('lua',[f.ptr(1234)]);
   if(helperFault==='multiple'){f.write(actions.add(0x18),2);f.write(actions.add(0x28),node);}
   alter('enter');actionPhase='helper';
   stock('action_util',[actions,f.ptr(options.setFlagSourceType??1),bb,snapshot],()=>{
    const dispatch=f.hookAt(f.ptr(0x1000+0x4bc60)),sourceType=(options.setFlagSourceType??1)>>>0;
    trace.push({event:'native_getter',label:'set_flag_allowed',mask:63,node:node.toString()});
    if((sourceType&63)===sourceType&&helperFault!=='missing_dispatch'){
     call(dispatch,'set_flag_dispatch',[f.ptr(6),node,bb,f.ptr(sourceType),snapshot],()=>{
      const expected=(flags|(1<<(index&31)))>>>0;
      f.write(snapshot.add(0x5c),helperFault==='wrong_flags'?flags^1:expected);
      if(helperFault==='raw_changed')f.write(snapshot.add(0x70),carry+1n);
      if(helperFault==='original_flags')f.write(modifier.add(0x3c),1);
      alter('exit');
     },f.ptr(helperFault==='nonbool'?2:helperFault==='false_return'?0:0x123401));
    }else if((sourceType&63)!==sourceType)trace.push({event:'native_error_path',label:'set_flag_allowed_mismatch'});
    if(helperFault==='header_changed')f.write(actions.add(8),f.ptr(0x1234));
    trace.push({event:'native_set_flag',label:'set_flag_inputs',position,index,flags,carry_bits:String(carry),
     after_flags:snapshot.add(0x5c).readU32(),after_bits:String(snapshot.add(0x70).readS64()),original_flags:modifier.add(0x3c).readU32()});
   },f.ptr(helperFault==='outer_false'||(((options.setFlagSourceType??1)>>>0)&63)!==((options.setFlagSourceType??1)>>>0)?0:helperFault==='outer_nonbool'?2:0x123401));
   actionPhase=null;
  };
  call(apply,'apply',[target,modifier,f.ptr(0)],()=>{`],
 ["   stock('unit',[target,modifier,f.ptr(0)],()=>{","   setFlagHelper('before');\n   stock('unit',[target,modifier,f.ptr(0)],()=>{"],
 ["       call(buffHook,'buff',[buff,modifier],()=>{","       call(buffHook,'buff',[buff,modifier],()=>{\n        setFlagHelper('bound',buff);"],
 ["   // Apply's own post-Unit cancellation check is not the Unit tail getter.","   setFlagHelper('after');\n   // Apply's own post-Unit cancellation check is not the Unit tail getter."]
);
const insertion=edits.map(([before,after])=>'once('+JSON.stringify(before)+','+JSON.stringify(after)+');').join('\n');
assert.equal(driver.split('const fixture=new Module(filename,module);').length,2);
driver=driver.replace('const fixture=new Module(filename,module);',insertion+'\nconst fixture=new Module(filename,module);');
const fixture=new Module(filename,module);fixture.filename=filename;fixture.paths=module.paths;fixture._compile(driver,filename);
module.exports=fixture.exports;
// Extra regression input: IsZero false stops before Block, but the native
// loop still reads Block.allowedSource before testing previous=false.
module.exports.runBlockGuard=(phase,options={})=>{
 const predicateFile=path.resolve(__dirname,'event_probe_shield_total_predicate_fixture.js');
 let source=fs.readFileSync(predicateFile,'utf8');
 const extra=[
  ["if(fault==='prior_failure')stock('lua',[f.ptr(1234)]);","if(fault==='prior_failure')stock('lua',[f.ptr(1234)]);\n       if(options.blockAllowedFault==='enter')f.write(f.blockDamage.add(0xb8).readPointer(),f.ptr(0x1234));"],
  ["alter('exit');","alter('exit');if(options.blockAllowedFault==='exit')f.write(f.blockDamage.add(0xb8).readPointer(),f.ptr(0x1234));"]
 ];
 const point='const insertion=edits.map';assert.equal(source.split(point).length,2);
 source=source.replace(point,'edits.push(...'+JSON.stringify(extra)+');\n'+point);
 const patched=new Module(predicateFile,module);patched.filename=predicateFile;patched.paths=module.paths;patched._compile(source,predicateFile);
 return patched.exports.run('mixed',{...options,predicateOutcome:false,blockAllowedFault:phase});
};
if(require.main===module)process.stdout.write(JSON.stringify(module.exports.run(process.argv[2]||'mixed',{
 owned:process.argv.includes('--owned'),arrayKind:process.argv[3]??'finish'})));
