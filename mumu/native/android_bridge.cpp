// Android owns a single serial Frida control stream. Gum enter/leave use the
// shared native engine directly and never acquire this control mutex.
#include "engine.h"
#include "engine_platform.h"
#include "publication_cursor.h"
#include "android_module.h"
#include "android_writer.h"
#include <dlfcn.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <mutex>
#include <string>

extern "C" int ArkDpsFridaBind() noexcept;
extern "C" void ArkDpsFridaLost() noexcept;
namespace {
using Json=nlohmann::json;
constexpr std::size_t max_request=2*1024*1024;
constexpr std::size_t max_response=8*1024*1024;
// The startup thread and the engine worker thread are created by this library
// rather than GLib, so Frida's Gum.Cloak registry does not know their ids.
// The worker script registers both in Gum.Cloak before they run initialization;
// until then they park at this gate so no unregistered thread is ever live.
constexpr unsigned cloak_worker_threads=2;
struct Channel {
    std::mutex serial;
    std::atomic<bool> started{false},closed{false};
    bool initialized=false,retired=false;
    arkdps::delivery::Cursor cursor;
    std::string hello,reply,receipt;
    arkdps::android::StartupFailure failure;
    std::uint64_t offered=0;
    std::mutex cloak_mutex;
    std::condition_variable cloak_changed;
    unsigned cloak_thread_ids[cloak_worker_threads]{};
    unsigned cloak_threads=0;
    bool cloak_active=false,cloak_released=false,cloak_settled=false;
};
Channel channel;

// Records the current thread for the worker script to cloak. The waiting
// variant is used by the engine worker, whose first instruction runs here.
void note_worker_thread(bool wait) noexcept {
    try {
        auto& c=channel;
        std::unique_lock<std::mutex> lock(c.cloak_mutex);
        if(!c.cloak_active||c.cloak_threads>=cloak_worker_threads)return;
        const unsigned tid=static_cast<unsigned>(syscall(SYS_gettid));
        c.cloak_thread_ids[c.cloak_threads++]=tid;
        c.cloak_changed.notify_all();
        if(wait)c.cloak_changed.wait(lock,[]{return channel.cloak_released||channel.closed.load();});
    } catch (...) {}
}
struct CloakSettle {
    ~CloakSettle() noexcept {
        try {
            auto& c=channel;
            std::lock_guard<std::mutex> lock(c.cloak_mutex);
            c.cloak_settled=true;
            c.cloak_changed.notify_all();
        } catch (...) {}
    }
};

void retire_locked() {
    auto& c=channel;
    if (!c.retired) {
        arkdps::retire_frida();
        c.retired=true;
        c.initialized=false;
        std::string{}.swap(c.hello);
    }
}
void adopt_locked() {
    const auto state=Json::parse(arkdps::capture_recovery_state());
    if(!state.at("healthy").get<bool>())throw std::runtime_error("Android capture unavailable");
    channel.cursor.adopt(state.at("queue_epoch"),state.at("acknowledged"),state.at("sequence_floor"));
}

void initialize(std::string source,unsigned budget) noexcept {
    auto& c=channel;
    note_worker_thread(false);
    CloakSettle settle;
    std::lock_guard<std::mutex> guard(c.serial);
    using Phase=arkdps::android::StartupPhase;
    auto phase=Phase::worker;
    try {
        if(c.closed.load())return;
        arkdps::initialize(source,budget,true,[]{note_worker_thread(true);});
        phase=Phase::readiness;
        auto ready=Json::parse(arkdps::readiness());
        phase=Phase::cursor;
        adopt_locked();
        phase=Phase::publish;
        ready["native_capture_pause_version"]=1;
        ready["native_android_worker_version"]=1;
        ready["native_writer_sha256"]=android_writer_hash;
        ready["native_process_pid"]=arkdps::platform::process_id();
        ready["queue_epoch"]=c.cursor.queue_epoch;
        c.hello=ready.dump();
        c.initialized=true;
        return;
    } catch (const std::exception& err) {
        c.failure.record(phase,err.what());
    } catch (...) {
        c.failure.record(phase);
    }
    try { retire_locked(); } catch (...) {}
}

Json dispatch(const Json& request) {
    auto& c=channel;
    const auto op=request.at("operation").get<std::string>();
    const bool stop=op=="stop" && request.size()==1;
    if(stop && !c.receipt.empty())return Json::parse(c.receipt);
    if(!c.initialized || c.closed.load())throw std::runtime_error("closed capture");
    const bool read=op=="read"||op=="terminal_read";
    if(!stop && !read && op!="mark" && op!="ack" && op!="capture_status" &&
            op!="capture_control" && op!="queue_reset" && op!="configure_mode")
        throw std::runtime_error("invalid operation");
    if((op=="ack" && (!request.at("sequence").is_number_unsigned() ||
                        !c.cursor.can_ack(request.at("sequence").get<std::uint64_t>()))) ||
        (read && arkdps::delivery::skips_wire_prefix(request,c.cursor.wire_delivered)))
        throw std::runtime_error("invalid delivery prefix");
    const auto wire=arkdps::request(request.dump());
    if(wire.size()>max_response)
        return {{"native_request_error",{{"code","response_too_large"},{"limit",max_response},{"bytes",wire.size()}}}};
    auto result=Json::parse(wire);
    if(op=="queue_reset" && result.contains("native_queue_reset"))adopt_locked();
    result["queue_epoch"]=c.cursor.queue_epoch;
    if(read)c.offered=arkdps::delivery::delivered_after_reply(request,result,c.cursor.wire_delivered).value_or(0);
    if(stop) {
        if(!result.value("error",Json()).is_null() || !result.value("native_quiet",false) ||
                 result.value("active",1)!=0)throw std::runtime_error("stop unconfirmed");
        auto receipt=result.dump();
        retire_locked();
        c.receipt=std::move(receipt);
    }
    return result;
}
} // namespace

