// Actual engine checkpoint/owned-view/journal over memory owned by this process.
#include <windows.h>
#include <functional>
static unsigned worker_sleeps=0;
static std::function<void()> on_next_poll;
static void record_worker_sleep(DWORD duration){
 ++worker_sleeps;
 if(on_next_poll){auto action=std::move(on_next_poll);on_next_poll=nullptr;action();return;}
 ::Sleep(duration);
}
#define Sleep record_worker_sleep
#include "../native_pc/native_event_runtime/engine.cpp"
#undef Sleep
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
static JSValue original_publication=JS_UNDEFINED;
static JSValue constrained_publication(JSContext* c,JSValueConst,int count,JSValueConst* args){
 JS_SetMemoryLimit(state().runtime,1);
 auto result=JS_Call(c,original_publication,JS_UNDEFINED,count,args);
 JS_SetMemoryLimit(state().runtime,SIZE_MAX);return result;
}
static JSValue constrain_heap(JSContext*,JSValueConst,int,JSValueConst*){
 JS_SetMemoryLimit(state().runtime,1);return JS_UNDEFINED;
}

static void check_interrupted_planned_parent(Runtime& r,JSValueConst global,const Json& plan) {
 auto* c=r.context;
 auto& lane=*r.lanes->lanes[0];
 const auto base=r.processed_ticket;
 assert(r.published_ticket==base&&r.closed_ticket==base);
 script(c,R"(
   const replayed=[];
   globalThis.parentCallbacks={onEnter(){throw Error('empty entry ran JS');},onLeave(){replayed.push('parent leave');}};
   globalThis.childCallbacks={onEnter(){this.open=true;replayed.push('child entry');},onLeave(){
     if(!this.open)throw Error('wrong child receiver');replayed.push('child leave');
   }};
   function declineProjection(record){replayed.push('projection '+record.ticket);return null;}
 )");
 r.hooks[0]->callbacks=JS_GetPropertyStr(c,global,"parentCallbacks");
 auto child=std::make_unique<Hook>();child->capture_plan=compile_plan(plan,0);
 child->callbacks=JS_GetPropertyStr(c,global,"childCallbacks");r.hooks.push_back(std::move(child));
 r.replay_dispatch=JS_GetPropertyStr(c,global,"__arkdpsReplayDispatch");
 JS_FreeValue(c,r.prefix_projection);r.prefix_projection=JS_GetPropertyStr(c,global,"declineProjection");

 const auto submit=[&](unsigned offset,unsigned invocation,Phase phase,bool planned,unsigned hook) {
  RecordHeader h{};h.ticket=base+offset;h.invocation=base+invocation;h.hook_id=hook;
  h.phase=phase;h.depth=h.active=1;h.planned_hp_omission=planned;
  h.thread_id=GetCurrentThreadId();h.thread_birth=lane.birth.load();h.scope_unavailable=true;
  h.activity_begin=h.invocation;h.activity=h.activity_begin+(phase==Phase::leave);
  h.closed_after=phase==Phase::leave;
  if(!planned){h.depth=h.active=2;h.parent=base+3;h.active_after=phase==Phase::leave?1:0;h.closed_after=false;}
  if(offset==6){h.publication_request=42;h.projection_candidate=true;}
  assert(r.lanes->publish(lane,h));r.lanes->reserved.store(h.ticket);
 };
 submit(1,1,Phase::entry,true,0);submit(2,1,Phase::leave,true,0);
 submit(3,3,Phase::entry,true,0);
 submit(4,4,Phase::entry,false,1);submit(5,4,Phase::leave,false,1);
 submit(6,3,Phase::leave,true,0);
 r.sampling_cut_header.ticket=base+3;
 for(unsigned attempt=0;r.processed_ticket<base+3;++attempt) {
  assert(attempt<32);drain_captures_with_batch(false);
  if(!r.fatal.empty())throw std::runtime_error(r.fatal+" "+r.runtime_failure.dump());
 }
 assert(r.processed_ticket==base+3&&r.closed_ticket==base+2&&r.replay_depth[0]==1);
 assert(r.receivers[0][0].id==base+3&&r.receivers[0][0].hook==r.hooks[0].get());
 assert(r.published_ticket==base&&r.delivered_sequence==0);
 r.sampling_cut_pending=false;
 for(unsigned attempt=0;r.processed_ticket<base+6;++attempt) {
  assert(attempt<32);drain_captures_with_batch(false);
  if(!r.fatal.empty())throw std::runtime_error(r.fatal+" "+r.runtime_failure.dump());
 }
 assert(r.closed_ticket==base+6&&r.replay_depth[0]==0&&r.planned_hp_edges==base+3);
 assert(r.published_ticket==base&&r.delivered_sequence==0&&r.acknowledged_sequence==0);
 script(c,"if(JSON.stringify(replayed)!==JSON.stringify(['child entry','child leave','parent leave','projection "+
        std::to_string(base+6)+"']))throw Error(JSON.stringify(replayed));");
 // A mechanically eligible run is still untrusted until its actual hook's
 // immutable plan authorizes omission. Fail before the first logical edge.
 submit(7,7,Phase::entry,true,1);submit(8,7,Phase::leave,true,1);
 const auto next=r.lanes->next_ready(base+7);
 assert(next&&next->source==CaptureLanes::Source::planned_hp_span);
 drain_captures_with_batch(false);
 assert(r.lanes->failure.load()==static_cast<unsigned>(LaneFault::replay_structure));
 assert(r.processed_ticket==base+6&&r.closed_ticket==base+6&&r.replay_depth[0]==0);
 assert(r.planned_hp_edges==base+3&&r.delivered_sequence==0&&r.acknowledged_sequence==0);
}
int main(int argc,char** argv){
 auto& r=state();r.runtime=arkdps::vm::new_runtime();r.context=JS_NewContext(r.runtime);auto* c=r.context;
 assert(JS_ArkDpsPrepareResourceErrors(c)==0);
 CaptureLanes::Config limits;limits.lane_queue={16,65536};limits.spill={16,65536};r.lanes=std::make_unique<CaptureLanes>(limits);
 arkdps::owned_js::install(c,[]()noexcept{state().lanes->poison(LaneFault::replay_structure);});
 auto global=JS_GetGlobalObject(c);function(c,global,"__pid",js_pid,0);function(c,global,"__nativeActive",js_active,0);function(c,global,"__nativeReplayHealthy",js_replay_healthy,0);function(c,global,"__nativeSamplingCheckpoint",js_sampling_checkpoint,1);
 function(c,global,"__nativePublicationResourceFailure",js_publication_resource_failure,1);
 script(c,file("native_pc/native_event_runtime/bridge.js"));script(c,file("event_probe_store.js"));script(c,file("native_pc/native_event_runtime/publication.js"));
 script(c,"const ownedEventStore=new ArkdpsEventStore();__arkdpsPublicationJournal.bindStore(ownedEventStore.view());");
 std::array<std::byte,12> clock{};set_frame(clock,30);const auto address=std::to_string(reinterpret_cast<std::uintptr_t>(clock.data()));
 Json fields=Json::array();for(unsigned i=0;i<2;++i)fields.push_back({{"field_id",i+1},{"phase","checkpoint"},{"role",i?"clock_close":"clock_open"},{"root","global_slot"},{"root_index",0},{"pointer_offsets",Json::array()},{"offset",0},{"bytes",12},{"kind","bytes"},{"guard_id",1},{"guard_side",i?"after":"before"},{"required",true}});
 Json plan{{"schema_version",1},{"complete",true},{"address","0x0"},{"profile","owned_checkpoint_test"},{"abi","win64-gp"},{"arg_count",0},{"arg_mask",0},{"max_bytes",1024},{"max_reads",16},{"globals",Json::array({address})},{"fields",fields},{"required_projections",Json::array()}};
 auto compiled=compile_plan(plan,0);r.configurations.intern(compiled);r.sampling_plan=std::make_unique<CompiledPlan>(std::move(compiled));
 script(c,"const clockAddress=ptr(BigInt('"+address+"'));let seen=[],lastRecord,terminalTest=false;function checkpointProjection(record){lastRecord=record;if(!Object.isFrozen(record)||!Object.isFrozen(record.facts))throw Error('mutable record');if(!__arkdpsVerifiedSamplingCheckpoint(record))throw Error('missing native checkpoint proof');const frame=__arkdpsReplayCheckpoint('clock_open',0,()=>clockAddress.readU32());const end=__arkdpsReplayCheckpoint('clock_close',0,()=>clockAddress.readU32());if(frame!==end)throw Error('clock changed');seen.push(frame);return {mark:{sequence:0,epoch:0,frame,game_time:frame,active:0,active_hooks:[],error:null,stopped:false,native_capture_scope_mode_epoch:0},acknowledged:0,events_after:0,events_through:0,events:[],hp_context:[],read_fields:{frame},terminal_read:terminalTest?{}:null};}");
 r.sampling_dispatch=JS_GetPropertyStr(c,global,"__arkdpsSamplingDispatch");r.prefix_projection=JS_GetPropertyStr(c,global,"checkpointProjection");r.publication_publish=JS_GetPropertyStr(c,global,"__arkdpsPublishClosedRecord");r.publication_request=JS_GetPropertyStr(c,global,"__arkdpsPublicationRequest");r.publication_retire=JS_GetPropertyStr(c,global,"__arkdpsRetirePublishedPrefix");r.initialized=true;
 if(argc==2) {
  const std::string arm=argv[1];
  if(arm=="--idle-projection") {
   // Exercise a real owned snapshot on every attempt. Decline the whole
   // projection while the scene has no usable clock, including cold retries.
   script(c,"function idleProjection(record){const point=checkpointProjection(record);return point.mark.frame===30?null:point;}");
   JS_FreeValue(c,r.prefix_projection);r.prefix_projection=JS_GetPropertyStr(c,global,"idleProjection");
   const Json timing={{"version",1},{"enabled",true},{"snapshot",true}};
   const Json fresh={{"operation","mark"},{"sampling","fresh"},{"native_timing",timing}};
   const auto start=std::chrono::steady_clock::now();
   const auto retry=Json::parse(arkdps::request_on_worker(fresh.dump()));
   const auto elapsed=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
   assert(elapsed>=100&&retry.at("retry")==true&&retry.at("mark_retry_reason")=="native_fresh_publication_not_ready");
   assert(r.sampling_retry_reason=="sampling_projection_not_ready"&&r.cold_publication_request.load()==r.sample_request);
   assert(!r.publication_ready&&r.completed_sample_request==0&&r.delivered_sequence==0&&r.acknowledged_sequence==0);
   const auto idle_attempts=r.sampling_attempts;
   assert(idle_attempts>=2&&idle_attempts<=5&&r.sampling_serial==idle_attempts);
   const auto& work=retry.at("native_async_capture").at("sampling").at("attempt_timing");
   assert(work.at("version")==1&&work.at("qpc_frequency").get<std::uint64_t>()>0);
   assert(work.at("non_cold").at("attempts")==1&&work.at("cold").at("attempts")==idle_attempts-1);
   for(const auto* kind:{"non_cold","cold"}) {
    const auto& group=work.at(kind);
    assert(group.at("max_qpc").get<std::uint64_t>()>0&&group.at("total_qpc")>=group.at("max_qpc"));
   }
   // Same request, no callbacks: a new clock still has to be observed within
   // the current deadline even if the first cold attempt declined again.
   Json continuation=fresh;continuation["sample_request"]=retry.at("native_sample_request");
   on_next_poll=[&]{assert(r.sampling_attempts==idle_attempts+1);set_frame(clock,31);};
   const auto resumed=Json::parse(arkdps::request_on_worker(continuation.dump()));
   assert(!resumed.value("retry",false)&&resumed.at("frame")==31&&r.sampling_attempts==idle_attempts+2);
   const auto& continued=resumed.at("native_async_capture").at("sampling").at("attempt_timing");
   assert(continued.at("cold").at("attempts")==idle_attempts+1&&continued.at("non_cold")==work.at("non_cold"));
   assert(r.published_ticket==0&&r.cold_publication_request.load()==0);

   // A burst arriving immediately after a refused cold projection must be
   // drained and sampled on the very next poll, without a backoff sleep.
   auto& lane=*r.lanes->lanes[0];assert(r.lanes->current()==&lane);
   auto hook=std::make_unique<Hook>();hook->capture_plan.snapshot_hp=hook->capture_plan.hp_profile=true;
   r.hooks.push_back(std::move(hook));
   set_frame(clock,30);const auto earlier=r.sampling_attempts;const auto sleeps=worker_sleeps;
   on_next_poll=[&]{
    assert(r.sampling_attempts==earlier+1&&r.cold_publication_request.load()==r.sample_request);
    assert(r.lanes->pending_publication.load()==r.sample_request&&!r.lanes->producer_request());
    on_next_poll=[&]{
     assert(r.sampling_attempts==earlier+2);
     for(unsigned ticket=1;ticket<=2;++ticket) {
      RecordHeader h{};h.ticket=ticket;h.invocation=1;h.phase=ticket==1?Phase::entry:Phase::leave;
      h.depth=h.active=1;h.thread_id=GetCurrentThreadId();h.thread_birth=lane.birth.load();
      h.closed_after=ticket==2;h.activity_begin=1;h.activity=ticket;h.scope_unavailable=true;h.planned_hp_omission=true;
      assert(r.lanes->publish(lane,h));
     }
     r.lanes->reserved.store(2);r.activity_generation.store(2);set_frame(clock,32);
    };
   };
   // Ordinary replies keep live pressure but never enumerate callback
   // timings. The next diagnostic mark still sees both cumulative samples.
   auto& counter=r.callback_timings.cell(0,0,false);
   counter.record(lane.generation.load(),10,1,8,32,false);
   auto ordinary=fresh;ordinary.erase("native_timing");
   const auto active=Json::parse(arkdps::request_on_worker(ordinary.dump()));
   const auto& pressure=active.at("native_async_capture");
   assert(pressure.at("lane_metrics").size()==1&&pressure.at("queue_age_available")==true);
   const auto& skipped=pressure.at("callback_timing");
   assert(skipped.at("available")==false&&skipped.at("reason")=="not_requested"&&!skipped.contains("samples"));
   counter.record(lane.generation.load(),12,1,8,32,false);
   r.callback_timings.system_cell(0,0,false).record(lane.generation.load(),1,3,8);
   assert(!active.value("retry",false)&&active.at("frame")==32&&worker_sleeps==sleeps+2);
   assert(r.sampling_attempts==earlier+3&&r.processed_ticket==2&&r.closed_ticket==2&&r.published_ticket==2);
   assert(!active.at("native_async_capture").at("sampling").contains("published_checkpoint"));
   assert(r.acknowledged_sequence==0&&r.delivered_sequence==0&&!r.lanes->failure.load()&&r.fatal.empty());
   // The worker has captured a quiet, independent point. A delayed HP pair
   // can reach this cut while the physical close still trails it. An open
   // replay stack must block the receipt, even when all tickets are present.
   const auto held_point=[&](Json mark,unsigned head) {
    const auto before=r.sampling_attempts;
    const auto polls=worker_sleeps;
    const auto previous=r.published_ticket;
    const auto cut=previous+2;
    set_frame(clock,head);
    r.lanes->reserved.store(cut);
    on_next_poll=[&]{
     assert(r.sampling_cut_pending&&r.sampling_cut_header.ticket==cut);
     assert(r.lanes->pending_publication.load()==r.sample_request&&!r.lanes->producer_request());
     assert(r.processed_ticket==previous&&r.sampling_attempts==before+1);
     set_frame(clock,head+1); // must never replace the already owned point
     for(unsigned i=0;i<2;++i) {
      RecordHeader h{};h.ticket=previous+1+i;h.invocation=previous+1;
      h.phase=i?Phase::leave:Phase::entry;h.depth=1;h.active=i?2:1;h.active_after=i;
      h.thread_id=GetCurrentThreadId();h.thread_birth=lane.birth.load();
      h.activity_begin=h.invocation;h.activity=h.ticket;h.scope_unavailable=true;
      h.planned_hp_omission=true;h.capture_concurrent=bool(i);
      assert(r.lanes->publish(lane,h));
     }
     r.replay_depth[1]=1;
     on_next_poll=[&]{
      assert(r.processed_ticket==cut&&r.closed_ticket<cut&&r.sampling_cut_pending);
      assert(r.published_ticket==previous&&r.sampling_attempts==before+1);
      r.replay_depth[1]=0;
     };
    };
    const auto point=Json::parse(arkdps::request_on_worker(mark.dump()));
    if(point.value("retry",false))throw std::runtime_error("ready held cut timed out on active worker");
    assert(point.at("frame")==head&&worker_sleeps==polls+2&&r.sampling_attempts==before+2);
    assert(r.published_ticket==cut&&r.closed_ticket==2&&!r.sampling_cut_pending);
    const auto& counters=point.at("native_async_capture");
    const auto& sample=counters.at("sampling");
    const auto& table=counters.at("callback_timing");
    if(mark.contains("native_timing")) {
     assert(table.at("selection")=="xorshift_block_1_in_128");
     assert(table.at("system_reads").at("selection")=="xorshift_block_disjoint_1_in_64");
     assert(table.at("samples").size()==1&&table.at("samples")[0].at("sample_count")==2);
     assert(table.at("samples")[0].at("sample_sum_qpc")==22);
    } else {
     assert(table.at("available")==false&&table.at("reason")=="not_requested"&&!table.contains("samples"));
    }
    const auto& proof=sample.at("published_checkpoint");
    assert(proof.at("kind")==mark.at("sampling")&&proof.at("ticket")==std::to_string(cut));
    assert(proof.at("serial")==sample.at("serial")&&proof.at("request")==sample.at("completed_request"));
    assert(proof.at("mode_epoch")==counters.at("published_mode_epoch")&&proof.at("queue_epoch")==counters.at("queue_epoch"));
    assert(r.acknowledged_sequence==0&&r.delivered_sequence==0);
    return point.at("native_publication").at("token").get<std::string>();
   };
   const auto opening=held_point(fresh,33);
   const auto confirmation=held_point(Json{{"operation","mark"},{"sampling","confirm"},{"publication_token",opening}},35);
   assert(opening!=confirmation);
   // Closing a normal point cannot satisfy a terminal fence or manufacture
   // a raw close. A silent declined projection still needs bounded retries.
   const auto attempts=r.sampling_attempts;
   set_frame(clock,30);
   auto disabled=fresh;disabled["native_timing"]["enabled"]=false;
   const auto trailing=Json::parse(arkdps::request_on_worker(disabled.dump()));
   assert(trailing.at("retry")==true&&r.sampling_attempts-attempts<=5);
   assert(!trailing.at("native_async_capture").at("sampling").contains("attempt_timing"));
   assert(!trailing.at("native_async_capture").at("sampling").contains("publication_work"));
   const auto& off=trailing.at("native_async_capture").at("callback_timing");
   assert(off.at("enabled")==false&&off.at("samples").empty()&&!off.contains("system_reads"));
   assert(r.lanes->producer_request()==r.sample_request);
   assert(r.sampling_cold_work.attempts+r.sampling_non_cold_work.attempts==attempts);
   assert(r.closed_ticket==2&&r.published_ticket==6&&r.processed_ticket==6);
   const auto post_idle=r.sampling_attempts;
   const auto terminal=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"terminal\"}"));
   assert(terminal.at("retry")==true&&r.sampling_attempts==post_idle&&r.published_ticket==6);
   assert(r.lanes->producer_request()==r.sample_request);
   const auto& waiting=terminal.at("native_async_capture").at("sampling");
   const auto& proof=waiting.at("published_checkpoint");
   assert(waiting.at("kind")=="terminal"&&proof.at("kind")=="confirm"&&proof.at("ticket")=="6");
   assert(proof.at("request")==waiting.at("completed_request")&&proof.at("request")!=waiting.at("request"));
   assert(proof==trailing.at("native_async_capture").at("sampling").at("published_checkpoint"));
   std::cout<<"ACTIVE_HELD_POINT fresh=33 confirm=35 processed=6 closed=2 idle_attempts="
            <<post_idle-attempts<<" terminal=blocked\n";
   std::cout<<"PASS_NATIVE_SAMPLING_CHECKPOINT cold idle attempts="<<idle_attempts<<" elapsed_ms="<<elapsed
            <<" no-hook refresh and immediate active replay\n";return 0;
  }
  if(arm=="--mark-backlog") {
   constexpr unsigned records=8192;
   CaptureLanes::Config ready;ready.lane_queue={records,records*sizeof(RecordHeader)};ready.spill={16,65536};
   r.lanes=std::make_unique<CaptureLanes>(ready);
   auto& lane=*r.lanes->lanes[0];assert(r.lanes->current()==&lane);
   auto hook=std::make_unique<Hook>();
   hook->capture_plan.snapshot_hp=hook->capture_plan.hp_profile=true;
   r.hooks.push_back(std::move(hook));
   for(unsigned ticket=1;ticket<=records;++ticket) {
    const bool entry=ticket%2==1;
    RecordHeader h{};h.ticket=ticket;h.invocation=entry?ticket:ticket-1;
    h.phase=entry?Phase::entry:Phase::leave;h.depth=h.active=1;
    h.thread_id=GetCurrentThreadId();h.thread_birth=lane.birth.load();h.closed_after=!entry;
    h.activity_begin=h.invocation;h.activity=entry?h.activity_begin:h.activity_begin+1;
    h.scope_unavailable=true;h.planned_hp_omission=true;
    assert(r.lanes->publish(lane,h));
   }
   r.lanes->reserved.store(records);
   // Split the same published run at both open and closed boundaries. A
   // held sampling cut stops replay even when its next edge is already owned.
   r.sampling_cut_pending=true;
   r.sampling_cut_kind=r.sample_kind;
   r.sampling_cut_header.publication_request=r.sample_request;
   bool saw_span=false;
   for(const unsigned cut:{1u,2u,19u,60u,61u,127u}) {
    const auto next=r.lanes->next_ready(r.processed_ticket+1);
    assert(next);
    saw_span|=next->source==CaptureLanes::Source::planned_hp_span;
    r.sampling_cut_header.ticket=cut;
    for(unsigned attempt=0;r.processed_ticket<cut;++attempt) {
     assert(attempt<32);
     drain_captures_with_batch(false);
     assert(r.fatal.empty()&&r.lanes->failure.load()==0);
    }
    assert(r.processed_ticket==cut&&r.closed_ticket==cut-cut%2);
    assert(r.replay_depth[0]==cut%2&&r.planned_hp_edges==cut);
    const auto& parent=r.receivers[0][0];
    assert(parent.id==(cut%2?cut:0)&&parent.hook==(cut%2?r.hooks[0].get():nullptr));
    assert(parent.planned_hp_omission==bool(cut%2)&&JS_IsUndefined(parent.receiver));
    assert(!r.publication_ready&&r.published_ticket==0&&r.delivered_sequence==0&&r.acknowledged_sequence==0);
   }
   assert(saw_span);
   r.sampling_cut_pending=false;
   Json command={{"operation","mark"},{"sampling","fresh"}}, reply;
   const auto started=std::chrono::steady_clock::now();
   unsigned requests=0;
   do {
    assert(++requests<=32);
    reply=Json::parse(arkdps::request_on_worker(command.dump()));
    if(reply.value("retry",false))command["sample_request"]=reply.at("native_sample_request");
   }while(reply.value("retry",false));
   const double elapsed=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();
   const auto backlog_sleeps=worker_sleeps;
   assert(r.published_ticket==records&&r.processed_ticket==records&&r.closed_ticket==records);
   assert(r.planned_hp_edges==records&&r.lanes->failure.load()==0&&r.acknowledged_sequence==0);
   // The next reserved ticket has no acquired record. A frozen prefix must
   // wait without repeatedly sampling it or publishing past that ticket.
   r.lanes->reserved.store(records+1);
   const auto waiting_attempts=r.sampling_attempts;
   const auto waiting=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\"}"));
   const auto frozen_attempts=r.sampling_attempts-waiting_attempts;
   std::cout<<"MARK_BACKLOG edges="<<records<<" sleeps="<<backlog_sleeps<<" requests="<<requests
            <<" elapsed_ms="<<elapsed<<" unavailable_sleeps="<<worker_sleeps-backlog_sleeps
            <<" frozen_attempts="<<frozen_attempts<<std::endl;
   assert(waiting.at("retry")==true&&r.sampling_cut_pending&&r.processed_ticket==records&&r.closed_ticket==records);
   assert(!r.lanes->producer_request()&&r.lanes->pending_publication.load()==r.sample_request);
   assert(backlog_sleeps==0&&worker_sleeps>backlog_sleeps&&frozen_attempts==1);
   check_interrupted_planned_parent(r,global,plan);
   std::cout<<"PASS_NATIVE_SAMPLING_CHECKPOINT fresh mark drains ready work and waits for missing input\n";return 0;
  }
  if(arm=="--parse-resource"||arm=="--journal-resource") {
   if(arm=="--parse-resource")JS_SetMemoryLimit(r.runtime,1);
   else {
    original_publication=JS_DupValue(c,r.publication_publish);JS_FreeValue(c,r.publication_publish);
    r.publication_publish=JS_NewCFunction(c,constrained_publication,"constrainedPublication",3);
   }
   assert(!sample_checkpoint(r,1));JS_SetMemoryLimit(r.runtime,SIZE_MAX);
   assert(!r.replay_active&&!r.replay_unsafe&&!arkdps::owned_js::binding().active);
   assert(r.lanes->failure.load()==0&&r.fatal.empty()&&r.runtime_failure.is_null());
   assert(r.sampling_retry_reason=="sampling_publication_resource_unavailable");
   assert(!r.publication_ready&&r.completed_sample_request==0&&r.published_sequence==0);
   script(c,"if(__arkdpsPublicationJournal.failure!==null||__arkdpsPublicationJournal.serial!==0)throw Error('resource failure changed journal');");
   if(arm=="--journal-resource"){
    JS_FreeValue(c,r.publication_publish);r.publication_publish=original_publication;original_publication=JS_UNDEFINED;
   }
   assert(sample_checkpoint(r,1));assert(r.completed_sample_request==1&&r.lanes->failure.load()==0);
   std::cout<<"PASS_NATIVE_SAMPLING_CHECKPOINT "<<arm<<" actual VM allocation failure retries without poisoning or losing lease\n";return 0;
  }
  if(arm=="--mode-commit") {
   function(c,global,"__constrainHeap",constrain_heap,0);
   script(c,"function exactMode(enabled,barrier){const receipt={version:1,mode_epoch:barrier.mode_epoch,desired_mode:enabled?'all':'local',desired_mode_bit:enabled?1:0};__constrainHeap();return receipt;}");
   r.mode_install=JS_GetPropertyStr(c,global,"exactMode");r.desired_mode=0;
   configure_mode(Json{{"autochess_enabled",true}});JS_SetMemoryLimit(r.runtime,SIZE_MAX);
   assert(r.desired_mode==1&&r.capture_mode_epoch.load()==1&&r.lanes->failure.load()==0);
   std::cout<<"PASS_NATIVE_SAMPLING_CHECKPOINT mode native commit requires no allocation after JS history commit\n";return 0;
  }
  if(arm=="--retire-ack") {
   // An ACK runs the worker retirement hook with the acknowledged watermark, and
   // retirement never drops the newest certificate because select()/mark() own it.
   script(c,"globalThis.__arkdpsRetireCalls=[];const __retireAcknowledged=__arkdpsPublicationJournal.retireAcknowledged;"
     "__arkdpsPublicationJournal.retireAcknowledged=function(acknowledged){__arkdpsRetireCalls.push(acknowledged);return __retireAcknowledged.call(this,acknowledged);};");
   const auto mark=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\"}"));
   assert(!mark.value("retry",false)&&mark.contains("native_publication"));
   const auto first=mark.at("native_publication").at("token").get<std::string>();
   const auto ack=Json::parse(arkdps::request_on_worker("{\"operation\":\"ack\",\"sequence\":0}"));
   assert(ack.value("error",Json()).is_null()&&ack.value("acknowledged",-1)==0);
   script(c,"if(__arkdpsRetireCalls.length!==1||__arkdpsRetireCalls[0]!==0)throw Error('ACK did not run retirement with its watermark');"
     "if(__arkdpsPublicationJournal.select('"+first+"')===null)throw Error('newest certificate retired');");
   // Once a later certificate exists the superseded prefix is dead weight: the
   // ACKed certificate can never answer another read, the live one still can.
   assert(sample_checkpoint(r,7));
   const auto live=r.completed_sample_token;
   script(c,"if(__arkdpsPublicationJournal.marks.length!==2)throw Error('expected two certificates');"
     "if(__arkdpsPublicationJournal.retireAcknowledged(1).retired!==1)throw Error('superseded certificate did not retire');"
     "if(__arkdpsPublicationJournal.select('"+first+"')!==null)throw Error('superseded certificate survived');"
     "if(__arkdpsPublicationJournal.select('"+live+"')===null)throw Error('live certificate retired');");
   assert(live!=first&&r.lanes->failure.load()==0&&r.fatal.empty());
   std::cout<<"PASS_NATIVE_SAMPLING_CHECKPOINT ACK runs retirement on its watermark and retires only the superseded prefix\n";return 0;
  }
  if(arm=="--publication-budget") {
   script(c,"__arkdpsPublicationJournal.maxBytes=300;");
   const auto retry=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\"}"));
   assert(retry.at("retry")==true&&retry.at("mark_retry_reason")=="native_fresh_publication_not_ready");
   assert(r.sampling_retry_reason=="native_publication_projection_unavailable");
   assert(r.lanes->failure.load()==0&&r.publication_failure.is_null());
   assert(!r.publication_ready&&r.completed_sample_request==0&&r.published_sequence==0);
   script(c,"__arkdpsPublicationJournal.maxBytes=6291456;");
   const auto ready=Json::parse(arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","fresh"},{"sample_request",retry.at("native_sample_request")}}.dump()));
   assert(!ready.value("retry",false)&&r.lanes->failure.load()==0&&r.completed_sample_request!=0);
   std::cout<<"PASS_NATIVE_SAMPLING_CHECKPOINT oversize projection preserves journal and same transaction retries\n";return 0;
  }
  if(arm=="--gap") {
   script(c,"function badProjection(){try{__arkdpsReplayGap('unverified cold metadata private-token:8',{role:'clock_open',checkpoint:0,field_id:1});}catch(error){}return null;}");
   JS_FreeValue(c,r.prefix_projection);r.prefix_projection=JS_GetPropertyStr(c,global,"badProjection");
  } else if(arm=="--receipt"||arm=="--receipt-type") {
   script(c,arm=="--receipt"?"function badPublication(){return {};}":"function badPublication(){return [];}");
   JS_FreeValue(c,r.publication_publish);r.publication_publish=JS_GetPropertyStr(c,global,"badPublication");
  } else return 2;
  bool rejected=false;
  try{sample_checkpoint(r,1);}catch(const std::exception& error){
   const std::string detail=error.what();
   if(arm=="--gap") {
    assert(detail.rfind("native_sampling_failure:v1,s=3,c=0,j=0; native_sampling_gap:v1,t=0,r=1,p=0,f=1,g=1,m=8,k=1,q=",0)==0);
    assert(detail.find("private-token")==std::string::npos);
   } else assert(detail==(arm=="--receipt"?"native_sampling_failure:v1,s=6,c=0,j=403":"native_sampling_failure:v1,s=5,c=0,j=306"));
   rejected=true;
  }
  assert(rejected&&!r.publication_ready&&r.published_ticket==0&&r.completed_sample_request==0&&r.lanes->reserved.load()==0);
  arkdps::owned_js::end();for(auto value:{r.sampling_dispatch,r.prefix_projection,r.publication_publish,r.publication_request,r.publication_retire,global})JS_FreeValue(c,value);JS_FreeContext(c);JS_FreeRuntime(r.runtime);
  std::cout<<"PASS_NATIVE_SAMPLING_CHECKPOINT "<<arm<<" rejects without advancing publication; bounded diagnostic\n";return 0;
 }
 assert(argc==1);
 // An ordinary wire read and a terminal read with reserved metadata both
 // preserve nested data. Neither may advance the delivered prefix over a gap.
 script(c,R"JS(
  function testWireRead(command,forWire) {
   if(forWire!==true) throw Error('wire request must be worker-selected');
   const event={sequence:command.test_sequence,value:{name:'尾部 } \"',pieces:[null,3]}};
   const result={events:[event],error:null,retry:false};
   if(command.operation==='terminal_read')Object.assign(result,{
    native_async_capture:'untrusted',native_quiet_boundary_version:1,native_deferred_callbacks:7});
   return result;
  }
 )JS");
 const auto journal_request=r.publication_request;
 r.publication_request=JS_GetPropertyStr(c,global,"testWireRead");
 for(const auto* operation:{"read","terminal_read"}) {
  r.delivered_sequence=0;
  Json request={{"operation",operation},{"after",0},{"through",1},{"test_sequence",2}};
  const auto gap=Json::parse(arkdps::request_on_worker(request.dump()));
  assert(r.delivered_sequence==0&&gap.at("events").at(0).at("sequence")==2);
  request["test_sequence"]=1;
  const auto result=Json::parse(arkdps::request_on_worker(request.dump()));
  assert(r.delivered_sequence==1&&result.at("native_async_capture").at("delivered_event_sequence")==0);
  assert(!result.contains("native_quiet_boundary_version")&&!result.contains("native_deferred_callbacks"));
  assert(result.at("events").at(0).at("value").at("name")==u8"尾部 } \"");
  assert(result.at("events").at(0).at("value").at("pieces")==Json::array({nullptr,3}));
 }
 JS_FreeValue(c,r.publication_request);r.publication_request=journal_request;r.delivered_sequence=0;
 // No hook traffic: two real samples retain raw=0, sequence=0 and read new bytes.
 r.sample_request=1;assert(sample_checkpoint(r,1));const auto first=r.completed_sample_token;
 assert(r.published_ticket==0&&r.processed_ticket==0&&r.closed_ticket==0&&r.lanes->reserved.load()==0);
 set_frame(clock,31);r.capture_paused.store(true);r.sample_request=2;assert(sample_checkpoint(r,2));assert(first!=r.completed_sample_token);
 script(c,"if(seen.join(',')!=='30,31')throw Error('stale snapshot reused');");
 // Native activity/open prefix prevents checkpoint publication.
 const auto serial=r.sampling_serial;r.active.store(1);assert(!sample_checkpoint(r,3));r.active.store(0);
 r.lanes->reserved.store(1);assert(!sample_checkpoint(r,3));r.lanes->reserved.store(0);assert(r.sampling_serial==serial);
 // Changed independent closing clock is discarded, preserving actual failure.
 set_frame(clock,40);ChangingRead changing{&clock};assert(!sample_checkpoint(r,3,change_clock,&changing));assert(r.sampling_serial==serial);assert(r.cold_publication_request.load()==3);
 set_frame(clock,42);r.cold_publication_request.store(0);
 // A retry reuses its request, then completes without a new hook.
 r.sample_request=0;r.completed_sample_request=0;r.active.store(1);
 on_next_poll=[&]{
  assert(r.lanes->pending_publication.load()==1&&!r.lanes->producer_request());
  on_next_poll=[&]{
   assert(r.lanes->producer_request()==1&&r.producer_grants==1);
   // Existing bounded claim and attempt accounting survives continuation.
   auto& lanes=*r.lanes;
   assert(claim_publication(*r.sampling_plan,lanes.producer_request(),1,lanes.publication_claim,lanes.publication_attempts,&lanes));
   lanes.publication_claim.store(0);
  };
 };
 const auto pending=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\"}"));assert(pending.at("retry")==true);
 const auto request=pending.at("native_sample_request").get<std::string>();
 const auto retry=Json::parse(arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","fresh"},{"sample_request",request}}.dump()));assert(retry.at("native_sample_request")==request);assert(r.lanes->request_serial.load()==1);
 assert(!on_next_poll&&r.lanes->producer_request()==1&&r.lanes->publication_attempts.load()==1&&r.producer_grants==1);
 r.active.store(0);const auto ready=Json::parse(arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","fresh"},{"sample_request",request}}.dump()));assert(ready.at("frame")==42);assert(ready.at("native_sample_request")==request);
 assert(!r.lanes->producer_request()&&!r.lanes->pending_publication.load());
 {
  auto& lanes=*r.lanes;
  const auto attempt=[&](std::uint64_t id) {
   const bool ok=claim_publication(*r.sampling_plan,id,1,lanes.publication_claim,lanes.publication_attempts,&lanes);
   if(ok)assert(lanes.publication_claim.exchange(0)==id);
   else assert(!lanes.publication_claim.load());
   return ok;
  };
  // A delayed candidate from an earlier request cannot open a held
  // projection, consume a new allowance or refresh an exhausted one.
  lanes.worker_publication.store(101);lanes.pending_publication.store(101);
  assert(!attempt(101)&&!attempt(1));
  lanes.worker_publication.store(0);
  assert(attempt(101)&&!attempt(1)&&attempt(101)&&!attempt(101));
  lanes.pending_publication.store(102);
  assert(!attempt(101)&&attempt(102)&&lanes.publication_attempts.load()==1);
  lanes.pending_publication.store(0);
 }
 // Confirm validates the retained opening token and captures CURRENT state.
 set_frame(clock,43);const auto closed=Json::parse(arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","confirm"},{"publication_token",ready.at("native_publication").at("token")}}.dump()));
 assert(closed.at("frame")==43&&closed.at("native_publication").at("token")!=ready.at("native_publication").at("token"));
 assert(r.lanes->reserved.load()==0&&r.lanes->failure.load()==0);
 const auto ids=r.lanes->request_serial.load();
 const auto expired=Json::parse(arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","confirm"},{"publication_token","0:99999"}}.dump()));assert(expired.at("retry")==true&&r.lanes->request_serial.load()==ids);
 bool wrong_binding=false;try{arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","fresh"},{"sample_request",closed.at("native_sample_request")}}.dump());}catch(const std::exception& error){wrong_binding=std::string(error.what()).find("transaction binding")!=std::string::npos;}assert(wrong_binding&&r.lanes->failure.load()==0);

 // Reject an inconsistent internal opening result before granting an ID.
 const auto original_opening_request=r.publication_request;
 script(c,"function mismatchedOpening(){return {retained_opening:'other'}}");
 r.publication_request=JS_GetPropertyStr(c,global,"mismatchedOpening");
 bool mismatch=false;
 try {arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","confirm"},
                         {"publication_token",closed.at("native_publication").at("token")}}.dump());}
 catch(const std::exception& error){mismatch=std::string(error.what())=="opening publication mismatch";}
 JS_FreeValue(c,r.publication_request);r.publication_request=original_opening_request;
 assert(mismatch&&r.lanes->request_serial.load()==ids&&!r.lanes->failure.load());
 // A confirm continuation retains its already-admitted exact transaction
 // authority even after its opening certificate ages out of the journal.
 const auto opening=closed.at("native_publication").at("token").get<std::string>();
 r.active.store(1);
 const auto waiting_confirm=Json::parse(arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","confirm"},{"publication_token",opening}}.dump()));
 const auto continuation=waiting_confirm.at("native_sample_request").get<std::string>();
 assert(waiting_confirm.at("retry")==true);r.active.store(0);
 // Drive real native-owned publications without completing the pending ID;
 // this fixture isolates certificate retention from replay workload timing.
 for(unsigned i=0;i<260;++i)assert(sample_checkpoint(r,std::stoull(continuation)+1000));
 assert(r.sample_request==std::stoull(continuation)&&r.completed_sample_request!=r.sample_request);
 const auto admitted_count=r.lanes->request_serial.load();
 const auto stale_new=Json::parse(arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","confirm"},{"publication_token",opening}}.dump()));
 assert(stale_new.at("mark_retry_reason")=="native_publication_token_expired"&&r.lanes->request_serial.load()==admitted_count);
 const Json base{{"operation","mark"},{"sampling","confirm"},{"publication_token",opening},{"sample_request",continuation}};
 for(unsigned fault=0;fault<4;++fault){auto bad=base;
  if(fault==0)bad["sample_request"]=std::to_string(std::stoull(continuation)+1);
  if(fault==1)bad["sampling"]="fresh";
  if(fault==2)bad["publication_token"]="0:forged";
  if(fault==3)r.capture_mode_epoch.store(1);
  bool rejected=false;try{arkdps::request_on_worker(bad.dump());}catch(const std::exception& error){
   const std::string message=error.what();rejected=message=="sample request no longer active"||message=="sample request transaction binding changed";}
  r.capture_mode_epoch.store(0);assert(rejected&&r.lanes->request_serial.load()==admitted_count&&r.lanes->failure.load()==0);
 }
 const auto resumed=Json::parse(arkdps::request_on_worker(base.dump()));
 assert(resumed.at("native_sample_request")==continuation&&resumed.at("frame")==43
  &&resumed.at("native_publication").at("token")!=opening&&r.lanes->request_serial.load()==admitted_count);
 // Model later ordinary publications without changing the already-completed
 // transaction's certificate slot: the expiry reply must not mint a new
 // certificate under the same completed ID. Host cancellation is separate.
 const auto completed_id=r.completed_sample_request;const auto completed_token=r.completed_sample_token;
 for(unsigned i=0;i<260;++i)assert(sample_checkpoint(r,completed_id+1000));
 r.completed_sample_request=completed_id;r.completed_sample_token=completed_token;
 const auto completed_attempts=r.sampling_attempts;
 const auto completed_expired=Json::parse(arkdps::request_on_worker(base.dump()));
 assert(completed_expired.at("mark_retry_reason")=="native_publication_token_expired"
  &&completed_expired.at("native_sample_request")==continuation
  &&r.sampling_attempts==completed_attempts&&r.completed_sample_token==completed_token
  &&r.lanes->request_serial.load()==admitted_count&&r.lanes->failure.load()==0);

 // A different mode cannot resume an old request. Missing an explicit retry
 // identity starts a new transaction, even while an earlier one is pending.
 r.active.store(1);const auto old_mode=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\"}"));
 const auto old_request=old_mode.at("native_sample_request").get<std::string>();r.capture_mode_epoch.store(1);
 bool wrong_mode=false;try{arkdps::request_on_worker(Json{{"operation","mark"},{"sampling","fresh"},{"sample_request",old_request}}.dump());}catch(const std::exception& error){wrong_mode=std::string(error.what()).find("transaction binding")!=std::string::npos;}assert(wrong_mode);
 const auto new_mode=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\"}"));
 assert(new_mode.at("retry")==true&&new_mode.at("native_sample_request")!=old_request);
 r.capture_mode_epoch.store(0);r.active.store(0);
 const auto reset_mode=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\"}"));
 assert(!reset_mode.value("retry",false)&&reset_mode.at("frame")==43&&r.lanes->failure.load()==0);

 // Even a real checkpoint cannot publish a copied terminal without live fence proof.
 const auto before_terminal_attempts=r.sampling_attempts;const auto before_terminal_published=r.completed_sample_token;
 const auto nonterminal=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"terminal\"}"));
 assert(nonterminal.at("retry")==true&&r.sampling_attempts==before_terminal_attempts&&r.completed_sample_token==before_terminal_published);
 script(c,"terminalTest=true;");const auto before_terminal=r.completed_sample_token;assert(!sample_checkpoint(r,44));assert(r.completed_sample_token==before_terminal);
 // A genuine quiet terminal fence permits the complete terminal endpoint.
 std::uintptr_t singleton=0;const auto* singleton_bytes=reinterpret_cast<const std::byte*>(&singleton);
 assert(r.terminal_fence.certify_singleton(singleton_bytes,sizeof singleton));
 assert(r.terminal_fence.add(reinterpret_cast<std::uintptr_t>(&singleton),singleton_bytes,sizeof singleton));
 r.terminal_fence.ticket=0;r.terminal_fence.activity=r.activity_generation.load();r.terminal_fence.verified=true;
 script(c,"checkpointProjection=(original=>record=>{const p=original(record);if(terminalTest){const m=p.mark,b={sequence:m.sequence,epoch:m.epoch,frame:m.frame,game_time:m.game_time};m.terminal_boundary=b;p.terminal_read={...m,terminal_only:true,terminal_read_version:1,retry:false,after:0,through:0,events:[],hp_context:[],terminal_boundary:b};}return p;})(checkpointProjection);");
 JS_FreeValue(c,r.prefix_projection);r.prefix_projection=JS_GetPropertyStr(c,global,"checkpointProjection");
 assert(sample_checkpoint(r,44));assert(r.completed_sample_token!=before_terminal);
 script(c,"if(__arkdpsPublicationJournal.latest.mark.native_publication.terminal_verified!==true)throw Error('terminal endpoint not verified');");
 const auto before_fast_attempts=r.sampling_attempts,before_fast_requests=r.lanes->request_serial.load();
 const auto fast=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"terminal\"}"));
 assert(fast.at("native_publication").at("terminal_verified")==true&&fast.at("native_publication").at("token")==r.completed_sample_token);
 assert(r.sampling_attempts==before_fast_attempts&&r.lanes->request_serial.load()==before_fast_requests);
 // A newly verified destroy fence cannot authorize an older retained terminal
 // point merely because its mode and witness bytes happen to be unchanged.
 const auto previous_terminal=r.published_token;const auto before_new_fence_attempts=r.sampling_attempts;
 r.lanes->reserved.store(2);r.processed_ticket=2;r.closed_ticket=2;
 r.activity_generation.store(r.terminal_fence.activity+2);
 r.terminal_fence.ticket=2;r.terminal_fence.activity=r.activity_generation.load();
 const auto next_terminal=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"terminal\"}"));
 assert(next_terminal.at("native_publication").at("closed_ticket")=="2");
 assert(next_terminal.at("native_publication").at("token")!=previous_terminal);
 assert(r.sampling_attempts>before_new_fence_attempts);
 const auto terminal_token=r.completed_sample_token;singleton=1;
 assert(!sample_checkpoint(r,45));assert(r.completed_sample_token==terminal_token);
 const auto invalid_terminal=Json::parse(arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"terminal\"}"));
 assert(invalid_terminal.at("retry")==true&&r.completed_sample_token==terminal_token);
 r.terminal_fence.clear();script(c,"terminalTest=false;");
 const auto before_control=r.lanes->request_serial.load();r.desired_mode=0;
 const auto control=Json::parse(arkdps::request_on_worker("{\"operation\":\"configure_mode\",\"autochess_enabled\":false}"));
 assert(control.at("applied")==true&&control.at("desired_mode")=="local"&&r.lanes->request_serial.load()==before_control);
 bool legacy_rejected=false;try{arkdps::request_on_worker("{\"operation\":\"mark\"}");}catch(const std::exception& error){legacy_rejected=std::string(error.what())=="native mark requires a sampling transaction";}
 assert(legacy_rejected&&r.lanes->request_serial.load()==before_control);
 bool preference_rejected=false;try{arkdps::request_on_worker("{\"operation\":\"mark\",\"sampling\":\"fresh\",\"autochess_enabled\":false}");}catch(const std::exception& error){preference_rejected=std::string(error.what())=="native preference requires mode control";}
 assert(preference_rejected&&r.lanes->request_serial.load()==before_control);
 // Ordinary objects cannot mint checkpoint evidence or publish a forged kind.
 script(c,"if(__arkdpsVerifiedSamplingCheckpoint(lastRecord))throw Error('lease escaped');const reused=new ArkdpsPublicationJournal();if(!reused.publish(lastRecord,{}).native_publication_failure)throw Error('brand reused');globalThis.__arkdpsConsumeSamplingCheckpoint=()=>true;if(__arkdpsVerifiedSamplingCheckpoint({kind:'sampling_checkpoint'}))throw Error('forged brand');const bad=new ArkdpsPublicationJournal();const failure=bad.publish({version:1,kind:'sampling_checkpoint',edge:'checkpoint',ticket:'0',sampling_serial:'99',activity_begin:'0',activity_end:'0',closed_after:true,active_after:0},{});if(!failure.native_publication_failure)throw Error('forged publication accepted');");
 // Structural capture faults poison rather than become an endless busy retry.
 r.sampling_plan->plan->max_reads=0;bool structural=false;try{sample_checkpoint(r,46);}catch(const std::exception& error){structural=std::string(error.what())=="native_sampling_failure:v1,s=1,c="+std::to_string(static_cast<unsigned>(LaneFault::publication_failure))+",j=0";}assert(structural&&r.lanes->failure.load()==static_cast<unsigned>(LaneFault::publication_failure));
 arkdps::owned_js::end();for(auto value:{r.sampling_dispatch,r.prefix_projection,r.publication_publish,r.publication_request,r.publication_retire,global})JS_FreeValue(c,value);JS_FreeContext(c);JS_FreeRuntime(r.runtime);
 std::cout<<"PASS_NATIVE_SAMPLING_CHECKPOINT no hooks/paused/raw0/seq0/new clock/retry/confirm/active/open prefix/changed clock/forged brand\n";
 return 0;
}
