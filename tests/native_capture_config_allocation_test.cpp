// Allocation failures must leave the native configuration owner retryable.
#include "engine_capture_config.h"
#include "engine_worker.h"
#include <cassert>
#include <cstdlib>
#include <iostream>
#include <new>
using namespace arkdps::capture;
using Json=nlohmann::json;
static long allocations_before_failure=-1;
__attribute__((noinline)) void* operator new(std::size_t size) {
    if(allocations_before_failure==0){allocations_before_failure=-1;throw std::bad_alloc();}
    if(allocations_before_failure>0)--allocations_before_failure;
    if(auto* value=std::malloc(size?size:1))return value;
    throw std::bad_alloc();
}
__attribute__((noinline)) void operator delete(void* value) noexcept {std::free(value);}
__attribute__((noinline)) void operator delete(void* value,std::size_t) noexcept {std::free(value);}
static Json graph(unsigned epoch) {
    return {{"version",1},{"revision",1},{"mode_epoch",epoch},{"raw_collection","all"},{"available",false}};
}
int main() {
    unsigned role_failures=0,retirement_failures=0;
    const std::string role="a.capture.role.long.enough.to.allocate.a.string";
    for(long failure=0;failure<12;++failure) {
        CaptureConfigurations configurations;
        bool failed=false;allocations_before_failure=failure;
        try {assert(configurations.intern_role(role)==1);}catch(const std::bad_alloc&){failed=true;}
        allocations_before_failure=-1;
        if(failed){++role_failures;assert(configurations.roles.empty());}
        assert(configurations.intern_role(role)==1&&configurations.roles.size()==1);
        assert(configurations.intern_role(role)==1&&configurations.roles.size()==1);
    }
    for(long failure=0;failure<16;++failure) {
        CaptureConfigurations configurations;
        configurations.publish(graph(0),false);const auto* old=configurations.pin(0);const auto old_id=old->id;
        configurations.publish(graph(1),false);const auto* current=configurations.pin(1);
        Json result;
        bool failed=false;allocations_before_failure=failure;
        try {result=configurations.collect_quiescent(1);allocations_before_failure=-1;}
        catch(const std::bad_alloc&){failed=true;}
        allocations_before_failure=-1;
        if(failed) {
            ++retirement_failures;
            assert(configurations.pin(0)==old&&configurations.find(old_id)==old);
            assert(configurations.pin(1)==current&&configurations.find(current->id)==current);
            const auto bounds=configurations.collect_quiescent(1);
            assert(bounds.at("mode_before")==1&&bounds.at("scope_before")==1);
        }
        assert(configurations.pin(0)==nullptr&&configurations.find(old_id)==nullptr);
        assert(configurations.pin(1)==current&&configurations.find(current->id)==current);
        assert(configurations.collect_quiescent(1).is_null());
    }
    assert(role_failures>=2&&retirement_failures>=1);
    CaptureConfigurations staged;
    assert(staged.intern_role("body")==1);
    staged.publish(graph(0),false);const auto* original=staged.pin(0);
    staged.publish(graph(1),false);const auto rejected_id=staged.pin(1)->id;
    staged.discard_unpublished_epoch(1);
    assert(staged.pin(1)==nullptr&&staged.find(rejected_id)==nullptr&&staged.pin(0)==original);
    assert(staged.roles.size()==1&&staged.intern_role("body")==1);
    staged.publish(graph(1),false);
    assert(staged.pin(1)->id>rejected_id&&staged.pin(0)==original);
    // The production worker has process lifetime. Fail the actual thread
    // state allocation, then start and submit on the same native object.
    auto* worker=new arkdps::EngineWorker;
    std::function<void()> initialize=[]{};
    static std::atomic<bool> observed_waiting{false};
    std::function<bool()> poll=[worker]{
        if(!observed_waiting.load()) {
            // Poll runs before the host job. A pending submit must be visible
            // while the worker could still defer its optional heap survey.
            while(!worker->has_waiting_job())std::this_thread::yield();
            observed_waiting.store(true);
        }
        return false;
    };
    bool thread_failed=false;allocations_before_failure=0;
    try{worker->start(initialize,poll);}catch(const std::bad_alloc&){thread_failed=true;}
    allocations_before_failure=-1;assert(thread_failed);
    worker->start(initialize,poll);
    worker->wait_initialized();
    assert(!worker->has_waiting_job());
    assert(worker->submit([]{return std::string("healthy after failed thread allocation");})=="healthy after failed thread allocation");
    assert(observed_waiting.load()&&!worker->has_waiting_job());
    std::cout<<"PASS native configuration allocation rollback "<<role_failures<<' '<<retirement_failures<<'\n';
}
