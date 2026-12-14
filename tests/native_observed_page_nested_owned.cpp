// Exercise the production capture reader on a private page across two callbacks.
#define NOMINMAX
#include "engine_capture_pipeline.h"
#include <cassert>
#include <cstdio>

using namespace arkdps::capture;

enum class Probe { legacy, unselected, selected, without_profile, cold, forced, publication, startup };

static void nested_capture(unsigned child_epoch, bool hp=false, bool independent=false,
                           Probe probe=Probe::legacy) {
    constexpr SIZE_T size = 4096;
    auto* page = static_cast<unsigned char*>(VirtualAlloc(nullptr, size,
        MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE));
    assert(page);
    auto lane = std::make_unique<Lane>();
    lane->owner = GetCurrentThreadId();
    lane->birth = 1;
    CompiledPlan plan;
    plan.hp_profile=hp;
    // The HP case deliberately sets both flags to verify that the explicit
    // exclusion prevails even if the ordinary whitelist grows in the future.
    if(probe!=Probe::legacy) {
        plan.ordinary_scope_edges=0;
        plan.raw_profile=probe!=Probe::without_profile;
        plan.force_full_entry=probe==Probe::forced;
        plan.zero_finish_clock_field=probe==Probe::startup?1:0;
    }
    const bool measured=probe!=Probe::legacy && probe!=Probe::unselected;
    const auto phase=independent ? Phase::checkpoint : Phase::entry;
    auto& spec = *plan.plan;
    spec.max_reads = 16;
    spec.max_bytes = 128;
    spec.arg_count = spec.arg_mask = 1;
    // Four optional fields activate ObservedPages and continue after a failed read.
    spec.field_count = 4;
    for (unsigned i = 0; i < spec.field_count; ++i) {
        auto& field = spec.fields[i];
        field.id = i + 1;
        field.phase=phase;
        field.role = 1;
        field.offset = i;
        field.bytes = 1;
        field.required = false;
        page[i] = static_cast<unsigned char>(i + 1);
    }
    assert(validate_plan(spec) == Error::ok);
    const auto& snapshot = lane->snapshot;
    const auto enter = [&](unsigned depth, unsigned epoch) {
        lane->depth = depth;
        auto& call = lane->calls[depth - 1];
        RecordHeader h{};
        h.depth = h.active = depth;
        h.thread_id = lane->owner;
        h.thread_birth = lane->birth;
        h.mode_epoch = h.scope_mode_epoch = call.mode_epoch = epoch;
        h.ticket = h.invocation = call.id = call.context.invocation_id = depth;
        h.parent = call.parent = call.context.parent_invocation_id = depth - 1;
        h.arg_mask = call.context.args_valid = 1;
        h.args[0] = call.context.args[0] = reinterpret_cast<std::uintptr_t>(page);
        plan.apply_modifier = call.apply_modifier = depth == 1;
        h.publication_request=(independent || probe==Probe::publication)?depth:0;
        SystemReadTiming work{};
        capture_scope_point(plan, phase, call.context, nullptr, capture_read,
                            nullptr, lane->snapshot, h, independent?nullptr:lane.get(),
                            probe==Probe::cold, false, measured?&work:nullptr);
        const auto expected=probe==Probe::selected&&!hp&&!independent ? (depth==1?1u:4u) : 0u;
        assert(work.valid && work.reads==expected && !work.queries);
        assert(snapshot.field_count == 4 && snapshot.read_count == 4 && snapshot.read_bytes == 4);
    };
    enter(1, 0);
    assert(snapshot.segment_count == 4 && snapshot.byte_count == 4);
    for (unsigned i = 0; i < 4; ++i) {
        assert(snapshot.fields[i].error == Error::ok);
        assert(snapshot.bytes[i] == std::byte{page[i]});
    }

    // Reusing the root's page tag here would consume PAGE_GUARD on the first
    // child read and expose the other three fields despite the protection.
    DWORD old;
    assert(VirtualProtect(page, size, PAGE_READWRITE | PAGE_GUARD, &old));
    enter(2, child_epoch);
    MEMORY_BASIC_INFORMATION info{};
    assert(VirtualQuery(page, &info, sizeof info) == sizeof info);
    unsigned unreadable = 0;
    for (unsigned i = 0; i < 4; ++i)
        unreadable += snapshot.fields[i].error == Error::field_unreadable;
    assert(unreadable==4 && !snapshot.segment_count && info.Protect==(PAGE_READWRITE | PAGE_GUARD));
    const char* label=independent?"checkpoint":hp?"hp":child_epoch?"changed":"same";
    if(probe==Probe::legacy)std::printf("%s-mode unreadable=%u segments=%u guard=%u\n", label,
                unreadable, unsigned(snapshot.segment_count), unsigned(info.Protect == (PAGE_READWRITE | PAGE_GUARD)));
    assert(VirtualFree(page, 0, MEM_RELEASE));
}

