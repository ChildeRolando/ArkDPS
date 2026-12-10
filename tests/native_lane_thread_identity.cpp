#include <windows.h>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <thread>

// Instrument just the API used by the header; all successful reads use Windows.
static std::atomic<unsigned> birth_reads{0};
static unsigned fail_next_reads = 0;
static bool deny_slot = false;
static bool deny_write = false;
static unsigned allocated = 0, freed = 0;

[[maybe_unused]] static DWORD WINAPI counted_slot() {
    const auto slot = deny_slot ? TLS_OUT_OF_INDEXES : TlsAlloc();
    if (slot != TLS_OUT_OF_INDEXES) ++allocated;
    return slot;
}

[[maybe_unused]] static BOOL WINAPI counted_free(DWORD slot) {
    ++freed;
    return TlsFree(slot);
}

[[maybe_unused]] static BOOL WINAPI optional_write(DWORD slot, LPVOID value) {
    if (!deny_write) return TlsSetValue(slot, value);
    SetLastError(ERROR_NOT_ENOUGH_MEMORY);
    return FALSE;
}

static BOOL WINAPI counted_times(HANDLE thread, LPFILETIME created, LPFILETIME exited,
                                 LPFILETIME kernel, LPFILETIME user) {
    if (thread == GetCurrentThread()) {
        ++birth_reads;
        if (fail_next_reads) {
            --fail_next_reads;
            SetLastError(ERROR_ACCESS_DENIED);
            return FALSE;
        }
    }
    return GetThreadTimes(thread, created, exited, kernel, user);
}

#define GetThreadTimes counted_times
#define TlsAlloc counted_slot
#define TlsFree counted_free
#define TlsSetValue optional_write
#include "engine_capture_lane.h"
#undef GetThreadTimes
#undef TlsAlloc
#undef TlsFree
#undef TlsSetValue

using arkdps::capture::CaptureLanes;
using arkdps::capture::Lane;
using arkdps::capture::LaneFault;

static std::uint64_t actual_birth() {
    FILETIME created{}, exited{}, kernel{}, user{};
    assert(GetThreadTimes(GetCurrentThread(), &created, &exited, &kernel, &user));
    return (std::uint64_t(created.dwHighDateTime) << 32) | created.dwLowDateTime;
}

static const CaptureLanes::Config config{{1, 1024}, {1, 1024}};
#ifdef ARKDPS_NATIVE_THREAD_BIRTH_TLS
constexpr unsigned first_two_pool_reads=1;
#else
constexpr unsigned first_two_pool_reads=2;
#endif

static void multiple_pools_and_reset() {
    CaptureLanes first(config), second(config);
    const auto reads_before = birth_reads.load();
    const auto birth = actual_birth();
    auto* original = first.current();
    auto* other = second.current();
    assert(original && other && original != other);
    for (unsigned i = 0; i < 64; ++i) {
        assert(first.current() == original);
        assert(second.current() == other);
    }
    assert(original->birth == birth && other->birth == birth);
    assert(birth_reads == reads_before + first_two_pool_reads);

    // The OS thread survives an owner reset; its cached identity must find a
    // new slot after another live thread acquires the previously owned slot.
    const auto generation = original->generation.load();
    assert(first.reset_quiescent_owners());
    assert(original->generation == generation + 1 && original->owner == 0);
    std::atomic<bool> claimed{false}, release{false};
    std::thread occupying([&] {
        auto* lane = first.current();
        assert(lane == original && lane->birth == actual_birth());
        claimed.store(true);
        while (!release.load()) std::this_thread::yield();
    });
    while (!claimed.load()) std::this_thread::yield();
    auto* rebound = first.current();
    assert(rebound && rebound != original && rebound->birth == birth);
    assert(second.current() == other);
    release.store(true);
    occupying.join();
    assert(birth_reads == reads_before + first_two_pool_reads + 1);
}

static void independent_births_and_reused_id() {
    CaptureLanes pool(config);
    const auto reads_before = birth_reads.load();
    Lane* predecessor = nullptr;
    std::uint64_t old_birth = 0;
    std::thread first([&] {
        old_birth = actual_birth();
        predecessor = pool.current();
        assert(predecessor && predecessor->birth == old_birth);
    });
    first.join();
    // OS reuse is nondeterministic. Seed the stale slot with the successor's
    // real TID and predecessor's real creation time to force that lookup case.
    Sleep(25);
    std::thread next([&] {
        const auto current_birth = actual_birth();
        assert(current_birth != old_birth);
        predecessor->owner.store(GetCurrentThreadId());
        auto* fresh = pool.current();
        assert(fresh && fresh != predecessor && fresh->birth == current_birth);
        assert(fresh->owner == GetCurrentThreadId() && predecessor->birth == old_birth);
        assert(pool.current() == fresh);
    });
    next.join();
    assert(birth_reads == reads_before + 2);
}

