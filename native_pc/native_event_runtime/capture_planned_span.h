#pragma once
#include <algorithm>
#include <array>
#include <atomic>
#include <cstdint>
#include <optional>

namespace arkdps::capture {
struct PlannedHpSpan {
    std::uint64_t first_ticket=0, last_ticket=0, thread_birth=0, mode_epoch=0;
    std::uint32_t hook_id=0, lane=0, thread_id=0;
    bool first_is_entry=false;

    bool entry_at(std::uint64_t ticket) const noexcept {
        return first_is_entry != ((ticket-first_ticket)%2 != 0);
    }
};

// Single producer, single consumer. The producer exposes the first edge and
// each extension immediately. The consumer can finish the current prefix but
// does not release its slot while the producer can still extend it.
class PlannedHpSpanQueue {
    struct Slot {
        PlannedHpSpan identity;
        std::atomic<std::uint64_t> last{0};
    };
public:
    // At 300k edges/s, half a second with 5% ordinary barriers and one
    // timing sample per 64 simple edges can split nearly 10k intervals.
    // These fixed slots participate in CaptureLanes' existing byte budget.
    static constexpr std::size_t capacity=16384;
    static constexpr std::size_t descriptor_bytes() noexcept { return sizeof(Slot); }
    enum class Write { full, created, extended };

    Write push(const PlannedHpSpan& edge) noexcept {
        if(open_) {
            auto& slot=slots_[(written_-1)%capacity];
            const auto& id=slot.identity;
            if(last_!=UINT64_MAX && edge.first_ticket==last_+1
                    && edge.first_is_entry==id.entry_at(edge.first_ticket)
                    && edge.thread_birth==id.thread_birth && edge.mode_epoch==id.mode_epoch
                    && edge.hook_id==id.hook_id && edge.lane==id.lane && edge.thread_id==id.thread_id) {
                last_=edge.first_ticket;
                slot.last.store(last_,std::memory_order_release);
                return Write::extended;
            }
            seal();
        }
        if(written_-released_.load(std::memory_order_acquire)>=capacity)return Write::full;
        auto& slot=slots_[written_%capacity];
        slot.identity=edge;
        last_=edge.first_ticket;
        slot.last.store(last_,std::memory_order_relaxed);
        ++written_;open_=true;
        published_.store(written_,std::memory_order_release);
        return Write::created;
    }
    void seal() noexcept {
        if(open_) {
            sealed_.store(written_,std::memory_order_release);
            open_=false;
        }
    }
    std::optional<PlannedHpSpan> peek() noexcept {
        while(read_!=published_.load(std::memory_order_acquire)) {
            auto& slot=slots_[read_%capacity];
            // Observe sealing before loading the extent. Otherwise an old
            // extent plus a new seal could retire the final appended edge.
            const bool sealed=read_<sealed_.load(std::memory_order_acquire);
            const auto last=slot.last.load(std::memory_order_acquire);
            auto span=slot.identity;
            if(offset_<=last-span.first_ticket) {
                const auto first=span.first_ticket+offset_;
                span.first_is_entry=span.entry_at(first);
                span.first_ticket=first;span.last_ticket=last;
                return span;
            }
            if(!sealed)break;
            offset_=0;
            released_.store(++read_,std::memory_order_release);
        }
        return std::nullopt;
    }
    std::optional<PlannedHpSpan> take(std::uint64_t expected,std::uint64_t limit) noexcept {
        auto span=peek();
        if(!span || span->first_ticket!=expected || expected>limit)return std::nullopt;
        span->last_ticket=(std::min)(span->last_ticket,limit);
        offset_+=span->last_ticket-expected+1;
        return span;
    }
    // Only when no producer or consumer can touch this lane.
    void discard_quiescent() noexcept {
        seal();read_=written_;offset_=0;
        released_.store(read_,std::memory_order_release);
    }
    void reset_quiescent() noexcept {
        open_=false;read_=written_=offset_=last_=0;
        sealed_.store(0,std::memory_order_relaxed);
        released_.store(0,std::memory_order_relaxed);
        published_.store(0,std::memory_order_relaxed);
    }
    struct Storage { std::uint64_t created,released; };
    Storage storage() const noexcept {
        const auto released=released_.load(std::memory_order_acquire);
        return {published_.load(std::memory_order_acquire),released};
    }
    std::size_t allocated_slots() const noexcept {
        const auto snapshot=storage();
        return static_cast<std::size_t>(snapshot.created-snapshot.released);
    }
private:
    static_assert(std::atomic<std::uint64_t>::is_always_lock_free);
    std::array<Slot,capacity> slots_{};
    alignas(64) std::atomic<std::uint64_t> published_{0}, sealed_{0};
    std::uint64_t written_=0,last_=0;
    bool open_=false;
    alignas(64) std::atomic<std::uint64_t> released_{0};
    std::uint64_t read_=0,offset_=0;
};
} // namespace arkdps::capture
