'use strict';
const fs=require('fs'),path=require('path'),Module=require('module'),assert=require('assert/strict');
const filename=path.resolve('tests/event_probe_autochess_round_start_fixture.js');
const original=fs.readFileSync(filename,'utf8');const cut=original.indexOf("for (const platform of ['native_pc', 'mumu'])");
const m=new Module(filename,module);m.filename=filename;m.paths=Module._nodeModulePaths(path.dirname(filename));m._compile(original.slice(0,cut)+'\nmodule.exports={fixture,capture};',filename);
const {fixture,capture}=m.exports,results=[];
for(const platform of ['native_pc','mumu'])for(const fault of [null,'source_uid','source_instance','source_class','source_pointer','source_data','source_cid','scope','clock']){
 const f=fixture(platform);capture(f);f.clock(30,1n<<32n);
 const source=f.unit('char_shared',11),data=source.add(0x538).readPointer();f.write(data.add(0x6c),101);
 const target=f.unit('enemy_1007_slime',12);f.write(target.add(0x40),10n<<32n);
 const mod=f.modifier(source,target,10,0,1),apply=f.callback('ApplyModifier',f.entity),call={threadId:1};
 apply.onEnter.call(call,[target,mod,f.ptr(0)]);
 const take=f.callback('OnTakeDamage',f.unitClass),hit={threadId:1};take.onEnter.call(hit,[target,mod,f.ptr(0)]);take.onLeave.call(hit);
 f.write(mod.add(0x48),-10n*(1n<<32n));f.write(target.add(0x40),0n);f.write(target.add(0x18),99);
 if(fault==='source_uid')f.write(data.add(0x6c),102);
 if(fault==='source_instance')f.write(source.add(0x18),99);
 if(fault==='source_class')f.write(source,f.enemyClass);
 if(fault==='source_pointer')f.write(mod,f.unit('char_other',33));
 if(fault==='source_data'){const replacement=f.unit('char_shared',44).add(0x538).readPointer();f.write(replacement.add(0x6c),101);f.write(source.add(0x538),replacement);}
 if(fault==='source_cid')f.write(source.add(0x148),f.managedString('char_other'));
 if(fault==='scope')f.write(f.machine.add(0x5c),5);
 if(fault==='clock')f.clock(31,1n<<32n);
 apply.onLeave.call(call);const mark=f.mark();
 assert.equal(mark.enemy_damage_unknown,true);
 const localized=mark.damage_settlement_unlocalized_unknown===false;
 assert.equal(localized,fault===null,platform+' '+fault);
 const batch=f.context.rpc.exports.readEvents(0,mark.sequence);assert(!batch.events.some(e=>e.kind==='damage_settlement'&&e.settlement_complete===true));
 results.push({platform,fault,localized,context:mark.native_autochess_context,events:batch.events,quality:Object.fromEntries(['enemy_damage_ready','enemy_damage_unknown','damage_settlement_source_quality_version','damage_settlement_unlocalized_unknown','damage_settlement_source_issues'].map(k=>[k,mark[k]])),issues:mark.damage_settlement_source_issues,first:mark.damage_settlement_first_issue});
}
console.log(JSON.stringify({scope:'actual source callbacks owned memory, not live incident reconstruction',results},null,2));
