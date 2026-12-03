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
extern "C" MH_STATUS WINAPI MH_QueueDisableHook(LPVOID){return MH_OK;}
extern "C" MH_STATUS WINAPI MH_ApplyQueued(){return MH_OK;}
extern "C" const char* WINAPI MH_StatusToString(MH_STATUS){return "owned diagnostic stub";}
static JSValue eval(JSContext* c,const std::string& text,const char* file="event-probe.js") {
    auto value=JS_Eval(c,text.data(),text.size(),file,JS_EVAL_TYPE_GLOBAL);
    if(JS_IsException(value))throw std::runtime_error(exception(c));
    return value;
}
int main(int argc,char** argv) {
    const std::string mode=argc>1?argv[1]:"normal";
    auto& r=state();r.runtime=JS_NewRuntime();r.context=JS_NewContext(r.runtime);auto* c=r.context;
    assert(JS_ArkDpsPrepareResourceErrors(c)==0);
    CaptureLanes::Config config;config.lane_queue={16,65536};config.spill={16,65536};
    r.lanes=std::make_unique<CaptureLanes>(config);r.initialized=true;
    owned::install(c,[]()noexcept{state().lanes->poison(LaneFault::replay_structure);});
    assert(r.runtime_failure.is_null());
    Memory memory;memory.initialize();auto hook=std::make_unique<Hook>();
    hook->capture_plan=plan(memory);r.configurations.intern(hook->capture_plan);
    hook->callbacks=eval(c,"({onEnter(){},onLeave(){}})");r.hooks.push_back(std::move(hook));
    std::string dispatch="(function(header,method,receiver){\n ++globalThis.edges;\n ";
    if(mode=="js")dispatch+="if(edges===2)throw TypeError('PRIVATE_PLAYER_SECRET');\n ";
    dispatch+="return [{},edges===2?{}:null,true,receiver||{}];})";
    JS_FreeValue(c,eval(c,"globalThis.edges=0"));r.replay_dispatch=eval(c,dispatch);
    r.publication_publish=eval(c,mode=="json"?"(()=>({native_publication_failure:'PRIVATE_PLAYER_SECRET'}))":"(()=>({retry:true}))");
    auto& lane=*r.lanes->lanes[0];lane.owner.store(GetCurrentThreadId());lane.birth.store(1);
    for(unsigned edge=0;edge<2;++edge) {
        const auto phase=edge?Phase::leave:Phase::entry;
        capture_point(r.hooks[0]->capture_plan,memory,lane.snapshot,phase);
        RecordHeader h{};h.ticket=edge+1;h.invocation=1;h.phase=phase;h.args[0]=memory.root();h.arg_mask=1;
        h.depth=1;h.thread_id=GetCurrentThreadId();h.thread_birth=1;h.active=1;
        h.active_after=edge?0:1;h.closed_after=edge!=0;
        assert(r.lanes->publish(lane,h));r.lanes->reserved.store(h.ticket);
    }
    if(mode=="ingress")r.lanes->poison(LaneFault::replay_structure);
    drain_captures_with_batch(false);
    if(mode=="normal") {
        assert(r.runtime_failure.is_null()&&r.fatal.empty()&&r.lanes->failure.load()==0);
        assert(r.processed_ticket==2&&r.closed_ticket==2);
    } else {
        assert(!r.fatal.empty()&&r.lanes->failure.load()!=0&&!r.lanes->enabled.load());
        const auto first=r.runtime_failure;
        assert(first.at("stage")== (mode=="ingress"?1:6));
        assert(first.at("cause")== (mode=="json"?2:mode=="js"?3:1));
        assert(first.at("json_exception_id")== (mode=="json"?302:0));
        if(mode=="ingress")assert(first.at("record").is_null());
        else assert(first.at("record")==Json({{"ticket","2"},{"hook_id",0},{"edge",1}}));
        if(mode=="js")assert(first.at("script_lines")==Json::array({{{"source",1},{"line",3}}}));
        assert(first.dump().find("PRIVATE")==std::string::npos);
        assert(r.published_ticket==0&&r.delivered_sequence==0);
        const auto processed=r.processed_ticket;
        drain_captures_with_batch(false);
        std::runtime_error later("Error: later private\n at x (native-bridge.js:999)");
        r.drain_stage=10;remember_runtime_failure(r,&later);
        assert(r.runtime_failure==first&&r.processed_ticket==processed);
    }
    std::cout<<Json({{"case",mode},{"runtime_failure",r.runtime_failure},{"failure_code",r.lanes->failure.load()},
        {"processed",r.processed_ticket},{"closed",r.closed_ticket},{"published",r.published_ticket},
        {"delivered",r.delivered_sequence},{"pass",true}}).dump()<<'\n';
    return 0;
}
