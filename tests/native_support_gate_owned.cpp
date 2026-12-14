#include "engine_capture_pipeline.h"
#include "engine_terminal_fence.h"
#include <iostream>
#include <stdexcept>
using namespace arkdps::capture;
static void require(bool value,const char* name){if(!value)throw std::runtime_error(name);}
static bool own_read(void*,std::uintptr_t at,void* out,std::size_t size)noexcept{
 std::memcpy(out,reinterpret_cast<const void*>(at),size);return true;
}
int main(){try{
 std::atomic<unsigned> active{0};std::atomic<std::uint64_t> activity{41},epoch{7};
 std::uintptr_t singleton=0;TerminalFence fence;
 require(fence.certify_singleton(reinterpret_cast<const std::byte*>(&singleton),sizeof singleton),"singleton");
 require(fence.add(reinterpret_cast<std::uintptr_t>(&singleton),reinterpret_cast<const std::byte*>(&singleton),sizeof singleton),"witness");
 fence.verified=true;fence.activity=41;fence.ticket=2;
 require(fence.accepts(active,2,activity,own_read,nullptr),"existing terminal fence");
 std::cout<<"VALID_EXECUTION owned gate setup\n"<<std::flush;
 require(pin_mode_entry(active,activity,epoch,false)==7&&active==1&&activity==41,"suppressed entry grace/activity");
 require(!fence.accepts(active,2,activity,own_read,nullptr),"suppressed active terminal veto");
 active.fetch_sub(1);
 require(fence.accepts(active,2,activity,own_read,nullptr),"off-domain helper invalidated terminal activity");
 require(pin_mode_entry(active,activity,epoch,false)==7,"suppressed parent");
 require(pin_mode_entry(active,activity,epoch)==7&&active==2&&activity==42,"ordinary child activity");
 require(!entry_capture_concurrent(active,1,42,42,active,1),"same-thread suppressed parent false concurrent entry");
 require(!leave_capture_concurrent(2,1,42,43,1,1),"same-thread suppressed parent false concurrent leave");
 require(entry_capture_concurrent(3,1,42,42,3,1),"other-thread entry lost");
 require(leave_capture_concurrent(3,1,42,43,2,1),"other-thread leave lost");
 require(entry_capture_concurrent(2,1,42,43,2,1),"retained activity changed lost");
 require(!entry_capture_concurrent(2,2,42,42,2),"ordinary default entry changed");
 require(!leave_capture_concurrent(2,2,42,43,1),"ordinary default leave changed");
 // The child leaves the physical observer active: never fake closed_after.
 activity.fetch_add(1);const auto child_after=active.fetch_sub(1)-1;
 require(child_after==1,"child claimed physical quiet");active.fetch_sub(1);
 require(sampling_quiet_unchanged(active,43,43,2,2,7,7),"fresh quiet bracket");
 require(!sampling_quiet_unchanged(1,43,43,2,2,7,7),"active snapshot accepted");
 require(!sampling_quiet_unchanged(0,43,44,2,2,7,7),"changed activity accepted");
 require(!sampling_quiet_unchanged(0,43,43,2,3,7,7),"changed reserved accepted");
 require(!sampling_quiet_unchanged(0,43,43,2,2,7,8),"changed mode accepted");
 require(sampling_prefix_ready(2,0,2,false,true,true),"closed ticket lag starves ordinary snapshot");
 require(!sampling_prefix_ready(2,0,2,false,false,true),"stack empty laundered quiet proof");
 require(!sampling_prefix_ready(1,0,2,false,true,true),"unreplayed ticket accepted");
 require(!sampling_prefix_ready(2,0,2,false,true,false),"open replay stack accepted");
 require(!sampling_prefix_ready(2,3,2,false,true,true),"crossed cutoff accepted");
 require(!sampling_prefix_ready(2,0,2,true,true,true),"terminal raw closure relaxed");
 require(sampling_prefix_ready(2,2,2,true,true,true),"terminal exact closure changed");
 std::cout<<"PASS_SUPPORT_GATE owned active/activity, nested concurrency and independent ordinary cutoff; terminal strict\n";
 return 0;
}catch(const std::exception& e){std::cout<<"SEMANTIC_REJECTION "<<e.what()<<'\n';return 7;}}
