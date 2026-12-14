// Policy mechanics only: semantic getter/effect authority belongs to JS.
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wreturn-type"
#define main original_support_observer_main
#include "native_support_observer_owned.cpp"
#undef main
#pragma GCC diagnostic pop

struct LocalReads { Memory memory; unsigned shared=0,reads=0; };
static bool local_read(void* user,std::uintptr_t at,void* out,std::size_t bytes) noexcept {
 auto& r=*static_cast<LocalReads*>(user);++r.reads;if(at==0x3000)++r.shared;
 return read_owned(&r.memory,at,out,bytes);
}
int main(){
 static_assert(sizeof(RecordHeader)==312,"local policy must use existing ABI padding");
 auto spec=source();spec["scope_policy"]="receiver_only";
 auto local=std::make_unique<CompiledPlan>(compile_plan(spec,1));
 assert(local->support_observer&&local->support_local_scope);
 const auto cap=capture_capabilities(true).at("support_local_scope_version");assert(cap.is_number_integer()&&cap==1);
 unsigned negatives=0;
 const auto reject=[&](J bad){bool failed=false;try{auto ignored=compile_plan(bad,1);(void)ignored;}catch(const std::exception&){failed=true;}assert(failed);++negatives;};
 for(const auto& value:{J(nullptr),J(true),J(1),J("receiver"),J(""),J::object()}){auto bad=spec;bad["scope_policy"]=value;reject(bad);}
 for(const auto* profile:{"owned","diagnostic_observer","hp"}){auto bad=spec;bad["profile"]=profile;reject(bad);}
 for(const auto* key:{"cold_plan","entry_roots","force_full_binding","force_cold_boundary","hp_filter","shield_copy_writeback","shield_resource_modes"}){
  auto bad=spec;bad[key]=J::object();reject(bad);
 }
 {auto bad=spec;bad["fields"][1]["required"]=true;reject(bad);}
 {auto bad=spec;bad["fields"][1]["phase"]="checkpoint";reject(bad);}
 for(const auto* role:{"scope.borrowed","publication.borrowed","cold.borrowed"}){auto bad=spec;bad["fields"][1]["role"]=role;reject(bad);}
 for(const auto* root:{"parent_ref","checkpoint_ref"}){auto bad=spec;bad["fields"][1]["root"]=root;bad["fields"][1]["root_index"]=0;reject(bad);}
 {auto bad=spec;bad["required_projections"]={"live_scope_guards"};reject(bad);}
 auto fullspec=source();auto full=std::make_unique<CompiledPlan>(compile_plan(fullspec,1));assert(!full->support_local_scope);
 fullspec["scope_policy"]="full";assert(!compile_plan(fullspec,1).support_local_scope);
 auto configurations=std::make_unique<CaptureConfigurations>();configurations->intern(*local);configurations->intern(*full);
 const auto scopes=J::array({field(1,"scope.open","checkpoint","before",1,0x3000,true),field(2,"scope.close","checkpoint","after",1,0x3000,true)});
 configurations->publish({{"version",1},{"revision",1},{"mode_epoch",0},{"raw_collection","all"},{"available",true},{"body_insertion_index",1},{"fields",scopes}},false);
 const auto forbidden=J::array({field(1,"publication.bad","checkpoint","none",0,0xdead,true)});
 configurations->publish({{"version",1},{"revision",1},{"mode_epoch",0},{"raw_collection","all"},{"available",true},{"chunks",J::array({{{"fields",forbidden}}})}},true);
 auto snap=std::make_unique<Snapshot>();auto view=std::make_unique<OwnedReplayView>();LocalReads reads;Context context{};
 context.invocation_id=77;context.parent_invocation_id=66;
 const auto body_role=std::find(configurations->roles.begin(),configurations->roles.end(),"body")-configurations->roles.begin()+1;
 const auto group=[&](){assert(view->initialize(snap->segments.data(),snap->segment_count,snap->fields.data(),snap->field_count,snap->bytes.data(),snap->byte_count,
  static_cast<std::uint16_t>(configurations->roles.size()),snap->error)==Error::ok);return view->group_info(body_role,0);};
 for(const auto phase:{Phase::entry,Phase::leave})for(bool warm:{false,true}){
  RecordHeader h{};h.invocation=77;h.parent=66;h.depth=2;h.active=2;h.capture_concurrent=true;h.mode_epoch=9;h.scope_mode_epoch=10;h.publication_request=99;
  const auto before=reads.reads;capture_scope_point(*local,phase,context,warm?configurations->pin(0):nullptr,local_read,&reads,*snap,h,nullptr,true);
  assert(h.support_local_scope&&h.scope_unavailable&&!h.configuration_id&&!h.scope_revision&&!h.publication_revision&&!h.cold_revision);
  assert(!h.publication_request&&!h.publication_captured&&!h.projection_candidate&&!h.zero_finish_cold&&!h.planned_hp_omission&&!h.parent_checkpoint_count);
  assert(h.invocation==77&&h.parent==66&&h.depth==2&&h.active==2&&h.capture_concurrent&&h.mode_epoch==9&&h.scope_mode_epoch==10);
  assert(snap->error==Error::ok&&snap->field_count==4&&reads.reads-before==4&&!reads.shared&&!reads.memory.forbidden);
  assert(group().field_count==2&&group().single_field_error==Error::ok);
 }
 RecordHeader h{};reads.memory.bad_body=true;
 capture_scope_point(*local,Phase::entry,context,configurations->pin(0),local_read,&reads,*snap,h);
 assert(h.support_local_scope&&h.scope_unavailable&&snap->error==Error::ok&&group().single_field_error==Error::changed_guard);
 assert(snap->fields[2].id==3&&snap->fields[2].error==Error::field_unreadable&&!snap->fields[2].required);
 reads.memory.bad_body=false;reads.memory.change_clock=true;
 capture_scope_point(*local,Phase::entry,context,configurations->pin(0),local_read,&reads,*snap,h);
 assert(snap->error==Error::ok&&group().single_field_error==Error::changed_guard&&!reads.shared);
 reads.memory.change_clock=false;
 capture_scope_point(*full,Phase::entry,context,configurations->pin(0),local_read,&reads,*snap,h);
 assert(!h.support_local_scope&&!h.scope_unavailable&&h.scope_revision==1&&h.configuration_id&&reads.shared==2&&snap->field_count==6);
 std::atomic<std::uint64_t> claim{0};std::atomic<unsigned> attempts{0};assert(!claim_publication(*local,99,1,claim,attempts)&&!claim&&!attempts);
 std::cout<<"PASS support local scope: "<<negatives<<" rejected contracts; exact own fields/clock, no shared reads or claims, unchanged topology/concurrency/epochs and legacy full scope\n";
}
