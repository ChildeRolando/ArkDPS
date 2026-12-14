'use strict';
// Real cold metadata and actual generic Execute dispatch for the audited
// IsBlackboardZero -> BlockDamage action sequence. No certificate is authored.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const filename=path.resolve(__dirname,'event_probe_shield_total_order_fixture.js');
let driver=fs.readFileSync(filename,'utf8');
const metadata=`
  const predicate=totalClass('Torappu.Battle.Action.Nodes.IsBlackboardZero','IsBlackboardZero');
  write(predicate.add(0x18),text(''));totalDeclaring.set(predicate.toString(),nodes);
  write(predicate.add(0x58),totalClasses.ActionNode);
  const blackboard=totalClass('Torappu.Blackboard','Blackboard');write(blackboard.add(0x58),ptr(0));
  for(const [k,fields]of [[predicate,{__Hotfix0_get_allowedSource:0,__Hotfix0_Execute:8}],
   [blackboard,{__Hotfix0_GetFpOrDefault:0xf0,__Hotfix0_TryGetFP:0xb0,__Hotfix0__TryGetNumber:0x160}]]){
   for(const [name,offset]of Object.entries(fields))totalField(k,name,offset);
   const blob=alloc();write(k.add(0xb8),blob);for(let i=0;i<0x200;i+=8)write(blob.add(i),ptr(0));
  }
  totalField(predicate,'_var',0x10,false);totalField(predicate,'_noVarShowWarning',0x18,false);
  totalMethod(predicate,'get_allowedSource',0,0x10ec3b0);totalMethod(predicate,'Execute',3,0x10ec240);
  totalMethod(blackboard,'GetFpOrDefault',3,0x2379e60);totalMethod(blackboard,'TryGetFP',2,0x237a910);
  totalMethod(blackboard,'_TryGetNumber',2,0x237b0b0);
  for(const [slot,rva]of [[4,0x10ec3b0],[5,0x1095430],[6,0x10ec240]]){
   write(predicate.add(0x140+slot*16),ptr(0x1000+rva));write(predicate.add(0x148+slot*16),ptr(0));
  }
  // Model the real Assembly-CSharp metadata index through enumeration, not
  // by mutating the producer's detached class-index diagnostics map.
  classes[classes.indexOf(predicate)]=ptr(0);const nullType=ptr(0);while(classes.length<14150)classes.push(nullType);classes[14150]=predicate;
  if(globals.__predicateFixtureMetadataFault==='missing')classes[14150]=ptr(0);
  if(globals.__predicateFixtureMetadataFault==='method')totalMethod(predicate,'Execute',3,0x10ec241);
`;
const edits=[
 ["function setup({platform='native_pc',main=true,newFlag=true}={}){", "function setup({platform='native_pc',main=true,newFlag=true,predicateMetadataFault=null}={}){"],
 ["arkdpsAtomicShieldTotal:newFlag}}", "arkdpsAtomicShieldTotal:newFlag,__predicateFixtureMetadataFault:predicateMetadataFault}}"],
 ['  const totalArrayClass=klass(\'ActionNode[]\',\'Torappu.Battle.Action\',{});',metadata+"\n  const totalArrayClass=klass('ActionNode[]','Torappu.Battle.Action',{});"],
 [" const h=setup(options),{f,source,target}=h,trace=[];",` let predicateDispatchActive=false;
 const h=setup(options),{f,source,target}=h,trace=[];`],
 ["  if(!(mode==='drop_close'&&label==='execute')){", "  if(!(mode==='drop_close'&&label==='execute')&&!(predicateDispatchActive&&options.predicateFault==='missing_return'&&label==='predicate_dispatch')){"],
 [" const nominal=large?10000000:mode==='multilayer'?100:40;",` const predicateOutcome=options.predicateOutcome??true;
 const sourceType=options.sourceType??1;
 const fault=options.predicateFault??null;
 const knownFaults=[null,'slot4_enter','slot5_enter','slot6_enter','slot4_exit','slot5_exit','slot6_exit',
  'snapshot_enter','snapshot_exit','block_during','bad_return','missing_return','prior_failure','temporary_scope',
  ...['predicate_allowed','predicate_execute','bb_fp','bb_tryfp','bb_number'].flatMap(x=>[x+'_enter',x+'_exit'])];
 assert(knownFaults.includes(fault),'Known predicate fault');
 const executesBlock=predicateOutcome&&(sourceType&63)!==0;
 const nominal=large?10000000:mode==='multilayer'?100:40;`],
 [" const damage=mode==='zero_lethal'||large?30:nominal-amounts.reduce((a,b)=>a+b,0)",
  " const damage=mode==='zero_lethal'||options.lethal===true||large?30:executesBlock?nominal-amounts.reduce((a,b)=>a+b,0):nominal"],
 ["originalHp=mode==='zero_lethal'?30:100", "originalHp=mode==='zero_lethal'||options.lethal===true?30:100"],
 ["if(mode==='zero_lethal'){", "if(mode==='zero_lethal'||options.lethal===true){"],
 ["       const actions=f.alloc();f.write(actions,f.totalArrayClass);f.write(actions.add(0x18),1);f.write(actions.add(0x20),node);",`       const actions=f.alloc(),predicate=f.alloc();f.write(predicate,f.totalClasses.IsBlackboardZero);
       f.write(predicate.add(0x10),f.text('predicate_var'));f.write(predicate.add(0x18),0);
       f.write(bb,f.totalClasses.Blackboard);f.write(bb.add(0x18),2);
       f.write(array.add(0x38),f.text('predicate_var'));f.write(array.add(0x40),predicateOutcome?0:1);
       f.write(actions,f.totalArrayClass);f.write(actions.add(0x18),2);
       f.write(actions.add(0x20),predicate);f.write(actions.add(0x28),node);
       if(options.includePredicate===false){f.write(actions.add(0x18),1);f.write(actions.add(0x20),node);}
       const hotfixes={predicate_allowed:[f.totalClasses.IsBlackboardZero,0],predicate_execute:[f.totalClasses.IsBlackboardZero,8],
        bb_fp:[f.totalClasses.Blackboard,0xf0],bb_tryfp:[f.totalClasses.Blackboard,0xb0],bb_number:[f.totalClasses.Blackboard,0x160]};
       const alter=(phase)=>{
        if(fault&&fault.endsWith('_'+phase)){
         const key=fault.slice(0,-phase.length-1);
         if(hotfixes[key]){const [klass,offset]=hotfixes[key];f.write(klass.add(0xb8).readPointer().add(offset),f.ptr(0x1234));}
         if(key.startsWith('slot'))f.write(f.totalClasses.IsBlackboardZero.add(0x140+Number(key.at(-1))*16),f.ptr(0xdead000));
        }
        if(fault==='snapshot_'+phase)f.write(snapshot.add(0x70),1n);
       };
       alter('enter');
       if(fault==='prior_failure')stock('lua',[f.ptr(1234)]);`],
 ["if(mode==='unknown_action')f.write(actions.add(0x20),f.unit('enemy_unapproved_node',999));", "if(mode==='unknown_action')f.write(actions.add(0x28),f.unit('enemy_unapproved_node',999));"],
 ["        stock('action_util',[actions,f.ptr(1),bb,snapshot],()=>{", "        stock('action_util',[actions,f.ptr(sourceType),bb,snapshot],()=>{"],
 ["         if(dispatch)call(dispatch,'dispatch',[f.ptr(6),node,bb,f.ptr(1),snapshot],work,f.ptr(1));else work();",`         assert(dispatch,'Actual generic Execute dispatch is installed');
         if((sourceType&63)!==0){
          if(options.includePredicate!==false){
           predicateDispatchActive=true;
           call(dispatch,'predicate_dispatch',[f.ptr(6),predicate,bb,f.ptr(sourceType),snapshot],()=>{
            alter('exit');
            if(fault==='block_during')work();
            if(fault==='temporary_scope')f.write(f.center.add(0x3c),2);
           },f.ptr(fault==='bad_return'?2:predicateOutcome?0x123401:0x123400));
           predicateDispatchActive=false;
           if(fault==='temporary_scope')f.write(f.center.add(0x3c),1);
           if(fault==='snapshot_exit')f.write(snapshot.add(0x70),0n);
           for(const [slot,rva]of [[4,0x10ec3b0],[5,0x1095430],[6,0x10ec240]])
            f.write(f.totalClasses.IsBlackboardZero.add(0x140+slot*16),f.ptr(0x1000+rva));
           for(const [klass,offset]of Object.values(hotfixes))f.write(klass.add(0xb8).readPointer().add(offset),f.ptr(0));
          }
          if(predicateOutcome&&fault!=='block_during')call(dispatch,'dispatch',[f.ptr(6),node,bb,f.ptr(sourceType),snapshot],work,f.ptr(0x123401));
         }`],
 ["        },f.ptr(1));\n        if(mode==='recalc_reset'){", "        },f.ptr(executesBlock?0x123401:0x123400));\n        if(mode==='recalc_reset'){"],
 ["    actual_assignment_bits:amounts.map(value=>String(fixed(value)))});", "    actual_assignment_bits:executesBlock?amounts.map(value=>String(fixed(value))):[]});"],
 ["inputs:{nominal,hp:damage,shield:amounts.reduce((a,b)=>a+b,0),terminal:", "inputs:{predicateOutcome,sourceType,executesBlock,predicateFault:fault,predicateMetadataFault:options.predicateMetadataFault??null,includePredicate:options.includePredicate!==false,nominal,hp:damage,shield:executesBlock?amounts.reduce((a,b)=>a+b,0):0,terminal:"],
 ["terminal:mode==='zero_lethal'?'finished':'alive'", "terminal:mode==='zero_lethal'||options.lethal===true?'finished':'alive'"],
 [" return {mode,schedule:", " return {predicate_supported:vm.runInContext('(atomicShieldTotalMethods?.predicateClass??null)!==null',f.context),mode,schedule:"]
];
const insertion=edits.map(([before,after])=>'once('+JSON.stringify(before)+','+JSON.stringify(after)+');').join('\n');
assert.equal(driver.split('const fixture=new Module(filename,module);').length,2);
driver=driver.replace('const fixture=new Module(filename,module);',insertion+'\nconst fixture=new Module(filename,module);');
const fixture=new Module(filename,module);fixture.filename=filename;fixture.paths=module.paths;fixture._compile(driver,filename);
module.exports=fixture.exports;
if(require.main===module)process.stdout.write(JSON.stringify(module.exports.run(process.argv[2]||'mixed',{
 owned:process.argv.includes('--owned')})));
