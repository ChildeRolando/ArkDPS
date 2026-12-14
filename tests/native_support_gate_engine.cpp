// Actual engine checkpoint/owned-view/journal over memory owned by this process.
#include "../native_pc/native_event_runtime/engine.cpp"
#include <cassert>
#include <fstream>
#include <iostream>
extern "C" void arkdps_hook_entry(){} extern "C" void arkdps_hook_leave(){}
extern "C" MH_STATUS WINAPI MH_Initialize(){return MH_OK;}
extern "C" MH_STATUS WINAPI MH_Uninitialize(){return MH_OK;}
extern "C" MH_STATUS WINAPI MH_CreateHook(LPVOID,LPVOID,LPVOID*){return MH_OK;}
extern "C" MH_STATUS WINAPI MH_EnableHook(LPVOID){return MH_OK;}
extern "C" MH_STATUS WINAPI MH_DisableHook(LPVOID){return MH_OK;}
extern "C" MH_STATUS WINAPI MH_QueueEnableHook(LPVOID){return MH_OK;}
extern "C" MH_STATUS WINAPI MH_QueueDisableHook(LPVOID){return MH_OK;}
extern "C" MH_STATUS WINAPI MH_ApplyQueued(){return MH_OK;}
extern "C" const char* WINAPI MH_StatusToString(MH_STATUS){return "owned test stub";}

