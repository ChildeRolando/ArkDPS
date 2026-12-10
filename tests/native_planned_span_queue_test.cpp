#include "capture_planned_span.h"
#include <cassert>
#include <iostream>
#include <memory>
#include <thread>

using arkdps::capture::PlannedHpSpan;
using Queue=arkdps::capture::PlannedHpSpanQueue;
using Write=Queue::Write;

PlannedHpSpan edge(std::uint64_t ticket, unsigned hook=7) {
    return {ticket,ticket,11,4,hook,0,99,ticket%2!=0};
}
int main() {
    auto queue=std::make_unique<Queue>();
    assert(queue->push(edge(1))==Write::created);
    auto open=queue->take(1,1);
    assert(open && open->first_is_entry && !queue->peek());
    assert(queue->push(edge(2))==Write::extended);
    for(unsigned i=3;i<=11;++i)assert(queue->push(edge(i))==Write::extended);
    assert(!queue->take(3,11) && !queue->take(2,1));
    auto tail=queue->take(2,6);
    assert(tail && !tail->first_is_entry && tail->last_ticket==6);
    tail=queue->take(7,10);
    assert(tail && tail->first_is_entry && tail->last_ticket==10);
    assert(queue->push(edge(13))==Write::created);
    tail=queue->take(11,200);
    assert(tail && tail->first_ticket==11 && tail->last_ticket==11 && !queue->take(12,100));
    assert(queue->take(13,13) && queue->allocated_slots()==1);
    auto changed=edge(14);++changed.thread_birth;
    assert(queue->push(changed)==Write::created);
    assert(queue->take(14,14)->thread_birth==changed.thread_birth);
    queue->seal();assert(!queue->peek() && !queue->allocated_slots());

    // A full side queue always leaves ownership with the caller on rejection.
    queue->reset_quiescent();
    for(unsigned i=1;i<=Queue::capacity;++i)assert(queue->push(edge(i,i))==Write::created);
    assert(queue->push(edge(Queue::capacity+1))==Write::full);
    assert(queue->allocated_slots()==Queue::capacity);
    for(unsigned i=1;i<=Queue::capacity;++i) {
        const auto one=queue->take(i,UINT64_MAX);
        assert(one && one->first_ticket==i && one->last_ticket==i && one->hook_id==i);
    }
    assert(!queue->peek() && !queue->allocated_slots());
    assert(queue->push(edge(UINT64_MAX-1))==Write::created);
    assert(queue->push(edge(UINT64_MAX))==Write::extended);
    assert(queue->take(UINT64_MAX-1,UINT64_MAX)->last_ticket==UINT64_MAX && !queue->peek());

    // Repeatedly extend the open tail while the worker cuts inside spans at
    // arbitrary positions. Vary identity faster than the ring can hold over
    // the complete run, exercising sealed slot release and reuse.
    queue->reset_quiescent();
    constexpr std::uint64_t total=1'000'000;
    auto hook=[](std::uint64_t ticket){return static_cast<unsigned>(ticket/9%5);};
    std::thread producer([&]{
        for(std::uint64_t i=1;i<=total;++i) {
            const auto next=edge(i,hook(i));
            while(queue->push(next)==Write::full)std::this_thread::yield();
        }
        queue->seal();
    });
    for(std::uint64_t i=1;i<=total;) {
        auto span=queue->take(i,i+(i%13));
        if(!span){std::this_thread::yield();continue;}
        assert(span->first_ticket==i && span->last_ticket<=total && span->last_ticket>=i);
        for(auto ticket=i;ticket<=span->last_ticket;++ticket)
            assert(span->hook_id==hook(ticket) && span->entry_at(ticket)==(ticket%2!=0));
        i=span->last_ticket+1;
    }
    producer.join();
    assert(!queue->peek() && !queue->allocated_slots());
    const auto storage=queue->storage();assert(storage.created==storage.released);
    std::cout<<"PASS capture budget: planned HP span prefix, barriers, bounded capacity and concurrent reuse\n";
}