// The wire format has no source text, import addresses or hook targets.
// Only the local adapter can supply the compiled list of public functions.
constexpr auto import_count=sizeof(android_imports)/sizeof(android_imports[0])-1;
extern "C" ARKDPS_EXPORT const char* ArkDpsAndroidImportName(unsigned index) noexcept {
    return index<import_count ? android_imports[index].name : nullptr;
}
extern "C" ARKDPS_EXPORT int ArkDpsAndroidStartBound(const char* configuration,
    void* const* addresses,unsigned count) noexcept {
    if(count!=import_count)return 0;
    try {
        if(!configuration || std::strlen(configuration)>4096)return 0;
        const auto cfg=Json::parse(configuration);
        const auto& fields=cfg.at("layout");
        if(cfg.at("writer")!=android_writer_hash || !fields.is_object() || fields.size()!=10 ||
           cfg.at("pid")!=arkdps::platform::process_id() || !cfg.at("budget").is_number_unsigned() ||
           cfg.at("budget")<512 || cfg.at("budget")>2048)return 0;
        const auto budget=cfg.at("budget").get<unsigned>();
        std::string source="globalThis.arkdpsAndroidBattleLayout="+fields.dump()+";\n";
        source+=cfg.at("all").get<bool>()?"globalThis.arkdpsAutoChessMode='all';\n":"globalThis.arkdpsAutoChessMode='local';\n";
        if(cfg.at("trace").get<bool>()) {
            source+="globalThis.arkdpsTraceHpContext=true;\n";
            if(cfg.at("nested").get<bool>())source+="globalThis.arkdpsTraceNestedParent=true;\n";
        }
        source+=android_writer;
        // Retain code for delayed returns even if the Frida script is gone.
        Dl_info info{};
        if(!dladdr(reinterpret_cast<void*>(&ArkDpsAndroidStartBound),&info) || !info.dli_fname ||
            !dlopen(info.dli_fname,RTLD_LOCAL|RTLD_NOW|RTLD_NOLOAD|RTLD_NODELETE))return 0;
        if(channel.started.exchange(true))return 0;
        try {
            arkdps::android::bind(android_imports,addresses,count);
        } catch (const std::exception& err) {
            std::lock_guard<std::mutex> guard(channel.serial);
            channel.failure.record(arkdps::android::StartupPhase::imports,err.what());
            channel.retired=true;
            return 1;
        }
        try {
            if(!ArkDpsFridaBind())throw std::runtime_error("capture owner refused");
            std::thread(initialize,std::move(source),budget).detach();
        } catch (...) {
            std::lock_guard<std::mutex> guard(channel.serial);
            retire_locked();
            return 0;
        }
        return 1;
    } catch (...) {return 0;}
}

