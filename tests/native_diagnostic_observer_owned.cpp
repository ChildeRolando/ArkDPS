#include "engine_capture_pipeline.h"
#include <cassert>
#include <iostream>
#include <limits>
using namespace arkdps::capture;
using J=nlohmann::json;
struct Memory { unsigned reads=0,foreign=0;std::uint64_t clock=3,body=9;bool unreadable=false,change=false; };
bool read_owned(void* p,std::uintptr_t address,void* out,std::size_t bytes) noexcept {
 auto& m=*static_cast<Memory*>(p);++m.reads;
 if(address==0x1000&&bytes==8){std::memcpy(out,&m.clock,8);return true;}
 if(address==0x2000&&bytes==8){if(m.change)++m.clock;if(m.unreadable)return false;std::memcpy(out,&m.body,8);return true;}
 ++m.foreign;return false;
}
J field(unsigned id,const char* role,const char* phase,const char* side,unsigned guard,std::uintptr_t address,bool required=false){
 return J{{"field_id",id},{"role",role},{"phase",phase},{"root","absolute"},{"absolute_address",std::to_string(address)},
 {"pointer_offsets",J::array()},{"offset",0},{"bytes",8},{"kind","bytes"},{"guard_id",guard},{"guard_side",side},{"required",required}};
}
J source(){
 J fields=J::array();
 for(const auto* phase:{"entry","leave"}){
  const unsigned start=fields.size();
  fields.push_back(field(start+1,"clock_open",phase,"before",1,0x1000));
  fields.push_back(field(start+2,"trace.body",phase,"member",1,0x2000));
  fields.push_back(field(start+3,"clock_close",phase,"after",1,0x1000));
 }
 return J{{"schema_version",1},{"complete",true},{"name","owned.diagnostic"},{"profile","diagnostic_observer"},
 {"address","1"},{"abi","win64-gp"},{"arg_count",2},{"arg_mask",3},{"globals",J::array()},
 {"fields",fields},{"max_bytes",1024},{"max_reads",32},{"required_projections",J::array()}};
}
int main(){
 assert(capture_capabilities(true).at("diagnostic_observer_version")==1);
 auto specification=source();auto observer=std::make_unique<CompiledPlan>(compile_plan(specification,1));
 assert(observer->diagnostic_observer&&!observer->ordinary_scope_edges&&!observer->parent_checkpoint_fields);
 assert(!observer->apply_modifier&&!observer->buff_damage&&!observer->terminal_destroy&&!observer->cold);
 unsigned rejected=0;
 const auto reject=[&](J bad){bool failed=false;try{auto unused=compile_plan(bad,1);(void)unused;}catch(const std::exception&){failed=true;}assert(failed);++rejected;};
 for(const char* option:{"cold_plan","entry_roots","force_full_binding","force_full_entry","force_cold_boundary","hp_filter","shield_copy_writeback","shield_resource_modes"}){
  auto bad=specification;bad[option]=J::object();reject(bad);
 }
 for(const char* owner:{"Entity.ApplyModifier","Buff.OnTakeDamage","BattleController.Destroy"}){auto bad=specification;bad["name"]=owner;reject(bad);}
 {auto bad=specification;bad["required_projections"]={"live_scope_guards"};reject(bad);}
 {auto bad=specification;bad["fields"][0]["required"]=true;reject(bad);}
 {auto bad=specification;bad["fields"][0]["phase"]="checkpoint";reject(bad);}
 {auto bad=specification;bad["fields"][0]["root"]="parent_ref";reject(bad);}
 {auto bad=specification;bad["fields"][0]["tier"]="publication";reject(bad);}
 auto configs=std::make_unique<CaptureConfigurations>();configs->intern(*observer);
 const auto graph_fields=J::array({field(1,"scope.open","checkpoint","before",1,0xdead,true),field(2,"scope.close","checkpoint","after",1,0xdead,true)});
 configs->publish({{"version",1},{"revision",1},{"mode_epoch",0},{"raw_collection","all"},{"available",true},{"body_insertion_index",1},{"fields",graph_fields}},false);
 configs->publish({{"version",1},{"revision",1},{"mode_epoch",0},{"raw_collection","all"},{"available",true},{"chunks",J::array({{{"fields",graph_fields}}})}},true);
 auto lane=std::make_unique<Lane>();lane->depth=2;lane->calls[0].id=66;lane->calls[0].apply_modifier=true;
 lane->calls[0].hp_nested_dirty=false;lane->calls[1].id=77;lane->parent_checkpoints[0]={66,9,0};
 Context context{};context.invocation_id=77;context.parent_invocation_id=66;context.args_valid=3;context.entry_valid=3;
 context.args[0]=context.entry_refs[0]=0x1234;context.args[1]=context.entry_refs[1]=0x5678;
 auto snapshot=std::make_unique<Snapshot>();Memory memory;
 lane->calls[1].planned_hp_omission=true; // Prior ordinary HP reused the slot.
 for(const auto phase:{Phase::entry,Phase::leave}){
  RecordHeader header{};header.ticket=88;header.invocation=77;header.parent=66;header.depth=2;header.active=2;
  header.publication_request=99;header.configuration_id=42;header.scope_revision=header.publication_revision=header.cold_revision=7;
  header.publication_captured=header.projection_candidate=true;header.parent_checkpoint_count=1;
  memory.reads=memory.foreign=0;
  capture_scope_point(*observer,phase,context,configs->pin(0),read_owned,&memory,*snapshot,header,lane.get(),true);
  assert(!lane->calls[1].planned_hp_omission);
  assert(snapshot->error==Error::ok&&snapshot->field_count==3&&memory.reads==3&&!memory.foreign);
  assert(!header.publication_request&&!header.configuration_id&&!header.scope_revision&&!header.publication_revision&&!header.cold_revision);
  assert(header.scope_unavailable&&!header.publication_captured&&!header.projection_candidate&&!header.parent_checkpoint_count);
  assert(header.ticket==88&&header.invocation==77&&header.parent==66&&header.depth==2&&header.active==2);
  assert(context.invocation_id==77&&context.parent_invocation_id==66&&context.args[1]==0x5678);
  assert(lane->parent_checkpoints[0].checkpoint==9&&!lane->calls[0].hp_nested_dirty);
 }
 memory.unreadable=true;RecordHeader header{};
 capture_scope_point(*observer,Phase::entry,context,configs->pin(0),read_owned,&memory,*snapshot,header,lane.get());
 assert(snapshot->error==Error::ok&&snapshot->fields[1].error==Error::field_unreadable);
 assert(!snapshot->fields[1].required&&!header.scope_revision);
 memory.unreadable=false;memory.change=true;
 capture_scope_point(*observer,Phase::entry,context,nullptr,read_owned,&memory,*snapshot,header,lane.get());
 assert(snapshot->error==Error::ok&&snapshot->fields[0].error==Error::changed_guard&&!snapshot->fields[0].required);
 memory.change=false;
 // A single optional field whose extent overflows the address space is
 // unavailable. Only its two clock witnesses reach the memory reader.
 auto bounded_source=specification;
 auto& body=bounded_source["fields"][1];body["root"]="arg";body["root_index"]=0;body.erase("absolute_address");
 auto bounded=std::make_unique<CompiledPlan>(compile_plan(bounded_source,1));configs->intern(*bounded);
 auto invalid_extent=context;invalid_extent.args[0]=(std::numeric_limits<std::uintptr_t>::max)()-3;
 memory.reads=0;
 capture_scope_point(*bounded,Phase::entry,invalid_extent,configs->pin(0),read_owned,&memory,*snapshot,header,lane.get());
 assert(snapshot->error==Error::ok&&snapshot->fields[1].error==Error::bounds&&!snapshot->fields[1].required);
 assert(snapshot->field_count==3&&memory.reads==2&&!memory.foreign&&!header.scope_revision);
 auto low_source=specification;low_source["max_reads"]=1;reject(low_source);
 auto low=std::make_unique<CompiledPlan>(compile_plan(specification,1));configs->intern(*low);
 // A whole-record budget failure is distinct from a local bounds error.
 // Inject it after compilation to exercise the producer's recovery path.
 low->plan->max_reads=1;memory.reads=0;header.ticket=1;
 auto& exhausted=lane->snapshot;
 capture_scope_point(*low,Phase::entry,context,configs->pin(0),read_owned,&memory,exhausted,header,lane.get());
 assert(exhausted.error==Error::budget_exhausted&&exhausted.field_count==3&&memory.reads==1&&!memory.foreign);
 assert(exhausted.fields[1].error==Error::budget_exhausted&&!exhausted.fields[1].required);
 std::atomic<unsigned> budget_fault{0},terminal_fault{0};
 assert(!CaptureLanes::publish_to_lane(*lane,header,budget_fault,nullptr,nullptr,nullptr,&terminal_fault));
 assert(budget_fault==static_cast<unsigned>(LaneFault::capture_budget)&&recoverable_queue_fault(budget_fault));
 assert(!terminal_fault&&!lane->queue.head_ticket());
 // Business scope errors retain their original required capture semantics.
 auto money_source=specification;money_source["profile"]="owned";
 auto money=std::make_unique<CompiledPlan>(compile_plan(money_source,1));configs->intern(*money);
 capture_scope_point(*money,Phase::entry,context,configs->pin(0),read_owned,&memory,*snapshot,header,lane.get());
 assert(snapshot->error!=Error::ok&&memory.foreign);
 std::atomic<std::uint64_t> claim{0};std::atomic<unsigned> attempts{0};
 assert(!claim_publication(*observer,99,1,claim,attempts)&&claim==0&&attempts==0);
 assert(claim_publication(*money,99,1,claim,attempts)&&claim==99&&attempts==1);
 assert(!claim_publication(*observer,100,1,claim,attempts)&&claim==99&&attempts==1);
 assert(!claim_publication(*money,99,1,claim,attempts)&&attempts==1);
 // A truly lost or malformed record remains global fail-closed. Diagnostic
 // optional field isolation is not permission to skip queue tickets.
 auto queue_lane=std::make_unique<Lane>(CaptureQueue::Config{2,1024},1);std::atomic<unsigned> failure{0};
 queue_lane->snapshot.byte_count=max_bytes+1;
 assert(!CaptureLanes::publish_to_lane(*queue_lane,{},failure)&&failure==static_cast<unsigned>(LaneFault::invalid_record));
 failure=0;queue_lane->snapshot.byte_count=0;RecordHeader queued{};queued.ticket=1;
 assert(CaptureLanes::publish_to_lane(*queue_lane,queued,failure));queued.ticket=2;
 assert(CaptureLanes::publish_to_lane(*queue_lane,queued,failure));queued.ticket=3;
 assert(!CaptureLanes::publish_to_lane(*queue_lane,queued,failure)&&failure==static_cast<unsigned>(LaneFault::queue_full));
 std::cout<<"PASS diagnostic observer: "<<rejected<<" forbidden contracts; optional field/clock/budget, graph isolation, native topology, publication nonclaim, global queue/structure loss\n";
}
