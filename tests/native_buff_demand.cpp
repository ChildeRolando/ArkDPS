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
enum class StringChange { none, length, text };
struct ReadTrace {
    Heap& heap;
    unsigned fail_at, count=0;
    std::array<std::pair<std::uintptr_t,std::size_t>,1024> calls{};
    StringChange change=StringChange::none;
    std::uintptr_t changed_address=0;
    std::size_t changed_size=0;
    unsigned mutate_at=0;
    static bool read(void* user,std::uintptr_t a,void* dst,std::size_t n) noexcept {
        auto& trace=*static_cast<ReadTrace*>(user);
        if(trace.count>=trace.calls.size())return false;
        const auto i=trace.count++;
        trace.calls[i]={a,n};
        if(trace.count==trace.fail_at || !Heap::read(&trace.heap,a,dst,n))return false;
        if(trace.count==trace.mutate_at) {
            static_cast<std::byte*>(dst)[0]^=std::byte{1};
            trace.changed_address=a;trace.changed_size=n;
        }
        // Class, length, nonempty UTF-16, class again, then length + text.
        // Change only the last successful read, never the owned heap.
        if(trace.change!=StringChange::none && !trace.changed_address && i>=4 && n>4
                && trace.calls[i-4]==trace.calls[i-1] && trace.calls[i-1].second==8
                && trace.calls[i-1].first+16==a
                && trace.calls[i-3].first==a && trace.calls[i-3].second==4
                && trace.calls[i-2].first==a+4 && trace.calls[i-2].second==n-4) {
            const auto offset=trace.change==StringChange::length?0u:4u;
            static_cast<std::byte*>(dst)[offset]^=std::byte{1};
            trace.changed_address=a+offset;
            trace.changed_size=offset?n-4:4;
        }
        return true;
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
    unsigned modifier_cases=0,raw_cases=0,string_cases=0,source_cases=0;
    auto restore=[&](const CompiledPlan& plan,RecordHeader header,bool expected){
        if(!expected){check(!header.descriptor_version,"unexpected ordered trace");return;}
        check(header.descriptor_version==descriptor::raw_reads,"ordered path inactive");
        const auto count=snap.read_count,bytes=snap.read_bytes;
        std::size_t size=0,got=0;std::uint64_t ticket=0;
        header.ticket=++h.ticket;
        check(CaptureLanes::publish_to_lane(*lane,header,failure,nullptr,nullptr,nullptr,nullptr,&size,true),
              "missing ordered trace");
        auto& data=lane->scratch;
        check(lane->queue.try_pop(ticket,data.data(),data.size(),got)==CaptureQueue::PopResult::popped
              && got==size && ticket==header.ticket,"ordered trace transport");
        std::memcpy(&header,data.data(),sizeof header);
        const auto prefix=sizeof header+header.parent_checkpoint_count*sizeof(ParentCheckpoint);
        auto* body=data.data()+prefix;
        size-=prefix;
        const auto decode=[&](RecordHeader& current,std::size_t& length) {
            return restore_reads(plan,config,current,body,data.size()-prefix,length,snap);
        };
        if(!raw_cases || (header.scope_revision && count>90)) {
            auto broken=header;
            auto length=size;
            if(header.scope_revision){
                ++broken.scope_revision;
                check(!decode(broken,length),"wrong scope accepted");
                broken=header;++broken.mode_epoch;
                check(!decode(broken,length),"wrong configuration epoch accepted");
            }
            broken=header;broken.zero_finish_cold=true;
            check(!decode(broken,length),"cold zero-finish trace accepted");
            auto& address=body[8*header.parent_checkpoint_count];
            address^=std::byte{1};broken=header;
            check(!decode(broken,length),"wrong read address accepted");
            address^=std::byte{1};broken=header;
            --broken.byte_count;--length;
            check(!decode(broken,length),"truncated raw data accepted");
        }
        check(decode(header,size),"ordered trace rejected");
        check(count==snap.read_count && bytes==snap.read_bytes,"trace accounting changed");
        ++raw_cases;
    };
    for(const char* name:{"Entity.ApplyModifier","Unit.OnTakeDamage"}) {
        auto source=contract(world,name);
        auto plan=make(source);registry.intern(plan);
        const bool narrow=std::string(name)=="Unit.OnTakeDamage" && plan.plan->projection_count==2;
        check(plan.parent_leave_only==narrow,"wrong parent edge contract");
        auto reject=[&](const J& candidate){
            try{make(candidate);}catch(const std::exception&){return;}
            throw std::runtime_error("unsafe parent edge contract");
        };
        if(!narrow){
            source["parent_checkpoint_edges"]="leave";
            reject(source);
        }else{
            auto other=source;
            other["parent_checkpoint_edges"]="entry";
            reject(other);
            other=source;
            for(auto& field:other["fields"])if(field["phase"]=="checkpoint"){field["required"]=true;break;}
            reject(other);
            other=source;
            other.erase("parent_checkpoint_edges");
            check(make(other).needs_parent(Phase::entry),"legacy plan lost parent");
        }
        check(plan.ordinary.ready && plan.ordinary.parents.end,"modifier not lowered");
        auto context=ctx;
        context.args[0]=context.entry_refs[0]=plan_address(world.at("labels").at("target"));
        context.globals=plan.globals;context.globals_valid=plan.globals_valid;
        auto trial=[&](Phase phase,bool grouped,bool publication,unsigned fail_at,bool record=false,
                       StringChange change=StringChange::none,unsigned mutate_at=0){
            plan.ordinary.ready=grouped;
            auto header=h;header.phase=phase;header.publication_request=publication;
            header.args=context.args;header.arg_mask=context.args_valid=plan.plan->arg_mask;
            ReadTrace trace{heap,fail_at};
            trace.change=change;
            trace.mutate_at=mutate_at;
#ifdef ARKDPS_OBSERVED_PAGE_READ
            heap.pages={};
#endif
            capture_scope_point(plan,phase,context,config,ReadTrace::read,&trace,snap,header,lane.get(),false,record);
            restore(plan,header,record&&!publication);
            check(snap.finalized && trace.count==snap.read_count && trace.count<trace.calls.size()
                && trace.count>=fail_at,"invalid read trace");
            if(plan.parent_leave_only && phase==Phase::entry)check(!header.parent_checkpoint_count,"unexpected entry parent");
            else check(header.parent_checkpoint_count==1 && lane->parent_checkpoints[0].invocation==owner.id,"lost parent");
            if(mutate_at) {
                check(trace.changed_address && snap.error==Error::ok,"optional source close did not run");
                check(std::any_of(snap.fields.begin(),snap.fields.begin()+snap.field_count,[&](const auto& field){
                    return !field.required && field.error==Error::changed_guard
                        && field.attempted_address==trace.changed_address && field.attempted_size==trace.changed_size;
                }),"missing source guard at exact failed range");
            }
            if(change!=StringChange::none){
                check(trace.changed_address!=0,"missing nonempty UTF-16 closing probe");
                const bool required=header.scope_revision!=0;
                check(snap.error==(required?Error::changed_guard:Error::ok),"wrong UTF-16 failure scope");
                check(std::any_of(snap.fields.begin(),snap.fields.begin()+snap.field_count,[&](const auto& field){
                    return field.error==Error::changed_guard && field.required==required
                        && field.attempted_address==trace.changed_address && field.attempted_size==trace.changed_size;
                }),"UTF-16 mismatch lost its exact failed range");
            }
            const auto packed=descriptor::encode(snap,lane->scratch.data(),lane->scratch.size());
            check(packed>0 && header.publication_captured==publication,"missing evidence");
            return std::make_tuple(trace.count,trace.calls,snap.error,snap.read_bytes,header.scope_revision,
                std::vector<std::byte>(lane->scratch.begin(),lane->scratch.begin()+packed),
                std::vector<std::byte>(snap.bytes.begin(),snap.bytes.begin()+snap.byte_count));
        };
        for(auto phase:{Phase::entry,Phase::leave})for(bool pub:{false,true}) {
            if(pub && phase!=Phase::leave)continue;
            const auto clean=trial(phase,false,pub,0);
            const auto nreads=std::get<0>(clean);
            if(!pub && plan.plan->projection_count==2) {
                const auto& seq=std::get<1>(clean);
                const auto m=context.args[1];
                for(unsigned i=0;i+5<nreads;++i) {
                    if(seq[i].first!=m || seq[i].second!=16 || seq[i+1].first!=m || seq[i+1].second!=8
                        || seq[i+2].second!=32 || seq[i+3]!=seq[i+1] || seq[i+4]!=seq[i+2] || seq[i+5]!=seq[i])continue;
                    for(unsigned pos=i+4;pos<=i+6;++pos) {
                        const auto old=trial(phase,false,false,0,false,StringChange::none,pos);
                        check(old==trial(phase,true,false,0,true,StringChange::none,pos),"source close mismatch");
                        ++source_cases;
                    }
                }
            }
            for(unsigned fail=0;fail<=nreads;++fail) {
                const auto reference=trial(phase,false,pub,fail);
                check(trial(phase,true,pub,fail)==reference,"modifier trace, status or evidence changed");
                check(trial(phase,true,pub,fail,true)==reference,"ordered modifier trace mismatch");
                ++modifier_cases;
            }
            if(!pub)for(auto change:{StringChange::length,StringChange::text}) {
                const auto reference=trial(phase,false,false,0,false,change);
                check(trial(phase,true,false,0,true,change)==reference,"ordered UTF-16 guard mismatch");
                ++string_cases;
            }
        }
        if(plan.plan->projection_count==2) {
            if(narrow) {
                // An entry never borrows a parent's body, even under re-entry.
                // The leave still records each open Apply, including aliases.
                const auto single=trial(Phase::entry,true,false,0,true);
                plan.parent_leave_only=false;
                const auto old=trial(Phase::entry,true,false,0,true);
                plan.parent_leave_only=true;
                check(std::get<0>(single)<std::get<0>(old),"did not omit the entry checkpoint");
                result["entry_saved_reads"]=std::get<0>(old)-std::get<0>(single);
                lane->depth=3;
                auto& nested=lane->calls[2];
                nested.apply_modifier=true;nested.id=3;nested.context=owner.context;
                check(trial(Phase::entry,true,false,0,true)==single,"nested entry changed evidence");
                auto header=h;header.phase=Phase::leave;header.depth=3;
                header.args=context.args;header.arg_mask=plan.plan->arg_mask;
                capture_scope_point(plan,Phase::leave,context,config,Heap::read,&heap,snap,header,lane.get(),false,true);
                check(header.parent_checkpoint_count==2 && !header.descriptor_version
                    && lane->parent_checkpoints[0].invocation==1 && lane->parent_checkpoints[1].invocation==3,
                    "missing nested leave checkpoints");
                lane->depth=2;nested.apply_modifier=false;
            }
            plan.plan->projections[1].local_fail_boundary=true;
            plan.prepare_ordinary_layout();
            check(!plan.ordinary.recordable,"dynamic source field accepted");
            plan.plan->projections[1].local_fail_boundary=false;
            plan.plan->projections[1].pointer_offsets[0]=8;
            plan.prepare_ordinary_layout();
            check(!plan.ordinary.recordable,"different source link accepted");
        }
    }
    result["source_guard_cases"]=source_cases;
    result["modifier_equivalence_cases"]=modifier_cases;
    result["utf16_guard_cases"]=string_cases;
    unsigned ordinary_cases=0,skill_cases=0,attack_cases=0;
    for(const auto& hook:world.at("hooks")) {
        const auto& source=hook.at("plan");
        const bool skill=source.at("profile")=="skill_cast" || source.at("profile")=="skill_transition";
        if(source.at("profile")!="formula" && source.at("profile")!="lifecycle" && !skill)continue;
        auto plan=make(source);registry.intern(plan);
        Context input{};
        input.globals=plan.globals;input.globals_valid=plan.globals_valid;
        input.args_valid=input.entry_valid=plan.plan->arg_mask;
        for(unsigned i=0;i<plan.plan->arg_count;++i){
            const auto address=hook.at("args").at(i).get<std::string>();
            input.args[i]=input.entry_refs[i]=std::stoull(address,nullptr,0);
        }
        const bool attack=hook.at("name")=="AttackInfo.GetFinalAtk";
        const bool supported=skill?hook.at("name")!="Character.OnAfterSkill":
            source.at("profile")=="lifecycle"?hook.at("name")!="Enemy.OnFinish":attack || plan.plan->field_count>=10;
        for(auto phase:{Phase::entry,Phase::leave}){
            auto trial=[&](bool ordered,unsigned fail_at){
                auto header=h;header.args=input.args;header.arg_mask=input.args_valid;header.phase=phase;
                ReadTrace trace{heap,fail_at};
#ifdef ARKDPS_OBSERVED_PAGE_READ
                heap.pages={};
#endif
                capture_scope_point(plan,phase,input,config,ReadTrace::read,&trace,snap,header,lane.get(),false,ordered);
                restore(plan,header,ordered&&supported);
                check(snap.finalized && snap.read_count==trace.count && trace.count<trace.calls.size(),"bad trace");
                const auto size=descriptor::encode(snap,lane->scratch.data(),lane->scratch.size());
                if(hook.at("name")=="BattleFormula.CalculateDamageInternal")
                    check(!size && !trace.count && !snap.field_count,"publication-only formula read eagerly");
                else check(size>0,"missing descriptor");
                return std::make_tuple(trace.count,trace.calls,snap.error,snap.read_bytes,
                    std::vector<std::byte>(lane->scratch.begin(),lane->scratch.begin()+size),
                    std::vector<std::byte>(snap.bytes.begin(),snap.bytes.begin()+snap.byte_count));
            };
            auto count=std::get<0>(trial(false,0));
            for(unsigned i=0;i<=count;++i) {
                const auto expected=trial(false,i);
                check(trial(true,i)==expected,"formula, lifecycle or skill read mismatch");
                if(skill)++skill_cases;
                else ++ordinary_cases;
                if(attack)++attack_cases;
            }
        }
    }
    result["ordinary_equivalence_cases"]=ordinary_cases;
    result["skill_equivalence_cases"]=skill_cases;
    result["attack_equivalence_cases"]=attack_cases;
    const auto entry=emit(Phase::entry);const unsigned reads_in=snap.read_count,fields=snap.field_count;
    const auto leave=emit(Phase::leave);const unsigned reads_out=snap.read_count;
    result["ordinary"]={{"entry_bytes",entry},{"leave_bytes",leave},{"entry_reads",reads_in},{"leave_reads",reads_out}};
    const unsigned narrow=conditional?2:fields;
    const unsigned closing=conditional?21u:fields;
    check(snap.field_count==narrow && fields==(conditional?14u:26u),"ordinary widths");
    if(conditional){
        const auto trial=[&](const CompiledPlan& plan,Phase phase,bool full,unsigned fail_at,bool record=false) {
            owner.apply_modifier=full;call.buff_writeback=full;
            auto header=h;header.phase=phase;
            ReadTrace trace{heap,fail_at};
#ifdef ARKDPS_OBSERVED_PAGE_READ
            heap.pages={};
#endif
            capture_scope_point(plan,phase,ctx,config,ReadTrace::read,&trace,snap,header,lane.get(),false,record);
            restore(plan,header,record&&phase==Phase::entry&&full);
            check(snap.finalized && trace.count==snap.read_count && trace.count>=fail_at,"read trace mismatch");
            check(snap.field_count==(full?(phase==Phase::entry?fields:closing):narrow),"wrong identity width");
            const auto packed=descriptor::encode(snap,lane->scratch.data(),lane->scratch.size());
            check(packed>0,"missing trace descriptors");
            return std::make_tuple(trace.calls,snap.error,snap.read_bytes,call.buff_writeback,
                std::vector<std::byte>(lane->scratch.begin(),lane->scratch.begin()+packed),
                std::vector<std::byte>(snap.bytes.begin(),snap.bytes.begin()+snap.byte_count));
        };
        unsigned cases=0;
        for(auto phase:{Phase::entry,Phase::leave})for(bool full:{false,true})
            for(unsigned fail=0;fail<=(full?(phase==Phase::entry?reads_in:32u):reads_out);++fail){
                const auto reference=trial(reordered,phase,full,fail);
                check(trial(buff,phase,full,fail)==reference,"Buff read order, error or evidence changed");
                check(trial(buff,phase,full,fail,true)==reference,"ordered Buff trace mismatch");
                ++cases;
            }
        heap.change_clock=true;
        heap.clocks=0;
        const auto changed=trial(buff,Phase::entry,true,0);
        heap.clocks=0;
        check(trial(buff,Phase::entry,true,0,true)==changed,"ordered clock failure lost");
        heap.change_clock=false;heap.clocks=0;
        result["ordered_cases"]=raw_cases;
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
        check(snap.field_count==closing && full>=leave,"lost child writeback");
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
        check(snap.field_count==closing,"nested Execute lost closing proof");
        inner.context.args_valid=0;nested_edge(Phase::entry);
        check(snap.field_count==fields,"unknown inner modifier");
        inner.context.args_valid=3;++inner.mode_epoch;nested_edge(Phase::entry);
        check(snap.field_count==fields,"cross-mode parent");
        --inner.mode_epoch;inner.context.args[1]=modifier;nested_edge(Phase::entry);
        check(snap.field_count==fields,"recursive modifier");
        inner.apply_modifier=false;inner.buff_damage=true;
        lane->depth=h.depth=h.active=h.invocation=2;
    }
    emit(Phase::entry);h.active=3;emit(Phase::leave);check(snap.field_count==closing,"concurrent leave");h.active=2;
    emit(Phase::entry);++h.scope_mode_epoch;emit(Phase::leave);
    check(snap.field_count==closing,"changed mode");--h.scope_mode_epoch;
    emit(Phase::entry);heap.change_clock=true;edge(Phase::leave);heap.change_clock=false;
    check(snap.error!=Error::ok,"lost clock mismatch");
    emit(Phase::entry);h.publication_request=1;edge(Phase::leave);
    check(h.publication_captured && snap.field_count>closing,"publication graph dropped");
    if(conditional){
        for(auto tag:{"consumer","identity","required","version","clock","cached_uid","old_version"}){
            J bad=json;
            if(tag==std::string("consumer"))bad["required_projections"][0]="live_scope_guards";
            if(tag==std::string("identity"))bad["fields"].back()["offset"]=0;
            if(tag==std::string("required"))bad["fields"].back()["required"]=true;
            if(tag==std::string("version"))bad["buff_identity_demand"]=3;
            if(tag==std::string("old_version"))bad["buff_identity_demand"]=1;
            if(tag==std::string("cached_uid"))for(auto& f:bad["fields"])
                if(f["name"]=="buff.source" && f["phase"]=="entry")f["bytes"]=8;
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
