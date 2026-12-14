// Run the actual C++ producer with an owned frame and owned entity data.
// No detours, assembly, reducer, IPC or attached process. Drain outside the timer.
#include "engine.cpp"
#include <cassert>
#include <iostream>
#ifdef NDEBUG
#error This fixture needs assertions
#endif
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
extern "C" const char* WINAPI MH_StatusToString(MH_STATUS){return "owned callback test";}

namespace {
CompiledPlan ordinary_plan(){
    const auto field=[](int id,const char* phase,const char* root) {
        return Json{{"field_id",id},{"phase",phase},{"role","body"},{"root",root},{"root_index",0},
                    {"pointer_offsets",Json::array()},{"offset",24},{"bytes",4},{"kind","bytes"},
                    {"guard_id",0},{"guard_side","none"},{"required",true}};
    };
    return compile_plan({{"schema_version",1},{"complete",true},{"address","0xa000"},{"profile","owned"},
        {"name","owned.non_hp"},{"abi","win64-gp"},{"arg_count",5},{"arg_mask",17},{"max_bytes",256},
        {"max_reads",8},{"globals",Json::array()},{"required_projections",Json::array()},
        {"fields",Json::array({field(1,"entry","arg"),field(2,"leave","entry_ref")})}},0xa000);
}

struct Fixture {
    Runtime& r=state();
    Memory data;
    EntryFrame entry{};
    ReturnFrame result{};
    std::array<std::uint64_t,17> stack{};
    Lane* lane=nullptr;
    std::uint64_t cursor=0;
    Fixture() {
        data.initialize();
        entry.rcx=data.root();entry.stack=reinterpret_cast<std::uintptr_t>(stack.data());
        stack[0]=0xfedcba9876543210ULL;stack[5]=0x1020304050607080ULL;result.rax=43;
        CaptureLanes::Config config;config.lane_queue={1024,512*1024};config.spill={1024,512*1024};
        r.lanes=std::make_unique<CaptureLanes>(config);r.lanes->enabled=true;
        lane=r.lanes->current();assert(lane && lane==r.lanes->lanes[0].get());
    }
    Hook& add(CompiledPlan plan) {
        auto hook=std::make_unique<Hook>();hook->timing_id=static_cast<unsigned>(r.hooks.size());
        hook->original=hook.get();hook->capture_plan=std::move(plan);
        r.configurations.intern(hook->capture_plan);r.hooks.push_back(std::move(hook));
        return *r.hooks.back();
    }
    void enter(Hook& h) {
        void* original=arkdps_on_enter(&h,&entry);
        assert(original==h.original && entry.return_target==1);
    }
    void leave() {auto value=arkdps_on_leave(&result,entry.return_target);assert(!value);}
    void quiet() const {
        assert(!r.active && !lane->depth && !r.lanes->failure && !r.lanes->terminal_failure);
        assert(cursor==r.lanes->reserved && cursor==lane->submitted.records && cursor==lane->consumed.records);
        assert(!r.lanes->next_ready(cursor+1));
    }
    void span_to(std::uint64_t limit,Hook& hp) {
        const auto ready=r.lanes->next_ready(cursor+1);
        assert(ready && ready->source==CaptureLanes::Source::planned_hp_span);
        const auto span=r.lanes->take_planned_hp_span(*ready,limit);
        assert(span && span->first_ticket==cursor+1 && span->last_ticket==limit && span->hook_id==hp.timing_id);
        assert(span->first_is_entry==(cursor%2==0));cursor=limit;
    }
    RecordHeader record(Hook& h,Phase phase) {
        const auto ready=r.lanes->next_ready(cursor+1);
        std::size_t size=0;
        assert(ready && pop_replay_record(*ready,size));
        const auto header=decode_replay_record_header(r.consume_buffer.data(),size,++cursor);
        assert(header.hook_id==h.timing_id && header.phase==phase && header.error==Error::ok);
        assert(header.thread_id==GetCurrentThreadId() && header.lane==0);
        assert(bool(header.captured_qpc)==timing_state.enabled.load());
        return header;
    }
    void check_body(const RecordHeader& h) const {
        assert(!h.planned_hp_omission && h.args[0]==data.root() && h.arg_mask==17 && h.args[4]==stack[5]);
        assert(h.return_address==stack[0] && (h.phase==Phase::entry || h.return_value==result.rax));
        assert(h.field_count==1 && h.segment_count==1 && h.byte_count==4);
        std::uint32_t uid=0;
        std::memcpy(&uid,r.consume_buffer.data()+sizeof(h)+sizeof(Segment)+sizeof(FieldState),4);
        assert(uid==73);
    }