using namespace arkdps::capture;using arkdps::sample_checkpoint;using Json=nlohmann::json;
static void script(JSContext* c,const std::string& text){auto value=JS_Eval(c,text.data(),text.size(),"owned-checkpoint.js",JS_EVAL_TYPE_GLOBAL);if(JS_IsException(value))throw std::runtime_error(exception(c));JS_FreeValue(c,value);}
static std::string file(const char* name){std::ifstream input(name);return std::string((std::istreambuf_iterator<char>(input)),{});}
static void set_frame(std::array<std::byte,12>& clock,std::uint32_t frame){std::memcpy(clock.data(),&frame,4);const std::int64_t fixed=std::int64_t(frame)<<32;std::memcpy(clock.data()+4,&fixed,8);}
struct ChangingRead{std::array<std::byte,12>* clock;unsigned reads=0;};
static bool change_clock(void* user,std::uintptr_t at,void* target,std::size_t bytes)noexcept{
 auto& change=*static_cast<ChangingRead*>(user);if(++change.reads==2)set_frame(*change.clock,41);return capture_read(nullptr,at,target,bytes);
}
static Json owned_new_graph;
static JSValue owned_publish_graph(JSContext*,JSValueConst,int,JSValueConst*) {
 state().configurations.publish(owned_new_graph,false);return JS_UNDEFINED;
}
static JSValue owned_configuration_id(JSContext* c,JSValueConst,int,JSValueConst*) {
 const auto* config=arkdps::owned_js::binding().configuration;
 return JS_NewBigUint64(c,config?config->id:0);
}
int main(int argc,char** argv){
 auto& r=state();r.runtime=JS_NewRuntime();r.context=JS_NewContext(r.runtime);auto* c=r.context;
 CaptureLanes::Config limits;limits.lane_queue={16,65536};limits.spill={16,65536};r.lanes=std::make_unique<CaptureLanes>(limits);
 arkdps::owned_js::install(c,[]()noexcept{state().lanes->poison(LaneFault::replay_structure);});
 auto global=JS_GetGlobalObject(c);function(c,global,"__pid",js_pid,0);function(c,global,"__nativeActive",js_active,0);function(c,global,"__nativeReplayHealthy",js_replay_healthy,0);function(c,global,"__nativeSamplingCheckpoint",js_sampling_checkpoint,1);
 script(c,file("native_pc/native_event_runtime/bridge.js"));script(c,file("event_probe_store.js"));script(c,file("native_pc/native_event_runtime/publication.js"));
 script(c,"const ownedEventStore=new ArkdpsEventStore();__arkdpsPublicationJournal.bindStore(ownedEventStore.view());");
 std::array<std::byte,12> clock{};set_frame(clock,30);const auto address=std::to_string(reinterpret_cast<std::uintptr_t>(clock.data()));
 Json fields=Json::array();for(unsigned i=0;i<2;++i)fields.push_back({{"field_id",i+1},{"phase","checkpoint"},{"role",i?"clock_close":"clock_open"},{"root","global_slot"},{"root_index",0},{"pointer_offsets",Json::array()},{"offset",0},{"bytes",12},{"kind","bytes"},{"guard_id",1},{"guard_side",i?"after":"before"},{"required",true}});
 Json plan{{"schema_version",1},{"complete",true},{"address","0x0"},{"profile","owned_checkpoint_test"},{"abi","win64-gp"},{"arg_count",0},{"arg_mask",0},{"max_bytes",1024},{"max_reads",16},{"globals",Json::array({address})},{"fields",fields},{"required_projections",Json::array()}};
 auto compiled=compile_plan(plan,0);r.configurations.intern(compiled);r.sampling_plan=std::make_unique<CompiledPlan>(std::move(compiled));
 script(c,"const clockAddress=ptr(BigInt('"+address+"'));let seen=[],lastRecord,terminalTest=false;function checkpointProjection(record){lastRecord=record;if(!Object.isFrozen(record)||!Object.isFrozen(record.facts))throw Error('mutable record');if(!__arkdpsVerifiedSamplingCheckpoint(record))throw Error('missing native checkpoint proof');const frame=__arkdpsReplayCheckpoint('clock_open',0,()=>clockAddress.readU32());const end=__arkdpsReplayCheckpoint('clock_close',0,()=>clockAddress.readU32());if(frame!==end)throw Error('clock changed');seen.push(frame);return {mark:{sequence:0,epoch:0,frame,game_time:frame,active:0,active_hooks:[],error:null,stopped:false,native_capture_scope_mode_epoch:0},acknowledged:0,events_after:0,events_through:0,events:[],hp_context:[],read_fields:{frame},terminal_read:terminalTest?{}:null};}");
 r.sampling_dispatch=JS_GetPropertyStr(c,global,"__arkdpsSamplingDispatch");r.prefix_projection=JS_GetPropertyStr(c,global,"checkpointProjection");r.publication_publish=JS_GetPropertyStr(c,global,"__arkdpsPublishClosedRecord");r.publication_request=JS_GetPropertyStr(c,global,"__arkdpsPublicationRequest");r.initialized=true;

 const std::string mode=argc>1?argv[1]:"backlog";
 Json rawPlan=plan;rawPlan["arg_count"]=1;rawPlan["arg_mask"]=1;rawPlan["fields"]=Json::array();
 for(const auto phase:{"entry","leave"})for(auto field:fields){field["phase"]=phase;field["field_id"]=rawPlan["fields"].size()+1;rawPlan["fields"].push_back(field);}
 auto hook=std::make_unique<Hook>();hook->capture_plan=compile_plan(rawPlan,0);r.configurations.intern(hook->capture_plan);
 if(mode=="configuration") {
  Json graphFields=fields;
  for(auto& field:graphFields){field["root"]="absolute";field["absolute_address"]=address;field["role"]="scope";}
  Json graph{{"version",1},{"revision",1},{"mode_epoch",0},{"raw_collection","all"},{"available",true},{"body_insertion_index",1},{"fields",graphFields}};
  r.configurations.publish(graph,false);owned_new_graph=graph;owned_new_graph["revision"]=2;
  function(c,global,"__ownedPublishGraph",owned_publish_graph,0);
  function(c,global,"__ownedConfigurationId",owned_configuration_id,0);
  // This fixture has no source-side graph cache; native config retirement
  // still runs after the frozen config has been consumed.
  script(c,"globalThis.ownedRetireGraphs=()=>{};");
  r.graph_retire=JS_GetPropertyStr(c,global,"ownedRetireGraphs");
 }
 // Use the real bridge receiver, call and completion pipeline.
 script(c,"globalThis.configurationCase="+std::string(mode=="configuration"?"true":"false")+";globalThis.edges=0;globalThis.rawCallbacks={onEnter(){edges++;if(configurationCase&&edges===1)__ownedPublishGraph();},onLeave(){edges++;}};");
 JS_FreeValue(c,hook->callbacks);hook->callbacks=JS_GetPropertyStr(c,global,"rawCallbacks");r.hooks.push_back(std::move(hook));
 r.replay_dispatch=JS_GetPropertyStr(c,global,"__arkdpsReplayDispatch");
 script(c,"globalThis.checkpointEdges=[];const originalProjection=checkpointProjection;checkpointProjection=function(record){if(record.kind!=='sampling_checkpoint')return {mark:{sequence:0,epoch:0,frame:30,game_time:30,active:0,active_hooks:[],error:null,stopped:false,native_capture_scope_mode_epoch:0},acknowledged:0,events_after:0,events_through:0,events:[],hp_context:[],read_fields:{frame:30},terminal_read:null};checkpointEdges.push(edges);if(configurationCase&&__ownedConfigurationId()!==1n)throw Error('borrowed replacement configuration');return originalProjection(record);};");
 JS_FreeValue(c,r.prefix_projection);r.prefix_projection=JS_GetPropertyStr(c,global,"checkpointProjection");
 // Exercise the real production C entry/leave accounting. MinHook/assembly are
 // stubbed above; the separate real-DLL test owns the native thunk contract.
 if(mode.rfind("suppressed_",0)==0) {
  r.lanes->enabled.store(true);
  auto* ordinary=r.hooks[0].get();ordinary->address=reinterpret_cast<void*>(0x100);
  Json support_source=rawPlan;support_source["profile"]="support_observer";
  support_source["address"]="512";
  support_source["ancestor_hooks"]=Json::array({"273"});
  for(auto& field:support_source["fields"])field["required"]=false;
  Hook observer;observer.capture_plan=compile_plan(support_source,0x200);observer.timing_id=1;
  observer.address=reinterpret_cast<void*>(0x200);r.configurations.intern(observer.capture_plan);
  std::uintptr_t return_address=0x1234;EntryFrame outer{},child{};
  outer.stack=child.stack=reinterpret_cast<std::uintptr_t>(&return_address);child.rcx=1;
  const auto original_activity=r.activity_generation.load();
  arkdps_on_enter(&observer,&outer);
  assert(outer.return_target>=4&&r.active==1&&r.activity_generation==original_activity&&r.lanes->reserved==0);
  const auto lane_index=outer.return_target-4;auto& physical=*r.lanes->lanes[lane_index];
  assert(physical.depth==0&&physical.suppressed_depth==1);
  // A filtered observer keeps its owner until leave, even if queue recovery
  // closes ingress while no ordinary invocation or payload is pending.
  r.lanes->enabled.store(false);
  assert(!r.lanes->calls_quiescent()&&!r.lanes->reset_quiescent_owners());
  assert(physical.owner.load()==GetCurrentThreadId());
  r.lanes->enabled.store(true);
  arkdps_on_enter(ordinary,&child);assert(child.return_target==1&&r.active==2&&physical.depth==1);
  ReturnFrame returned{};arkdps_on_leave(&returned,child.return_target);
  assert(r.active==1&&physical.depth==0&&physical.suppressed_depth==1&&r.lanes->reserved==2);
  r.sample_request=1;r.sample_kind="fresh";r.sample_mode_epoch=0;
  struct Reads{unsigned count=0;bool change_active=false;};Reads reads;
  const auto counted=[](void* user,std::uintptr_t at,void* target,std::size_t bytes)noexcept{
   auto& counts=*static_cast<Reads*>(user);if(counts.change_active&&++counts.count==1)state().active.fetch_add(1);
   else if(!counts.change_active)++counts.count;
   return capture_read(nullptr,at,target,bytes);
  };
  assert(!sample_checkpoint(r,1,counted,&reads)&&reads.count==0&&!r.sampling_cut_pending);
  const auto child_activity=r.activity_generation.load();arkdps_on_leave(&returned,outer.return_target);
  assert(r.active==0&&physical.suppressed_depth==0&&r.activity_generation==child_activity&&r.lanes->reserved==2);
  assert(r.lanes->calls_quiescent());
  assert(r.closed_ticket==0&&r.processed_ticket==0&&r.lanes->failure==0);
  const bool held=mode=="suppressed_held";
  if(held){assert(!sample_checkpoint(r,1,counted,&reads)&&reads.count>0&&r.sampling_cut_pending);set_frame(clock,40);}
  unsigned replayed=0;std::size_t length=0;
  while(pop_replay_record(length)){
   RecordHeader header;std::memcpy(&header,r.consume_buffer.data(),sizeof header);
   assert(header.depth==1&&!header.parent&&!header.capture_concurrent&&!header.closed_after);
   if(header.phase==Phase::leave)assert(header.active==2&&header.active_after==1);
   replay_record(r.consume_buffer.data(),length);++replayed;
  }
  assert(replayed==2&&r.processed_ticket==2&&r.closed_ticket==0&&r.replay_depth[lane_index]==0&&r.fatal.empty());
  if(mode=="suppressed_terminal"){
   r.sample_kind="terminal";reads.count=0;
   assert(!sample_checkpoint(r,1,counted,&reads)&&reads.count==0&&!r.sampling_cut_pending&&r.completed_sample_request==0);
   std::cout<<"PASS_ACTUAL_SUPPORT_GATE terminal closure stays strict\n";return 0;
  }
  if(mode=="suppressed_active_change"){
   reads.count=0;reads.change_active=true;
   assert(!sample_checkpoint(r,1,counted,&reads)&&reads.count>0&&r.completed_sample_request==0&&!r.sampling_cut_pending);
   assert(r.sampling_retry_reason=="sampling_native_activity_changed");r.active.fetch_sub(1);
   std::cout<<"PASS_ACTUAL_SUPPORT_GATE changed active snapshot rejected\n";return 0;
  }
  if(mode=="suppressed_stack"){
   r.replay_depth[3]=1;assert(!sample_checkpoint(r,1,counted,&reads)&&r.sampling_cut_pending&&r.completed_sample_request==0);
   assert(!arkdps::publish_pending_sampling_checkpoint(r)&&r.completed_sample_request==0);
   r.replay_depth[3]=0;assert(arkdps::publish_pending_sampling_checkpoint(r));
  }else if(held)assert(arkdps::publish_pending_sampling_checkpoint(r));
  else assert(sample_checkpoint(r,1,counted,&reads));
  assert(r.completed_sample_request==1&&r.published_ticket==2&&r.closed_ticket==0&&r.lanes->failure==0&&r.active==0);
  script(c,"if(seen.join(',')!=='30'||checkpointEdges.join(',')!=='2')throw Error('failed independent owned snapshot');");
  std::cout<<"PASS_ACTUAL_SUPPORT_GATE "<<mode<<" raw_closed=0 processed=2 own_quiet_sampling_published=2\n";return 0;
 }
 throw std::runtime_error("unknown support gate fixture case");
}
