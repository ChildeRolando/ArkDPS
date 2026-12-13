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
        assert(work.valid && work.reads==expected);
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

int main() {
    SetErrorMode(SEM_NOGPFAULTERRORBOX);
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
