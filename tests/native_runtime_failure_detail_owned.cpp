// Diagnostic fault injection over actual engine drain/prepare/finalize and held
// bytes. No detour, game, IPC, business-result or FPS acceptance is claimed.
#include "../native_pc/native_event_runtime/engine.cpp"
#include <cassert>
#include <fstream>
#include <iostream>
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wreturn-type"
#define main unused_runtime_failure_hp_main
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
static unsigned queued_disables=0;
extern "C" MH_STATUS WINAPI MH_QueueDisableHook(LPVOID){++queued_disables;return MH_OK;}
extern "C" MH_STATUS WINAPI MH_ApplyQueued(){return MH_OK;}
extern "C" const char* WINAPI MH_StatusToString(MH_STATUS){return "owned diagnostic stub";}
static JSValue eval(JSContext* c,const std::string& text,const char* file="event-probe.js") {
    auto value=JS_Eval(c,text.data(),text.size(),file,JS_EVAL_TYPE_GLOBAL);
    if(JS_IsException(value))throw std::runtime_error(exception(c));
    return value;
}

static JSValue throw_owned_bad_alloc(JSContext*,JSValueConst,int,JSValueConst*) {throw std::bad_alloc();}
static JSValue poison_owned_replay(JSContext*,JSValueConst,int,JSValueConst*) {
    state().lanes->poison(LaneFault::live_replay_access);return JS_UNDEFINED;
}
static JSValue exhaust_owned_heap(JSContext* c,JSValueConst,int,JSValueConst*) {
    constexpr std::array<std::uint8_t,256> bytes{};
    JS_SetMemoryLimit(JS_GetRuntime(c),1);
    auto result=JS_NewArrayBufferCopy(c,bytes.data(),bytes.size());
    assert(JS_IsException(result));
    return result;
}
static JSValue return_exception_without_pending(JSContext* c,JSValueConst,int,JSValueConst*) {
    assert(!JS_HasException(c));
    return JS_EXCEPTION;
}
int main(int argc,char** argv) {
    const std::string mode=argc>1?argv[1]:"normal";
    const bool candidate_baseline=argc>2&&std::string_view(argv[2])=="candidate-baseline";
    if(mode=="parser") {
        const std::string good="native_replay_gap:v1,h=511,e=1,t=18446744073709551615,r=65535,p=65535,f=65535,g=16,m=1048576,k=0.31,q=1:1.2:999999";
        assert(runtime_replay_gap(good).is_object());
        assert(runtime_replay_gap("native capture failed: code=8; "+good,8).is_object());
        assert(runtime_replay_gap("native capture failed: code=8; "+good,6).is_null());
        std::vector<std::string> invalid={"PRIVATE/"+good,good+" PRIVATE",good+"\nsecret",good.substr(0,good.size()-1)+"X"};
        for(const auto& pair:std::vector<std::pair<std::string,std::string>>{{"h=511","h=512"},{"e=1","e=2"},{"18446744073709551615","18446744073709551616"},{"r=65535","r=65536"},{"p=65535","p=65536"},{"f=65535","f=-2"},{"g=16","g=0"},{"m=1048576","m=1048577"},{"k=0.31","k=32"},{"q=1:1.2:999999","q=3:1"},{"q=1:1.2:999999","q=1:0"},{"h=511","h=0511"},{"t=18446744073709551615","t=C:/private"}}) {
            auto text=good;text.replace(text.find(pair.first),pair.first.size(),pair.second);invalid.push_back(text);
        }
        for(const auto& text:invalid)assert(runtime_replay_gap(text).is_null());
        auto& diagnostic=state();diagnostic.drain_stage=6;diagnostic.drain_record_valid=true;
        diagnostic.drain_ticket=2;diagnostic.drain_hook=0;diagnostic.drain_edge=1;
        for(const auto& text:std::vector<std::string>{"native_replay_gap:v1,h=0,e=1,t=3,r=0,p=0,f=-1,g=1,m=0,k=30,q=0", "native_replay_gap:v1,h=1,e=1,t=2,r=0,p=0,f=-1,g=1,m=0,k=30,q=0", "native_replay_gap:v1,h=0,e=0,t=2,r=0,p=0,f=-1,g=1,m=0,k=30,q=0"}) {
            diagnostic.runtime_failure=nullptr;std::runtime_error error(text);remember_runtime_failure(diagnostic,&error);
            assert(diagnostic.runtime_failure.is_object()&&!diagnostic.runtime_failure.contains("replay_gap"));
        }
        std::cout<<Json({{"case",mode},{"invalid_rejected",invalid.size()},{"pass",true}}).dump()<<'\n';return 0;
    }
    const bool formatting_failure=mode=="throw_null"||mode=="throw_undefined"||mode=="stack_getter";
    const bool resource_failure=mode=="stack_overflow"||mode=="heap_oversize"||mode=="heap_no_headroom"||mode=="heap_prepare";
    const bool missing_pending=mode=="missing_pending";
    const bool fail_on_entry=formatting_failure||resource_failure||missing_pending;
    auto& r=state();r.runtime=JS_NewRuntime();r.context=JS_NewContext(r.runtime);auto* c=r.context;
    assert(JS_ArkDpsPrepareResourceErrors(c)==0);
    constexpr std::size_t product_heap_limit=512*1024*1024;
    JS_SetMemoryLimit(r.runtime,product_heap_limit);
    JS_SetMaxStackSize(r.runtime,256*1024);
    CaptureLanes::Config config;config.lane_queue={16,65536};config.spill={16,65536};
    r.lanes=std::make_unique<CaptureLanes>(config);r.initialized=true;
    owned::install(c,[]()noexcept{state().lanes->poison(LaneFault::replay_structure);});
    auto global=JS_GetGlobalObject(c);
    JS_SetPropertyStr(c,global,"__ownedBadAlloc",JS_NewCFunction(c,throw_owned_bad_alloc,"__ownedBadAlloc",0));
    JS_SetPropertyStr(c,global,"__ownedPoison",JS_NewCFunction(c,poison_owned_replay,"__ownedPoison",0));
    JS_SetPropertyStr(c,global,"__ownedExhaustHeap",JS_NewCFunction(c,exhaust_owned_heap,"__ownedExhaustHeap",0));
    JS_SetPropertyStr(c,global,"__ownedMissingPending",JS_NewCFunction(c,return_exception_without_pending,"__ownedMissingPending",0));
    JS_FreeValue(c,global);
    Memory memory;memory.initialize();auto hook=std::make_unique<Hook>();
    hook->capture_plan=plan(memory);r.configurations.intern(hook->capture_plan);
    hook->callbacks=eval(c,missing_pending?"({get onEnter(){return __ownedMissingPending();},onLeave(){}})":"({onEnter(){},onLeave(){}})");
    r.hooks.push_back(std::move(hook));
    std::string dispatch="(function(header,method,receiver){ ++globalThis.edges; ";
    if(mode=="bad_alloc")dispatch+="if(edges===2)__ownedBadAlloc(); ";
    if(mode=="unprintable_js")dispatch+="if(edges===2)throw {toString(){++globalThis.formatCalls; throw Error('PRIVATE_SECRET');}}; ";
    if(mode=="poison"||mode=="poison_gap")dispatch+="if(edges===2)__ownedPoison(); ";
    if(mode=="throw_null")dispatch+="throw null; ";
    if(mode=="throw_undefined")dispatch+="throw undefined; ";
    if(mode=="stack_getter")dispatch+="const error=Error('PRIVATE_ORIGINAL'); Object.defineProperty(error,'stack',{get(){++globalThis.formatCalls; throw TypeError('PRIVATE_STACK');}}); throw error; ";
    if(mode=="stack_overflow")dispatch+="function descend(){return 1+descend();} descend(); ";
    if(mode=="heap_oversize")dispatch+="new ArrayBuffer(8*1024*1024); ";
    if(mode=="heap_no_headroom")dispatch+="__ownedExhaustHeap(); ";
    dispatch+="return [{},edges===2?{}:null,";
    dispatch+=(mode=="gap"||mode=="poison_gap"?"edges!==2":"true");
    dispatch+=",(edges===2&&";dispatch+=(mode=="receiver"?"true":"false");
    dispatch+=")?null:(receiver||{}),";
    dispatch+=(mode=="receiver"?"undefined":"{checkpoint:3,field_id:17,count:2,metadata_read_size:24,codes:[4,5],frames:[[1,12],[2,34]]}");
    dispatch+="];})";
    JS_FreeValue(c,eval(c,"globalThis.edges=0;globalThis.formatCalls=0"));r.replay_dispatch=eval(c,dispatch);
    r.publication_publish=eval(c,"(()=>({retry:true}))");
    auto& lane=*r.lanes->lanes[0];lane.owner.store(GetCurrentThreadId());lane.birth.store(1);
    for(unsigned edge=0;edge<2;++edge) {
        capture_point(r.hooks[0]->capture_plan,memory,lane.snapshot,edge?Phase::leave:Phase::entry);
        RecordHeader h{};h.ticket=edge+1;h.invocation=1;h.phase=edge?Phase::leave:Phase::entry;h.args[0]=memory.root();h.arg_mask=1;
        h.depth=1;h.thread_id=GetCurrentThreadId();h.thread_birth=1;h.active=1;h.active_after=edge?0:1;h.closed_after=edge!=0;
        assert(r.lanes->publish(lane,h));r.lanes->reserved.store(h.ticket);
    }
    if(mode=="heap_oversize") {
        JSMemoryUsage usage{};JS_ComputeMemoryUsage(r.runtime,&usage);
        JS_SetMemoryLimit(r.runtime,usage.malloc_size+128*1024);
    }
    if(mode=="heap_prepare")JS_SetMemoryLimit(r.runtime,1);
    drain_captures_with_batch(false);
    const bool pending_after_drain=JS_HasException(c);
    if(pending_after_drain)JS_FreeValue(c,JS_GetException(c));
    JS_SetMemoryLimit(r.runtime,product_heap_limit);
    auto dispatch_count_value=eval(c,"globalThis.edges");
    int dispatch_count=0;assert(JS_ToInt32(c,&dispatch_count,dispatch_count_value)==0);
    JS_FreeValue(c,dispatch_count_value);
    auto format_calls_value=eval(c,"globalThis.formatCalls");
    int format_calls=0;assert(JS_ToInt32(c,&format_calls,format_calls_value)==0);
    JS_FreeValue(c,format_calls_value);
    assert(format_calls==(candidate_baseline&&(mode=="stack_getter"||mode=="unprintable_js")?1:0));
    if(mode=="normal") {
        assert(r.runtime_failure.is_null()&&r.fatal.empty()&&r.lanes->failure.load()==0);
        assert(r.processed_ticket==2&&r.closed_ticket==2);
    } else {
        assert(!r.fatal.empty()&&!r.lanes->enabled.load()&&queued_disables==1);
        const auto first=r.runtime_failure;assert(first.at("stage")==6);
        assert(first.at("record")==Json({{"ticket",fail_on_entry?"1":"2"},{"hook_id",0},{"edge",fail_on_entry?0:1}}));
        assert(first.at("json_exception_id")==0);
        if(!fail_on_entry) {
            assert(first.at("cause")== (mode=="unprintable_js"?3:1));
            if(mode=="bad_alloc"||mode=="unprintable_js")assert(first.at("exception_kind")== (mode=="bad_alloc"?1:2));
            else assert(!first.contains("exception_kind"));
        }
        const int expected_dispatches=(missing_pending||mode=="heap_prepare")?0:fail_on_entry?1:2;
        assert(dispatch_count==expected_dispatches);
        const bool secondary_exception=formatting_failure||mode=="unprintable_js"||mode=="heap_no_headroom"||mode=="heap_prepare";
        assert(pending_after_drain==(candidate_baseline&&secondary_exception));
        if(candidate_baseline&&secondary_exception) {
            assert(first.at("cause")==3&&first.at("exception_kind")==2&&first.at("script_lines").empty());
        }
        if(missing_pending) {
            assert(first.at("cause")==1&&!first.contains("exception_kind"));
        }
        if(mode=="stack_overflow"||mode=="heap_oversize") {
            assert(first.at("cause")==3&&!first.contains("exception_kind")&&!first.at("script_lines").empty());
            const char* resource=mode=="stack_overflow"?"stack overflow":"out of memory";
            assert(r.fatal.find(resource)!=std::string::npos);
        }
        if(mode=="poison"||mode=="poison_gap")assert(first.at("native_failure_code")==8);
        else assert(!first.contains("native_failure_code"));
        if(mode=="gap"||mode=="receiver"||mode=="poison_gap") {
            const auto& gap=first.at("replay_gap");assert(gap.at("ticket")=="2"&&gap.at("hook_id")==0&&gap.at("edge")==1);
            if(mode=="receiver"){assert(gap.at("codes")==Json::array({31}));assert(gap.at("frames").empty());}
            else {assert(gap.at("checkpoint")==3&&gap.at("field_id")==17&&gap.at("gap_count")==2&&gap.at("metadata_read_size")==24);
            assert(gap.at("codes")==Json::array({4,5}));assert(gap.at("frames")==Json::array({{1,12},{2,34}}));}
        } else assert(!first.contains("replay_gap"));
        assert(first.dump().find("PRIVATE")==std::string::npos);
        assert(r.processed_ticket==(fail_on_entry?0:1)&&r.closed_ticket==0&&r.published_ticket==0&&r.delivered_sequence==0);
        drain_captures_with_batch(false);std::runtime_error later("native capture failed: code=4");remember_runtime_failure(r,&later);
        assert(r.runtime_failure==first);
    }
    std::cout<<Json({{"case",mode},{"runtime_failure",r.runtime_failure},{"failure_code",r.lanes->failure.load()},
        {"processed",r.processed_ticket},{"closed",r.closed_ticket},{"published",r.published_ticket},{"delivered",r.delivered_sequence},
        {"queued_disables",queued_disables},{"dispatches",dispatch_count},{"formatter_calls",format_calls},
        {"pending_after_drain",pending_after_drain},
        {"out_of_memory_text",r.fatal.find("out of memory")!=std::string::npos},
        {"stack_overflow_text",r.fatal.find("stack overflow")!=std::string::npos},{"pass",true}}).dump()<<'\n';
}
