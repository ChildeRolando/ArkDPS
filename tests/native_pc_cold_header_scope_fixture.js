'use strict';
// Actual plan + strict held-byte JS replay, without editing common fixtures.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const file=path.join(__dirname,'native_pc_cold_source_replay_fixture.js');
let source=fs.readFileSync(file,'utf8');
const cut=source.indexOf('const record=capture(),binding=reduce(record);');assert(cut>0);
source=source.slice(0,cut);
// Match native capture's existing optional field error boundary. The old oracle
// had no scenario in which its entire optional body root was unreadable.
const fieldLoop='for(const field of plan.fields){fields.push({...field,status:\'ok\'});node(field.projection_root,f.ptr(field.absolute_address),field);}';
assert(source.includes(fieldLoop));
source=source.replace(fieldLoop,`for(const field of plan.fields){const start=fields.length;fields.push({...field,status:'ok'});try{node(field.projection_root,f.ptr(field.absolute_address),field);}catch(error){if(field.required)throw error;fields[start].status='field_unreadable';for(const segment of segments)if(segment.field_id===field.field_id)segment.status='unreadable';}}`);
const tail=String.raw`
const savedHost=original.readPointer.call(f.controller.add(0x2e8));
const savedStage=original.readPointer.call(f.level.add(0x18));
const result=[];
for(const test of [{name:'full_prepare',phase:3,count:4,allow:true},
 {name:'empty_prepare',phase:3,count:0,allow:true},{name:'empty_ended',phase:7,count:0,allow:true},
 {name:'empty_combat_zero',phase:4,count:0},{name:'empty_assist_zero',phase:5,count:0},
 {name:'empty_boss_zero',phase:6,count:0},{name:'full_combat_zero',phase:4,count:4},
 {name:'changed_phase',phase:3,count:0,endPhase:4},{name:'changed_round',phase:3,count:0,changeRound:true},
 {name:'missing_header',phase:3,count:0,missing:true},{name:'changed_header_root',phase:3,count:0,topology:true},
 {name:'invalid_phase',phase:11,count:0},{name:'ordinary_null_host',phase:3,count:0,ordinary:true}]){
 f.write(f.controller.add(0x228),2);f.write(f.playerList.add(0x18),test.count);
 f.write(f.machine.add(0x5c),test.phase);f.write(f.controller.add(0x2e8),test.ordinary?f.ptr(0):savedHost);
 f.write(f.level.add(0x18),test.ordinary?f.text('Obt/Main/level_main_01-07'):savedStage);f.clock(0,0n);
 const r=capture();
 const phaseAddress=f.machine.add(0x5c).toString();
 if(test.endPhase!==undefined){const s=r.segments.find(s=>s.role==='cold.root_close'&&s.address===phaseAddress);assert(s,'phase close must be independently captured');new DataView(s.bytes).setInt32(0,test.endPhase,true);}
 if(test.changeRound){const s=r.segments.find(s=>s.role==='cold.root_close'&&s.address===f.center.add(0x38).toString());assert(s);new DataView(s.bytes).setInt32(4,123,true);}
 if(test.missing)r.segments=r.segments.filter(s=>!(s.role==='cold.root_close'&&s.address===phaseAddress));
 if(test.topology){const s=r.segments.find(s=>s.role==='cold.root_close'&&s.address===f.controller.add(0x2e8).toString());assert(s);s.bytes=new ArrayBuffer(8);}
 c.ownedRecord=r;replaying=true;
 try{vm.runInContext('__arkdpsReplayBegin(ownedRecord);try{globalThis.headerWhen={frame:0,game_time:0};globalThis.headerBinding=prepareCapturedColdBinding(ownedRecord);stampAutoChessClock(headerWhen);globalThis.headerPermission=probeAdapter.omitInactiveEvent(headerWhen);globalThis.headerSpoof=probeAdapter.omitInactiveEvent({...headerWhen,status:"inactive"});}finally{globalThis.headerSummary=__arkdpsReplayEnd();}',c);}finally{replaying=false;}
 assert.equal(c.headerPermission,!!test.allow,test.name+': '+JSON.stringify(c.headerSummary));
 assert.equal(c.headerSpoof,false);
 if(test.missing){assert.equal(c.headerSummary.complete,false,'missing required header remains structural');assert(c.headerSummary.structural_gaps.length>0,'missing header must retain its structural reason');}
 if(test.name==='full_combat_zero'){assert.equal(c.headerWhen.native_autochess_scope.status,'available');assert.equal(c.headerWhen.native_autochess_scope.phase,4);}
 if(['empty_combat_zero','empty_assist_zero','empty_boss_zero'].includes(test.name))assert.equal(c.headerWhen.native_autochess_scope.status,'unknown');
 if(test.ordinary){assert(c.headerBinding,'ordinary roots remain usable without SingletonHost');assert.equal(c.headerBinding.native_autochess_context,undefined);assert.equal(c.headerSummary.complete,true);}
 const fields=r.fields.map(x=>x.role),stats={segments:r.segments.length,held_payload_bytes:r.segments.reduce((n,s)=>n+s.bytes.byteLength,0),root_header_segments:r.segments.filter(s=>s.role==='cold.root_open'||s.role==='cold.root_close').length};
 result.push({case:test.name,allowed:c.headerPermission,context_status:c.headerBinding?.native_autochess_context?.status??null,complete:c.headerSummary.complete,...stats});
}
assert.equal(late,0);for(const name of methods)P.prototype[name]=original[name];
console.log('PASS_COLD_HEADER_INDEPENDENT_SCOPE',JSON.stringify({rows:result,late_reads:late,cold_fields:plan.fields.length,nodes:plan.projections.length}));
`;
const m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(__dirname);m._compile(source+tail,file);
