#pragma once
#include <cstddef>
#include <cstdint>
// QuickJS's default allocator refuses every allocation once malloc_size would
// exceed malloc_limit, and after each collection js_trigger_gc resets the next
// threshold to 1.5x the live heap. Once the live heap passes two thirds of the
// limit that threshold lands beyond the limit itself, so js_trigger_gc can
// never fire again: the heap then grows monotonically until an allocation
// returns NULL and the whole probe dies. The worker therefore re-derives the
// threshold after every collection it runs and always keeps it strictly
// between the live heap and the limit.
namespace arkdps::gc {
constexpr std::size_t memory_limit = 512ull * 1024 * 1024;
// Collect from half the limit: a collection that finds a healthy heap keeps
// its 1.5x hysteresis under the limit, so the normal path never parks.
constexpr std::size_t collect_watermark = memory_limit / 2;
// Never make the collector run on every allocation of a tiny heap.
constexpr std::size_t minimum_growth = 256ull * 1024;
// The next automatic collection must always stay reachable. Below the limit the
// 1.5x hysteresis is preserved; above it half of the remaining headroom is
// used, which keeps the threshold strictly above the live heap (no collection
// on every allocation) and strictly below the limit.
constexpr std::size_t threshold_for(std::size_t live) noexcept {
    if (live >= memory_limit) return memory_limit; // Exhausted; allocation fails anyway.
    const std::size_t hysteresis = live + ((live >> 1) > minimum_growth ? live >> 1 : minimum_growth);
    const std::size_t headroom = memory_limit - live;
    return hysteresis < memory_limit ? hysteresis : live + (headroom >> 1);
}
// The watermark is evaluated once per memory sample, never once per poll. A
// sample is at most ten seconds stale, but re-collecting on every worker poll
// while the stored value stayed high ran thousands of full collections a
// second inside the game process. Each collection also costs one
// JS_ComputeMemoryUsage pass (20-140 ms at production heap sizes), so the
// process spent its time in the collector instead of the game.
// Belt and braces: even if a sample is replaced, never force two collections
// closer together than this.
constexpr std::uint64_t minimum_interval_ms = 1000;
// Collect at most once per *sample*, not once per poll. The worker polls about
// once a millisecond; without an edge trigger every poll re-evaluated the same
// stale high-water sample and forced a collection, thousands of times a second.
// Below the watermark nothing is due; the same sample never collects twice;
// and two forced collections never land inside the minimum interval.
constexpr bool collect_edge(std::uint64_t sample_id, std::uint64_t collected_sample_id,
                            std::uint64_t now_ms, std::uint64_t last_collection_ms,
                            std::size_t malloc_size) noexcept {
    if (malloc_size < collect_watermark) return false;
    if (sample_id != 0 && sample_id == collected_sample_id) return false;
    return now_ms >= last_collection_ms && now_ms - last_collection_ms >= minimum_interval_ms;
}
} // namespace arkdps::gc