    Json measure(Hook& h,bool timed,bool planned) {
        timing_state.enabled=timed;
        const unsigned batch=planned?2048:128, windows=64;
        const auto before=lane_metric_snapshot(*lane,timed,ticks_now());
        const auto generation=r.activity_generation.load();
        std::vector<std::uint64_t> ticks;
        for(unsigned round=0;round<windows+2;++round) {
            const auto end=cursor+2*batch;
            const auto begin=ticks_now();
            for(unsigned i=0;i<batch;++i) {enter(h);leave();}
            const auto elapsed=ticks_now()-begin;
            if(round>=2)ticks.push_back(elapsed);
            assert(r.lanes->reserved==end);
            while(cursor<end) {
                if(!planned) {
                    const auto e=record(h,Phase::entry);check_body(e);
                    const auto l=record(h,Phase::leave);check_body(l);
                    assert(l.invocation==e.ticket && l.closed_after);
                } else if(!timed)span_to(end,h);
                else {
                    const auto e=record(h,Phase::entry);
                    assert(e.planned_hp_omission && simple_planned_hp_edge(e));
                    assert(e.captured_qpc>=begin && e.captured_qpc<=begin+elapsed);
                    span_to(cursor+63,h);
                }
            }
            quiet();
        }
        const auto after=lane_metric_snapshot(*lane,timed,ticks_now());
        const auto edges=2*batch*(windows+2);
        const auto samples=timed && planned?edges/64:0;
        assert(after.planned_timing_samples-before.planned_timing_samples==samples);
        assert(after.planned_span_edges-before.planned_span_edges==(planned?edges-samples:0));
        assert(after.age_samples-before.age_samples==(planned?samples:timed?edges:0));
        assert(after.consistent && after.uncertain_records==before.uncertain_records);
        assert(r.activity_generation==generation+edges);
        Json row{{"batch_pairs",batch},{"window_ticks",ticks},{"checked_edges",edges},
                 {"age_samples",after.age_samples-before.age_samples},{"span_edges",after.planned_span_edges-before.planned_span_edges}};
        if(timed)for(bool leave:{false,true}) {
            const auto cell=r.callback_timings.cell(0,h.timing_id,leave).snapshot(lane->generation);
            assert(cell && cell->samples && !cell->drops);
            row[leave?"leave":"enter"]={{"samples",cell->samples},{"sampled_reads",cell->reads},
                                        {"sampled_read_bytes",cell->read_bytes}};
        }
        return row;
    }

