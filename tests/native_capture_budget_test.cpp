// Self-owned storage/control fixture. No VM, hooks, foreign process, or game.
#include "engine_capture_lane.h"
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <new>
#include <thread>
#ifdef _WIN32
#include <psapi.h>
#include <malloc.h>
#endif
using namespace arkdps::capture;
thread_local volatile bool forbid_allocation=false;
void* operator new(std::size_t n){if(forbid_allocation)throw std::bad_alloc();if(auto* p=std::malloc(n?n:1))return p;throw std::bad_alloc();}
void* operator new[](std::size_t n){return ::operator new(n);}
void operator delete(void* p)noexcept{std::free(p);}void operator delete[](void* p)noexcept{std::free(p);}
void operator delete(void* p,std::size_t)noexcept{std::free(p);}void operator delete[](void* p,std::size_t)noexcept{std::free(p);}
void* operator new(std::size_t n,std::align_val_t alignment){
 if(forbid_allocation)throw std::bad_alloc();
 const auto a=static_cast<std::size_t>(alignment);
#ifdef _WIN32
 if(auto* p=_aligned_malloc(n?n:1,a))return p;
#else
 if(auto* p=std::aligned_alloc(a,((n?n:1)+a-1)/a*a))return p;
#endif
 throw std::bad_alloc();
}
void* operator new[](std::size_t n,std::align_val_t a){return ::operator new(n,a);}
void operator delete(void* p,std::align_val_t)noexcept{
#ifdef _WIN32
 _aligned_free(p);
#else
 std::free(p);
#endif
}
void operator delete[](void* p,std::align_val_t a)noexcept{::operator delete(p,a);}
void operator delete(void* p,std::size_t,std::align_val_t a)noexcept{::operator delete(p,a);}
void operator delete[](void* p,std::size_t,std::align_val_t a)noexcept{::operator delete(p,a);}
static std::array<std::byte,record_capacity> output;
static void initialize(Lane& lane,unsigned payload=128){lane.snapshot.byte_count=payload;lane.snapshot.segment_count=1;lane.snapshot.field_count=1;lane.snapshot.error=Error::ok;
 lane.snapshot.segments[0]={0x10000,1,1,0,payload,0,0};lane.snapshot.fields[0]=FieldState{};lane.snapshot.fields[0].id=1;lane.snapshot.fields[0].role=1;
 for(unsigned i=0;i<payload;++i)lane.snapshot.bytes[i]=std::byte(i);}
static RecordHeader header(Lane& lane,std::uint64_t ticket){RecordHeader h;h.ticket=ticket;h.invocation=ticket;h.lane=0;h.thread_birth=lane.birth.load();h.phase=ticket%2?Phase::entry:Phase::leave;return h;}
static void consume(CaptureLanes& lanes,std::uint64_t expected){const auto ready=lanes.next_ready(expected);assert(ready);std::size_t size=0;std::uint64_t ticket=0;Lane* owner=nullptr;
 assert(lanes.try_pop(*ready,ticket,output.data(),output.size(),size,owner)==CaptureQueue::PopResult::popped&&ticket==expected&&owner);
 RecordHeader h;std::memcpy(&h,output.data(),sizeof h);assert(h.ticket==expected&&size==sizeof h+sizeof(Segment)+sizeof(FieldState)+h.byte_count);
 const auto start=size-h.byte_count;for(unsigned i=0;i<h.byte_count;++i)assert(output[start+i]==std::byte(i));
 owner->consumed.records.fetch_add(1,std::memory_order_release);owner->consumed.bytes.fetch_add(size,std::memory_order_release);}
