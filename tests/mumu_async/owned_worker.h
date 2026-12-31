// Self-owned APK only. This file is never compiled into the product.
// The embedded C8 scenario creates its own fake objects, never accepts an address
// or write recipe from the host, and uses only the mapping it successfully owns.
#include <sys/mman.h>
#include <unistd.h>
#include <sstream>
#include <thread>
#include <time.h>
#include <condition_variable>
#include <mutex>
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
    if(mapping!=MAP_FAILED || !owns_fixture())throw std::runtime_error("fixture reservation");
    mapped_size=64*1024*1024;
    mapping=mmap(nullptr,mapped_size,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
    const auto base=reinterpret_cast<std::uintptr_t>(mapping);
    if(mapping==MAP_FAILED || base<65536 || base>0x7fffffffffffULL-mapped_size)
        throw std::runtime_error("self-owned mapping unavailable");
    std::ostringstream out;
    out << "globalThis.__ownedHeapBase=" << base << ";\nconst dllAddresses=[";
    for (auto fn : methods)
        out << "ptr('0x" << std::hex << reinterpret_cast<std::uintptr_t>(fn) << "'),";
    out << "];\n";
    return out.str();
}

// A single long-lived producer matches the Windows fixture and keeps the
// lane's byte counters available through the terminal barrier. The harness
// waits for its method call only. The producer never waits for replay.
namespace {
struct Producer {
    std::thread thread;
    std::mutex mutex;
    std::condition_variable wake;
    bool quit=false, pending=false, running=false;
    unsigned route=0;
    int edges=-1;
    std::uint64_t measured=0;
    void run() {
        for(;;) {
            std::unique_lock<std::mutex> lock(mutex);
            wake.wait(lock,[&]{return quit || pending;});
            if(quit)return;
            const auto index=route;
            lock.unlock();
            const auto start=thread_ns();
            const auto count=DemandRun(index);
            const auto elapsed=thread_ns()-start;
            lock.lock();
            measured=elapsed;
            edges=count;
            pending=false;
            wake.notify_all();
        }
    }
    void stop() {
        {
            std::lock_guard<std::mutex> lock(mutex);
            quit=true;
            wake.notify_all();
        }
        if(thread.joinable())thread.join();
    }
    ~Producer(){stop();}
} producer;
}
static void unmap_fixture() noexcept {
    producer.stop();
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
    const auto base=reinterpret_cast<std::uintptr_t>(mapping);
    if (mapping==MAP_FAILED || first>=last || first!=base || last>base+mapped_size)
        throw std::runtime_error("fixture bounds");
    for (const auto& span : ranges) {
        const auto at=number(span.at("address"));
        const auto bytes=span.at("bytes").get<std::vector<std::uint8_t>>();
        std::memcpy(reinterpret_cast<void*>(at),bytes.data(),bytes.size());
    }
    if (DemandInstall(world,first,last))throw std::runtime_error("fixture recipe");
    ready["owned_mapped_bytes"]=mapped_size;
    ready["owned_heap_bytes"]=last-first;
    ready["owned_heap_base"]=base;
    ready["owned_plans"]=ready.at("contracts").size();
    ready["owned_edges"]=J::array();
    for(const auto& steps:routes)ready["owned_edges"].push_back(steps.size());
    ready.erase("world");
    ready.erase("contracts");
    ready.erase("diagnostic_address");
    ready.erase("expected_actors");
    producer.thread=std::thread([]{producer.run();});
}

extern "C" __attribute__((visibility("default"))) int ArkDpsOwnedRun(
        unsigned index, std::uint64_t* measured) noexcept {
    try {
        auto& p=producer;
        std::unique_lock<std::mutex> lock(p.mutex);
        if (p.quit || p.running || index>=routes.size() || !measured) return -1;
        p.running=true;
        p.route=index;
        p.pending=true;
        p.wake.notify_all();
        p.wake.wait(lock,[&]{return !p.pending || p.quit;});
        p.running=false;
        if(p.quit)return -1;
        *measured=p.measured;
        return p.edges;
    } catch (...) {return -1;}
}
