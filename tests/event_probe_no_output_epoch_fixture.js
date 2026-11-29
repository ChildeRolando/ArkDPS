'use strict';
const path = require('path');
const {fixture} = require(path.resolve('tests/native_pc_frida_probe_fixture.js'));
const result = {};
for (const platform of ['native_pc','android']) {
 const f = fixture({platform,settlement:true,enemyHpState:true,researchHpReference:false,
  sourcePath:path.resolve(platform==='native_pc'?'event_probe_native_pc.js':'event_probe_android2791.js')});
 f.clock(30,1n<<32n);const target=f.unit('enemy_owned',12);f.write(target,f.enemyClass);
 f.write(target.add(0x25),1);f.write(target.add(0x40),100n<<32n);
 const before=f.context.rpc.exports.mark();
 const mod=f.modifier(f.unit('char_owned',10),target,20,0,2);f.write(mod.add(0x70),1);
 const apply=f.callback('ApplyModifier',f.entity),take=f.callback('OnTakeDamage',f.unitClass);
 const call={threadId:1},hit={threadId:1};
 apply.onEnter.call(call,[target,mod]);take.onEnter.call(hit,[target,mod]);take.onLeave.call(hit);apply.onLeave.call(call);
 const after=f.context.rpc.exports.mark();
 result[platform]={before:{epoch:before.epoch,sequence:before.sequence,active:before.active},
  after:{epoch:after.epoch,sequence:after.sequence,active:after.active},
  quality_unchanged:['enemy_damage_unknown','shield_unknown','damage_unknown','engagement_unknown','skill_unknown'].every(k=>before[k]===after[k])};
}
console.log(JSON.stringify(result,null,2));