static void planned_storage_and_timing() {
 CaptureLanes::Config c;c.lane_queue={4,4096};c.spill={1,4096,4,true,1,1,0};
 CaptureLanes lanes(c);auto* lane=lanes.current();assert(lane);
 // The standalone publisher exposes only its ordinary queue to its reader.
 {
  auto standalone=std::make_unique<Lane>();
  auto edge=header(*standalone,1);
  edge.planned_hp_omission=true;edge.active=edge.depth=1;edge.thread_id=7;edge.thread_birth=11;
  assert(simple_planned_hp_edge(edge));
  std::atomic<unsigned> failure{0};
  assert(CaptureLanes::publish_to_lane(*standalone,edge,failure));
  std::uint64_t ticket=0;std::size_t size=0;
  assert(standalone->queue.try_pop(ticket,output.data(),output.size(),size)==CaptureQueue::PopResult::popped);
  assert(ticket==1 && size==sizeof(RecordHeader) && !standalone->planned_spans.peek());
 }
 {
  CaptureLanes damaged(c);
  auto* owner=damaged.current();
  auto edge=header(*owner,1);
  edge.planned_hp_omission=true;edge.active=edge.depth=1;
  edge.thread_id=owner->owner.load()==7?8:7;
  assert(damaged.publish(*owner,edge));
  auto ready=damaged.next_ready(1);
  assert(ready && !damaged.take_planned_hp_span(*ready,1));
  assert(damaged.terminal_failure==static_cast<unsigned>(LaneFault::invalid_record));
 }
 const auto descriptor=PlannedHpSpanQueue::descriptor_bytes();
 std::uint64_t encoded=0;
 for(unsigned i=1;i<=130;++i) {
  auto h=header(*lane,i);h.planned_hp_omission=true;h.active=h.depth=1;h.thread_id=lane->owner.load();
  h.activity_begin=(i-1)/2*2+1;h.activity=i;h.closed_after=i%2==0;
  if(h.closed_after)h.invocation=i-1;
  h.captured_qpc=100+i;
  std::size_t storage=123;
  forbid_allocation=true;assert(lanes.publish(*lane,h,&storage));forbid_allocation=false;
  const auto expected=i%64==1 ? sizeof h : i%64==2 ? descriptor : 0;
  assert(storage==expected);encoded+=storage;
 }
 auto status=lane_metric_snapshot(*lane,false,0);
 assert(status.submitted==130 && status.submitted_bytes==encoded && status.resident_bytes==encoded);
 assert(status.planned_span_edges==127 && status.planned_span_records==3 && status.planned_timing_samples==3);
 for(unsigned i=1;i<=130;) {
  auto ready=lanes.next_ready(i);assert(ready);
  if(i%64==1) {
   std::size_t size=0;std::uint64_t ticket=0;Lane* owner=nullptr;
   assert(lanes.try_pop(*ready,ticket,output.data(),output.size(),size,owner)==CaptureQueue::PopResult::popped);
   RecordHeader h;std::memcpy(&h,output.data(),sizeof h);
   assert(owner==lane && size==sizeof h && ticket==i && h.captured_qpc==100+i);
   ++owner->consumed.records;owner->consumed.bytes+=size;++i;
  } else {
   assert(ready->source==CaptureLanes::Source::planned_hp_span);
   auto span=lanes.take_planned_hp_span(*ready,UINT64_MAX);
   assert(span && span->first_ticket==i && span->last_ticket==(std::min)(130u,i+62));
   i=static_cast<unsigned>(span->last_ticket)+1;
  }
 }
 assert(!lanes.next_ready(131));
 status=lane_metric_snapshot(*lane,false,0);
 assert(status.consistent && status.resident_records==0 && status.resident_bytes==descriptor);
 assert(status.submitted_bytes-status.consumed_bytes==descriptor);
 lanes.discard_quiescent();
 assert(lane_metric_snapshot(*lane,false,0).resident_bytes==0);
 assert(lanes.reset_quiescent_owners());
 status=lane_metric_snapshot(*lane,false,0);
 assert(!status.submitted_bytes && !status.consumed_bytes && !status.planned_span_edges && !status.planned_timing_samples);
}
static void reserve_by_traffic(){
 const auto config=CaptureLanes::budget_config(1024);
 CaptureLanes::SpillReserve r;
 r.sample(0,0,config.spill);assert(!r.keep&&!r.due(499));
 r.sample(500,7700000,config.spill);assert(r.keep==6);
 r.sample(501,100000000,config.spill);assert(r.keep==6);
 r.sample(1000,100000000,config.spill);assert(r.keep==12);
 r.sample(1500,0,config.spill);assert(!r.keep); // reset counter
 r.sample(2000,15000000,config.spill);assert(r.keep==12);
 r.sample(8300,160000000,config.spill);assert(!r.keep); // missing observations
 r.sample(8800,160000000,config.spill);assert(!r.keep);
 const auto small=CaptureLanes::budget_config(512);
 r.sample(9300,UINT64_MAX,small.spill);assert(r.keep==small.spill.banks/4);
 CaptureSpillPool pool({4,256,8,true,2,2,0});
 pool.maintain(5);assert(pool.prepared_banks()==3);
 pool.maintain(5);assert(pool.prepared_banks()==3);
 pool.maintain();assert(pool.prepared_banks()==2);
}
static void geometry(){
 reserve_by_traffic();
 static_assert(CaptureQueue::metadata_record_size()==sizeof(std::uint64_t)+2*sizeof(std::size_t));
 for(auto value:{511u,2049u}){bool rejected=false;try{CaptureLanes::budget_config(value);}catch(const std::invalid_argument&){rejected=true;}assert(rejected);}
 for(auto mib:{512u,1024u,2048u}){CaptureLanes lanes(CaptureLanes::budget_config(mib));auto s=lanes.memory_status();
  assert(s.enabled&&s.requested_budget_mib==mib&&s.budget_bytes==std::uint64_t(mib)*1024*1024&&s.maximum_storage_bytes<=s.budget_bytes);
  assert(s.prepared_banks==4&&s.free_banks==4&&s.maximum_banks<=128&&s.prepared_storage_bytes<s.maximum_storage_bytes);
  assert(s.slot_capacity==16*2048ull+s.maximum_banks*65536ull&&s.arena_capacity==16*2*1024*1024ull+s.maximum_banks*16*1024*1024ull);
  const auto excluded=sizeof(decltype(Lane::calls))+sizeof(decltype(Lane::snapshot))+sizeof(decltype(Lane::parent_checkpoints))+sizeof(decltype(Lane::scratch));
  assert(s.fixed_capture_working_bytes==16*excluded);
  std::cout<<"{\"kind\":\"geometry\",\"mib\":"<<mib<<",\"banks\":"<<s.maximum_banks<<",\"maximum\":"<<s.maximum_storage_bytes<<",\"prepared\":"<<s.prepared_storage_bytes<<",\"fixed_working\":"<<s.fixed_capture_working_bytes<<",\"slots\":"<<s.slot_capacity<<"}\n";
 }
}
static void bounds(){
 const auto packed=sizeof(RecordHeader)+sizeof(Segment)+sizeof(FieldState)+128;
 for(bool byte_bound:{false,true}){CaptureLanes::Config c;c.lane_queue={byte_bound?8u:1u,byte_bound?packed:4096};c.spill.metadata_slots=byte_bound?8:1;c.spill.arena_bytes=byte_bound?packed:4096;
  CaptureLanes lanes(c);auto* lane=lanes.current();assert(lane==lanes.lanes[0].get());initialize(*lane);
  forbid_allocation=true;for(unsigned i=1;i<=5;++i)assert(lanes.publish(*lane,header(*lane,i)));assert(!lanes.publish(*lane,header(*lane,6)));forbid_allocation=false;
  auto f=lanes.queue_failure_snapshot();assert(f.available&&f.ticket==6&&f.lane==0&&f.attempted_bytes==packed&&lanes.failure==4);
  assert(f.private_queue.used_slots==1&&f.private_queue.used_bytes==packed);
  assert(byte_bound?f.spill.byte_rejections==4:f.spill.slot_rejections==4);
  assert(byte_bound?f.spill.slot_rejections==0:f.spill.byte_rejections==0);
  lanes.poison(LaneFault::publication_failure);assert(lanes.failure==4&&lanes.queue_failure_snapshot().ticket==6);
  assert(lanes.terminal_failure==static_cast<unsigned>(LaneFault::publication_failure));
  for(unsigned i=1;i<=5;++i)consume(lanes,i);
 }
 CaptureLanes::Config c;c.lane_queue={1,4096};c.spill={1,4096,4,true,1,1,0};CaptureLanes lanes(c);auto* lane=lanes.current();initialize(*lane);
 forbid_allocation=true;assert(lanes.publish(*lane,header(*lane,1))&&lanes.publish(*lane,header(*lane,2))&&!lanes.publish(*lane,header(*lane,3)));forbid_allocation=false;
 auto f=lanes.queue_failure_snapshot();assert(f.available&&f.spill.unprepared_banks==3&&f.spill.prepared_banks==1&&f.spill.owned_banks==1&&lanes.failure==4);
 lanes.maintain_spill();assert(lanes.memory_status().prepared_banks==2&&lanes.failure==4&&lanes.queue_failure_snapshot().ticket==3);
}
static void discard_quiescent_queue(){
 CaptureLanes::Config config;config.lane_queue={1,4096};config.spill={1,4096,4,true,1,1,0};
 CaptureLanes lanes(config);auto* lane=lanes.current();assert(lane);initialize(*lane);
 assert(lanes.publish(*lane,header(*lane,1)));assert(lanes.publish(*lane,header(*lane,2)));
 assert(!lanes.publish(*lane,header(*lane,3))&&recoverable_queue_fault(lanes.failure));
 assert(!lanes.terminal_failure);lanes.reserved.store(3);
 lanes.enabled=true;
 std::atomic<unsigned> phase{0};
 std::thread admitted([&]{
  {
   CaptureLanes::EntryPin pin(lanes);assert(pin);
   phase=1;
   while(phase!=2)std::this_thread::yield();
   lane->depth=1;
  }
  phase=3;
  while(phase!=4)std::this_thread::yield();
  lane->depth=0;
 });
 while(phase!=1)std::this_thread::yield();
 lanes.enabled.store(false,std::memory_order_seq_cst);
 CaptureLanes::EntryPin late(lanes);assert(!late&&!lanes.calls_quiescent());
 phase=2;
 while(phase!=3)std::this_thread::yield();
 assert(!lanes.calls_quiescent()); // The captured leave still owns the lane.
 phase=4;admitted.join();assert(lanes.calls_quiescent());
 const auto before=lanes.memory_status();
 forbid_allocation=true;lanes.discard_quiescent();forbid_allocation=false;
 const auto after=lanes.memory_status();
 assert(!lanes.next_ready(1)&&!lanes.next_ready(2)&&lanes.reserved==3&&!lanes.queue_failure_snapshot().available);
 assert(before.prepared_banks==after.prepared_banks&&after.free_banks==1);
 assert(lanes.failure==4);lanes.failure=0;
 assert(lanes.publish(*lane,header(*lane,4)));assert(lanes.publish(*lane,header(*lane,5)));
 consume(lanes,4);consume(lanes,5);
}
static void partial_bank_revisit(){
 CaptureSpillPool pool({2,64,2,true,2,2,0});CaptureSpillPool::ProducerCursor cursor;std::uint64_t value=9,ticket=0;std::size_t size=0;
 assert(pool.try_push(1,1,&value,8,&cursor)&&pool.try_push(1,2,&value,8,&cursor)&&pool.try_push(1,3,&value,8,&cursor));
 assert(pool.try_pop(0,ticket,&value,8,size)==CaptureQueue::PopResult::popped&&ticket==1);
 assert(pool.try_push(1,4,&value,8,&cursor)&&pool.try_push(1,5,&value,8,&cursor));
 assert(!pool.try_push(1,6,&value,8,&cursor)); // All four slots now genuinely occupied.
 for(auto expected:{2ull,3ull,4ull,5ull}){std::size_t bank=128;for(std::size_t i=0;i<2;++i)if(pool.head_ticket(i)==expected)bank=i;assert(bank<2);assert(pool.try_pop(bank,ticket,&value,8,size)==CaptureQueue::PopResult::popped&&ticket==expected);pool.reap_empty(bank);}
 assert(pool.free_banks()==2);
}
static void preparation_backoff(){
 CaptureSpillPool pool({1,64,4,true,1,1,0});CaptureSpillPool::ProducerCursor cursor;std::uint64_t value=1;assert(pool.try_push(1,1,&value,8,&cursor));
 forbid_allocation=true;for(unsigned i=0;i<500;++i)pool.maintain();forbid_allocation=false;
 std::cout<<"backoff failures="<<pool.prepare_failures()<<" prepared="<<pool.prepared_banks()<<std::endl;
 assert(pool.prepare_failures()==1&&pool.prepared_banks()==1);
 // A sleep is not a clock deadline. Poll the worker under a bounded steady
 // deadline instead of sampling the retry boundary after one near-1s sleep.
 const auto retry_started=std::chrono::steady_clock::now();
 const auto retry_deadline=retry_started+std::chrono::seconds(3);
 while(pool.prepared_banks()!=2&&std::chrono::steady_clock::now()<retry_deadline){
  pool.maintain();
  if(pool.prepared_banks()!=2)std::this_thread::sleep_for(std::chrono::milliseconds(10));
 }
 const auto retry_elapsed=std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now()-retry_started).count();
 std::cout<<"backoff recovered elapsed_ms="<<retry_elapsed<<" failures="<<pool.prepare_failures()<<" prepared="<<pool.prepared_banks()<<std::endl;
 assert(pool.prepare_failures()==1&&pool.prepared_banks()==2);
}
#ifdef _WIN32
static std::atomic<unsigned> guarded{0};static std::uintptr_t guard_address=0;
static LONG CALLBACK handler(EXCEPTION_POINTERS* e){if(e->ExceptionRecord->ExceptionCode!=STATUS_GUARD_PAGE_VIOLATION||e->ExceptionRecord->NumberParameters<2||e->ExceptionRecord->ExceptionInformation[1]<guard_address||e->ExceptionRecord->ExceptionInformation[1]>=guard_address+4096)return EXCEPTION_CONTINUE_SEARCH;
 guarded.store(1);const auto deadline=GetTickCount64()+3000;while(guarded.load()!=2){if(GetTickCount64()>deadline)return EXCEPTION_CONTINUE_SEARCH;YieldProcessor();}return EXCEPTION_CONTINUE_EXECUTION;}
