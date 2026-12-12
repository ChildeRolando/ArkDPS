// Exercise the real engine and MinHook in an owned process without named pipes.
#include "engine.h"
#include "json.hpp"
#include <windows.h>
#include <cassert>
#include <chrono>
#include <cstring>
#include <future>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>

using Json = nlohmann::json;
using namespace std::chrono_literals;

static HANDLE entered;
static HANDLE release_call;

__attribute__((noinline)) static std::uint64_t owned_target(std::uint64_t argument) {
    if (!SetEvent(entered) || WaitForSingleObject(release_call, 5000) != WAIT_OBJECT_0)
        std::abort();
    return argument + 123;
}

static std::string code() {
    char bytes[32];
    SIZE_T read = 0;
    if (!ReadProcessMemory(GetCurrentProcess(), reinterpret_cast<const void*>(&owned_target),
                           bytes, sizeof(bytes), &read) || read != sizeof(bytes))
        throw std::runtime_error("could not read owned function");
    return std::string(bytes, sizeof(bytes));
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const std::string mode = argv[1];
    if (mode != "fatal" && mode != "stop" && mode != "stop-timeout") return 2;
    const bool fatal = mode == "fatal";
    entered = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    release_call = CreateEventW(nullptr, TRUE, fatal, nullptr);
    assert(entered && release_call);
    const auto original = code();
    std::string source = R"JS(
const address = ptr('@TARGET@');
const plan = {schema_version:1,complete:true,name:'ark33.owned',address:address.toString(),
 abi:'win64-gp',profile:'owned',arg_count:1,arg_mask:1,globals:[],fields:[],
 max_bytes:1024,max_reads:16,required_projections:[]};
const hook = Interceptor.attach(address, {arkdpsName:'ark33.owned',arkdpsCaptureContract:plan,
 onEnter(){},onLeave(){}});
globalThis.__arkdpsOnClosedRecord = function() { return {}; };
let stopCalls = 0;
rpc.exports = {stop(){hook.detach();return {stopped:true,stop_calls:++stopCalls};}};
send({ready:true,fixture:'ark33-owned'});
)JS";
    source.replace(source.find("@TARGET@"), std::strlen("@TARGET@"),
                   std::to_string(reinterpret_cast<std::uintptr_t>(&owned_target)));
    if (fatal)
        source += "globalThis.__arkdpsOnClosedRecord = () => {throw TypeError('ark33-private-fault')};";
    arkdps::initialize(source, 512);
    assert(!Json::parse(arkdps::readiness()).is_null());
    assert(code() != original);
    using Call = std::uint64_t (*)(std::uint64_t);
    volatile Call invoke = &owned_target;
    Json proof;
    if (fatal) {
        auto mark = std::async(std::launch::async, [] { return arkdps::request(R"({"operation":"mark"})"); });
        Json first;
        for (int attempt = 0; attempt < 10; ++attempt) {
            assert(invoke(1) == 124);
            first = Json::parse(arkdps::runtime_failure_diagnostic());
            if (first.is_object()) break;
        }
        try { (void)mark.get(); } catch (const std::exception&) {}
        assert(first.is_object() && first.dump().find("ark33-private-fault") == std::string::npos);
        assert(Json::parse(arkdps::capture_recovery_state()).at("healthy") == false);
        bool mark_rejected = false;
        try { (void)arkdps::request(R"({"operation":"mark"})"); }
        catch (const std::exception&) { mark_rejected = true; }
        assert(mark_rejected);
        bool drain_failed = false;
        try { (void)arkdps::request(R"({"operation":"stop"})"); }
        catch (const std::exception& error) {
            drain_failed = std::string(error.what()).find("hooks disabled; capture drain failed") == 0;
        }
        assert(drain_failed);
        assert(code() == original && invoke(1) == 124);
        assert(Json::parse(arkdps::runtime_failure_diagnostic()) == first);
        proof = {{"first_cause", first}, {"physical_disable", true}, {"drain", "failed"}};
    } else {
        auto call = std::async(std::launch::async, [&] { return invoke(1); });
        assert(WaitForSingleObject(entered, 1000) == WAIT_OBJECT_0);
        auto stop = std::async(std::launch::async, [] {
            return Json::parse(arkdps::request(R"({"operation":"stop"})"));
        });
        const auto deadline = std::chrono::steady_clock::now() + 700ms;
        while (code() != original && std::chrono::steady_clock::now() < deadline)
            std::this_thread::sleep_for(5ms);
        assert(code() == original && call.wait_for(0ms) == std::future_status::timeout);
        assert(stop.wait_for(0ms) == std::future_status::timeout);
        if (mode == "stop-timeout") {
            bool drain_timeout = false;
            try { (void)stop.get(); }
            catch (const std::exception& error) {
                drain_timeout = std::string(error.what()) ==
                    "hooks disabled; native calls/capture prefix did not drain";
            }
            assert(drain_timeout && call.wait_for(0ms) == std::future_status::timeout);
            assert(SetEvent(release_call));
            assert(call.get() == 124);
            std::cout << Json({{"physical_disable", true}, {"drain", "timed_out"},
                               {"callback_in_flight_at_timeout", true}, {"callback_return", 124}}).dump()
                      << std::endl;
            ExitProcess(0);
        }
        assert(SetEvent(release_call));
        const auto callback_return = call.get();
        assert(callback_return == 124);
        const auto result = stop.get();
        assert(result.at("native_quiet") == true && result.at("active") == 0);
        assert(result.at("stop_calls") == 1);
        assert(result.at("native_async_capture").at("closed_ticket") == 2);
        proof = {{"physical_disable_while_in_flight", true}, {"callback_return", callback_return},
                 {"native_quiet", true}, {"active", 0}, {"stop_calls", 1}};
    }
    std::cout << proof.dump() << std::endl;
    ExitProcess(0);
}
