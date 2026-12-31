// Self-owned APK only. This file is never compiled into the product.
// The embedded C8 scenario creates its own fake objects, never accepts an address
// or write recipe from the host, and uses only the mapping it successfully owns.
#include <sys/mman.h>
#include <unistd.h>
#include <sstream>
#include <thread>
#include <time.h>
#include "fixture_methods.h"

static bool owns_fixture() {
    std::string package;
    std::ifstream input("/proc/self/cmdline");
    return std::getline(input,package,'\0') && package=="org.arkdps.owned.armprobe";
}
static void* mapping = MAP_FAILED;
static std::size_t mapped_size = 0;
static std::uint64_t thread_ns() {
    timespec t{};
    clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t);
    return std::uint64_t(t.tv_sec)*1000000000 + t.tv_nsec;
}
static std::string own_addresses() {
    std::ostringstream out;
    out << "const dllAddresses=[";
    for (auto fn : methods)
        out << "ptr('0x" << std::hex << reinterpret_cast<std::uintptr_t>(fn) << "'),";
    out << "];\n";
    return out.str();
}

static void unmap_fixture() noexcept {
    if (mapping != MAP_FAILED) {
        munmap(mapping,mapped_size);
        mapping = MAP_FAILED;
    }
    owned_begin=owned_end=0;
}

static void own_world(J& ready) {
    const auto& world=ready.at("world");
    const auto& ranges=world.at("ranges");
    std::uintptr_t first=UINTPTR_MAX, last=0;
    for (const auto& span : ranges) {
        const auto at=number(span.at("address"));
        const auto length=span.at("bytes").size();
        if (at<65536 || at>UINTPTR_MAX-length-65535) throw std::runtime_error("fixture overflow");
        first=std::min(first,at); last=std::max(last,at+length);
    }
    first&=~std::uintptr_t(65535);
    last=(last+65535)&~std::uintptr_t(65535);
    if (first>=last || last-first>64*1024*1024 || mapping!=MAP_FAILED)
        throw std::runtime_error("fixture bounds");
    mapped_size=last-first;
    auto* asked=reinterpret_cast<void*>(first);
    mapping=mmap(asked,mapped_size,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
    if (mapping!=asked) {
        unmap_fixture();
        throw std::runtime_error("self-owned mapping unavailable");
    }
    for (const auto& span : ranges) {
        const auto at=number(span.at("address"));
        const auto bytes=span.at("bytes").get<std::vector<std::uint8_t>>();
        std::memcpy(reinterpret_cast<void*>(at),bytes.data(),bytes.size());
    }
    if (DemandInstall(world,first,last))throw std::runtime_error("fixture recipe");
    ready["owned_mapped_bytes"]=mapped_size;
    ready["owned_plans"]=ready.at("contracts").size();
    ready["owned_edges"]=J::array();
    for(const auto& steps:routes)ready["owned_edges"].push_back(steps.size());
    ready.erase("world");
    ready.erase("contracts");
    ready.erase("diagnostic_address");
    ready.erase("expected_actors");
}

extern "C" __attribute__((visibility("default"))) int ArkDpsOwnedRun(
        unsigned index, std::uint64_t* measured) noexcept {
    if (mapping==MAP_FAILED || index >= routes.size() || !measured) return -1;
    // Like the owned APK, the original calls run on a separate native thread.
    // This join belongs to the test command and never occurs on a callback.
    int result=-1;
    try {
        std::thread original([&]{
            const auto start=thread_ns();
            result=DemandRun(index);
            *measured=thread_ns()-start;
        });
        original.join();
    } catch (...) {return -1;}
    return result;
}