    void verify_capacity(Hook& hp) {
        // Alternating setters prevent compression across pairs. With the span
        // ring full, all further boundaries must remain readable and ordered.
        auto policy=plan(data);policy.snapshot_hp=true;
        auto& other=add(std::move(policy));
        timing_state.enabled=false;
        const auto samples=lane->submitted.planned_timing_samples.load();
        for(unsigned i=0;i<PlannedHpSpanQueue::capacity;++i) {enter(i%2?other:hp);leave();}
        timing_state.enabled=true;
        for(unsigned i=0;i<33;++i) {enter(hp);leave();}
        for(unsigned i=0;i<PlannedHpSpanQueue::capacity;++i)span_to(cursor+2,i%2?other:hp);
        for(unsigned i=0;i<66;++i) {
            const auto h=record(hp,i%2?Phase::leave:Phase::entry);
            assert(simple_planned_hp_edge(h) && h.args[0]==data.root() && h.arg_mask==1);
        }
        assert(lane->submitted.planned_timing_samples==samples+2 && lane->planned_timing_phase==2);
        quiet();
    }
    void verify_receiver_reuse(Hook& hp,Hook& ordinary) {
        timing_state.enabled=false;
        // A previous ordinary method occupied the same slot, including a stack argument.
        enter(ordinary);leave();
        check_body(record(ordinary,Phase::entry));check_body(record(ordinary,Phase::leave));
        const auto check=[&](const RecordHeader& h) {
            assert(h.planned_hp_omission && h.arg_mask==1 && !h.return_address);
            assert(h.args[0]==data.root() && !h.checkpoint && !h.parent);
            for(unsigned i=1;i<h.args.size();++i)assert(!h.args[i]);
            assert(h.return_value==(h.phase==Phase::entry?0:result.rax));
        };
        // Force the timestamp on the closing edge only. The caller's register
        // has changed, and a late transport fallback must still own the opening.
        timing_state.enabled=true;
        lane->planned_timing_phase=63;
        enter(hp);entry.rcx=0;leave();entry.rcx=data.root();
        span_to(cursor+1,hp);
        const auto close=record(hp,Phase::leave);check(close);
        assert(simple_planned_hp_edge(close) && lane->planned_timing_phase==1);
        lane->planned_timing_phase=0;
        enter(hp);leave();
        check(record(hp,Phase::entry));span_to(cursor+1,hp);
        quiet();

        // Multi-argument plans still capture the stack argument on fallback.
        auto wide_policy=plan(data);wide_policy.snapshot_hp=true;
        wide_policy.plan->arg_count=5;wide_policy.plan->arg_mask=17;
        auto& wide=add(std::move(wide_policy));
        timing_state.enabled=false;
        enter(wide);++r.capture_mode_epoch;leave();
        span_to(cursor+1,wide);
        const auto change=record(wide,Phase::leave);
        assert(change.planned_hp_omission && change.arg_mask==17 && change.args[4]==stack[5]);
        assert(change.args[0]==data.root() && change.scope_mode_epoch!=change.mode_epoch);
        quiet();
    }
    void verify_fallbacks(Hook& hp,Hook& ordinary) {
        timing_state.enabled=false;
        // A live cut can see only the opening ticket. A nested HP must still capture.
        enter(hp);span_to(cursor+1,hp);
        const auto parent=cursor;
        enter(hp);leave();leave();
        for(auto phase:{Phase::entry,Phase::leave}) {
            const auto child=record(hp,phase);
            assert(child.parent==parent && child.depth==2 && !child.planned_hp_omission);
            assert(child.field_count && child.byte_count && child.return_address==stack[0]);
        }
        const auto close=record(hp,Phase::leave);
        assert(close.invocation==parent && close.planned_hp_omission && close.closed_after && !close.field_count);
        quiet();

        // Simulate the activity pin of a second callback on a different lane.
        pin_mode_entry(r.active,r.activity_generation,r.capture_mode_epoch);
        enter(hp);leave();
        r.activity_generation.fetch_add(1);r.active.fetch_sub(1);
        for(auto phase:{Phase::entry,Phase::leave}) {
            const auto concurrent=record(hp,phase);
            assert(concurrent.capture_concurrent && !concurrent.planned_hp_omission && concurrent.field_count);
        }
        quiet();

        // Switching mode inside the original call must retain a non-compressed leave.
        enter(hp);++r.capture_mode_epoch;leave();
        span_to(cursor+1,hp);
        const auto change=record(hp,Phase::leave);
        assert(change.planned_hp_omission && change.scope_mode_epoch!=change.mode_epoch && change.closed_after);
        quiet();

        auto dirty_policy=plan(data);dirty_policy.snapshot_hp=true;dirty_policy.hp_dirty=true;
        dirty_policy.plan->arg_count=2;dirty_policy.plan->arg_mask=3;
        auto& dirty=add(std::move(dirty_policy));
        for(unsigned attribute:{0,1}) {
            entry.rdx=attribute;enter(dirty);leave();
            for(auto phase:{Phase::entry,Phase::leave}) {
                const auto h=record(dirty,phase);
                assert(!h.planned_hp_omission && h.args[1]==attribute && h.return_address==stack[0]);
                assert(bool(h.field_count)==(attribute==0));
            }
            quiet();
        }

        // Reusing a slot must not inherit omission, argument or payload state.
        enter(ordinary);leave();
        check_body(record(ordinary,Phase::entry));check_body(record(ordinary,Phase::leave));
        quiet();
        // A pending worker proof leaves the empty HP path alone. Reopening
        // the exact revision can only claim tickets at the admitted minimum.
        auto& lanes=*r.lanes;
        lanes.worker_publication=19;lanes.pending_publication=19;
        enter(hp);leave();span_to(cursor+2,hp);
        assert(!lanes.publication_claim);
        lanes.minimum_publication_ticket=cursor+3;lanes.worker_publication=0;
        enter(hp);leave();span_to(cursor+2,hp);
        assert(!lanes.publication_claim);
        timing_state.enabled=true;
        lane->planned_timing_phase=1;
        enter(hp);data.set(data.entity,64,std::int64_t{321});leave();
        span_to(cursor+1,hp);
        const auto pub=record(hp,Phase::leave);
        for(unsigned i=1;i<pub.args.size();++i)assert(!pub.args[i]);
        assert(pub.arg_mask==1 && pub.return_value==result.rax && !pub.return_address);
        assert(pub.planned_hp_omission && pub.publication_request==19 && pub.projection_candidate && pub.closed_after);
        assert(pub.args[0]==data.root() && pub.field_count && pub.byte_count);
        const auto segments=r.consume_buffer.data()+sizeof(pub);
        const auto payload=segments+sizeof(Segment)*pub.segment_count+sizeof(FieldState)*pub.field_count;
        bool fresh=false;
        for(unsigned i=0;i<pub.segment_count;++i) {
            Segment s;std::memcpy(&s,segments+sizeof(s)*i,sizeof(s));
            if(s.address==data.root()+24 && s.size==48) {
                assert(s.offset+s.size<=pub.byte_count);
                std::int64_t value=0;std::memcpy(&value,payload+s.offset+40,8);fresh=value==321;
            }
        }
        assert(fresh && r.lanes->publication_claim==19 && r.lanes->publication_attempts==1);
        const auto measured=r.callback_timings.publications[0].snapshot(lane->generation);
        assert(measured&&measured->samples==1&&measured->ticks==measured->maximum);
        assert(measured->snapshots<=1&&measured->snapshot_ticks==measured->snapshots*measured->ticks);
        quiet();
    }
};
}

int main() {
    Fixture f;
    auto policy=plan(f.data);policy.snapshot_hp=true;policy.hp_normal=true;
    auto& hp=f.add(std::move(policy));auto& ordinary=f.add(ordinary_plan());
    LARGE_INTEGER frequency;assert(QueryPerformanceFrequency(&frequency));
    Json report{{"frequency",frequency.QuadPart},{"tls",f.r.lanes->thread_birth_cache_kind()}};
    report["hp"]=f.measure(hp,false,true);
    report["hp_timed"]=f.measure(hp,true,true);
    report["ordinary"]=f.measure(ordinary,false,false);
    report["ordinary_timed"]=f.measure(ordinary,true,false);
    f.verify_capacity(hp);
    f.verify_receiver_reuse(hp,ordinary);
    f.verify_fallbacks(hp,ordinary);
    report["verified_edges"]=f.cursor;
    std::cout<<report.dump()<<'\n';
}