// The same producer, phase and hooks may revisit an object after it moves,
// changes bytes or becomes guarded. Compare the complete raw record with
// the baseline callback and restore it through the production decoder.
static void raw_nested_capture() {
    constexpr SIZE_T size=4096;
    auto* p=static_cast<unsigned char*>(VirtualAlloc(nullptr,16*size,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE));
    assert(p);
    auto lane=std::make_unique<Lane>();
    CompiledPlan plan;
    plan.raw_profile=true;
    plan.ordinary_scope_edges=0;
    auto& spec=*plan.plan;
    spec.arg_count=2;spec.arg_mask=3;spec.max_reads=16;spec.max_bytes=256;
    spec.field_count=4;
    for(unsigned i=0;i<4;++i) {
        auto& field=spec.fields[i];
        field.id=i+1;field.phase=Phase::entry;field.role=1;field.root_index=i&1;
        field.offset=i<2?8:0;field.depth=i<2?0:1;field.bytes=1;field.required=false;
    }
    assert(validate_plan(spec)==Error::ok);
    plan.prepare_ordinary_layout();
    const auto& inputs=plan.ordinary.direct_roots[0];
    assert(plan.ordinary.recordable && inputs.mask==3 && !inputs.clock);
    assert(inputs.offsets[0]==8 && inputs.offsets[1]==8);
    spec.fields[0].offset=spec.fields[1].offset=0;
    plan.prepare_ordinary_layout();
    assert(inputs.mask==3 && inputs.offsets[0]==0 && inputs.offsets[1]==0);
    const auto address=reinterpret_cast<std::uintptr_t>(p);
    p[size*2]=41;p[size*3]=56;
    for (unsigned i=0;i<2;++i) {
        const auto target=address+(i+2)*size;
        std::memcpy(p+i*size,&target,8);
    }
    Context context{};
    context.args_valid=3;context.args[0]=address;context.args[1]=address+size;
    auto compare=[&](unsigned depth,bool blocked,bool moved,unsigned hook=0) {
        lane->depth=depth;
        RecordHeader h{};
        h.depth=h.active=depth;h.invocation=depth;h.mode_epoch=1;h.hook_id=hook;
        h.args=context.args;h.arg_mask=context.args_valid;
        auto reference=h;
        auto& out=lane->snapshot;
        // Plain system reads are a control, independent of the fast path.
        auto plain=[](void*,std::uintptr_t at,void* to,std::size_t n) noexcept {
            return capture_read(nullptr,at,to,n);
        };
        capture_scope_point(plan,Phase::entry,context,nullptr,plain,nullptr,out,reference,lane.get(),false,true);
        assert(reference.descriptor_version==descriptor::raw_reads);
        std::array<std::byte,1024> data{};
        std::size_t length=out.byte_count;
        assert(length>0 && length<=data.size());
        std::memcpy(data.data(),out.bytes.data(),length);
        SystemReadTiming work{};
        capture_scope_point(plan,Phase::entry,context,nullptr,capture_read,nullptr,out,h,lane.get(),false,true,&work);
        assert(h.descriptor_version==descriptor::raw_reads && work.valid && work.queries==1);
        assert(out.byte_count==length && !std::memcmp(data.data(),out.bytes.data(),length));
        h.byte_count=out.byte_count; // Normally filled by the publisher.
        assert(restore_reads(plan,nullptr,h,data.data(),data.size(),length,out));
        assert(out.field_count==4 && out.read_count==6);
        assert(out.fields[2].error==(blocked?Error::field_unreadable:Error::ok));
        if(!blocked)assert(out.bytes[out.byte_count-10]==std::byte{p[(moved?3:2)*size]});
        assert(out.bytes[out.byte_count-1]==std::byte{p[3*size]});
        return work;
    };
    auto first=compare(1,false,false);
    assert(first.reads==2 && first.pages==2);
    p[size*2]=77;
    auto second=compare(2,false,false);
    assert(!second.reads && second.pages==4);
    // Simulate stale predictions for roots that left the working set.
    // All four are queried once. The very next call must drop all four
    // and still observe new field values with the original two live hints.
    auto learned=lane->page_requests[0].all();
    assert(learned.cursor->count==2);
    for(unsigned i=4;i<16 && learned.cursor->count<6;++i) {
        const auto page=(address>>12)+i;
        bool shared=false;
        for(unsigned j=0;j<4;++j)
            if(PageRequests::bucket(page)==PageRequests::bucket((address>>12)+j))shared=true;
        if(!shared)learned.remember(page);
    }
    assert(learned.cursor->count==6);
    assert(compare(1,false,false).pages==8);
    assert(learned.cursor->count==2);
    p[size*2]=79;
    const auto refreshed=compare(2,false,false);
    assert(!refreshed.reads && refreshed.pages==4);
    // A different ordinary hook used to evict this slot every hit. Crossing
    // the bounded table must still discard predictions on an actual clash.
    assert(compare(1,false,false,8).pages==2);
    assert(compare(1,false,false,0).pages==4);
    assert(compare(2,false,false,Lane::page_request_hooks).pages==2);
    assert(compare(1,false,false,0).pages==2);
    assert(compare(2,false,false,0).pages==4);
    lane->generation.fetch_add(1);
    assert(compare(1,false,false,0).pages==2);
    assert(compare(2,false,false,0).pages==4);
    DWORD old;
    assert(VirtualProtect(p+size*2,size,PAGE_READWRITE|PAGE_GUARD,&old));
    auto fault=compare(2,true,false);
    MEMORY_BASIC_INFORMATION info{};
    assert(fault.reads==1 && VirtualQuery(p+size*2,&info,sizeof info) && info.Protect==(PAGE_READWRITE|PAGE_GUARD));
    const auto changed=address+3*size;
    std::memcpy(p,&changed,8);
    compare(1,false,true);
    assert(VirtualFree(p,0,MEM_RELEASE));
}

