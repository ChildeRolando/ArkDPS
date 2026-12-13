#include "native_capture.h"
#include <algorithm>
#include <cstring>
#include <limits>
#include <type_traits>

namespace arkdps::capture {
namespace {
bool phase_ok(Phase phase) noexcept { return phase == Phase::entry || phase == Phase::leave || phase == Phase::checkpoint; }
Error exhaust_budget(Snapshot& out) noexcept {
    if(out.error==Error::ok||(out.error>=Error::missing_root&&out.error<=Error::changed_guard))
        out.error=Error::budget_exhausted;
    return Error::budget_exhausted;
}
bool address_add(std::uintptr_t base, std::size_t offset, std::uintptr_t& out) noexcept {
    if (offset > std::numeric_limits<std::uintptr_t>::max() - base) return false;
    out = base + offset;
    return true;
}
bool compatible(const Field& a, const Field& b) noexcept {
    return a.kind == b.kind && a.root == b.root && a.root_index == b.root_index
        && a.absolute_address == b.absolute_address && a.depth == b.depth && a.pointer_offsets == b.pointer_offsets && a.offset == b.offset
        && a.bytes == b.bytes && a.max_units == b.max_units && a.expected_class == b.expected_class
        && a.count_field_id == b.count_field_id && a.element_bytes == b.element_bytes && a.max_count == b.max_count
        && a.element_pointer_offset == b.element_pointer_offset && a.stop_at_dynamic == b.stop_at_dynamic
        && a.projection_root == b.projection_root;
}
Error reserve_field_key(Snapshot& out, std::uint16_t id, std::uint32_t checkpoint) noexcept {
    if (!id) return Error::bounds;
    if (out.field_key_count >= max_fields) return exhaust_budget(out);
    const auto key = (static_cast<std::uint64_t>(checkpoint) << 16) | id;
    auto mixed = key;
    mixed ^= mixed >> 33; mixed *= 0xff51afd7ed558ccdULL;
    mixed ^= mixed >> 33; mixed *= 0xc4ceb9fe1a85ec53ULL; mixed ^= mixed >> 33;
    std::size_t slot = mixed & (field_key_slots - 1);
    for (;;) {
        ++out.field_key_probes;
        if (out.field_keys[slot] == key) return Error::invalid_plan;
        if (!out.field_keys[slot]) break;
        slot = (slot + 1) & (field_key_slots - 1);
    }
    out.field_keys[slot] = key;
    out.used_key_slots[out.field_key_count++] = static_cast<std::uint16_t>(slot);
    return Error::ok;
}
struct Writer {
    Snapshot& out;
    ReadMemory reader;
    void* user;
    std::uint32_t byte_budget, read_budget, checkpoint;
    std::uintptr_t attempted_address = 0;
    std::uint32_t attempted_size = 0;
    std::uint32_t next_offset() const noexcept {return out.byte_count;}
    Error raw(std::uintptr_t address, void* target, std::size_t size) noexcept {
        attempted_address = address; attempted_size = static_cast<std::uint32_t>(size);
        if (!size) return Error::ok;
        if (out.read_count >= read_budget || size > byte_budget - out.read_bytes) return exhaust_budget(out);
        ++out.read_count; out.read_bytes += static_cast<std::uint32_t>(size);
        return reader && reader(user, address, target, size) ? Error::ok : Error::field_unreadable;
    }
    Error copy(const Field& field, std::uintptr_t address, std::size_t size) noexcept {
        if (!address) return Error::missing_root;
        std::uintptr_t end;
        if (!address_add(address, size, end)) return Error::bounds;
        if (out.segment_count >= max_segments || size > max_bytes - out.byte_count) return exhaust_budget(out);
        const auto result = raw(address, out.bytes.data() + out.byte_count, size);
        if (result != Error::ok) return result;
        out.segments[out.segment_count++] = {address, field.id, field.role, out.byte_count,
                                            static_cast<std::uint32_t>(size), field.guard_id, checkpoint};
        out.byte_count += static_cast<std::uint32_t>(size);
        return Error::ok;
    }
    Error scalar(const Field& field, std::uintptr_t address, void* value, std::size_t size) noexcept {
        const auto offset = out.byte_count;
        const auto error = copy(field, address, size);
        if (error == Error::ok) std::memcpy(value, out.bytes.data() + offset, size);
        return error;
    }
};
Error captured_count(const HookCapturePlan& plan, std::size_t index, Writer& writer, std::uint32_t& count) noexcept {
    const auto& field = plan.fields[index];
        const Field* count_field = nullptr;
        for (std::size_t previous = 0; previous < index; ++previous)
            if (plan.fields[previous].id == field.count_field_id && plan.fields[previous].phase == field.phase)
                count_field = &plan.fields[previous];
        if (!count_field) return Error::invalid_length;
        const FieldState* count_state = nullptr;
        for (std::size_t previous = 0; previous < writer.out.field_count; ++previous) {
            const auto& state = writer.out.fields[previous];
            if (state.id == count_field->id && state.role == count_field->role && state.checkpoint == writer.checkpoint) count_state = &state;
        }
        if (!count_state || count_state->error != Error::ok
            || count_state->final_segment >= writer.out.segment_count) return Error::invalid_length;
        const auto* count_segment = &writer.out.segments[count_state->final_segment];
        if (count_segment->field_id != count_field->id || count_segment->role != count_field->role
            || count_segment->size != sizeof(std::uint32_t)) return Error::invalid_length;
        writer.attempted_address = count_segment->address; writer.attempted_size = count_segment->size;
        std::memcpy(&count, writer.out.bytes.data() + count_segment->offset, sizeof(count));
        if (count > field.max_count) return Error::invalid_length;
        return Error::ok;

}
// Record every attempted read, including failed fields and closing string
// probes. The worker runs the same field interpreter over those bytes only.
// A typed trace is never a grant to revisit the original address.
struct Recorder {
    Snapshot& out;
    ReadMemory reader;
    void* user;
    std::uintptr_t attempted_address=0;
    std::uint32_t attempted_size=0;
    std::uint32_t next_offset() const noexcept {return out.byte_count+10;}
    Error raw(std::uintptr_t address, void* target, std::size_t size) noexcept {
        if(!size)return Error::ok;
        if(out.read_count>=max_reads || size>max_bytes-out.read_bytes ||
           size+10>max_bytes-out.byte_count || size>=0x8000)return exhaust_budget(out);
        ++out.read_count;out.read_bytes+=size;
        auto* record=out.bytes.data()+out.byte_count;
        const bool good=reader(user,address,record+10,size);
        const std::uint16_t status=size|(good?0:0x8000);
        std::memcpy(record,&address,8);std::memcpy(record+8,&status,2);
        out.byte_count+=10;
        if(!good)return Error::field_unreadable;
        out.byte_count+=size;
        if(target)std::memcpy(target,record+10,size);
        return Error::ok;
    }
    Error copy(const Field&,std::uintptr_t address,std::size_t size) noexcept {
        if(!address)return Error::missing_root;
        if(address>UINTPTR_MAX-size)return Error::bounds;
        return raw(address,nullptr,size);
    }
    Error scalar(const Field& f,std::uintptr_t address,void* value,std::size_t size) noexcept {
        const auto error=copy(f,address,size);
        if(error==Error::ok)std::memcpy(value,out.bytes.data()+out.byte_count-size,size);
        return error;
    }
};
template<class Sink>
Error capture_string(const Field& field, std::uintptr_t address, Sink& writer, bool* matches_dynamic = nullptr) noexcept {
    std::uintptr_t klass = 0, length_address = 0, text = 0;
    std::int32_t length = 0;
    bool has_class = false, has_length = false, has_text = false;
    std::size_t bytes = 0; std::uint32_t text_offset = 0;
    auto finish = [&](Error original) noexcept -> Error {
        const auto failed_address = writer.attempted_address; const auto failed_size = writer.attempted_size;
        std::uintptr_t after_class = 0;
        if (has_class) {
            const auto error = writer.raw(address, &after_class, 8);
            if (error != Error::ok) return error == Error::bounds ? error : Error::changed_guard;
            if (after_class != klass) return Error::changed_guard;
        }
        if (has_length) {
            // The length is immediately followed by UTF-16 units. Re-read
            // exactly the observed ranges at close and check both openings.
            const auto closing_bytes = has_text ? bytes : 0;
            if constexpr(std::is_same_v<Sink,Recorder>) {
                // Last probe of this field. Preserve it verbatim. Only the
                // worker needs the comparison as no later read depends on it.
                return writer.raw(length_address,nullptr,sizeof(length)+closing_bytes);
            }
            std::array<std::byte, sizeof(length) + max_string_units * 2> repeated;
            const auto error = writer.raw(length_address, repeated.data(), sizeof(length) + closing_bytes);
            if (error != Error::ok) return error == Error::bounds ? error : Error::changed_guard;
            if (std::memcmp(&length, repeated.data(), sizeof(length))) {
                writer.attempted_size = sizeof(length);
                return Error::changed_guard;
            }
            if (closing_bytes && std::memcmp(writer.out.bytes.data() + text_offset,
                                              repeated.data() + sizeof(length), closing_bytes)) {
                writer.attempted_address = text;
                writer.attempted_size = static_cast<std::uint32_t>(closing_bytes);
                return Error::changed_guard;
            }
        }
        if (original != Error::ok) {
            writer.attempted_address = failed_address; writer.attempted_size = failed_size;
        }
        return original;
    };
    if (!address_add(address, 16, length_address)) return Error::bounds;
    auto error = writer.scalar(field, address, &klass, 8);
    if (error != Error::ok) return error;
    has_class = true;
    if ((error = writer.scalar(field, length_address, &length, 4)) != Error::ok) return finish(error);
    has_length = true;
    if (!field.expected_class || klass != field.expected_class) return finish(Error::class_mismatch);
    if (length < 0 || length > field.max_units || field.max_units > max_string_units) return finish(Error::invalid_length);
    if (!address_add(address, 20, text)) return finish(Error::bounds);
    text_offset = writer.next_offset(); bytes = static_cast<std::size_t>(length) * 2;
    if ((error = writer.copy(field, text, bytes)) != Error::ok) return finish(error);
    has_text = true;
    if ((error = finish(Error::ok)) != Error::ok) return error;
    if (matches_dynamic) {
        constexpr char16_t key[] = u"dynamic";
        *matches_dynamic = length == 7 && std::memcmp(writer.out.bytes.data() + text_offset, key, 14) == 0;
    }
    return Error::ok;
}
// Each node owns its local witnesses before descending and independently reads
// them again afterwards. A complete tree is one field: any changing branch
// invalidates every byte, rather than retaining a plausible partial roster.
struct ProjectionWitness {
    std::uintptr_t address;
    std::uint32_t offset;
    std::uint16_t size;
};
bool local_error(Error error) noexcept {
    return error == Error::missing_root || error == Error::field_unreadable
        || error == Error::class_mismatch || error == Error::invalid_length;
}
Error projection(const HookCapturePlan&, const Field&, std::uint16_t, std::uintptr_t,
                 Writer&, std::array<std::uint16_t, max_projection_nodes>&, std::size_t) noexcept;
Error projection(const HookCapturePlan&, const Field&, std::uint16_t, std::uintptr_t,
                 Recorder&, std::array<std::uint16_t, max_projection_nodes>&, std::size_t) noexcept;
template<class Sink>
Error projection_body(const HookCapturePlan& plan, const Field& field, std::uint16_t index,
                      std::uintptr_t base, Sink& writer,
                      std::array<std::uint16_t, max_projection_nodes>& visits,
                      std::size_t level) noexcept {
    const auto& node = plan.projections[index];
    std::array<ProjectionWitness, max_depth + 15> witnesses;
    std::size_t witness_count = 0;
    auto own = [&](std::uintptr_t address, void* target, std::size_t size) noexcept -> Error {
        if (witness_count == witnesses.size()) return exhaust_budget(writer.out);
        if (size > max_element_bytes) return Error::bounds;
        auto& witness = witnesses[witness_count];
        witness.address = address; witness.size = static_cast<std::uint16_t>(size);
        witness.offset = writer.next_offset();
        const auto error = writer.copy(field, address, size);
        if (error == Error::ok) {
            ++witness_count;
            if (target && size) std::memcpy(target, writer.out.bytes.data() + witness.offset, size);
        }
        return error;
    };
    auto finish = [&](Error original) noexcept -> Error {
        const auto failed_address = writer.attempted_address;
        const auto failed_size = writer.attempted_size;
        std::array<std::byte, max_element_bytes> repeated;
        for (std::size_t i = 0; i < witness_count;) {
            // Coalesce only consecutive, touching witnesses in this node at close.
            // Every opening already passed the range-overflow check in Writer::copy.
            auto first = witnesses[i].address;
            auto last = first + witnesses[i].size;
            std::size_t end = i + 1;
            while (end < witness_count) {
                const auto& next = witnesses[end];
                const auto next_end = next.address + next.size;
                if (next.address > last || next_end < first) break;
                const auto low = std::min(first, next.address);
                const auto high = std::max(last, next_end);
                if (high - low > repeated.size()) break;
                first = low;
                last = high;
                ++end;
            }
            const auto error = writer.raw(first, repeated.data(), last - first);
            // A failed closing witness is never a row-local unavailable leaf:
            // there is no proof that already traversed pointers stayed valid.
            if (error != Error::ok) return error == Error::bounds ? error : Error::changed_guard;
            do {
                const auto& opening = witnesses[i];
                if (std::memcmp(writer.out.bytes.data() + opening.offset,
                                repeated.data() + (opening.address - first), opening.size)) {
                    writer.attempted_address = opening.address;
                    writer.attempted_size = opening.size;
                    return Error::changed_guard;
                }
            } while (++i < end);
        }
        if (original != Error::ok) {
            writer.attempted_address = failed_address; writer.attempted_size = failed_size;
        }
        return original;
    };
    Error error = Error::ok;
    if (node.parent_byte_offset >= 0) {
        std::uintptr_t flag_address = 0; std::uint8_t flag = 0;
        if (!base || !address_add(base, static_cast<std::uint32_t>(node.parent_byte_offset), flag_address))
            return finish(Error::missing_root);
        if ((error = own(flag_address, &flag, 1)) != Error::ok) return finish(error);
        if (flag != node.parent_byte_value) return finish(Error::ok);
    }
    auto address = base;
    for (std::size_t i = 0; i < node.depth; ++i) {
        if (!address) return finish(node.allow_null ? Error::ok : Error::missing_root);
        std::uintptr_t link = 0;
        if (!address_add(address, node.pointer_offsets[i], link)) return finish(Error::bounds);
        if ((error = own(link, &address, 8)) != Error::ok) return finish(error);
    }
    if (!address) return finish(node.allow_null ? Error::ok : Error::missing_root);
    if (!address_add(address, node.offset, address)) return finish(Error::bounds);
    if (node.gate != TypeGate::none) {
        std::uintptr_t klass = 0;
        if ((error = own(address, &klass, 8)) != Error::ok) return finish(error);
        bool matched = klass == node.expected_class;
        if (node.gate == TypeGate::class_set) {
            const auto first = plan.class_set_entries.begin() + node.class_set_begin;
            matched = std::binary_search(first, first + node.class_set_count, klass);
        }
        for (std::size_t i = 1; !matched && klass && node.gate == TypeGate::ancestor && i < node.ancestry_depth; ++i) {
            std::uintptr_t parent = 0;
            if (!address_add(klass, 0x58, parent)) return finish(Error::bounds);
            if ((error = own(parent, &klass, 8)) != Error::ok) return finish(error);
            matched = klass == node.expected_class;
        }
        if (!matched) return finish(Error::ok);
    }
    if (node.kind == ProjectionKind::utf16) {
        auto string_field = field;
        string_field.expected_class = node.expected_class;
        string_field.max_units = node.max_units;
        error = capture_string(string_field, address, writer);
    } else if (node.kind == ProjectionKind::object) {
        if (node.bytes && (error = own(address, nullptr, node.bytes)) != Error::ok) return finish(error);
        for (std::size_t i = 0; error == Error::ok && i < node.child_count; ++i)
            error = projection(plan, field, static_cast<std::uint16_t>(node.child_begin + i), address,
                               writer, visits, level + 1);
    } else if constexpr (std::is_same_v<Sink,Recorder>) {
        return Error::invalid_plan;
    } else if (node.kind == ProjectionKind::array) {
        std::uintptr_t count_address = 0, items_address = 0, items = 0;
        std::uint32_t count = 0;
        if (!address_add(address, node.count_offset, count_address)
            || (!node.inline_items && !address_add(address, node.items_offset, items_address))) return finish(Error::bounds);
        if ((error = own(count_address, &count, 4)) != Error::ok
            || (!node.inline_items && (error = own(items_address, &items, 8)) != Error::ok)) return finish(error);
        if (node.inline_items) items = address;
        if (count > node.max_count) return finish(Error::invalid_length);
        if (count && !items) return finish(Error::missing_root);
        if (count && !node.child_count && node.element_bytes == 1 && count <= max_element_bytes) {
            // A leaf byte array owns exactly this contiguous union. Keep its
            // opening and closing copies independent, as for each old slot,
            // and retain the count/items/type/parent closing witnesses above.
            // No child traversal or mutable evidence is cached or omitted.
            std::uintptr_t data = 0;
            if (!address_add(items, node.data_offset, data)) return finish(Error::bounds);
            const auto data_offset = writer.out.byte_count;
            if ((error = writer.copy(field, data, count)) != Error::ok) return finish(error);
            std::array<std::byte, max_element_bytes> repeated;
            const auto closing = writer.raw(data, repeated.data(), count);
            if (closing != Error::ok) return finish(closing == Error::bounds ? closing : Error::changed_guard);
            if (std::memcmp(writer.out.bytes.data() + data_offset, repeated.data(), count))
                return finish(Error::changed_guard);
            return finish(Error::ok);
        }
        for (std::size_t i = 0; i < count; ++i) {
            std::uintptr_t slot = 0;
            if (!address_add(items, node.data_offset + i * node.element_bytes, slot)) return finish(Error::bounds);
            const auto slot_offset = writer.out.byte_count;
            if ((error = writer.copy(field, slot, node.element_bytes)) != Error::ok) return finish(error);
            std::int32_t occupancy = 0;
            if (node.skip_negative_i32_offset >= 0)
                std::memcpy(&occupancy, writer.out.bytes.data() + slot_offset + node.skip_negative_i32_offset, 4);
            for (std::size_t j = 0; error == Error::ok && occupancy >= 0 && j < node.child_count; ++j)
                error = projection(plan, field, static_cast<std::uint16_t>(node.child_begin + j), slot,
                                   writer, visits, level + 1);
            const auto failed_address = writer.attempted_address;
            const auto failed_size = writer.attempted_size;
            std::array<std::byte, max_element_bytes> repeated;
            const auto closing = writer.raw(slot, repeated.data(), node.element_bytes);
            if (closing != Error::ok) return finish(closing == Error::bounds ? closing : Error::changed_guard);
            if (std::memcmp(writer.out.bytes.data() + slot_offset, repeated.data(), node.element_bytes))
                return finish(Error::changed_guard);
            if (error != Error::ok) {
                writer.attempted_address = failed_address; writer.attempted_size = failed_size;
                return finish(error);
            }
        }
    } else error = Error::invalid_plan;
    return finish(error);
}
// Only the prevalidated, two-object source tree reaches the recorder.
// Share witness coalescing, early failure and independent closes with the
// field interpreter: a changed first close can suppress a later read.
Error projection(const HookCapturePlan& plan, const Field& field, std::uint16_t index,
                 std::uintptr_t base, Recorder& writer,
                 std::array<std::uint16_t, max_projection_nodes>& visits,
                 std::size_t level) noexcept {
    if (index >= plan.projection_count || index >= 2 || level >= 2
        || plan.projections[index].kind != ProjectionKind::object || plan.projections[index].local_fail_boundary
        || ++visits[index] != 1) return writer.out.error = Error::invalid_plan;
    return projection_body(plan, field, index, base, writer, visits, level);
}
Error projection(const HookCapturePlan& plan, const Field& field, std::uint16_t index,
                 std::uintptr_t base, Writer& writer,
                 std::array<std::uint16_t, max_projection_nodes>& visits,
                 std::size_t level) noexcept {
    if (index >= plan.projection_count || index >= max_projection_nodes || level >= max_projection_depth)
        return Error::invalid_plan;
    const auto& node = plan.projections[index];
    if (++visits[index] > node.max_visits) return exhaust_budget(writer.out);
    if (!node.local_fail_boundary) return projection_body(plan, field, index, base, writer, visits, level);
    // Reserve a separate identity for this one live branch. Static plans only
    // use the lower half of uint16; no address-based coalescing crosses rows.
    if (writer.out.field_count >= max_fields - 1 || !writer.out.next_dynamic_field_id) return exhaust_budget(writer.out);
    auto local = field; local.id = writer.out.next_dynamic_field_id++;
    const auto key_error = reserve_field_key(writer.out, local.id, writer.checkpoint);
    if (key_error != Error::ok) return key_error;
    const auto segment_begin = writer.out.segment_count;
    const auto state_index = writer.out.field_count++;
    const auto field_begin = writer.out.field_count;
    const auto error = projection_body(plan, local, index, base, writer, visits, level);
    if (error != Error::ok) {
        for (std::size_t i = field_begin; i < writer.out.field_count; ++i)
            if (writer.out.fields[i].error == Error::ok) writer.out.fields[i].error = error;
    }
    const auto segment_end = writer.out.segment_count;
    writer.out.fields[state_index] = {local.id, local.role, error,
        static_cast<std::uint16_t>(error == Error::ok && segment_end > segment_begin ? segment_end - 1 : 0xffff),
        error == Error::ok ? 0 : writer.attempted_address, error == Error::ok ? 0 : writer.attempted_size,
        writer.checkpoint, segment_begin, segment_end, field.guard_id,
        field.guard_id ? Guard::member : Guard::none, false};
    return local_error(error) ? Error::ok : error;
}
struct ProjectionBudget { std::size_t bytes = 0, reads = 0, segments = 0, fields = 0; };
Error projection_budget(const HookCapturePlan& plan, std::uint16_t index, std::size_t visits,
                        std::size_t level, std::array<bool, max_projection_nodes>& seen,
                        ProjectionBudget& budget) noexcept {
    if (index >= plan.projection_count || index >= max_projection_nodes || level >= max_projection_depth || seen[index])
        return Error::invalid_plan;
    seen[index] = true;
    const auto& node = plan.projections[index];
    if (node.depth > max_depth || !node.max_visits || node.max_visits > max_projection_visits
        || node.child_begin > plan.projection_count || node.child_count > plan.projection_count - node.child_begin
        || (node.gate != TypeGate::none && node.gate != TypeGate::exact && node.gate != TypeGate::ancestor && node.gate != TypeGate::class_set)
        || ((node.gate == TypeGate::exact || node.gate == TypeGate::ancestor) && !node.expected_class)
        || (node.gate == TypeGate::class_set && (!node.class_set_count || node.expected_class || node.ancestry_depth
            || plan.class_set_entries.size() > max_class_set_entries
            || node.class_set_begin > plan.class_set_entries.size()
            || node.class_set_count > plan.class_set_entries.size() - node.class_set_begin))
        || (node.gate != TypeGate::class_set && (node.class_set_begin || node.class_set_count))
        || (node.gate == TypeGate::ancestor && (!node.ancestry_depth || node.ancestry_depth > 10))
        || node.parent_byte_offset < -1
        || (node.inline_items && (node.kind != ProjectionKind::array || node.items_offset != 0))
        || node.skip_negative_i32_offset < -1
        || (node.skip_negative_i32_offset >= 0 && (node.kind != ProjectionKind::array
            || static_cast<std::size_t>(node.skip_negative_i32_offset) + 4 > node.element_bytes))) return Error::invalid_plan;
    if (node.gate == TypeGate::class_set) {
        const auto end = node.class_set_begin + node.class_set_count;
        for (auto i = node.class_set_begin; i < end; ++i)
            if (!plan.class_set_entries[i] || (i > node.class_set_begin && plan.class_set_entries[i-1] >= plan.class_set_entries[i]))
                return Error::invalid_plan;
    }
    visits = visits < node.max_visits ? visits : node.max_visits;
    if (node.local_fail_boundary) budget.fields += visits;
    const std::size_t gate = node.gate == TypeGate::none ? 0 : node.gate == TypeGate::ancestor ? node.ancestry_depth : 1;
    std::size_t local_bytes = (node.depth + gate) * 8 + (node.parent_byte_offset >= 0 ? 1 : 0);
    std::size_t local_reads = node.depth + gate + (node.parent_byte_offset >= 0 ? 1 : 0);
    std::size_t local_segments = local_reads, children_visits = visits;
    if (node.kind == ProjectionKind::object) {
        if (node.bytes > max_element_bytes) return Error::invalid_plan;
        local_bytes += node.bytes; local_reads += node.bytes ? 1 : 0; local_segments += node.bytes ? 1 : 0;
    } else if (node.kind == ProjectionKind::utf16) {
        if (node.child_count || !node.expected_class || !node.max_units || node.max_units > max_string_units)
            return Error::invalid_plan;
        budget.bytes += visits * 2 * (12 + node.max_units * 2);
        budget.reads += visits * 6; budget.segments += visits * 3;
    } else if (node.kind == ProjectionKind::array) {
        if (!node.element_bytes || node.element_bytes > max_element_bytes || !node.max_count || node.max_count > max_array_elements)
            return Error::invalid_plan;
        local_bytes += node.inline_items ? 4 : 12;
        local_reads += node.inline_items ? 1 : 2;
        local_segments += node.inline_items ? 1 : 2;
        budget.bytes += visits * node.max_count * node.element_bytes * 2;
        budget.reads += visits * node.max_count * 2;
        budget.segments += visits * node.max_count;
        children_visits *= node.max_count;
    } else return Error::invalid_plan;
    budget.bytes += visits * local_bytes * 2; budget.reads += visits * local_reads * 2;
    budget.segments += visits * local_segments;
    if (budget.bytes > plan.max_bytes || budget.reads > plan.max_reads || budget.segments > max_segments || budget.fields > max_fields) return Error::bounds;
    for (std::size_t i = 0; i < node.child_count; ++i) {
        const auto error = projection_budget(plan, static_cast<std::uint16_t>(node.child_begin + i), children_visits,
                                             level + 1, seen, budget);
        if (error != Error::ok) return error;
    }
    return Error::ok;
}
template<class Sink>
Error read_simple(const HookCapturePlan& plan, std::size_t index, const Context& context, Sink& writer, std::uintptr_t& address) noexcept {
    const auto& field = plan.fields[index];
    if (field.root_index >= max_roots || field.depth > max_depth) return Error::invalid_plan;
    const std::array<std::uintptr_t, max_roots>* roots = nullptr;
    std::uint16_t valid = 0;
    std::uintptr_t direct = 0;
    switch (field.root) {
    case Root::arg: roots = &context.args; valid = context.args_valid & plan.arg_mask; break;
    case Root::entry_ref: roots = &context.entry_refs; valid = context.entry_valid; break;
    case Root::parent_ref: roots = &context.parent_refs; valid = context.parent_valid; break;
    case Root::global_slot: roots = &context.globals; valid = context.globals_valid; break;
    case Root::checkpoint_ref: roots = &context.checkpoint_refs; valid = context.checkpoint_valid; break;
    case Root::return_value:
        if (!context.return_valid) return Error::missing_root;
        direct = context.return_value; break;
    case Root::absolute: direct = field.absolute_address; break;
    default: return Error::invalid_plan;
    }
    if (roots && !(valid & (1u << field.root_index))) return Error::missing_root;
    address = roots ? (*roots)[field.root_index] : direct;
    for (std::size_t depth = 0; depth < field.depth; ++depth) {
        std::uintptr_t location;
        if (!address || !address_add(address, field.pointer_offsets[depth], location)) return Error::missing_root;
        const auto error = writer.scalar(field, location, &address, sizeof(address));
        if (error != Error::ok) return error;
    }
    if (!address || !address_add(address, field.offset, address)) return Error::missing_root;
    return Error::ok;
}
Error field_capture(const HookCapturePlan& plan, std::size_t index, const Context& context, Writer& writer) noexcept {
    std::uintptr_t address=0;
    const auto status=read_simple(plan,index,context,writer,address);
    if(status!=Error::ok)return status;
    const auto& field=plan.fields[index];
    if (field.kind == Kind::bytes) return writer.copy(field, address, field.bytes);
    if (field.kind == Kind::projection_tree) {
        std::array<std::uint16_t, max_projection_nodes> visits{};
        return projection(plan, field, field.projection_root, address, writer, visits, 0);
    }
    if (field.kind == Kind::counted_bytes || field.kind == Kind::utf16_array) {
        std::uint32_t count = 0;
        auto error = captured_count(plan, index, writer, count);
        if (error != Error::ok) return error;
        if (!count) return writer.copy(field, address, 0);
        if (field.kind == Kind::counted_bytes)
            return writer.copy(field, address, static_cast<std::size_t>(count) * field.element_bytes);
        if (count > max_array_elements || field.element_bytes > max_element_bytes
            || field.element_pointer_offset > field.element_bytes
            || sizeof(std::uintptr_t) > static_cast<std::size_t>(field.element_bytes - field.element_pointer_offset))
            return Error::invalid_plan;
        for (std::size_t element = 0; element < count; ++element) {
            std::uintptr_t slot = 0;
            if (!address_add(address, element * field.element_bytes, slot)) return Error::bounds;
            const auto slot_offset = writer.out.byte_count;
            if ((error = writer.copy(field, slot, field.element_bytes)) != Error::ok) return error;
            std::uintptr_t string = 0;
            std::memcpy(&string, writer.out.bytes.data() + slot_offset + field.element_pointer_offset, sizeof(string));
            bool matched = false;
            if (string && (error = capture_string(field, string, writer, &matched)) != Error::ok) return error;
            std::array<std::byte, max_element_bytes> repeated;
            if ((error = writer.raw(slot, repeated.data(), field.element_bytes)) != Error::ok) return error;
            if (std::memcmp(writer.out.bytes.data() + slot_offset, repeated.data(), field.element_bytes)) return Error::changed_guard;
            if (field.stop_at_dynamic && matched) break;
        }
        return Error::ok;
    }
    if (field.kind != Kind::utf16) return Error::invalid_plan;
    return capture_string(field, address, writer);
}
}

void record_simple(const HookCapturePlan& plan,const Context& context,ReadMemory reader,void* user,
                   Snapshot& out,std::uint16_t first,std::uint16_t end) noexcept {
    Recorder writer{out,reader,user};
    for(unsigned i=first;i<end;++i) {
        const auto& f=plan.fields[i];
        std::uintptr_t address=0;
        if(read_simple(plan,i,context,writer,address)!=Error::ok)continue;
        if(f.kind==Kind::bytes)writer.copy(f,address,f.bytes);
        else if(f.kind==Kind::utf16)capture_string(f,address,writer);
        else if(f.kind==Kind::projection_tree) {
            std::array<std::uint16_t,max_projection_nodes> visits{};
            projection(plan,f,f.projection_root,address,writer,visits,0);
        } else {out.error=Error::invalid_plan;return;}
    }
}

Error validate_plan(const HookCapturePlan& plan) noexcept {
    if (plan.schema_version != 1 || plan.field_count > max_fields || plan.arg_count > max_roots
        || plan.projection_count > max_projection_nodes
        || !plan.max_bytes || plan.max_bytes > max_bytes || !plan.max_reads || plan.max_reads > max_reads
        || (plan.arg_count < max_roots && (plan.arg_mask >> plan.arg_count))) return Error::invalid_plan;
    std::array<std::array<int, max_guards>, 3> before{}, after{};
    for (auto& phase : before) phase.fill(-1);
    for (auto& phase : after) phase.fill(-1);
    // Sparse member updates still validate the complete assembled graph.
    // Static IDs are bounded and unique across all phases of a plan.
    std::array<std::uint64_t, dynamic_field_id_begin/64> ids{};
    std::array<std::size_t, 3> bytes{}, segments{}, reads{}, states{};
    for (std::size_t i = 0; i < plan.field_count; ++i) {
        const auto& field = plan.fields[i];
        if (!field.id || field.id >= dynamic_field_id_begin || !field.role || !phase_ok(field.phase) || field.root_index >= max_roots
            || field.depth > max_depth || field.guard_id >= max_guards
            || (field.root != Root::arg && field.root != Root::entry_ref && field.root != Root::parent_ref && field.root != Root::global_slot
                && field.root != Root::return_value && field.root != Root::checkpoint_ref && field.root != Root::absolute)
            || (field.root == Root::absolute && !field.absolute_address)
            || (field.root == Root::return_value && field.phase != Phase::leave)
            || (field.root == Root::arg && !(plan.arg_mask & (1u << field.root_index)))
            || ((field.guard == Guard::none) != (field.guard_id == 0))) return Error::invalid_plan;
        auto& word=ids[field.id/64];
        const auto bit=std::uint64_t{1}<<(field.id%64);
        if (word & bit) return Error::invalid_plan;
        word |= bit;
        if (field.stop_at_dynamic && field.kind != Kind::utf16_array) return Error::invalid_plan;
        auto n = field.bytes;
        std::size_t count = field.depth + 1, read_count = field.depth + 1, state_count = 1;
        if (field.kind == Kind::projection_tree) {
            ProjectionBudget budget;
            std::array<bool, max_projection_nodes> seen{};
            const auto error = projection_budget(plan, field.projection_root, 1, 0, seen, budget);
            if (error != Error::ok) return error;
            n = static_cast<std::uint32_t>(budget.bytes); count = field.depth + budget.segments;
            read_count = field.depth + budget.reads; state_count += budget.fields;
        } else if (field.kind == Kind::utf16) {
            if (!field.expected_class || !field.max_units || field.max_units > max_string_units) return Error::invalid_plan;
            n = 2 * (12 + field.max_units * 2); count += 2; read_count = field.depth + 6;
        } else if (field.kind == Kind::counted_bytes || field.kind == Kind::utf16_array) {
            bool found = false;
            for (std::size_t j = 0; j < i; ++j) {
                const auto& prior = plan.fields[j];
                found |= prior.id == field.count_field_id && prior.kind == Kind::bytes
                    && prior.phase == field.phase && prior.bytes == sizeof(std::uint32_t)
                    && field.guard_id != 0 && prior.guard_id == field.guard_id;
            }
            if (!found || !field.element_bytes || !field.max_count) return Error::invalid_plan;
            n = static_cast<std::uint32_t>(field.element_bytes) * field.max_count;
            if (field.kind == Kind::utf16_array) {
                if (field.max_count > max_array_elements || field.element_bytes > max_element_bytes
                    || field.element_pointer_offset > field.element_bytes
                    || sizeof(std::uintptr_t) > static_cast<std::size_t>(field.element_bytes - field.element_pointer_offset)
                    || !field.expected_class || !field.max_units || field.max_units > max_string_units) return Error::invalid_plan;
                n = field.max_count * (2 * field.element_bytes + 2 * (12 + field.max_units * 2));
                count = field.depth + field.max_count * 4;
                read_count = field.depth + field.max_count * 8;
            }
        } else if (field.kind != Kind::bytes || !n) return Error::invalid_plan;
        const auto phase = static_cast<std::size_t>(field.phase);
        bytes[phase] += field.depth * sizeof(std::uintptr_t) + n;
        segments[phase] += count; reads[phase] += read_count; states[phase] += state_count;
        if (bytes[phase] > plan.max_bytes || reads[phase] > plan.max_reads || segments[phase] > max_segments || states[phase] > max_fields) return Error::bounds;
        if (field.guard == Guard::before || field.guard == Guard::after) {
            auto& slot = (field.guard == Guard::before ? before : after)[phase][field.guard_id];
            if (slot != -1) return Error::invalid_plan;
            slot = static_cast<int>(i);
        } else if (field.guard != Guard::none && field.guard != Guard::member) return Error::invalid_plan;
    }
    for (std::size_t i = 0; i < plan.field_count; ++i) {
        const auto& field = plan.fields[i];
        if (!field.guard_id) continue;
        const auto a = before[static_cast<std::size_t>(field.phase)][field.guard_id];
        const auto b = after[static_cast<std::size_t>(field.phase)][field.guard_id];
        if (a < 0 || b <= a || !compatible(plan.fields[a], plan.fields[b])
            || (field.guard == Guard::member && !(a < static_cast<int>(i) && static_cast<int>(i) < b))) return Error::invalid_plan;
    }
    return Error::ok;
}

Error capture_begin(Snapshot& out, Phase phase, const Context& context,
                    std::uint32_t byte_budget, std::uint32_t read_budget) noexcept {
    // Reset only groups actually touched by the previous session. The large
    // owned byte/segment/field arenas are preallocated and never cleared here.
    if (out.guard_count > max_guards) return Error::invalid_plan;
    for (std::size_t i = 0; i < out.guard_count; ++i) out.guard_seen[out.guard_ids[i]] = false;
    out.guard_count = 0; out.guard_valid[0] = true;
    if (out.field_key_count > max_fields) return Error::invalid_plan;
    for (std::size_t i = 0; i < out.field_key_count; ++i) out.field_keys[out.used_key_slots[i]] = 0;
    out.field_key_count = 0; out.field_key_probes = 0; out.next_dynamic_field_id = dynamic_field_id_begin;
    out.segment_count = out.field_count = 0; out.byte_count = 0; out.read_count = out.read_bytes = 0;
    out.error = Error::ok; out.session_open = true; out.finalized = false;
    out.phase = phase; out.checkpoint = context.checkpoint;
    out.invocation_id = context.invocation_id; out.parent_invocation_id = context.parent_invocation_id;
    out.byte_budget = byte_budget; out.read_budget = read_budget;
    if (!phase_ok(phase)) return out.error = Error::invalid_phase;
    if (!byte_budget || byte_budget > max_bytes || !read_budget || read_budget > max_reads)
        return out.error = Error::invalid_plan;
    return Error::ok;
}
Error capture_append(const HookCapturePlan& plan, Phase phase, const Context& context,
                     ReadMemory reader, void* user, Snapshot& out,
                     std::uint16_t field_begin, std::uint16_t field_end, bool optional) noexcept {
    if (!out.session_open || out.finalized) return Error::invalid_plan;
    if (!phase_ok(phase)) return out.error = Error::invalid_phase;
    if (field_end == 0xffff) field_end = plan.field_count;
    if (plan.field_count > max_fields || plan.schema_version != 1 || !reader
        || field_begin > field_end || field_end > plan.field_count)
        return out.error = Error::invalid_plan;
    // Plan budgets constrain each append too, but never reset the raw record's
    // cumulative work counters. Whole-session budgets are the hard boundary.
    if (!plan.max_bytes || plan.max_bytes > max_bytes || !plan.max_reads || plan.max_reads > max_reads)
        return out.error = Error::invalid_plan;
    const auto first_reads = out.read_count, first_bytes = out.read_bytes;
    const auto byte_limit = first_bytes + plan.max_bytes < out.byte_budget ? first_bytes + plan.max_bytes : out.byte_budget;
    const auto read_limit = first_reads + plan.max_reads < out.read_budget ? first_reads + plan.max_reads : out.read_budget;
    Writer writer{out, reader, user, byte_limit, read_limit, context.checkpoint};
    for (std::size_t i = field_begin; i < field_end; ++i) {
        const auto& field = plan.fields[i];
        if (field.phase != phase) continue;
        if (field.guard_id >= max_guards) return out.error = Error::bounds;
        if (out.field_count >= max_fields) return exhaust_budget(out);
        if (!field.id || field.id >= dynamic_field_id_begin) return out.error = Error::invalid_plan;
        const auto key_error = reserve_field_key(out, field.id, context.checkpoint);
        if (key_error != Error::ok) return out.error = key_error;
        if (field.guard_id && !out.guard_seen[field.guard_id]) {
            out.guard_seen[field.guard_id] = true; out.guard_valid[field.guard_id] = true;
            out.guards[field.guard_id] = GuardState{};
            out.guard_ids[out.guard_count++] = field.guard_id;
        }
        const auto begin = out.segment_count;
        const auto local_field_begin = out.field_count;
        writer.attempted_address = 0; writer.attempted_size = 0;
        auto error = field_capture(plan, i, context, writer);
        if (out.read_count - first_reads > plan.max_reads || out.read_bytes - first_bytes > plan.max_bytes)
            error = exhaust_budget(out);
        if (error != Error::ok) {
            for (std::size_t f = local_field_begin; f < out.field_count; ++f)
                if (out.fields[f].error == Error::ok) out.fields[f].error = error;
        }
        if (out.field_count >= max_fields) return exhaust_budget(out);
        const auto state_index = out.field_count++;
        auto& state = out.fields[state_index];
        state = {field.id, field.role, error,
            static_cast<std::uint16_t>(error == Error::ok && out.segment_count > begin ? out.segment_count - 1 : 0xffff),
            error == Error::ok ? 0 : writer.attempted_address, error == Error::ok ? 0 : writer.attempted_size,
            context.checkpoint, begin, out.segment_count, field.guard_id, field.guard, field.required&&!optional};
        if (error!=Error::ok&&((state.required&&out.error==Error::ok)
                ||(out.error==Error::budget_exhausted&&(error==Error::invalid_plan||error==Error::invalid_phase
                    ||error==Error::bounds||error==Error::missing_plan_field||error==Error::ambiguous_read))))out.error=error;
        if (field.guard_id) {
            if (error != Error::ok) out.guard_valid[field.guard_id] = false;
            auto& group = out.guards[field.guard_id];
            if (field.guard == Guard::before) {
                if (group.before != 0xffff) return out.error = Error::invalid_plan;
                group.before = state_index;
            } else if (field.guard == Guard::after) {
                if (group.after != 0xffff) return out.error = Error::invalid_plan;
                group.after = state_index;
            }
        }
    }
    return out.error;
}
Error capture_finalize(Snapshot& out) noexcept {
    if (!out.session_open || out.finalized) return Error::invalid_plan;
    for (std::size_t i = 0; i < out.guard_count; ++i) {
        const auto id = out.guard_ids[i]; const auto& group = out.guards[id];
        bool equal = group.before != 0xffff && group.after != 0xffff
            && group.before < group.after && out.guard_valid[id];
        if (equal) {
            const auto& a = out.fields[group.before]; const auto& b = out.fields[group.after];
            equal = a.checkpoint == b.checkpoint
                && a.segment_end - a.segment_begin == b.segment_end - b.segment_begin;
            for (std::size_t n = 0; equal && n < static_cast<std::size_t>(a.segment_end - a.segment_begin); ++n) {
                const auto& x = out.segments[a.segment_begin + n];
                const auto& y = out.segments[b.segment_begin + n];
                equal = x.address == y.address && x.size == y.size
                    && std::memcmp(out.bytes.data() + x.offset, out.bytes.data() + y.offset, x.size) == 0;
            }
        }
        out.guard_valid[id] = equal;
    }
    for (std::size_t i = 0; i < out.field_count; ++i) {
        auto& field = out.fields[i];
        if (field.guard_id && field.guard == Guard::member) {
            const auto& group = out.guards[field.guard_id];
            if (!(group.before < i && i < group.after)) out.guard_valid[field.guard_id] = false;
        }
    }
    for (std::size_t i = 0; i < out.field_count; ++i) {
        auto& field = out.fields[i];
        if (field.guard_id && !out.guard_valid[field.guard_id]) {
            if (field.error == Error::ok) field.error = Error::changed_guard;
            if (field.required && out.error == Error::ok) out.error = Error::changed_guard;
        }
    }
    out.finalized = true; out.session_open = false;
    return out.error;
}
Error capture(const HookCapturePlan& plan, Phase phase, const Context& context,
              ReadMemory reader, void* user, Snapshot& out) noexcept {
    const auto error = capture_begin(out, phase, context, plan.max_bytes, plan.max_reads);
    if (error != Error::ok) return error;
    capture_append(plan, phase, context, reader, user, out);
    return capture_finalize(out);
}

Error read_snapshot(const Snapshot& snapshot, std::uint16_t role, std::uint32_t checkpoint,
                    std::uint16_t field_id, std::uintptr_t address, void* target, std::size_t size) noexcept {
    if (!snapshot.finalized || (!target && size) || snapshot.field_count > max_fields
        || snapshot.segment_count > max_segments || snapshot.byte_count > max_bytes) return Error::missing_plan_field;
    const FieldState* field = nullptr;
    for (std::size_t i = 0; i < snapshot.field_count; ++i)
        if (snapshot.fields[i].id == field_id && snapshot.fields[i].role == role && snapshot.fields[i].checkpoint == checkpoint) field = &snapshot.fields[i];
    if (!field) return Error::missing_plan_field;
    if (field->error != Error::ok) return field->error;
    const std::byte* selected = nullptr;
    for (std::size_t i = 0; i < snapshot.segment_count; ++i) {
        const auto& segment = snapshot.segments[i];
        if (segment.field_id != field_id || segment.role != role || segment.checkpoint != checkpoint || address < segment.address) continue;
        const auto delta = address - segment.address;
        if (delta > segment.size || size > segment.size - delta) continue;
        if (segment.offset > snapshot.byte_count || segment.size > snapshot.byte_count - segment.offset
            || segment.guard_id >= max_guards || !snapshot.guard_valid[segment.guard_id]) return Error::changed_guard;
        const auto* value = snapshot.bytes.data() + segment.offset + delta;
        if (selected && std::memcmp(selected, value, size)) return Error::ambiguous_read;
        selected = value;
    }
    if (!selected) return Error::missing_plan_field;
    if (size) std::memcpy(target, selected, size);
    return Error::ok;
}
}
