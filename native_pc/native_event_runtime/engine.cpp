#include "engine.h"
#include "engine_worker.h"
#include "engine_capture_lane.h"
#include "engine_capture_plan.h"
#include "engine_capture_config.h"
#include "engine_capture_pipeline.h"
#include "engine_terminal_fence.h"
#include "engine_capture_timing.h"
#include "engine_gc_policy.h"
#include "engine_vm_allocator.h"
#include "engine_platform.h"
#ifdef __ANDROID__
#include "android_module.h"
#else
#include <psapi.h>
#endif
#include "engine_interceptor.h"
extern "C" {
#include <quickjs.h>
}
#include "owned_replay_js.h"
#include "bridge_source.h"
#include "publication_source.h"
#include "cold_plan_source.h"
#include "json.hpp"
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <cstddef>
#include <exception>
#include <memory>
#include <new>
#include <mutex>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_set>
#include <vector>

extern "C" void arkdps_hook_leave();

namespace { struct Runtime; }
namespace arkdps { bool publish_pending_sampling_checkpoint(Runtime&); }
namespace {
constexpr std::size_t max_read = 1024 * 1024;
constexpr std::size_t max_allocated = 64 * 1024 * 1024;
struct Hook {
    unsigned timing_id = 0;
    std::string timing_name;
    void* address = nullptr;
    void* original = nullptr;
    void* thunk = nullptr;
    JSValue callbacks = JS_UNDEFINED;
    JSValue direct_entry = JS_UNDEFINED, direct_leave = JS_UNDEFINED;
    JSValue direct_contract = JS_UNDEFINED;
    JSValue buff_leaf = JS_UNDEFINED;
    bool detached = false;
    std::atomic<bool> admitting{false};
    arkdps::capture::CompiledPlan capture_plan;
    void bind_buff_leaf(JSContext* c) {
        if(!capture_plan.buff_identity_demand)return;
        auto method=JS_GetPropertyStr(c,callbacks,"arkdpsBuffLeaf");
        if(JS_IsException(method))throw std::runtime_error("invalid Buff leaf callback");
        if(JS_IsFunction(c,method))buff_leaf=method;
        else JS_FreeValue(c,method);
    }
};
struct Allocation { std::uintptr_t base; std::size_t size; };
// Worker only. One unit is one dispatch, including its dequeue, decoding,
// and any publication it performs. A whole batch is charged to one group.
struct ReplayWork {
    enum Group : unsigned { empty_hp, hp, paired_buff, other_buff, apply, unit, other, count };
    struct Cost { std::uint64_t edges=0, ns=0; };
    std::array<Cost,count> costs{};
    void record(Group group,std::uint64_t edges,std::chrono::steady_clock::duration elapsed) noexcept {
        auto& cost=costs[group];
        cost.edges+=edges;
        cost.ns+=std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count();
    }
    nlohmann::json report() const {
        constexpr const char* keys[]={"empty_hp","hp","paired_buff","other_buff","apply","unit","other"};
        static_assert(std::size(keys)==count);
        nlohmann::json result{{"version",1}};
        for(unsigned i=0;i<count;++i)
            result[keys[i]]={{"edges",costs[i].edges},{"ns",costs[i].ns}};
        return result;
    }
};
struct TimingTable;
struct PreparedReplay;
struct BoundedReplayBatch {
    bool active=false;unsigned issued=0,finalized=0,limit=32;
    std::size_t first_size=0;
    std::chrono::steady_clock::time_point deadline;
    JSValue controller=JS_UNDEFINED,header=JS_UNDEFINED;
    std::unique_ptr<PreparedReplay> pending;
    std::exception_ptr native_failure;
};
struct Runtime {
    arkdps::Interceptor interceptor;
    std::uint64_t replayed_snapshot_bytes=0;
    ReplayWork replay_work;
    arkdps::EngineWorker worker;
    std::unique_ptr<TimingTable> timing_table;
    BoundedReplayBatch batch;
    std::unique_ptr<arkdps::capture::CaptureLanes> lanes;
    std::atomic<arkdps::capture::CaptureLanes*> ingress{nullptr};
    arkdps::capture::CaptureConfigurations configurations;
    std::uint64_t processed_ticket = 0, closed_ticket = 0, delivered_sequence = 0, published_sequence = 0;
    std::uint64_t acknowledged_sequence = 0, queue_epoch = 1, sequence_floor = 0;
    bool replay_active = false;
    arkdps::capture::TerminalFence terminal_fence;
    arkdps::capture::CallbackTimingRegistry callback_timings;
    JSValue prefix_projection = JS_UNDEFINED, queue_reset = JS_UNDEFINED;
    JSValue publication_publish = JS_UNDEFINED, publication_request = JS_UNDEFINED;
    JSValue mode_state = JS_UNDEFINED, mode_install = JS_UNDEFINED, graph_retire = JS_UNDEFINED;
    std::atomic<std::uint64_t> capture_mode_epoch{0};
    std::atomic<std::uint64_t> cold_publication_request{0};
    std::uint64_t published_mode_epoch = 0;
    int desired_mode = -1;
    bool publication_ready=false;
    std::unique_ptr<arkdps::capture::CompiledPlan> sampling_plan;
    std::unique_ptr<arkdps::capture::Snapshot> sampling_snapshot;
    // A sampling cut may still be pinned during replay. Never borrow it.
    std::unique_ptr<arkdps::capture::Snapshot> replay_reads;
    // One frozen observation belongs to the existing sampling request. Its raw
    // ticket is a replay barrier, never a business/ACK cursor.
    bool sampling_cut_pending=false,sampling_cut_cold=false,sampling_cut_paused=false;
    arkdps::capture::RecordHeader sampling_cut_header{};
    std::uint64_t sampling_cut_activity=0;
    std::string sampling_cut_kind;
    JSValue sampling_dispatch=JS_UNDEFINED, sampling_record=JS_UNDEFINED;
    std::uint64_t sampling_serial=0, sampling_attempts=0, sample_request=0, completed_sample_request=0, sample_mode_epoch=0;
    // Worker-only cumulative wall ticks. A retry may return before choosing a
    // cold plan, in which case it belongs to the non-cold count.
    struct SamplingWork {std::uint64_t attempts=0,total_qpc=0,max_qpc=0;};
    SamplingWork sampling_cold_work, sampling_non_cold_work;
    // Worker-owned counts. A producer already admitted before a cut can
    // still arrive afterwards, so count actual records as well as grants.
    std::uint64_t worker_first_requests=0, producer_grants=0, producer_records=0, producer_cold_records=0;
    std::uint64_t publication_graph_installs=0, publication_graph_updates=0;
    std::string sampling_retry_reason;
    std::string completed_sample_token, published_token, sample_kind, sample_opening_token;
    // Worker-only diagnostics. A subsequent request can change sample_kind
    // and advance sampling_serial while the independently sealed point stands.
    struct PublishedCheckpoint {
        std::uint64_t request=0,serial=0;
        const char* kind=nullptr; // fixed literal, never a borrowed string
    } published_checkpoint;
    nlohmann::json publication_failure = nullptr; // Worker-owned immutable first failure numbers.
    nlohmann::json runtime_failure = nullptr; // Worker-owned, bounded first drain failure only.
    struct ResetFailure {unsigned stage=0,reason=0,exception_kind=0;} reset_failure;
    nlohmann::json pending_retirement = nullptr;
    unsigned drain_stage = 0;
    bool drain_record_valid = false;
    std::uint64_t drain_ticket=0;
    unsigned drain_hook=0,drain_edge=0;
    unsigned replay_step=0;
    // First fault sites are replay validation (1), graph mutation (2), and
    // provider/lease handling (3). Capture numbers before any JS allocation.
    struct ReplayFault {
        unsigned site=0,reason=0,checkpoint=0,owned_status=0;
        int field=-1;
        bool vm_failure=false;
    } replay_fault;
    bool replay_unsafe=false,certified_replay_failure=false,replay_vm_failure=false,replay_failure_proven=false;
    unsigned vm_exception_kind=0,resource_abort_kind=0;
    std::uint64_t vm_memory_bytes=0;
    std::uint64_t resource_abort_ticket=0,resource_abort_nonce=0;
    bool resource_abort_armed=false;
    bool graph_candidate_rejected=false;
    struct GraphCommit {
        std::uint64_t configuration=0,epoch=0,revision=0,ticket=0;
        unsigned kind=0;
    } graph_commit;
    std::uint64_t certified_replay_ticket=0;
    JSValue certified_replay_error=JS_UNDEFINED;

    std::uint64_t published_ticket = 0;
    arkdps::capture::RecordHeader replay_header;
    JSValue replay_dispatch = JS_UNDEFINED, replay_batch = JS_UNDEFINED, batch_advance = JS_UNDEFINED;
    JSValue resource_abort=JS_UNDEFINED;
    JSValue retention_diagnostics=JS_UNDEFINED;
    JSValue publication_retire=JS_UNDEFINED;
    struct RetentionDiagnostics {
        bool sampled=false,memory_available=false,allocator_only=false,js_available=false,pending_retirement=false;
        std::uint64_t sample_id=0,queue_epoch=0,sampled_at_qpc=0,qpc_frequency=0,duration_us=0;
        std::uint64_t configuration_count=0,role_count=0,receiver_count=0,replay_depth=0;
        JSMemoryUsage memory{};
        // One slot per JS subsystem count; kept in step with the names table.
        std::array<std::uint64_t,25> js_counts{};
        std::uint32_t js_present=0;
    } retention;
    std::chrono::steady_clock::time_point next_retention_sample{}, next_gc_sample{};
    std::size_t gc_sample_bytes=0;
    std::uint64_t gc_sample_id=0, collected_sample_id=0, last_forced_gc_ms=0;
    std::size_t deferred_record_size=0;
    std::uint64_t batch_calls=0,batch_issued=0,batch_finalized=0,batch_barriers=0,single_replayed=0;
    unsigned maximum_batch_edges=0;
    std::uint64_t replay_health_calls=0,controlled_finish_checks=0;
    std::array<std::uint64_t,8> replay_fallbacks{};
    JSValue materialization_count=JS_UNDEFINED;
    std::uint64_t planned_hp_edges=0,buff_identity_entries=0,buff_leaf_pairs=0;
    struct WorkerInvocation { JSValue receiver = JS_UNDEFINED; std::uint64_t id = 0; Hook* hook = nullptr; bool planned_hp_omission=false; };
    std::array<std::array<WorkerInvocation, 256>, 16> receivers{};
    std::array<unsigned, 16> replay_depth{};
    std::array<std::byte, arkdps::capture::record_capacity> consume_buffer{};
    JSRuntime* runtime = nullptr;
    JSContext* context = nullptr;
    JSValue dispatch = JS_UNDEFINED;
    std::vector<std::unique_ptr<Hook>> hooks;
    std::vector<Allocation> allocations;
    std::unordered_set<std::uintptr_t> exports;
    std::size_t allocated = 0;
    std::atomic<unsigned> active{0};
    std::atomic<std::uint64_t> activity_generation{0};
    std::atomic<bool> stopping{false};
    std::atomic<bool> capture_paused{false};
    bool capture_hooks_disabled = false;
    std::uint64_t capture_revision = 0;
    std::uint64_t pending_pause_revision = 0;
    bool capture_target_paused = false;
    std::string ready;
    std::string fatal;
    bool initialized = false;
};
// MinHook trampolines can still be returning after stop. Only the Frida
// adapter can seal every late entry/leave before freeing the VM and queues.
// A recoverable pipe disconnect never retires either owner.
Runtime*& runtime_owner() { static auto* value = new Runtime; return value; }
Runtime& state() {
    auto* runtime=runtime_owner();
    if (!runtime) throw std::runtime_error("PC capture owner retired");
    return *runtime;
}
// Worker only: a retained snapshot's quiet proof cannot close an unfinished
// replay invocation, even when every currently queued ticket was consumed.
bool sampling_replay_prefix_ready(const Runtime& runtime,std::uint64_t cut,bool own_quiet_proof) noexcept {
    const bool stacks_closed=std::all_of(runtime.replay_depth.begin(),runtime.replay_depth.end(),
        [](unsigned depth) noexcept { return depth==0; });
    return arkdps::capture::sampling_prefix_ready(runtime.processed_ticket,runtime.closed_ticket,cut,
        runtime.sample_kind=="terminal",own_quiet_proof,stacks_closed);
}
// Only a clean bridge receipt or an allocation failure before callback entry
// grants this scope. Structural errors never use the reducer reset path.
struct JavaScriptException : std::runtime_error {
    using std::runtime_error::runtime_error;
};
struct ReplayException : JavaScriptException {
    using JavaScriptException::JavaScriptException;
};
[[noreturn]] void throw_vm_replay_exception(JSContext* context);
void latch_vm_resource(JSContext* context,unsigned kind) noexcept;
bool replay_integrity_clean(const Runtime& runtime) noexcept {
    return runtime.lanes&&!runtime.replay_unsafe&&!runtime.replay_fault.site&&!runtime.graph_commit.kind
        &&runtime.lanes->terminal_failure.load(std::memory_order_acquire)==0;
}
bool queue_recovery_pending(const Runtime& runtime) noexcept {
    return runtime.initialized && runtime.fatal.empty() && !JS_IsUndefined(runtime.queue_reset)
        && replay_integrity_clean(runtime)
        && arkdps::capture::recoverable_queue_fault(runtime.lanes->failure.load(std::memory_order_acquire));
}
void append_reset_failure(nlohmann::json& diagnostic,const Runtime& runtime) noexcept {
    if(!runtime.reset_failure.reason)return;
    try {
        if(!diagnostic.is_object())diagnostic={{"version",1},{"stage",11},{"cause",4},
            {"json_exception_id",0},{"record",nullptr},{"script_lines",nlohmann::json::array()}};
        const auto& reset=runtime.reset_failure;
        diagnostic["reset_failure"]={{"version",1},{"stage",reset.stage},{"reason",reset.reason},
            {"exception_kind",reset.exception_kind}};
    } catch(...) {} // Secondary reset evidence cannot overwrite the original failure.
}
void remember_reset_failure(Runtime& runtime,unsigned stage,unsigned reason,unsigned kind=0) noexcept {
    if(!runtime.reset_failure.reason)runtime.reset_failure={stage,reason,kind};
}
std::string queue_recovery_retry(const Runtime& runtime) {
    auto reply=nlohmann::json{{"retry",true},{"error",nullptr},{"stopped",false},
        {"mark_retry_reason","native_queue_recovery_required"},{"native_queue_generation",runtime.queue_epoch},
        {"native_queue_failure_code",runtime.lanes->failure.load(std::memory_order_acquire)}};
    auto diagnostic=runtime.runtime_failure;append_reset_failure(diagnostic,runtime);
    if(diagnostic.is_object())reply["runtime_failure"]=std::move(diagnostic);
    return reply.dump();
}
std::uint64_t sampling_replay_limit(Runtime& runtime) noexcept {
    if(runtime.sampling_cut_pending) {
        const auto& cut=runtime.sampling_cut_header;
        if(cut.publication_request==runtime.sample_request&&runtime.sampling_cut_kind==runtime.sample_kind
            &&cut.mode_epoch==runtime.capture_mode_epoch.load(std::memory_order_acquire)
            &&runtime.sampling_cut_paused==runtime.capture_paused.load(std::memory_order_acquire)
            &&runtime.lanes->reserved.load(std::memory_order_acquire)>=cut.ticket)return cut.ticket;
        runtime.sampling_cut_pending=false;
    }
    return UINT64_MAX;
}
// Stages: 1 ingress health, 2 storage maintenance, 3 queue pop/header,
// 4 planned HP, 5 bounded replay, 6 single replay, 7 post-replay health,
// 8 lane reclaim, 9 ready/quiescent check, 10 graph retirement.
// Causes: 1 other std::exception, 2 JSON exception, 3 JS exception, 4 non-std.
// Optional exception_kind: 0 other, 1 RTTI bad_alloc, 2 unprintable JS value.
// Script sources: 1 event-probe.js, 2 native-bridge.js, 3 native-publication.js.
// This parser accepts only the existing engine-generated numeric ledger. It
// never copies an exception message or an unrecognized field into telemetry.
nlohmann::json runtime_replay_gap(std::string_view text,unsigned native_code=0) {
    constexpr std::string_view prefix="native_replay_gap:v1,";
    if(text.substr(0,prefix.size())==prefix)text.remove_prefix(prefix.size());
    else {
        constexpr std::string_view failed="native capture failed: code=";
        if(text.substr(0,failed.size())!=failed)return nullptr;
        text.remove_prefix(failed.size());
        if(native_code<1||native_code>14)return nullptr;
        const auto code=std::to_string(native_code);
        if(text.substr(0,code.size())!=code||text.substr(code.size(),2)!="; ")return nullptr;
        text.remove_prefix(code.size()+2);
        if(text.substr(0,prefix.size())!=prefix)return nullptr;
        text.remove_prefix(prefix.size());
    }
    const auto literal=[&](std::string_view value){
        if(text.substr(0,value.size())!=value)return false;
        text.remove_prefix(value.size());return true;
    };
    const auto number=[&](std::uint64_t maximum,std::uint64_t& value){
        value=0;unsigned digits=0;
        if(text.empty()||text.front()<'0'||text.front()>'9')return false;
        const bool zero=text.front()=='0';
        while(!text.empty()&&text.front()>='0'&&text.front()<='9') {
            const auto digit=static_cast<unsigned>(text.front()-'0');
            if(++digits>20||(digits>1&&zero)||value>maximum/10||
                (value==maximum/10&&digit>maximum%10))return false;
            value=value*10+digit;text.remove_prefix(1);
        }
        return true;
    };
    std::uint64_t hook,edge,ticket,role,checkpoint,field=0,count,bytes;
    if(!literal("h=")||!number(511,hook)||!literal(",e=")||!number(1,edge)||
       !literal(",t=")||!number(UINT64_MAX,ticket)||!literal(",r=")||!number(65535,role)||
       !literal(",p=")||!number(65535,checkpoint)||!literal(",f="))return nullptr;
    const bool absent=literal("-1");
    if((!absent&&!number(65535,field))||!literal(",g=")||!number(16,count)||!count||
       !literal(",m=")||!number(1048576,bytes)||!literal(",k="))return nullptr;
    auto codes=nlohmann::json::array(),frames=nlohmann::json::array();
    do {
        std::uint64_t code;
        if(codes.size()==16||!number(31,code))return nullptr;
        codes.push_back(code);
    }while(literal("."));
    if(!literal(",q="))return nullptr;
    if(!literal("0"))do {
        std::uint64_t source,line;
        if(frames.size()==3||!number(2,source)||!source||!literal(":")||
           !number(999999,line)||!line)return nullptr;
        frames.push_back({source,line});
    }while(literal("."));
    if(!text.empty())return nullptr;
    return {{"version",1},{"hook_id",hook},{"edge",edge},{"ticket",std::to_string(ticket)},
        {"role",role},{"checkpoint",checkpoint},{"field_id",absent?-1:static_cast<int>(field)},
        {"gap_count",count},{"metadata_read_size",bytes},{"codes",std::move(codes)},{"frames",std::move(frames)}};
}
void remember_runtime_failure(Runtime& runtime,const std::exception* error) noexcept {
    if(runtime.runtime_failure.is_object())return;
    try {
        unsigned cause=error?1:4,id=0,exception_kind=0;
        std::string text;
        if(error) {
            const char* raw=error->what();std::size_t size=0;
            if(raw)while(size<4096&&raw[size])++size;
            text.assign(raw?raw:"",size);
            if(dynamic_cast<const JavaScriptException*>(error))cause=3;
            if(dynamic_cast<const std::bad_alloc*>(error))exception_kind=1;
            else if(text=="unprintable JavaScript exception"){cause=3;exception_kind=2;}
            if(const auto* json=dynamic_cast<const nlohmann::json::exception*>(error)) {
                cause=2;if(json->id>=100&&json->id<=599)id=static_cast<unsigned>(json->id);
            } else for(const char* type:{"Error:","InternalError:","TypeError:","ReferenceError:","RangeError:","SyntaxError:"})
                if(text.rfind(type,0)==0){cause=3;break;}
        }
        nlohmann::json lines=nlohmann::json::array();
        const char* sources[]={"event-probe.js:","native-bridge.js:","native-publication.js:"};
        // Only numeric locations from stack lines; never echo a message/path.
        auto start=text.find('\n');
        while(start!=std::string::npos&&lines.size()<3) {
            const auto end=text.find('\n',start+1);
            for(unsigned source=0;source<3&&lines.size()<3;++source) {
                const auto at=text.find(sources[source],start+1);
                if(at==std::string::npos||(end!=std::string::npos&&at>=end))continue;
                auto cursor=at+std::strlen(sources[source]);unsigned line=0,digits=0;
                while(cursor<text.size()&&text[cursor]>='0'&&text[cursor]<='9'&&digits<8) {
                    line=line*10+static_cast<unsigned>(text[cursor++]-'0');++digits;
                }
                if(digits&&digits<=7&&line>=1&&line<=1000000&&
                    (cursor==text.size()||text[cursor]<'0'||text[cursor]>'9'))
                    lines.push_back({{"source",source+1},{"line",line}});
            }
            start=end;
        }
        nlohmann::json record=nullptr;
        if(runtime.drain_record_valid) {
            record={{"ticket",std::to_string(runtime.drain_ticket)},{"hook_id",runtime.drain_hook},
                {"edge",runtime.drain_edge}};
            if(runtime.drain_hook<runtime.hooks.size()&&!runtime.hooks[runtime.drain_hook]->timing_name.empty())
                record["hook"]=runtime.hooks[runtime.drain_hook]->timing_name;
        }
        runtime.runtime_failure={{"version",1},{"stage",runtime.drain_stage},{"cause",cause},
            {"json_exception_id",id},{"record",std::move(record)},{"script_lines",std::move(lines)}};
        if(exception_kind)runtime.runtime_failure["exception_kind"]=exception_kind;
        if(runtime.replay_step)runtime.runtime_failure["replay_step"]=runtime.replay_step;
        const auto& fault=runtime.replay_fault;
        if(fault.site)runtime.runtime_failure["first_fault"]={{"site",fault.site},{"reason",fault.reason},
            {"checkpoint",fault.checkpoint},{"field_id",fault.field},{"owned_status",fault.owned_status},
            {"vm_failure",fault.vm_failure}};
        if(runtime.replay_vm_failure||arkdps::owned_js::binding().vm_failure)runtime.runtime_failure["vm_failure"]=true;
        const auto& owner=arkdps::owned_js::binding();const auto& provider=owner.provider_failure;
        if(provider.operation&&provider.lease_nonce==owner.lease_nonce&&provider.ticket==runtime.replay_header.ticket
                &&(!runtime.drain_record_valid||provider.ticket==runtime.drain_ticket)) {
            runtime.runtime_failure["provider_failure"]={{"version",1},{"exception_kind",provider.exception_kind},
                {"ticket",std::to_string(provider.ticket)},{"lease_nonce",std::to_string(provider.lease_nonce)},
                {"operation",provider.operation}};
            if(provider.exception_kind&&provider.memory_available)
                runtime.runtime_failure["provider_failure"]["malloc_size"]=provider.malloc_size;
        }
        if(runtime.vm_exception_kind>=1&&runtime.vm_exception_kind<=2)runtime.runtime_failure["vm_exception_kind"]=runtime.vm_exception_kind;
        if(runtime.vm_exception_kind>=1&&runtime.vm_exception_kind<=2)runtime.runtime_failure["vm_memory_bytes"]=runtime.vm_memory_bytes;
        const auto native_code=runtime.lanes?runtime.lanes->failure.load(std::memory_order_acquire):0;
        if(native_code>=1&&native_code<=14)runtime.runtime_failure["native_failure_code"]=native_code;
        const auto terminal=runtime.lanes?runtime.lanes->terminal_failure.load(std::memory_order_acquire):0;
        if(terminal)runtime.runtime_failure["terminal_failure_code"]=terminal;
        auto gap=runtime_replay_gap(text,native_code);
        if(gap.is_object()&&runtime.drain_record_valid&&
           gap.at("ticket")==std::to_string(runtime.drain_ticket)&&
           gap.at("hook_id")==runtime.drain_hook&&gap.at("edge")==runtime.drain_edge)
            runtime.runtime_failure["replay_gap"]=std::move(gap);
    } catch (...) {} // Diagnostic allocation failure must not replace the original poison.
}
void remember_publication_failure(Runtime& runtime,const nlohmann::json& reply,unsigned origin,unsigned stage=0) noexcept {
    if(runtime.publication_failure.is_object())return;
    try {
        constexpr std::uint64_t safe=9007199254740991ULL;
        const char* counts[]={"acknowledged","read_through","store_sequence","store_event_count","store_retained_bytes",
            "published_through","marks_count","metadata_bytes","max_events","max_bytes","max_marks"};
        nlohmann::json result{{"version",1},{"failure_code",9},{"reason_code",0},{"origin",origin},
            {"sampling_stage",stage},{"store_state_available",false}};
        for(const auto* key:counts)result[key]=0;
        if(reply.is_object()&&reply.contains("native_publication_diagnostic")) {
            const auto& value=reply.at("native_publication_diagnostic");
            const auto number=[&](const char* key,std::uint64_t maximum) {
                if(!value.contains(key)||!value.at(key).is_number_integer())return false;
                if(value.at(key).is_number_unsigned())return value.at(key).get<std::uint64_t>()<=maximum;
                const auto n=value.at(key).get<std::int64_t>();return n>=0&&static_cast<std::uint64_t>(n)<=maximum;
            };
            bool valid=value.is_object()&&number("version",1)&&value.at("version")==1
                &&number("failure_code",9)&&value.at("failure_code")==9&&number("reason_code",255)
                &&(value.at("reason_code")==255||(value.at("reason_code")>=1&&value.at("reason_code")<=22))
                &&value.contains("store_state_available")&&value.at("store_state_available").is_boolean();
            for(const auto* key:counts)valid=valid&&number(key,safe);
            if(valid) {
                result["reason_code"]=value.at("reason_code");result["store_state_available"]=value.at("store_state_available");
                for(const auto* key:counts)result[key]=value.at(key);
            }
        }
        runtime.publication_failure=std::move(result);
    } catch(...) {} // Diagnostics cannot replace or downgrade the original failure.
}
struct EntryFrame {
    std::uint64_t rax, rcx, rdx, r8, r9, r10, hook, stack;
    std::array<std::uint8_t, 96> xmm;
    std::uint64_t original_r11;
    std::uint64_t return_target;
};
static_assert(offsetof(EntryFrame, return_target) == 0xa8);
struct ReturnFrame { std::uint64_t rax, rdx; std::array<std::uint8_t, 32> xmm; };
// Diagnostics have no ownership of the VM lock. Every thread writes only its
// own fixed cells; snapshots use bounded seqlock reads outside the VM mutex.
// There is no hot-path allocation, log, global RMW, division, or clock when off.
constexpr unsigned timing_threads = 16, timing_cells = 1032;
constexpr unsigned timing_request = 1024, timing_transport_base = 1028;
struct TimingCell {
    std::atomic<std::uint64_t> revision{0}, calls{0}, samples{0}, ticks{0}, exclusive{0}, maximum{0};
    std::atomic<std::uint64_t> wait{0}, wait_max{0}, hold{0}, hold_max{0}, js{0}, reads{0}, bytes{0}, read_ticks{0}, read_spans{0};
};
struct TimingThread {
    std::atomic<arkdps::platform::ThreadId> owner{0};
    std::array<TimingCell, timing_cells> cells;
};
// Transport framing outlives a retired Frida worker for stop retries. Only
// the flags belong to the pinned image, never the large per-thread counters.
struct TimingTable { std::array<TimingThread, timing_threads> threads; };
struct TimingState {
    std::atomic<bool> enabled{false}, thread_overflow{false};
};
TimingState timing_state;
std::uint64_t ticks_now() noexcept {
    return arkdps::platform::ticks();
}
class CallbackTimer final {
public:
    explicit CallbackTimer(bool leave) noexcept : leave_(leave) {
        auto& runtime=state();
        if (!timing_state.enabled.load(std::memory_order_relaxed) || !runtime.lanes->enabled.load(std::memory_order_acquire)
            || runtime.lanes->failure.load(std::memory_order_relaxed)) return;
        const auto tid=arkdps::platform::current_thread();
        for (unsigned i=0;i<arkdps::capture::lane_count;++i) {
            if (runtime.lanes->owner_id(i)!=tid) continue;
#ifdef ARKDPS_OBSERVED_PAGE_READ
            if(runtime.callback_timings.select(i,&system_draw_)){index_=i;start_=ticks_now();}
            else if(system_draw_)index_=i;
#else
            if(runtime.callback_timings.select(i)){index_=i;start_=ticks_now();}
#endif
            break;
        }
    }
    void bind(arkdps::capture::Lane& lane,unsigned hook) noexcept {
        if ((!start_ && !system_draw_) || hook>=arkdps::capture::timing_hooks
                || state().lanes->lanes[index_].get()!=&lane) {start_=0;system_draw_=false;return;}
        hook_=hook;generation_=lane.generation.load(std::memory_order_acquire);bound_=start_!=0;
    }
    arkdps::capture::SystemReadTiming* read_timing() noexcept {
        return system_draw_ && timing_state.enabled.load(std::memory_order_relaxed) ? &system_ : nullptr;
    }
    void stack_read() noexcept {++extra_reads_;extra_bytes_+=8;}
    // Reuse the queue-age timestamp. Only selected nonempty snapshots take
    // an extra clock reading. Empty HP spans retain their zero-read path.
    void snapshot_done(std::uint64_t begin) noexcept {
        // Exclusive of the normal callback sample. This duration includes
        // the extra read clocks and measures only the eligible snapshot.
        if(system_draw_ && (system_.reads || system_.queries) && system_.valid && begin) {
            const auto end=ticks_now();
            if(end>=begin)state().callback_timings.system_cell(index_,hook_,leave_).record(
                generation_,system_.reads,system_.ticks,end-begin,
                system_.queries,system_.pages,system_.accepted,system_.query_ticks);
        }
        if(!bound_ || begin<start_)return;
        const auto end=ticks_now();
        if(end>=begin)snapshot_elapsed_=end-begin;
    }
    void publication_done(std::uint64_t begin,const arkdps::capture::Lane& lane) noexcept {
        if(!begin)return;
        const auto end=ticks_now();
        if(end<begin)return;
        if(bound_ && begin>=start_)snapshot_elapsed_=end-begin;
        state().callback_timings.publications[lane.index].record(
            lane.generation.load(std::memory_order_acquire),end-begin,0,0,0,false,snapshot_elapsed_);
    }
    std::size_t* enqueue_size() noexcept {return bound_?&enqueued_:nullptr;}
    void capture(const arkdps::capture::Snapshot& snapshot,bool queued) noexcept {
        reads_=snapshot.read_count;bytes_=snapshot.read_bytes;dropped_=!queued;
    }
    void empty_span() noexcept { dropped_=false; }
    ~CallbackTimer(){finish();}
    void finish() noexcept {
        if(!start_ || !bound_)return;
        bound_=false;
        const auto end=ticks_now();
        state().callback_timings.cell(index_,hook_,leave_).record(generation_,end>=start_?end-start_:0,
            reads_+extra_reads_,bytes_+extra_bytes_,enqueued_,dropped_,snapshot_elapsed_);
    }
private:
    unsigned index_=0,hook_=0;bool leave_=false,bound_=false,dropped_=true,system_draw_=false;
    arkdps::capture::SystemReadTiming system_{};
    std::uint64_t start_=0,generation_=0,reads_=0,bytes_=0,extra_reads_=0,extra_bytes_=0;
    std::size_t enqueued_=0;
    std::optional<std::uint64_t> snapshot_elapsed_;
};
TimingThread* timing_slot() noexcept {
    // Only the worker and its serial transport use these cells. The server
    // waits for each job and joins the worker before deleting its owner.
    auto* runtime=runtime_owner();
    if (!runtime || !runtime->timing_table) return nullptr;
    auto& threads=runtime->timing_table->threads;
    const auto id = arkdps::platform::current_thread();
    for (auto& slot : threads)
        if (slot.owner.load(std::memory_order_relaxed)==id) return &slot;
    for (auto& slot : threads) {
        arkdps::platform::ThreadId empty=0;
        if (slot.owner.compare_exchange_strong(empty,id,std::memory_order_relaxed)) return &slot;
    }
    timing_state.thread_overflow.store(true,std::memory_order_relaxed);
    return nullptr;
}
std::uint32_t timing_random = 0x9e3779b9u; // Worker-only sampler.
void timing_add(std::atomic<std::uint64_t>& value, std::uint64_t delta) noexcept {
    value.store(value.load(std::memory_order_relaxed) + delta, std::memory_order_relaxed);
}
struct TimingSpan;
TimingSpan* timing_active = nullptr;
struct TimingSpan {
    TimingCell* cell = nullptr;
    TimingSpan* parent = nullptr;
    std::uint64_t start = 0, child = 0, wait = 0, hold = 0, js = 0;
    std::uint64_t reads = 0, bytes = 0, read_ticks = 0;
    bool sampled = false, detail_sampled = false;
    explicit TimingSpan(std::string_view operation, bool full = false) noexcept {
        if (!timing_state.enabled.load(std::memory_order_relaxed)) return;
        // Match the four request rows exported by timing_snapshot().
        const auto id=timing_request + (operation=="mark" ? 0u :
            operation=="read" || operation=="terminal_read" ? 1u : operation=="ack" ? 2u : 3u);
        auto* slot = timing_slot();
        if (!slot || id >= timing_cells) return;
        cell = &slot->cells[id];
        timing_add(cell->calls, 1);
        timing_random ^= timing_random << 13;
        timing_random ^= timing_random >> 17;
        timing_random ^= timing_random << 5;
        const bool selected = (timing_random & 127u) == 0;
        sampled = full || timing_active || selected;
        if (sampled) {
            parent = timing_active;
            detail_sampled = selected || (parent && parent->detail_sampled);
            timing_active = this; start = ticks_now();
        }
    }
    ~TimingSpan() noexcept {
        if (!sampled) return;
        const auto elapsed = ticks_now() - start;
        timing_active = parent;
        if (parent) parent->child += elapsed;
        cell->revision.fetch_add(1, std::memory_order_acq_rel);
        timing_add(cell->samples, 1); timing_add(cell->ticks, elapsed);
        timing_add(cell->exclusive, elapsed > child ? elapsed-child : 0);
        cell->maximum.store((std::max)(cell->maximum.load(std::memory_order_relaxed), elapsed), std::memory_order_relaxed);
        timing_add(cell->wait, wait); timing_add(cell->hold, hold); timing_add(cell->js, js);
        cell->wait_max.store((std::max)(cell->wait_max.load(std::memory_order_relaxed), wait), std::memory_order_relaxed);
        cell->hold_max.store((std::max)(cell->hold_max.load(std::memory_order_relaxed), hold), std::memory_order_relaxed);
        timing_add(cell->reads, reads); timing_add(cell->bytes, bytes); timing_add(cell->read_ticks, read_ticks);
        timing_add(cell->read_spans, detail_sampled ? 1 : 0);
        cell->revision.fetch_add(1, std::memory_order_acq_rel);
    }
};
struct ReadTiming {
    TimingSpan* span = timing_active && timing_active->detail_sampled ? timing_active : nullptr;
    std::uint64_t start = span ? ticks_now() : 0;
    explicit ReadTiming(std::size_t bytes) noexcept { if (span) { ++span->reads; span->bytes += bytes; } }
    ~ReadTiming() { if (span) span->read_ticks += ticks_now()-start; }
};
nlohmann::json timing_snapshot() {
    const auto summary_started = ticks_now();
    using Json = nlohmann::json;
    const auto frequency=arkdps::platform::frequency();
    Json rows = Json::array();
    unsigned skipped = 0, omitted = 0;
    for (const auto& thread : state().timing_table->threads) {
        const auto owner = thread.owner.load(std::memory_order_relaxed);
        if (!owner) continue;
        for (unsigned id=0; id<timing_cells; ++id) {
            const auto& c = thread.cells[id];
            if (!c.calls.load(std::memory_order_relaxed)) continue;
            if (rows.size() >= 128) { ++omitted; continue; }
            Json row;
            bool consistent = false;
            for (unsigned attempt=0; attempt<2 && !consistent; ++attempt) {
                const auto revision = c.revision.load(std::memory_order_acquire);
                if (revision & 1) continue;
                row = {{"thread_id", owner}, {"cell", id}, {"calls", c.calls.load(std::memory_order_relaxed)},
                    {"samples", c.samples.load(std::memory_order_relaxed)}, {"ticks", c.ticks.load(std::memory_order_relaxed)},
                    {"exclusive_ticks", c.exclusive.load(std::memory_order_relaxed)}, {"max_ticks", c.maximum.load(std::memory_order_relaxed)},
                    {"vm_wait_ticks", c.wait.load(std::memory_order_relaxed)}, {"vm_wait_max_ticks", c.wait_max.load(std::memory_order_relaxed)},
                    {"vm_hold_max_ticks", c.hold_max.load(std::memory_order_relaxed)},
                    {"vm_hold_ticks", c.hold.load(std::memory_order_relaxed)}, {"js_ticks", c.js.load(std::memory_order_relaxed)},
                    {"read_calls", c.reads.load(std::memory_order_relaxed)}, {"read_bytes", c.bytes.load(std::memory_order_relaxed)},
                    {"read_detail_spans", c.read_spans.load(std::memory_order_relaxed)},
                    {"read_ticks", c.read_ticks.load(std::memory_order_relaxed)}};
                std::atomic_thread_fence(std::memory_order_acquire);
                consistent = c.revision.load(std::memory_order_relaxed) == revision;
            }
            if (!consistent) { ++skipped; continue; }
            if (id < timing_request) {
                const auto index = id/2;
                row["kind"] = id%2 ? "hook_leave" : "hook_enter";
                if (index < state().hooks.size()) {
                    const auto& hook = state().hooks[index];
                    row["hook"] = hook->timing_name;
                    row["address"] = reinterpret_cast<std::uintptr_t>(hook->address);
                }
            } else {
                static const char* names[] = {"request_mark", "request_read", "request_ack", "request_other",
                    "transport_parse", "transport_encode", "transport_write", "transport_other"};
                row["kind"] = names[id-timing_request];
            }
            rows.push_back(std::move(row));
        }
    }
#ifndef __ANDROID__
    FILETIME created{}, exited{}, kernel{}, user{};
    GetProcessTimes(GetCurrentProcess(), &created, &exited, &kernel, &user);
#endif
    return {{"schema", 1}, {"enabled", timing_state.enabled.load(std::memory_order_relaxed)},
        {"pid", arkdps::platform::process_id()}, {"qpc", ticks_now()}, {"qpc_frequency", frequency},
#ifndef __ANDROID__
        {"process_created_filetime", (static_cast<std::uint64_t>(created.dwHighDateTime)<<32)|created.dwLowDateTime},
#endif
        {"summary_build_ticks", ticks_now()-summary_started},
        {"sampling", "hooks_random_1_in_128_nested_inherited_requests_all_reads_detail_1_in_128"}, {"cumulative", true},
        {"thread_capacity", timing_threads}, {"thread_overflow", timing_state.thread_overflow.load(std::memory_order_relaxed)},
        {"skipped_busy_cells", skipped}, {"omitted_cells", omitted}, {"rows", std::move(rows)}};
}

std::string string(JSContext* context, JSValueConst value) {
    const char* text = JS_ToCString(context, value);
    if (!text) throw std::runtime_error("JavaScript string conversion failed");
    try {
        const std::string result(text);
        JS_FreeCString(context, text);
        return result;
    } catch (...) {JS_FreeCString(context,text);throw;}
}
std::string exception_value(JSContext* context,JSValueConst value) {
    // Error data properties are inert. Never coerce an arbitrary thrown object
    // or invoke its stack getter while deciding whether recovery is safe.
    std::string result;
    if(JS_IsError(context,value)) {
        for(const char* property:{"message","stack"}) {
            const auto atom=JS_NewAtom(context,property);
            if(atom==JS_ATOM_NULL)break;
            JSPropertyDescriptor descriptor{};
            const int found=JS_GetOwnProperty(context,&descriptor,value,atom);
            JS_FreeAtom(context,atom);
            if(found==1) {
                if(!(descriptor.flags&JS_PROP_GETSET)&&JS_IsString(descriptor.value)) {
                    try {
                        auto text=string(context,descriptor.value);
                        if(!text.empty())result+=(result.empty()?"Error: ":"\n")+text;
                    } catch (...) {}
                }
                JS_FreeValue(context,descriptor.value);
                JS_FreeValue(context,descriptor.getter);JS_FreeValue(context,descriptor.setter);
            }
        }
    } else if(!JS_IsObject(value)&&!JS_IsException(value)) {
        try {result=string(context,value);} catch (...) {}
    }
    if(JS_HasException(context))JS_FreeValue(context,JS_GetException(context));
    return result.empty()?"unprintable JavaScript exception":result;
}
std::string exception(JSContext* context) {
    const auto value=JS_GetException(context);
    try {
        auto result=exception_value(context,value);
        JS_FreeValue(context,value);return result;
    } catch (...) { JS_FreeValue(context,value);throw; }
}
void latch_vm_resource(JSContext* context,unsigned kind) noexcept {
    auto& runtime=state();
    if(!runtime.vm_exception_kind) {
        runtime.vm_exception_kind=kind;
        runtime.vm_memory_bytes=JS_ArkDpsMallocSize(JS_GetRuntime(context));
    }
    if(!runtime.resource_abort_kind) {
        const auto& owner=arkdps::owned_js::binding();
        runtime.resource_abort_ticket=owner.active?owner.ticket:runtime.drain_ticket;
        runtime.resource_abort_nonce=owner.lease_nonce;
    }
    runtime.resource_abort_kind=kind;runtime.replay_failure_proven=true;runtime.replay_vm_failure=true;
}
[[noreturn]] void throw_vm_replay_exception(JSContext* context) {
    const auto value=JS_GetException(context);
    const auto kind=JS_ArkDpsResourceErrorKind(context,value);
    auto& runtime=state();
    const bool clean=replay_integrity_clean(runtime);
    if(kind>=1&&kind<=2&&clean) {
        latch_vm_resource(context,static_cast<unsigned>(kind));
    }
    std::string message;
    try{message=exception_value(context,value);}catch(...){JS_FreeValue(context,value);throw;}
    JS_FreeValue(context,value);
    if(kind>=1&&kind<=2&&clean)throw ReplayException(message);
    runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
    throw JavaScriptException(message);
}
void disable_hooks() noexcept {
    for (const auto& hook : state().hooks) {
        state().interceptor.disable(*hook);
        hook->detached = true;
    }
}
void fail(const std::string& message) noexcept {
    auto& runtime = state();
    try { if (runtime.fatal.empty()) runtime.fatal = message; } catch (...) {}
    if(runtime.context)JS_FreeValue(runtime.context,runtime.certified_replay_error);
    runtime.certified_replay_error=JS_UNDEFINED;runtime.certified_replay_failure=false;
    runtime.certified_replay_ticket=0;
    // Close admission first. Outstanding leaves retain their original invocation.
    for (const auto& hook : runtime.hooks) runtime.interceptor.queue(*hook,false);
}
std::uint64_t integer(JSContext* context, JSValueConst value) {
    std::int64_t result = 0;
    if (JS_ToBigInt64(context, &result, value) < 0)
        throw std::runtime_error("expected a BigInt address or integer");
    return static_cast<std::uint64_t>(result);
}
std::size_t size(JSContext* context, JSValueConst value, std::size_t limit = max_read) {
    std::int64_t result = -1;
    if (JS_ToInt64(context, &result, value) < 0 || result < 0 || static_cast<std::uint64_t>(result) > limit)
        throw std::runtime_error("memory length exceeds the bounded runtime limit");
    return static_cast<std::size_t>(result);
}
void read(std::uintptr_t address, void* destination, std::size_t count) {
    if (state().replay_active) {
        state().lanes->poison(arkdps::capture::LaneFault::live_replay_access);
        throw std::runtime_error("live native read forbidden during captured replay");
    }
    ReadTiming timing(count);
    if (count > max_read || address + count < address) throw std::runtime_error("invalid read range");
    if (count && !arkdps::platform::copy_local(address,destination,count))
        throw std::runtime_error("unreadable native memory");
}

template <typename Operation>
JSValue guarded(JSContext* context, Operation&& operation) {
    try { return operation(); }
    catch (const std::exception& error) { return JS_ThrowInternalError(context, "%s", error.what()); }
    catch (...) { return JS_ThrowInternalError(context, "native runtime failure"); }
}
JSValue js_read(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (count != 2) throw std::runtime_error("read requires address and length");
        std::vector<std::uint8_t> bytes(size(c, args[1]));
        read(integer(c, args[0]), bytes.data(), bytes.size());
        return JS_NewArrayBufferCopy(c, bytes.data(), bytes.size());
    });
}
JSValue js_write(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (state().replay_active) { state().lanes->poison(arkdps::capture::LaneFault::live_replay_access); throw std::runtime_error("live native operation forbidden during captured replay"); }
        if (count != 2) throw std::runtime_error("write requires address and bytes");
        const auto address = integer(c, args[0]);
        std::size_t bytes = 0;
        auto* contents = JS_GetArrayBuffer(c, &bytes, args[1]);
        if (!contents || bytes > max_read || address + bytes < address) throw std::runtime_error("invalid owned memory write");
        bool owned = false;
        for (const auto& allocation : state().allocations)
            if (address >= allocation.base && address + bytes <= allocation.base + allocation.size) { owned = true; break; }
        if (!owned) throw std::runtime_error("writes are limited to Memory.alloc buffers");
        std::memcpy(reinterpret_cast<void*>(address), contents, bytes);
        return JS_UNDEFINED;
    });
}
JSValue js_allocate(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (state().replay_active) { state().lanes->poison(arkdps::capture::LaneFault::live_replay_access); throw std::runtime_error("live native operation forbidden during captured replay"); }
        if (count != 1) throw std::runtime_error("alloc requires length");
        const auto bytes = size(c, args[0]);
        auto& runtime = state();
        if (!bytes || runtime.allocated + bytes > max_allocated) throw std::runtime_error("allocation limit exceeded");
        auto* memory = arkdps::platform::allocate(bytes);
        if (!memory) throw std::runtime_error("allocation failed");
        runtime.allocations.push_back({reinterpret_cast<std::uintptr_t>(memory), bytes});
        runtime.allocated += bytes;
        return JS_NewBigUint64(c, reinterpret_cast<std::uintptr_t>(memory));
    });
}
JSValue js_cstring(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (count != 1) throw std::runtime_error("CString requires address");
        auto address = integer(c, args[0]);
        std::string result;
        for (std::size_t i = 0; i < 65536; ++i) {
            char value = 0; read(address + i, &value, 1);
            if (!value) return JS_NewStringLen(c, result.data(), result.size());
            result.push_back(value);
        }
        throw std::runtime_error("unterminated bounded native string");
    });
}
JSValue js_utf16(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (count != 2) throw std::runtime_error("UTF16 requires address and length");
        const auto length = size(c, args[1], max_read / 2);
#ifdef __ANDROID__
        if(length>arkdps::capture::max_string_units) throw std::runtime_error("Android string exceeds capture limit");
        std::vector<std::byte> bytes(length*2);
        read(integer(c,args[0]),bytes.data(),bytes.size());
        return arkdps::owned_js::owned_utf16(c,bytes.data(),static_cast<std::int32_t>(length));
#else
        std::wstring value(length, L'\0');
        read(integer(c, args[0]), value.data(), length * sizeof(wchar_t));
        if (!length) return JS_NewString(c, "");
        const auto required = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, value.data(), static_cast<int>(length), nullptr, 0, nullptr, nullptr);
        if (required <= 0) throw std::runtime_error("invalid UTF16 native string");
        std::string result(required, '\0');
        if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, value.data(), static_cast<int>(length), result.data(), required, nullptr, nullptr))
            throw std::runtime_error("UTF16 conversion failed");
        return JS_NewStringLen(c, result.data(), result.size());
