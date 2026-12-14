'use strict';
// Change only owned memory and the callback schedule. The production Destroy
// callback creates the entire later packet; no certificate field is rewritten.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const assert=require('node:assert/strict');
const file=path.resolve(__dirname,'native_terminal_counters_fixture.js');
let source=fs.readFileSync(file,'utf8');
function insert(before,after){assert.equal(source.split(before).length,2);source=source.replace(before,after);}
insert(" const helper=owned?ownedFields(f,metadata):null;",`
 const initial=JSON.parse(JSON.stringify(f.mark()));
 const actor=f.unit('char_later_counter',1),skill=f.alloc(),skillData=f.alloc();
 f.write(pairs.add(0x20),f.text('char_later_counter'));
 f.write(skill,f.basicSkill);f.write(skillData,f.skillData);f.write(actor.add(0x3c8),skill);
 f.write(skill.add(0xa8),actor);f.write(skill.add(0xb0),skillData);
 f.write(skillData.add(0x50),f.text('later_skill'));f.write(skillData.add(0x18),f.text('later_skill'));
 f.write(skillData.add(0x10),f.text('Later skill'));
 for(const [frame,seconds,name] of [[31,11,'OnSkillStart'],[32,12,'OnSkillFinish'],[33,13,'OnSkillStart']]){
  f.clock(frame,BigInt(seconds)*4294967296n);
  const hook=f.callback(name,f.character),call={threadId:1};
  hook.onEnter.call(call,[actor]);hook.onLeave.call(call,f.ptr(0));
 }
 f.clock(60,20n*4294967296n);
 const helper=owned?ownedFields(f,metadata):null;`);
insert(' return {fault,main,boundary,complete,late_live_reads:late,plan:json(plan),quality:',
 ' return {initial,events:json(f.context.rpc.exports.readEvents(0,boundary.sequence).events),fault,main,boundary,complete,late_live_reads:late,plan:json(plan),quality:');
const moduleObject=new Module(file,module);moduleObject.filename=file;moduleObject.paths=module.paths;
moduleObject._compile(source,file);
const report=moduleObject.exports.run();
assert.deepEqual(report.complete,[true,true]);assert.equal(report.late_live_reads,0);
assert.equal(report.boundary.frame,60);assert.equal(report.boundary.game_time,20);
assert.equal(report.events.length,3);assert.equal(report.boundary.sequence,3);
assert.equal(report.boundary.terminal_counter_snapshot.rows[0].id,'char_later_counter');
process.stdout.write(JSON.stringify(report));
