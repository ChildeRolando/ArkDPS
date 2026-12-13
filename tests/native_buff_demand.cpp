// Production plans over an owned synthetic heap. No game or process attachment.
#define NOMINMAX
#include "engine_capture_pipeline.h"
#include <chrono>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <tuple>
using namespace arkdps::capture;
using J=nlohmann::json;
static void check(bool ok,const char* message){ if(!ok)throw std::runtime_error(message); }
struct Heap {
    std::vector<char> data;
    std::uintptr_t base=0;
    bool change_clock=false;
    unsigned clocks=0;
#ifdef ARKDPS_OBSERVED_PAGE_READ
    ObservedPages pages{};
#endif
    static bool read(void* user,std::uintptr_t a,void* dst,std::size_t n) noexcept {
        auto& h=*static_cast<Heap*>(user);
        if(a<h.base || a-h.base>h.data.size() || n>h.data.size()-(a-h.base))return false;
        const auto* p=h.data.data()+(a-h.base);
#ifdef ARKDPS_OBSERVED_PAGE_READ
        if(!ObservedPages::read(&h.pages,reinterpret_cast<std::uintptr_t>(p),dst,n))return false;
#else
        std::memcpy(dst,p,n);
#endif
        if(h.change_clock && n==12 && ++h.clocks==2)*static_cast<char*>(dst)^=1;
        return true;
    }
};
struct ReadTrace {
    Heap& heap;
    unsigned fail_at, count=0;
    std::array<std::pair<std::uintptr_t,std::size_t>,1024> calls{};
    static bool read(void* user,std::uintptr_t a,void* dst,std::size_t n) noexcept {
        auto& trace=*static_cast<ReadTrace*>(user);
        if(trace.count>=trace.calls.size())return false;
        trace.calls[trace.count++]={a,n};
        return trace.count!=trace.fail_at && Heap::read(&trace.heap,a,dst,n);
    }
};
static J contract(const J& world,const char* name){
    for(const auto& h:world.at("hooks"))if(h.at("name")==name)return h.at("plan");
    throw std::runtime_error("missing contract");
}
int main(int argc,char** argv)try{
    if(argc!=4)return 2;
    J world;std::ifstream(argv[1])>>world;Heap heap;
    heap.base=world.at("heap").at("base").get<std::uintptr_t>();
    heap.data.resize(world.at("heap").at("bytes").get<std::size_t>());
    std::ifstream f(argv[2],std::ios::binary);f.read(heap.data.data(),heap.data.size());check(bool(f),"short heap");
    const auto json=contract(world,"Buff.OnTakeDamage"),block_json=contract(world,"BlockDamage.Execute");
    const bool conditional=json.contains("buff_identity_demand");
    auto make=[](const J& src){return compile_plan(src,plan_address(src.at("address")));};
    auto buff=make(json),block=make(block_json);
    CaptureConfigurations registry;registry.intern(buff);registry.intern(block);
    // Same field IDs and same ordering within each stage, but moving the
    // clocks to the end exercises ordinary stage dispatch for comparison.
    CompiledPlan reordered;
    if(conditional){
        J other=json;
        auto& fields=other.at("fields");
        std::rotate(fields.begin(),fields.begin()+4,fields.end());
        reordered=make(other);registry.intern(reordered);
        check(buff.ordinary.ready,"Buff layout was not lowered");
        reordered.ordinary.ready=false; // Force the field-by-field reference path.
    }
    registry.publish(world.at("scope"),false);registry.publish(world.at("publication"),true);
    const auto* config=registry.pin(world.at("scope").at("mode_epoch").get<std::uint64_t>());
    check(config&&config->scope&&config->publication,"missing graph");
    auto lane=std::make_unique<Lane>();lane->depth=2;
    auto& owner=lane->calls[0];owner.id=1;owner.apply_modifier=true;
    auto& call=lane->calls[1];call.id=2;call.buff_damage=true;
    auto& ctx=call.context;ctx.args_valid=ctx.entry_valid=3;ctx.globals=buff.globals;ctx.globals_valid=buff.globals_valid;
    ctx.args[0]=plan_address(world.at("labels").at("buff"));
    ctx.args[1]=plan_address(world.at("labels").at("modifier"));ctx.entry_refs=ctx.args;
    owner.context.args_valid=2;owner.context.args[1]=ctx.args[1];
    RecordHeader h{};h.invocation=2;h.depth=2;h.active=2;h.parent=1;h.arg_mask=3;h.args=ctx.args;
    std::atomic<unsigned> failure{0};
    auto& snap=lane->snapshot;
    auto edge=[&](Phase phase,bool cold=false){
#ifdef ARKDPS_OBSERVED_PAGE_READ
        heap.pages={};
#endif
        h.phase=phase;++h.ticket;
        capture_scope_point(buff,phase,ctx,config,Heap::read,&heap,snap,h,lane.get(),cold);
    };
    auto emit=[&](Phase phase){
        edge(phase);check(snap.error==Error::ok,"capture failed");
        for(unsigned i=0;i<snap.field_count;++i)check(snap.fields[i].error==Error::ok,"partial identity");
        std::size_t size=0,got=0;std::uint64_t ticket=0;
        check(CaptureLanes::publish_to_lane(*lane,h,failure,nullptr,nullptr,nullptr,nullptr,&size,
                                           buff.compact_descriptors()),"enqueue");
        check(lane->queue.try_pop(ticket,lane->scratch.data(),lane->scratch.size(),got)==CaptureQueue::PopResult::popped
              && ticket==h.ticket && got==size,"missing record");
        return size;
    };
    J result{{"compact_descriptors",buff.compact_descriptors()}};
    // Compare actual production plans under both clocks with an open Apply
    // parent. Every individual read failure must retain the same evidence,
    // including partial pointer paths and optional fields.
    unsigned modifier_cases=0;
    for(const char* name:{"Entity.ApplyModifier","Unit.OnTakeDamage"}) {
        auto plan=make(contract(world,name));registry.intern(plan);
        check(plan.ordinary.ready && plan.ordinary.parents.end,"modifier not lowered");
        auto context=ctx;
        context.args[0]=context.entry_refs[0]=plan_address(world.at("labels").at("target"));
        context.globals=plan.globals;context.globals_valid=plan.globals_valid;
        auto trial=[&](Phase phase,bool grouped,bool publication,unsigned fail_at){
            plan.ordinary.ready=grouped;
            auto header=h;header.phase=phase;header.publication_request=publication;
            ReadTrace trace{heap,fail_at};
#ifdef ARKDPS_OBSERVED_PAGE_READ
            heap.pages={};
#endif
            capture_scope_point(plan,phase,context,config,ReadTrace::read,&trace,snap,header,lane.get());
            check(snap.finalized && trace.count==snap.read_count && trace.count<trace.calls.size()
                && trace.count>=fail_at,"invalid read trace");
            check(header.parent_checkpoint_count==1 && lane->parent_checkpoints[0].invocation==owner.id,"lost parent");
            const auto packed=descriptor::encode(snap,lane->scratch.data(),lane->scratch.size());
            check(packed>0 && header.publication_captured==publication,"missing evidence");
            return std::make_tuple(trace.count,trace.calls,snap.error,snap.read_bytes,header.scope_revision,
                std::vector<std::byte>(lane->scratch.begin(),lane->scratch.begin()+packed),
                std::vector<std::byte>(snap.bytes.begin(),snap.bytes.begin()+snap.byte_count));
        };
        for(auto phase:{Phase::entry,Phase::leave})for(bool pub:{false,true}) {
            if(pub && phase!=Phase::leave)continue;
            const auto nreads=std::get<0>(trial(phase,false,pub,0));
            for(unsigned fail=0;fail<=nreads;++fail) {
                const auto reference=trial(phase,false,pub,fail);
                check(trial(phase,true,pub,fail)==reference,"modifier trace, status or evidence changed");
                ++modifier_cases;
            }
        }
    }
    result["modifier_equivalence_cases"]=modifier_cases;
    const auto entry=emit(Phase::entry);const unsigned reads_in=snap.read_count,fields=snap.field_count;
    const auto leave=emit(Phase::leave);const unsigned reads_out=snap.read_count;
    result["ordinary"]={{"entry_bytes",entry},{"leave_bytes",leave},{"entry_reads",reads_in},{"leave_reads",reads_out}};
    const unsigned narrow=conditional?2:fields;
    check(snap.field_count==narrow && fields==(conditional?21u:26u),"ordinary widths");
    if(conditional){
        const auto trial=[&](const CompiledPlan& plan,Phase phase,bool full,unsigned fail_at) {
            owner.apply_modifier=full;call.buff_writeback=full;
            auto header=h;header.phase=phase;
            ReadTrace trace{heap,fail_at};
#ifdef ARKDPS_OBSERVED_PAGE_READ
            heap.pages={};
#endif
            capture_scope_point(plan,phase,ctx,config,ReadTrace::read,&trace,snap,header,lane.get());
            check(snap.finalized && trace.count==snap.read_count && trace.count>=fail_at,"read trace mismatch");
            check(snap.field_count==(full?fields:narrow),"wrong identity width");
            const auto packed=descriptor::encode(snap,lane->scratch.data(),lane->scratch.size());
            check(packed>0,"missing trace descriptors");
            return std::make_tuple(trace.calls,snap.error,snap.read_bytes,call.buff_writeback,
                std::vector<std::byte>(lane->scratch.begin(),lane->scratch.begin()+packed),
                std::vector<std::byte>(snap.bytes.begin(),snap.bytes.begin()+snap.byte_count));
        };
        unsigned cases=0;
        for(auto phase:{Phase::entry,Phase::leave})for(bool full:{false,true})
            for(unsigned fail=0;fail<=(full?reads_in:reads_out);++fail){
                const auto reference=trial(reordered,phase,full,fail);
                check(trial(buff,phase,full,fail)==reference,"Buff read order, error or evidence changed");
                ++cases;
            }
        result["read_equivalence_cases"]=cases;
    }
    // An intervening Execute must activate even the outer Buff of a nested pair.
    auto execute=[&](unsigned depth){
        lane->depth=depth;
        auto& child=lane->calls[depth-1];child.id=depth;child.buff_damage=false;
        child.context.args_valid=block.plan->arg_mask;child.context.entry_refs=child.context.args;
        child.context.globals=block.globals;child.context.globals_valid=block.globals_valid;
        RecordHeader b{};b.invocation=depth;b.depth=depth;b.active=depth;
        capture_scope_point(block,Phase::entry,child.context,config,Heap::read,&heap,snap,b,lane.get());
        lane->depth=depth-1;
    };
    for(unsigned depth:{3u,4u}) {
        emit(Phase::entry);
        if(depth==4) {lane->calls[2].buff_damage=true;lane->calls[2].id=3;}
        execute(depth);lane->depth=2;
        auto address=ctx.args[0]+0x218-heap.base;
        heap.data.at(address)^=1;
        const auto full=emit(Phase::leave);
        check(snap.field_count==fields && full>=leave,"lost child writeback");
        bool fresh=false;
        for(unsigned i=0;i<snap.segment_count;++i){
            const auto& segment=snap.segments[i];
            if(segment.address==ctx.args[0]+0x218 && segment.size==4)
                fresh=!std::memcmp(snap.bytes.data()+segment.offset,heap.data.data()+address,4);
        }
        check(fresh,"stale Buff identity");heap.data[address]^=1;
        emit(Phase::entry);emit(Phase::leave);check(snap.field_count==narrow,"reused stack slot");
    }
    owner.apply_modifier=false;emit(Phase::entry);check(snap.field_count==narrow,"unowned entry");
    owner.apply_modifier=true;owner.context.args[1]++;emit(Phase::entry);check(snap.field_count==narrow,"foreign modifier");
    owner.context.args_valid=0;emit(Phase::entry);check(snap.field_count==fields,"unknown owner");
    owner.context.args_valid=2;owner.context.args[1]--;
    {
        const auto modifier=ctx.args[1];
        ctx.args[1]=owner.context.args[1]=0;
        emit(Phase::entry);check(snap.read_count==2,"null modifier");
        ctx.args[1]=owner.context.args[1]=modifier;
        // The outer Apply matches the borrowed argument but the nearest
        // Apply does not. A subsequent Execute must still promote the close.
        lane->depth=h.depth=h.active=3;
        auto& inner=lane->calls[1];auto& nested=lane->calls[2];
        inner.apply_modifier=true;inner.buff_damage=false;inner.context.args[1]=modifier+8;
        nested.id=h.invocation=3;nested.buff_damage=true;nested.context=ctx;
        nested.context.args[1]=modifier;
        auto nested_edge=[&](Phase phase){
            auto header=h;header.phase=phase;
            capture_scope_point(buff,phase,nested.context,config,Heap::read,&heap,snap,header,lane.get());
        };
        nested_edge(Phase::entry);
        check(snap.read_count==2 && snap.field_count==narrow,"outer modifier leaked through inner Apply");
        result["foreign_nested_reads"]=snap.read_count;
        execute(4);nested_edge(Phase::leave);
        check(snap.field_count==fields,"nested Execute lost closing proof");
        inner.context.args_valid=0;nested_edge(Phase::entry);
        check(snap.field_count==fields,"unknown inner modifier");
        inner.context.args_valid=3;++inner.mode_epoch;nested_edge(Phase::entry);
        check(snap.field_count==fields,"cross-mode parent");
        --inner.mode_epoch;inner.context.args[1]=modifier;nested_edge(Phase::entry);
        check(snap.field_count==fields,"recursive modifier");
        inner.apply_modifier=false;inner.buff_damage=true;
        lane->depth=h.depth=h.active=h.invocation=2;
    }
    emit(Phase::entry);h.active=3;emit(Phase::leave);check(snap.field_count==fields,"concurrent leave");h.active=2;
    emit(Phase::entry);++h.scope_mode_epoch;emit(Phase::leave);
    check(snap.field_count==fields,"changed mode");--h.scope_mode_epoch;
    emit(Phase::entry);heap.change_clock=true;edge(Phase::leave);heap.change_clock=false;
    check(snap.error!=Error::ok,"lost clock mismatch");
    emit(Phase::entry);h.publication_request=1;edge(Phase::leave);
    check(h.publication_captured && snap.field_count>fields,"publication graph dropped");
    if(conditional){
        for(auto tag:{"consumer","identity","required","version","clock"}){
            J bad=json;
            if(tag==std::string("consumer"))bad["required_projections"][0]="live_scope_guards";
            if(tag==std::string("identity"))bad["fields"].back()["offset"]=0;
            if(tag==std::string("required"))bad["fields"].back()["required"]=true;
            if(tag==std::string("version"))bad["buff_identity_demand"]=2;
            if(tag==std::string("clock"))bad["fields"][0]["tier"]="publication";
            bool rejected=false;try{(void)make(bad);}catch(const std::exception&){rejected=true;}
            check(rejected,"invalid conditional contract accepted");
        }
    }
    h.publication_request=0;h.publication_captured=false;h.projection_candidate=false;
    h.configuration_id=h.publication_revision=h.scope_revision=0;
    const unsigned n=std::stoul(argv[3]);std::uint64_t bytes=0;
    const auto start=std::chrono::steady_clock::now();
    for(unsigned i=0;i<n;++i){bytes+=emit(Phase::entry);bytes+=emit(Phase::leave);}
    result["wall_ms"]=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
    result["pairs"]=n;result["total_bytes"]=bytes;result["conditional"]=conditional;
    check(bytes==n*(entry+leave),"wire byte mismatch");std::cout<<result.dump()<<'\n';return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