static void failed_queries_are_retried() {
    CaptureLanes ordinary(config), entering(config);
    const auto reads_before = birth_reads.load();
    std::thread visitor([&] {
        fail_next_reads = 2;
        assert(!ordinary.current());
        assert(GetLastError() == ERROR_ACCESS_DENIED);
        assert(ordinary.failure == static_cast<unsigned>(LaneFault::thread_identity));
        assert(ordinary.terminal_failure == ordinary.failure.load());
        assert(!entering.current(true));
        assert(GetLastError() == ERROR_ACCESS_DENIED);
        assert(entering.failure == static_cast<unsigned>(LaneFault::entry_unavailable));
        assert(entering.terminal_failure == 0);
        for (const auto& slot : entering.lanes) assert(slot->owner == 0);
        for (const auto& slot : ordinary.lanes) assert(slot->owner == 0);

        assert(entering.reset_quiescent_owners());
        entering.failure.store(0);
        auto* accepted = entering.current(true);
        assert(accepted && accepted->birth == actual_birth());
        assert(entering.current(true) == accepted);
    });
    visitor.join();
    assert(birth_reads == reads_before + 3);
}

#ifndef ARKDPS_NATIVE_THREAD_BIRTH_TLS
static void optional_cache_failures() {
    auto uncached = [] {
        const auto reads_before = birth_reads.load();
        CaptureLanes pool(config);
        auto* lane = pool.current();
        assert(lane && lane->birth == actual_birth() && pool.current() == lane);
        assert(birth_reads == reads_before + 2 && pool.failure == 0);
    };
    deny_slot = true;
    uncached();
    deny_slot = false;

    // Occupy the low TLS slots in this test process. The manager releases
    // the high slot immediately and uses the original verified birth lookup.
    std::array<DWORD, TLS_MINIMUM_AVAILABLE + 1> slots{};
    std::size_t used = 0;
    do {
        assert(used < slots.size());
        slots[used++] = TlsAlloc();
        assert(slots[used - 1] != TLS_OUT_OF_INDEXES);
    } while (slots[used - 1] < TLS_MINIMUM_AVAILABLE);
    uncached();
    while (used) assert(TlsFree(slots[--used]));

    const auto reads_before = birth_reads.load();
    CaptureLanes pool(config);
    deny_write = true;
    SetLastError(ERROR_BUSY);
    auto* lane = pool.current();
    assert(lane && GetLastError() == ERROR_BUSY);
    deny_write = false;
    assert(pool.current() == lane && pool.current() == lane);
    assert(GetLastError() == ERROR_BUSY && pool.failure == 0);
    assert(birth_reads == reads_before + 2);
}
#endif

extern "C" __declspec(dllexport) void check_thread_contracts() {
    multiple_pools_and_reset();
    independent_births_and_reused_id();
    failed_queries_are_retried();
#ifdef ARKDPS_NATIVE_THREAD_BIRTH_TLS
    assert(allocated == 0 && freed == 0);
#else
    optional_cache_failures();
    assert(allocated != 0 && allocated == freed);
#endif
}

// Called on different real OS threads by a self-owned loader after it has
// exhausted the low TLS slots. Time only current(), excluding pool setup.
extern "C" __declspec(dllexport) unsigned visit_saturated(unsigned count, double* ns) {
    CaptureLanes pool(config);
    const auto expected=actual_birth();
    const auto before=birth_reads.load();
    SetLastError(ERROR_BUSY);
    auto* lane=pool.current();
    assert(lane && lane->birth==expected && GetLastError()==ERROR_BUSY);
    LARGE_INTEGER start, end, frequency;
    assert(QueryPerformanceFrequency(&frequency) && QueryPerformanceCounter(&start));
    SetLastError(ERROR_BUSY);
    for(unsigned i=0;i<count;++i) {
        assert(pool.current()==lane);
    }
    assert(GetLastError()==ERROR_BUSY && QueryPerformanceCounter(&end));
    *ns=double(end.QuadPart-start.QuadPart)*1.e9/frequency.QuadPart/count;
    return birth_reads.load()-before;
}

int main() {
    check_thread_contracts();
}