#endif
    });
}
#ifndef __ANDROID__
std::string module_name(HMODULE module) {
    std::array<wchar_t, 32768> path{};
    const auto length = GetModuleFileNameW(module, path.data(), static_cast<DWORD>(path.size()));
    if (!length || length >= path.size()) throw std::runtime_error("module name unavailable");
    std::wstring name(path.data(), length);
    const auto separator = name.find_last_of(L"\\/");
    name = name.substr(separator == std::wstring::npos ? 0 : separator + 1);
    std::string result;
    for (const auto character : name) {
        if (character > 127) throw std::runtime_error("unsupported non-ASCII module name");
        result.push_back(static_cast<char>(character));
    }
    return result;
}
#endif
JSValue js_module(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (count != 1) throw std::runtime_error("module lookup requires name");
        const auto name = string(c, args[0]);
#ifdef __ANDROID__
        if (name!=arkdps::android::library) throw std::runtime_error("unverified Android module");
        const auto& image=arkdps::android::image();
        auto result=JS_NewObject(c);
        JS_SetPropertyStr(c,result,"name",JS_NewString(c,arkdps::android::library));
        JS_SetPropertyStr(c,result,"base",JS_NewBigUint64(c,image.base));
        JS_SetPropertyStr(c,result,"size",JS_NewUint32(c,image.size));
#else
        auto module = GetModuleHandleA(name.c_str());
        MODULEINFO information{};
        if (!module || !GetModuleInformation(GetCurrentProcess(), module, &information, sizeof(information))) throw std::runtime_error("module unavailable");
        auto result = JS_NewObject(c);
        JS_SetPropertyStr(c, result, "name", JS_NewString(c, module_name(module).c_str()));
        JS_SetPropertyStr(c, result, "base", JS_NewBigUint64(c, reinterpret_cast<std::uintptr_t>(module)));
        JS_SetPropertyStr(c, result, "size", JS_NewUint32(c, information.SizeOfImage));
#endif
        return result;
    });
}
JSValue js_find_module(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (count != 1) throw std::runtime_error("module lookup requires address");
#ifdef __ANDROID__
        if (!arkdps::android::owns(integer(c,args[0])))return JS_NULL;
        return JS_NewString(c,arkdps::android::library);
#else
        HMODULE module = nullptr;
        if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                               reinterpret_cast<LPCWSTR>(integer(c, args[0])), &module)) return JS_NULL;
        return JS_NewString(c, module_name(module).c_str());
#endif
    });
}
JSValue js_export(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (count != 2) throw std::runtime_error("export lookup requires module and symbol");
        const auto name = string(c, args[0]), symbol = string(c, args[1]);
#ifdef __ANDROID__
        auto address=arkdps::android::exported(name,symbol);
#else
        if (_stricmp(name.c_str(), "GameAssembly.dll") || symbol.rfind("il2cpp_", 0) != 0) throw std::runtime_error("only official IL2CPP exports may be called");
        auto module = GetModuleHandleA(name.c_str());
        auto address = module ? GetProcAddress(module, symbol.c_str()) : nullptr;
#endif
        if (!address) throw std::runtime_error("required IL2CPP export missing");
        state().exports.insert(reinterpret_cast<std::uintptr_t>(address));
        return JS_NewBigUint64(c, reinterpret_cast<std::uintptr_t>(address));
    });
}
JSValue js_native_call(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (state().replay_active) { state().lanes->poison(arkdps::capture::LaneFault::live_replay_access); throw std::runtime_error("live native operation forbidden during captured replay"); }
        if (count != 2) throw std::runtime_error("native call requires function and arguments");
        const auto address = integer(c, args[0]);
        if (!state().exports.count(address)) throw std::runtime_error("unregistered IL2CPP export");
        auto length_value = JS_GetPropertyStr(c, args[1], "length");
        const auto length = size(c, length_value, 12);
        JS_FreeValue(c, length_value);
        std::array<std::uint64_t, 12> values{};
        for (std::size_t index = 0; index < length; ++index) {
            auto value = JS_GetPropertyUint32(c, args[1], static_cast<std::uint32_t>(index));
            values[index] = integer(c, value);
            JS_FreeValue(c, value);
        }
        using Function = std::uint64_t (*)(std::uint64_t,std::uint64_t,std::uint64_t,std::uint64_t,std::uint64_t,std::uint64_t,
                                          std::uint64_t,std::uint64_t,std::uint64_t,std::uint64_t,std::uint64_t,std::uint64_t);
        const auto result = reinterpret_cast<Function>(address)(values[0],values[1],values[2],values[3],values[4],values[5],
                                                               values[6],values[7],values[8],values[9],values[10],values[11]);
        return JS_NewBigUint64(c, result);
    });
}
// Deliberately held closed while sustained worker throughput is under review.
// Compiler support and source contracts are tested separately from readiness.
JSValue js_capture_capabilities(JSContext* c, JSValueConst, int, JSValueConst*) {
    const auto text=arkdps::capture::capture_capabilities(true).dump();
    return JS_ParseJSON(c,text.data(),text.size(),"native-capture-capabilities.json");
}
bool publication_resource_error(JSContext* context,JSValueConst value);
JSValue publish_graph_js(JSContext* c,int count,JSValueConst* args,bool publication) {
    return guarded(c,[&] {
        auto& runtime=state();runtime.graph_candidate_rejected=false;
        if(runtime.replay_active&&runtime.graph_commit.kind) {
            runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
            throw std::runtime_error("previous capture graph commit is unconfirmed");
        }
        bool have_epoch=false;std::uint64_t epoch=0;
        const arkdps::capture::CaptureConfiguration* previous=nullptr;
        try {
            if(count!=1)throw std::runtime_error("capture graph publication requires one graph");
            auto encoded=JS_JSONStringify(c,args[0],JS_UNDEFINED,JS_UNDEFINED);
            if(JS_IsException(encoded)) {
                const auto value=JS_GetException(c);
                if(publication_resource_error(c,value)) {
                    runtime.graph_candidate_rejected=true;runtime.replay_vm_failure=true;
                }
                if(JS_HasException(c))JS_FreeValue(c,JS_GetException(c));
                return JS_Throw(c,value);
            }
            std::string text;
            try{text=string(c,encoded);}catch(...){JS_FreeValue(c,encoded);throw;}
            JS_FreeValue(c,encoded);
            const auto graph=nlohmann::json::parse(text);
            epoch=arkdps::capture::plan_uint(graph.at("mode_epoch"),arkdps::capture::capture_mode_slots-1);
            previous=runtime.configurations.pin(epoch);have_epoch=true;
            runtime.configurations.publish(graph,publication);
            if(publication) {
                ++runtime.publication_graph_installs;
                if(graph.contains("reuse_revision"))++runtime.publication_graph_updates;
            }
            if(runtime.replay_active) {
                const auto* committed=runtime.configurations.pin(epoch);
                const auto* component=publication?committed->publication.get():committed->scope.get();
                runtime.graph_commit={committed->id,epoch,component->revision,runtime.replay_header.ticket,publication?2u:1u};
            }
            return JS_UNDEFINED;
        } catch(const std::bad_alloc&) {
            if(!have_epoch||runtime.configurations.pin(epoch)==previous) {
                runtime.graph_candidate_rejected=true;runtime.replay_vm_failure=true;
            }
            throw;
        }
    });
}
JSValue js_publish_scope(JSContext* c,JSValueConst,int count,JSValueConst* args) {
    return publish_graph_js(c,count,args,false);
}
JSValue js_publish_publication(JSContext* c,JSValueConst,int count,JSValueConst* args) {
    return publish_graph_js(c,count,args,true);
}
JSValue js_graph_candidate_rejected(JSContext*,JSValueConst,int,JSValueConst*) {
    auto& runtime=state();const auto& owner=arkdps::owned_js::binding();
    if(!runtime.graph_candidate_rejected||!runtime.replay_active||!runtime.replay_unsafe||!owner.active
            ||owner.ticket!=runtime.replay_header.ticket
            ||runtime.lanes->terminal_failure.load(std::memory_order_acquire))return JS_FALSE;
    runtime.graph_candidate_rejected=false;runtime.replay_unsafe=false;return JS_TRUE;
}
JSValue js_confirm_graph_commit(JSContext*,JSValueConst,int count,JSValueConst* args) {
    auto& runtime=state();const auto& owner=arkdps::owned_js::binding();
    if(count!=3||!JS_IsNumber(args[0])||!JS_IsNumber(args[1])||!JS_IsNumber(args[2]))return JS_FALSE;
    double kind=0,epoch=0,revision=0;
    JS_ToFloat64(runtime.context,&kind,args[0]);JS_ToFloat64(runtime.context,&epoch,args[1]);JS_ToFloat64(runtime.context,&revision,args[2]);
    if((kind!=1&&kind!=2)||!std::isfinite(epoch)||epoch<0||epoch>=arkdps::capture::capture_mode_slots||epoch!=std::floor(epoch)
            ||!std::isfinite(revision)||revision<1||revision>9007199254740991.0||revision!=std::floor(revision))return JS_FALSE;
    const auto* config=runtime.configurations.pin(static_cast<std::uint64_t>(epoch));
    const auto* graph=config?(kind==1?config->scope.get():config->publication.get()):nullptr;
    if(!graph||graph->revision!=static_cast<std::uint64_t>(revision)
            ||runtime.lanes->terminal_failure.load(std::memory_order_acquire))return JS_FALSE;
    if(!runtime.replay_active)return JS_TRUE;
    const auto& pending=runtime.graph_commit;
    if(!runtime.replay_unsafe||!owner.active||owner.ticket!=runtime.replay_header.ticket
            ||pending.ticket!=owner.ticket||pending.configuration!=config->id
            ||pending.kind!=static_cast<unsigned>(kind)||pending.epoch!=static_cast<std::uint64_t>(epoch)
            ||pending.revision!=static_cast<std::uint64_t>(revision))return JS_FALSE;
    runtime.graph_commit={};runtime.graph_candidate_rejected=false;runtime.replay_unsafe=false;return JS_TRUE;
}
JSValue js_attach(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (count != 2 || !JS_IsObject(args[1])) throw std::runtime_error("hook requires address and callbacks");
        auto& runtime = state();
        if (runtime.hooks.size() >= 512 || runtime.initialized || runtime.stopping.load() || !runtime.fatal.empty())
            throw std::runtime_error("native hook registration is unavailable");
        auto hook = std::make_unique<Hook>();
        hook->timing_id = static_cast<unsigned>(runtime.hooks.size());
        auto label = JS_GetPropertyStr(c, args[1], "arkdpsName");
        if (JS_IsString(label)) hook->timing_name = string(c, label).substr(0, 96);
        JS_FreeValue(c, label);
        hook->address = reinterpret_cast<void*>(integer(c, args[0]));
        auto contract=JS_GetPropertyStr(c,args[1],"arkdpsCaptureContract");
        auto encoded=JS_JSONStringify(c,contract,JS_UNDEFINED,JS_UNDEFINED);
        JS_FreeValue(c,contract);
        if (JS_IsException(encoded) || JS_IsUndefined(encoded)) {
            JS_FreeValue(c,encoded);
            throw std::runtime_error("native hook requires a complete capture contract");
        }
        std::string capture_json;
        try { capture_json=string(c,encoded); } catch (...) { JS_FreeValue(c,encoded); throw; }
        JS_FreeValue(c,encoded);
        hook->capture_plan=arkdps::capture::compile_plan(nlohmann::json::parse(capture_json), reinterpret_cast<std::uintptr_t>(hook->address));
        for (unsigned i=0;i<hook->capture_plan.plan->field_count;++i)
            if (hook->capture_plan.plan->fields[i].id>=arkdps::capture::scope_field_base
                || hook->capture_plan.plan->fields[i].guard_id>=arkdps::capture::scope_guard_base)
                throw std::runtime_error("base capture fields overlap graph namespaces");
        runtime.configurations.intern(hook->capture_plan);

        hook->callbacks = JS_DupValue(c, args[1]);
        hook->bind_buff_leaf(c);
        // Setup-only immutable references: no mutable member lookup per raw edge.
        if (hook->capture_plan.hp_normal && hook->capture_plan.hp_observations_ready) {
            auto entry=JS_GetPropertyStr(c,args[1],"arkdpsDirectHpEntry");
            auto leave=JS_GetPropertyStr(c,args[1],"arkdpsDirectHpLeave");
            if (JS_IsFunction(c,entry) && JS_IsFunction(c,leave)) {
                hook->direct_entry=entry;hook->direct_leave=leave;
                hook->direct_contract=JS_GetPropertyStr(c,args[1],"arkdpsCaptureContract");
            } else {JS_FreeValue(c,entry);JS_FreeValue(c,leave);}
        }
        runtime.interceptor.prepare(hook.get());
        const auto id = runtime.hooks.size();
        runtime.hooks.push_back(std::move(hook));
        return JS_NewUint32(c, static_cast<std::uint32_t>(id));
    });
}
JSValue js_detach(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] {
        if (count != 1) throw std::runtime_error("detach requires hook id");
        const auto id = size(c, args[0], 511);
        if (id >= state().hooks.size()) throw std::runtime_error("invalid hook id");
        auto& hook = state().hooks[id];
        if (!hook->detached) {
            if (!state().interceptor.queue(*hook,false)) throw std::runtime_error("could not queue hook disable");
            hook->detached = true;
        }
        return JS_UNDEFINED;
    });
}
JSValue js_send(JSContext* c, JSValueConst, int count, JSValueConst* args) {
    return guarded(c, [&] { if (count != 1) throw std::runtime_error("send requires JSON"); state().ready = string(c, args[0]); return JS_UNDEFINED; });
}
JSValue js_active(JSContext* c, JSValueConst, int, JSValueConst*) {
    auto& runtime=state();
    return JS_NewUint32(c, runtime.replay_active ? runtime.replay_header.active : runtime.active.load());
}
JSValue js_mark_replay_structural(JSContext*,JSValueConst,int count,JSValueConst* args) {
    auto& runtime=state();
    if(runtime.replay_active) {
        if(!runtime.replay_fault.site&&count==4
                &&JS_VALUE_GET_TAG(args[0])==JS_TAG_INT&&JS_VALUE_GET_TAG(args[1])==JS_TAG_INT
                &&JS_VALUE_GET_TAG(args[2])==JS_TAG_INT&&JS_VALUE_GET_TAG(args[3])==JS_TAG_INT) {
            const int site=JS_VALUE_GET_INT(args[0]),reason=JS_VALUE_GET_INT(args[1]);
            const int checkpoint=JS_VALUE_GET_INT(args[2]),field=JS_VALUE_GET_INT(args[3]);
            if(site>=1&&site<=3&&reason>=0&&reason<=31&&checkpoint>=0&&checkpoint<=65535&&field>=-1&&field<=65535) {
                const auto& owner=arkdps::owned_js::binding();
                runtime.replay_fault={static_cast<unsigned>(site),static_cast<unsigned>(reason),
                    static_cast<unsigned>(checkpoint),static_cast<unsigned>(owner.error),field,owner.vm_failure};
            }
        }
        runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
    }
    return JS_UNDEFINED;
}
JSValue js_replay_vm_failure(JSContext*,JSValueConst,int,JSValueConst*) {
    auto& runtime=state();const auto& owner=arkdps::owned_js::binding();
    const bool failed=runtime.replay_active&&owner.active&&owner.vm_failure
        &&owner.ticket==runtime.replay_header.ticket&&owner.roles==&runtime.configurations.roles
        &&!arkdps::capture::OwnedReplayView::structural(owner.error)&&replay_integrity_clean(runtime);
    if(failed)runtime.replay_vm_failure=true;
    return JS_NewBool(runtime.context,failed);
}
JSValue js_replay_vm_call_failure(JSContext*,JSValueConst,int,JSValueConst*) {
    auto& runtime=state();const auto& owner=arkdps::owned_js::binding();
    const auto failure=runtime.lanes->failure.load(std::memory_order_acquire);
    return JS_NewBool(runtime.context,runtime.replay_active&&owner.active&&owner.vm_failure&&owner.js_exception
        &&owner.ticket==runtime.replay_header.ticket
        &&runtime.lanes->terminal_failure.load(std::memory_order_acquire)==0
        &&(!failure||arkdps::capture::recoverable_queue_fault(failure)));
}
JSValue js_replay_disallow_recovery(JSContext*,JSValueConst,int,JSValueConst*) {
    if(state().replay_active)state().replay_unsafe=true;
    return JS_UNDEFINED;
}
JSValue js_replay_resource_abort_allowed(JSContext* c,JSValueConst,int count,JSValueConst* args) {
    const auto& runtime=state();
    const auto& owner=arkdps::owned_js::binding();
    const bool allowed=count==1&&runtime.resource_abort_armed&&runtime.resource_abort_kind>=1&&runtime.resource_abort_kind<=2
        &&queue_recovery_pending(runtime)&&runtime.lanes->calls_quiescent()
        &&!runtime.replay_active&&!owner.active&&runtime.resource_abort_nonce==owner.lease_nonce;
    if(!allowed)return JS_FALSE;
    if(JS_IsNull(args[0]))return JS_TRUE;
    if(!JS_IsString(args[0]))return JS_FALSE;
    std::size_t length=0;const auto* text=JS_ToCStringLen(c,&length,args[0]);
    if(!text)return JS_EXCEPTION;
    char digits[32];auto* cursor=digits+sizeof digits;auto ticket=runtime.resource_abort_ticket;
    do{*--cursor=static_cast<char>('0'+ticket%10);ticket/=10;}while(ticket);
    const bool exact=length==static_cast<std::size_t>(digits+sizeof digits-cursor)&&std::memcmp(text,cursor,length)==0;
    JS_FreeCString(c,text);return JS_NewBool(c,exact);
}
JSValue js_certify_replay_failure(JSContext* c,JSValueConst,int count,JSValueConst* args) {
    auto& runtime=state();const auto& owner=arkdps::owned_js::binding();
    const auto failure=runtime.lanes->failure.load(std::memory_order_acquire);
    if(count!=1||!runtime.replay_active||runtime.replay_unsafe||!owner.active
            ||owner.ticket!=runtime.replay_header.ticket
            ||arkdps::capture::OwnedReplayView::structural(owner.error)
            ||(failure&&!arkdps::capture::recoverable_queue_fault(failure))
            ||runtime.lanes->terminal_failure.load(std::memory_order_acquire))return JS_FALSE;
    JS_FreeValue(c,runtime.certified_replay_error);
    runtime.certified_replay_error=JS_DupValue(c,args[0]);
    runtime.certified_replay_ticket=owner.ticket;runtime.certified_replay_failure=true;
    runtime.replay_vm_failure=runtime.replay_vm_failure||owner.vm_failure;
    return JS_TRUE;
}
JSValue js_replay_healthy(JSContext* c, JSValueConst, int, JSValueConst*) {
    auto& runtime=state();++runtime.replay_health_calls;
    return JS_NewBool(c,runtime.replay_active && arkdps::owned_js::binding().active
        && runtime.lanes->failure.load(std::memory_order_acquire)==0);
}
JSValue js_queue_retention_exhausted(JSContext* c,JSValueConst,int,JSValueConst*) {
    auto& runtime=state();
    if(!runtime.initialized||!runtime.replay_active||!runtime.fatal.empty()||JS_IsUndefined(runtime.queue_reset))
        return JS_FALSE;
    runtime.lanes->poison(arkdps::capture::LaneFault::retention_full);
    return JS_NewBool(c,queue_recovery_pending(runtime));
}
JSValue js_sampling_checkpoint(JSContext* c,JSValueConst,int count,JSValueConst* args) {
    auto& r=state();const auto& owner=arkdps::owned_js::binding();
    return JS_NewBool(c,count==1 && JS_IsObject(args[0]) && JS_IsObject(r.sampling_record)
        && JS_VALUE_GET_PTR(args[0])==JS_VALUE_GET_PTR(r.sampling_record)
        && r.replay_active && owner.active && owner.ticket==r.replay_header.ticket
        && r.replay_header.phase==arkdps::capture::Phase::checkpoint);
}
JSValue js_pid(JSContext* c, JSValueConst, int, JSValueConst*) { return JS_NewUint32(c, arkdps::platform::process_id()); }
void function(JSContext* c, JSValueConst global, const char* name, JSCFunction* callback, int arguments) {
    JS_SetPropertyStr(c, global, name, JS_NewCFunction(c, callback, name, arguments));
}
void evaluate(JSContext* c, const std::string& source, const char* filename) {
    auto value = JS_Eval(c, source.data(), source.size(), filename, JS_EVAL_TYPE_GLOBAL);
    if (JS_IsException(value)) throw std::runtime_error(exception(c));
    JS_FreeValue(c, value);
}

}


