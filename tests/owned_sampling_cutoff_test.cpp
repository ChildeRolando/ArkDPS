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
 assert(JS_ArkDpsPrepareResourceErrors(c)==0);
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
 auto& lane=*r.lanes->lanes[0];lane.owner.store(GetCurrentThreadId());lane.birth.store(1);
 const auto enqueue=[&](unsigned ticket,Phase phase,unsigned invocation,unsigned lane_index=0,unsigned active_after=999){
  auto& target_lane=*r.lanes->lanes[lane_index];target_lane.owner.store(GetCurrentThreadId()+lane_index);target_lane.birth.store(1);
  Context context{};context.args[0]=1;context.args_valid=1;context.globals=r.hooks[0]->capture_plan.globals;context.globals_valid=r.hooks[0]->capture_plan.globals_valid;
  assert(capture(*r.hooks[0]->capture_plan.plan,phase,context,capture_read,nullptr,target_lane.snapshot)==Error::ok);
  RecordHeader h{};h.ticket=ticket;h.invocation=invocation;h.phase=phase;h.args[0]=1;h.arg_mask=1;h.depth=1;
  h.lane=lane_index;h.thread_id=GetCurrentThreadId()+lane_index;h.thread_birth=1;h.active=1;h.active_after=active_after==999?(phase==Phase::leave?0:1):active_after;h.closed_after=phase==Phase::leave&&h.active_after==0;
  if(mode=="hook_publication"&&ticket==2){h.publication_request=1;h.projection_candidate=true;h.activity=1;}
  assert(r.lanes->publish(target_lane,h));r.lanes->reserved.store(ticket);
 };
 const unsigned cutoff=(mode=="cross_lane"||mode=="hook_publication")?4:2,final_ticket=cutoff+2;
 if(mode=="cross_lane") {enqueue(1,Phase::entry,1,0,1);enqueue(2,Phase::entry,2,1,2);enqueue(3,Phase::leave,1,0,1);enqueue(4,Phase::leave,2,1,0);}
 else if(mode=="hook_publication"){enqueue(1,Phase::entry,1);enqueue(2,Phase::leave,1);enqueue(3,Phase::entry,2);enqueue(4,Phase::leave,2);}
 else {enqueue(1,Phase::entry,1);if(mode!="missing_record")enqueue(2,Phase::leave,1);else r.lanes->reserved.store(2);}r.sample_request=1;r.sample_kind="fresh";r.sample_mode_epoch=0;
 struct ReadCount{unsigned calls=0;};ReadCount count;
 const auto counted=[](void* user,std::uintptr_t at,void* target,std::size_t bytes)noexcept{++static_cast<ReadCount*>(user)->calls;return capture_read(nullptr,at,target,bytes);};
 if(mode=="terminal") {
  r.sample_kind="terminal";assert(!sample_checkpoint(r,1,counted,&count));assert(count.calls==0&&!r.sampling_cut_pending);
  assert(r.completed_sample_request==0&&r.processed_ticket==0);
  std::cout<<"{\"pass\":true,\"case\":\"terminal\"}\n";return 0;
 }
 assert(!sample_checkpoint(r,1,counted,&count));
 assert(count.calls>0); // RED: old implementation never acquires an independent point behind raw replay.
 assert(r.processed_ticket==0&&r.completed_sample_request==0);
 if(mode=="hook_publication") {
  r.lanes->pending_publication.store(1);
  std::size_t length=0;assert(pop_replay_record(length));replay_record(r.consume_buffer.data(),length);
  assert(pop_replay_record(length));replay_record(r.consume_buffer.data(),length);
  assert(r.published_ticket==2&&r.completed_sample_request==0&&r.sampling_cut_pending);
  assert(r.lanes->pending_publication.load()==1);
 }
 if(mode=="missing_record") {
  for(unsigned i=0;i<3;++i)drain_captures();
  assert(r.sampling_cut_pending&&r.processed_ticket==1&&r.closed_ticket==0&&r.completed_sample_request==0&&r.published_ticket==0);
  std::cout<<"{\"pass\":true,\"case\":\"missing_record\"}\n";return 0;
 }
 set_frame(clock,40);
 if(mode=="mode_cancel"||mode=="request_cancel"||mode=="kind_cancel"||mode=="pause_cancel") {
  if(mode=="mode_cancel")r.capture_mode_epoch.store(1);
  if(mode=="request_cancel")r.sample_request=2;
  if(mode=="kind_cancel")r.sample_kind="confirm";
  if(mode=="pause_cancel")r.capture_paused.store(true);
  for(unsigned i=0;i<10&&r.processed_ticket<2;++i)drain_captures();
  assert(!r.sampling_cut_pending&&r.completed_sample_request==0&&r.published_ticket==0&&r.fatal.empty());
  if(mode=="mode_cancel")r.capture_mode_epoch.store(0);
  r.capture_paused.store(false);r.sample_request=2;r.sample_kind="fresh";
  assert(sample_checkpoint(r,2));assert(r.completed_sample_request==2);
  script(c,"if(seen.join(',')!=='40')throw Error('canceled snapshot reused');");
  std::cout<<Json({{"pass",true},{"case",mode},{"processed",r.processed_ticket},{"published_cutoff",r.published_ticket}}).dump()<<'\n';return 0;
 }
 enqueue(cutoff+1,Phase::entry,3);enqueue(cutoff+2,Phase::leave,3);
 for(unsigned attempt=0;attempt<10&&r.completed_sample_request!=1;++attempt)drain_captures();
 if(!r.fatal.empty())std::cerr<<r.fatal<<'\n';
 assert(r.fatal.empty()&&r.lanes->failure.load()==0);
 assert(r.completed_sample_request==1&&r.published_ticket==cutoff);
 script(c,"if(seen.join(',')!=='30'||checkpointEdges.join(',')!=='"+std::to_string(cutoff)+"')throw Error('checkpoint crossed raw cutoff or reread live clock');");
 if(mode=="configuration")assert(r.configurations.pin(0)->id==2);
 const auto token=r.completed_sample_token;
 const auto mark=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\",\"sample_request\":\"1\"}"));
 assert(mark.at("frame")==30&&mark.at("native_publication").at("token")==token);
 for(unsigned attempt=0;attempt<10&&r.processed_ticket<final_ticket;++attempt)drain_captures();
 assert(r.processed_ticket==final_ticket&&r.closed_ticket==final_ticket&&r.published_ticket==cutoff);
 std::cout<<Json({{"pass",true},{"case",mode},{"owned_reads",count.calls},{"processed",r.processed_ticket},{"published_cutoff",r.published_ticket},{"live_clock",40},{"published_clock",30},{"failure",r.lanes->failure.load()}}).dump()<<'\n';
}
