#pragma once

#include "../../native_pc/native_event_runtime/native_capture.h"
#include <cstring>
#include <limits>

// One controller-allocated instance per producer. The probe owns the call
// stack and passes only its live fixture frame. No borrowed pointer is queued.
class OwnedPlan final {
    using Word = std::uint64_t;
    using Plan = arkdps::capture::HookCapturePlan;
    using Phase = arkdps::capture::Phase;
    using Error = arkdps::capture::Error;

    Plan quad_, pair_, apply_, setter_, parent_;
    arkdps::capture::Snapshot snapshot_;
    bool valid_;

    struct Range {
        const volatile Word* address;
        std::size_t bytes;
        bool reject;
    };

    static bool read(void* user, std::uintptr_t address, void* target, std::size_t bytes) noexcept {
        const auto& range = *static_cast<const Range*>(user);
        if (range.reject || !target || address != reinterpret_cast<std::uintptr_t>(range.address)
            || bytes != range.bytes) return false;
        auto* dst = static_cast<std::byte*>(target);
        for (std::size_t i = 0; i < bytes / sizeof(Word); ++i) {
            const Word value = range.address[i];
            std::memcpy(dst + i * sizeof(Word), &value, sizeof(value));
        }
        return true;
    }

    static void field(Plan& plan, Phase phase, unsigned index, unsigned words) noexcept {
        auto& f = plan.fields[plan.field_count++];
        f.id = plan.field_count;
        f.role = index + 1;
        f.phase = phase;
        f.root = phase == Phase::entry ? arkdps::capture::Root::arg : arkdps::capture::Root::entry_ref;
        f.root_index = index;
        f.bytes = words * sizeof(Word);
        plan.max_bytes = f.bytes;
        plan.max_reads = 1;
    }

public:
    OwnedPlan() noexcept {
        // x8 is the entry's indirect result location, never the return register.
        field(quad_, Phase::leave, 8, 4);
        pair_.arg_count = 2;
        pair_.arg_mask = 1u << 1;
        field(pair_, Phase::entry, 1, 2);
        field(pair_, Phase::leave, 1, 2);
        // The two synthetic HP functions have separate signatures. A child
        // entry also snapshots the suspended writer's delta at that instant.
        apply_.arg_count = setter_.arg_count = 1;
        apply_.arg_mask = setter_.arg_mask = 1;
        for (auto phase : {Phase::entry, Phase::leave}) {
            field(apply_, phase, 0, 5);
            field(setter_, phase, 0, 2);
        }
        field(parent_, Phase::checkpoint, 0, 1);
        parent_.fields[0].root = arkdps::capture::Root::parent_ref;
        valid_ = true;
        for (const auto* plan : {&quad_, &pair_, &apply_, &setter_, &parent_})
            valid_ &= arkdps::capture::validate_plan(*plan) == Error::ok;
    }
    OwnedPlan(const OwnedPlan&) = delete;
    OwnedPlan& operator=(const OwnedPlan&) = delete;

    bool valid() const noexcept { return valid_; }

    bool copy(unsigned kind, unsigned phase, Word id, Word parent,
              const volatile Word* address, Word* out, bool reject) noexcept {
        const bool quad = kind == 2 && phase == 1;
        if (!valid_ || !id || phase > 1 || (!quad && kind != 4 && kind != 5)
            || (kind == 5 ? !parent || parent >= id : parent != 0)
            || !address || !out) return false;
        if (quad) return collect<4>(quad_, 0, kind, id, parent, address, out, reject);
        return collect<2>(pair_, phase, kind, id, parent, address, out, reject);
    }

    enum class Hp { modifier, target, setter, parent_delta };
    bool hp(Hp field, unsigned phase, Word id, Word parent,
            const volatile Word* address, Word* out, bool reject) noexcept {
        if (!valid_ || !id || phase > 1 || parent >= id || !address || !out) return false;
        switch (field) {
        case Hp::modifier: return collect<5>(apply_, phase, 6, id, parent, address, out, reject);
        case Hp::target: return collect<2>(pair_, phase, 6, id, parent, address, out, reject);
        case Hp::setter: return parent && collect<2>(setter_, phase, 7, id, parent, address, out, reject);
        case Hp::parent_delta:
            return parent && phase == 0 && collect<1>(parent_, 0, 6, id, parent, address, out, reject);
        }
        return false;
    }

private:
    // Authorization comes from the fixture ABI, independently of the compiled field.
    template<std::size_t Words>
    bool collect(const Plan& plan, unsigned index, unsigned kind, Word id, Word parent,
                 const volatile Word* address, Word* out, bool reject) noexcept {
        const auto src = reinterpret_cast<std::uintptr_t>(address);
        const auto dst = reinterpret_cast<std::uintptr_t>(out);
        const auto& f = plan.fields[index];
        Range range{address, Words * sizeof(Word), reject};
        if (f.bytes != range.bytes) return false;
        const auto limit = std::numeric_limits<std::uintptr_t>::max() - range.bytes;
        if (src % alignof(Word) || dst % alignof(Word) || src > limit || dst > limit
            || (src < dst ? dst - src : src - dst) < range.bytes) return false;

        arkdps::capture::Context context;
        context.invocation_id = id;
        context.parent_invocation_id = parent;
        context.checkpoint = kind;
        if (f.phase == Phase::checkpoint) {
            context.parent_refs[f.root_index] = src;
            context.parent_valid = 1u << f.root_index;
        } else if (f.phase == Phase::entry) {
            context.args[f.root_index] = src;
            context.args_valid = 1u << f.root_index;
        } else {
            context.entry_refs[f.root_index] = src;
            context.entry_valid = 1u << f.root_index;
        }
        if (arkdps::capture::capture(plan, f.phase, context, read, &range, snapshot_) != Error::ok
            || snapshot_.read_count != 1 || snapshot_.byte_count != range.bytes) return false;
        return arkdps::capture::read_snapshot(snapshot_, f.role, kind, f.id, src, out, range.bytes) == Error::ok;
    }
};
