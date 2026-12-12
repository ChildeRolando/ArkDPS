// Actual C ingress, queue, packed facts and QuickJS owned replay. No game.
#define main original_support_gate_main
#include "native_support_gate_engine.cpp"
#undef main

int main(int argc, char** argv){try{
 if(argc>1)return original_support_gate_main(argc,argv);
 auto& r=state();r.runtime=JS_NewRuntime();r.context=JS_NewContext(r.runtime);auto* c=r.context;
 CaptureLanes::Config limits;limits.lane_queue={16,65536};limits.spill={16,65536};r.lanes=std::make_unique<CaptureLanes>(limits);
 arkdps::owned_js::install(c,[]()noexcept{state().lanes->poison(LaneFault::replay_structure);});
 auto global=JS_GetGlobalObject(c);function(c,global,"__pid",js_pid,0);function(c,global,"__nativeActive",js_active,0);function(c,global,"__nativeReplayHealthy",js_replay_healthy,0);
 script(c,file("native_pc/native_event_runtime/bridge.js"));
 std::uint64_t body=0x12345678;std::array<std::byte,12> clock{};set_frame(clock,30);
 const auto clock_at=std::to_string(reinterpret_cast<std::uintptr_t>(clock.data()));
 Json fields=Json::array();
 for(const auto* phase:{"entry","leave"}){
  const auto add=[&](const char* role,const char* root,unsigned bytes,const char* guard){
   fields.push_back({{"field_id",fields.size()+1},{"role",role},{"phase",phase},{"root",root},{"root_index",0},
    {"pointer_offsets",Json::array()},{"offset",0},{"bytes",bytes},{"kind","bytes"},{"guard_id",1},{"guard_side",guard},{"required",false}});
  };
  add("clock_open","global_slot",12,"before");add("body","arg",8,"member");add("clock_close","global_slot",12,"after");
 }
 Json local{{"schema_version",1},{"complete",true},{"name","owned.receiver.getter"},{"profile","support_observer"},{"scope_policy","receiver_only"},
  {"address","512"},{"abi","win64-gp"},{"arg_count",1},{"arg_mask",1},{"globals",Json::array({clock_at})},
  {"ancestor_hooks",Json::array({"256"})},{"fields",fields},{"max_bytes",4096},{"max_reads",64},{"required_projections",Json::array()}};
 auto local_hook=std::make_unique<Hook>();local_hook->capture_plan=compile_plan(local,0x200);local_hook->timing_id=1;local_hook->address=reinterpret_cast<void*>(0x200);r.configurations.intern(local_hook->capture_plan);
 Json parent=local;parent.erase("scope_policy");parent.erase("ancestor_hooks");parent["profile"]="owned";parent["fields"]=Json::array();parent["address"]="256";
 auto parent_hook=std::make_unique<Hook>();parent_hook->capture_plan=compile_plan(parent,0x100);parent_hook->timing_id=0;parent_hook->address=reinterpret_cast<void*>(0x100);r.configurations.intern(parent_hook->capture_plan);
 script(c,"let localSeen=0,parentSeen=0;const localCallbacks={onEnter(args){checkLocal(args[0]);},onLeave(){checkLocal(ptr(BigInt('"+std::to_string(reinterpret_cast<std::uintptr_t>(&body))+"')));}};const parentCallbacks={onEnter(){parentSeen++;if(__arkdpsReplayRecord().facts.support_local_scope)throw Error('parent inherited local flag');},onLeave(){parentSeen++;}};function checkLocal(receiver){const record=__arkdpsReplayRecord(),facts=record.facts;if(facts.support_local_scope!==true||facts.scope_unavailable!==true||facts.scope_revision!==undefined||facts.publication_revision!==undefined||facts.cold_revision!==undefined||facts.parent_checkpoints.length||facts.capture_concurrent||facts.mode_epoch!==facts.scope_mode_epoch)throw Error('bad local facts');if(__arkdpsReplayCheckpoint('body',0,()=>receiver.readU64().toString())!=='305419896')throw Error('body replay mismatch');if(__arkdpsReplayCheckpoint('clock_open',0,()=>ptr(BigInt('"+clock_at+"')).readU32())!==30||__arkdpsReplayCheckpoint('clock_close',0,()=>ptr(BigInt('"+clock_at+"')).readU32())!==30)throw Error('clock replay mismatch');localSeen++;}");
 parent_hook->callbacks=JS_GetPropertyStr(c,global,"parentCallbacks");local_hook->callbacks=JS_GetPropertyStr(c,global,"localCallbacks");
 // Top-level lexical bindings are not properties on the global object.
 script(c,"globalThis.parentCallbacks=parentCallbacks;globalThis.localCallbacks=localCallbacks;");
 JS_FreeValue(c,parent_hook->callbacks);JS_FreeValue(c,local_hook->callbacks);
 parent_hook->callbacks=JS_GetPropertyStr(c,global,"parentCallbacks");local_hook->callbacks=JS_GetPropertyStr(c,global,"localCallbacks");
 r.hooks.push_back(std::move(parent_hook));r.hooks.push_back(std::move(local_hook));r.replay_dispatch=JS_GetPropertyStr(c,global,"__arkdpsReplayDispatch");
 r.initialized=true;r.lanes->enabled.store(true);
 std::uintptr_t ret=0x1234;EntryFrame outer{},child{};outer.stack=child.stack=reinterpret_cast<std::uintptr_t>(&ret);child.rcx=reinterpret_cast<std::uintptr_t>(&body);
 arkdps_on_enter(r.hooks[0].get(),&outer);arkdps_on_enter(r.hooks[1].get(),&child);assert(outer.return_target==1&&child.return_target==1);
 ReturnFrame returned{};arkdps_on_leave(&returned,child.return_target);arkdps_on_leave(&returned,outer.return_target);
 assert(r.lanes->reserved==4&&r.active==0&&!r.lanes->failure);
 unsigned replayed=0,local_records=0,rejected=0;std::size_t length=0;
 // A malformed claim permanently poisons its queue. Keep the controls and
 // negative cases on different lanes so a rejected input cannot enter replay.
 auto quarantine=std::make_unique<CaptureLanes>(limits);
 while(pop_replay_record(length)){
  RecordHeader h;std::memcpy(&h,r.consume_buffer.data(),sizeof h);
  assert(!h.capture_concurrent&&h.mode_epoch==h.scope_mode_epoch);
  const auto reject=[&](RecordHeader bad){
   auto copy=r.consume_buffer;std::memcpy(copy.data(),&bad,sizeof bad);bool failed=false;
   r.lanes.swap(quarantine);
   try{decode_replay_record_header(copy.data(),length,h.ticket);}catch(const std::exception&){failed=true;}
   assert(failed&&r.lanes->failure==static_cast<unsigned>(LaneFault::replay_structure));
   assert(r.lanes->terminal_failure==static_cast<unsigned>(LaneFault::replay_structure));
   r.lanes.swap(quarantine);
   quarantine->failure=0;quarantine->terminal_failure=0;++rejected;
  };
  if(h.support_local_scope){
   ++local_records;assert(h.hook_id==1&&h.depth==2&&h.parent&&h.scope_unavailable&&!h.configuration_id&&!h.scope_revision&&h.field_count==3);
   assert(!h.publication_request&&!h.publication_revision&&!h.cold_revision&&!h.parent_checkpoint_count);
   {auto bad=h;bad.support_local_scope=false;reject(bad);} {auto bad=h;bad.hook_id=0;reject(bad);}
   {auto bad=h;bad.scope_unavailable=false;reject(bad);} {auto bad=h;bad.configuration_id=1;reject(bad);}
   {auto bad=h;bad.scope_revision=1;reject(bad);} {auto bad=h;bad.publication_revision=1;reject(bad);}
   {auto bad=h;bad.cold_revision=1;reject(bad);} {auto bad=h;bad.publication_request=1;reject(bad);}
   {auto bad=h;bad.publication_captured=true;reject(bad);} {auto bad=h;bad.projection_candidate=true;reject(bad);}
   {auto bad=h;bad.zero_finish_cold=true;reject(bad);} {auto bad=h;bad.planned_hp_omission=true;reject(bad);}
  }else {auto bad=h;bad.support_local_scope=true;reject(bad);}
  replay_record(r.consume_buffer.data(),length);++replayed;
 }
 assert(rejected==26&&replayed==4&&local_records==2&&r.processed_ticket==4&&r.closed_ticket==4&&!r.lanes->failure&&r.fatal.empty());
 script(c,"if(localSeen!==2||parentSeen!==2)throw Error('missing actual callbacks');let rejected=0;function wire(flags,slot){const b=new ArrayBuffer(176),v=new DataView(b);v.setUint32(20*8,flags,true);if(slot!==undefined)v.setUint32(slot*8,1,true);return b;}if(__arkdpsPackedCaptureRecord(wire(9)).facts.support_local_scope!==true)throw Error('local bit lost');if(__arkdpsPackedCaptureRecord(wire(1)).facts.support_local_scope!==false)throw Error('legacy bit changed');for(const b of [wire(8),wire(13),wire(17),wire(9,6),wire(9,9),wire(9,10),wire(9,11),wire(9,21)]){let failed=false;try{__arkdpsPackedCaptureRecord(b);}catch(e){failed=true;}if(!failed)throw Error('invalid local packed claims accepted');rejected++;}if(rejected!==8)throw Error('wire rejection count');");
 std::cout<<"PASS_ACTUAL_SUPPORT_LOCAL_SCOPE ingress=4 local=2 native_negative="<<rejected<<" packed_negative=8; native owned QuickJS clocks/body, topology and legacy facts\n";return 0;
 }catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 3;}}
