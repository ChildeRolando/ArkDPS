#include "engine_capture_plan.h"
#include <cassert>
#include <cstring>
#include <iostream>

using namespace arkdps::capture;
using J = nlohmann::json;

struct Memory {
    static constexpr std::uintptr_t base = 0x10000;
    std::array<std::byte, 4096> bytes{};
    unsigned reads = 0, pointer_slot_reads = 0;
    bool change_count = false, replace_slot = false, missing_child = false;
    template<class T> void set(std::size_t at, T value) {
        std::memcpy(bytes.data() + at, &value, sizeof(value));
    }
    void initialize(bool inlined) {
        bytes.fill(std::byte{});
        reads = pointer_slot_reads = 0;
        change_count = replace_slot = missing_child = false;
        set<std::uintptr_t>(0, 0x8000);
        set<std::uintptr_t>(0x10, inlined ? 0xdead0000 : base + 0x400);
        set<std::uint32_t>(0x18, 2);
        const auto data = inlined ? 0x20 : 0x420;
        set<std::uintptr_t>(data, base + 0x200);
        set<std::uintptr_t>(data + 8, base + 0x300);
        set<std::uintptr_t>(0x200, 0x9000);
        set<std::uintptr_t>(0x300, 0x9000);
        set<std::uint32_t>(0x208, 7);
        set<std::uint32_t>(0x308, 9);
    }
    static bool read(void* opaque, std::uintptr_t at, void* out, std::size_t size) noexcept {
        auto& self = *static_cast<Memory*>(opaque);
        ++self.reads;
        if (at == base + 0x10) ++self.pointer_slot_reads;
        if (self.change_count && at == base + 0x300) {
            self.change_count = false;
            self.set<std::uint32_t>(0x18, 3);
        }
        if (self.replace_slot && at == base + 0x200) {
            self.replace_slot = false;
            self.set<std::uintptr_t>(0x20, base + 0x300);
        }
        if (self.missing_child && at == base + 0x300) return false;
        if (at < base || at - base > self.bytes.size() || size > self.bytes.size() - (at - base))
            return false;
        std::memcpy(out, self.bytes.data() + at - base, size);
        return true;
    }
};

J source(bool inlined) {
    J array = {{"kind", "array"}, {"gate", "exact"}, {"expected_class", "0x8000"},
        {"count_offset", 0x18}, {"items_offset", inlined ? 0 : 0x10}, {"data_offset", 0x20},
        {"element_bytes", 8}, {"max_count", 2}, {"child_begin", 1}, {"child_count", 1}};
    if (inlined) array["inline_items"] = true;
    return {{"schema_version", 1}, {"complete", true}, {"abi", "win64-gp"}, {"address", "0x2000"},
        {"arg_count", 1}, {"arg_mask", 1}, {"max_bytes", 4096}, {"max_reads", 128},
        {"globals", J::array()}, {"profile", "owned"}, {"required_projections", J::array()},
        {"projections", J::array({array, {{"kind", "object"}, {"pointer_offsets", J::array({0})},
            {"gate", "exact"}, {"expected_class", "0x9000"}, {"bytes", 12}, {"max_visits", 2}}})},
        {"fields", J::array({{{"field_id", 1}, {"role", "body"}, {"phase", "entry"}, {"root", "arg"},
            {"root_index", 0}, {"offset", 0}, {"bytes", 0}, {"kind", "projection_tree"},
            {"projection_root", 0}, {"pointer_offsets", J::array()}, {"guard_id", 0},
            {"guard_side", "none"}, {"required", true}}})}};
}

