#pragma once
#include <array>
#include <atomic>
#include <cstdint>
#include <optional>

namespace arkdps::capture {
constexpr unsigned timing_lanes=16, timing_hooks=128;
struct CallbackTimingValues {
    std::uint64_t generation=0,samples=0,ticks=0,maximum=0,reads=0,read_bytes=0,enqueued_bytes=0,drops=0;
    std::uint64_t snapshots=0,snapshot_ticks=0;
};
struct CallbackTimingCell {
    std::atomic<std::uint64_t> sequence{0},generation{0},samples{0},ticks{0},maximum{0},reads{0},read_bytes{0},enqueued_bytes{0},drops{0};
    std::atomic<std::uint64_t> snapshots{0},snapshot_ticks{0};
    void record(std::uint64_t birth_generation,std::uint64_t elapsed,std::uint64_t read_count,
                std::uint64_t bytes,std::uint64_t enqueued,bool dropped,
                std::optional<std::uint64_t> snapshot_elapsed=std::nullopt) noexcept {
        sequence.fetch_add(1,std::memory_order_acq_rel);
        if(generation.load(std::memory_order_relaxed)!=birth_generation) {
            samples=0;ticks=0;maximum=0;reads=0;read_bytes=0;enqueued_bytes=0;drops=0;
            snapshots=0;snapshot_ticks=0;
            generation.store(birth_generation,std::memory_order_relaxed);
        }
        samples.store(samples.load(std::memory_order_relaxed)+1,std::memory_order_relaxed);
        ticks.store(ticks.load(std::memory_order_relaxed)+elapsed,std::memory_order_relaxed);
        if(snapshot_elapsed && *snapshot_elapsed<=elapsed) {
            snapshots.store(snapshots.load(std::memory_order_relaxed)+1,std::memory_order_relaxed);
            snapshot_ticks.store(snapshot_ticks.load(std::memory_order_relaxed)+*snapshot_elapsed,std::memory_order_relaxed);
        }
        if(elapsed>maximum.load(std::memory_order_relaxed))maximum.store(elapsed,std::memory_order_relaxed);
        reads.store(reads.load(std::memory_order_relaxed)+read_count,std::memory_order_relaxed);
        read_bytes.store(read_bytes.load(std::memory_order_relaxed)+bytes,std::memory_order_relaxed);
        enqueued_bytes.store(enqueued_bytes.load(std::memory_order_relaxed)+enqueued,std::memory_order_relaxed);
        drops.store(drops.load(std::memory_order_relaxed)+dropped,std::memory_order_relaxed);
        sequence.fetch_add(1,std::memory_order_release);
    }
    std::optional<CallbackTimingValues> snapshot(std::uint64_t live_generation) const noexcept {
        const auto before=sequence.load(std::memory_order_acquire);
        if(before&1) return std::nullopt;
        CallbackTimingValues value{generation.load(std::memory_order_relaxed),samples.load(std::memory_order_relaxed),
            ticks.load(std::memory_order_relaxed),maximum.load(std::memory_order_relaxed),reads.load(std::memory_order_relaxed),
            read_bytes.load(std::memory_order_relaxed),enqueued_bytes.load(std::memory_order_relaxed),drops.load(std::memory_order_relaxed),
            snapshots.load(std::memory_order_relaxed),snapshot_ticks.load(std::memory_order_relaxed)};
        std::atomic_thread_fence(std::memory_order_acquire);
        if(before!=sequence.load(std::memory_order_acquire) || value.generation!=live_generation || !value.samples)
            return std::nullopt;
        return value;
    }
};
// A separate single-writer sequence protects the disjoint read-cost sample.
// Recording a system read cannot invalidate a concurrent 1/128 snapshot.
struct SystemReadTotals {
    std::uint64_t callback_count,read_count,read_qpc,snapshot_qpc;
    std::uint64_t query_count,query_pages,query_accepted,query_qpc;
};
struct SystemReadCell {
    std::atomic<std::uint64_t> sequence{0},generation{0},callbacks{0},reads{0},ticks{0},elapsed{0};
    std::atomic<std::uint64_t> queries{0},pages{0},accepted{0},query_ticks{0};
    void record(std::uint64_t live,std::uint64_t count,std::uint64_t cost,std::uint64_t duration,
                std::uint64_t batches=0,std::uint64_t requested=0,std::uint64_t eligible=0,
                std::uint64_t query_cost=0) noexcept {
        if((!count && !batches) || (!count && cost) || cost>duration || query_cost>duration-cost
                || batches>1 || requested<2*batches || requested>51*batches || eligible>requested
                || (!batches && query_cost))return;
        sequence.fetch_add(1,std::memory_order_acq_rel);
        const bool same=generation.load(std::memory_order_relaxed)==live;
        const auto add=[same](auto& cell,std::uint64_t n) {
            cell.store((same?cell.load(std::memory_order_relaxed):0)+n,std::memory_order_relaxed);
        };
        generation.store(live,std::memory_order_relaxed);
        add(callbacks,1);add(reads,count);add(ticks,cost);add(elapsed,duration);
        add(queries,batches);add(pages,requested);add(accepted,eligible);add(query_ticks,query_cost);
        sequence.fetch_add(1,std::memory_order_release);
    }
    std::optional<SystemReadTotals> snapshot(std::uint64_t live) const noexcept {
        const auto before=sequence.load(std::memory_order_acquire);
        if((before&1) || generation.load(std::memory_order_relaxed)!=live)return std::nullopt;
        SystemReadTotals result{callbacks.load(std::memory_order_relaxed),reads.load(std::memory_order_relaxed),
            ticks.load(std::memory_order_relaxed),elapsed.load(std::memory_order_relaxed),
            queries.load(std::memory_order_relaxed),pages.load(std::memory_order_relaxed),
            accepted.load(std::memory_order_relaxed),query_ticks.load(std::memory_order_relaxed)};
        std::atomic_thread_fence(std::memory_order_acquire);
        if(before!=sequence.load(std::memory_order_acquire) || !result.callback_count)return std::nullopt;
        return result;
    }
};
struct CallbackTimingRegistry {
    struct alignas(64) Random { std::atomic<std::uint32_t> state{0},block{0}; };
    std::array<Random,timing_lanes> random{};
    // One writer per lane. Ticks cover every claimed publication snapshot,
    // snapshot_ticks only those also present in the random callback draws.
    std::array<CallbackTimingCell,timing_lanes> publications{};
    std::array<CallbackTimingCell,timing_lanes*timing_hooks*2> cells{};
    std::array<SystemReadCell,timing_lanes*timing_hooks*2> system_cells{};
    SystemReadCell& system_cell(unsigned lane,unsigned hook,bool leave) noexcept {
        return system_cells[(lane*timing_hooks+hook)*2+leave];
    }
    // One writer per lane. In each block choose one budget position and
    // one disjoint system position per half. Flipping bit 5 of a colliding
    // system position preserves uniformity within each group of 64.
    // Select before binding the hook, independently of what work follows.
    bool select(unsigned lane,bool* system_draw=nullptr) noexcept {
        auto& stream=random[lane];
        auto block=stream.block.load(std::memory_order_relaxed);
        const auto pos=block&127u;
        if(!pos) {
            auto value=stream.state.load(std::memory_order_relaxed);
            if(!value)value=0x9e3779b9u^(lane+1)*0x85ebca6bu;
            value^=value<<13;value^=value>>17;value^=value<<5;
            stream.state.store(value,std::memory_order_relaxed);
            const auto normal=value&127u;
            auto first=(value>>7)&63u,second=64u|((value>>13)&63u);
            if(first==normal)first^=32u;
            if(second==normal)second^=32u;
            // Low 7 bits count positions. Carry at 128 is discarded when
            // the next block starts. Other fields hold the three choices.
            block=(normal<<7)|(first<<14)|(second<<21);
        }
        stream.block.store(block+1,std::memory_order_relaxed);
        if(system_draw)*system_draw=pos==((block>>14)&127u) || pos==(block>>21);
        return pos==((block>>7)&127u);
    }
    CallbackTimingCell& cell(unsigned lane,unsigned hook,bool leave) noexcept {return cells[(lane*timing_hooks+hook)*2+leave];}
};
} // namespace arkdps::capture