// A skill owner can lead to the actor data and then to a managed label.
// No callback pointer may be used a second time by the replay worker.
static void skill_capture_path_limit() {
    CompiledPlan plan;
    plan.raw_profile=true;
    plan.ordinary_scope_edges=0;
    auto& spec=*plan.plan;
    spec.arg_count=spec.arg_mask=1;
    spec.field_count=1;spec.max_bytes=512;spec.max_reads=16;
    auto& f=spec.fields[0];
    f.id=1;f.role=1;f.phase=Phase::entry;f.bytes=8;f.required=false;f.depth=4;
    assert(validate_plan(spec)==Error::ok);
    plan.prepare_ordinary_layout();
    assert(!plan.ordinary.recordable);
    plan.skill_profile=true;
    f.depth=5;plan.prepare_ordinary_layout();
    assert(!plan.ordinary.recordable);
    f.depth=4;plan.prepare_ordinary_layout();
    assert(plan.ordinary.recordable);
    auto lane=std::make_unique<Lane>();
    lane->depth=1;
    Context ctx{};ctx.args_valid=1;ctx.args[0]=0x10000;
    struct Owned {
        unsigned calls=0;
        int fail_at=-1;
        static bool read(void* user,std::uintptr_t at,void* target,std::size_t bytes) noexcept {
            auto& state=*static_cast<Owned*>(user);
            const auto position=state.calls++;
            assert(at==0x10000+position*8 && bytes==8);
            if(state.fail_at==static_cast<int>(position))return false;
            const auto value=at+8;
            std::memcpy(target,&value,8);return true;
        }
    };
    for(int failure: {-1,2,4}) {
        Owned input{0,failure};
        RecordHeader h{};h.depth=h.active=1;h.invocation=1;h.mode_epoch=1;
        h.args=ctx.args;h.arg_mask=1;
        auto& out=lane->snapshot;
        capture_scope_point(plan,Phase::entry,ctx,nullptr,Owned::read,&input,out,h,lane.get(),false,true);
        assert(h.descriptor_version==descriptor::raw_reads && input.calls==(failure==2?3u:5u));
        h.byte_count=out.byte_count;
        std::size_t size=h.byte_count;
        std::array<std::byte,1024> saved{};
        assert(size && size<saved.size());
        std::memcpy(saved.data(),out.bytes.data(),size);
        assert(restore_reads(plan,nullptr,h,saved.data(),saved.size(),size,out));
        assert(out.field_count==1 && out.read_count==input.calls);
        assert(out.fields[0].error==(failure<0?Error::ok:Error::field_unreadable));
        if(failure<0) {
            std::uint64_t last=0;
            std::memcpy(&last,out.bytes.data()+out.byte_count-8,8);
            assert(last==0x10028);
        }
    }
}

int main() {
    SetErrorMode(SEM_NOGPFAULTERRORBOX);
    raw_nested_capture();
    skill_capture_path_limit();
    nested_capture(0);
    nested_capture(1);
    nested_capture(0,true);
    nested_capture(0,false,true);
    for(auto probe:{Probe::unselected,Probe::selected,Probe::without_profile,Probe::cold,
                    Probe::forced,Probe::publication,Probe::startup}) {
        nested_capture(0,false,false,probe);
        nested_capture(1,false,false,probe);
        nested_capture(0,true,false,probe);
        nested_capture(0,false,true,probe);
    }
}
