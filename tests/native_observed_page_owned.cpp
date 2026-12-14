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
    // Only a sampled fallback into the system reader is counted. An
    // observed-page hit must see a fresh byte without starting a timer.
    ObservedPages metered{};
    SystemReadTiming work{};
    metered.timing=&work;
    const auto measured=[&](std::uintptr_t at,std::size_t n) {
        return ObservedPages::measured(&metered,at,bytes,n);
    };
    assert(measured(0,0)&&!measured(0,1)&&!measured(UINTPTR_MAX-1,8)&&!work.reads);
    assert(measured(address,1)&&work.reads==1&&bytes[0]==42);
    p[0]=39;
    assert(measured(address,1)&&bytes[0]==39&&work.reads==1);
    assert(!measured(address+size-1,2)&&work.reads==2);
    assert(measured(address,512)&&work.reads==3);
    assert(!measured(address+size,1)&&work.reads==4&&work.valid);
    assert(ObservedPages::read(&metered,address,bytes,512)&&work.reads==4);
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
    // Two valid pages mapping to the same bucket retain independent state.
    auto* region = static_cast<unsigned char*>(VirtualAlloc(nullptr, 128*size,
        MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE));
    assert(region);
    const auto left = reinterpret_cast<std::uintptr_t>(region);
    const auto bucket = [](std::uintptr_t a){return ((a>>12)^(a>>18))&63;};
    auto right=left+size;
    while(right<left+128*size && bucket(right)!=bucket(left))right+=size;
    assert(right<left+128*size);
    point={};
    assert(read(left,1)&&read(right,1));
    assert(point.previous[bucket(left)]==left>>12 && point.tags[bucket(left)]==right>>12);
    region[0]=7;
    assert(read(left,1)&&bytes[0]==7);
    assert(VirtualProtect(region,size,PAGE_NOACCESS,&old));
    assert(!read(left,1)&&!point.previous[bucket(left)]&&read(right,1));
    assert(VirtualFree(region,0,MEM_RELEASE));
    // Owned entry frame with the return word and arguments in different
    // positions. Approve neither a second page nor a later entry by accident.
    auto* words=static_cast<std::uint64_t*>(VirtualAlloc(nullptr,2*size,
        MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE));
    assert(words);
    words[0]=reinterpret_cast<std::uintptr_t>(words+511);
    words[511]=53;words[512]=54;words[516]=55;
    EntryWords entry(words[0]);
    std::uint64_t value=0;
    assert(entry.read(0,value)&&value==53);
    words[511]=73;
    assert(entry.read(0,value)&&value==73);
    assert(entry.read(8,value)&&value==54);
    assert(entry.read(40,value)&&value==55);
    assert(VirtualProtect(words+512,size,PAGE_READWRITE|PAGE_GUARD,&old));
    MEMORY_BASIC_INFORMATION info{};
    EntryWords next(words[0]);
    assert(!next.read(40,value));
    assert(VirtualQuery(words+512,&info,sizeof info) && info.Protect==(PAGE_READWRITE|PAGE_GUARD));
    assert(VirtualProtect(words+512,size,PAGE_NOACCESS,&old));
    assert(!entry.read(40,value));
    words[0]+=4;
    assert(!EntryWords(words[0]).read(0,value)); // Straddles a page boundary.
    words[0]=UINTPTR_MAX-7;
    assert(!EntryWords(words[0]).read(0,value) && !EntryWords(words[0]).read(40,value));
    assert(VirtualFree(words,0,MEM_RELEASE));
    std::puts("guarded reads preserve live values and fail closed");
}
