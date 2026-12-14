#include "engine_capture_lane.h"
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <iostream>
#include <thread>
#include <cstdlib>
#include <new>
using namespace arkdps::capture;
static std::atomic<std::size_t> allocations{0};
void* operator new(std::size_t n){allocations.fetch_add(1);if(auto p=std::malloc(n))return p;throw std::bad_alloc();}
void operator delete(void* p) noexcept {std::free(p);}
void operator delete(void* p,std::size_t) noexcept {std::free(p);}
void* operator new[](std::size_t n){return ::operator new(n);}
void operator delete[](void* p) noexcept {std::free(p);}
void operator delete[](void* p,std::size_t) noexcept {std::free(p);}
static std::array<std::byte,record_capacity> buffer;
static void initialize(Lane& lane){
 lane.snapshot.byte_count=128;lane.snapshot.segment_count=1;lane.snapshot.field_count=1;lane.snapshot.error=Error::ok;
 lane.snapshot.segments[0]={0x10000,1,1,0,128,0,0};
 lane.snapshot.fields[0]=FieldState{};lane.snapshot.fields[0].id=1;lane.snapshot.fields[0].role=1;lane.snapshot.fields[0].error=Error::ok;
 for(unsigned i=0;i<128;++i)lane.snapshot.bytes[i]=std::byte(i);
}
static RecordHeader header(Lane& lane,std::uint64_t ticket){
 RecordHeader h;h.ticket=ticket;h.invocation=((ticket-1)/2)*2+1;h.lane=0;h.depth=1;h.thread_birth=lane.birth.load();
 h.phase=ticket%2?Phase::entry:Phase::leave;return h;
}
static void consume(CaptureLanes& manager,std::uint64_t expected){
 const auto ready=manager.next_ready(expected);assert(ready&&ready->ticket==expected);
 std::uint64_t ticket=0;std::size_t size=0;Lane* owner=nullptr;
 assert(manager.try_pop(*ready,ticket,buffer.data(),buffer.size(),size,owner)==CaptureQueue::PopResult::popped&&owner&&ticket==expected);
 RecordHeader h;std::memcpy(&h,buffer.data(),sizeof h);assert(h.ticket==expected&&h.byte_count==128);
 const auto start=sizeof h+sizeof(Segment)+sizeof(FieldState);
 assert(size==start+128);for(unsigned i=0;i<128;++i)assert(buffer[start+i]==std::byte(i));
 owner->consumed.records.fetch_add(1,std::memory_order_release);owner->consumed.bytes.fetch_add(size,std::memory_order_release);
}
static void pressure(unsigned paused_ms,unsigned duration_ms){
 // The real manager, actual serialized 128B payloads and default 4x24MiB pool.
 // Private test queues retain the shipped 8192/8MiB capacity; no per-lane64MiB.
 CaptureLanes manager;
 const unsigned edges=60000*duration_ms/1000;
 std::atomic<bool> start{false},done{false};std::atomic<unsigned> produced{0},popped{0};
 const auto began=std::chrono::steady_clock::now()+std::chrono::milliseconds(20);
 std::thread producer([&]{while(!start.load(std::memory_order_acquire))std::this_thread::yield();
  auto* lane=manager.current();assert(lane==manager.lanes[0].get());initialize(*lane);
  for(unsigned i=1;i<=edges;++i){
   const auto when=began+std::chrono::nanoseconds((std::uint64_t(i-1)*1000000000)/60000);
   while(std::chrono::steady_clock::now()<when)YieldProcessor();
   assert(manager.current()==lane);assert(manager.publish(*lane,header(*lane,i)));produced.store(i,std::memory_order_release);
  }done.store(true,std::memory_order_release);
 });
 std::thread consumer([&]{while(!start.load(std::memory_order_acquire))std::this_thread::yield();
  std::this_thread::sleep_until(began+std::chrono::milliseconds(paused_ms));
  for(unsigned i=1;i<=edges;){if(manager.next_ready(i)){consume(manager,i);popped.store(i++);}else{assert(!manager.failure.load());std::this_thread::yield();}}
 });
 const auto hot_allocations=allocations.load();
 start.store(true,std::memory_order_release);producer.join();consumer.join();
 assert(allocations.load()==hot_allocations);
 assert(done&&produced==edges&&popped==edges&&manager.failure.load()==0);
 auto& lane=*manager.lanes[0];const auto metric=lane_metric_snapshot(lane,false,0);
 assert(metric.consistent&&metric.resident_records==0&&metric.submitted==edges&&metric.peak_records>8192);
 assert(!manager.next_ready(edges+1));assert(manager.reclaim_terminated(0,true));
 assert(lane.generation==1&&lane.submitted.records==0&&lane.consumed.records==0);
 std::thread successor([&]{auto* same=manager.current();assert(same==&lane);initialize(*same);assert(manager.publish(*same,header(*same,edges+1)));});
 successor.join();assert(!manager.reclaim_terminated(0,true)); // Pending record pins the new birth.
 consume(manager,edges+1);const auto fresh=lane_metric_snapshot(lane,false,0);
 assert(fresh.generation==1&&fresh.submitted==1&&fresh.consumed==1&&fresh.thread_birth!=0);
 assert(manager.reclaim_terminated(0,true));
 std::cout<<"pressure pause="<<paused_ms<<"ms edges="<<edges<<" peak="<<metric.peak_records<<" bytes="<<metric.peak_bytes<<" fault=0 hot_cpp_allocations=0\n";
}
static void owned_header_only_records() {
    CaptureLanes manager({{1,1024},{2,1024}});
    auto& lane=*manager.lanes[0];
    lane.birth.store(41);
    lane.snapshot.checkpoint=13;
    lane.scratch[0]=std::byte{0x73};

    // Keep a private entry and a spilled leave outstanding simultaneously.
    for (unsigned ticket=1;ticket<=2;++ticket) {
        auto h=header(lane,ticket);
        h.planned_hp_omission=true;
        h.closed_after=ticket==2;
        h.args[0]=83+ticket;
        h.args[15]=91+ticket;
        h.publication_request=ticket==2?27:0;
        assert(manager.publish(lane,h));
        assert(lane.scratch[0]==std::byte{0x73});
        h.args.fill(0);
    }
    for (unsigned expected=1;expected<=2;++expected) {
        auto ready=manager.next_ready(expected);
        assert(ready && ready->source==(expected==1?CaptureLanes::Source::private_lane:CaptureLanes::Source::spill_bank));
        std::uint64_t ticket=0;
        std::size_t size=0;
        Lane* owner=nullptr;
        assert(manager.try_pop(*ready,ticket,buffer.data(),sizeof(RecordHeader)-1,size,owner)
            ==CaptureQueue::PopResult::destination_too_small);
        assert(size==sizeof(RecordHeader) && !owner && manager.next_ready(expected));
        assert(manager.try_pop(*ready,ticket,buffer.data(),buffer.size(),size,owner)==CaptureQueue::PopResult::popped);
        RecordHeader h;
        std::memcpy(&h,buffer.data(),sizeof h);
        assert(owner==&lane && ticket==expected && h.ticket==ticket && h.invocation==1);
        assert(h.phase==(expected==1?Phase::entry:Phase::leave) && h.closed_after==(expected==2));
        assert(h.args[0]==83+expected && h.args[15]==91+expected && h.planned_hp_omission);
        assert(h.checkpoint==13 && h.publication_request==(expected==2?27:0));
        assert(size==sizeof h && h.byte_count==0 && h.segment_count==0 && h.field_count==0);
        assert(!manager.next_ready(expected));
    }

    // A checkpoint alone is an attachment even if all other counts are zero.
    auto h=header(lane,3);
    h.planned_hp_omission=true;
    h.parent_checkpoint_count=1;
    lane.parent_checkpoints[0]={105,17,0};
    assert(manager.publish(lane,h));
    auto ready=manager.next_ready(3);
    assert(ready);
    std::uint64_t ticket=0;std::size_t size=0;Lane* owner=nullptr;
    assert(manager.try_pop(*ready,ticket,buffer.data(),buffer.size(),size,owner)==CaptureQueue::PopResult::popped);
    ParentCheckpoint checkpoint;
    std::memcpy(&checkpoint,buffer.data()+sizeof h,sizeof checkpoint);
    assert(size==sizeof h+sizeof checkpoint && checkpoint.invocation==105 && checkpoint.checkpoint==17);
}
static void check_descriptor_transport() {
    CaptureLanes manager({{1,1024},{2,1024}});
    auto& lane=*manager.lanes[0];
    lane.birth.store(89);
    initialize(lane);
    auto& s=lane.snapshot;
    s.segment_count=2;
    s.field_count=3;
    s.segments[0]={0x11000,29,3,0,72,7,1};
    s.segments[1]={0x22000,30,5,72,56,0,0};
    s.fields[0]={29,3,Error::changed_guard,0,0,0,1,0,1,7,Guard::before,true};
    s.fields[1]={30,5,Error::ok,1,0,0,0,1,2,0,Guard::none,false};
    s.fields[2]={31,5,Error::field_unreadable,0xffff,0x3344,23,1,2,2,0,Guard::none,false};
    lane.parent_checkpoints[0]={41,1,0};
    const auto fields=s.fields[2];
    const auto allocated=allocations.load();
    std::size_t encoded=0;
    for(unsigned i=1;i<=2;++i) {
        auto h=header(lane,i);h.parent_checkpoint_count=1;
        assert(manager.publish(lane,h,&encoded,true));
        assert(encoded<sizeof h+sizeof(ParentCheckpoint)+2*sizeof(Segment)+3*sizeof(FieldState)+128);
    }
    assert(allocations.load()==allocated);
    s.fields[2]={};s.segments[0]={};s.bytes.fill(std::byte{0});
    for(unsigned i=1;i<=2;++i) {
        const auto ready=manager.next_ready(i);
        assert(ready && ready->source==(i==1?CaptureLanes::Source::private_lane:CaptureLanes::Source::spill_bank));
        Lane* owner=nullptr;std::uint64_t ticket=0;std::size_t size=0;
        assert(manager.try_pop(*ready,ticket,buffer.data(),buffer.size(),size,owner)==CaptureQueue::PopResult::popped);
        RecordHeader h;std::memcpy(&h,buffer.data(),sizeof h);
        assert(h.descriptor_version==descriptor::version && ticket==i && size==encoded);
        ParentCheckpoint parent;std::memcpy(&parent,buffer.data()+sizeof h,sizeof parent);
        assert(parent.invocation==41 && parent.checkpoint==1);
        auto* data=buffer.data()+sizeof h+sizeof parent;
        size-=sizeof h+sizeof parent;
        std::array<std::byte,512> bad;
        std::memcpy(bad.data(),data,size);
        auto invalid=size;
        assert(!descriptor::expand(bad.data(),size,invalid,2,3,128)); // insufficient expansion room
        auto truncated=size-1;
        assert(!descriptor::expand(bad.data(),bad.size(),truncated,2,3,128));
        std::memcpy(bad.data(),data,size);
        bad[size-129]=std::byte{255}; // unknown flags
        assert(!descriptor::expand(bad.data(),bad.size(),invalid,2,3,128));
        assert(descriptor::expand(data,512,size,2,3,128));
        assert(size==2*sizeof(Segment)+3*sizeof(FieldState)+128);
        Segment segments[2];FieldState states[3];
        std::memcpy(segments,data,sizeof segments);
        std::memcpy(states,data+sizeof segments,sizeof states);
        assert(segments[0].address==0x11000 && segments[0].guard_id==7 && segments[0].checkpoint==1);
        assert(segments[1].field_id==30 && segments[1].role==5 && segments[1].offset==72 && segments[1].size==56);
        assert(states[0].guard==Guard::before && states[0].error==Error::changed_guard && states[0].required);
        assert(states[1].id==30 && !states[1].required && states[1].final_segment==1);
        assert(states[2].attempted_address==fields.attempted_address && states[2].attempted_size==23
               && states[2].error==fields.error && states[2].final_segment==0xffff);
        for(unsigned j=0;j<128;++j)assert(data[sizeof segments+sizeof states+j]==std::byte(j));
    }
    // Nonrepresentable checkpoints keep the complete legacy shape.
    initialize(lane);
    s.segments[0].checkpoint=16;
    assert(manager.publish(lane,header(lane,3),&encoded,true));
    assert(encoded==sizeof(RecordHeader)+sizeof(Segment)+sizeof(FieldState)+128);
    consume(manager,3);
    CaptureQueue q({2,9});
    unsigned char bytes[]={1,2,3,4,5,6,7,8,9};
    CaptureQueue::Part parts[]={{bytes,2},{bytes+2,5},{nullptr,0},{bytes+7,2}};
    assert(!q.push_parts(1,parts,4,8) && !q.head_ticket());
    assert(q.push(1,bytes,5));
    std::size_t size;std::uint64_t ticket;
    assert(q.try_pop(ticket,buffer.data(),9,size)==CaptureQueue::PopResult::popped);
    assert(q.push_parts(2,parts,4,9));
    assert(q.try_pop(ticket,buffer.data(),9,size)==CaptureQueue::PopResult::popped);
    assert(size==9 && ticket==2 && !std::memcmp(buffer.data(),bytes,9));
}
int main(){
 check_descriptor_transport();
 owned_header_only_records();
 static_assert(static_cast<unsigned>(LaneFault::queue_full)==4&&static_cast<unsigned>(LaneFault::publication_failure)==9);
 {
 auto malformed=std::make_unique<Lane>(CaptureQueue::Config{1,1024},1);std::atomic<unsigned> fault{0};
 malformed->snapshot.byte_count=max_bytes+1;
 assert(!CaptureLanes::publish_to_lane(*malformed,RecordHeader{},fault)&&fault==7);
 }
 pressure(300,600);pressure(500,800);
 {
 CaptureLanes manager({{1,1024},{2,1024}});auto* lane=manager.current();assert(lane);initialize(*lane);
 // One private record + four banks of two records. A full source is explicit4.
 for(unsigned i=1;i<=9;++i)assert(manager.publish(*lane,header(*lane,i)));
 assert(!manager.publish(*lane,header(*lane,10))&&manager.failure==4);
 manager.poison(LaneFault::publication_failure);assert(manager.failure==4); // First fault stays the cause.
 assert(!manager.next_ready(10));for(unsigned i=1;i<=9;++i)consume(manager,i);
 }
 {
 CaptureLanes manager({{1,1024},{1,1024}});
 // Sequential exited births are reusable only AFTER worker drain/replay proof.
 for(unsigned i=0;i<40;++i){std::thread thread([&]{auto* lane=manager.current();assert(lane==manager.lanes[0].get());});thread.join();
  assert(!manager.reclaim_terminated(0,false));assert(manager.reclaim_terminated(0,true));
 }
 assert(manager.lanes[0]->generation==40&&manager.lanes[0]->owner==0&&manager.failure==0);
 }
 {
 CaptureLanes manager({{1,1024},{1,1024}});manager.poison(LaneFault::publication_failure);manager.poison(LaneFault::queue_full);assert(manager.failure==9);
 }
 {
 CaptureLanes manager({{1,1024},{1,1024}});std::array<std::thread,16> threads;std::atomic<unsigned> entered{0};std::atomic<bool> release{false};
 for(auto& thread:threads)thread=std::thread([&]{assert(manager.current());entered.fetch_add(1);while(!release.load())std::this_thread::yield();});
 while(entered.load()!=16)std::this_thread::yield();
 assert(manager.current()==nullptr&&manager.failure==2); // True active17 is still unsupported.
 for(unsigned i=0;i<16;++i)assert(!manager.reclaim_terminated(i,true));
 release.store(true);for(auto& thread:threads)thread.join();for(unsigned i=0;i<16;++i)assert(manager.reclaim_terminated(i,true));
 }
 std::cout<<"lane spill integration: FIFO/60000edges/s/300+500ms/full4+9/sequential40/active17 passed\n";
}