namespace {
nlohmann::json json_value(JSContext* c, JSValueConst value) {
    auto encoded=JS_JSONStringify(c,value,JS_UNDEFINED,JS_UNDEFINED);
    if (JS_IsException(encoded)) throw std::runtime_error(exception(c));
    std::string text;
    try { text=string(c,encoded); } catch (...) { JS_FreeValue(c,encoded); throw; }
    JS_FreeValue(c,encoded);
    return nlohmann::json::parse(text);
}
void install_mode_state(const nlohmann::json& mode) {
    auto& runtime=state();
    if (arkdps::capture::plan_uint(mode.at("version"),1)!=1
        || (mode.at("desired_mode")!="all" && mode.at("desired_mode")!="local"))
        throw std::runtime_error("invalid native capture mode state");
    const auto epoch=arkdps::capture::plan_uint(mode.at("mode_epoch"),9007199254740991ULL);
    runtime.desired_mode=mode.at("desired_mode")=="all" ? 1 : 0;
    // JS has already installed immutable history and graph configuration for
    // this epoch. No game thread waits for the worker or changes an old epoch.
    runtime.capture_mode_epoch.store(epoch,std::memory_order_release);
}
JSValue own_data_property(JSContext* context,JSValueConst object,JSAtom key) {
    JSPropertyDescriptor descriptor{};
    if(JS_GetOwnProperty(context,&descriptor,object,key)!=1)return JS_UNDEFINED;
    const bool data=(descriptor.flags&JS_PROP_GETSET)==0;
    auto value=data?descriptor.value:JS_UNDEFINED;
    if(!data)JS_FreeValue(context,descriptor.value);
    JS_FreeValue(context,descriptor.getter);JS_FreeValue(context,descriptor.setter);
    return value;
}
bool publication_resource_error(JSContext* context,JSValueConst value) {
    const auto kind=JS_ArkDpsResourceErrorKind(context,value);
    return kind==1||kind==2;
}
JSValue js_publication_resource_failure(JSContext* context,JSValueConst,int count,JSValueConst* args) {
    if(count!=1||!publication_resource_error(context,args[0]))return JS_FALSE;
    return JS_TRUE;
}
bool retry_publication_exception(Runtime& runtime,const char* reason="sampling_publication_resource_unavailable") {
    auto* context=runtime.context;
    if(!JS_HasException(context))throw std::runtime_error("publication exception lacks VM evidence");
    const auto value=JS_GetException(context);
    if(publication_resource_error(context,value)&&runtime.fatal.empty()
            &&runtime.lanes->terminal_failure.load(std::memory_order_acquire)==0) {
        JS_FreeValue(context,value);
        if(JS_HasException(context))JS_FreeValue(context,JS_GetException(context));
        if(reason)runtime.sampling_retry_reason=reason;
        return true;
    }
    std::string message;
    try{message=exception_value(context,value);}catch(...){JS_FreeValue(context,value);throw;}
    JS_FreeValue(context,value);throw JavaScriptException(message);
}
void configure_mode(const nlohmann::json& command) {
    if (!command.contains("autochess_enabled")) return;
    auto& runtime=state(); auto* c=runtime.context;
    if (!command.at("autochess_enabled").is_boolean()) throw std::runtime_error("autochess_enabled must be boolean");
    const int desired=command.at("autochess_enabled").get<bool>() ? 1 : 0;
    if (runtime.desired_mode==desired) return;
    if (!JS_IsFunction(c,runtime.mode_install) || runtime.desired_mode<0)
        throw std::runtime_error("native immutable capture mode control unavailable");
    const auto current=runtime.capture_mode_epoch.load(std::memory_order_acquire);
    if (current>=arkdps::capture::capture_mode_slots-1)
        throw std::runtime_error("native capture mode epoch budget exceeded");
    const auto target=current+1;
    std::array<JSAtom,3> keys{{JS_NewAtom(c,"version"),JS_NewAtom(c,"mode_epoch"),JS_NewAtom(c,"desired_mode_bit")}};
    auto barrier=JS_NewObject(c);
    bool prepared=!JS_IsException(barrier);
    if(prepared)prepared=JS_SetPropertyStr(c,barrier,"version",JS_NewInt32(c,1))>=0
        &&JS_SetPropertyStr(c,barrier,"mode_epoch",JS_NewInt64(c,target))>=0;
    for(const auto key:keys)prepared=prepared&&key!=JS_ATOM_NULL;
    if(!prepared) {
        for(const auto key:keys)JS_FreeAtom(c,key);
        JS_FreeValue(c,barrier);throw JavaScriptException(exception(c));
    }
    std::array<JSValue,2> arguments{{JS_NewBool(c,desired!=0),barrier}};
    auto answer=JS_Call(c,runtime.mode_install,JS_UNDEFINED,arguments.size(),arguments.data());
    JS_FreeValue(c,barrier);
    if(JS_IsException(answer)) {
        runtime.configurations.discard_unpublished_epoch(target);
        for(const auto key:keys)JS_FreeAtom(c,key);
        throw JavaScriptException(exception(c));
    }
    // Keys and reply storage were allocated before JS committed its history.
    // Read only inert own values, then commit the producer epoch without JSON
    // encoding/parsing or allocation after the JS transaction has succeeded.
    const auto version=own_data_property(c,answer,keys[0]);
    const auto epoch=own_data_property(c,answer,keys[1]);
    const auto mode=own_data_property(c,answer,keys[2]);
    const bool valid=JS_VALUE_GET_TAG(version)==JS_TAG_INT&&JS_VALUE_GET_INT(version)==1
        &&JS_VALUE_GET_TAG(epoch)==JS_TAG_INT&&static_cast<std::uint64_t>(JS_VALUE_GET_INT(epoch))==target
        &&JS_VALUE_GET_TAG(mode)==JS_TAG_INT&&JS_VALUE_GET_INT(mode)==desired;
    JS_FreeValue(c,version);JS_FreeValue(c,epoch);JS_FreeValue(c,mode);JS_FreeValue(c,answer);
    for(const auto key:keys)JS_FreeAtom(c,key);
    if(!valid) {
        if(JS_HasException(c))JS_FreeValue(c,JS_GetException(c));
        runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
        fail("native capture mode installation mismatch");
        throw std::runtime_error("native capture mode installation mismatch");
    }
    runtime.desired_mode=desired;
    runtime.capture_mode_epoch.store(target,std::memory_order_release);
}

struct PreparedReplay {
    const std::byte* bytes;arkdps::capture::RecordHeader header;Hook* hook;
    std::size_t segment_start,field_start;const std::byte* payload;
    std::array<JSValue,9> arguments;bool direct=false;
    std::uint64_t lease_nonce=0;
};
bool exact_replay_resource_boundary(const PreparedReplay& item,bool require_packet) noexcept {
    using namespace arkdps::capture;
    const auto& runtime=state();const auto& owner=arkdps::owned_js::binding();const auto& h=item.header;
    const auto* config=runtime.configurations.find(h.configuration_id);
    const auto failure=runtime.lanes->failure.load(std::memory_order_acquire);
    if(!runtime.replay_active||!owner.active||!item.lease_nonce||owner.lease_nonce!=item.lease_nonce
            ||owner.ticket!=h.ticket||owner.roles!=&runtime.configurations.roles
            ||owner.hp_plan!=&item.hook->capture_plan||owner.hp_phase!=h.phase||owner.hp_root!=h.args[0]
            ||owner.hp_checkpoint!=h.checkpoint||owner.hp_mode!=h.mode_epoch
            ||owner.configuration!=config||(h.configuration_id&&!config)
            ||((h.scope_revision||h.publication_revision)&&!config)||(config&&config->mode_epoch!=h.mode_epoch)
            ||owner.scope_revision!=h.scope_revision||owner.publication_revision!=h.publication_revision
            ||owner.graph_mode!=h.mode_epoch||owner.graph_checkpoint!=h.checkpoint||owner.concurrent!=h.capture_concurrent
            ||static_cast<unsigned>(owner.error)>10||OwnedReplayView::structural(owner.error)
            ||runtime.replay_header.ticket!=h.ticket||runtime.replay_header.hook_id!=h.hook_id
            ||runtime.replay_header.phase!=h.phase||runtime.replay_header.mode_epoch!=h.mode_epoch
            ||runtime.replay_header.checkpoint!=h.checkpoint||runtime.replay_header.configuration_id!=h.configuration_id
            ||runtime.replay_unsafe||runtime.replay_fault.site||runtime.graph_commit.kind
            ||runtime.lanes->terminal_failure.load(std::memory_order_acquire)
            ||(failure&&!recoverable_queue_fault(failure)))return false;
    if(h.scope_revision&&(!config->scope||config->scope->revision!=h.scope_revision))return false;
    if(h.publication_revision&&(!config->publication||config->publication->revision!=h.publication_revision))return false;
    return !require_packet||!item.direct||(owner.hp_issued&&owner.hp_packet_context==runtime.context
        &&owner.hp_packet_plan==&item.hook->capture_plan&&owner.hp_packet_nonce==item.lease_nonce
        &&owner.hp_packet_ticket==h.ticket&&owner.hp_packet_phase==h.phase&&owner.hp_packet_root==h.args[0]
        &&owner.hp_packet_checkpoint==h.checkpoint&&owner.hp_packet_mode==h.mode_epoch
        &&owner.hp_packet_configuration==config&&owner.hp_packet_configuration_id==h.configuration_id
        &&owner.hp_packet_scope==h.scope_revision&&owner.hp_packet_publication==h.publication_revision);
}
bool pending_replay_resource(JSContext* c,const PreparedReplay& item,bool require_packet) {
    const bool pending=JS_HasException(c);
    auto value=JS_GetException(c);
    const auto kind=JS_ArkDpsResourceErrorKind(c,value);
    const bool exact=kind>=1&&kind<=2&&exact_replay_resource_boundary(item,require_packet);
    if(exact)latch_vm_resource(c,static_cast<unsigned>(kind));
    if(pending)JS_Throw(c,value);else JS_FreeValue(c,value);
    return exact;
}
arkdps::capture::RecordHeader decode_replay_record_header(const std::byte* bytes,std::size_t length,std::uint64_t expected_ticket) {
    using namespace arkdps::capture;auto& runtime=state();
    RecordHeader header;
    if (length<sizeof header) {runtime.lanes->poison(LaneFault::replay_structure);throw std::runtime_error("short native capture header");}
    std::memcpy(&header,bytes,sizeof header);
    const auto required=sizeof header+header.parent_checkpoint_count*sizeof(ParentCheckpoint)+header.segment_count*sizeof(Segment)+header.field_count*sizeof(FieldState)+header.byte_count;
    if (header.descriptor_version || header.parent_checkpoint_count>invocation_depth || header.lane>=lane_count || !header.depth || header.depth>invocation_depth
        || header.hook_id>=runtime.hooks.size() || header.segment_count>max_segments
        || header.field_count>max_fields || header.byte_count>max_bytes || length!=required
        || header.ticket!=expected_ticket || (header.phase!=Phase::entry && header.phase!=Phase::leave))
        {runtime.lanes->poison(LaneFault::replay_structure);throw std::runtime_error("invalid native capture record");}
    if (structural_error(header.error)) {runtime.lanes->poison(LaneFault::replay_structure);throw std::runtime_error("native capture batch has a structural failure");}
    const auto& plan=runtime.hooks[header.hook_id]->capture_plan;
    if(header.support_local_scope!=plan.support_local_scope
            ||(header.support_local_scope&&(!plan.support_observer||!header.scope_unavailable
                ||header.configuration_id||header.scope_revision||header.publication_revision||header.cold_revision
                ||header.publication_request||header.publication_captured||header.projection_candidate
                ||header.zero_finish_cold||header.planned_hp_omission||header.parent_checkpoint_count)))
        {runtime.lanes->poison(LaneFault::replay_structure);throw std::runtime_error("native capture local scope policy mismatch");}
    return header;
}
void clear_replay_failure(Runtime& runtime) {
    arkdps::owned_js::binding().provider_failure={};
    JS_FreeValue(runtime.context,runtime.certified_replay_error);
    runtime.certified_replay_error=JS_UNDEFINED;runtime.certified_replay_failure=false;
    runtime.certified_replay_ticket=0;runtime.replay_unsafe=false;runtime.replay_vm_failure=false;
    runtime.replay_fault={};runtime.graph_candidate_rejected=false;runtime.graph_commit={};runtime.replay_failure_proven=false;
    runtime.vm_exception_kind=0;runtime.vm_memory_bytes=0;
}
PreparedReplay prepare_replay_record(const std::byte* bytes,std::size_t length,JSValueConst batch_header=JS_UNDEFINED) {
    using namespace arkdps::capture;
    auto& runtime=state(); auto* c=runtime.context;
    clear_replay_failure(runtime);
    const auto header=decode_replay_record_header(bytes,length,runtime.processed_ticket+1);
    runtime.drain_ticket=header.ticket;runtime.drain_hook=header.hook_id;
    runtime.drain_edge=static_cast<unsigned>(header.phase);runtime.drain_record_valid=true;
    auto* hook=runtime.hooks[header.hook_id].get();
    auto& depth=runtime.replay_depth[header.lane];
    auto& call=runtime.receivers[header.lane][header.depth-1];
    if (header.phase==Phase::entry) {
        if (header.depth!=depth+1 || call.id || header.parent!=(depth ? runtime.receivers[header.lane][depth-1].id : 0))
            {runtime.lanes->poison(LaneFault::replay_structure);throw std::runtime_error("native capture parent/entry topology mismatch");}
        call.id=header.invocation; call.hook=hook; ++depth;
    } else if (header.depth!=depth || call.id!=header.invocation || call.hook!=hook
               || header.parent!=(depth>1 ? runtime.receivers[header.lane][depth-2].id : 0))
        {runtime.lanes->poison(LaneFault::replay_structure);throw std::runtime_error("native capture leave topology mismatch");}
    const auto segment_start=sizeof header+header.parent_checkpoint_count*sizeof(ParentCheckpoint);
    const auto field_start=segment_start+header.segment_count*sizeof(Segment);
    const auto payload=bytes+field_start+header.field_count*sizeof(FieldState);
    const auto view_error=arkdps::owned_js::begin(bytes+segment_start,header.segment_count,
        bytes+field_start,header.field_count,payload,header.byte_count,
        runtime.configurations.roles,header.ticket,header.error,header.capture_concurrent);
    arkdps::owned_js::bind_hp_observation(&hook->capture_plan,header.phase,header.args[0],header.checkpoint,header.mode_epoch,
        header.arg_mask==3 ? header.args[1] : 0);
    arkdps::owned_js::bind_graphs(runtime.configurations.find(header.configuration_id),header.scope_revision,header.publication_revision,header.mode_epoch,header.checkpoint);
    if (view_error!=Error::ok)throw std::runtime_error("native owned view rejected structural capture");
    runtime.replay_header=header;runtime.replay_active=true;
    const auto nonce=arkdps::owned_js::binding().lease_nonce;
    const PreparedReplay resource_item{bytes,header,hook,segment_start,field_start,payload,{},false,nonce};
    if(header.phase==Phase::leave && call.planned_hp_omission && JS_IsUndefined(call.receiver)) {
        call.receiver=JS_NewObject(c); // Only an actual publication needs JS.
        if(JS_IsException(call.receiver)) {
            if(pending_replay_resource(c,resource_item,false))throw_vm_replay_exception(c);
            throw JavaScriptException(exception(c));
        }
    }
    // Copy a small worker-owned header once. The JS record decodes only the
    // properties a real callback reads; it never consults a later native lease.
    constexpr unsigned header_words=22;
    std::array<std::uint64_t,header_words+2*invocation_depth> packed{};
    const std::array<std::uint64_t,header_words> values{{header.ticket,header.invocation,header.parent,
        header.activity_begin,header.activity,header.thread_birth,header.publication_request,
        header.mode_epoch,header.scope_mode_epoch,header.scope_revision,
        header.publication_captured ? header.publication_revision : 0,header.cold_revision,
        header.hook_id,header.checkpoint,header.active,header.active_after,header.lane,header.thread_id,
        header.phase==Phase::entry ? 0u : 1u,header.closed_after ? 1u : 0u,
        (header.scope_unavailable ? 1u : 0u)|(header.capture_concurrent ? 2u : 0u)
            |(header.zero_finish_cold ? 4u : 0u)|(header.support_local_scope ? 8u : 0u),header.parent_checkpoint_count}};
    std::copy(values.begin(),values.end(),packed.begin());
    for (unsigned i=0;i<header.parent_checkpoint_count;++i) {
        ParentCheckpoint parent;
        std::memcpy(&parent,bytes+sizeof header+i*sizeof parent,sizeof parent);
        if (!parent.invocation || parent.invocation==header.invocation || parent.checkpoint!=i+1 || parent.reserved)
            throw std::runtime_error("invalid exact native parent checkpoint");
    }
    const auto parent_bytes=header.parent_checkpoint_count*sizeof(ParentCheckpoint);
    std::memcpy(packed.data()+header_words,bytes+sizeof header,parent_bytes);
    JSValue packed_bytes;
    if(JS_IsUndefined(batch_header))packed_bytes=JS_NewArrayBufferCopy(c,reinterpret_cast<const uint8_t*>(packed.data()),header_words*8+parent_bytes);
    else {
        std::size_t capacity=0;auto* target=JS_GetArrayBuffer(c,&capacity,batch_header);
        if(!target||capacity!=176||parent_bytes)throw std::runtime_error("invalid bounded batch header storage");
        std::memcpy(target,packed.data(),176);packed_bytes=JS_DupValue(c,batch_header);
    }
    if (JS_IsException(packed_bytes)) {
        if(pending_replay_resource(c,resource_item,false))throw_vm_replay_exception(c);
        throw JavaScriptException(exception(c));
    }
    // Only the ordinary, non-nested HP path can bypass generic arguments.
    // Publication/cold/parent/concurrent edges retain the complete old wrapper.
    const bool direct=direct_hp_reason(hook->capture_plan,header,
        JS_IsFunction(c,hook->direct_entry) && JS_IsFunction(c,hook->direct_leave))==DirectHpReason::eligible;
    auto prepared=direct ? arkdps::owned_js::prepare_hp_observation(c) : JS_UNDEFINED;
    auto method=direct ? JS_DupValue(c,header.phase==Phase::entry ? hook->direct_entry : hook->direct_leave)
        : JS_GetPropertyStr(c,hook->callbacks,header.phase==Phase::entry ? "onEnter" : "onLeave");
    auto callback_payload=direct ? JS_NewBigUint64(c,header.args[0]) : header.phase==Phase::entry
        ? JS_NewArrayBufferCopy(c,reinterpret_cast<const uint8_t*>(header.args.data()),hook->capture_plan.plan->arg_count*8)
        : JS_NewBigUint64(c,header.return_value);
    auto raw_return_address=!direct && header.phase==Phase::entry ? JS_NewBigUint64(c,header.return_address) : JS_UNDEFINED;
    std::array<JSValue,9> dispatch_args{{packed_bytes,method,call.receiver,callback_payload,
        JS_NewUint32(c,header.arg_mask),header.projection_candidate && header.closed_after ? runtime.prefix_projection : JS_UNDEFINED,
        raw_return_address,prepared,direct ? hook->direct_contract : JS_UNDEFINED}};
    if(!JS_IsUndefined(batch_header)&&!direct)throw std::runtime_error("complex record crossed bounded batch barrier");
    return PreparedReplay{bytes,header,hook,segment_start,field_start,payload,dispatch_args,direct,nonce};
}
bool replay_arguments_valid(const PreparedReplay& item) {
    const auto& args=item.arguments;
    return !JS_IsException(args[0])&&!JS_IsException(args[1])&&!JS_IsException(args[3])&&!JS_IsException(args[6])&&!JS_IsException(args[7])
        &&(!item.direct||JS_IsObject(args[7]));
}
void release_replay_arguments(PreparedReplay& item) {
    for(const unsigned index:{0u,1u,3u,6u,7u})JS_FreeValue(state().context,item.arguments[index]);
}
std::string replay_gap_diagnostic(const arkdps::capture::RecordHeader& header,JSValueConst answer,bool reducer_complete,bool receiver_valid) {
    using namespace arkdps::capture;auto& runtime=state();auto* c=runtime.context;
    std::string diagnostic="native_replay_gap:v1,h="+std::to_string(header.hook_id)
            +",e="+std::to_string(header.phase==Phase::entry?0:1)+",t="+std::to_string(header.ticket);
        const auto diagnostic_base=diagnostic;
        const auto fallback_code=std::string(reducer_complete&&!receiver_valid?"31":"30");
        auto failure_detail=JS_GetPropertyUint32(c,answer,4);
        try {
            const auto d=json_value(c,failure_detail);
            const auto bounded=[&](const char* key,int maximum,int fallback) {
                const auto it=d.find(key);if(it==d.end()||!it->is_number_integer())return fallback;
                const auto value=it->get<std::int64_t>();return value>=0&&value<=maximum?static_cast<int>(value):fallback;
            };
            unsigned role=0;
            if(d.contains("role")&&d["role"].is_string()) {
                const auto name=d["role"].get<std::string>();
                for(std::size_t i=0;i<runtime.configurations.roles.size();++i)
                    if(runtime.configurations.roles[i]==name){role=static_cast<unsigned>(i+1);break;}
            }
            diagnostic+=",r="+std::to_string(role)+",p="+std::to_string(bounded("checkpoint",65535,0))
                +",f="+std::to_string(bounded("field_id",65535,-1))+",g="+std::to_string(bounded("count",16,1))
                +",m="+std::to_string(bounded("metadata_read_size",1048576,0))+",k=";
            bool first=true;unsigned code_count=0;
            if(d.contains("codes")&&d["codes"].is_array())for(const auto& code:d["codes"]){
                if(!code.is_number_integer())continue;
                const auto n=code.get<int>();if(n<0||n>30)continue;
                if(!first)diagnostic+=".";
                diagnostic+=std::to_string(n);first=false;
                if(++code_count==16)break;
            }
            if(first)diagnostic+=fallback_code;
            diagnostic+=",q=";first=true;unsigned frame_count=0;
            if(d.contains("frames")&&d["frames"].is_array())for(const auto& frame:d["frames"]){
                if(!frame.is_array()||frame.size()!=2||!frame[0].is_number_integer()||!frame[1].is_number_integer())continue;
                const auto file=frame[0].get<int>(),line=frame[1].get<int>();
                if(file<1||file>2||line<1||line>999999)continue;
                if(!first)diagnostic+=".";
                diagnostic+=std::to_string(file)+":"+std::to_string(line);first=false;
                if(++frame_count==3)break;
            }
            if(first)diagnostic+="0";
        } catch(...) {diagnostic=diagnostic_base+",r=0,p=0,f=-1,g=1,m=0,k="+fallback_code+",q=0";}
    JS_FreeValue(c,failure_detail);return diagnostic;
}
void finish_replay_record(const PreparedReplay& item,JSValue answer,bool controlled=false) {
    using namespace arkdps::capture;
    auto& runtime=state();auto* c=runtime.context;const auto& header=item.header;auto* hook=item.hook;
    auto& depth=runtime.replay_depth[header.lane];auto& call=runtime.receivers[header.lane][header.depth-1];
    const auto* bytes=item.bytes;const auto segment_start=item.segment_start,field_start=item.field_start;const auto* payload=item.payload;
    runtime.replay_vm_failure=runtime.replay_vm_failure||arkdps::owned_js::binding().vm_failure;
    if(!JS_IsException(answer)&&JS_IsArray(c,answer)==1) {
        auto structural=JS_GetPropertyUint32(c,answer,7);
        if(JS_IsBool(structural)&&JS_ToBool(c,structural))runtime.lanes->poison(LaneFault::replay_structure);
        JS_FreeValue(c,structural);
    }
    if(controlled){
        ++runtime.controlled_finish_checks;
        const auto& owner=arkdps::owned_js::binding();
        const auto status=static_cast<unsigned>(owner.error);
        // Deferred, unused HP slot errors are not committed here. Only the
        // current binding status and persistent native poison are authoritative.
        const bool valid=runtime.replay_active && owner.active && owner.ticket==header.ticket
            && owner.roles==&runtime.configurations.roles && owner.hp_plan==&hook->capture_plan
            && owner.hp_phase==header.phase && owner.hp_root==header.args[0]
            && owner.hp_checkpoint==header.checkpoint && owner.hp_mode==header.mode_epoch
            && owner.hp_issued && owner.hp_packet_context==c
            && owner.configuration==runtime.configurations.find(header.configuration_id)
            && (!(header.configuration_id||header.scope_revision||header.publication_revision)||owner.configuration!=nullptr)
            && (!owner.configuration||owner.configuration->mode_epoch==header.mode_epoch)
            && owner.scope_revision==header.scope_revision && owner.publication_revision==header.publication_revision
            && owner.graph_mode==header.mode_epoch && owner.graph_checkpoint==header.checkpoint
            && owner.concurrent==header.capture_concurrent && status<=10
            && !OwnedReplayView::structural(owner.error)
            && runtime.replay_header.ticket==header.ticket && runtime.replay_header.hook_id==header.hook_id
            && runtime.replay_header.phase==header.phase;
        if(!valid)runtime.lanes->poison(LaneFault::replay_structure);
    }
    if(!replay_integrity_clean(runtime))runtime.lanes->poison(LaneFault::replay_structure);
    if(JS_IsException(answer)&&!(runtime.certified_replay_failure&&runtime.certified_replay_ticket==header.ticket)) {
        if(pending_replay_resource(c,item,true)){JS_FreeValue(c,answer);throw_vm_replay_exception(c);}
        // An older capacity fault does not certify an otherwise unknown JS
        // exception or a failed native ownership check.
        runtime.lanes->poison(LaneFault::replay_structure);
    }
    runtime.replay_active=false;
    if (const auto failure=runtime.lanes->failure.load(std::memory_order_acquire)) {
        std::string failure_message="native capture failed: code="+std::to_string(failure);
        // A native structural fault remains fatal. Preserve the same bounded
        // source ledger when it explains that fault, rather than replacing it
        // with a generic wrapper. No prefix/watermark advances on this branch.
        if(!JS_IsException(answer)&&JS_IsArray(c,answer)==1){
            auto complete=JS_GetPropertyUint32(c,answer,2);
            if(JS_IsBool(complete)&&JS_ToBool(c,complete)==0)
                failure_message+="; "+replay_gap_diagnostic(header,answer,false,true);
            JS_FreeValue(c,complete);
        }
        auto pending=JS_GetException(c);JS_FreeValue(c,pending);
        JS_FreeValue(c,answer);
        throw std::runtime_error(failure_message);
    }
    if(runtime.certified_replay_failure&&runtime.certified_replay_ticket==header.ticket) {
        const auto& owner=arkdps::owned_js::binding();
        if(!owner.active||owner.ticket!=header.ticket||OwnedReplayView::structural(owner.error)||runtime.replay_unsafe) {
            JS_FreeValue(c,answer);runtime.lanes->poison(LaneFault::replay_structure);
            throw std::runtime_error("certified callback failure lost its owned replay boundary");
        }
        runtime.replay_step=3;runtime.replay_failure_proven=true;
        const auto original=runtime.certified_replay_error;
        runtime.certified_replay_error=JS_UNDEFINED;runtime.certified_replay_failure=false;
        if(JS_HasException(c))JS_FreeValue(c,JS_GetException(c));
        JS_FreeValue(c,answer);
        std::string message;
        try {message=exception_value(c,original);}catch(...){JS_FreeValue(c,original);throw;}
        JS_FreeValue(c,original);throw ReplayException(message);
    }
    if (JS_IsException(answer)) throw JavaScriptException(exception(c));
    if (JS_IsArray(c,answer)!=1) {JS_FreeValue(c,answer);throw std::runtime_error("invalid native replay dispatch result");}
    auto recovery=JS_GetPropertyUint32(c,answer,5);
    auto complete_flag=JS_GetPropertyUint32(c,answer,2);
    const bool callback_failed=JS_VALUE_GET_TAG(recovery)==JS_TAG_INT&&JS_VALUE_GET_INT(recovery)==1
        &&JS_IsBool(complete_flag)&&JS_ToBool(c,complete_flag)==0;
    JS_FreeValue(c,complete_flag);
    JS_FreeValue(c,recovery);
    if(callback_failed) {
        const auto& owner=arkdps::owned_js::binding();
        if(!owner.active||owner.ticket!=header.ticket||OwnedReplayView::structural(owner.error)) {
            JS_FreeValue(c,answer);
            runtime.lanes->poison(LaneFault::replay_structure);
            throw std::runtime_error("callback failure lost its owned replay boundary");
        }
        runtime.replay_step=3;runtime.replay_failure_proven=true;
        auto original=JS_GetPropertyUint32(c,answer,6);
        std::string message;
        try {message=exception_value(c,original);}
        catch (...) {JS_FreeValue(c,original);JS_FreeValue(c,answer);throw;}
        JS_FreeValue(c,original);JS_FreeValue(c,answer);
        throw ReplayException(message);
    }
    auto record=JS_GetPropertyUint32(c,answer,0);
    auto projection=JS_GetPropertyUint32(c,answer,1);
    auto complete=JS_GetPropertyUint32(c,answer,2);
    auto receiver=JS_GetPropertyUint32(c,answer,3);
    const bool reducer_complete=JS_IsBool(complete) && JS_ToBool(c,complete)==1;
    const bool receiver_valid=JS_IsObject(receiver)
        && (header.phase==Phase::entry || JS_VALUE_GET_PTR(receiver)==JS_VALUE_GET_PTR(call.receiver));
    const bool valid=reducer_complete && receiver_valid;
    JS_FreeValue(c,complete);
    if (!valid || JS_IsException(record) || JS_IsException(projection)) {
        const auto diagnostic=replay_gap_diagnostic(header,answer,reducer_complete,receiver_valid);
        JS_FreeValue(c,answer);
        JS_FreeValue(c,record);JS_FreeValue(c,projection);JS_FreeValue(c,receiver);
        throw std::runtime_error(diagnostic);
    }
    JS_FreeValue(c,answer);
    if (header.phase==Phase::entry) call.receiver=receiver;
    else JS_FreeValue(c,receiver);
    if (header.phase==Phase::leave) {
        JS_FreeValue(c,call.receiver); call={}; --depth;
    }
    runtime.processed_ticket=header.ticket;
    const auto release_publication_claim=[&]() noexcept {
        if (!header.publication_request) return;
        ++runtime.producer_records;
        if(header.cold_revision)++runtime.producer_cold_records;
        // A failed or stale projection leaves the request pending for a future
        // candidate. The processed record no longer owns its producer claim.
        if (runtime.published_ticket!=header.ticket)
            require_cold_publication(runtime.cold_publication_request,header.publication_request);
        auto claimed=header.publication_request;
        runtime.lanes->publication_claim.compare_exchange_strong(claimed,0,std::memory_order_acq_rel);
    };
    if (header.closed_after) {
        runtime.closed_ticket=header.ticket;
        if (!JS_IsUndefined(projection) && !JS_IsNull(projection)) {
            std::array<JSValue,3> arguments{{record,projection,JS_TRUE}};
            // The journal is pure even though ReplayEnd already cleared the JS
            // read view. Native primitives remain forbidden throughout publish.
            runtime.replay_active=true;
            auto published=JS_Call(c,runtime.publication_publish,JS_UNDEFINED,arguments.size(),arguments.data());
            runtime.replay_active=false;
            JS_FreeValue(c,record);JS_FreeValue(c,projection);
            record=JS_UNDEFINED;projection=JS_UNDEFINED;
            const auto commit_publication=[&] {
                if(JS_IsException(published)&&retry_publication_exception(runtime))return;
                if (JS_IsException(published) || runtime.lanes->failure.load(std::memory_order_acquire)) {
                    JS_FreeValue(c,published);
                    throw std::runtime_error("native publication failed its owned boundary");
                }
                auto encoded=JS_JSONStringify(c,published,JS_UNDEFINED,JS_UNDEFINED);
                JS_FreeValue(c,published);
                if (JS_IsException(encoded)&&retry_publication_exception(runtime))return;
                std::size_t length=0;
                const char* text=JS_ToCStringLen(c,&length,encoded);
                JS_FreeValue(c,encoded);
                if(!text&&retry_publication_exception(runtime))return;
                nlohmann::json parsed;
                try {parsed=nlohmann::json::parse(text,text+length);}catch(...){JS_FreeCString(c,text);throw;}
                JS_FreeCString(c,text);
                if (!parsed.is_object() || parsed.value("native_publication_failure",false)
                    || !parsed.value("error",nlohmann::json()).is_null()) {
                    runtime.lanes->poison(LaneFault::publication_failure);
                    remember_publication_failure(runtime,parsed,1);
                    throw std::runtime_error("native capture failed: code="+std::to_string(runtime.lanes->failure.load()));
                }

                if (!parsed.value("retry",false)) {
                    const auto& fence=parsed.at("native_publication");
                    if (arkdps::capture::plan_uint(fence.at("version"),1)!=1
                        || fence.at("closed_ticket")!=std::to_string(header.ticket))
                        throw std::runtime_error("published mark does not bind native closed record");
                    auto token=fence.at("token").get<std::string>();
                    if(token.empty())throw std::runtime_error("published mark has an empty token");
                    if (arkdps::capture::plan_uint(parsed.at("native_capture_scope_mode_epoch"),9007199254740991ULL)!=header.scope_mode_epoch)
                        throw std::runtime_error("published configuration epoch does not bind captured scope point");
                    const auto sequence=arkdps::capture::plan_uint(fence.at("sequence"),9007199254740991ULL);
                    const bool terminal_verified=fence.value("terminal_verified",false);
                    const bool frozen_request=runtime.sampling_cut_pending
                        &&runtime.sampling_cut_header.publication_request==header.publication_request;
                    const bool completes_request=!frozen_request&&header.publication_request&&header.publication_request==runtime.sample_request
                        &&header.ticket>=runtime.lanes->minimum_publication_ticket.load(std::memory_order_acquire)
                        &&header.scope_mode_epoch==runtime.capture_mode_epoch.load(std::memory_order_acquire);
                    auto sample_token=completes_request?token:std::string{};
                    // The receipt, its eventual completion token and the owning
                    // mode are all validated before publishing either watermark.
                    runtime.terminal_fence.clear();
                    if (terminal_verified && hook->capture_plan.terminal_destroy
                        && header.phase==Phase::leave && header.closed_after && header.active_after==0) {
                        bool complete=true;
                        for (const auto id : hook->capture_plan.terminal_guard_fields) {
                            bool found=terminal_field_witnesses(runtime.terminal_fence,bytes+segment_start,header.segment_count,
                                bytes+field_start,header.field_count,payload,header.byte_count,id);
                            if(found&&id==hook->capture_plan.terminal_guard_fields[0]) {
                                FieldState field;found=terminal_field_state(bytes+field_start,header.field_count,id,field);
                                if(found&&field.final_segment<header.segment_count) {
                                    Segment singleton;std::memcpy(&singleton,bytes+segment_start+field.final_segment*sizeof singleton,sizeof singleton);
                                    found=runtime.terminal_fence.certify_singleton(payload+singleton.offset,singleton.size);
                                }else found=false;
                            }
                            complete=complete&&found;
                        }
                        if(complete&&!runtime.terminal_fence.singleton_null) {
                            bool retained=true;
                            for(unsigned i=0;i<hook->capture_plan.terminal_retained_fields.size();++i) {
                                const auto slice=i==0?TerminalFieldSlice::controller:i==8?TerminalFieldSlice::logger:TerminalFieldSlice::all;
                                retained=terminal_field_witnesses(runtime.terminal_fence,bytes+segment_start,header.segment_count,
                                    bytes+field_start,header.field_count,payload,header.byte_count,
                                    hook->capture_plan.terminal_retained_fields[i],slice)&&retained;
                            }
                            runtime.terminal_fence.retained_complete=retained;complete=retained;
                        }
                        runtime.terminal_fence.ticket=header.ticket;runtime.terminal_fence.activity=header.activity;
                        runtime.terminal_fence.verified=complete;
                    }
                    runtime.publication_ready=true;
                    runtime.published_ticket=header.ticket;
                    runtime.published_checkpoint={};
                    runtime.published_mode_epoch=header.scope_mode_epoch;
                    runtime.published_sequence=sequence;
                    runtime.published_token.swap(token);
                    if(completes_request) {
                        runtime.completed_sample_request=header.publication_request;
                        runtime.completed_sample_token.swap(sample_token);
                    }

                    if(!frozen_request)clear_cold_publication(runtime.cold_publication_request,header.publication_request,header.ticket,
                        runtime.lanes->minimum_publication_ticket.load(std::memory_order_acquire),header.scope_mode_epoch,
                        runtime.capture_mode_epoch.load(std::memory_order_acquire),header.closed_after && header.active_after==0);
                    auto pending=header.publication_request;
                    if (!frozen_request&&pending && header.ticket>=runtime.lanes->minimum_publication_ticket.load(std::memory_order_acquire))
                        runtime.lanes->pending_publication.compare_exchange_strong(pending,0,std::memory_order_acq_rel);
                }
            };
            try {commit_publication();} catch(const std::bad_alloc&) {
                if(runtime.lanes->terminal_failure.load(std::memory_order_acquire))throw;
                // Only the closed raw record was consumed. A later publication
                // can certify the retained event prefix without replaying it.
            }
        }
    }
    release_publication_claim();
    JS_FreeValue(c,record); JS_FreeValue(c,projection);
}
void replay_record(const std::byte* bytes,std::size_t length) {
    auto& runtime=state();auto* c=runtime.context;
    runtime.replay_step=1;
    arkdps::owned_js::Lease view_lease;auto item=prepare_replay_record(bytes,length);
    auto& args=item.arguments;JSValue answer=JS_EXCEPTION;
    runtime.replay_step=2;
    if(!replay_arguments_valid(item)) {
        runtime.replay_vm_failure=arkdps::owned_js::binding().vm_failure;
        const bool resource=pending_replay_resource(c,item,false);
        release_replay_arguments(item);
        if(resource)throw_vm_replay_exception(c);
        runtime.replay_active=false;throw JavaScriptException(exception(c));
    }
    runtime.replay_step=4;
    answer=JS_Call(c,runtime.replay_dispatch,JS_UNDEFINED,args.size(),args.data());
    release_replay_arguments(item);finish_replay_record(item,answer);
    runtime.replay_step=0;
}

// Called only on the single consumer worker, after native captures are drained.
struct ScopedJsValue final {
    JSContext* context;JSValue value;
    ScopedJsValue(JSContext* c,JSValue owned):context(c),value(owned){}
    ScopedJsValue(const ScopedJsValue&)=delete;
    ScopedJsValue& operator=(const ScopedJsValue&)=delete;
    ~ScopedJsValue(){JS_FreeValue(context,value);}
};
std::string dispatch_request(Runtime& runtime, const std::string& json) {
    if (!runtime.context) throw std::runtime_error("native runtime has no JavaScript context");
    JS_UpdateStackTop(runtime.runtime);
    ScopedJsValue argument(runtime.context,JS_NewStringLen(runtime.context,json.data(),json.size()));
    if(JS_IsException(argument.value))throw std::runtime_error(exception(runtime.context));
    ScopedJsValue value(runtime.context,JS_Call(runtime.context,runtime.dispatch,JS_UNDEFINED,1,&argument.value));
    if(JS_IsException(value.value))throw std::runtime_error(exception(runtime.context));
    return string(runtime.context,value.value);
}

constexpr const char* retention_count_names[]{"event_count","context_count","event_bytes","journal_marks",
    "journal_metadata_bytes","formula_threads","formula_candidates","shield_frames","shield_targets",
    "shield_unknown_frames","shield_unknown_targets","scope_graphs","publication_graphs","mode_entries",
    "unknown_sources","engagement_unknown_sources","active_modifier_threads","active_apply_threads",
    "enemy_class_entries","source_lineage_entries","class_name_entries","class_namespace_entries",
    "class_lineage_entries","terminal_class_entries","auto_layout_entries"};
constexpr std::uint64_t diagnostic_max_integer=9007199254740991ULL;
static_assert(std::size(retention_count_names)==25,"retention counters must match their JS slots");
void capture_retention_diagnostics(Runtime& runtime,JSValueConst global) noexcept {
    auto* c=runtime.context;
    if(JS_HasException(c)||!JS_IsUndefined(runtime.retention_diagnostics))return;
    const auto atom=JS_NewAtom(c,"__arkdpsRetentionDiagnostics");
    if(atom!=JS_ATOM_NULL) {
        const auto value=own_data_property(c,global,atom);JS_FreeAtom(c,atom);
        if(JS_IsFunction(c,value))runtime.retention_diagnostics=value;else JS_FreeValue(c,value);
    }
    // Optional discovery owns only exceptions created after the entry check.
    if(JS_HasException(c))JS_FreeValue(c,JS_GetException(c));
}
// 0 absent, 1 finite own data property, -1 invalid. Accessors are never invoked.
int retention_count(JSContext* c,JSValueConst object,const char* name,std::uint64_t& result) noexcept {
    const auto atom=JS_NewAtom(c,name);if(atom==JS_ATOM_NULL)return -1;
    const auto value=own_data_property(c,object,atom);JS_FreeAtom(c,atom);
    double numeric=0;const bool absent=JS_IsUndefined(value);
    const bool valid=JS_IsNumber(value)&&JS_ToFloat64(c,&numeric,value)==0&&std::isfinite(numeric)
        &&numeric>=0&&numeric<=diagnostic_max_integer&&std::floor(numeric)==numeric;
    JS_FreeValue(c,value);
    if(JS_HasException(c))return -1;
    if(valid)result=static_cast<std::uint64_t>(numeric);
    return absent?0:valid?1:-1;
}
enum class RetentionSample { counters, startup };
void sample_retention_on_worker(Runtime& runtime,RetentionSample kind=RetentionSample::counters) noexcept {
    auto* c=runtime.context;
    if(!runtime.initialized||!runtime.runtime||!c||runtime.replay_active
            ||arkdps::owned_js::binding().active||JS_HasException(c))return;
    const auto now=std::chrono::steady_clock::now();
    // The GC watermark keeps its ten-second cadence even when the reducer
    // stays backlogged. This counter belongs only to the owning QuickJS VM.
    constexpr auto interval=std::chrono::seconds(10);
    if(now>=runtime.next_gc_sample) {
        runtime.gc_sample_bytes=JS_ArkDpsMallocSize(runtime.runtime);
        ++runtime.gc_sample_id;
        runtime.next_gc_sample=now+interval;
    }
    if(now<runtime.next_retention_sample||runtime.retention.sample_id==diagnostic_max_integer)return;
    // Keep the previous observation, with its original sample ID and
    // clock. A pending publication or replay gets the next worker turn first.
    if(runtime.sampling_cut_pending||runtime.deferred_record_size
            ||runtime.active.load(std::memory_order_acquire)!=0
            ||runtime.lanes->pending_publication.load(std::memory_order_acquire)!=0
            ||runtime.processed_ticket!=runtime.lanes->reserved.load(std::memory_order_acquire)
            ||runtime.worker.has_waiting_job())return;
    runtime.next_retention_sample=now+interval;
    Runtime::RetentionDiagnostics next;
    next.sampled=true;next.sample_id=runtime.retention.sample_id+1;next.queue_epoch=runtime.queue_epoch;
    const auto frequency=arkdps::platform::frequency(), started=ticks_now();
    if(!frequency || !started || started>diagnostic_max_integer || frequency>diagnostic_max_integer)return;
    next.sampled_at_qpc=started;next.qpc_frequency=frequency;
    // An empty queue only proves that we are caught up right now. A full
    // QuickJS heap walk can block replay for tens of milliseconds as the next
    // burst arrives. Take that baseline only before admitting any callbacks.
    if(kind==RetentionSample::startup&&!runtime.retention.sampled
            &&!runtime.lanes->enabled.load(std::memory_order_acquire)) {
        JS_ComputeMemoryUsage(runtime.runtime,&next.memory);
        next.memory_available=true;
        for(const auto number:{next.memory.malloc_size,next.memory.memory_used_size,next.memory.malloc_limit,
                next.memory.obj_count,next.memory.atom_count,next.memory.shape_count,next.memory.array_count,
                next.memory.binary_object_count,next.memory.binary_object_size})
            if(number<0||static_cast<std::uint64_t>(number)>diagnostic_max_integer)next.memory_available=false;
    } else {
        // The GC sample has an independent clock and can predate a backlog.
        // Read the allocator again so this timestamp describes this sample.
        const auto bytes=JS_ArkDpsMallocSize(runtime.runtime);
        if(bytes<=diagnostic_max_integer) {
            next.allocator_only=true;
            next.memory.malloc_size=bytes;
            next.memory.malloc_limit=arkdps::gc::memory_limit;
        }
    }
    next.configuration_count=runtime.configurations.retained_count();next.role_count=runtime.configurations.roles.size();
    next.pending_retirement=!runtime.pending_retirement.is_null();
    for(std::size_t lane=0;lane<runtime.receivers.size();++lane) {
        next.replay_depth+=runtime.replay_depth[lane];
        for(const auto& call:runtime.receivers[lane])if(!JS_IsUndefined(call.receiver))++next.receiver_count;
    }
    // The captured helper only reads counters. A diagnostic exception belongs
    // to this call; an already-pending business exception was excluded above.
    if(JS_IsFunction(c,runtime.retention_diagnostics)) {
        JS_UpdateStackTop(runtime.runtime);
        const auto value=JS_Call(c,runtime.retention_diagnostics,JS_UNDEFINED,0,nullptr);
        std::uint64_t version=0;
        bool valid=!JS_IsException(value)&&JS_IsObject(value)&&retention_count(c,value,"version",version)==1&&version==1;
        if(valid)for(unsigned i=0;i<std::size(retention_count_names);++i) {
            const auto found=retention_count(c,value,retention_count_names[i],next.js_counts[i]);
            if(found<0){valid=false;break;}
            // One bit per count; a wider mask keeps every field visible.
            if(found>0)next.js_present|=static_cast<std::uint32_t>(1u<<i);
        }
        JS_FreeValue(c,value);
        if(JS_HasException(c))JS_FreeValue(c,JS_GetException(c));
        next.js_available=valid;if(!valid)next.js_present=0;
    }
    const auto finished=ticks_now();
    if(finished>=started) {
        const auto duration=static_cast<long double>(finished-started)*1000000/frequency;
        next.duration_us=static_cast<std::uint64_t>((std::min)(duration,static_cast<long double>(diagnostic_max_integer)));
    }
    runtime.retention=next;
}
void append_retention_diagnostics(nlohmann::json& state,const Runtime& runtime) noexcept {
    try {
        const auto& value=runtime.retention;
        nlohmann::json memory{{"version",1},{"available",value.sampled&&value.memory_available}};
        if(value.sampled&&(value.memory_available||value.allocator_only)) {
            memory.update({{"sample_id",value.sample_id},{"queue_epoch",value.queue_epoch},{"sampled_at_qpc",value.sampled_at_qpc},
                {"qpc_frequency",value.qpc_frequency},{"duration_us",value.duration_us},
                {"malloc_size",value.memory.malloc_size},{"malloc_limit",value.memory.malloc_limit}});
            if(value.allocator_only)memory["allocator_only"]=true;
            else memory.update({{"memory_used_size",value.memory.memory_used_size},{"object_count",value.memory.obj_count},
                {"atom_count",value.memory.atom_count},{"shape_count",value.memory.shape_count},
                {"array_count",value.memory.array_count},{"binary_object_count",value.memory.binary_object_count},
                {"binary_object_size",value.memory.binary_object_size}});
        }
        nlohmann::json retained{{"version",1},{"js_available",value.sampled&&value.js_available}};
        if(value.sampled) {
            retained.update({{"sample_id",value.sample_id},{"queue_epoch",value.queue_epoch},
                {"configuration_count",value.configuration_count},{"role_count",value.role_count},
                {"receiver_count",value.receiver_count},{"replay_depth",value.replay_depth},
                {"pending_retirement",value.pending_retirement}});
            if(value.js_available)for(unsigned i=0;i<std::size(retention_count_names);++i)
                if(value.js_present&(1u<<i))retained[retention_count_names[i]]=value.js_counts[i];
        }
        state["vm_memory"]=std::move(memory);state["retained_state"]=std::move(retained);
    } catch(...) {} // Observability cannot change producer health or ACK state.
}

void queue_capture_hooks(Runtime& runtime, bool paused) {
    for (const auto& hook : runtime.hooks) {
        // A listener detached by the probe is never resurrected by resume.
        if (hook->detached) continue;
        if (!runtime.interceptor.queue(*hook,!paused)) throw std::runtime_error("could not queue native capture hook changes");
    }
}

bool capture_quiet(Runtime& runtime, std::uint64_t& generation) {
    using Clock = std::chrono::steady_clock;
    const auto deadline = Clock::now() + std::chrono::milliseconds(250);
    auto quiet_since = Clock::now();
    generation = runtime.activity_generation.load();
    for (;;) {
        const auto current = runtime.activity_generation.load();
        const auto active = runtime.active.load();
        const auto now = Clock::now();
        if (active || current != generation) { quiet_since = now; generation = current; }
        if (!active && now - quiet_since >= std::chrono::milliseconds(25)) return true;
        if (now >= deadline) return false;
        arkdps::platform::pause_worker(); // Native onLeave remains independent of the consumer VM.
    }
}

bool drain_captures(bool publish_pending=true) noexcept;
// ACKed event prefixes can never be served again. Retire their journal
// certificates on the worker so a finished round or match stops carrying its
// diagnostic copies into the next one. A missing or failed retirement is
// observability only: it never rejects the ACK or changes stream state.
void retire_published_prefix(Runtime& runtime) noexcept {
    if (!runtime.runtime || JS_IsUndefined(runtime.publication_retire)) return;
    auto* c=runtime.context;
    if (JS_HasException(c) || runtime.replay_active || arkdps::owned_js::binding().active) return;
    JS_UpdateStackTop(runtime.runtime);
    auto argument=JS_NewInt64(c,static_cast<std::int64_t>(runtime.acknowledged_sequence));
    const auto value=JS_Call(c,runtime.publication_retire,JS_UNDEFINED,1,&argument);
    JS_FreeValue(c,argument);
    if (JS_IsException(value)) {
        const auto error=JS_GetException(c);JS_FreeValue(c,error);
        if (JS_HasException(c)) { const auto pending=JS_GetException(c);JS_FreeValue(c,pending); }
        return;
    }
    JS_FreeValue(c,value);
}
// js_trigger_gc re-derives the next threshold from the live heap with a 1.5x
// hysteresis, which can land above the allocation limit and silently retire
// the collector for the life of the process. Every collection this worker
// performs therefore re-clamps the threshold through JS_SetGCThreshold. The
// caller has established a quiet reducer: no replay lease, no active callback.
void collect_quiet_heap(Runtime& runtime) noexcept {
    if (!runtime.runtime) return;
    JS_RunGC(runtime.runtime);
    const auto live = JS_ArkDpsMallocSize(runtime.runtime);
    JS_SetGCThreshold(runtime.runtime, arkdps::gc::threshold_for(live));
    // Consume the allocator sample that triggered this collection.
    runtime.collected_sample_id = runtime.gc_sample_id;
    runtime.last_forced_gc_ms = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count());
}
std::string capture_control(Runtime& runtime, const nlohmann::json& command) {
    using Json = nlohmann::json;
    const bool valid = command.contains("paused") && command["paused"].is_boolean()
        && command.contains("revision") && command["revision"].is_number_unsigned()
        && command["revision"].get<std::uint64_t>() > 0
        && command["revision"].get<std::uint64_t>() <= 2147483647;
    const auto revision = valid ? command["revision"].get<std::uint64_t>() : 0;
    const bool target = valid && command["paused"].get<bool>();
    Json status;
    auto snapshot = [&] {
        if (!runtime.initialized || !runtime.fatal.empty() || runtime.stopping.load())
            throw std::runtime_error(runtime.fatal.empty() ? "native runtime is not ready" : runtime.fatal);
        return Json::parse(dispatch_request(runtime, "{\"operation\":\"capture_status\"}"));
    };
    auto reply = [&](bool quiet, bool retry, const std::string& error = std::string()) {
        if (!status.is_object()) status = Json{{"capture_pause_version", 1}, {"capture_generation", 0},
            {"sequence", 0}, {"epoch", 0}, {"active", 0}, {"active_hooks", Json::array()}, {"error", nullptr}};
        status["applied_revision"] = status.value("revision", Json(0));
        status["revision"] = revision;
        status["target_paused"] = target;
        status["paused"] = runtime.capture_paused.load();
        status["native_paused"] = runtime.capture_paused.load();
        status["native_quiet"] = quiet;
        status["retry"] = retry;
        if (!quiet) status["active"] = std::max(status.value("active", 0u), runtime.active.load());
        if (!error.empty()) status["error"] = error;
        return status.dump();
    };
    try {
        if (!valid) return reply(false, false, "invalid capture control request");
        if (revision < runtime.capture_revision || (revision == runtime.capture_revision
                && target != runtime.capture_target_paused)) {
            status = snapshot();
            return reply(false, false, "stale capture control revision");
        }
        runtime.capture_revision = revision;
        runtime.capture_target_paused = target;
        if (target) {
            // Gate new captures. Existing native onLeave records remain
            // admitted and must drain before the JS lifecycle transition.
            runtime.capture_paused.store(true);
            runtime.pending_pause_revision = revision;
        }
        status = snapshot();
        if (!status.value("error", Json()).is_null()) return reply(false, false);
        if (!target && !runtime.capture_paused.load() && !runtime.capture_hooks_disabled) {
            // An already-running request must not introduce a silent pause or
            // transient state reset just to acknowledge a newer no-op revision.
            return reply(false, false);
        }
        runtime.capture_paused.store(true);
        queue_capture_hooks(runtime, true);
        if (!runtime.interceptor.apply()) throw std::runtime_error("could not disable native capture hooks");
        runtime.capture_hooks_disabled = true;
        std::uint64_t generation = 0;
        if (!capture_quiet(runtime, generation)) {
            status = snapshot();
            return reply(false, true);
        }
        {
            if (runtime.active.load() || runtime.activity_generation.load() != generation) {
                status = Json::parse(dispatch_request(runtime, "{\"operation\":\"capture_status\"}"));
                return reply(false, true);
            }
            const auto drain_deadline=std::chrono::steady_clock::now()+std::chrono::milliseconds(250);
            while (runtime.processed_ticket<runtime.lanes->reserved.load(std::memory_order_acquire)
                    && std::chrono::steady_clock::now()<drain_deadline) drain_captures();
            if (!runtime.fatal.empty()) throw std::runtime_error(runtime.fatal);
            if (runtime.processed_ticket!=runtime.lanes->reserved.load(std::memory_order_acquire)
                    || runtime.closed_ticket!=runtime.processed_ticket) return reply(false,true);
            auto transition = [&](bool paused, std::uint64_t applied_revision) {
                return Json::parse(dispatch_request(runtime, Json{{"operation", "capture_control"},
                    {"paused", paused}, {"revision", applied_revision}}.dump()));
            };
            // A superseding resume must still expose a gap if native hooks
            // stopped before a busy pause could commit its JS transition.
            if (!target && !status.value("paused", false) && runtime.pending_pause_revision) {
                status = transition(true, runtime.pending_pause_revision);
                if (status.value("retry", false) || !status.value("error", Json()).is_null()) return reply(true, status.value("retry", false));
            }
            status = transition(target, revision);
            if (status.value("retry", false) || !status.value("error", Json()).is_null()) return reply(true, status.value("retry", false));
            runtime.pending_pause_revision = 0;
            if (!target) queue_capture_hooks(runtime, false);
        }
        if (!target) {
            // MinHook applies on the consumer worker; callbacks never enter its VM.
            if (!runtime.interceptor.apply()) throw std::runtime_error("could not enable native capture hooks");
            runtime.capture_hooks_disabled = false;
            runtime.capture_paused.store(false);
        }
        return reply(true, false);
    } catch (const std::exception& error) {
        // Control errors are typed replies, not a transport disconnect. Keep the
        // owner and pause gate so an incomplete transition is never a false resume.
        return reply(false, false, error.what());
    }
}