// Called by the worker script before start: threads created from here on are
// recorded for the script to register in Frida's Gum.Cloak registry.
extern "C" ARKDPS_EXPORT void ArkDpsAndroidCloakBegin() noexcept {
    auto& c=channel;
    std::lock_guard<std::mutex> lock(c.cloak_mutex);
    c.cloak_active=true;
}
extern "C" ARKDPS_EXPORT unsigned ArkDpsAndroidWorkerThreads() noexcept {
    return cloak_worker_threads;
}
// Waits for the worker's threads to park, copies their ids, and returns how
// many were recorded. The caller registers each id and calls ReleaseThreads.
extern "C" ARKDPS_EXPORT unsigned ArkDpsAndroidTakeThreads(unsigned* out,unsigned capacity) noexcept {
    auto& c=channel;
    std::unique_lock<std::mutex> lock(c.cloak_mutex);
    c.cloak_changed.wait_for(lock,std::chrono::seconds(10),[&]{
        return c.cloak_threads>=capacity||c.cloak_settled||c.cloak_released||c.closed.load()||!c.cloak_active;});
    const unsigned n=c.cloak_threads<capacity?c.cloak_threads:capacity;
    if(out)for(unsigned i=0;i<n;++i)out[i]=c.cloak_thread_ids[i];
    return n;
}
extern "C" ARKDPS_EXPORT void ArkDpsAndroidReleaseThreads() noexcept {
    auto& c=channel;
    std::lock_guard<std::mutex> lock(c.cloak_mutex);
    c.cloak_released=true;
    c.cloak_changed.notify_all();
}

extern "C" ARKDPS_EXPORT const char* ArkDpsAndroidReady() noexcept {
    std::unique_lock<std::mutex> lock(channel.serial,std::try_to_lock);
    if(!lock)return nullptr;
    if(channel.failure.reply[0])return channel.failure.reply;
    return channel.initialized ? channel.hello.c_str() : nullptr;
}
extern "C" ARKDPS_EXPORT const char* ArkDpsAndroidRequest(const char* raw) noexcept {
    auto& c=channel;
    std::lock_guard<std::mutex> guard(c.serial);
    if(!raw || std::strlen(raw)>max_request || !c.reply.empty())return nullptr;
    c.offered=0;
    try {
        c.reply=dispatch(Json::parse(raw)).dump();
        return c.reply.c_str();
    } catch (...) {
        c.offered=0;
        // A rejected range is local to the request. A failed engine cannot
        // be retried forever as if the caller merely supplied a bad cursor.
        try {
            if(c.initialized && !c.closed.load() &&
               Json::parse(arkdps::capture_recovery_state()).value("healthy",false))
                return R"({"native_request_error":{"code":"request_rejected"}})";
        } catch (...) {}
        return R"({"native_channel_failed":true})";
    }
}
// The accepted prefix changes only after Frida sends the exact response.
extern "C" ARKDPS_EXPORT void ArkDpsAndroidComplete(int sent) noexcept {
    std::lock_guard<std::mutex> guard(channel.serial);
    if(sent && !channel.reply.empty())channel.cursor.wire_delivered=(std::max)(channel.cursor.wire_delivered,channel.offered);
    channel.offered=0;
    std::string{}.swap(channel.reply);
}
extern "C" ARKDPS_EXPORT void ArkDpsAndroidClose() noexcept {
    auto& c=channel;
    if(!c.started.load() || c.closed.exchange(true))return;
    ArkDpsFridaLost();
    std::lock_guard<std::mutex> guard(c.serial);
    try {retire_locked();}catch (...) {}
    std::string{}.swap(c.reply);
    std::string{}.swap(c.receipt);
    std::string{}.swap(c.hello);
}
