#include "engine_capture_pipeline.h"
#include "owned_replay_view.h"
#include <cassert>
#include <iostream>
using namespace arkdps::capture;
using J=nlohmann::json;
struct Memory {
 std::uint64_t clock=7,body=11,scope=13;
 bool bad_body=false,bad_scope=false,change_clock=false;
 unsigned forbidden=0;
};
bool read_owned(void* user,std::uintptr_t address,void* out,std::size_t size) noexcept {
 auto& m=*static_cast<Memory*>(user);if(size!=8){++m.forbidden;return false;}
 if(address==0x1000){std::memcpy(out,&m.clock,8);return true;}
 if(address==0x2000||address==0x2008){
  if(m.bad_body&&address==0x2008)return false;
  if(m.change_clock&&address==0x2008)++m.clock;
  std::memcpy(out,&m.body,8);return true;
 }
 if(address==0x3000){if(m.bad_scope)return false;std::memcpy(out,&m.scope,8);return true;}
 ++m.forbidden;return false;
}
J field(unsigned id,const char* role,const char* phase,const char* side,unsigned guard,std::uintptr_t address,bool required=false){
 return J{{"field_id",id},{"role",role},{"phase",phase},{"root","absolute"},{"absolute_address",std::to_string(address)},
  {"pointer_offsets",J::array()},{"offset",0},{"bytes",8},{"kind","bytes"},{"guard_id",guard},{"guard_side",side},{"required",required}};
}
J source(){
 J fields=J::array();for(const auto* phase:{"entry","leave"}){
  const auto start=fields.size();
  fields.push_back(field(start+1,"clock_open",phase,"before",1,0x1000));
  fields.push_back(field(start+2,"body",phase,"member",1,0x2000));
  fields.push_back(field(start+3,"body",phase,"member",1,0x2008));
  fields.push_back(field(start+4,"clock_close",phase,"after",1,0x1000));
 }
 return J{{"schema_version",1},{"complete",true},{"name","owned.support"},{"profile","support_observer"},
  {"address","1"},{"abi","win64-gp"},{"arg_count",1},{"arg_mask",1},{"globals",J::array()},
  {"ancestor_hooks",J::array({"17"})},{"fields",fields},{"max_bytes",4096},{"max_reads",64},{"required_projections",J::array()}};
}
int main(){
 auto spec=source();auto plan=std::make_unique<CompiledPlan>(compile_plan(spec,1));
 assert(plan->support_observer&&!plan->diagnostic_observer&&!plan->ordinary_scope_edges&&!plan->cold);
 assert(capture_capabilities(true).at("support_observer_version")==1);
 unsigned negatives=0;
 const auto reject=[&](J bad){bool failed=false;try{auto ignored=compile_plan(bad,1);(void)ignored;}catch(const std::exception&){failed=true;}assert(failed);++negatives;};
 {auto bad=spec;bad.erase("ancestor_hooks");reject(bad);}
 for(const auto& ancestors:{J::array(),J::array({"0"}),J::array({"17","17"}),J::array({1,2,3,4,5,6,7,8,9})}){
  auto bad=spec;bad["ancestor_hooks"]=ancestors;reject(bad);
 }
 for(const auto* key:{"cold_plan","entry_roots","force_full_binding","force_cold_boundary","hp_filter"}){
  auto bad=spec;bad[key]=J::object();reject(bad);
 }
 {auto bad=spec;bad["fields"][0]["required"]=true;reject(bad);}
 {auto bad=spec;bad["fields"][0]["phase"]="checkpoint";reject(bad);}
 {auto bad=spec;bad["required_projections"]={"live_scope_guards"};reject(bad);}
 {auto bad=spec;bad["fields"][0]["guard_id"]=0;bad["fields"][0]["guard_side"]="none";reject(bad);}
 {auto bad=spec;bad["fields"][3]["absolute_address"]="8192";reject(bad);}
 {auto bad=spec;bad["profile"]="owned";reject(bad);}
 const std::uintptr_t hooks[]{99,17};
 assert(!observer_ancestor_matches(*plan,0,[&](unsigned i){return hooks[i];}));
 assert(!observer_ancestor_matches(*plan,1,[&](unsigned i){return hooks[i];}));
 assert(observer_ancestor_matches(*plan,2,[&](unsigned i){return hooks[i];}));
 auto configurations=std::make_unique<CaptureConfigurations>();configurations->intern(*plan);
 const auto scopes=J::array({field(1,"scope.open","checkpoint","before",1,0x3000,true),field(2,"scope.close","checkpoint","after",1,0x3000,true)});
 configurations->publish({{"version",1},{"revision",1},{"mode_epoch",0},{"raw_collection","all"},{"available",true},{"body_insertion_index",1},{"fields",scopes}},false);
 const auto forbidden=J::array({field(1,"publication.bad","checkpoint","none",0,0xdead,true)});
 configurations->publish({{"version",1},{"revision",1},{"mode_epoch",0},{"raw_collection","all"},{"available",true},{"chunks",J::array({{{"fields",forbidden}}})}},true);
 auto snap=std::make_unique<Snapshot>();auto view=std::make_unique<OwnedReplayView>();Memory memory;Context context{};
 context.invocation_id=77;context.parent_invocation_id=66;
 const auto body_role=std::find(configurations->roles.begin(),configurations->roles.end(),"body")-configurations->roles.begin()+1;
 const auto inspect=[&](){assert(view->initialize(snap->segments.data(),snap->segment_count,snap->fields.data(),snap->field_count,snap->bytes.data(),snap->byte_count,
  static_cast<std::uint16_t>(configurations->roles.size()),snap->error)==Error::ok);return view->group_info(body_role,0);};
 for(const auto phase:{Phase::entry,Phase::leave}){
  RecordHeader header{};header.invocation=77;header.parent=66;header.publication_request=99;
  capture_scope_point(*plan,phase,context,configurations->pin(0),read_owned,&memory,*snap,header,nullptr,true);
  assert(snap->error==Error::ok&&snap->field_count==6&&header.scope_revision==1&&!header.scope_unavailable&&header.configuration_id);
  assert(!header.publication_request&&!header.publication_captured&&!header.cold_revision&&!header.parent_checkpoint_count&&!memory.forbidden);
  assert(header.invocation==77&&header.parent==66);
  const auto group=inspect();assert(group.field_count==2&&group.single_field_error==Error::ok);
  assert(view->point_info(body_role,0).single_field_error==Error::missing_plan_field);
  const auto absent=view->group_info(65535,0);assert(absent.error==Error::ok&&!absent.field_count);
 }
 RecordHeader header{};memory.bad_body=true;
 capture_scope_point(*plan,Phase::entry,context,configurations->pin(0),read_owned,&memory,*snap,header);
 assert(snap->error==Error::ok&&header.scope_unavailable&&!header.scope_revision&&inspect().single_field_error==Error::changed_guard);
 assert(snap->fields[3].id==3&&snap->fields[3].error==Error::field_unreadable&&!snap->fields[3].required);
 memory.bad_body=false;memory.bad_scope=true;
 capture_scope_point(*plan,Phase::entry,context,configurations->pin(0),read_owned,&memory,*snap,header);
 assert(snap->error==Error::ok&&header.scope_unavailable&&!header.scope_revision&&!header.configuration_id&&inspect().single_field_error==Error::ok);
 memory.bad_scope=false;memory.change_clock=true;
 capture_scope_point(*plan,Phase::entry,context,configurations->pin(0),read_owned,&memory,*snap,header);
 assert(snap->error==Error::ok&&header.scope_unavailable&&!header.scope_revision&&!header.configuration_id&&inspect().single_field_error==Error::changed_guard);
 memory.change_clock=false;
 capture_scope_point(*plan,Phase::entry,context,nullptr,read_owned,&memory,*snap,header);
 assert(snap->error==Error::ok&&header.scope_unavailable&&!header.scope_revision);
 std::atomic<std::uint64_t> claim{0};std::atomic<unsigned> attempts{0};
 assert(!claim_publication(*plan,99,1,claim,attempts)&&claim==0&&attempts==0);
 std::cout<<"PASS support observer: "<<negatives<<" forbidden contracts; own optional scope, body groups, clock, topology, ancestor and publication isolation\n";
}