bool pop_replay_record(const arkdps::capture::CaptureLanes::ReadyRecord& ready,std::size_t& size) {
    using namespace arkdps::capture;
    auto& runtime=state();
    runtime.drain_record_valid=false;
    // A JS batch stops here. The outer worker applies the span against its
    // current stack and sampling cutoff before selecting the following record.
    if(ready.source==CaptureLanes::Source::planned_hp_span)return false;
    Lane* found=nullptr;
    std::uint64_t ticket=0;
    if(runtime.lanes->try_pop(ready,ticket,runtime.consume_buffer.data(),runtime.consume_buffer.size(),size,found)!=CaptureQueue::PopResult::popped
            || !found || runtime.lanes->failure.load(std::memory_order_acquire))
        throw std::runtime_error("native capture failed: code="+std::to_string(runtime.lanes->failure.load(std::memory_order_acquire)));
    observe_pending_head(*found,std::nullopt,0);
    found->consumed.records.store(found->consumed.records.load(std::memory_order_relaxed)+1,std::memory_order_release);
    found->consumed.bytes.store(found->consumed.bytes.load(std::memory_order_relaxed)+size,std::memory_order_release);
    RecordHeader timing_header;
    std::memcpy(&timing_header,runtime.consume_buffer.data(),sizeof timing_header);
    if(timing_header.descriptor_version) {
        const auto prefix=sizeof timing_header+timing_header.parent_checkpoint_count*sizeof(ParentCheckpoint);
        auto tail=size>=prefix?size-prefix:0;
        if(timing_header.descriptor_version==descriptor::raw_reads) {
            if(!runtime.replay_reads)runtime.replay_reads=std::make_unique<Snapshot>();
            if(prefix>size || timing_header.hook_id>=runtime.hooks.size()
                    || !restore_reads(runtime.hooks[timing_header.hook_id]->capture_plan,
                            runtime.configurations.find(timing_header.configuration_id),timing_header,
                            runtime.consume_buffer.data()+prefix,runtime.consume_buffer.size()-prefix,tail,*runtime.replay_reads)) {
                runtime.lanes->poison(LaneFault::replay_structure);
                throw std::runtime_error("invalid ordered read record");
            }
        } else if(timing_header.descriptor_version!=descriptor::version || timing_header.planned_hp_omission
            || timing_header.hook_id>=runtime.hooks.size() || !runtime.hooks[timing_header.hook_id]->capture_plan.compact_descriptors()
            || timing_header.parent_checkpoint_count>invocation_depth || prefix>size
            || !descriptor::expand(runtime.consume_buffer.data()+prefix,runtime.consume_buffer.size()-prefix,
                tail,timing_header.segment_count,timing_header.field_count,timing_header.byte_count)) {
            runtime.lanes->poison(LaneFault::replay_structure);
            throw std::runtime_error("invalid packed capture descriptors");
        }
        size=prefix+tail;
        timing_header.descriptor_version=0;
        std::memcpy(runtime.consume_buffer.data(),&timing_header,sizeof timing_header);
    }
    runtime.replayed_snapshot_bytes+=timing_header.byte_count;
    if(timing_header.captured_qpc) {
        const auto now=ticks_now();
        found->consumed.last_age=now>=timing_header.captured_qpc ? now-timing_header.captured_qpc : 0;
        found->consumed.maximum_age=(std::max)(found->consumed.maximum_age,found->consumed.last_age);
        ++found->consumed.age_samples;
    }
    return true;
}
bool pop_replay_record(std::size_t& size) {
    auto& runtime=state();
    const auto ready=runtime.lanes->next_ready(runtime.processed_ticket+1);
    return ready && pop_replay_record(*ready,size);
}
BoundedReplayBatch& replay_batch_state(){return state().batch;}
arkdps::capture::DirectHpReason direct_record_reason(const arkdps::capture::RecordHeader& header) {
    using namespace arkdps::capture;auto& runtime=state();
    if(header.planned_hp_omission||header.hook_id>=runtime.hooks.size())return DirectHpReason::unsupported_plan;
    auto* hook=runtime.hooks[header.hook_id].get();
    return direct_hp_reason(hook->capture_plan,header,
        JS_IsFunction(runtime.context,hook->direct_entry)&&JS_IsFunction(runtime.context,hook->direct_leave));
}
bool direct_record(const arkdps::capture::RecordHeader& header){return direct_record_reason(header)==arkdps::capture::DirectHpReason::eligible;}

