// Self-owned engine boundary test. No detours or process attachment are enabled.
extern "C" {
#include <quickjs.h>
}
// Count only production heap walks. The fixture can still take independent
// full measurements to verify the allocator counter without a timing gate.
static unsigned engine_heap_walks=0;
static void measured_heap_walk(JSRuntime* rt,JSMemoryUsage* usage) {
 ++engine_heap_walks;JS_ComputeMemoryUsage(rt,usage);
}
#define JS_ComputeMemoryUsage measured_heap_walk
#include "../native_pc/native_event_runtime/engine.cpp"
#undef JS_ComputeMemoryUsage
#include <cassert>
#include <fstream>
#include <iostream>
#include <cstdlib>
#include <new>
static thread_local bool fail_next_native_allocation=false;
static thread_local unsigned native_allocation_failures=0;
__attribute__((noinline)) void* operator new(std::size_t size){
 if(fail_next_native_allocation){fail_next_native_allocation=false;++native_allocation_failures;throw std::bad_alloc();}
 if(auto* value=std::malloc(size?size:1))return value;
 throw std::bad_alloc();
}
__attribute__((noinline)) void* operator new[](std::size_t size){return ::operator new(size);}
__attribute__((noinline)) void operator delete(void* value)noexcept{std::free(value);}
__attribute__((noinline)) void operator delete[](void* value)noexcept{std::free(value);}
__attribute__((noinline)) void operator delete(void* value,std::size_t)noexcept{std::free(value);}
__attribute__((noinline)) void operator delete[](void* value,std::size_t)noexcept{std::free(value);}
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wreturn-type"
#define main unused_hp_semantics_main
#include "owned_hp_observation_test.cpp"
#undef main
#pragma GCC diagnostic pop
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
static JSValue invalidate_binding(JSContext*,JSValueConst,int,JSValueConst* args){
 std::int32_t kind=0;JS_ToInt32(state().context,&kind,args[0]);auto& owner=owned::binding();
 switch(kind){case 0:owned::end();break;case 1:state().replay_active=false;break;case 2:owned::error(Error::missing_plan_field);owned::error(Error::ok);break;case 3:++owner.hp_mode;break;case 4:owner.hp_phase=Phase::checkpoint;break;case 5:++owner.hp_root;break;case 6:++owner.hp_checkpoint;break;case 7:owner.hp_plan=nullptr;break;case 8:owner.error=static_cast<Error>(11);break;case 9:owned::error(Error::field_unreadable);break;}
 return JS_UNDEFINED;
}
static void script(JSContext* c,const std::string& text){auto result=JS_Eval(c,text.data(),text.size(),"owned-batch.js",JS_EVAL_TYPE_GLOBAL);if(JS_IsException(result))throw std::runtime_error(exception(c));JS_FreeValue(c,result);}
static JSValue exception_without_pending_value(JSContext*,JSValueConst,int,JSValueConst*){return JS_EXCEPTION;}
static JSValue arm_native_allocation_failure(JSContext*,JSValueConst,int,JSValueConst*){
 assert(state().replay_active&&owned::binding().active);fail_next_native_allocation=true;return JS_UNDEFINED;
}
static bool fail_owned_copy=false;
static bool fail_replay_envelope=false;
static bool legacy_owned_copy_poison=false;
static JSValue allocate_owned_copy(JSContext* c,JSValueConst receiver,int count,JSValueConst* args){
 if(!fail_owned_copy)return owned::bytes(c,receiver,count,args);
 fail_owned_copy=false;
 auto good=owned::bytes(c,receiver,count,args);
 std::size_t size=0;assert(JS_GetArrayBuffer(c,&size,good)&&size==8);
 JS_FreeValue(c,good);
 JS_SetMemoryLimit(JS_GetRuntime(c),1);
 auto failed=owned::bytes(c,receiver,count,args);
 assert(JS_IsException(failed)&&JS_HasException(c));
 if(legacy_owned_copy_poison)owned::error(Error::invalid_plan);
 else JS_SetMemoryLimit(JS_GetRuntime(c),std::numeric_limits<std::size_t>::max());
 return failed;
}
static JSValue certify_replay_then_allocate(JSContext* c,JSValueConst receiver,int count,JSValueConst* args){
 auto result=js_certify_replay_failure(c,receiver,count,args);
 if(fail_replay_envelope&&JS_IsBool(result)&&JS_ToBool(c,result)==1){
  fail_replay_envelope=false;
  JS_SetMemoryLimit(JS_GetRuntime(c),1);
 }
 return result;
}
// Faults are injected only into this process's actual QuickJS calls.
static std::string resource_test_mode;
static JSValue resource_original=JS_UNDEFINED,resource_reset_original=JS_UNDEFINED;
static bool resource_first=true,resource_limit_armed=true,resource_retry_armed=true;
static JSValue resource_limit(JSContext*,JSValueConst,int count,JSValueConst* args){
 if(!resource_limit_armed)return JS_UNDEFINED;
 resource_limit_armed=false;std::int32_t kind=0;if(count)JS_ToInt32(state().context,&kind,args[0]);
 if(kind==2)JS_SetMaxStackSize(state().runtime,1);else JS_SetMemoryLimit(state().runtime,1);
 return JS_UNDEFINED;
}
static JSValue resource_dispatch(JSContext* c,JSValueConst,int count,JSValueConst* args){
 const bool first=resource_first;resource_first=false;
 if(first&&(resource_test_mode=="resource-null"||resource_test_mode=="resource-soft-null"||resource_test_mode=="resource-batch-soft-null"||resource_test_mode=="resource-batch-start-null")){
  if(resource_test_mode!="resource-null")state().lanes->poison(LaneFault::queue_full);
  return JS_Throw(c,JS_NULL);
 }
 if(first&&resource_test_mode=="resource-forged")return JS_ThrowInternalError(c,"out of memory");
 const bool nested=resource_test_mode=="resource-arguments"||resource_test_mode=="resource-end"
     ||resource_test_mode=="resource-batch-end"||resource_test_mode=="resource-cleanup-stack"
     ||resource_test_mode=="resource-abort-oom";
 if(first&&!nested){
  if(resource_test_mode=="resource-stack")JS_SetMaxStackSize(state().runtime,1);
  else JS_SetMemoryLimit(state().runtime,1);
 }
 auto answer=JS_Call(c,resource_original,JS_UNDEFINED,count,args);
 JS_SetMemoryLimit(state().runtime,std::numeric_limits<std::size_t>::max());
 JS_SetMaxStackSize(state().runtime,256*1024);
 if(first){
  auto& owner=owned::binding();
  if(resource_test_mode=="resource-lease")++owner.ticket;
  if(resource_test_mode=="resource-nonce")++owner.lease_nonce;
  if(resource_test_mode=="resource-roles")owner.roles=nullptr;
  if(resource_test_mode=="resource-config")++owner.scope_revision;
  if(resource_test_mode=="resource-dirty")state().replay_unsafe=true;
  if(resource_test_mode=="resource-structural")state().replay_fault.site=1;
  if(resource_test_mode=="resource-soft-dirty"){state().replay_unsafe=true;state().lanes->poison(LaneFault::queue_full);}
  if(resource_test_mode=="resource-soft-graph"){state().graph_commit.kind=1;state().lanes->poison(LaneFault::queue_full);}
 }
 return answer;
}
static JSValue resource_reset_retry(JSContext* c,JSValueConst,int count,JSValueConst* args){
 auto answer=JS_Call(c,resource_reset_original,JS_UNDEFINED,count,args);
 if(resource_retry_armed&&!JS_IsException(answer)){
  resource_retry_armed=false;JS_SetMemoryLimit(state().runtime,1);
  auto failed=JS_NewObject(c);JS_SetMemoryLimit(state().runtime,std::numeric_limits<std::size_t>::max());
  assert(JS_IsException(failed)&&JS_HasException(c));JS_FreeValue(c,answer);return failed;
 }
 return answer;
}
static void graph_commit_proof(JSContext* c){
 auto& runtime=state();
 const auto graph=[](unsigned revision){return Json{{"version",1},{"revision",revision},{"mode_epoch",0},
  {"raw_collection","all"},{"available",false}};};
 const auto js_graph=[&](const Json& value){const auto text=value.dump();auto result=JS_ParseJSON(c,text.data(),text.size(),"owned-graph.json");assert(!JS_IsException(result));return result;};
 const auto confirm=[&](unsigned kind,unsigned revision){JSValue args[]{JS_NewInt32(c,kind),JS_NewInt32(c,0),JS_NewInt32(c,revision)};
  auto result=js_confirm_graph_commit(c,JS_UNDEFINED,3,args);assert(JS_IsBool(result));const bool ok=JS_ToBool(c,result)==1;JS_FreeValue(c,result);return ok;};
 runtime.configurations.publish(graph(1),false);
 // A wrong-kind confirmation must be rejected even when that graph really
 // exists at the requested epoch/revision in the current configuration.
 runtime.configurations.publish(graph(2),true);
 runtime.replay_unsafe=true;assert(confirm(2,2)&&runtime.replay_unsafe);
 assert(owned::begin(nullptr,0,nullptr,0,nullptr,0,runtime.configurations.roles,41,Error::ok)==Error::ok);
 runtime.replay_active=true;runtime.replay_header.ticket=41;
 js_replay_disallow_recovery(c,JS_UNDEFINED,0,nullptr);assert(runtime.replay_unsafe);
 auto candidate=js_graph(graph(2));auto result=js_publish_scope(c,JS_UNDEFINED,1,&candidate);
 JS_FreeValue(c,candidate);assert(JS_IsUndefined(result));JS_FreeValue(c,result);
 const auto* committed=runtime.configurations.pin(0);assert(committed&&committed->scope&&committed->scope->revision==2);
 assert(!confirm(2,2)&&runtime.replay_unsafe);
 assert(!confirm(1,1)&&runtime.replay_unsafe);
 // A later valid lease cannot borrow an older replay's publication receipt.
 owned::binding().ticket=runtime.replay_header.ticket=42;
 assert(!confirm(1,2)&&runtime.replay_unsafe);
 owned::binding().ticket=runtime.replay_header.ticket=41;
 assert(confirm(1,2)&&!runtime.replay_unsafe);
 js_replay_disallow_recovery(c,JS_UNDEFINED,0,nullptr);
 assert(!confirm(1,2)&&runtime.replay_unsafe); // Single-use proof.
 auto oversized=graph(3);oversized["owned_padding"]=std::string(8192,'x');candidate=js_graph(oversized);
 JS_SetMemoryLimit(runtime.runtime,1);
 result=js_publish_scope(c,JS_UNDEFINED,1,&candidate);
 assert(JS_IsException(result)&&JS_HasException(c));
 JS_SetMemoryLimit(runtime.runtime,std::numeric_limits<std::size_t>::max());
 JS_FreeValue(c,JS_GetException(c));JS_FreeValue(c,candidate);JS_FreeValue(c,result);
 assert(runtime.configurations.pin(0)==committed&&runtime.configurations.pin(0)->scope->revision==2);
 assert(runtime.graph_candidate_rejected&&runtime.replay_vm_failure&&runtime.replay_unsafe);
 assert(!runtime.lanes->failure.load()&&!runtime.lanes->terminal_failure.load());
 auto rejected=js_graph_candidate_rejected(c,JS_UNDEFINED,0,nullptr);
 assert(JS_IsBool(rejected)&&JS_ToBool(c,rejected)==1&&!runtime.replay_unsafe);JS_FreeValue(c,rejected);
 js_replay_disallow_recovery(c,JS_UNDEFINED,0,nullptr);
 rejected=js_graph_candidate_rejected(c,JS_UNDEFINED,0,nullptr);
 assert(JS_IsBool(rejected)&&JS_ToBool(c,rejected)==0&&runtime.replay_unsafe);JS_FreeValue(c,rejected);
 // Even an unchanged scope component is not a receipt for a different
 // configuration owner that was installed after the native publication.
 candidate=js_graph(graph(3));result=js_publish_scope(c,JS_UNDEFINED,1,&candidate);
 JS_FreeValue(c,candidate);assert(JS_IsUndefined(result));JS_FreeValue(c,result);
 runtime.configurations.publish(graph(3),true);
 assert(!confirm(1,3)&&runtime.replay_unsafe&&!runtime.lanes->terminal_failure.load());
 runtime.replay_active=false;owned::end();clear_replay_failure(runtime);
}
static void provider_diagnostic_identity(JSContext* c) {
 auto& runtime=state();
 const std::vector<std::string> roles;
 for(unsigned kind:{1u,2u,0u,3u,4u}) {
  assert(owned::begin(nullptr,0,nullptr,0,nullptr,0,roles,41,Error::ok)==Error::ok);
  const auto nonce=owned::binding().lease_nonce;
  if(kind==1) {JS_SetMemoryLimit(runtime.runtime,1);assert(JS_IsException(JS_NewObject(c)));JS_SetMemoryLimit(runtime.runtime,512ull*1024*1024);}
  else if(kind==2) {const auto function=JS_Eval(c,"(()=>0)",7,"stack-identity.js",JS_EVAL_TYPE_GLOBAL);assert(JS_IsFunction(c,function));JS_UpdateStackTop(runtime.runtime);JS_SetMaxStackSize(runtime.runtime,1);const auto answer=JS_Call(c,function,JS_UNDEFINED,0,nullptr);assert(JS_IsException(answer));JS_SetMaxStackSize(runtime.runtime,256*1024);JS_FreeValue(c,function);}
  else if(kind==0) {auto error=JS_NewError(c);assert(JS_SetPropertyStr(c,error,"message",JS_NewString(c,"out of memory"))>=0);JS_Throw(c,error);}
  else if(kind==3)JS_Throw(c,JS_NULL);
  const bool pending=JS_HasException(c);
  const auto original=pending?JS_GetException(c):JS_UNDEFINED;
  if(pending)JS_Throw(c,JS_DupValue(c,original));
  owned::conversion_exception(c,owned::ConversionOperation::bytes_copy);
  assert(JS_HasException(c)==pending);
  if(pending) {
   const auto after=JS_GetException(c);assert(JS_VALUE_GET_TAG(after)==JS_VALUE_GET_TAG(original));
   if(JS_IsObject(after))assert(JS_VALUE_GET_PTR(after)==JS_VALUE_GET_PTR(original));
   JS_FreeValue(c,after);
  }
  JS_FreeValue(c,original);
  const auto first=owned::binding().provider_failure;
  if(first.ticket!=41||first.lease_nonce!=nonce||first.operation!=4||first.exception_kind!=(kind<3?kind:0))
   std::cerr<<"provider case="<<kind<<" observed_kind="<<first.exception_kind<<" operation="<<first.operation<<" ticket="<<first.ticket<<" nonce="<<first.lease_nonce<<" expected_nonce="<<nonce<<"\n";
  assert(first.ticket==41&&first.lease_nonce==nonce&&first.operation==4&&first.exception_kind==(kind<3?kind:0));
  // A subsequent real resource failure cannot overwrite an earlier unknown.
  JS_SetMemoryLimit(runtime.runtime,1);assert(JS_IsException(JS_NewObject(c)));JS_SetMemoryLimit(runtime.runtime,512ull*1024*1024);
  owned::conversion_exception(c,owned::ConversionOperation::scalar_value);
  assert(owned::binding().provider_failure.operation==4&&owned::binding().provider_failure.exception_kind==first.exception_kind);
  JS_FreeValue(c,JS_GetException(c));owned::end();
  runtime.runtime_failure=nullptr;runtime.drain_record_valid=true;runtime.drain_ticket=41;runtime.replay_header.ticket=41;
  remember_runtime_failure(runtime,nullptr);
  assert(runtime.runtime_failure.at("provider_failure").at("exception_kind")==first.exception_kind);
  assert(runtime.runtime_failure.at("provider_failure").at("ticket")=="41"&&runtime.lanes->failure.load()==0);
  clear_replay_failure(runtime);assert(!owned::binding().provider_failure.operation);
  runtime.runtime_failure=nullptr;remember_runtime_failure(runtime,nullptr);
  assert(!runtime.runtime_failure.contains("provider_failure"));
 }
 assert(owned::begin(nullptr,0,nullptr,0,nullptr,0,roles,42,Error::ok)==Error::ok);
 assert(!owned::binding().provider_failure.operation);owned::end();
}
static void worker_retention_diagnostics(JSContext* c) {
 auto& runtime=state();runtime.initialized=true;JS_SetMemoryLimit(runtime.runtime,512ull*1024*1024);
 script(c,"globalThis.diagnosticCalls=0;globalThis.diagnosticGetters=0;globalThis.diagnosticReader=()=>{diagnosticCalls++;return {version:1,event_count:7,event_bytes:13,formula_threads:1};};");
 auto global=JS_GetGlobalObject(c);
 script(c,"Object.defineProperty(globalThis,'__arkdpsRetentionDiagnostics',{configurable:true,get(){diagnosticGetters++;throw Error('optional discovery');}});");
 capture_retention_diagnostics(runtime,global);assert(JS_IsUndefined(runtime.retention_diagnostics)&&!JS_HasException(c));
 script(c,"Object.defineProperty(globalThis,'__arkdpsRetentionDiagnostics',{configurable:true,value:diagnosticReader});");
 auto original_capture_error=JS_NewError(c);JS_Throw(c,JS_DupValue(c,original_capture_error));
 capture_retention_diagnostics(runtime,global);assert(JS_IsUndefined(runtime.retention_diagnostics));
 const auto captured_error=JS_GetException(c);assert(JS_VALUE_GET_PTR(captured_error)==JS_VALUE_GET_PTR(original_capture_error));
 JS_FreeValue(c,captured_error);JS_FreeValue(c,original_capture_error);
 capture_retention_diagnostics(runtime,global);assert(JS_IsFunction(c,runtime.retention_diagnostics));
 runtime.receivers[0][0].receiver=JS_NewObject(c);runtime.replay_depth[0]=1;
 assert(!runtime.lanes->enabled.load());
 sample_retention_on_worker(runtime,RetentionSample::startup);
 assert(engine_heap_walks==1&&!runtime.retention.allocator_only);
 runtime.lanes->enabled.store(true);
 assert(runtime.retention.sample_id==1&&runtime.retention.memory_available&&runtime.retention.js_available);
 assert(runtime.retention.receiver_count==1&&runtime.retention.replay_depth==1&&runtime.retention.role_count==0);
 assert(runtime.retention.qpc_frequency>0&&runtime.retention.sampled_at_qpc>0);
 Json wire;append_retention_diagnostics(wire,runtime);
 assert(wire.at("vm_memory").at("available")==true&&wire.at("vm_memory").at("object_count")>0);
 assert(wire.at("vm_memory").at("malloc_limit")==512ull*1024*1024&&wire.at("retained_state").at("event_count")==7);
 assert(!wire.at("retained_state").contains("context_count"));
 sample_retention_on_worker(runtime);assert(runtime.retention.sample_id==1);
 // Backlog, unclosed scopes and in-flight publication must delay the
 // diagnostic JS helper. The allocator guard still samples.
 const auto first_tick=runtime.retention.sampled_at_qpc;
 const auto pending_survey=[&] {
  runtime.next_retention_sample={};runtime.next_gc_sample={};
  const auto previous=runtime.gc_sample_id;
  sample_retention_on_worker(runtime);
  assert(runtime.retention.sample_id==1 && runtime.retention.sampled_at_qpc==first_tick);
  assert(runtime.gc_sample_id==previous+1 && runtime.gc_sample_bytes==JS_ArkDpsMallocSize(runtime.runtime));
  JSMemoryUsage expected{};JS_ComputeMemoryUsage(runtime.runtime,&expected);
  assert(runtime.gc_sample_bytes==static_cast<std::size_t>(expected.malloc_size));
  sample_retention_on_worker(runtime);assert(runtime.gc_sample_id==previous+1);
 };
 runtime.lanes->reserved.fetch_add(1);pending_survey();runtime.lanes->reserved.fetch_sub(1);
 runtime.sampling_cut_pending=true;pending_survey();runtime.sampling_cut_pending=false;
 runtime.deferred_record_size=1;pending_survey();runtime.deferred_record_size=0;
 runtime.lanes->pending_publication=9;pending_survey();runtime.lanes->pending_publication=0;
 runtime.active=1;pending_survey();runtime.active=0;
 runtime.queue_epoch=2;runtime.next_retention_sample={};
 auto original=JS_NewError(c);JS_Throw(c,JS_DupValue(c,original));
 sample_retention_on_worker(runtime);assert(runtime.retention.sample_id==1);
 auto after=JS_GetException(c);assert(JS_VALUE_GET_PTR(after)==JS_VALUE_GET_PTR(original));JS_FreeValue(c,after);JS_FreeValue(c,original);
 wire=Json::object();append_retention_diagnostics(wire,runtime);
 assert(wire.at("vm_memory").at("queue_epoch")==1&&wire.at("retained_state").at("queue_epoch")==1);
 JS_FreeValue(c,runtime.retention_diagnostics);
 const std::string throwing="(()=>{throw Error('diagnostic only');})";
 runtime.retention_diagnostics=JS_Eval(c,throwing.data(),throwing.size(),"retention-throw.js",JS_EVAL_TYPE_GLOBAL);
 assert(JS_IsFunction(c,runtime.retention_diagnostics));sample_retention_on_worker(runtime);
 assert(runtime.retention.sample_id==2&&!runtime.retention.js_available&&!JS_HasException(c));
 assert(runtime.retention.queue_epoch==2&&runtime.lanes->failure.load()==0&&runtime.fatal.empty());
 assert(runtime.retention.allocator_only&&!runtime.retention.memory_available&&engine_heap_walks==1);
 JS_FreeValue(c,runtime.retention_diagnostics);
 const std::string getter="(()=>({version:1,get event_count(){diagnosticGetters++;return 5;},secret:'not exported'}))";
 runtime.retention_diagnostics=JS_Eval(c,getter.data(),getter.size(),"retention-getter.js",JS_EVAL_TYPE_GLOBAL);
 runtime.next_retention_sample={};sample_retention_on_worker(runtime);
 assert(runtime.retention.sample_id==3&&runtime.retention.js_available&&!runtime.retention.js_present);
 script(c,"if(diagnosticCalls!==1||diagnosticGetters!==0)throw Error('diagnostic cadence/getter changed');");
 runtime.next_retention_sample={};JS_SetMemoryLimit(runtime.runtime,1);sample_retention_on_worker(runtime);JS_SetMemoryLimit(runtime.runtime,512ull*1024*1024);
 assert(!runtime.retention.js_available&&!JS_HasException(c)&&runtime.lanes->failure.load()==0);
 JS_FreeValue(c,runtime.retention_diagnostics);runtime.retention_diagnostics=JS_UNDEFINED;
 script(c,"globalThis.diagnosticLargeGraph=Array.from({length:100000},(_,uid)=>({uid,hp:1000,position:[uid%12,uid%9]}));");
 // A delayed worker sample must read the current allocator, even when the
 // GC guard already sampled a different heap on this ten-second interval.
 const auto earlier_gc_sample=runtime.gc_sample_bytes;
 runtime.next_retention_sample={};sample_retention_on_worker(runtime);
 assert(runtime.retention.allocator_only&&!runtime.retention.memory_available&&engine_heap_walks==1&&!JS_HasException(c));
 wire=Json::object();append_retention_diagnostics(wire,runtime);
 const auto& memory=wire.at("vm_memory");
 assert(memory.at("allocator_only")==true&&memory.at("available")==false);
 assert(!memory.contains("object_count")&&!memory.contains("memory_used_size")&&!memory.contains("array_count"));
 assert(memory.at("queue_epoch")==2&&memory.at("sample_id")==wire.at("retained_state").at("sample_id"));
 assert(memory.at("malloc_limit")==512ull*1024*1024&&memory.at("malloc_size")!=earlier_gc_sample);
 JSMemoryUsage before_gc{};JS_ComputeMemoryUsage(runtime.runtime,&before_gc);
 assert(before_gc.obj_count>200000&&memory.at("malloc_size")==before_gc.malloc_size);
 assert(JS_ArkDpsMallocSize(runtime.runtime)==static_cast<std::size_t>(before_gc.malloc_size));
 collect_quiet_heap(runtime);
 JSMemoryUsage after_gc{};JS_ComputeMemoryUsage(runtime.runtime,&after_gc);
 assert(JS_ArkDpsMallocSize(runtime.runtime)==static_cast<std::size_t>(after_gc.malloc_size));
 assert(runtime.collected_sample_id==runtime.gc_sample_id);
 std::cout<<"NATIVE_DIAGNOSTIC_SAMPLE malloc="<<runtime.retention.memory.malloc_size<<" control_objects="<<before_gc.obj_count
  <<" duration_us="<<runtime.retention.duration_us<<"\n";
 // Repeated diagnostics must retain the regular JS business counters too.
 runtime.retention_diagnostics=JS_GetPropertyStr(c,global,"diagnosticReader");
 runtime.next_retention_sample={};sample_retention_on_worker(runtime);
 wire=Json::object();append_retention_diagnostics(wire,runtime);
 assert(wire.at("retained_state").at("event_count")==7&&engine_heap_walks==1);
 JS_FreeValue(c,runtime.retention_diagnostics);runtime.retention_diagnostics=JS_UNDEFINED;
 script(c,"diagnosticLargeGraph=null;");JS_RunGC(runtime.runtime);
 JS_FreeValue(c,runtime.receivers[0][0].receiver);runtime.receivers[0][0]={};runtime.replay_depth[0]=0;
 JS_FreeValue(c,global);
}
static JSValue dispatch_allocation_probe(JSContext* c,JSValueConst,int,JSValueConst*) {
 std::array<char,4096> text{};text.fill('x');auto value=JS_NewStringLen(c,text.data(),text.size());
 assert(!JS_IsException(value));fail_next_native_allocation=true;return value;
}
static void worker_dispatch_ownership(JSContext* c,bool pooled) {
 auto& runtime=state();runtime.dispatch=JS_NewCFunction(c,dispatch_allocation_probe,"ownedDispatch",1);
 // The cache is charged to malloc_size. Prime exactly the command's small
 // string bin before the baseline. The 4096-byte reply is never cacheable.
 // Also run the original cold allocator case, with no prior dispatch.
 if(pooled) {
  auto argument=JS_NewStringLen(c,"{}",2);
  assert(!JS_IsException(argument));
  JS_FreeValue(c,argument);
 }
 JS_RunGC(runtime.runtime);JSMemoryUsage before{};JS_ComputeMemoryUsage(runtime.runtime,&before);
 for(unsigned i=0;i<8;++i) {
  bool failed=false;try{dispatch_request(runtime,"{}");}catch(const std::bad_alloc&){failed=true;}
  assert(failed&&!fail_next_native_allocation&&!JS_HasException(c));
 }
 JS_RunGC(runtime.runtime);JSMemoryUsage after{};JS_ComputeMemoryUsage(runtime.runtime,&after);
 assert(after.str_count==before.str_count&&after.memory_used_size==before.memory_used_size);
 // An orphan C-held string is absent from the GC object walk. The allocator
 // counters must also return to baseline, otherwise lost JSValue refs leak.
 assert(after.malloc_count==before.malloc_count&&after.malloc_size==before.malloc_size);
 assert(native_allocation_failures==8&&runtime.lanes->failure.load()==0);
 JS_FreeValue(c,runtime.dispatch);runtime.dispatch=JS_UNDEFINED;
}
static void queue_reset_ledger(JSContext* c) {
 auto& runtime=state();runtime.initialized=true;
 for(unsigned stage:{1u,2u})for(unsigned reason:{1u,2u})for(bool callback:{false,true}) {
  CaptureLanes::Config limits;limits.lane_queue={16,65536};limits.spill={16,65536};
  runtime.lanes=std::make_unique<CaptureLanes>(limits);runtime.lanes->poison(LaneFault::replay_exception);
  runtime.fatal.clear();runtime.reset_failure={};runtime.resource_abort_kind=stage==1?1:0;
  runtime.acknowledged_sequence=1;runtime.delivered_sequence=runtime.published_sequence=2;
  runtime.runtime_failure=callback?Json{{"version",1},{"stage",6},{"cause",3},{"json_exception_id",0},
   {"record",{{"ticket","41"},{"hook_id",0},{"edge",0}}},{"script_lines",Json::array()}}:Json(nullptr);
  const auto original=runtime.runtime_failure;
  const std::string expression=reason==1?"(()=>{throw Error('controlled reset failure');})":"(()=>false)";
  runtime.queue_reset=JS_Eval(c,expression.data(),expression.size(),"reset-ledger.js",JS_EVAL_TYPE_GLOBAL);
  runtime.resource_abort=stage==1?JS_DupValue(c,runtime.queue_reset):JS_UNDEFINED;
  bool failed=false;try{arkdps::reset_queue_on_worker(runtime,{{"operation","queue_reset"},{"generation",1}});}catch(const std::runtime_error&){failed=true;}
  assert(failed&&runtime.queue_epoch==1&&runtime.acknowledged_sequence==1&&runtime.lanes->terminal_failure.load()==6);
  assert(runtime.runtime_failure==original&&runtime.reset_failure.stage==stage&&runtime.reset_failure.reason==reason);
  assert(runtime.reset_failure.exception_kind==0&&!JS_HasException(c));
  remember_reset_failure(runtime,stage==1?2:1,reason==1?2:1,2);
  auto diagnostic=runtime.runtime_failure;append_reset_failure(diagnostic,runtime);
  assert(diagnostic.at("reset_failure")==Json({{"version",1},{"stage",stage},{"reason",reason},{"exception_kind",0}}));
  assert(diagnostic.at("stage")== (callback?6:11)&&diagnostic.at("cause")== (callback?3:4));
  if(!callback)assert(diagnostic.at("record").is_null());
  JS_FreeValue(c,runtime.queue_reset);runtime.queue_reset=JS_UNDEFINED;
  JS_FreeValue(c,runtime.resource_abort);runtime.resource_abort=JS_UNDEFINED;
 }
}
static void vm_failure_scope_guards(JSContext* c) {
 auto& runtime=state();auto& owner=owned::binding();const std::vector<std::string> wrong_roles;
 assert(owned::begin(nullptr,0,nullptr,0,nullptr,0,runtime.configurations.roles,41,Error::ok)==Error::ok);
 runtime.replay_header.ticket=41;runtime.replay_active=true;owner.vm_failure=true;
 auto accepted=js_replay_vm_failure(c,JS_UNDEFINED,0,nullptr);
 assert(JS_IsBool(accepted)&&JS_ToBool(c,accepted)==1&&runtime.replay_vm_failure);JS_FreeValue(c,accepted);
 for(unsigned guard=0;guard<10;++guard) {
  owner.active=true;runtime.replay_active=true;owner.vm_failure=true;owner.ticket=41;
  owner.roles=&runtime.configurations.roles;owner.error=Error::ok;runtime.replay_unsafe=false;
  runtime.graph_commit={};runtime.replay_fault={};runtime.lanes->terminal_failure.store(0);runtime.replay_vm_failure=false;
  switch(guard) {
   case 0:owner.active=false;break;
   case 1:runtime.replay_active=false;break;
   case 2:owner.ticket=42;break;
   case 3:owner.roles=&wrong_roles;break;
   case 4:owner.error=Error::missing_plan_field;break;
   case 5:runtime.replay_unsafe=true;break;
   case 6:runtime.graph_commit.kind=1;break;
   case 7:runtime.replay_fault.site=1;break;
   case 8:runtime.lanes->terminal_failure.store(6);break;
   case 9:owner.vm_failure=false;break;
  }
  const auto rejected=js_replay_vm_failure(c,JS_UNDEFINED,0,nullptr);
  assert(JS_IsBool(rejected)&&JS_ToBool(c,rejected)==0&&!runtime.replay_vm_failure);JS_FreeValue(c,rejected);
 }
 runtime.lanes->terminal_failure.store(0);runtime.replay_unsafe=false;runtime.graph_commit={};runtime.replay_fault={};
 owned::end();assert(owned::begin(nullptr,0,nullptr,0,nullptr,0,runtime.configurations.roles,41,Error::ok)==Error::ok);
 runtime.replay_active=true;runtime.replay_vm_failure=false;
 const auto rebound=js_replay_vm_failure(c,JS_UNDEFINED,0,nullptr);
 assert(JS_IsBool(rebound)&&JS_ToBool(c,rebound)==0&&!runtime.replay_vm_failure);JS_FreeValue(c,rebound);
 owned::end();runtime.replay_active=false;runtime.replay_header={};
}
int main(int argc,char** argv){
 const std::string test_mode=argc>1?argv[1]:"normal";const bool fault=test_mode=="fault";
 const bool resource_case=test_mode.rfind("resource-",0)==0;resource_test_mode=test_mode;
 const bool batch_envelope=test_mode=="callback-envelope-allocation";
 const bool copy_envelope=test_mode=="owned-copy-envelope-allocation";
 const bool diagnostic_allocation=test_mode=="callback-diagnostic-allocation";
 const bool exception_allocation=test_mode=="callback-exception-allocation";
 const bool native_diagnostic=diagnostic_allocation||exception_allocation;
 const bool recoverable=test_mode=="callback-recovery"||batch_envelope||native_diagnostic;
 const bool allocation=test_mode=="allocation-recovery";
 const bool capture_budget=test_mode=="capture-budget-recovery";
 const bool bare_exception=test_mode=="bare-exception";
 const bool legacy_owned_copy=test_mode=="owned-copy-legacy-poison";
 const bool secondary=test_mode=="provider-secondary-recovery"||test_mode=="provider-secondary-structural";
 const bool secondary_structural=test_mode=="provider-secondary-structural";
 const bool owned_copy=test_mode=="owned-copy-recovery"||copy_envelope||legacy_owned_copy||secondary;
 const bool binding_fault=test_mode=="lease"||test_mode=="health"||test_mode=="nativefault"||test_mode=="mode"||test_mode=="phase"||test_mode=="root"||test_mode=="cp"||test_mode=="hook"||test_mode=="status";
 const bool changed_health=test_mode=="false-health";
 const bool malformed=test_mode=="early"||test_mode=="pending"||test_mode=="string"||test_mode=="nan";
 auto& runtime=state();runtime.runtime=test_mode=="worker-dispatch-ownership"?JS_NewRuntime():arkdps::vm::new_runtime();
 runtime.context=JS_NewContext(runtime.runtime);auto* c=runtime.context;
 assert(JS_ArkDpsPrepareResourceErrors(c)==0);
 arkdps::capture::CaptureLanes::Config limits;limits.lane_queue={16,65536};limits.spill={16,65536};runtime.lanes=std::make_unique<arkdps::capture::CaptureLanes>(limits);
 owned::install(c,[]()noexcept{state().lanes->poison(LaneFault::replay_structure);},!owned_copy);
 if(secondary_structural)vm_failure_scope_guards(c);
 if(test_mode=="provider-diagnostic-identity"||test_mode=="worker-retention-diagnostics"||test_mode=="worker-dispatch-ownership"||test_mode=="worker-dispatch-pool"||test_mode=="queue-reset-ledger") {
  if(test_mode=="provider-diagnostic-identity")provider_diagnostic_identity(c);
  else if(test_mode=="worker-retention-diagnostics")worker_retention_diagnostics(c);
  else if(test_mode=="worker-dispatch-ownership"||test_mode=="worker-dispatch-pool")worker_dispatch_ownership(c,test_mode=="worker-dispatch-pool");
  else queue_reset_ledger(c);
  std::cout<<"PASS_OWNED_BATCH "<<test_mode<<" finite diagnostics retain ownership and never authorize recovery\n";return 0;
 }
 if(test_mode=="graph-commit-proof"){
  graph_commit_proof(c);JS_FreeContext(c);JS_FreeRuntime(runtime.runtime);
  std::cout<<"PASS_OWNED_BATCH graph commit exact kind/revision/ticket/single-use and real stringify OOM rollback\n";return 0;
 }
 auto global=JS_GetGlobalObject(c);function(c,global,"__nativeReplayHealthy",js_replay_healthy,0);function(c,global,"__pid",js_pid,0);function(c,global,"__nativeActive",js_active,0);if(test_mode=="no-cap"||test_mode=="bool-cap"||test_mode=="mutable-cap"){
  auto fn=JS_NewCFunction(c,js_batch_advance,"__nativeBoundedReplayAdvance",2);
  if(test_mode!="no-cap")assert(JS_DefinePropertyValueStr(c,fn,"arkdpsControlledFinish",test_mode=="bool-cap"?JS_TRUE:JS_NewInt32(c,1),test_mode=="mutable-cap"?JS_PROP_C_W_E:0)>=0);
  assert(JS_SetPropertyStr(c,global,"__nativeBoundedReplayAdvance",fn)>=0);
 }else install_controlled_advance(c,global);
 if(native_diagnostic)function(c,global,"__ownedFailNextNativeAllocation",arm_native_allocation_failure,0);
 if(resource_case)function(c,global,"__resourceLimit",resource_limit,1);
 function(c,global,"__nativeReplayResourceAbortAllowed",js_replay_resource_abort_allowed,0);
 if(owned_copy){
  function(c,global,"__nativeOwnedRead",allocate_owned_copy,5);
  function(c,global,"__nativeReplayVmFailure",js_replay_vm_failure,0);
  function(c,global,"__nativeReplayVmCallFailure",js_replay_vm_call_failure,0);
  function(c,global,"__nativeMarkReplayStructural",js_mark_replay_structural,4);
  script(c,R"(Object.defineProperty(globalThis,'__nativeOwnedProvider',{value:Object.freeze(Object.assign(Object.create(null),{
   version:1,__nativeOwnedNumericAddress:true,__nativeOwnedLease,__nativeOwnedRead,__nativeOwnedScalar,__nativeOwnedStatus,__nativeOwnedPoint
  }))});)");
 }
 if(owned_copy||batch_envelope)function(c,global,"__nativeCertifyReplayFailure",certify_replay_then_allocate,1);
 runtime.batch_advance=JS_GetPropertyStr(c,global,"__nativeBoundedReplayAdvance");function(c,global,"__ownedInvalidate",invalidate_binding,1);
 std::ifstream stream("native_pc/native_event_runtime/bridge.js");std::string bridge((std::istreambuf_iterator<char>(stream)),{});assert(!bridge.empty());
 if(test_mode=="resource-end"||test_mode=="resource-batch-end"){
  const std::string before="if(compact===true)return complete;";const auto at=bridge.find(before);assert(at!=std::string::npos);
  bridge.replace(at,before.size(),"if(compact===true){__resourceLimit(0);return complete;}");
 }
 script(c,bridge);
 if(secondary) {
  std::ifstream producer_file("event_probe_runtime.js");const std::string producer((std::istreambuf_iterator<char>(producer_file)),{});
  const auto from=producer.find("function reportEventRecordFailure(");const auto to=producer.find("function omitNonCombatEvent(",from);
  assert(from!=std::string::npos&&to!=std::string::npos);
  script(c,"let fatal=null;globalThis.arkdpsNativeAsyncCapture=true;globalThis.secondaryFault=true;globalThis.secondaryStructural="+std::string(secondary_structural?"true":"false")+";"+producer.substr(from,to-from));
 }
 runtime.replay_dispatch=JS_GetPropertyStr(c,global,"__arkdpsReplayDispatch");runtime.replay_batch=JS_GetPropertyStr(c,global,"__arkdpsReplayBatch");
 runtime.resource_abort=JS_GetPropertyStr(c,global,"__arkdpsAbortReplayResourceFailure");
 if(malformed){
  const auto expression=test_mode=="early"?"(()=>0)":test_mode=="pending"?"((advance,controller)=>{advance(controller,undefined);return 1;})":test_mode=="string"?"((original)=>(...args)=>{original(...args);return '3';})(__arkdpsReplayBatch)":"((original)=>(...args)=>{original(...args);return NaN;})(__arkdpsReplayBatch)";
  auto replacement=JS_Eval(c,expression,std::strlen(expression),"owned-malformed-batch.js",JS_EVAL_TYPE_GLOBAL);assert(JS_IsFunction(c,replacement));JS_FreeValue(c,runtime.replay_batch);runtime.replay_batch=replacement;
 }
 Memory memory;memory.initialize();auto hook=std::make_unique<Hook>();hook->capture_plan=plan(memory);hook->capture_plan.hp_normal=!owned_copy&&(!resource_case||test_mode=="resource-batch-end"||test_mode=="resource-batch-soft-null"||test_mode=="resource-batch-start-null");runtime.configurations.intern(hook->capture_plan);
 Json descriptors=Json::array();for(unsigned edge=0;edge<2;++edge)for(const auto& field:hook->capture_plan.hp_observations[edge]){
  Json values=Json::array();for(const auto& codec:field.values)values.push_back({{"kind",codec.kind==0?"u8":codec.kind==1?"u32":codec.kind==2?"u64":codec.kind==3?"i64":"utf16"},{"offset",codec.offset}});
  descriptors.push_back({{"phase",edge?"leave":"entry"},{"name",field.name},{"role",runtime.configurations.roles[field.raw.role_id-1]},{"kind",field.raw.kind?"utf16":"bytes"},{"bytes",field.raw.bytes},{"max_units",field.raw.max_units},{"observation",{{"name",field.name},{"values",values}}}});
 }
 const std::vector<std::string> invalid_names{"lease","health","nativefault","mode","phase","root","cp","hook","status","planned"};
 int injection=-1;for(unsigned i=0;i<invalid_names.size();++i)if(test_mode==invalid_names[i])injection=i;
 script(c,"globalThis.inject="+std::to_string(injection)+";globalThis.changedHealth="+(changed_health?"true":"false")
     +";globalThis.recoverableFault="+(recoverable?"true":"false")+";globalThis.ownedCopy="+(owned_copy?"true":"false")
     +";globalThis.nativeDiagnosticFault="+std::to_string(diagnostic_allocation?1:exception_allocation?2:0));
 script(c,"globalThis.contract="+Json({{"address","0x9000"},{"fields",descriptors}}).dump()+";globalThis.fault="+(fault?"true":"false")+R"(;
 let steps=[],retained,retainedRecord,retainedMode;
 globalThis.callbacks={
  arkdpsDirectHpEntry(actor,io){if(!__arkdpsIsPreparedHpObservation(io,contract,actor))throw Error('brand');this.write={actor};if(io.identity(actor)[1]!==73)throw Error('uid');retained=io;retainedRecord=__arkdpsReplayRecord();retainedMode=__arkdpsReplayModeRecord();steps.push('e');if(inject>=0&&inject!==2)__ownedInvalidate(inject);if(changedHealth)globalThis.__nativeReplayHealthy=()=>false;},
  arkdpsDirectHpLeave(io){if(!__arkdpsIsPreparedHpObservation(io,contract))throw Error('brand');if(fault){try{retained.identity(this.write.actor);}catch(ignored){}}else if(io.closing(this.write.actor)[0]!==73)throw Error('closing');if(retainedRecord.edge!=='entry'||retainedMode.edge!=='entry'||retainedMode.facts.mode_epoch!==5)throw Error('retained header');steps.push('l');if(recoverableFault){
   if(nativeDiagnosticFault){
    const error=new Error(nativeDiagnosticFault===1?'':'x');Object.defineProperty(error,'stack',{value:''});
    // QuickJS uses malloc, so this targets the next native C++ diagnostic
    // allocation after callback failure proof, without failing the VM envelope.
    __ownedFailNextNativeAllocation();throw error;
   }
   throw Error('callback failed after updating its state');
  }if(inject===2)__ownedInvalidate(2);},
  onEnter(args){this.write={actor:args[0]};steps.push('generic-e');if(ownedCopy){
   try{__arkdpsReplayPoint('body',()=>args[0].add(64).readByteArray(8));}catch(error){steps.push('copy-unavailable');}
   if(globalThis.secondaryFault){if(globalThis.secondaryStructural)__ownedInvalidate(2);try{throw new TypeError('secondary after native conversion failure');}catch(error){reportEventRecordFailure(error);}}
  }},onLeave(){if(!this.write)throw Error('lost write');steps.push('generic-l');}
 };
 )");
 hook->callbacks=JS_GetPropertyStr(c,global,"callbacks");hook->direct_entry=JS_GetPropertyStr(c,hook->callbacks,"arkdpsDirectHpEntry");hook->direct_leave=JS_GetPropertyStr(c,hook->callbacks,"arkdpsDirectHpLeave");hook->direct_contract=JS_GetPropertyStr(c,global,"contract");runtime.hooks.push_back(std::move(hook));
 auto& lane=*runtime.lanes->lanes[0];lane.owner.store(GetCurrentThreadId());lane.birth.store(1);runtime.initialized=true;
 const auto enqueue=[&](unsigned ticket,Phase phase,unsigned invocation,bool publication=false){capture_point(runtime.hooks[0]->capture_plan,memory,lane.snapshot,phase);RecordHeader h{};h.ticket=ticket;h.invocation=invocation;h.phase=phase;h.args[0]=memory.root();h.arg_mask=1;h.depth=1;h.thread_id=GetCurrentThreadId();h.thread_birth=1;h.mode_epoch=5;h.scope_mode_epoch=5;h.active=1;h.active_after=phase==Phase::leave?0:1;h.closed_after=phase==Phase::leave;h.publication_request=publication?1:0;assert(runtime.lanes->publish(lane,h));runtime.lanes->reserved.store(ticket);};
 enqueue(1,Phase::entry,1);enqueue(2,Phase::leave,1);if(fault)enqueue(3,Phase::entry,2);else{enqueue(3,Phase::entry,2);enqueue(4,Phase::leave,2,true);}
 if(recoverable||allocation||bare_exception||owned_copy||capture_budget||resource_case){
  script(c,"globalThis.resetQueue=()=>{"+std::string(secondary?"if(fatal)throw Error('event producer cannot reset its queue');secondaryFault=false;":"")+"steps.length=0;retained=retainedRecord=retainedMode=null;recoverableFault=false;return 2;};");
  runtime.queue_reset=JS_GetPropertyStr(c,global,"resetQueue");
  runtime.published_sequence=2;runtime.delivered_sequence=2;runtime.acknowledged_sequence=1;
 }
 if(secondary_structural) {
  fail_owned_copy=true;assert(!drain_captures_with_batch(true));
  assert(runtime.lanes->terminal_failure.load()==6&&!queue_recovery_pending(runtime)&&runtime.processed_ticket==0&&runtime.acknowledged_sequence==1);
  std::cout<<"PASS_OWNED_BATCH provider-secondary-structural native integrity fault still wins over a proven conversion failure\n";return 0;
 }
 if(resource_case){
  if(test_mode=="resource-arguments"||test_mode=="resource-cleanup-stack"||test_mode=="resource-abort-oom"){
   const bool stack=test_mode!="resource-arguments";
   script(c,std::string("const originalArguments=__arkdpsArguments;__arkdpsArguments=function(...args){__resourceLimit(")
       +(stack?"2":"0")+");return originalArguments(...args);};");
  }
  if(test_mode=="resource-batch-end"){
   script(c,"const savedEntry=callbacks.arkdpsDirectHpEntry;callbacks.arkdpsDirectHpEntry=function(...args){globalThis.savedState=__arkdpsControlledFrames.get(__arkdpsHpIoToken());globalThis.savedStateRecord=__arkdpsReplayRecord();return savedEntry.apply(this,args);};");
   JS_FreeValue(c,runtime.hooks[0]->direct_entry);runtime.hooks[0]->direct_entry=JS_GetPropertyStr(c,runtime.hooks[0]->callbacks,"arkdpsDirectHpEntry");
  }
  const bool batch_wrapper=test_mode=="resource-batch-end"||test_mode=="resource-batch-start-null";
  auto& slot=batch_wrapper?runtime.replay_batch:runtime.replay_dispatch;
  resource_original=JS_DupValue(c,slot);JS_FreeValue(c,slot);slot=JS_NewCFunction(c,resource_dispatch,"resourceDispatch",batch_wrapper?4:9);
  for(unsigned poll=0;poll<4&&runtime.fatal.empty()&&!queue_recovery_pending(runtime);++poll)drain_captures_with_batch(true);
  const bool rejected=test_mode=="resource-null"||test_mode=="resource-forged"||test_mode=="resource-lease"
      ||test_mode=="resource-nonce"||test_mode=="resource-roles"||test_mode=="resource-config"
      ||test_mode=="resource-dirty"||test_mode=="resource-structural"
      ||test_mode=="resource-soft-dirty"||test_mode=="resource-soft-graph"||test_mode=="resource-soft-null"
      ||test_mode=="resource-batch-soft-null"||test_mode=="resource-batch-start-null";
  if(rejected){
   assert(!queue_recovery_pending(runtime)&&runtime.lanes->terminal_failure.load()==6&&!runtime.fatal.empty());
   assert(runtime.acknowledged_sequence==1&&runtime.processed_ticket==0);
  }else{
   assert(queue_recovery_pending(runtime)&&runtime.lanes->failure.load()==11&&!runtime.lanes->terminal_failure.load());
   const auto kind=(test_mode=="resource-stack"||test_mode=="resource-cleanup-stack"||test_mode=="resource-abort-oom")?2:1;
   assert(runtime.runtime_failure.at("vm_exception_kind")==kind&&runtime.runtime_failure.at("record").at("ticket")=="1");
   assert(runtime.processed_ticket==0&&runtime.acknowledged_sequence==1);
   if(test_mode=="resource-batch-end")script(c,"if(savedState.item!==null||savedState.view!==null||savedState.record!==null||__arkdpsBatchAuthority.valid(savedState,savedStateRecord))throw Error('controlled authority escaped cleanup');");
   if(test_mode=="resource-cleanup-stack"||test_mode=="resource-abort-oom")script(c,"if(!__arkdpsReplayActive())throw Error('missing pending cleanup frame');");
   if(test_mode=="resource-reset-oom"||test_mode=="resource-abort-oom"){
    auto& reset_slot=test_mode=="resource-abort-oom"?runtime.resource_abort:runtime.queue_reset;
    resource_reset_original=JS_DupValue(c,reset_slot);JS_FreeValue(c,reset_slot);reset_slot=JS_NewCFunction(c,resource_reset_retry,"resourceResetRetry",0);
    const auto retry=Json::parse(arkdps::reset_queue_on_worker(runtime,Json{{"operation","queue_reset"},{"generation",1}}));
    assert(retry.at("retry")==true&&runtime.queue_epoch==1&&runtime.acknowledged_sequence==1&&queue_recovery_pending(runtime));
   assert(retry.at("runtime_failure").at("reset_failure")==Json({{"version",1},{"stage",test_mode=="resource-abort-oom"?1:2},{"reason",1},{"exception_kind",1}}));
   }
   const auto reset=Json::parse(arkdps::reset_queue_on_worker(runtime,Json{{"operation","queue_reset"},{"generation",1}}));
   assert(reset.at("native_queue_reset")==Json({{"version",1},{"generation",2},{"sequence",2}}));
   assert(!runtime.reset_failure.reason);
   assert(runtime.acknowledged_sequence==1&&runtime.processed_ticket==4&&!queue_recovery_pending(runtime));
   script(c,"if(__arkdpsReplayActive())throw Error('old bridge frame survived reset');");
   enqueue(5,Phase::entry,5);enqueue(6,Phase::leave,5);
   for(unsigned poll=0;poll<4&&runtime.processed_ticket<6;++poll)drain_captures_with_batch(true);
   assert(runtime.processed_ticket==6&&runtime.closed_ticket==6&&runtime.acknowledged_sequence==1&&runtime.fatal.empty());
  }
  std::cout<<"PASS_OWNED_BATCH "<<test_mode<<" exact resource boundary and ACK invariants\n";
  return 0;
 }
 if(capture_budget){
  Context context;context.args[0]=memory.root();context.args_valid=1;context.entry_refs=context.args;context.entry_valid=1;context.checkpoint=3;
  assert(capture_begin(lane.snapshot,Phase::entry,context,1,1)==Error::ok);
  assert(capture_append(*runtime.hooks[0]->capture_plan.plan,Phase::entry,context,Memory::read,&memory,lane.snapshot)==Error::budget_exhausted);
  assert(capture_finalize(lane.snapshot)==Error::budget_exhausted);
  RecordHeader rejected;rejected.ticket=5;rejected.lane=0;
  assert(!runtime.lanes->publish(lane,rejected));runtime.lanes->reserved.store(5);
  assert(runtime.lanes->failure.load()==static_cast<unsigned>(LaneFault::capture_budget)&&runtime.lanes->terminal_failure.load()==0);
  assert(!drain_captures_with_batch(true)&&queue_recovery_pending(runtime));
  const auto reset=Json::parse(arkdps::reset_queue_on_worker(runtime,{{"operation","queue_reset"},{"generation",1}}));
  assert(reset.at("native_queue_reset").at("generation")==2&&runtime.processed_ticket==5&&runtime.acknowledged_sequence==1);
  enqueue(6,Phase::entry,6);enqueue(7,Phase::leave,6);
  for(unsigned poll=0;poll<4&&runtime.processed_ticket<7;++poll)drain_captures_with_batch(true);
  assert(runtime.fatal.empty()&&runtime.lanes->failure.load()==0&&runtime.processed_ticket==7&&runtime.closed_ticket==7&&runtime.acknowledged_sequence==1);
 }else if(bare_exception){
  JS_FreeValue(c,runtime.replay_batch);
  runtime.replay_batch=JS_NewCFunction(c,exception_without_pending_value,"bareException",4);
  assert(!JS_HasException(c));
  assert(!drain_captures_with_batch(true)&&!queue_recovery_pending(runtime));
  assert(runtime.lanes->terminal_failure.load()==static_cast<unsigned>(LaneFault::replay_structure));
  assert(runtime.processed_ticket==0&&runtime.batch_issued==0&&runtime.acknowledged_sequence==1);
 }else if(legacy_owned_copy){
  fail_owned_copy=true;legacy_owned_copy_poison=true;
  assert(!drain_captures_with_batch(true)&&!queue_recovery_pending(runtime));
  JS_SetMemoryLimit(runtime.runtime,std::numeric_limits<std::size_t>::max());
  assert(!fail_owned_copy&&runtime.processed_ticket==0&&runtime.acknowledged_sequence==1);
  assert(runtime.lanes->terminal_failure.load()==static_cast<unsigned>(LaneFault::replay_structure));
  const auto& failure=runtime.runtime_failure;
  assert(failure.at("stage")==6&&failure.at("cause")==1&&failure.at("replay_step")==4);
  assert(failure.at("native_failure_code")==6&&!failure.contains("replay_gap"));
 }else if(recoverable||allocation||owned_copy){
  if(allocation)JS_SetMemoryLimit(runtime.runtime,1);
  if(owned_copy)fail_owned_copy=true;
  fail_replay_envelope=batch_envelope||copy_envelope;
  for(unsigned poll=0;poll<4&&!queue_recovery_pending(runtime);++poll)drain_captures_with_batch(true);
  if(batch_envelope||copy_envelope){
   assert(!fail_replay_envelope);
   JS_SetMemoryLimit(runtime.runtime,std::numeric_limits<std::size_t>::max());
  }
  assert(queue_recovery_pending(runtime));
  assert(!runtime.replay_active&&!owned::binding().active&&!replay_batch_state().pending);
  assert(runtime.closed_ticket==0&&runtime.lanes->terminal_failure.load()==0);
  auto retry=Json::parse(queue_recovery_retry(runtime));
  assert(retry.at("native_queue_failure_code")==static_cast<unsigned>(LaneFault::replay_exception));
  const auto& failure=retry.at("runtime_failure");
  assert(failure.at("stage")== (owned_copy?6:5)&&failure.at("cause")== (native_diagnostic?1:3));
  if(native_diagnostic){
   assert(native_allocation_failures==1&&!fail_next_native_allocation&&runtime.replay_failure_proven);
   assert(failure.at("exception_kind")==1&&failure.at("replay_step")==3&&failure.at("record").at("ticket")=="2");
  }
  if(owned_copy){
   assert(!fail_owned_copy&&runtime.processed_ticket==0&&runtime.batch_issued==0);
   assert(failure.at("replay_step")==3&&failure.at("record").at("ticket")=="1");
   assert(failure.at("vm_failure")==true);
   if(secondary){assert(failure.at("provider_failure").at("exception_kind")==1&&failure.at("provider_failure").at("operation")==4);script(c,"if(fatal!==null)throw Error('secondary failure poisoned producer');");}
   script(c,"if(steps.join(',')!=='generic-e,copy-unavailable')throw Error('business catch did not receive allocation failure');");
  }else if(allocation){
   assert(runtime.processed_ticket==0&&runtime.batch_issued==0&&runtime.batch_finalized==0);
   assert(runtime.controlled_finish_checks==0);
   JS_SetMemoryLimit(runtime.runtime,std::numeric_limits<std::size_t>::max());
   script(c,"if(steps.length!==0)throw Error('callback ran while preparing the batch');");
  }else{
   assert(runtime.processed_ticket==1&&runtime.batch_issued==2&&runtime.batch_finalized==1);
   assert(runtime.controlled_finish_checks==2);
   assert(failure.at("replay_step")==3&&failure.at("record").at("ticket")=="2");
  }
  auto reset=Json::parse(arkdps::reset_queue_on_worker(runtime,Json{{"operation","queue_reset"},{"generation",1}}));
  assert(reset.at("native_queue_reset")==Json({{"version",1},{"generation",2},{"sequence",2}}));
  assert(runtime.acknowledged_sequence==1&&runtime.processed_ticket==4&&!queue_recovery_pending(runtime));
  enqueue(5,Phase::entry,5);enqueue(6,Phase::leave,5);
  for(unsigned poll=0;poll<2&&runtime.processed_ticket<6;++poll)drain_captures_with_batch(true);
  assert(runtime.processed_ticket==6&&runtime.closed_ticket==6);
  assert(runtime.batch_issued==(owned_copy?0u:allocation?2u:4u)&&runtime.batch_finalized==(owned_copy?0u:allocation?2u:3u));
  assert(runtime.acknowledged_sequence==1);
  script(c,owned_copy?"if(steps.join(',')!=='generic-e,generic-l')throw Error('single replay did not resume after reset');":
   "if(steps.join(',')!=='e,l')throw Error('batch did not resume after reset');");
 }else{
 std::size_t first=0;assert(pop_replay_record(first));bool failed=false;try{replay_bounded_batch(first,std::chrono::steady_clock::now()+std::chrono::seconds(1),32);}catch(const std::exception& error){failed=true;if(malformed)assert(std::string(error.what()).find("incomplete bounded replay result")!=std::string::npos);else if(binding_fault)assert(std::string(error.what()).find("native capture failed: code=6")!=std::string::npos);else if(!changed_health)assert(std::string(error.what()).find("native_replay_gap:")!=std::string::npos);}
 if(binding_fault||changed_health){assert(failed);assert(runtime.processed_ticket==(test_mode=="nativefault"?1u:0u));}
 else if(malformed){assert(failed&&runtime.lanes->failure.load()==static_cast<unsigned>(LaneFault::replay_structure));if(test_mode=="early"||test_mode=="pending")assert(runtime.processed_ticket==0);else assert(runtime.processed_ticket==3);}
 else if(fault){assert(failed&&runtime.processed_ticket==1&&runtime.closed_ticket==0);}
 else {assert(!failed&&runtime.processed_ticket==3&&runtime.deferred_record_size);const auto deferred=runtime.deferred_record_size;runtime.deferred_record_size=0;replay_record(runtime.consume_buffer.data(),deferred);assert(runtime.processed_ticket==4&&runtime.closed_ticket==4);script(c,"if(steps.join(',')!=='e,l,e,generic-l')throw Error('barrier ordering')");}
 assert(runtime.batch_calls==1&&runtime.batch_issued==replay_batch_state().issued&&runtime.batch_finalized==replay_batch_state().finalized);
 if(fault)assert(runtime.batch_issued==2&&runtime.batch_finalized==1);
 if(!fault&&!malformed&&!binding_fault&&!changed_health)assert(runtime.batch_issued==3&&runtime.batch_finalized==3&&runtime.maximum_batch_edges==3&&runtime.batch_barriers==1);
 if(test_mode=="no-cap"||test_mode=="bool-cap"||test_mode=="mutable-cap")assert(owned::binding().lease_calls==8&&owned::binding().status_calls==4&&runtime.replay_health_calls==4&&runtime.controlled_finish_checks==3);
 if(test_mode=="normal")assert(owned::binding().lease_calls==2&&owned::binding().status_calls==1&&runtime.replay_health_calls==1&&runtime.controlled_finish_checks==3);
 }
 // Independent rejection of a public call without the native-issued controller.
 if(runtime.lanes->failure.load()==0){JSValue wrong[]{JS_NewObject(c),JS_UNDEFINED};auto rejected=js_batch_advance(c,JS_UNDEFINED,2,wrong);assert(JS_IsException(rejected)&&runtime.lanes->failure.load()==static_cast<unsigned>(LaneFault::replay_structure));auto ignored=JS_GetException(c);JS_FreeValue(c,ignored);JS_FreeValue(c,wrong[0]);}
 owned::end();for(auto& calls:runtime.receivers)for(auto& call:calls){JS_FreeValue(c,call.receiver);call={};}
 for(auto& h:runtime.hooks){JS_FreeValue(c,h->callbacks);JS_FreeValue(c,h->direct_entry);JS_FreeValue(c,h->direct_leave);JS_FreeValue(c,h->direct_contract);}runtime.hooks.clear();
 JS_FreeValue(c,runtime.replay_dispatch);JS_FreeValue(c,runtime.replay_batch);JS_FreeValue(c,runtime.batch_advance);JS_FreeValue(c,runtime.queue_reset);JS_FreeValue(c,runtime.resource_abort);JS_FreeValue(c,global);JS_FreeContext(c);JS_FreeRuntime(runtime.runtime);
 if(native_diagnostic)std::cout<<"Native diagnostic allocation failure hit once; same runtime reset and subsequent valid replay passed\n";
 std::cout<<"PASS_OWNED_BATCH actual engine/controller/owned view/QJS per-item lease/barrier/retained immutable/fault prefix\n";
 return 0;
}