static void writer_excludes_trim(){
 CaptureSpillPool pool({1,4096,4,true,1,1,0});CaptureSpillPool::ProducerCursor cursor;
 void* memory=VirtualAlloc(nullptr,4096,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE);assert(memory);const std::uint64_t magic=77;std::memcpy(memory,&magic,8);
 guard_address=reinterpret_cast<std::uintptr_t>(memory);auto h=AddVectoredExceptionHandler(1,handler);assert(h);DWORD previous=0;assert(VirtualProtect(memory,4096,PAGE_READWRITE|PAGE_GUARD,&previous));
 std::thread writer([&]{forbid_allocation=true;assert(pool.try_push(1,1,memory,8,&cursor));forbid_allocation=false;});
 const auto deadline=GetTickCount64()+3000;while(guarded.load()!=1){assert(GetTickCount64()<deadline);std::this_thread::yield();}
 for(unsigned i=0;i<50;++i){pool.maintain();}
 assert(pool.owner_state(0)==(1|CaptureSpillPool::busy)&&pool.trimmed()==0);
 auto f=pool.failure_snapshot(2,8);assert(f.busy_banks==1);guarded.store(2);writer.join();
 std::uint64_t ticket=0,copied=0;std::size_t size=0;assert(pool.try_pop(0,ticket,&copied,8,size)==CaptureQueue::PopResult::popped&&copied==magic);assert(pool.reap_empty(0));pool.maintain();assert(pool.prepared_banks()==1&&pool.trimmed()==1);
 RemoveVectoredExceptionHandler(h);VirtualFree(memory,0,MEM_RELEASE);
}
static std::size_t commitment(){PROCESS_MEMORY_COUNTERS_EX info{};assert(GetProcessMemoryInfo(GetCurrentProcess(),reinterpret_cast<PROCESS_MEMORY_COUNTERS*>(&info),sizeof info));return info.PrivateUsage;}
#endif
static void growth_and_trim(){
 CaptureLanes::Config c=CaptureLanes::budget_config(512);c.spill.idle_milliseconds=0;CaptureLanes lanes(c);auto* lane=lanes.current();initialize(*lane,32768);
#ifdef _WIN32
 const auto before_commit=commitment();
#endif
 const auto before=lanes.memory_status();std::uint32_t peak=before.prepared_banks;
 for(unsigned i=1;i<=2400;++i){forbid_allocation=true;assert(lanes.publish(*lane,header(*lane,i)));forbid_allocation=false;
  if(i%20==0){lanes.maintain_spill();peak=(std::max)(peak,lanes.memory_status().prepared_banks);}}
 const auto grown=lanes.memory_status();assert(peak>4&&grown.maximum_storage_bytes<=grown.budget_bytes&&grown.prepared_storage_bytes<=grown.maximum_storage_bytes);
#ifdef _WIN32
 const auto grown_commit=commitment();assert(grown_commit>before_commit+16*1024*1024);
#endif
 for(unsigned i=1;i<=2400;++i)consume(lanes,i);
 for(unsigned i=0;i<256;++i){lanes.maintain_spill();}
 const auto after=lanes.memory_status();assert(after.prepared_banks==4&&after.free_banks==4&&after.trimmed>0&&after.prepared_storage_bytes==before.prepared_storage_bytes);
#ifdef _WIN32
 const auto after_commit=commitment();assert(grown_commit>after_commit+16*1024*1024);
#endif
 // Re-growth after retirement cannot use a stale queue pointer or old bytes.
 initialize(*lane,128);for(unsigned i=2401;i<2501;++i){forbid_allocation=true;assert(lanes.publish(*lane,header(*lane,i)));forbid_allocation=false;}for(unsigned i=2401;i<2501;++i)consume(lanes,i);assert(lanes.failure==0);
 std::cout<<"{\"kind\":\"growth_trim\",\"peak_banks\":"<<peak<<",\"trimmed\":"<<after.trimmed<<",\"final_prepared\":"<<after.prepared_storage_bytes<<"}\n";
}
static void capture_budget_scope(){
 CaptureLanes::Config config;config.lane_queue={1,4096};config.spill={1,4096,4,true,1,1,0};
 CaptureLanes lanes(config);auto* lane=lanes.current();initialize(*lane);
 lane->snapshot.error=Error::budget_exhausted;
 lane->snapshot.fields[0].error=Error::budget_exhausted;
 forbid_allocation=true;assert(!lanes.publish(*lane,header(*lane,1)));forbid_allocation=false;
 assert(lanes.failure==static_cast<unsigned>(LaneFault::capture_budget)&&!lanes.terminal_failure&&recoverable_queue_fault(lanes.failure));
 assert(!lane->queue.head_ticket());
 lanes.failure=0;lane->snapshot.field_count=1;lane->snapshot.fields[0].error=Error::bounds;
 forbid_allocation=true;assert(!lanes.publish(*lane,header(*lane,2)));forbid_allocation=false;
 assert(lanes.failure==static_cast<unsigned>(LaneFault::invalid_record)&&lanes.terminal_failure==static_cast<unsigned>(LaneFault::invalid_record));
}
static void owner_reset_and_admitted_identity(){
 CaptureLanes::Config config;config.lane_queue={1,4096};config.spill={1,4096,4,true,1,1,0};
 CaptureLanes lanes(config);auto* lane=lanes.current();assert(lane);const auto owner=lane->owner.load();const auto birth=lane->birth.load();
 assert(!lanes.find_admitted_current());lane->depth=1;assert(lanes.find_admitted_current()==lane);
 auto& orphan=*lanes.lanes[1];orphan.owner=owner;orphan.birth=birth+1;orphan.depth=1;
 assert(!lanes.find_admitted_current());orphan.depth=0;assert(lanes.find_admitted_current()==lane);
 orphan.owner=0;orphan.birth=0;
 for(unsigned index=1;index<lane_count;++index){
  auto& other=*lanes.lanes[index];
  assert(!lanes.owner_id(index));
  other.owner=owner;other.depth=1;other.birth=0;
  assert(lanes.owner_id(index)==owner && lanes.find_admitted_current()==lane);
  other.birth=birth+index;
  assert(!lanes.find_admitted_current());
  other.depth=0;other.birth=0;other.owner=0;
  assert(!lanes.owner_id(index) && lanes.find_admitted_current()==lane);
 }
 assert(!lanes.reset_quiescent_owners()&&lane->owner==owner);lane->depth=0;
 lanes.enabled=true;assert(!lanes.reset_quiescent_owners()&&lane->owner==owner);lanes.enabled=false;
 initialize(*lane);assert(lanes.publish(*lane,header(*lane,1)));
 assert(!lanes.reset_quiescent_owners()&&lane->owner==owner);lanes.discard_quiescent();
 const auto tag=lane->spill_owner_tag.load(),generation=lane->generation.load();
 lane->worker_thread_handle=OpenThread(SYNCHRONIZE|THREAD_QUERY_LIMITED_INFORMATION,FALSE,owner);assert(lane->worker_thread_handle);
 lane->worker_handle_tid=owner;lane->worker_handle_birth=birth;lane->spill_cursor.bank=0;lane->spill_cursor.owned[0]=1;
 lanes.poison(LaneFault::threads_full);assert(!lanes.terminal_failure&&recoverable_queue_fault(lanes.failure));
 forbid_allocation=true;assert(lanes.reset_quiescent_owners());forbid_allocation=false;
 assert(lane->owner==0&&lane->birth==0&&lane->generation==generation+1&&lane->spill_owner_tag==tag+lane_count);
 assert(!lane->worker_thread_handle&&!lane->worker_handle_tid&&!lane->worker_handle_birth);
 assert(lane->spill_cursor.bank==CaptureSpillPool::no_bank&&!lane->spill_cursor.owned[0]&&!lane->spill_cursor.owned[1]);
 lanes.failure=0;assert(lanes.current()==lane&&lane->birth==birth);
 // Exhausted owner namespaces cannot alias a prior producer hint. Validate
 // every lane before mutation so a late exhausted tag retires none of them.
 lanes.lanes.back()->spill_owner_tag=CaptureSpillPool::owner_mask;
 const auto intact=lane->spill_owner_tag.load();assert(!lanes.reset_quiescent_owners());
 assert(lanes.failure==static_cast<unsigned>(LaneFault::owner_tag_exhausted)&&lanes.terminal_failure==static_cast<unsigned>(LaneFault::owner_tag_exhausted));
 assert(lane->owner==owner&&lane->birth==birth&&lane->spill_owner_tag==intact);
 assert(!recoverable_queue_fault(static_cast<unsigned>(LaneFault::owner_tag_exhausted)));
 assert(recoverable_queue_fault(static_cast<unsigned>(LaneFault::depth_full))&&recoverable_queue_fault(static_cast<unsigned>(LaneFault::entry_unavailable)));
 CaptureLanes overlapping(config);
 for(auto& occupied:overlapping.lanes){occupied->owner=MAXDWORD;occupied->birth=1;}
 overlapping.poison(LaneFault::queue_full);
 assert(!overlapping.current()&&overlapping.failure==static_cast<unsigned>(LaneFault::queue_full));
 assert(overlapping.owner_capacity_pending&&!overlapping.terminal_failure);
 overlapping.enabled=true;assert(!overlapping.reset_quiescent_owners()&&overlapping.owner_capacity_pending);
 overlapping.enabled=false;overlapping.discard_quiescent();
 assert(overlapping.owner_capacity_pending);forbid_allocation=true;assert(overlapping.reset_quiescent_owners());forbid_allocation=false;
 assert(!overlapping.owner_capacity_pending&&overlapping.failure==static_cast<unsigned>(LaneFault::queue_full));
 assert(overlapping.current());
}
int main(){geometry();planned_storage_and_timing();bounds();capture_budget_scope();owner_reset_and_admitted_identity();discard_quiescent_queue();partial_bank_revisit();preparation_backoff();
#ifdef _WIN32
 writer_excludes_trim();
#endif
 growth_and_trim();std::cout<<"PASS capture budget: geometry512/1024/2048/slot+byte/unprepared-recoverable4/owned-revisit/backoff/busy-exclusion/grow-trim\n";return 0;
}