JSValue js_batch_advance(JSContext* c,JSValueConst,int count,JSValueConst* args) {
    return guarded(c,[&]{
      try {
        auto& batch=replay_batch_state();auto& runtime=state();
        const auto reject=[&]{if(runtime.lanes)runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);throw std::runtime_error("invalid bounded replay controller");};
        if(count!=2||!batch.active||!JS_IsObject(args[0])||JS_VALUE_GET_PTR(args[0])!=JS_VALUE_GET_PTR(batch.controller))reject();
        if(batch.pending){
            if(JS_IsArray(c,args[1])!=1)reject();
            auto previous=std::move(batch.pending);release_replay_arguments(*previous);
            try{finish_replay_record(*previous,JS_DupValue(c,args[1]),true);}
            catch(...){batch.native_failure=std::current_exception();arkdps::owned_js::end();throw;}
            arkdps::owned_js::end();++batch.finalized;++runtime.batch_finalized;
        }else if(!JS_IsUndefined(args[1])||batch.issued)reject();
        if(runtime.processed_ticket>=sampling_replay_limit(runtime))return JS_NULL;
        if(batch.issued>=batch.limit||(batch.issued&&std::chrono::steady_clock::now()>=batch.deadline))return JS_NULL;
        std::size_t size=batch.first_size;batch.first_size=0;
        if(!size&&!pop_replay_record(size))return JS_NULL;
        arkdps::capture::RecordHeader header;
        if(size<sizeof header)throw std::runtime_error("short bounded replay record");
        std::memcpy(&header,runtime.consume_buffer.data(),sizeof header);
        if(!direct_record(header)){runtime.deferred_record_size=size;++runtime.batch_barriers;return JS_NULL;}
        runtime.replay_step=1;
        batch.pending=std::make_unique<PreparedReplay>(prepare_replay_record(runtime.consume_buffer.data(),size,batch.header));
        runtime.replay_step=2;
        if(!replay_arguments_valid(*batch.pending)){
            runtime.replay_vm_failure=arkdps::owned_js::binding().vm_failure;
            if(pending_replay_resource(c,*batch.pending,false))throw_vm_replay_exception(c);
            runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
            throw std::runtime_error("invalid prepared bounded replay item without a VM exception");
        }
        ++batch.issued;++runtime.batch_issued;runtime.maximum_batch_edges=(std::max)(runtime.maximum_batch_edges,batch.issued);
        auto packet=JS_NewArray(c);
        if(JS_IsException(packet)) {
            if(pending_replay_resource(c,*batch.pending,true))throw_vm_replay_exception(c);
            throw JavaScriptException(exception(c));
        }
        for(unsigned i=0;i<batch.pending->arguments.size();++i)
            if(JS_DefinePropertyValueUint32(c,packet,i,JS_DupValue(c,batch.pending->arguments[i]),JS_PROP_C_W_E)<0){
                JS_FreeValue(c,packet);
                if(pending_replay_resource(c,*batch.pending,true))throw_vm_replay_exception(c);
                throw JavaScriptException(exception(c));
            }
        runtime.replay_step=4;
        return packet;
      } catch(const ReplayException&) {
        replay_batch_state().native_failure=std::current_exception();throw;
      } catch(const std::bad_alloc&) {
        if(state().replay_failure_proven)replay_batch_state().native_failure=std::current_exception();
        throw;
      }
    });
}
// A version gate for bootstrap/source compatibility, never a substitute for
// the native-held controller and finish validation below.
JSValue controlled_advance_function(JSContext* c) {
    auto fn=JS_NewCFunction(c,js_batch_advance,"__nativeBoundedReplayAdvance",2);
    if(JS_IsException(fn))return fn;
    if(JS_DefinePropertyValueStr(c,fn,"arkdpsControlledFinish",JS_NewInt32(c,1),0)<0){JS_FreeValue(c,fn);return JS_EXCEPTION;}
    return fn;
}
void install_controlled_advance(JSContext* c,JSValueConst global) {
    auto fn=controlled_advance_function(c);
    if(JS_IsException(fn))throw std::runtime_error(exception(c));
    if(JS_SetPropertyStr(c,global,"__nativeBoundedReplayAdvance",fn)<0)throw std::runtime_error(exception(c));
}
unsigned replay_bounded_batch(std::size_t first_size,std::chrono::steady_clock::time_point deadline,unsigned remaining) {
    auto& runtime=state();auto* c=runtime.context;auto& batch=replay_batch_state();
    if(batch.active)throw std::runtime_error("nested bounded replay batch");
    decode_replay_record_header(runtime.consume_buffer.data(),first_size,runtime.processed_ticket+1);
    ++runtime.batch_calls;batch.active=true;batch.issued=0;batch.finalized=0;batch.limit=(std::min)(32u,remaining);batch.first_size=first_size;batch.deadline=deadline;batch.native_failure=nullptr;
    runtime.replay_step=1;
    batch.controller=JS_NewObject(c);
    const bool allocation_failed=JS_IsException(batch.controller)||JS_PreventExtensions(c,batch.controller)<0;
    std::array<std::uint8_t,176> zero{};batch.header=allocation_failed?JS_UNDEFINED:JS_NewArrayBufferCopy(c,zero.data(),zero.size());
    std::array<JSValue,4> args{{runtime.batch_advance,batch.controller,batch.header,runtime.replay_dispatch}};
    const bool prepare_failed=allocation_failed||JS_IsException(batch.header);
    auto result=prepare_failed?JS_EXCEPTION:JS_Call(c,runtime.replay_batch,JS_UNDEFINED,args.size(),args.data());
    batch.active=false;
    const bool incomplete=batch.pending||batch.first_size||!batch.issued||batch.issued!=batch.finalized;
    std::uint32_t returned=0;bool valid_count=false;
    if(!JS_IsException(result)&&JS_IsNumber(result)){
        double numeric=0;if(JS_ToFloat64(c,&numeric,result)==0&&std::isfinite(numeric)&&numeric>=1&&numeric<=32&&std::floor(numeric)==numeric){returned=static_cast<std::uint32_t>(numeric);valid_count=returned==batch.issued&&returned==batch.finalized;}
    }
    if(!JS_IsException(result)&&(incomplete||!valid_count))runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
    if(batch.pending){
        auto pending=std::move(batch.pending);release_replay_arguments(*pending);
        // A certified callback can exhaust the VM while making its JS reply.
        // Finish the already-owned failed edge before retiring its native lease.
        if(JS_IsException(result)&&runtime.certified_replay_failure&&runtime.certified_replay_ticket==pending->header.ticket) {
            try { finish_replay_record(*pending,JS_EXCEPTION,true); }
            catch (...) { batch.native_failure=std::current_exception(); }
        } else if(JS_IsException(result)&&!batch.native_failure&&pending_replay_resource(c,*pending,true)) {
            try {throw_vm_replay_exception(c);}catch(...){batch.native_failure=std::current_exception();}
        } else if(JS_IsException(result)&&!batch.native_failure) {
            runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
        }
        arkdps::owned_js::end();runtime.replay_active=false;
    }
    arkdps::owned_js::end();
    JS_FreeValue(c,batch.controller);JS_FreeValue(c,batch.header);batch.controller=JS_UNDEFINED;batch.header=JS_UNDEFINED;
    const auto native_failure=std::move(batch.native_failure);
    if(JS_IsException(result)){
        // Advance crosses a JS call only for dispatch. Preserve the original
        // native proof failure instead of wrapping its bounded audit as an
        // InternalError string that the transport cannot classify.
        if(native_failure){
            JS_FreeValue(c,JS_GetException(c));
            std::rethrow_exception(native_failure);
        }
        if((prepare_failed||batch.first_size==first_size)&&!batch.issued
                &&!runtime.replay_active&&!arkdps::owned_js::binding().active)
            throw_vm_replay_exception(c);
        runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
        throw JavaScriptException(exception(c));
    }
    JS_FreeValue(c,result);
    if(incomplete||!valid_count)throw std::runtime_error("incomplete bounded replay result");
    runtime.replay_step=0;
    return batch.issued;
}
bool consume_planned_hp_boundary(const std::byte* bytes,std::size_t size) {
    using namespace arkdps::capture;auto& r=state();
    const auto h=decode_replay_record_header(bytes,size,r.processed_ticket+1);
    r.drain_ticket=h.ticket;r.drain_hook=h.hook_id;
    r.drain_edge=static_cast<unsigned>(h.phase);r.drain_record_valid=true;
    if(!h.planned_hp_omission)return false;
    auto* hook=r.hooks[h.hook_id].get();const auto& plan=hook->capture_plan;
    if(!plan.snapshot_hp||!plan.hp_profile||plan.hp_dirty||h.depth!=1||h.parent||h.parent_checkpoint_count)
        throw std::runtime_error("invalid planned HP omission contract");
    auto& depth=r.replay_depth[h.lane];auto& call=r.receivers[h.lane][h.depth-1];
    if(h.phase==Phase::entry) {
        if(h.active!=1||depth||call.id||h.invocation!=h.ticket)
            throw std::runtime_error("invalid planned HP opening boundary");
    } else if(depth!=1||call.id!=h.invocation||call.hook!=hook||!call.planned_hp_omission)
        throw std::runtime_error("invalid planned HP closing boundary");
    // A host publication still executes the existing source/journal path from
    // its fresh captured tree. Never manufacture a mark or advance ACK here.
    if(h.publication_request||h.projection_candidate||h.publication_captured||h.cold_revision)return false;
    if(h.field_count||h.segment_count||h.byte_count||h.error!=Error::ok||h.scope_revision||h.publication_revision)
        throw std::runtime_error("planned HP boundary contains unexplained facts");
    if(h.phase==Phase::entry){call.id=h.invocation;call.hook=hook;call.planned_hp_omission=true;++depth;}
    else {JS_FreeValue(r.context,call.receiver);call={};--depth;}
    ++r.planned_hp_edges;r.processed_ticket=h.ticket;
    if(h.closed_after)r.closed_ticket=h.ticket;
    return true;
}
// Every compressed leave is the verified close of the ticket immediately
// before it. A split may start or end with half a pair. Preserve that frame
// for ordinary nested records, publication, or the next drain invocation.
void consume_planned_hp_span(const arkdps::capture::CaptureLanes::ReadyRecord& ready,std::uint64_t limit) {
    using namespace arkdps::capture;
    auto& r=state();
    const auto span=r.lanes->take_planned_hp_span(ready,limit);
    if(r.lanes->failure.load(std::memory_order_acquire))
        throw std::runtime_error("native capture failed during planned HP span");
    const auto refuse=[&](const char* message) {
        r.lanes->poison(LaneFault::replay_structure);
        throw std::runtime_error(message);
    };
    if(!span || span->first_ticket!=r.processed_ticket+1 || span->last_ticket<span->first_ticket
            || span->last_ticket>limit || span->lane>=lane_count || span->hook_id>=r.hooks.size())
        refuse("invalid planned HP span");
    auto* hook=r.hooks[span->hook_id].get();
    const auto& plan=hook->capture_plan;
    if(!plan.snapshot_hp || !plan.hp_profile || plan.hp_dirty)
        refuse("invalid planned HP span contract");
    auto& depth=r.replay_depth[span->lane];
    auto& call=r.receivers[span->lane][0];
    r.drain_ticket=span->first_ticket;r.drain_hook=span->hook_id;
    r.drain_edge=static_cast<unsigned>(span->first_is_entry?Phase::entry:Phase::leave);r.drain_record_valid=true;
    if(span->first_is_entry) {
        if(depth || call.id)refuse("invalid planned HP span opening");
    } else if(depth!=1 || !call.id || call.id!=span->first_ticket-1 || call.hook!=hook || !call.planned_hp_omission) {
        refuse("invalid planned HP span closing");
    }
    const auto count=span->last_ticket-span->first_ticket+1;
    const bool ends_open=(count%2==1)==span->first_is_entry;
    // A planned root which took the full JS path on entry may own a receiver.
    if(!span->first_is_entry)JS_FreeValue(r.context,call.receiver);
    call={};
    if(ends_open) {
        call.id=span->last_ticket;call.hook=hook;call.planned_hp_omission=true;
    }
    depth=ends_open?1:0;
    if(!ends_open || count>1)r.closed_ticket=span->last_ticket-(ends_open?1:0);
    r.planned_hp_edges+=count;
    r.processed_ticket=span->last_ticket;
}
// A nested Buff with *adjacent* entry and exit tickets cannot have had an
// observed child. The worker can prove this only after capture. Never make
// the producer predict it, hold an entry back or discard a closing witness.
bool plain_buff_edge(const arkdps::capture::RecordHeader& h) noexcept {
    using namespace arkdps::capture;
    return h.error==Error::ok && !h.capture_concurrent && h.thread_id && h.thread_birth
        && h.depth>=2 && h.depth<=invocation_depth && h.active==h.depth && !h.closed_after
        && h.parent && !h.parent_checkpoint_count && !h.checkpoint && h.arg_mask==3
        && h.args[0] && h.args[1] && h.mode_epoch==h.scope_mode_epoch
        && !h.configuration_id && !h.scope_revision && !h.publication_revision && h.scope_unavailable
        && !h.cold_revision && !h.publication_request && !h.publication_captured
        && !h.projection_candidate && !h.zero_finish_cold && !h.planned_hp_omission && !h.support_local_scope;
}
bool plain_buff_close(const arkdps::capture::RecordHeader& a,const arkdps::capture::RecordHeader& b) noexcept {
    using namespace arkdps::capture;
    return b.phase==Phase::leave && plain_buff_edge(b) && b.field_count==2
        && b.ticket==a.ticket+1 && b.invocation==a.invocation && b.parent==a.parent
        && b.lane==a.lane && b.depth==a.depth && b.hook_id==a.hook_id
        && b.thread_id==a.thread_id && b.thread_birth==a.thread_birth && b.mode_epoch==a.mode_epoch
        && b.args==a.args && b.return_address==a.return_address && b.active_after==b.depth-1
        && b.activity_begin==a.activity && b.activity_begin!=UINT64_MAX && b.activity==b.activity_begin+1;
}
bool replay_buff_leaf(Hook& hook,const std::byte* first,const arkdps::capture::RecordHeader& a,
                      const std::byte* last,const arkdps::capture::RecordHeader& b) {
    using namespace arkdps::capture;
    namespace owned=arkdps::owned_js;
    auto& r=state();auto* c=r.context;
    const auto& plan=hook.capture_plan;
    auto clock=plan.globals[0];
    if(!(plan.globals_valid&1) || !clock || r.replay_active || owned::binding().active
            || a.mode_epoch!=r.capture_mode_epoch.load(std::memory_order_acquire))return false;
    clear_replay_failure(r);
    r.drain_ticket=a.ticket;r.drain_hook=a.hook_id;r.drain_edge=static_cast<unsigned>(a.phase);
    r.drain_record_valid=true;
    const auto bind=[&](const std::byte* bytes,const RecordHeader& h) {
        const auto* segments=bytes+sizeof h;
        const auto* fields=segments+h.segment_count*sizeof(Segment);
        const auto* payload=fields+h.field_count*sizeof(FieldState);
        if(owned::begin(segments,h.segment_count,fields,h.field_count,payload,h.byte_count,
                        r.configurations.roles,h.ticket,h.error,false)!=Error::ok){
            r.drain_ticket=h.ticket;r.drain_edge=static_cast<unsigned>(h.phase);
            r.lanes->poison(LaneFault::replay_structure);
            throw std::runtime_error("invalid Buff leaf snapshot");
        }
    };
    std::uint8_t opening[24],closing[24];
    {
        owned::Lease lease;
        bind(last,b);
        if(!owned::matching_clocks(clock,0,closing))return false;
    }
    owned::Lease lease;
    bind(first,a);
    if(!owned::matching_clocks(clock,0,opening)
            || std::memcmp(opening,closing,sizeof opening))return false;
    owned::bind_hp_observation(&plan,a.phase,a.args[0],0,a.mode_epoch,a.args[1]);
    owned::bind_graphs(r.configurations.find(0),0,0,a.mode_epoch,0);
    // Keep the live access fence in force even for a conversion
    // failure or a rejected optimization. Only exact VM faults may recover.
    r.replay_header=a;r.replay_active=true;
    struct ReplayScope { Runtime& r; ~ReplayScope(){r.replay_active=false;} } active{r};
    const auto fields=sizeof a+a.segment_count*sizeof(Segment);
    const PreparedReplay item{first,a,&hook,sizeof a,fields,first+fields+a.field_count*sizeof(FieldState),
                              {},false,owned::binding().lease_nonce};
    const auto failed=[&] {
        r.replay_vm_failure=owned::binding().vm_failure;
        if(pending_replay_resource(c,item,false))throw_vm_replay_exception(c);
        r.lanes->poison(LaneFault::replay_structure);
        throw JavaScriptException(exception(c));
    };
    const auto require_clean=[&] {
        if(!exact_replay_resource_boundary(item,false)||!replay_integrity_clean(r)||owned::binding().vm_failure
                ||owned::binding().error!=Error::ok||r.certified_replay_failure){
            r.lanes->poison(LaneFault::replay_structure);
            throw std::runtime_error("invalid Buff leaf replay");
        }
        if(r.lanes->failure.load(std::memory_order_acquire))
            throw std::runtime_error("native capture failed during Buff leaf replay");
    };
    // Pass only copies. No live read or JS receiver survives this call.
    JSValue args[]={JS_NewBigUint64(c,a.args[0]),JS_NewBigUint64(c,a.args[1]),JS_NewUint32(c,a.thread_id),
        JS_NewFloat64(c,static_cast<double>(a.mode_epoch)),JS_NewBigUint64(c,clock),
        JS_NewArrayBufferCopy(c,opening,sizeof opening),JS_UNDEFINED};
    const auto release=[&]{for(auto value:args)JS_FreeValue(c,value);};
    for(auto value:args)if(JS_IsException(value)){release();failed();}
    args[6]=owned::buff_identity(c,JS_UNDEFINED,2,args);
    if(JS_IsException(args[6])){release();failed();}
    if(JS_IsNull(args[6]) || r.lanes->failure.load(std::memory_order_acquire)){release();require_clean();return false;}
    const auto result=JS_Call(c,hook.buff_leaf,JS_UNDEFINED,7,args);
    release();
    if(JS_IsException(result))failed();
    const bool valid=JS_IsBool(result),accepted=valid&&JS_ToBool(c,result);
    JS_FreeValue(c,result);
    if(!valid){
        r.lanes->poison(LaneFault::replay_structure);
        throw std::runtime_error("invalid Buff leaf result");
    }
    require_clean();
    return accepted;
}
// One bounded lookahead, using the same deferred slot as the HP batch.
// If the pair is ineligible, replay the opening from the local copy and
// let the normal loop dispatch the next record, including a nested child.
bool try_buff_leaf(const arkdps::capture::RecordHeader& a,std::size_t size,std::uint64_t limit,
                   unsigned& budget) {
    using namespace arkdps::capture;
    auto& r=state();
    constexpr std::size_t capacity=4096;
    if(a.phase!=Phase::entry || a.field_count!=21 || a.hook_id>=r.hooks.size()
        || !r.hooks[a.hook_id]->capture_plan.buff_identity_demand || !plain_buff_edge(a)
        || JS_IsUndefined(r.hooks[a.hook_id]->buff_leaf)
        || a.ticket>=limit || a.invocation!=a.ticket || a.activity!=a.activity_begin || a.active_after
        || size>capacity || budget>=511 || r.deferred_record_size)return false;
    decode_replay_record_header(r.consume_buffer.data(),size,r.processed_ticket+1);
    if(a.depth!=r.replay_depth[a.lane]+1 || r.receivers[a.lane][a.depth-1].id
        || r.receivers[a.lane][a.depth-2].id!=a.parent)return false;
    const auto ready=r.lanes->next_ready(a.ticket+1);
    if(!ready || ready->source==CaptureLanes::Source::planned_hp_span)return false;
    if(ready->source==CaptureLanes::Source::private_lane && ready->index!=a.lane)return false;
    std::array<std::byte,capacity> first;
    std::memcpy(first.data(),r.consume_buffer.data(),size);
    std::size_t next=0;
    if(!pop_replay_record(*ready,next))return false;
    const auto b=decode_replay_record_header(r.consume_buffer.data(),next,a.ticket+1);
    r.drain_stage=6;
    if(plain_buff_close(a,b) && replay_buff_leaf(*r.hooks[a.hook_id],first.data(),a,r.consume_buffer.data(),b)){
        r.processed_ticket=b.ticket;++r.buff_leaf_pairs;++budget;
    }else{
        r.deferred_record_size=next;
        ++r.single_replayed;++r.replay_fallbacks[static_cast<unsigned>(direct_record_reason(a))];
        replay_record(first.data(),size);
    }
    return true;
}
bool drain_captures_with_batch(bool allow_batch) noexcept {
    using namespace arkdps::capture;
    auto& runtime=state();
    if (!runtime.initialized || !runtime.fatal.empty()) return false;
    if (queue_recovery_pending(runtime)) {
        runtime.lanes->enabled.store(false,std::memory_order_seq_cst);
        return false;
    }
    runtime.drain_stage=1;runtime.drain_record_valid=false;
    try {
        if (runtime.lanes->failure.load(std::memory_order_acquire))
            throw std::runtime_error("native capture failed: code="+std::to_string(runtime.lanes->failure.load()));
        // Prepare/prefault and retire empty spill storage only on the worker.
        // Producers can borrow only already-prepared banks and never wait here.
        runtime.drain_stage=2;runtime.lanes->maintain_spill();
        // Bounded poll work keeps host jobs responsive under sustained producers.
        const bool measure=timing_state.enabled.load(std::memory_order_relaxed);
        auto step_start=std::chrono::steady_clock::now();
        const auto poll_deadline=step_start+std::chrono::milliseconds(2);
        for (unsigned budget=0;budget<512;++budget) {
            const auto limit=sampling_replay_limit(runtime);
            if(runtime.processed_ticket>=limit)break;
            runtime.drain_stage=3;runtime.drain_record_valid=false;runtime.replay_step=0;
            const auto previous=runtime.processed_ticket,paired=runtime.buff_leaf_pairs,empty=runtime.planned_hp_edges;
            auto group=ReplayWork::empty_hp;
            std::size_t size=runtime.deferred_record_size;
            if(size)runtime.deferred_record_size=0;
            else {
                const auto ready=runtime.lanes->next_ready(runtime.processed_ticket+1);
                if(!ready)break;
                if(ready->source==CaptureLanes::Source::planned_hp_span) {
                    runtime.drain_stage=4;
                    consume_planned_hp_span(*ready,limit);
                } else if(!pop_replay_record(*ready,size))break;
            }
            if(size) {
                JS_UpdateStackTop(runtime.runtime);
                RecordHeader selected;std::memcpy(&selected,runtime.consume_buffer.data(),sizeof selected);
                if(selected.planned_hp_omission&&(runtime.drain_stage=4,consume_planned_hp_boundary(runtime.consume_buffer.data(),size))){}
                else if(allow_batch&&direct_record(selected)){runtime.drain_stage=5;budget+=replay_bounded_batch(size,poll_deadline,512-budget)-1;}
                else if(allow_batch && try_buff_leaf(selected,size,limit,budget)){}
                else {runtime.drain_stage=6;++runtime.single_replayed;++runtime.replay_fallbacks[static_cast<unsigned>(direct_record_reason(selected))];replay_record(runtime.consume_buffer.data(),size);}
                // Direct HP batches cannot include a Buff. Count successful
                // openings on the worker, including non-leaf and fallback cases.
                if(selected.phase==Phase::entry && runtime.hooks[selected.hook_id]->capture_plan.buff_identity_demand)
                    ++runtime.buff_identity_entries;
                if(measure) {
                    const auto& hook=*runtime.hooks[selected.hook_id];
                    const auto& plan=hook.capture_plan;
                    group=runtime.planned_hp_edges!=empty?ReplayWork::empty_hp:
                        runtime.buff_leaf_pairs!=paired?ReplayWork::paired_buff:
                        plan.buff_damage?ReplayWork::other_buff:plan.hp_profile?ReplayWork::hp:
                        plan.apply_modifier?ReplayWork::apply:hook.timing_name=="Unit.OnTakeDamage"?ReplayWork::unit:ReplayWork::other;
                }
            }
            runtime.drain_stage=7;
            if (runtime.lanes->failure.load(std::memory_order_acquire))
                throw std::runtime_error("native capture failed during replay");
            const auto now=std::chrono::steady_clock::now();
            if(measure)runtime.replay_work.record(group,runtime.processed_ticket-previous,now-step_start);
            if(now>=poll_deadline)break;
            step_start=now;
        }
        runtime.drain_stage=8;runtime.drain_record_valid=false;
        for (unsigned index=0;index<lane_count;++index)
            runtime.lanes->reclaim_terminated(index,runtime.replay_depth[index]==0);
        runtime.drain_stage=9;
        if (runtime.deferred_record_size || runtime.lanes->next_ready(runtime.processed_ticket+1)) return true;
        std::atomic_thread_fence(std::memory_order_seq_cst);
        if (!runtime.replay_active && !runtime.sampling_cut_pending && runtime.active.load(std::memory_order_acquire)==0
            && runtime.processed_ticket==runtime.lanes->reserved.load(std::memory_order_acquire)) {
            runtime.drain_stage=10;
            if(runtime.pending_retirement.is_null())
                runtime.pending_retirement=runtime.configurations.collect_quiescent(runtime.capture_mode_epoch.load(std::memory_order_acquire));
            if(!runtime.pending_retirement.is_null()) {
                if(!JS_IsFunction(runtime.context,runtime.graph_retire))throw std::runtime_error("capture graph retirement unavailable");
                const auto text=runtime.pending_retirement.dump();
                auto argument=JS_ParseJSON(runtime.context,text.data(),text.size(),"capture-retirement.json");
                if(JS_IsException(argument)&&retry_publication_exception(runtime,nullptr))return false;
                runtime.replay_active=true;
                auto result=JS_Call(runtime.context,runtime.graph_retire,JS_UNDEFINED,1,&argument);
                runtime.replay_active=false;JS_FreeValue(runtime.context,argument);
                if(JS_IsException(result)&&retry_publication_exception(runtime,nullptr))return false;
                JS_FreeValue(runtime.context,result);
                if(runtime.lanes->failure.load(std::memory_order_acquire)) {
                    if(queue_recovery_pending(runtime))return false;
                    throw std::runtime_error("capture graph retirement violated its owned boundary");
                }
                runtime.pending_retirement=nullptr;
            }
        }
        return false;
    } catch (const ReplayException& error) {
        remember_runtime_failure(runtime,&error);
        runtime.replay_active=false;
        runtime.publication_ready=false;runtime.published_ticket=0;
        // No watermark commits this raw record. Close ingress and require an
        // authenticated epoch handoff before any later record can be replayed.
        const auto existing=runtime.lanes->failure.load(std::memory_order_acquire);
        if((existing==0||recoverable_queue_fault(existing))
                &&replay_integrity_clean(runtime)
                &&!JS_IsUndefined(runtime.queue_reset)) {
            runtime.lanes->poison(LaneFault::replay_exception);
            runtime.lanes->enabled.store(false,std::memory_order_seq_cst);
        } else {
            runtime.lanes->poison(LaneFault::replay_structure);
            runtime.lanes->enabled.store(false,std::memory_order_release);
            fail(error.what());
        }
    } catch (const std::bad_alloc& error) {
        runtime.replay_active=false;
        if(runtime.drain_stage==10&&runtime.lanes->terminal_failure.load(std::memory_order_acquire)==0)return false;
        remember_runtime_failure(runtime,&error);
        if(runtime.replay_failure_proven&&replay_integrity_clean(runtime)
                &&!JS_IsUndefined(runtime.queue_reset)) {
            runtime.publication_ready=false;runtime.published_ticket=0;
            runtime.lanes->poison(LaneFault::replay_exception);
            runtime.lanes->enabled.store(false,std::memory_order_seq_cst);return false;
        }
        runtime.lanes->poison(LaneFault::replay_structure);
        runtime.lanes->enabled.store(false,std::memory_order_release);fail(error.what());
    } catch (const std::exception& error) {
        if (queue_recovery_pending(runtime)) {
            runtime.lanes->enabled.store(false,std::memory_order_seq_cst);
            return false;
        }
        remember_runtime_failure(runtime,&error);
        runtime.publication_ready=false; runtime.published_ticket=0;
        runtime.lanes->poison(LaneFault::replay_structure);
        runtime.lanes->enabled.store(false,std::memory_order_release);
        fail(error.what());
    } catch (...) {
        remember_runtime_failure(runtime,nullptr);
        runtime.publication_ready=false; runtime.published_ticket=0;
        runtime.lanes->poison(LaneFault::replay_structure);
        runtime.lanes->enabled.store(false,std::memory_order_release);
        fail("native capture replay failed");
    }
    return false;
}
bool drain_captures(bool publish_pending) noexcept {
    auto& runtime=state();const bool more=drain_captures_with_batch(true);
    if(queue_recovery_pending(runtime))return false;
    // The collector only runs from js_trigger_gc on an object allocation, so a
    // saturated live heap would otherwise keep allocating until the hard limit
    // refuses and the probe dies. Collect here, on the worker, while the
    // reducer is provably quiet and no callback can own a heap value. The
    // allocator sample is independent of the more expensive diagnostic survey.
    const auto now_ms=static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count());
    if(runtime.gc_sample_id && arkdps::gc::collect_edge(runtime.gc_sample_id,runtime.collected_sample_id,
                now_ms,runtime.last_forced_gc_ms,runtime.gc_sample_bytes)
            &&!runtime.replay_active&&!arkdps::owned_js::binding().active
            &&runtime.active.load(std::memory_order_acquire)==0&&!JS_HasException(runtime.context))
        collect_quiet_heap(runtime);
    if(publish_pending&&runtime.fatal.empty())try{arkdps::publish_pending_sampling_checkpoint(runtime);}
    catch(const std::exception& error){
        if(queue_recovery_pending(runtime))return false;
        runtime.lanes->poison(arkdps::capture::LaneFault::publication_failure);fail(error.what());
    }catch(...){
        runtime.lanes->poison(arkdps::capture::LaneFault::publication_failure);fail("sampling checkpoint failed");
    }
    return more;
}

}

