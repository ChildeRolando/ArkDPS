// Windows only. Exercise both cold reads and changes after a successful touch.
// Use isolated private memory and never require an external process.
#include "engine_capture_lane.h"
#include <cassert>
#include <cstdio>

using namespace arkdps::capture;

int main() {
    SetErrorMode(SEM_NOGPFAULTERRORBOX);
    constexpr SIZE_T size = 4096;
    auto* p = static_cast<unsigned char*>(VirtualAlloc(nullptr, 2*size,
        MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE));
    assert(p);
    DWORD old;
    const auto address = reinterpret_cast<std::uintptr_t>(p);
    const auto page = address >> 12;
    const auto index = (page ^ (page >> 6)) & 63;
    ObservedPages point{};
    unsigned char bytes[512]{};
    const auto read = [&](std::uintptr_t at, std::size_t n) {
        return ObservedPages::read(&point, at, bytes, n);
    };
    assert(read(0, 0) && !read(0, 1) && !read(UINTPTR_MAX-1, 8));
    assert(read(address, 512) && !point.tags[index]);
    assert(read(address + size - 2, 4) && !point.tags[index]);
    assert(VirtualProtect(p + size, size, PAGE_NOACCESS, &old));
    assert(!read(address + size - 2, 4) && !point.tags[index]);
    assert(!read(address + size, 4));
    p[0] = 42;
    assert(read(address, 1) && point.tags[index] == page && bytes[0] == 42);
    ObservedPages independent{};
    assert(!independent.tags[index]);
    for (unsigned n=1; n<=256; ++n) {
        p[0] = static_cast<unsigned char>(n);
        p[size-n] = static_cast<unsigned char>(n+1);
        assert(read(address, n) && bytes[0] == p[0]);
        assert(read(address+size-n, n) && bytes[0] == p[size-n]);
    }
    assert(!read(address+size-1, 2));
    assert(read(address+5, 1));
    for (auto protection : {PAGE_NOACCESS, PAGE_READWRITE | PAGE_GUARD}) {
        assert(point.tags[index] == page);
        assert(VirtualProtect(p, size, protection, &old));
        assert(!read(address, 16) && !point.tags[index]);
        assert(VirtualProtect(p, size, PAGE_READWRITE, &old));
        p[0] = 55;
        assert(read(address, 1) && bytes[0] == 55);
    }
    assert(VirtualFree(p, 0, MEM_RELEASE));
    assert(!read(address, 32) && !point.tags[index]);
    assert(!read(address, 1));
    std::puts("guarded reads preserve live values and fail closed");
}
