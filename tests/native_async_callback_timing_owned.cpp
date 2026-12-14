#include "engine_capture_timing.h"
#include <cassert>
#include <atomic>
#include <thread>
#include <iostream>
using namespace arkdps::capture;
int main(){
 auto registry=new CallbackTimingRegistry;
 // Advance the historical generator once per block. A fixed stride would
 // alias alternating edges or repeat the same position on periodic inputs.
 std::uint32_t expected=0x9e3779b9u^(4u*0x85ebca6bu);
 std::array<unsigned,128> budget{},system{};
 auto uninstrumented=new CallbackTimingRegistry;
 unsigned prior=0;
 for(unsigned block=0;block<65536;++block) {
   expected^=expected<<13;expected^=expected>>17;expected^=expected<<5;
   unsigned ordinary=0,first=0,second=0;
   for(unsigned pos=0;pos<128;++pos) {
     bool draw=false;const bool normal=registry->select(3,&draw);
     assert(normal==uninstrumented->select(3));
     assert(normal==(pos==(expected&127u)) && !(normal&&draw));
     if(normal) {
       assert(block*128+pos-prior<=255);
       prior=block*128+pos;
       ++ordinary;++budget[pos];
     }
     if(draw) {
       ++system[pos];++(pos<64?first:second);
     }
   }
   assert(ordinary==1 && first==1 && second==1);
 }
 assert(registry->random[3].state.load()==expected && !registry->random[0].state.load());
 for(unsigned pos=0;pos<128;++pos) {
   assert(budget[pos]>384 && budget[pos]<640);
   assert(system[pos]>800 && system[pos]<1248);
 }
 delete uninstrumented;
 auto& separate=registry->system_cell(0,3,false);
 separate.record(6,2,8,7);separate.record(6,0,0,0);
 assert(!separate.snapshot(6));
 separate.record(6,2,1,7);separate.record(6,1,0,0);
 const auto cost=separate.snapshot(6);
 assert(cost&&cost->callback_count==2&&cost->read_count==3&&cost->read_qpc==1&&cost->snapshot_qpc==7);
 assert(!registry->cell(0,3,false).snapshot(6));
 separate.record(7,1,1,4);
 assert(!separate.snapshot(6)&&separate.snapshot(7)->callback_count==1);
 assert(!registry->system_cell(0,3,true).snapshot(7));
 // A query can replace every first read. Include such snapshots in the
 // denominator, preserve failure counts, reject impossible subtotals.
 separate.record(8,0,0,8,1,4,4,2);
 separate.record(8,3,1,7,1,3,0,5);
 separate.record(8,1,4,5,1,2,1,2);
 separate.record(8,1,0,5,1,3,4,1);
 separate.record(8,1,0,5,1,52,0,1);
 separate.record(8,0,1,5,1,2,1,1);
 separate.record(8,1,0,5,0,0,0,1);
 const auto batch=separate.snapshot(8);
 assert(batch&&batch->callback_count==2&&batch->read_count==3&&batch->read_qpc==1&&batch->snapshot_qpc==15);
 assert(batch->query_count==2&&batch->query_pages==7&&batch->query_accepted==4&&batch->query_qpc==7);
 separate.record(8,0,0,8,1,51,51,2);
 assert(separate.snapshot(8)->callback_count==3 && separate.snapshot(8)->query_pages==58);
 separate.record(9,1,1,3);
 const auto fresh=separate.snapshot(9);
 assert(fresh&&!fresh->query_count&&!fresh->query_pages&&!fresh->query_accepted&&!fresh->query_qpc);
 unsigned selected=0,positions=0;
 for(unsigned i=0;i<100000;++i)if(registry->select(0)){++selected;positions|=1u<<(i%32);}
 assert(selected>500&&selected<1100 && (positions&(positions-1)));
 auto& cell=registry->cell(0,3,false);assert(!cell.snapshot(1));
 cell.record(1,7,2,16,128,false);auto first=cell.snapshot(1);
 assert(first&&first->samples==1&&first->ticks==7&&first->reads==2&&first->enqueued_bytes==128);
 assert(!cell.snapshot(2));cell.record(2,3,4,32,0,true);auto second=cell.snapshot(2);
 assert(second&&second->samples==1&&second->ticks==3&&second->drops==1&&!cell.snapshot(1));
 auto& concurrent=registry->cell(1,4,true);std::atomic<bool> finished{false};
 cell.record(3,9,1,8,16,false,6);
 cell.record(3,3,0,0,0,false);
 cell.record(3,1,0,0,0,false,2);
 auto split=cell.snapshot(3);
 assert(split && split->samples==3 && split->ticks==13 && split->snapshots==1 && split->snapshot_ticks==6);
 cell.record(4,9,1,8,16,false,0);
 assert(cell.snapshot(4)->snapshots==1 && cell.snapshot(4)->snapshot_ticks==0 && !cell.snapshot(3));
 std::thread producer([&]{for(unsigned i=0;i<20000;++i)concurrent.record(9,3,2,8,16,false);finished=true;});
 while(!finished.load())if(const auto sample=concurrent.snapshot(9)){
   assert(sample->ticks==sample->samples*3&&sample->reads==sample->samples*2
       &&sample->read_bytes==sample->samples*8&&sample->enqueued_bytes==sample->samples*16&&sample->maximum==3);
 }
 producer.join();assert(concurrent.snapshot(9)->samples==20000);delete registry;
 std::cout<<"random sampling, generation isolation and nonblocking consistent snapshots passed\n";
}