// A single-receiver HP root cannot supply a Buff or Apply ancestor and has
// no saved entry roots. Preserve its receiver at entry; on any fallback
// reconstruct the original context from that receiver and the pinned plan.
static bool compact_hp_receiver(const arkdps::capture::CompiledPlan& plan) noexcept {
    return !plan.entry_root_count && !plan.buff_damage && !plan.apply_modifier
        && plan.plan->arg_count==1 && plan.plan->arg_mask==1;
}
static void expand_hp_receiver(arkdps::capture::InvocationState& call,
                               const arkdps::capture::CompiledPlan& plan) noexcept {
    auto& context=call.context;
    const auto receiver=context.args[0];
    context={};context.invocation_id=call.id;context.parent_invocation_id=call.parent;
    context.globals=plan.globals;context.globals_valid=plan.globals_valid;
    context.args[0]=context.entry_refs[0]=receiver;context.args_valid=context.entry_valid=1;
}

// Callback paths never enter QuickJS or touch the host mailbox.
struct CaptureEntry {
#ifdef __ANDROID__
    const std::uint64_t* x;
    std::uint64_t stack;
#else
    std::uint64_t rcx,rdx,r8,r9,stack;
#endif
    // Gum owns its return slot. Use the caller address from the invocation
    // context; the MinHook adapter reads the unmodified slot on demand.
    std::uint64_t caller;
};
static std::uint64_t capture_entry(Hook* hook,const CaptureEntry& frame) noexcept {
    using namespace arkdps::capture;
    auto& runtime=state();
    const bool support=hook->capture_plan.support_observer;
    const auto pinned_mode=pin_mode_entry(runtime.active,runtime.activity_generation,runtime.capture_mode_epoch,!support);
    const auto scope_mode=runtime.capture_mode_epoch.load(std::memory_order_acquire);
    // Mode 3 retains active/unload/CET protection without capture activity.
    // Off-domain helpers were not hooked before this diagnostic observer;
    // they must not introduce an unrelated terminal-fence invalidation source.
    std::uint64_t mode=support?3:2;
    auto& lanes=*runtime.lanes;
    if (runtime.capture_paused.load(std::memory_order_acquire) || lanes.failure.load(std::memory_order_relaxed)) return mode;
    CaptureLanes::EntryPin admitted(lanes);
    if (!admitted) return mode;
    CallbackTimer callback_timer(false);
    auto* lane=lanes.current(true);
    if (!lane) return mode;
    if(!observer_ancestor_matches(hook->capture_plan,lane->depth,[&](unsigned index) noexcept {
        return reinterpret_cast<std::uintptr_t>(static_cast<Hook*>(lane->calls[index].hook)->address);
    })) {
        lane->suppressed_depth.fetch_add(1,std::memory_order_relaxed);
        for(unsigned i=0;i<lane_count;++i)if(lanes.lanes[i].get()==lane)mode=4+i;
        return mode;
    }
    if(support) {
        runtime.activity_generation.fetch_add(1,std::memory_order_acq_rel);
        mode=2;
    }
    callback_timer.bind(*lane,hook->timing_id);
    // Only the admitted owner changes this stack. EntryPin prevents reset
    // until the release store is visible. Nested calls start after entry.
    const unsigned depth=lane->depth.load(std::memory_order_relaxed);
    if (depth>=invocation_depth) { lanes.poison(LaneFault::depth_full); return mode; }
    auto& call=lane->calls[depth];
    call.hook=hook; call.mode_epoch=pinned_mode;
    call.apply_modifier=hook->capture_plan.apply_modifier; call.buff_damage=hook->capture_plan.buff_damage;
    call.configuration=hook->capture_plan.diagnostic_observer ? nullptr : runtime.configurations.pin(pinned_mode);
    const auto& plan=hook->capture_plan;
    // A planned HP opening never dispatches a JS receiver, even if a later
    // leave claims a publication. Keep the ABI read for every other opening.
    EntryWords words(frame.stack);
    const auto read_return=[&]() noexcept {
        if (frame.caller) { call.return_address=frame.caller; return true; }
#ifndef __ANDROID__
        callback_timer.stack_read();
        if(words.read(0,call.return_address))return true;
#endif
        lanes.poison(LaneFault::entry_unavailable);return false;
    };
    const bool root_hp=snapshot_hp_root(plan,depth+1) && !plan.entry_root_count;
    if(!root_hp && !read_return())return mode;
    const auto activity_begin=runtime.activity_generation.load(std::memory_order_acquire);
    call.id=lanes.reserved.fetch_add(1,std::memory_order_acq_rel)+1;
    call.parent=depth ? lane->calls[depth-1].id : 0;
    auto& context=call.context;
    const bool receiver_only=root_hp && compact_hp_receiver(plan);
    // No other context slot is valid until expansion.
#ifdef __ANDROID__
    if(receiver_only)context.args[0]=frame.x[0];
#else
    if(receiver_only)context.args[0]=frame.rcx;
#endif
    else {
        context={}; context.invocation_id=call.id; context.parent_invocation_id=call.parent;
        context.globals=hook->capture_plan.globals; context.globals_valid=hook->capture_plan.globals_valid;
#ifndef __ANDROID__
        const std::array<std::uint64_t,4> gp{{frame.rcx,frame.rdx,frame.r8,frame.r9}};
#endif
        for (unsigned index=0;index<hook->capture_plan.plan->arg_count;++index) {
            if (!(hook->capture_plan.plan->arg_mask&(1u<<index))) continue;
#ifdef __ANDROID__
            const auto ordinal=index-static_cast<unsigned>(plan.indirect_result && index!=0);
            if (!index && plan.indirect_result) context.args[index]=frame.x[8];
            else if (ordinal<8) context.args[index]=frame.x[ordinal];
            else {
                callback_timer.stack_read();
                if (!words.read((ordinal-8)*8,context.args[index])) {
#else
            if (index<4) context.args[index]=gp[index];
            else {
                callback_timer.stack_read();
                if (!words.read(40+(index-4)*8,context.args[index])) {
#endif
                    lanes.poison(LaneFault::entry_unavailable); return mode;
                }
            }
            context.args_valid|=1u<<index;
        }
        context.entry_refs=context.args; context.entry_valid=context.args_valid;
        for (unsigned i=depth;i>0;--i) {
            const auto& parent=lane->calls[i-1];
            if (parent.buff_damage && (parent.context.args_valid&1u)) {
                context.parent_refs[0]=parent.context.args[0]; context.parent_valid|=1u; break;
            }
        }
    }
    const auto active=runtime.active.load(std::memory_order_acquire);
    const bool empty=root_hp && active==1;
    if(empty)call.return_address=0;
    else if(root_hp && !read_return())return mode;
    lane->depth.store(depth+1,std::memory_order_release); mode=1;
    CallbackBoundary edge{};
    edge.ticket=call.id; edge.invocation=call.id; edge.parent=call.parent; edge.mode_epoch=call.mode_epoch;
    edge.activity_begin=activity_begin; edge.active=active;
    edge.scope_mode_epoch=scope_mode;
    edge.hook_id=hook->timing_id; edge.thread_id=arkdps::platform::current_thread(); edge.thread_birth=lane->birth;
    edge.lane=lane->index; edge.depth=depth+1; edge.phase=Phase::entry;
    const bool timed=timing_state.enabled.load(std::memory_order_relaxed);
    if(empty) {
        reset_hp_entry(call,true);
        edge.activity=runtime.activity_generation.load(std::memory_order_acquire);
        edge.capture_concurrent=entry_capture_concurrent(active,edge.depth,activity_begin,edge.activity,
            runtime.active.load(std::memory_order_acquire),lane->suppressed_depth.load(std::memory_order_relaxed));
        if(lanes.try_empty_hp_span(*lane,edge,timed,callback_timer.enqueue_size())) {
            callback_timer.empty_span();
            return mode;
        }
    }
    if(receiver_only)expand_hp_receiver(call,plan);
    RecordHeader header{};
    edge.materialize(header);
    header.planned_hp_omission=empty;
    header.captured_qpc=timed ? ticks_now() : 0;
    header.activity=activity_begin; header.args=context.args; header.return_address=call.return_address;
    header.arg_mask=context.args_valid;
    capture_scope_point(plan,Phase::entry,context,call.configuration,capture_read,nullptr,lane->snapshot,header,lane,false,true,callback_timer.read_timing());
    save_entry_roots(plan,lane->snapshot,context);
    callback_timer.snapshot_done(header.captured_qpc);
    header.activity=runtime.activity_generation.load(std::memory_order_acquire);
    // Keep overlap already witnessed before falling back from the empty span.
    header.capture_concurrent|=entry_capture_concurrent(header.active,header.depth,header.activity_begin,header.activity,
        runtime.active.load(std::memory_order_acquire),lane->suppressed_depth.load(std::memory_order_relaxed));
    const bool queued=lanes.publish(*lane,header,callback_timer.enqueue_size(),hook->capture_plan.compact_descriptors());
    callback_timer.capture(lane->snapshot,queued);
    return mode;
}
static void capture_leave(std::uint64_t result, std::uint64_t mode) noexcept {
    using namespace arkdps::capture;
    auto& runtime=state();
    CallbackTimer callback_timer(true);
    auto& lanes=*runtime.lanes;
    if(mode>=3) {
        if(mode>=4) {
            const auto index=mode-4;
            if(index>=lane_count || lanes.lanes[index]->owner.load(std::memory_order_acquire)!=arkdps::platform::current_thread()
                || !lanes.lanes[index]->suppressed_depth.load(std::memory_order_relaxed))
                lanes.poison(LaneFault::invalid_stack);
            else lanes.lanes[index]->suppressed_depth.fetch_sub(1,std::memory_order_relaxed);
        }
        runtime.active.fetch_sub(1,std::memory_order_acq_rel);
        return;
    }
    if (mode==2) {
        runtime.activity_generation.fetch_add(1,std::memory_order_acq_rel);
        runtime.active.fetch_sub(1,std::memory_order_acq_rel);
        return;
    }
    auto* lane=lanes.find_admitted_current();
    const unsigned depth=lane ? lane->depth.load(std::memory_order_relaxed) : 0;
    if (!depth) {
        lanes.poison(LaneFault::invalid_stack);
        runtime.activity_generation.fetch_add(1,std::memory_order_acq_rel);
        runtime.active.fetch_sub(1,std::memory_order_acq_rel);
        return;
    }
    auto& call=lane->calls[depth-1];
    auto* hook=static_cast<Hook*>(call.hook);
    callback_timer.bind(*lane,hook->timing_id);
    CallbackBoundary edge{};
    std::uint64_t publication=0;
    edge.activity_begin=runtime.activity_generation.load(std::memory_order_acquire);
    edge.ticket=lanes.reserved.fetch_add(1,std::memory_order_acq_rel)+1;
    edge.invocation=call.id; edge.parent=call.parent; edge.mode_epoch=call.mode_epoch;
    edge.hook_id=hook->timing_id; edge.thread_id=arkdps::platform::current_thread(); edge.thread_birth=lane->birth;
    edge.lane=lane->index;
    edge.depth=depth; edge.phase=Phase::leave;
    edge.scope_mode_epoch=runtime.capture_mode_epoch.load(std::memory_order_acquire);
    const auto requested=lanes.producer_request();
    if (requested && edge.ticket>=lanes.minimum_publication_ticket.load(std::memory_order_acquire)
            && claim_publication(hook->capture_plan,requested,runtime.active.load(std::memory_order_acquire),
            lanes.publication_claim,lanes.publication_attempts,&lanes)) {
        publication=requested;
    }
    const bool empty=call.planned_hp_omission && !publication;
    const bool timed=timing_state.enabled.load(std::memory_order_relaxed);
    edge.active=runtime.active.load(std::memory_order_acquire);
    const auto close=[&](auto& h) noexcept {
        h.activity=runtime.activity_generation.fetch_add(1,std::memory_order_acq_rel)+1;
        h.active_after=runtime.active.fetch_sub(1,std::memory_order_acq_rel)-1;
        h.closed_after=h.active_after==0 && h.activity==h.activity_begin+1;
        h.capture_concurrent=leave_capture_concurrent(h.active,h.depth,h.activity_begin,h.activity,h.active_after,
            lane->suppressed_depth.load(std::memory_order_relaxed));
    };
    if(empty) {
        close(edge);
        if(lanes.try_empty_hp_span(*lane,edge,timed,callback_timer.enqueue_size())) {
            callback_timer.empty_span();
            callback_timer.finish();
            lane->depth.store(depth-1,std::memory_order_release);
            return;
        }
    }
    RecordHeader header{};
    edge.materialize(header);
    header.planned_hp_omission=empty;
    header.publication_request=publication;
    // This uses only the immutable capture plan and the original entry receiver.
    if(call.planned_hp_omission && compact_hp_receiver(hook->capture_plan))
        expand_hp_receiver(call,hook->capture_plan);
    header.captured_qpc=timed ? ticks_now() : 0;
    header.args=call.context.args; header.arg_mask=call.context.args_valid;
    header.return_value=result; header.return_address=call.return_address;
    if(empty) {
        // Already closed. Only materialize an empty transport record here;
        // never read live telemetry after releasing the active callback.
        capture_begin(lane->snapshot,Phase::leave,call.context,max_bytes,max_reads);
        capture_finalize(lane->snapshot);
    }else {
        call.context.return_value=result; call.context.return_valid=true;
        capture_scope_point(hook->capture_plan,Phase::leave,call.context,call.configuration,
                            capture_read,nullptr,lane->snapshot,header,lane,
                            header.publication_request && cold_publication_required(header.publication_request,runtime.cold_publication_request.load(std::memory_order_acquire)),true,
                            callback_timer.read_timing());
        if(header.publication_request)callback_timer.publication_done(header.captured_qpc,*lane);
        else callback_timer.snapshot_done(header.captured_qpc);
        close(header);
    }
    const bool queued=lanes.publish(*lane,header,callback_timer.enqueue_size(),hook->capture_plan.compact_descriptors());
    callback_timer.capture(lane->snapshot,queued);
    callback_timer.finish();
    // The worker's acquire of zero must still follow all queue and timing writes.
    lane->depth.store(depth-1,std::memory_order_release);
    return;
}

#ifndef __ANDROID__
// Windows x64 trampolines preserve the original return target themselves.
extern "C" void* arkdps_on_enter(Hook* hook, EntryFrame* frame) noexcept {
    frame->return_target=capture_entry(hook,{frame->rcx,frame->rdx,frame->r8,frame->r9,frame->stack,0});
    return hook->original;
}
extern "C" void* arkdps_on_leave(ReturnFrame* frame, std::uint64_t mode) noexcept {
    capture_leave(frame->rax,mode);
    return nullptr;
}

#endif
// Gum owns per-invocation storage. Mode zero is an unadmitted pair, including
// entries during partial installation. A leave never consults the current gate.
extern "C" ARKDPS_EXPORT unsigned ArkDpsFridaEnter(unsigned index,const CaptureEntry* frame) noexcept {
    arkdps::FridaCall pin;
    if (!pin) return 0;
    auto& runtime=state();
    if (!runtime.interceptor.live() || index>=runtime.hooks.size()) return 0;
    Hook* hook=runtime.hooks[index].get();
    if (!hook->admitting.load(std::memory_order_acquire)) return 0;
    return static_cast<unsigned>(capture_entry(hook,*frame));
}
extern "C" ARKDPS_EXPORT void ArkDpsFridaLeave(unsigned mode,std::uint64_t result) noexcept {
    arkdps::FridaCall pin;
    if (!pin) return;
    if (mode) capture_leave(result,mode);
}
extern "C" ARKDPS_EXPORT int ArkDpsFridaBind() noexcept {
    arkdps::FridaCall pin;
    if (!pin) return 0;
    return state().interceptor.bind_frida();
}
extern "C" ARKDPS_EXPORT int ArkDpsFridaPending() noexcept {
    arkdps::FridaCall pin;
    if (!pin) return -1;
    return state().interceptor.pending();
}
extern "C" ARKDPS_EXPORT void* ArkDpsFridaTarget(unsigned index) noexcept {
    arkdps::FridaCall pin;
    if (!pin) return nullptr;
    return state().interceptor.target(index);
}
extern "C" ARKDPS_EXPORT int ArkDpsFridaInstalled(unsigned count) noexcept {
    arkdps::FridaCall pin;
    if (!pin) return 0;
    return state().interceptor.installed(count);
}
extern "C" ARKDPS_EXPORT int ArkDpsFridaRetired() noexcept {
    // Lifetime only. Does not inspect or authorize any event or ACK.
    return arkdps::FridaCall::retired();
}
extern "C" ARKDPS_EXPORT void ArkDpsFridaLost() noexcept {
    arkdps::FridaCall pin;
    if (!pin) return;
    auto& runtime=state();
    if (runtime.interceptor.lost()) {
        runtime.lanes->enabled.store(false,std::memory_order_release);
        runtime.lanes->poison(arkdps::capture::LaneFault::invalid_stack);
    }
}

namespace arkdps {
// Shared production/test installer: a capture-only clock bracket cannot become
// an executable hook or read argument/entry state.
void install_sampling_plan(Runtime& runtime,const nlohmann::json& source) {
    auto plan=arkdps::capture::compile_plan(source,0);
    if(source.value("profile",std::string())!="sampling_checkpoint"
            || plan.plan->arg_count||plan.plan->arg_mask||!plan.cold||plan.plan->field_count!=2
            ||plan.globals_valid!=1||plan.entry_root_count)
        throw std::runtime_error("sampling plan requires independent clock roots and cold fallback");
    for(unsigned i=0;i<2;++i) {
        const auto& field=plan.plan->fields[i];
        if(field.phase!=arkdps::capture::Phase::checkpoint||field.root!=arkdps::capture::Root::global_slot
                ||field.root_index||field.offset||field.depth||field.kind!=arkdps::capture::Kind::bytes
                ||field.bytes!=12||plan.roles.at(field.role-1)!=(i?"clock_close":"clock_open")
                ||!field.guard_id||field.guard_id!=plan.plan->fields[0].guard_id
                ||field.guard!=(i?arkdps::capture::Guard::after:arkdps::capture::Guard::before))
            throw std::runtime_error("sampling clock bracket is not independent and paired");
    }
    runtime.configurations.intern(plan);
    runtime.sampling_plan=std::make_unique<arkdps::capture::CompiledPlan>(std::move(plan));
}
void initialize_on_worker(const std::string& source,bool frida=false) {
    auto& runtime = state();
    if (runtime.runtime) throw std::runtime_error("native runtime can only initialize once per process");
    if (source.empty() || source.size() > 2 * max_read) throw std::runtime_error("invalid probe source size");
    runtime.interceptor.initialize(frida);
    runtime.runtime = arkdps::vm::new_runtime();
    if (!runtime.runtime) throw std::runtime_error("could not create JavaScript runtime");
    JS_SetMemoryLimit(runtime.runtime, arkdps::gc::memory_limit);
    JS_SetMaxStackSize(runtime.runtime, 256 * 1024);
    runtime.context = JS_NewContext(runtime.runtime);
    if (!runtime.context) throw std::runtime_error("could not create JavaScript context");
    auto* c = runtime.context;
    if(JS_ArkDpsPrepareResourceErrors(c)<0)throw std::runtime_error("could not prepare native resource error identities");
    auto global = JS_GetGlobalObject(c);
    function(c,global,"__read",js_read,2);function(c,global,"__write",js_write,2);function(c,global,"__alloc",js_allocate,1);
    function(c,global,"__cstring",js_cstring,1);function(c,global,"__utf16",js_utf16,2);
    function(c,global,"__moduleInfo",js_module,1);function(c,global,"__findModule",js_find_module,1);function(c,global,"__export",js_export,2);
    function(c,global,"__nativeCall",js_native_call,2);function(c,global,"__attach",js_attach,2);function(c,global,"__detach",js_detach,1);
    function(c,global,"__nativeCaptureCapabilities",js_capture_capabilities,0);
    function(c,global,"__publishCaptureScope",js_publish_scope,1);
    function(c,global,"__publishCapturePublication",js_publish_publication,1);
    function(c,global,"__nativeGraphCandidateRejected",js_graph_candidate_rejected,0);
    function(c,global,"__nativeConfirmGraphCommit",js_confirm_graph_commit,3);
    function(c,global,"__nativeReplayHealthy",js_replay_healthy,0);
    function(c,global,"__nativeMarkReplayStructural",js_mark_replay_structural,4);
    function(c,global,"__nativeReplayVmFailure",js_replay_vm_failure,0);
    function(c,global,"__nativeReplayVmCallFailure",js_replay_vm_call_failure,0);
    function(c,global,"__nativeReplayDisallowQueueRecovery",js_replay_disallow_recovery,0);
    function(c,global,"__nativeReplayResourceAbortAllowed",js_replay_resource_abort_allowed,1);
    function(c,global,"__nativeCertifyReplayFailure",js_certify_replay_failure,1);
    function(c,global,"__nativePublicationResourceFailure",js_publication_resource_failure,1);
    function(c,global,"__nativeQueueRetentionExhausted",js_queue_retention_exhausted,0);
    function(c,global,"__nativeSamplingCheckpoint",js_sampling_checkpoint,1);
    install_controlled_advance(c,global);
    runtime.batch_advance=JS_GetPropertyStr(c,global,"__nativeBoundedReplayAdvance");
    function(c,global,"__send",js_send,1);function(c,global,"__nativeActive",js_active,0);function(c,global,"__pid",js_pid,0);
    try {
        arkdps::owned_js::install(c,[]() noexcept {
            auto& runtime=state();const auto& owner=arkdps::owned_js::binding();
            if(runtime.replay_active&&!runtime.replay_fault.site)
                runtime.replay_fault={3,6,owner.graph_checkpoint<=65535?owner.graph_checkpoint:0,
                    static_cast<unsigned>(owner.error),-1,owner.vm_failure};
            runtime.lanes->poison(arkdps::capture::LaneFault::replay_structure);
        });
#ifdef __ANDROID__
        JS_SetPropertyStr(c,global,"__androidArm64Worker",JS_TRUE);
#endif
        evaluate(c, arkdps_bridge_source, "native-bridge.js");
        runtime.resource_abort=JS_GetPropertyStr(c,global,"__arkdpsAbortReplayResourceFailure");
        if(!JS_IsFunction(c,runtime.resource_abort))throw std::runtime_error("native replay resource abort unavailable");
        evaluate(c, arkdps_publication_source, "native-publication.js");
        evaluate(c, arkdps_cold_plan_source, "native-cold-plan.js");
        evaluate(c, "globalThis.arkdpsNativeAsyncCapture=true;", "native-async.js");
        runtime.replay_dispatch=JS_GetPropertyStr(c,global,"__arkdpsReplayDispatch");
        runtime.replay_batch=JS_GetPropertyStr(c,global,"__arkdpsReplayBatch");
        runtime.materialization_count=JS_GetPropertyStr(c,global,"__arkdpsReplayMaterializationCount");
        if(!JS_IsFunction(c,runtime.replay_batch))throw std::runtime_error("bounded replay dispatch unavailable");
        if (!JS_IsFunction(c,runtime.replay_dispatch)) throw std::runtime_error("native replay dispatch unavailable");
        runtime.dispatch = JS_GetPropertyStr(c, global, "__arkdpsRequest");
        evaluate(c, source, "event-probe.js");
        runtime.prefix_projection=JS_GetPropertyStr(c,global,"__arkdpsOnClosedRecord");
        auto queue_reset=JS_GetPropertyStr(c,global,"__arkdpsResetCaptureQueue");
        if(JS_IsFunction(c,queue_reset))runtime.queue_reset=queue_reset;
        else JS_FreeValue(c,queue_reset);
        runtime.sampling_dispatch=JS_GetPropertyStr(c,global,"__arkdpsSamplingDispatch");
        auto sampling=JS_GetPropertyStr(c,global,"__arkdpsSamplingCapturePlan");
        if(!JS_IsUndefined(sampling) && !JS_IsNull(sampling)) {
            auto encoded=JS_JSONStringify(c,sampling,JS_UNDEFINED,JS_UNDEFINED);
            if(JS_IsException(encoded)){JS_FreeValue(c,sampling);throw std::runtime_error("invalid sampling capture plan");}
            const auto wire=string(c,encoded);JS_FreeValue(c,encoded);
            install_sampling_plan(runtime,nlohmann::json::parse(wire));
        }
        JS_FreeValue(c,sampling);

        runtime.publication_publish=JS_GetPropertyStr(c,global,"__arkdpsPublishClosedRecord");
        runtime.publication_request=JS_GetPropertyStr(c,global,"__arkdpsPublicationRequest");
        runtime.publication_retire=JS_GetPropertyStr(c,global,"__arkdpsRetirePublishedPrefix");
        runtime.mode_state=JS_GetPropertyStr(c,global,"__arkdpsCaptureModeState");
        runtime.mode_install=JS_GetPropertyStr(c,global,"__arkdpsInstallCaptureMode");
        runtime.graph_retire=JS_GetPropertyStr(c,global,"__arkdpsRetireCaptureGraphs");
        capture_retention_diagnostics(runtime,global);
        if (JS_IsFunction(c,runtime.mode_state)) {
            auto mode=JS_Call(c,runtime.mode_state,JS_UNDEFINED,0,nullptr);
            if (JS_IsException(mode)) throw std::runtime_error(exception(c));
            try { install_mode_state(json_value(c,mode)); } catch (...) { JS_FreeValue(c,mode); throw; }
            JS_FreeValue(c,mode);
        }
        if (!JS_IsFunction(c,runtime.publication_publish) || !JS_IsFunction(c,runtime.publication_request))
            throw std::runtime_error("native async publication journal unavailable");
        if (runtime.ready.empty()) throw std::runtime_error("probe did not publish readiness");
        for (const auto& hook : runtime.hooks) {
            if (hook->detached) continue;
            if (!runtime.interceptor.queue(*hook,true)) throw std::runtime_error("could not queue native hooks");
        }
        // All JS definitions and retained function handles now exist before the
        // first target thread can execute one of the enabled callbacks.
        runtime.initialized = true;
        sample_retention_on_worker(runtime,RetentionSample::startup);
        runtime.lanes->enabled.store(true,std::memory_order_release);
        runtime.interceptor.install(runtime.hooks);
        JS_FreeValue(c, global);
    } catch (...) {
        JS_FreeValue(c, global);
        fail("native probe initialization failed");
        runtime.interceptor.stop();
        disable_hooks();
        throw;
    }
}
// This is a new observation, independent of business hook traffic. It never
// reserves a hook ticket, runs a game method, or changes a callback stack.
bool sample_checkpoint_impl(Runtime& r,std::uint64_t request,arkdps::capture::ReadMemory reader,void* read_user,unsigned& stage) {
    using namespace arkdps::capture;
    bool cold=false;
    // Scope the timer to one worker attempt, including a rejected projection.
    // The request loop's sleeps and capture drain are outside this scope.
    struct AttemptTimer {
        Runtime& runtime;
        const bool& cold;
        std::uint64_t start;
        ~AttemptTimer() noexcept {
            if(!start)return;
            const auto end=ticks_now();
            auto& work=cold?runtime.sampling_cold_work:runtime.sampling_non_cold_work;
            if(end<start||end-start>UINT64_MAX-work.total_qpc)return;
            ++work.attempts;
            work.total_qpc+=end-start;
            work.max_qpc=(std::max)(work.max_qpc,end-start);
        }
    } attempt{r,cold,timing_state.enabled.load(std::memory_order_relaxed)?ticks_now():0};
    ++r.sampling_attempts;
    if(!r.sampling_plan){r.sampling_retry_reason="sampling_plan_unavailable";return false;}
    if(!request)return false;
    const auto mode=r.capture_mode_epoch.load(std::memory_order_acquire);
    if(r.sampling_cut_pending&&(r.sampling_cut_header.publication_request!=request
        ||r.sampling_cut_header.mode_epoch!=mode||r.sampling_cut_kind!=r.sample_kind
        ||r.sampling_cut_paused!=r.capture_paused.load(std::memory_order_acquire)
        ||r.lanes->reserved.load(std::memory_order_acquire)<r.sampling_cut_header.ticket))
        r.sampling_cut_pending=false;
    if(!r.sampling_snapshot)r.sampling_snapshot=std::make_unique<Snapshot>();
    auto& snapshot=*r.sampling_snapshot;
    RecordHeader header{};std::uint64_t raw=0,activity=0;bool terminal_verified=false;
    const CaptureConfiguration* config=nullptr;
    if(r.sampling_cut_pending) {
        header=r.sampling_cut_header;raw=header.ticket;activity=r.sampling_cut_activity;
        cold=r.sampling_cut_cold;
        // sampling_cut_pending is set only after the same snapshot passed the
        // native active/activity/reserved/mode quiet bracket below.
        if(!sampling_replay_prefix_ready(r,raw,true)) {
            r.sampling_retry_reason="sampling_raw_prefix_open";return false;
        }
        config=r.configurations.find(header.configuration_id);
        if(header.configuration_id&&!config)throw std::runtime_error("sampling frozen configuration unavailable");
        // All replay through the held cut is now closed. Later producers cannot
        // change these owned bytes and are not part of this publication.
        r.sampling_cut_pending=false;
    } else {
        if(r.active.load(std::memory_order_acquire)){r.sampling_retry_reason="sampling_callback_active";return false;}
        raw=r.lanes->reserved.load(std::memory_order_acquire);
        activity=r.activity_generation.load(std::memory_order_acquire);
        // Terminal sampling still requires the existing current destroy fence;
        // this ordinary snapshot staging grants no delayed terminal authority.
        if(r.sample_kind=="terminal"&&(r.processed_ticket!=raw||r.closed_ticket!=raw)) {
            r.sampling_retry_reason="sampling_raw_prefix_open";return false;
        }
        config=r.configurations.pin(mode);
        Context context{};context.checkpoint=0;context.globals=r.sampling_plan->globals;context.globals_valid=r.sampling_plan->globals_valid;
        header.ticket=raw;header.mode_epoch=mode;header.scope_mode_epoch=mode;
        header.publication_request=request;header.phase=Phase::checkpoint;
        cold=cold_publication_required(request,r.cold_publication_request.load(std::memory_order_acquire));
        capture_scope_point(*r.sampling_plan,Phase::checkpoint,context,config,reader,read_user,snapshot,header,nullptr,cold);
        std::atomic_thread_fence(std::memory_order_seq_cst);
        if(!sampling_quiet_unchanged(r.active.load(std::memory_order_acquire),activity,r.activity_generation.load(std::memory_order_acquire),
            raw,r.lanes->reserved.load(std::memory_order_acquire),mode,r.capture_mode_epoch.load(std::memory_order_acquire))) {
            r.sampling_retry_reason="sampling_native_activity_changed";return false;
        }
        if(snapshot.error!=Error::ok) {
            r.sampling_retry_reason="sampling_capture_error_"+std::to_string(static_cast<unsigned>(snapshot.error));
            if(OwnedReplayView::structural(snapshot.error)) {
                r.lanes->poison(LaneFault::publication_failure);
                throw std::runtime_error("sampling structural capture error: "+std::to_string(static_cast<unsigned>(snapshot.error)));
            }
            require_cold_publication(r.cold_publication_request,request);return false;
        }
        if(!sampling_replay_prefix_ready(r,raw,true)) {
            r.sampling_cut_header=header;r.sampling_cut_activity=activity;r.sampling_cut_cold=cold;
            r.sampling_cut_kind=r.sample_kind;r.sampling_cut_paused=r.capture_paused.load(std::memory_order_acquire);
            // The independent proof already owns this exact prefix. A second
            // callback projection cannot complete this request while it waits.
            r.lanes->worker_publication.store(request,std::memory_order_release);
            r.sampling_cut_pending=true;r.sampling_retry_reason="sampling_raw_prefix_open";return false;
        }
        terminal_verified=r.terminal_fence.verified&&r.terminal_fence.accepts(0,raw,activity,reader,read_user);
        if(!sampling_quiet_unchanged(r.active.load(std::memory_order_acquire),activity,r.activity_generation.load(std::memory_order_acquire),
            raw,r.lanes->reserved.load(std::memory_order_acquire),mode,r.capture_mode_epoch.load(std::memory_order_acquire))) {
            r.sampling_retry_reason="sampling_terminal_activity_changed";return false;
        }
    }
    if(r.sampling_serial==UINT64_MAX)throw std::runtime_error("sampling checkpoint serial exhausted");
    const auto serial=++r.sampling_serial;
    nlohmann::json record{{"version",1},{"native_view",true},{"kind","sampling_checkpoint"},{"edge","checkpoint"},
        {"ticket",std::to_string(raw)},{"sampling_serial",std::to_string(serial)},{"publication_request",std::to_string(request)},
        {"sampling_terminal_verified",terminal_verified},{"checkpoint",0},{"closed_after",true},{"active_after",0},{"activity_begin",std::to_string(activity)},
        {"activity_end",std::to_string(activity)},
        {"facts",{{"mode_epoch",mode},{"scope_mode_epoch",mode},{"scope_revision",header.scope_revision},
            {"publication_revision",header.publication_revision},{"cold_revision",header.cold_revision},
            {"scope_unavailable",header.scope_unavailable},{"capture_concurrent",false},{"parent_checkpoints",nlohmann::json::array()}}}};
    for(const auto* name:{"scope_revision","publication_revision","cold_revision"})if(record["facts"][name]==0)record["facts"].erase(name);
    stage=2; // Bind the exact owned snapshot, without live fallback.
    auto* c=r.context;arkdps::owned_js::Lease lease;
    clear_replay_failure(r);
    if(arkdps::owned_js::begin(snapshot.segments.data(),snapshot.segment_count,snapshot.fields.data(),snapshot.field_count,
            snapshot.bytes.data(),snapshot.byte_count,r.configurations.roles,raw,snapshot.error)!=Error::ok)
        throw std::runtime_error("sampling owned view rejected structural capture");
    arkdps::owned_js::bind_graphs(config,header.scope_revision,header.publication_revision,mode,0);
    r.replay_header=header;
    const auto wire=record.dump();auto item=JS_ParseJSON(c,wire.data(),wire.size(),"sampling-checkpoint.json");
    if(JS_IsException(item)&&retry_publication_exception(r))return false;
    r.sampling_record=JS_DupValue(c,item);
    std::array<JSValue,2> args{{item,r.prefix_projection}};
    stage=3; // Shared projection and owned replay completion.
    r.replay_active=true;
    auto result=JS_Call(c,r.sampling_dispatch,JS_UNDEFINED,args.size(),args.data());
    r.replay_active=false;
    if(!replay_integrity_clean(r))r.lanes->poison(LaneFault::replay_structure);
    if(JS_IsException(result)) {
        JS_FreeValue(c,item);JS_FreeValue(c,r.sampling_record);r.sampling_record=JS_UNDEFINED;
        if(!r.replay_unsafe&&retry_publication_exception(r))return false;
        throw JavaScriptException(exception(c));
    }
    auto projection=JS_GetPropertyUint32(c,result,0),complete=JS_GetPropertyUint32(c,result,1);
    if(arkdps::owned_js::binding().vm_failure&&!r.replay_unsafe
            &&r.lanes->terminal_failure.load(std::memory_order_acquire)==0) {
        JS_FreeValue(c,complete);JS_FreeValue(c,result);JS_FreeValue(c,item);JS_FreeValue(c,projection);
        JS_FreeValue(c,r.sampling_record);r.sampling_record=JS_UNDEFINED;
        r.sampling_retry_reason="sampling_owned_vm_unavailable";return false;
    }
    const bool healthy=JS_IsBool(complete)&&JS_ToBool(c,complete)==1;
    std::string gap;
    if(!healthy) {
        gap=replay_gap_diagnostic(header,result,false,true);
        const auto ticket=gap.find(",t=");
        if(ticket!=std::string::npos)gap.replace(0,ticket+1,"native_sampling_gap:v1,");
        else gap.clear();
    }
    JS_FreeValue(c,complete);JS_FreeValue(c,result);
    if(!healthy || r.lanes->failure.load(std::memory_order_acquire)) {
        JS_FreeValue(c,r.sampling_record);r.sampling_record=JS_UNDEFINED;JS_FreeValue(c,item);JS_FreeValue(c,projection);
        if(queue_recovery_pending(r)) {r.sampling_retry_reason="native_queue_recovery_required";return false;}
        throw std::runtime_error(gap.empty()?"sampling checkpoint violated owned boundary":gap);
    }
    if(JS_IsUndefined(projection)||JS_IsNull(projection)) {
        JS_FreeValue(c,r.sampling_record);r.sampling_record=JS_UNDEFINED;
        r.sampling_retry_reason="sampling_projection_not_ready";JS_FreeValue(c,item);JS_FreeValue(c,projection);require_cold_publication(r.cold_publication_request,request);return false;
    }
    auto terminal=JS_GetPropertyStr(c,projection,"terminal_read");
    const bool terminal_projection=!JS_IsUndefined(terminal)&&!JS_IsNull(terminal);JS_FreeValue(c,terminal);
    if(terminal_projection && (!r.terminal_fence.accepts(0,raw,activity,reader,read_user)
            ||r.active.load(std::memory_order_acquire)||r.activity_generation.load(std::memory_order_acquire)!=activity
            ||r.lanes->reserved.load(std::memory_order_acquire)!=raw||r.capture_mode_epoch.load(std::memory_order_acquire)!=mode)) {
        JS_FreeValue(c,r.sampling_record);r.sampling_record=JS_UNDEFINED;
        r.sampling_retry_reason="sampling_terminal_not_current";JS_FreeValue(c,item);JS_FreeValue(c,projection);return false;
    }
    std::array<JSValue,3> publish_args{{item,projection,JS_TRUE}};
    stage=4; // Native-authorized journal publication.
    r.replay_active=true;auto published=JS_Call(c,r.publication_publish,JS_UNDEFINED,publish_args.size(),publish_args.data());r.replay_active=false;
    JS_FreeValue(c,r.sampling_record);r.sampling_record=JS_UNDEFINED;
    JS_FreeValue(c,item);JS_FreeValue(c,projection);
    if(JS_IsException(published)&&retry_publication_exception(r))return false;
    stage=5; // Receipt encoding and parsing, never the original exception text.
    auto encoded=JS_JSONStringify(c,published,JS_UNDEFINED,JS_UNDEFINED);JS_FreeValue(c,published);
    if(JS_IsException(encoded)&&retry_publication_exception(r))return false;
    std::size_t length=0;const char* text=JS_ToCStringLen(c,&length,encoded);
    JS_FreeValue(c,encoded);
    if(!text&&retry_publication_exception(r))return false;
    nlohmann::json receipt;
    try{receipt=nlohmann::json::parse(text,text+length);}catch(...){JS_FreeCString(c,text);throw;}
    JS_FreeCString(c,text);
    if(receipt.value("native_publication_failure",false)||!receipt.value("error",nlohmann::json()).is_null()) {
        remember_publication_failure(r,receipt,2,stage);
        throw std::runtime_error("sampling publication failed");
    }
    if(receipt.value("retry",false)){r.sampling_retry_reason=receipt.value("mark_retry_reason",std::string("sampling_journal_not_ready"));return false;}
    stage=6; // Exact publication certificate.
    const auto& fence=receipt.at("native_publication");
    if(fence.at("closed_ticket")!=std::to_string(raw)||fence.at("sampling_serial")!=std::to_string(serial)
            ||fence.at("sample_request")!=std::to_string(request)
            ||plan_uint(receipt.at("native_capture_scope_mode_epoch"),9007199254740991ULL)!=mode)
        throw std::runtime_error("sampling publication certificate mismatch");
    // Prepare every potentially allocating value before the native commit.
    const auto sequence=plan_uint(fence.at("sequence"),9007199254740991ULL);
    auto completed_token=fence.at("token").get<std::string>();
    auto published_token=completed_token;
    if(completed_token.empty())throw std::runtime_error("empty sampling publication token");
    stage=7; // Commit only the independently verified publication, without allocation.
    r.publication_ready=true;r.published_ticket=raw;r.published_mode_epoch=mode;
    r.published_checkpoint={request,serial,
        r.sample_kind=="fresh"?"fresh":r.sample_kind=="confirm"?"confirm":nullptr};
    r.published_sequence=sequence;
    r.completed_sample_request=request;r.completed_sample_token.swap(completed_token);r.published_token.swap(published_token);
    auto pending=request;r.lanes->pending_publication.compare_exchange_strong(pending,0,std::memory_order_acq_rel);
    auto required=r.cold_publication_request.load(std::memory_order_acquire);
    if(cold_publication_required(request,required))r.cold_publication_request.compare_exchange_strong(required,0,std::memory_order_acq_rel);
    r.sampling_retry_reason.clear();
    // A sampling checkpoint cannot manufacture terminal-destruction evidence.
    return true;
}

bool sample_checkpoint(Runtime& r,std::uint64_t request,arkdps::capture::ReadMemory reader=arkdps::capture::capture_read,void* read_user=nullptr) {
    unsigned stage=1;
    struct EndSampling {
        Runtime& runtime;
        ~EndSampling(){runtime.replay_active=false;JS_FreeValue(runtime.context,runtime.sampling_record);runtime.sampling_record=JS_UNDEFINED;}
    } end_sampling{r};
    const auto diagnostic=[&](unsigned json_id) {
        return "native_sampling_failure:v1,s="+std::to_string(stage)
            +",c="+std::to_string(r.lanes->failure.load(std::memory_order_acquire))+",j="+std::to_string(json_id);
    };
    try{return sample_checkpoint_impl(r,request,reader,read_user,stage);}
    catch(const std::bad_alloc&) {
        // Staging and receipt decoding have no authority-changing callbacks.
        // An exception through JS dispatch cannot establish the same proof.
        if((stage<=2||stage==5||stage==6)&&!r.replay_unsafe&&r.fatal.empty()
                &&r.lanes->terminal_failure.load(std::memory_order_acquire)==0) {
            r.sampling_retry_reason="sampling_publication_resource_unavailable";return false;
        }
        remember_publication_failure(r,nullptr,4,stage);throw;
    } catch(const nlohmann::json::exception& error) {
        remember_publication_failure(r,nullptr,4,stage);
        throw std::runtime_error(diagnostic(error.id>=100&&error.id<=599?error.id:0));
    } catch(const std::exception& error) {
        remember_publication_failure(r,nullptr,4,stage);
        // A native-generated owned-view ledger is already bounded. No arbitrary
        // JS/C++ error message or values cross the runtime privacy boundary.
        const std::string message=error.what();
        throw std::runtime_error(diagnostic(0)+(message.rfind("native_sampling_gap:v1,",0)==0?"; "+message:""));
    }
}

bool publish_pending_sampling_checkpoint(Runtime& r) {
    const auto limit=sampling_replay_limit(r);
    if(limit==UINT64_MAX||!sampling_replay_prefix_ready(r,limit,true))return false;
    return sample_checkpoint(r,r.sampling_cut_header.publication_request);
}


nlohmann::json queue_memory_json(const arkdps::capture::CaptureLanes& lanes) {
    const auto value=lanes.memory_status();
    return {{"version",1},{"enabled",value.enabled},{"requested_budget_mib",value.requested_budget_mib},
        {"budget_bytes",value.budget_bytes},{"maximum_storage_bytes",value.maximum_storage_bytes},
        {"prepared_storage_bytes",value.prepared_storage_bytes},{"fixed_capture_working_bytes",value.fixed_capture_working_bytes},
        {"slot_capacity",value.slot_capacity},{"arena_capacity",value.arena_capacity},
        {"prepared_slot_capacity",value.prepared_slot_capacity},{"prepared_arena_capacity",value.prepared_arena_capacity},
        {"maximum_banks",value.maximum_banks},{"prepared_banks",value.prepared_banks},{"free_banks",value.free_banks},
        {"trimmed",value.trimmed},{"prepare_failures",value.prepare_failures}};
}
nlohmann::json queue_failure_json(const arkdps::capture::CaptureLanes& lanes) {
    if (lanes.failure.load(std::memory_order_acquire)
            != static_cast<unsigned>(arkdps::capture::LaneFault::queue_full)) return nullptr;
    const auto value=lanes.queue_failure_snapshot();
    if (!value.available) return nullptr;
    return {{"version",1},{"failure_code",4},{"ticket",std::to_string(value.ticket)},
        {"lane",value.lane},{"attempted_bytes",value.attempted_bytes},
        {"private_queue",{{"slot_capacity",value.private_queue.slot_capacity},{"arena_capacity",value.private_queue.arena_capacity},
            {"used_slots",value.private_queue.used_slots},{"used_bytes",value.private_queue.used_bytes}}},
        {"spill",{{"configured_banks",value.spill.configured_banks},{"prepared_banks",value.spill.prepared_banks},
            {"free_banks",value.spill.free_banks},{"owned_banks",value.spill.owned_banks},
            {"foreign_owned_banks",value.spill.foreign_owned_banks},{"busy_banks",value.spill.busy_banks},
            {"unprepared_banks",value.spill.unprepared_banks},{"slot_rejections",value.spill.slot_rejections},
            {"byte_rejections",value.spill.byte_rejections},{"oversize_rejections",value.spill.oversize_rejections}}}};
}
std::string readiness_on_worker() {
    auto& runtime = state();
    if (!runtime.initialized || !runtime.fatal.empty()) throw std::runtime_error(runtime.fatal.empty() ? "native runtime is not ready" : runtime.fatal);
    auto ready=nlohmann::json::parse(runtime.ready);
    ready["interceptor"]=runtime.interceptor.frida()?"frida":"arkpie";
    ready.erase("native_mark_scheduler_version");ready.erase("mode_control_version");
    if(runtime.sampling_plan){ready["native_mark_scheduler_version"]=1;ready["mode_control_version"]=1;}
    const auto memory=queue_memory_json(*runtime.lanes);
    if(memory.at("enabled").get<bool>()) {
        ready["event_queue_memory_version"]=1;
        ready["effective_event_queue_memory_mib"]=memory.at("requested_budget_mib");
        ready["event_queue_memory"]=memory;
    }
    return ready.dump();
}
bool terminal_fence_current(Runtime& runtime) noexcept {
    if(runtime.published_mode_epoch!=runtime.capture_mode_epoch.load(std::memory_order_acquire))return false;
    const auto reserved=runtime.lanes->reserved.load(std::memory_order_acquire);
    const auto activity=runtime.activity_generation.load(std::memory_order_acquire);
    if(!runtime.terminal_fence.accepts(runtime.active.load(std::memory_order_acquire),reserved,activity,arkdps::capture::capture_read,nullptr))return false;
    std::atomic_thread_fence(std::memory_order_seq_cst);
    return !runtime.active.load(std::memory_order_acquire)&&runtime.lanes->reserved.load(std::memory_order_acquire)==reserved
        &&runtime.activity_generation.load(std::memory_order_acquire)==activity;
}
// The reset receipt describes discarded data and is deliberately separate
// from acknowledged_sequence, the last actual ACK applied by the producer.
nlohmann::json queue_reset_receipt(const Runtime& runtime) {
    return {{"version",1},{"generation",runtime.queue_epoch},{"sequence",runtime.sequence_floor}};
}
std::string reset_queue_on_worker(Runtime& runtime,const nlohmann::json& command) {
    using namespace arkdps::capture;
    if (!runtime.initialized || !runtime.fatal.empty() || runtime.stopping.load()
            || JS_IsUndefined(runtime.queue_reset) || command.size()!=2)
        throw std::runtime_error("native queue recovery is unavailable");
    const auto previous=plan_uint(command.at("generation"),9007199254740991ULL);
    if (previous && previous==runtime.queue_epoch-1)
        return nlohmann::json{{"native_queue_reset",queue_reset_receipt(runtime)}}.dump();
    if (previous!=runtime.queue_epoch || previous==9007199254740991ULL || !queue_recovery_pending(runtime))
        throw std::runtime_error("native queue recovery generation changed");

    // Only queue writers delay recovery. Calls that bypass capture after the
    // gate closes can keep running in the game without starving the queue.
    runtime.lanes->enabled.store(false,std::memory_order_seq_cst);
    if (!runtime.lanes->calls_quiescent())
        return queue_recovery_retry(runtime);
    if (!queue_recovery_pending(runtime))
        throw std::runtime_error("native queue recovery lost its source");
    const bool release_owners=runtime.lanes->owner_capacity_pending.load(std::memory_order_acquire);

    auto* c=runtime.context;
    JS_UpdateStackTop(runtime.runtime);
    for (std::size_t lane=0;lane<runtime.receivers.size();++lane) {
        auto& depth=runtime.replay_depth[lane];
        while (depth) {
            auto& invocation=runtime.receivers[lane][--depth];
            JS_FreeValue(c,invocation.receiver);
            invocation={};
        }
    }
    JS_FreeValue(c,runtime.sampling_record);runtime.sampling_record=JS_UNDEFINED;
    arkdps::owned_js::end();runtime.replay_active=false;
    if(!queue_recovery_pending(runtime))throw std::runtime_error("native queue recovery lost its owned boundary");
    clear_replay_failure(runtime);
    if(JS_HasException(c))JS_FreeValue(c,JS_GetException(c));
    collect_quiet_heap(runtime);
    const auto reset_resource_exception=[&](JSValue answer,unsigned stage) {
        if(!JS_IsException(answer))return false;
        auto error=JS_GetException(c);const auto kind=JS_ArkDpsResourceErrorKind(c,error);JS_FreeValue(c,error);
        remember_reset_failure(runtime,stage,1,kind==1||kind==2?static_cast<unsigned>(kind):0);
        if(kind!=1&&kind!=2)return false;
        latch_vm_resource(c,static_cast<unsigned>(kind));return true;
    };
    if(runtime.resource_abort_kind) {
        JSValue aborted;
        {
            struct AbortArm {Runtime& runtime;~AbortArm(){runtime.resource_abort_armed=false;}} arm{runtime};
            runtime.resource_abort_armed=true;
            aborted=JS_Call(c,runtime.resource_abort,JS_UNDEFINED,0,nullptr);
        }
        if(reset_resource_exception(aborted,1))return queue_recovery_retry(runtime);
        const bool valid_abort=JS_IsBool(aborted)&&JS_ToBool(c,aborted)==1;JS_FreeValue(c,aborted);
        if(!valid_abort) {
            remember_reset_failure(runtime,1,2);
            runtime.lanes->poison(LaneFault::replay_structure);fail("native resource recovery could not retire the bridge context");
            throw std::runtime_error(runtime.fatal);
        }
    }
    auto reply=JS_Call(c,runtime.queue_reset,JS_UNDEFINED,0,nullptr);
    if(reset_resource_exception(reply,2))return queue_recovery_retry(runtime);
    double value=0;
    const bool valid=JS_IsNumber(reply) && JS_ToFloat64(c,&value,reply)==0
        && std::isfinite(value) && value==std::floor(value) && value<=9007199254740991.0
        && value>=static_cast<double>((std::max)({runtime.acknowledged_sequence,runtime.delivered_sequence,
                                                 runtime.published_sequence,runtime.sequence_floor}));
    JS_FreeValue(c,reply);
    if (!valid) {
        remember_reset_failure(runtime,2,2);
        if(JS_HasException(c))JS_FreeValue(c,JS_GetException(c));
        runtime.lanes->poison(LaneFault::replay_structure);
        fail("native queue recovery could not close the obsolete reducer");
        throw std::runtime_error(runtime.fatal);
    }

    runtime.lanes->discard_quiescent();
    if(release_owners&&!runtime.lanes->reset_quiescent_owners()) {
        fail("native queue recovery could not retire lane owners");
        throw std::runtime_error(runtime.fatal);
    }
    runtime.processed_ticket=runtime.closed_ticket=runtime.published_ticket=runtime.lanes->reserved.load(std::memory_order_acquire);
    runtime.sequence_floor=static_cast<std::uint64_t>(value);
    runtime.published_sequence=runtime.sequence_floor;
    ++runtime.queue_epoch;
    runtime.publication_ready=false;
    runtime.published_token.clear();
    runtime.published_checkpoint={};
    runtime.deferred_record_size=0;
    runtime.terminal_fence.clear();
    runtime.sampling_cut_pending=false;
    runtime.sample_kind.clear();
    runtime.sample_opening_token.clear();
    runtime.completed_sample_request=0;
    runtime.completed_sample_token.clear();
    runtime.cold_publication_request.store(0,std::memory_order_relaxed);
    JS_FreeValue(c,runtime.sampling_record);
    runtime.sampling_record=JS_UNDEFINED;
    runtime.runtime_failure=nullptr;
    runtime.reset_failure={};
    runtime.resource_abort_kind=0;runtime.resource_abort_ticket=0;runtime.resource_abort_nonce=0;
    runtime.replay_step=0;
    runtime.lanes->failure.store(0,std::memory_order_relaxed);
    runtime.lanes->enabled.store(true,std::memory_order_seq_cst);
    return nlohmann::json{{"native_queue_reset",queue_reset_receipt(runtime)}}.dump();
}
#ifdef __ANDROID__
#include "android_presence.h"
#endif

std::string request_on_worker(const std::string& json,std::uint64_t legacy_minimum=0) {
    auto& runtime=state();
    if (json.size()>8*max_read) throw std::runtime_error("request too large");
    auto command=nlohmann::json::parse(json,[](int depth,nlohmann::json::parse_event_t,nlohmann::json&) {
        if (depth>64) throw std::runtime_error("request nesting exceeds limit");
        return true;
    });
    const auto operation=command.value("operation",std::string());
    TimingSpan timing(operation,true);
#ifdef __ANDROID__
    const bool with_presence=operation=="mark" && command.value("with_presence",false)
        && (command.value("sampling","")=="fresh" || command.value("sampling","")=="confirm");
    command.erase("with_presence");
#endif
    if (operation=="queue_reset") return reset_queue_on_worker(runtime,command);
    if (operation!="stop" && queue_recovery_pending(runtime)) return queue_recovery_retry(runtime);
    if (operation=="capture_control") return capture_control(runtime,command);
    const bool stopping=operation=="stop";
    bool diagnostic=false, diagnostic_snapshot=false;
    if (operation=="mark" && command.contains("native_timing")) {
        const auto& control=command.at("native_timing");
        if (control.is_object() && control.value("version",nlohmann::json())==1
            && control.contains("enabled") && control.at("enabled").is_boolean()) {
            // Allocate only on a diagnostic request. Keep counters cumulative
            // across disable/enable and transport resumes in the same session.
            if (!runtime.timing_table) runtime.timing_table=std::make_unique<TimingTable>();
            timing_state.enabled.store(control.at("enabled").get<bool>(),std::memory_order_relaxed);
            diagnostic=true; diagnostic_snapshot=control.value("snapshot",false);
        }
    }
    if (stopping) {
        runtime.stopping.store(true,std::memory_order_release);
        runtime.lanes->enabled.store(false,std::memory_order_release);
        for (auto& hook : runtime.hooks) {
            if (!runtime.interceptor.queue(*hook,false)) throw std::runtime_error("could not disable native hooks");
            hook->detached=true;
        }
        if (!runtime.interceptor.apply()) throw std::runtime_error("could not apply native stop");
        runtime.interceptor.stop();
        const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(2);
        auto quiet_since=std::chrono::steady_clock::now();
        auto previous=runtime.activity_generation.load(std::memory_order_acquire);
        for (;;) {
            drain_captures();
            const auto generation=runtime.activity_generation.load(std::memory_order_acquire);
            const auto active=runtime.active.load(std::memory_order_acquire);
            const auto reserved=runtime.lanes->reserved.load(std::memory_order_acquire);
            const auto now=std::chrono::steady_clock::now();
            const bool drain_closed=runtime.processed_ticket==reserved || queue_recovery_pending(runtime);
            if (generation!=previous || active || !drain_closed) quiet_since=now;
            previous=generation;
            if (!runtime.fatal.empty()) throw std::runtime_error("hooks disabled; capture drain failed: "+runtime.fatal);
            if (!active && runtime.lanes->calls_quiescent() && drain_closed
                    && now-quiet_since>=std::chrono::milliseconds(25)) break;
            if (now>=deadline) throw std::runtime_error("hooks disabled; native calls/capture prefix did not drain");
            arkdps::platform::pause_worker(); // Worker/host only; game original functions never wait here.
        }
    } else {
        drain_captures();
        if (queue_recovery_pending(runtime)) return queue_recovery_retry(runtime);
        if (!runtime.initialized || !runtime.fatal.empty()) throw std::runtime_error(runtime.fatal.empty() ? "native runtime not ready" : runtime.fatal);
    }
    if(runtime.sampling_plan&&operation!="configure_mode"&&command.contains("autochess_enabled"))
        throw std::runtime_error("native preference requires mode control");
    if (!stopping) configure_mode(command);
    if(operation=="configure_mode") {
        if(!command.contains("autochess_enabled"))throw std::runtime_error("mode control requires a preference");
        return nlohmann::json{{"mode_control_version",1},{"applied",true},
            {"mode_epoch",runtime.capture_mode_epoch.load(std::memory_order_acquire)},
            {"desired_mode",runtime.desired_mode==1?"all":"local"}}.dump();
    }
    auto async_state=[&] {
        const auto reserved=runtime.lanes->reserved.load(std::memory_order_acquire);
        nlohmann::json state{{"version",1},{"queue_epoch",runtime.queue_epoch},{"reserved_ticket",reserved},
            {"processed_ticket",runtime.processed_ticket},{"closed_ticket",runtime.closed_ticket},
            {"replayed_snapshot_bytes",runtime.replayed_snapshot_bytes},
            {"replay_lease_calls",arkdps::owned_js::binding().lease_calls},{"replay_status_calls",arkdps::owned_js::binding().status_calls},
            {"replay_health_calls",runtime.replay_health_calls},{"controlled_finish_checks",runtime.controlled_finish_checks},
            {"planned_hp_boundary_edges",runtime.planned_hp_edges},
            {"buff_identity_entries",runtime.buff_identity_entries},{"buff_leaf_pairs",runtime.buff_leaf_pairs},
            {"thread_birth_cache_slot_available",runtime.lanes->has_thread_birth_cache_slot()},
            {"thread_birth_cache_kind",runtime.lanes->thread_birth_cache_kind()},
            {"batch_calls",runtime.batch_calls},{"batch_issued",runtime.batch_issued},{"batch_finalized",runtime.batch_finalized},
            {"batch_barriers",runtime.batch_barriers},{"single_replayed",runtime.single_replayed},{"maximum_batch_edges",runtime.maximum_batch_edges},
            {"published_ticket",runtime.published_ticket},
            {"desired_mode_epoch",runtime.capture_mode_epoch.load(std::memory_order_acquire)},
            {"published_mode_epoch",runtime.published_mode_epoch},
            {"publication_ready",runtime.publication_ready && runtime.published_mode_epoch==runtime.capture_mode_epoch.load(std::memory_order_acquire)},
            {"activity_generation",runtime.activity_generation.load(std::memory_order_acquire)},
            {"active",runtime.active.load(std::memory_order_acquire)},
            {"failure_code",runtime.lanes->failure.load(std::memory_order_acquire)},
            {"captured_prefix_lag_records",reserved-runtime.processed_ticket},
            {"publication_lag_records",runtime.processed_ticket-runtime.published_ticket},
            {"published_event_sequence",runtime.published_sequence},{"delivered_event_sequence",runtime.delivered_sequence},
            {"read_prefix_lag_events",runtime.published_sequence>=runtime.delivered_sequence ? runtime.published_sequence-runtime.delivered_sequence : 0}};
        if(timing_state.enabled.load(std::memory_order_relaxed))
            state["replay_work"]=runtime.replay_work.report();
        state["sampling"]={{"version",1},{"plan_available",runtime.sampling_plan!=nullptr},
            {"attempts",runtime.sampling_attempts},{"serial",std::to_string(runtime.sampling_serial)},
            {"request",std::to_string(runtime.sample_request)},{"completed_request",std::to_string(runtime.completed_sample_request)},
            {"retry_reason",runtime.sampling_retry_reason},
            {"kind",runtime.sample_kind.empty()?"none":runtime.sample_kind},
            {"cutoff_pending",runtime.sampling_cut_pending},
            {"cutoff_ticket",runtime.sampling_cut_pending?nlohmann::json(std::to_string(runtime.sampling_cut_header.ticket)):nlohmann::json(nullptr)},
            {"cutoff_ready",runtime.sampling_cut_pending&&runtime.sample_request==runtime.sampling_cut_header.publication_request
                &&runtime.sample_kind==runtime.sampling_cut_kind&&runtime.sampling_cut_header.mode_epoch==runtime.capture_mode_epoch.load(std::memory_order_acquire)
                &&runtime.sampling_cut_paused==runtime.capture_paused.load(std::memory_order_acquire)
                &&sampling_replay_prefix_ready(runtime,runtime.sampling_cut_header.ticket,true)}};
        // Send the independent receipt only for the exception to raw closure.
        // Neither a callback receipt nor a terminal request can create it.
        const auto& point=runtime.published_checkpoint;
        if(runtime.published_ticket>runtime.closed_ticket && runtime.publication_ready
                && point.kind && point.request==runtime.completed_sample_request
                && runtime.completed_sample_token==runtime.published_token) {
            state["sampling"]["published_checkpoint"]={{"kind",point.kind},
                {"ticket",std::to_string(runtime.published_ticket)},{"request",std::to_string(point.request)},
                {"serial",std::to_string(point.serial)},{"mode_epoch",runtime.published_mode_epoch},
                {"queue_epoch",runtime.queue_epoch}};
        }
        state["event_queue_memory"]=queue_memory_json(*runtime.lanes);
        state["queue_failure"]=queue_failure_json(*runtime.lanes);
        append_retention_diagnostics(state,runtime);
        state["batch_fallback_reasons"]={{"unsupported_plan",runtime.replay_fallbacks[1]},{"methods_unavailable",runtime.replay_fallbacks[2]},
            {"argument_contract",runtime.replay_fallbacks[3]},{"missing_root",runtime.replay_fallbacks[4]},{"parent_or_nested",runtime.replay_fallbacks[5]},
            {"concurrent",runtime.replay_fallbacks[6]},{"cold_or_publication",runtime.replay_fallbacks[7]}};
        state["batch_public_record_materializations"]=nullptr;
        if(JS_IsFunction(runtime.context,runtime.materialization_count)){
            auto* c=runtime.context;auto count=JS_Call(c,runtime.materialization_count,JS_UNDEFINED,0,nullptr);double value=0;
            if(!JS_IsException(count)&&JS_IsNumber(count)&&JS_ToFloat64(c,&value,count)==0&&std::isfinite(value)&&value>=0&&value<=9007199254740991.0&&std::floor(value)==value)state["batch_public_record_materializations"]=static_cast<std::uint64_t>(value);
            else if(JS_IsException(count)){auto ignored=JS_GetException(c);JS_FreeValue(c,ignored);}
            JS_FreeValue(c,count);
        }
        const bool age=timing_state.enabled.load(std::memory_order_relaxed);
        const auto frequency=arkdps::platform::frequency();
        state["queue_age_available"]=age;
        state["queue_age_qpc_frequency"]=frequency;
        // Retry replies can omit native_timing. Keep these measurements in
        // async_capture on the same one-second snapshot cadence as successes.
        if(age&&diagnostic_snapshot) {
            const auto work=[](const Runtime::SamplingWork& w) {
                return nlohmann::json{{"attempts",w.attempts},{"total_qpc",w.total_qpc},{"max_qpc",w.max_qpc}};
            };
            state["sampling"]["attempt_timing"]={{"version",1},{"qpc_frequency",frequency},
                {"cold",work(runtime.sampling_cold_work)},{"non_cold",work(runtime.sampling_non_cold_work)}};
            state["sampling"]["publication_work"]={{"version",1},{"worker_first",runtime.worker_first_requests},
                {"grants",runtime.producer_grants},{"records",runtime.producer_records},{"cold",runtime.producer_cold_records},
                {"graph_installs",runtime.publication_graph_installs},{"graph_updates",runtime.publication_graph_updates}};
        }
        state["lane_metrics"]=nlohmann::json::array();
        // Only requested diagnostic snapshots are consumed as timer
        // observations. Keep live pressure and publication state on every
        // reply. Never return a skipped table as an empty measurement.
        if(!diagnostic_snapshot)
            state["callback_timing"]={{"available",false},{"reason","not_requested"}};
        else
            state["callback_timing"]={{"enabled",age},{"selection","xorshift_block_1_in_128"},
                {"includes_first_touch",false},{"includes_original_function",false},
                {"scope","after_sampling_decision_through_capture_enqueue"},
                {"includes_identity_lookup",true},{"includes_metrics_recording",false},
                {"sample_sums_are_not_extrapolated",true},{"qpc_frequency",frequency},
                {"samples",nlohmann::json::array()}};
        for (unsigned index=0;index<capture::lane_count;++index) {
            auto& lane=*runtime.lanes->lanes[index];
            const auto owner=lane.owner.load(std::memory_order_acquire);
            if (!owner || owner==UINT32_MAX) continue;
            const auto snapshot=capture::lane_metric_snapshot(lane,age,age ? ticks_now() : 0);
            auto optional=[](std::optional<std::uint64_t> value) { return value ? nlohmann::json(*value) : nlohmann::json(); };
            nlohmann::json row{{"lane",index},{"captured_records",snapshot.submitted},{"consumed_records",snapshot.consumed},
                {"captured_bytes",snapshot.submitted_bytes},{"consumed_bytes",snapshot.consumed_bytes},
                {"counter_snapshot_consistent",snapshot.consistent},
                {"resident_records_approx",optional(snapshot.resident_records)},
                {"resident_bytes_approx",optional(snapshot.resident_bytes)},
                {"thread_id",snapshot.thread_id},{"thread_birth",std::to_string(snapshot.thread_birth)},
                {"lane_generation",snapshot.generation},{"capture_uncertain_records",snapshot.uncertain_records},
                {"ordinary_cold_edges",snapshot.ordinary_cold_edges},
                {"planned_span_edges",snapshot.planned_span_edges},{"planned_span_records",snapshot.planned_span_records},
                {"planned_timing_samples",snapshot.planned_timing_samples},
                {"peak_resident_records",snapshot.peak_records},{"peak_resident_bytes",snapshot.peak_bytes},
                {"queue_age_available",snapshot.age_available},{"age_sample_count",snapshot.age_samples},
                {"last_capture_to_replay_qpc",optional(snapshot.last_age)},
                {"maximum_capture_to_replay_qpc",optional(snapshot.maximum_age)},
                {"observed_pending_age_lower_bound_qpc",optional(snapshot.observed_pending_age)}};
            if(age&&diagnostic_snapshot) {
                const auto sample=runtime.callback_timings.publications[index].snapshot(snapshot.generation);
                if(sample)row["publication_snapshots"]={{"count",sample->samples},{"total_qpc",sample->ticks},
                    {"max_qpc",sample->maximum},{"draws",sample->snapshots},{"draw_qpc",sample->snapshot_ticks}};
                for(unsigned hook=0;hook<runtime.hooks.size() && hook<capture::timing_hooks;++hook)
                    for(unsigned edge=0;edge<2;++edge) {
                        const auto read=runtime.callback_timings.system_cell(index,hook,edge!=0).snapshot(snapshot.generation);
                        if(read) {
                            auto& group=state["callback_timing"]["system_reads"];
                            if(group.is_null())group={{"version",2},{"selection","xorshift_block_disjoint_1_in_64"},
                                {"samples",nlohmann::json::array()}};
                            group["samples"].push_back({{"lane",index},{"lane_generation",snapshot.generation},
                                {"hook_id",hook},{"hook",runtime.hooks[hook]->timing_name},{"edge",edge?"leave":"entry"},
                                {"callback_count",read->callback_count},{"read_count",read->read_count},
                                {"read_qpc",read->read_qpc},{"snapshot_qpc",read->snapshot_qpc},
                                {"query_count",read->query_count},{"query_pages",read->query_pages},
                                {"query_accepted",read->query_accepted},{"query_qpc",read->query_qpc}});
                        }
                        const auto sample=runtime.callback_timings.cell(index,hook,edge!=0).snapshot(snapshot.generation);
                        if(!sample)continue;
                        state["callback_timing"]["samples"].push_back({{"lane",index},{"lane_generation",sample->generation},
                            {"hook_id",hook},{"hook",runtime.hooks[hook]->timing_name},{"edge",edge?"leave":"entry"},
                            {"sample_count",sample->samples},{"sample_sum_qpc",sample->ticks},{"sample_max_qpc",sample->maximum},
                            {"sample_native_reads",sample->reads},{"sample_native_read_bytes",sample->read_bytes},
                            {"sample_snapshot_count",sample->snapshots},{"sample_snapshot_sum_qpc",sample->snapshot_ticks},
                            {"sample_enqueued_bytes",sample->enqueued_bytes},{"sample_drops",sample->drops}});
                    }
            }
            state["lane_metrics"].push_back(std::move(row));
        }
        return state;
    };
    if (operation=="ack") {
        const auto sequence=arkdps::capture::plan_uint(command.at("sequence"),UINT64_MAX);
        if (sequence>runtime.delivered_sequence) throw std::runtime_error("native ACK exceeds delivered event prefix");
        if (runtime.queue_epoch>1 && sequence<=runtime.sequence_floor)
            throw std::runtime_error("native ACK is below the current queue epoch");
    }
    const bool publication_operation=operation=="mark" || operation=="read" || operation=="terminal_read" || operation=="ack";
    if (operation=="mark" && !command.contains("sampling")) {
        if(runtime.sampling_plan)throw std::runtime_error("native mark requires a sampling transaction");
        // Providers without the sampling capability retain their original
        // callback admission contract. A retry is a new request, including a
        // new cold candidate; it cannot reuse an exhausted callback claim.
        const auto terminal_ready=[&]() noexcept {return terminal_fence_current(runtime);};
        const auto deadline=std::chrono::steady_clock::now()+std::chrono::milliseconds(100);
        const auto waiting=[&]() {return !terminal_ready() && (runtime.published_ticket<legacy_minimum
            ||runtime.published_mode_epoch!=runtime.capture_mode_epoch.load(std::memory_order_acquire));};
        while(waiting() && std::chrono::steady_clock::now()<deadline) {
            const bool more=drain_captures();
            if(!runtime.fatal.empty())throw std::runtime_error(runtime.fatal);
            if(!more && waiting())arkdps::platform::pause_worker();
        }
        if(waiting())return nlohmann::json{{"retry",true},{"error",nullptr},{"stopped",false},
            {"events",nlohmann::json::array()},{"hp_context",nlohmann::json::array()},
            {"mark_retry_reason","native_fresh_publication_not_ready"},{"native_async_capture",async_state()}}.dump();
    } else if (operation=="mark") {
        const auto sampling=command.at("sampling").get<std::string>();
        if(sampling!="fresh" && sampling!="confirm" && sampling!="terminal")throw std::runtime_error("invalid sampling transaction operation");
        auto retained=[&](const std::string& token,bool opening_only=false) {
            const auto query=nlohmann::json{{"operation","mark"},{"sampling","receipt"},{"publication_token",token}}.dump();
            auto* c=runtime.context;auto arg=JS_ParseJSON(c,query.data(),query.size(),"sampling-token.json");
            std::array<JSValue,3> arguments{{arg,JS_TRUE,JS_TRUE}};
            runtime.replay_active=true;
            auto answer=JS_Call(c,runtime.publication_request,JS_UNDEFINED,opening_only?3:1,arguments.data());
            runtime.replay_active=false;JS_FreeValue(c,arg);
            if(JS_IsException(answer))throw std::runtime_error(exception(c));
            auto encoded=JS_JSONStringify(c,answer,JS_UNDEFINED,JS_UNDEFINED);JS_FreeValue(c,answer);
            if(JS_IsException(encoded))throw std::runtime_error(exception(c));
            const auto wire=string(c,encoded);JS_FreeValue(c,encoded);return nlohmann::json::parse(wire);
        };
        if(sampling=="confirm") {
            if(!command.contains("publication_token") || !command.at("publication_token").is_string())throw std::runtime_error("confirmation requires publication token");
        }
        const auto terminal_point=[&](const std::string& token) {
            if(token.empty()||!terminal_fence_current(runtime))return false;
            const auto point=retained(token);
            if(point.value("retry",false)||!point.contains("terminal_boundary")||!point.at("terminal_boundary").is_object()
                    ||!point.contains("native_publication")||!point.at("native_publication").is_object())return false;
            const auto& fence=point.at("native_publication");
            // A valid current destroy fence cannot lend its authority to an
            // older battle's retained terminal certificate in the same mode.
            return fence.value("terminal_verified",false)&&fence.value("token",std::string())==token
                &&fence.value("closed_ticket",std::string())==std::to_string(runtime.terminal_fence.ticket)
                &&fence.value("activity_end",std::string())==std::to_string(runtime.terminal_fence.activity)
                &&point.value("native_capture_scope_mode_epoch",UINT64_MAX)==runtime.capture_mode_epoch.load(std::memory_order_acquire)
                &&terminal_fence_current(runtime);
        };
        std::uint64_t requested=0;
        if(command.contains("sample_request")) {
            const auto text=command.at("sample_request").get<std::string>();
            if(text.empty()||text.size()>20||text.find_first_not_of("0123456789")!=std::string::npos || (text.size()>1&&text[0]=='0'))
                throw std::runtime_error("invalid sample request identity");
            requested=std::stoull(text);
            if(!requested || requested!=runtime.sample_request)throw std::runtime_error("sample request no longer active");
            if(runtime.sample_kind!=sampling || runtime.sample_mode_epoch!=runtime.capture_mode_epoch.load(std::memory_order_acquire)
                    || (sampling=="confirm" && runtime.sample_opening_token!=command.at("publication_token").get<std::string>()))
                throw std::runtime_error("sample request transaction binding changed");
        }
        // A continuation is authorized by the exact already-admitted request,
        // kind, mode and opening-token tuple above. Its old certificate may
        // have been evicted while replay catches up. A new confirm still needs
        // a retained opening certificate and cannot borrow an arbitrary token.
        if(sampling=="confirm"&&!requested) {
            const auto& token=command.at("publication_token");
            const auto opening=retained(token.get<std::string>(),true);
            if(opening.value("retry",false))return opening.dump();
            if(opening.at("retained_opening")!=token)throw std::runtime_error("opening publication mismatch");
        }
        // Reuse only an independently verified terminal point. No new request,
        // hook ticket, clock or terminal certificate is manufactured here.
        const bool terminal_fast=sampling=="terminal"&&terminal_point(runtime.published_token);
        if(terminal_fast) {
            command["sampling"]="receipt";command["publication_token"]=runtime.published_token;
        } else {
        if(!requested) {
            requested=runtime.lanes->request_serial.fetch_add(1,std::memory_order_acq_rel)+1;
            if(!requested)throw std::runtime_error("sample request identity exhausted");
            runtime.sample_request=requested;runtime.sample_kind=sampling;
            runtime.sample_mode_epoch=runtime.capture_mode_epoch.load(std::memory_order_acquire);
            runtime.sample_opening_token=sampling=="confirm"?command.at("publication_token").get<std::string>():std::string();
            const auto reserved=runtime.lanes->reserved.load(std::memory_order_acquire);
            if(reserved==UINT64_MAX)throw std::runtime_error("native capture ticket exhausted");
            runtime.lanes->pending_publication.store(0,std::memory_order_release);
            runtime.lanes->minimum_publication_ticket.store(reserved+1,std::memory_order_release);
            // The independent sampler gets the first opportunity. A terminal
            // fence still requires the original destroy observation.
            if(sampling!="terminal")++runtime.worker_first_requests;
            runtime.lanes->worker_publication.store(sampling=="terminal"?0:requested,std::memory_order_release);
            runtime.lanes->pending_publication.store(requested,std::memory_order_release);
        }
        const auto mode=runtime.capture_mode_epoch.load(std::memory_order_acquire);
        const auto deadline=std::chrono::steady_clock::now()+std::chrono::milliseconds(100);
        // Local to this admitted request. An empty projection can persist
        // across scene changes. Always try the initial observation and its
        // first cold retry, then bound only repeated idle cold projections.
        std::chrono::steady_clock::time_point retry_after{};
        std::uint64_t retry_activity=0;
        const auto complete=[&] {return runtime.completed_sample_request==requested&&runtime.published_mode_epoch==mode
            &&(sampling!="terminal"||terminal_point(runtime.completed_sample_token));};
        const auto allow_producer=[&] {
            if(sampling=="terminal" || runtime.sampling_cut_pending)return;
            auto held=requested;
            if(runtime.lanes->worker_publication.compare_exchange_strong(held,0,std::memory_order_acq_rel))
                ++runtime.producer_grants;
        };
        unsigned collisions=0;
        while (!complete() && std::chrono::steady_clock::now()<deadline) {
            // This request owns the publication attempt below. The idle
            // worker still publishes completed frozen cuts between requests.
            const bool more=drain_captures(false);
            if(!runtime.fatal.empty())throw std::runtime_error(runtime.fatal);
            if(queue_recovery_pending(runtime))return queue_recovery_retry(runtime);
            if(sampling=="terminal"&&terminal_point(runtime.published_token)) {
                runtime.completed_sample_request=requested;runtime.completed_sample_token=runtime.published_token;
                auto pending=requested;runtime.lanes->pending_publication.compare_exchange_strong(pending,0,std::memory_order_acq_rel);
                break;
            }
            if(complete())break;
            // An open battle is not a terminal observation. Only the actual
            // destroy fence can admit terminal capture, independently of hooks.
            const auto cut=sampling_replay_limit(runtime);
            // A held cut already owns its native quiet bracket. Use the
            // idle worker's exact readiness proof here, including the full
            // replay-stack check and the stricter terminal close requirement.
            const bool can_sample=cut==UINT64_MAX||sampling_replay_prefix_ready(runtime,cut,true);
            try {
                if(can_sample&&(sampling!="terminal"||terminal_fence_current(runtime))) {
                    // Backoff only follows a fresh, independently bracketed
                    // projection refusal. A trailing raw close can persist
                    // indefinitely after a filtered observer has returned.
                    const bool idle_cold=sampling=="fresh"&&!more&&cut==UINT64_MAX
                        &&runtime.processed_ticket==runtime.lanes->reserved.load(std::memory_order_acquire)
                        &&runtime.active.load(std::memory_order_acquire)==0
                        &&capture::cold_publication_required(requested,runtime.cold_publication_request.load(std::memory_order_acquire));
                    const auto activity=idle_cold?runtime.activity_generation.load(std::memory_order_acquire):0;
                    if(!idle_cold||activity!=retry_activity||std::chrono::steady_clock::now()>=retry_after) {
                        if(sample_checkpoint(runtime,requested)&&complete())break;
                        // Continuous activity may prevent an independent quiet
                        // bracket. Reopen the original bounded callback path
                        // without minting another request or resetting claims.
                        const auto& reason=runtime.sampling_retry_reason;
                        if(reason=="sampling_callback_active" || reason=="sampling_native_activity_changed"
                                || reason=="sampling_terminal_activity_changed") {
                            if(++collisions==2)allow_producer();
                        } else collisions=0;
                        retry_after={};
                        if(idle_cold&&runtime.sampling_retry_reason=="sampling_projection_not_ready") {
                            // A new frame can appear without hook traffic. Keep
                            // probing it within the original deadline. Drain and
                            // detect renewed activity on every ordinary poll.
                            retry_activity=activity;
                            retry_after=std::chrono::steady_clock::now()+std::chrono::milliseconds(25);
                        }
                    }
                }
            }
            catch(const std::exception& error) {
                if(queue_recovery_pending(runtime))return queue_recovery_retry(runtime);
                runtime.lanes->poison(capture::LaneFault::publication_failure);fail(error.what());throw;
            }
            // A staged cut can make the next committed record temporarily
            // ineligible. Only yield while there is no runnable prefix.
            if(!more||runtime.processed_ticket>=sampling_replay_limit(runtime))arkdps::platform::pause_worker();
        }
        if(!complete()) {
            // Also cover repeated projection refusal or a slow worker. A
            // held cut remains exclusive across timeouts and continuations.
            allow_producer();
            return nlohmann::json{{"retry",true},{"error",nullptr},{"stopped",false},
                {"events",nlohmann::json::array()},{"hp_context",nlohmann::json::array()},
                {"native_sample_request",std::to_string(requested)},
                {"active",runtime.active.load(std::memory_order_acquire)},{"active_hooks",nlohmann::json::array()},
                {"mark_retry_reason","native_fresh_publication_not_ready"},{"native_async_capture",async_state()}}.dump();
        }
        command["sampling"]="receipt";command["publication_token"]=runtime.completed_sample_token;
        command["sample_request"]=std::to_string(requested);
        }
    }
    JS_UpdateStackTop(runtime.runtime);
    const auto journal_command=command.dump();
    JSValue argument=publication_operation ? JS_ParseJSON(runtime.context,journal_command.data(),journal_command.size(),"native-command.json")
                                          : JS_NewStringLen(runtime.context,json.data(),json.size());
    if (JS_IsException(argument)) throw std::runtime_error(exception(runtime.context));
    // Publication requests are pure journal operations. C++ primitives must
    // reject live access even when a script catches the resulting exception.
    runtime.replay_active=publication_operation;
    const bool read_operation=operation=="read"||operation=="terminal_read";
    std::array<JSValue,2> arguments{{argument,JS_TRUE}};
    // A receipt mark is immediately serialized on this worker, just like
    // a read. The second argument is private and is never read from the host.
    const bool wire=read_operation || (publication_operation && operation=="mark" && command.contains("sample_request"));
    auto value=JS_Call(runtime.context,publication_operation ? runtime.publication_request : runtime.dispatch,
                       JS_UNDEFINED,wire?2:1,arguments.data());
    runtime.replay_active=false;
    JS_FreeValue(runtime.context,argument);
    if (JS_IsException(value)) throw std::runtime_error(exception(runtime.context));
    if (runtime.lanes->failure.load(std::memory_order_acquire)) {
        JS_FreeValue(runtime.context,value); drain_captures();
        throw std::runtime_error("native journal violated owned memory boundary");
    }
    JSValue serialized=publication_operation ? JS_JSONStringify(runtime.context,value,JS_UNDEFINED,JS_UNDEFINED) : JS_DupValue(runtime.context,value);
    JS_FreeValue(runtime.context,value);
    if (JS_IsException(serialized)) throw std::runtime_error(exception(runtime.context));
    std::string encoded;
    try { encoded=string(runtime.context,serialized); } catch (...) { JS_FreeValue(runtime.context,serialized); throw; }
    JS_FreeValue(runtime.context,serialized);
    auto response=nlohmann::json::parse(encoded);
    if (publication_operation && response.is_object() && (response.value("native_publication_failure",false)
        || !response.value("error",nlohmann::json()).is_null())) {
        remember_publication_failure(runtime,response,3);
        runtime.lanes->poison(capture::LaneFault::publication_failure);
        drain_captures();
        throw std::runtime_error("native capture failed: code="+std::to_string(runtime.lanes->failure.load()));
    }

    if (!response.is_object()) throw std::runtime_error("native worker reply must be an object");
#ifdef __ANDROID__
    if(with_presence)observe_android_presence(runtime,response);
#endif
    // JSONStringify already produced a complete object. Extend its bytes once
    // for ordinary reads. Keep the native validation of the parsed event
    // sequence below and the existing replacement rules for reserved fields.
    const bool extend_read=read_operation&&!response.empty()&&!response.contains("native_async_capture")
        &&!response.contains("native_quiet_boundary_version")&&!response.contains("native_deferred_callbacks");
    if (extend_read) {
        encoded.pop_back();
        encoded += ",\"native_async_capture\":";
        encoded += async_state().dump();
        encoded += '}';
    } else {
        response.erase("native_quiet_boundary_version"); response.erase("native_deferred_callbacks");
        response["native_async_capture"]=async_state();
    }
    if(operation=="mark" && command.contains("sample_request"))response["native_sample_request"]=command.at("sample_request");
    if ((operation=="read" || operation=="terminal_read") && response.value("error",nlohmann::json()).is_null()
               && !response.value("retry",false) && response.contains("events") && response.at("events").is_array()) {
        const auto after=arkdps::capture::plan_uint(command.at("after"),UINT64_MAX);
        const auto through=arkdps::capture::plan_uint(command.at("through"),UINT64_MAX);
        bool contiguous=through>=after && through-after==response.at("events").size();
        std::uint64_t sequence=after;
        for (const auto& event : response.at("events")) {
            if (!event.is_object() || !event.contains("sequence") || arkdps::capture::plan_uint(event.at("sequence"),UINT64_MAX)!=++sequence) contiguous=false;
        }
        if (contiguous) runtime.delivered_sequence=(std::max)(runtime.delivered_sequence,through);
    }
    if (operation=="ack" && response.value("error",nlohmann::json()).is_null() && response.contains("acknowledged")) {
        runtime.acknowledged_sequence=arkdps::capture::plan_uint(response.at("acknowledged"),9007199254740991ULL);
        retire_published_prefix(runtime);
    }
    if (stopping) { response["native_quiet"]=true; response["active"]=0; }
    if (diagnostic) {
        response["native_timing_control"]={{"version",1},{"enabled",timing_state.enabled.load()},
            {"callback_sampling",0},{"capture_timing_available",false}};
        if (diagnostic_snapshot) response["native_timing"]=timing_snapshot();
    }
    if (extend_read) return encoded;
    return response.dump();
}
void initialize(const std::string& source, std::uint32_t event_queue_memory_mib,bool frida,
                std::function<void()> worker_thread_started) {
    const auto lane_config=capture::CaptureLanes::budget_config(event_queue_memory_mib);
    auto& runtime=state();
    runtime.worker.start([source,lane_config,frida] {
        state().lanes=std::make_unique<capture::CaptureLanes>(lane_config);
        state().replay_reads=std::make_unique<capture::Snapshot>();
        state().ingress.store(state().lanes.get(),std::memory_order_release);
        initialize_on_worker(source,frida);
    },[] {sample_retention_on_worker(state());return drain_captures();},std::move(worker_thread_started));
    runtime.worker.wait_initialized();
}
// The server has stopped dispatching jobs. Neither a failed producer nor a
// detached script can grant a quiet receipt. Both must still release storage.
static void dispose_frida_worker() noexcept {
    auto& r=state();
    if (auto* c=r.context) {
        JS_UpdateStackTop(r.runtime);
        if (owned_js::binding_slot()) owned_js::end();
        for (auto& lane:r.receivers) for (auto& call:lane) JS_FreeValue(c,call.receiver);
        for (auto& hook:r.hooks) {
            for (auto value:{hook->callbacks,hook->direct_entry,hook->direct_leave,
                             hook->direct_contract,hook->buff_leaf}) JS_FreeValue(c,value);
        }
        for (auto value:{r.dispatch,r.prefix_projection,r.queue_reset,r.publication_publish,
                         r.publication_request,r.mode_state,r.mode_install,r.graph_retire,
                         r.sampling_dispatch,r.sampling_record,r.certified_replay_error,
                         r.replay_dispatch,r.replay_batch,r.batch_advance,r.resource_abort,
                         r.retention_diagnostics,r.publication_retire,r.materialization_count})
            JS_FreeValue(c,value);
        JS_FreeContext(c);
    }
    if (r.runtime) JS_FreeRuntime(r.runtime);
    owned_js::retire_binding();
    for (const auto& allocation:r.allocations)
        arkdps::platform::release(reinterpret_cast<void*>(allocation.base));
}
void retire_frida() {
    FridaCall::seal();
    auto*& owner=runtime_owner();
    if (!owner) return;
    owner->worker.close(dispose_frida_worker);
    timing_state.enabled.store(false,std::memory_order_relaxed);
    delete owner;
    owner=nullptr;
    FridaCall::mark_retired();
}
std::string readiness() {
    return state().worker.submit([] { return readiness_on_worker(); });
}
std::string capture_recovery_state() {
    return state().worker.submit([] {
        const auto& runtime=state();
        const bool pending=queue_recovery_pending(runtime);
        const bool healthy=runtime.initialized && runtime.fatal.empty() && !runtime.stopping.load()
            && !runtime.lanes->terminal_failure.load(std::memory_order_acquire)
            && (!runtime.lanes->failure.load(std::memory_order_acquire) || pending);
        return nlohmann::json{{"healthy",healthy},{"acknowledged",runtime.acknowledged_sequence},
            {"delivered",runtime.delivered_sequence},{"queue_epoch",runtime.queue_epoch},
            {"sequence_floor",runtime.sequence_floor},{"queue_recovery_pending",pending}}.dump();
    });
}
std::string queue_failure_diagnostic() {
    return state().worker.submit([] {
        auto& runtime=state();
        return runtime.lanes ? queue_failure_json(*runtime.lanes).dump() : std::string("null");
    });
}
std::string publication_failure_diagnostic() {
    return state().worker.submit([] {
        auto& runtime=state();
        return runtime.lanes&&runtime.lanes->failure.load(std::memory_order_acquire)==
            static_cast<unsigned>(capture::LaneFault::publication_failure)
            ?runtime.publication_failure.dump():std::string("null");
    });
}
std::string runtime_failure_diagnostic() {
    return state().worker.submit([] {
        auto& runtime=state();auto diagnostic=runtime.runtime_failure;append_reset_failure(diagnostic,runtime);
        const auto terminal=runtime.lanes?runtime.lanes->terminal_failure.load(std::memory_order_acquire):0;
        // Preserve the original cause while exposing a later terminal fault.
        if(diagnostic.is_object()&&terminal)diagnostic["terminal_failure_code"]=terminal;
        return diagnostic.dump();
    });
}
std::string request(const std::string& json) {
    if (json.size()>8*max_read) throw std::runtime_error("request too large");
    auto command=nlohmann::json::parse(json,[](int depth,nlohmann::json::parse_event_t,nlohmann::json&) {
        if (depth>64) throw std::runtime_error("request nesting exceeds limit");
        return true;
    });
    std::uint64_t legacy_minimum=0;
    if(command.value("operation",std::string())=="mark" && !command.contains("sampling")) {
        if(state().sampling_plan)throw std::runtime_error("native mark requires a sampling transaction");
        // Register legacy publication before queuing behind replay work, so a
        // producer arriving during that work still captures this request.
        auto* lanes=state().ingress.load(std::memory_order_acquire);
        if(!lanes)throw std::runtime_error("native capture not initialized");
        const auto reserved=lanes->reserved.load(std::memory_order_acquire);
        if(reserved==UINT64_MAX)throw std::runtime_error("native capture ticket exhausted");
        legacy_minimum=reserved+1;
        lanes->minimum_publication_ticket.store(legacy_minimum,std::memory_order_release);
        const auto revision=lanes->request_serial.fetch_add(1,std::memory_order_acq_rel)+1;
        if(!revision)throw std::runtime_error("sample request identity exhausted");
        lanes->publication_attempts.store(0,std::memory_order_release);
        lanes->pending_publication.store(revision,std::memory_order_release);
    }
    const auto operation=command.value("operation",std::string());
    return state().worker.submit([json,legacy_minimum,operation] {
        try { return request_on_worker(json,legacy_minimum); }
        catch (...) {
            if (operation!="stop" && operation!="queue_reset" && queue_recovery_pending(state()))
                return queue_recovery_retry(state());
            throw;
        }
    });
}
std::uint64_t timing_begin() noexcept {
    return timing_state.enabled.load(std::memory_order_relaxed) ? ticks_now() : 0;
}
void timing_transport(unsigned phase, std::uint64_t start, std::size_t bytes) noexcept {
    if (!start || phase > 3) return;
    auto* thread = timing_slot();
    if (!thread) return;
    auto& c = thread->cells[timing_transport_base+phase];
    const auto elapsed = ticks_now()-start;
    c.revision.fetch_add(1, std::memory_order_acq_rel);
    timing_add(c.calls, 1); timing_add(c.samples, 1); timing_add(c.ticks, elapsed);
    timing_add(c.exclusive, elapsed); timing_add(c.bytes, bytes);
    c.maximum.store((std::max)(c.maximum.load(std::memory_order_relaxed),elapsed),std::memory_order_relaxed);
    c.revision.fetch_add(1, std::memory_order_acq_rel);
}
}

#ifndef __ANDROID__
// Self-owned ABI fixtures. They do not inspect or modify a game process.
extern "C" ARKDPS_EXPORT __attribute__((noinline)) std::uint64_t ArkDpsTestInteger(
    std::uint64_t a,std::uint64_t b,std::uint64_t c,std::uint64_t d,std::uint64_t e,std::uint64_t f,
    std::uint64_t g,std::uint64_t h,std::uint64_t i,std::uint64_t j,std::uint64_t k,std::uint64_t l) {
    return a+2*b+3*c+4*d+5*e+6*f+7*g+8*h+9*i+10*j+11*k+12*l;
}
extern "C" ARKDPS_EXPORT __attribute__((noinline)) std::uint64_t ArkDpsTestFullArguments(
    std::uint64_t a,std::uint64_t b,std::uint64_t c,std::uint64_t d,std::uint64_t e,std::uint64_t f,
    std::uint64_t g,std::uint64_t h,std::uint64_t i,std::uint64_t j,std::uint64_t k,std::uint64_t l,
    std::uint64_t m,std::uint64_t n,std::uint64_t o,std::uint64_t p) {
    return a^b^c^d^e^f^g^h^i^j^k^l^m^n^o^p;
}
extern "C" ARKDPS_EXPORT __attribute__((noinline)) double ArkDpsTestFloat(double a,double b,double c,double d,double e) {
    return a+2*b+3*c+4*d+5*e;
}
struct TestLarge { std::uint64_t a,b,c,d; };
extern "C" ARKDPS_EXPORT __attribute__((noinline)) TestLarge ArkDpsTestSret(std::uint64_t a,std::uint64_t b) {
    return {a,b,a+b,a^b};
}
extern "C" ARKDPS_EXPORT __attribute__((noinline)) std::uint64_t ArkDpsTestNested(std::uint64_t a) {
    return ArkDpsTestInteger(a,2,3,4,5,6,7,8,9,10,11,12)+a;
}
extern "C" ARKDPS_EXPORT __attribute__((noinline)) std::uint64_t ArkDpsTestSlow(std::uint64_t milliseconds) {
    Sleep(static_cast<DWORD>(milliseconds > 1000 ? 1000 : milliseconds));
    return milliseconds + 123;
}
extern "C" ARKDPS_EXPORT __attribute__((noinline)) std::uint64_t ArkDpsTestRecursive(std::uint64_t depth) {
    if(depth>512)return 0;
    if(!depth)return 1;
    std::uint64_t (*volatile next)(std::uint64_t)=ArkDpsTestRecursive;
    return next(depth-1)+depth;
}
#endif
