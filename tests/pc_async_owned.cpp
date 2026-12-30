// Only loaded in a fresh, self-owned Windows x64 process. The thread running
// the originals is the only thread measured. Sampling, replay, reads, ACK and
// the test harness are outside this interval.
#include "capture_demand_dll_helper.cpp"

extern "C" __declspec(dllexport) int RunBatch(
    unsigned index, unsigned count, std::uint64_t* cycles, std::uint64_t* elapsed_ns) noexcept {
    if (!count || count > 512 || index >= routes.size()) return -1;
    LARGE_INTEGER start{}, stop{}, frequency{};
    ULONG64 before = 0, after = 0;
    if (!QueryPerformanceFrequency(&frequency) || !QueryPerformanceCounter(&start) ||
        !QueryThreadCycleTime(GetCurrentThread(), &before)) return -1;
    int edges = 0;
    for (unsigned i = 0; i < count; ++i) {
        const int n = DemandRun(index);
        if (n <= 0) return -1;
        edges += n;
    }
    if (!QueryThreadCycleTime(GetCurrentThread(), &after) || !QueryPerformanceCounter(&stop)) return -1;
    *cycles = after - before;
    *elapsed_ns = (stop.QuadPart - start.QuadPart) * 1000000000ULL / frequency.QuadPart;
    return edges;
}