int main() {
    auto inlined = compile_plan(source(true), 0x2000);
    auto legacy = compile_plan(source(false), 0x2000);
    auto explicit_false = source(false);
    explicit_false["projections"][0]["inline_items"] = false;
    auto old_false = compile_plan(explicit_false, 0x2000);
    assert(inlined.plan->projections[0].inline_items);
    assert(!legacy.plan->projections[0].inline_items && !old_false.plan->projections[0].inline_items);
    Context context;
    context.args[0] = Memory::base; context.args_valid = 1;
    context.invocation_id = 101; context.parent_invocation_id = 100;
    static Snapshot snapshot, baseline;
    Memory memory;
    memory.initialize(true);
    assert(capture(*inlined.plan, Phase::entry, context, Memory::read, &memory, snapshot) == Error::ok);
    assert(memory.pointer_slot_reads == 0); // Inline data must not be treated as an items pointer.
    const auto live_reads = memory.reads;
    memory.bytes.fill(std::byte{0xee});
    std::uint32_t first = 0, second = 0;
    assert(read_snapshot(snapshot, 1, 0, 1, Memory::base + 0x208, &first, 4) == Error::ok && first == 7);
    assert(read_snapshot(snapshot, 1, 0, 1, Memory::base + 0x308, &second, 4) == Error::ok && second == 9);
    assert(memory.reads == live_reads); // Worker owns the captured bytes, not live memory.

    memory.initialize(false);
    assert(capture(*legacy.plan, Phase::entry, context, Memory::read, &memory, baseline) == Error::ok);
    memory.initialize(false);
    assert(capture(*old_false.plan, Phase::entry, context, Memory::read, &memory, snapshot) == Error::ok);
    assert(snapshot.byte_count == baseline.byte_count && snapshot.read_count == baseline.read_count);
    assert(snapshot.segment_count == baseline.segment_count && snapshot.field_count == baseline.field_count);
    assert(std::memcmp(snapshot.bytes.data(), baseline.bytes.data(), snapshot.byte_count) == 0);

    memory.initialize(true); memory.set<std::uint32_t>(0x18, 0);
    assert(capture(*inlined.plan, Phase::entry, context, Memory::read, &memory, snapshot) == Error::ok);
    assert(memory.pointer_slot_reads == 0);
    assert(read_snapshot(snapshot, 1, 0, 1, Memory::base + 0x208, &first, 4) != Error::ok);
    memory.initialize(true); memory.set<std::uint32_t>(0x18, 3);
    assert(capture(*inlined.plan, Phase::entry, context, Memory::read, &memory, snapshot) == Error::invalid_length);
    assert(read_snapshot(snapshot, 1, 0, 1, Memory::base + 0x208, &first, 4) != Error::ok);
    memory.initialize(true); memory.change_count = true;
    assert(capture(*inlined.plan, Phase::entry, context, Memory::read, &memory, snapshot) == Error::changed_guard);
    assert(read_snapshot(snapshot, 1, 0, 1, Memory::base + 0x208, &first, 4) != Error::ok);
    memory.initialize(true); memory.replace_slot = true;
    assert(capture(*inlined.plan, Phase::entry, context, Memory::read, &memory, snapshot) == Error::changed_guard);
    assert(read_snapshot(snapshot, 1, 0, 1, Memory::base + 0x208, &first, 4) != Error::ok);
    memory.initialize(true); memory.missing_child = true;
    assert(capture(*inlined.plan, Phase::entry, context, Memory::read, &memory, snapshot) == Error::field_unreadable);
    assert(read_snapshot(snapshot, 1, 0, 1, Memory::base + 0x208, &first, 4) != Error::ok);

    auto reject = [&](J value) {
        bool rejected = false;
        try { (void)compile_plan(value, 0x2000); } catch (const std::exception&) { rejected = true; }
        assert(rejected);
    };
    for (const auto& bad_flag : {J(1), J("true"), J(nullptr)}) {
        auto bad = source(true); bad["projections"][0]["inline_items"] = bad_flag; reject(bad);
    }
    { auto bad = source(true); bad["projections"][0]["items_offset"] = 0x10; reject(bad); }
    { auto bad = source(true); bad["projections"][0]["kind"] = "object"; reject(bad); }
    { auto bad = source(true); bad["max_reads"] = 1; reject(bad); }
    inlined.plan->projections[0].items_offset = 8;
    assert(validate_plan(*inlined.plan) == Error::invalid_plan);
    inlined.plan->projections[0].items_offset = 0;
    inlined.plan->projections[0].kind = ProjectionKind::object;
    assert(validate_plan(*inlined.plan) == Error::invalid_plan);
    std::cout << "PASS inline array: owned values, explicit zero, legacy equality, count/slot guards, missing child, strict parser/budget\n";
}
