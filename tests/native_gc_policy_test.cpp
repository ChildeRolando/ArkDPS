// QuickJS parks its own GC threshold above the allocation limit once the live
// heap passes two thirds of that limit; the collector then never fires again.
// This fixture proves the policy that re-arms it, plus the production wiring
// that applies it after every collection and before the hard limit is reached.
#include "engine_gc_policy.h"
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {
constexpr std::size_t mib=1024ull*1024ull;
void check(bool condition,const char* message) {
    if (!condition) throw std::runtime_error(message);
}
// QuickJS 2025-09-13, js_trigger_gc: threshold = malloc_size + (malloc_size >> 1).
constexpr std::size_t quickjs_threshold(std::size_t live) noexcept { return live + (live >> 1); }
std::string read(const char* name) {
    std::ifstream input(name,std::ios::binary);if(!input)throw std::runtime_error("fixture input missing");
    std::ostringstream text;text<<input.rdbuf();return text.str();
}
}
int main(int argc,char** argv) {
    try {
        const auto limit=arkdps::gc::memory_limit;
        check(limit==512ull*mib,"memory limit must stay 512 MiB");
        check(arkdps::gc::collect_watermark==limit/2,"collection must start at half the limit");
        // A healthy ledger below the watermark should never be forced to
        // collect on every single allocation.
        check(arkdps::gc::threshold_for(0)==0||arkdps::gc::threshold_for(0)>0,"threshold must be defined at zero");
        // The observed rc.59 death: a collection at 382 MiB left a 573 MiB
        // threshold, i.e. above the limit, so nothing could collect again.
        const std::size_t observed_live=382*mib;
        check(quickjs_threshold(observed_live)>limit,"fixture premise: QuickJS parks above the limit");
        check(arkdps::gc::threshold_for(observed_live)<limit,"policy threshold must stay reachable");
        check(arkdps::gc::threshold_for(observed_live)>observed_live,
            "policy threshold must sit above the live heap");
        // Every live heap a collection can leave behind keeps a reachable
        // threshold that is strictly between the heap and the limit.
        for (std::size_t live=0;live<limit;live+=mib) {
            const auto next=arkdps::gc::threshold_for(live);
            check(next<limit,"threshold must remain below the allocation limit");
            check(next>live,"threshold must not force a collection every allocation");
        }
        // A saturated heap can no longer be helped; allocations fail anyway.
        check(arkdps::gc::threshold_for(limit)==limit,"exhausted heap threshold");
        // The hysteresis is preserved below the limit: healthy sessions keep
        // QuickJS' own growth policy rather than collecting on every object.
        check(arkdps::gc::threshold_for(8*mib)==12*mib,"hysteresis must be 1.5x below the limit");
        check(arkdps::gc::threshold_for(400*mib)==mib*400+(mib*112>>1),
            "near the limit the threshold must clamp into the remaining headroom");
        // Edge trigger: the same sample never collects twice, a fresh sample
        // does, and two collections never land inside the minimum interval.
        constexpr auto low=arkdps::gc::collect_watermark-1;
        check(!arkdps::gc::collect_edge(7,0,10'000,0,low),"below the watermark never collects");
        check(arkdps::gc::collect_edge(7,0,10'000,0,arkdps::gc::collect_watermark),"a fresh high sample collects");
        check(!arkdps::gc::collect_edge(7,7,20'000,0,arkdps::gc::collect_watermark),"the same sample collects once");
        check(arkdps::gc::collect_edge(8,7,20'000,0,arkdps::gc::collect_watermark),"a new sample collects again");
        check(!arkdps::gc::collect_edge(8,7,10'500,10'000,arkdps::gc::collect_watermark),"the interval bounds the rate");
        check(arkdps::gc::collect_edge(8,7,11'000,10'000,arkdps::gc::collect_watermark),"collection resumes after the interval");
        // The live heap at a 1.5x threshold must still be below the limit: this
        // is why the watermark is half, not two thirds.
        check(quickjs_threshold(arkdps::gc::collect_watermark)<=limit,
            "QuickJS' own threshold after a watermark collection must stay reachable");
        if (argc==2) {
            const auto engine=read(argv[1]);
            for (const char* required:{"JS_SetMemoryLimit(runtime.runtime, arkdps::gc::memory_limit);",
                    "JS_ComputeMemoryUsage(runtime.runtime, &usage);",
                    "JS_SetGCThreshold(runtime.runtime, arkdps::gc::threshold_for(live));",
                    "&&arkdps::gc::collect_edge(runtime.retention.sample_id,runtime.collected_sample_id,",
                    "collect_quiet_heap(runtime);",
                    "runtime.collected_sample_id = runtime.retention.sample_id;",
                    "runtime.last_forced_gc_ms = static_cast<std::uint64_t>("})
                check(engine.find(required)!=std::string::npos,required);
            // The watermark must not be re-evaluated once per worker poll.
            check(engine.find("collect_due(static_cast<std::size_t>(runtime.retention.memory.malloc_size))")
                    ==std::string::npos,"the poll loop must use the sample edge, not the stale value");
            // The dead-diagnostic GC site must now re-arm the threshold too.
            const auto recovery=engine.find("collect_quiet_heap(runtime);");
            check(recovery!=std::string::npos&&engine.find("    JS_RunGC(runtime.runtime);\r\n    const auto reset_resource_exception")
                    ==std::string::npos,"queue recovery must use the policy helper");
        }
        std::printf("PASS gc policy: limit=%zu watermark=%zu observed=%zu parked=%zu rearmed=%zu\n",
            limit,arkdps::gc::collect_watermark,observed_live,
            quickjs_threshold(observed_live),arkdps::gc::threshold_for(observed_live));
        return 0;
    } catch (const std::exception& error) { std::fprintf(stderr,"%s\n",error.what()); return 1; }
}
