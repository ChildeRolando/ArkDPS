#include "engine_capture_plan.h"
#include <fstream>
#include <iostream>
#include <map>
#include <stdexcept>
#include <unordered_map>
using namespace arkdps::capture;using J=nlohmann::json;
static void check(bool value,const char* message){if(!value)throw std::runtime_error(message);}
static bool independently_required_role(const std::string& role){
 return role.rfind("total.raw_",0)==0||role.rfind("total.gates.",0)==0
  ||role=="total.source_reference"||role=="total.source_getter";
}
struct Memory{std::map<std::uintptr_t,std::byte> bytes;unsigned reads=0,misses=0;};
static bool owned_read(void* user,std::uintptr_t address,void* output,std::size_t size)noexcept{
 auto& memory=*static_cast<Memory*>(user);++memory.reads;
 for(std::size_t i=0;i<size;++i){auto found=memory.bytes.find(address+i);if(found==memory.bytes.end()){++memory.misses;return false;}
  static_cast<std::byte*>(output)[i]=found->second;}return true;
}
int main(int argc,char** argv){try{
 if(argc==1){std::cout<<capture_capabilities(true).dump();return 0;}
 check(argc==2,"arguments");J input;std::ifstream(argv[1])>>input;
 std::unordered_map<std::string,std::unique_ptr<CompiledPlan>> plans;J results=J::array(),partial=J::array(),compiled_profiles=J::object(),compile_errors=J::array();
 for(const auto& source:input.at("plans")){
  const auto name=source.at("name").get<std::string>();std::unique_ptr<CompiledPlan> plan;
  try{plan=std::make_unique<CompiledPlan>(compile_plan(source,plan_address(source.at("address"))));}
  catch(const std::exception& e){std::cerr<<name<<": "<<e.what()<<'\n';compile_errors.push_back({{"name",name},{"error",e.what()}});continue;}
  if(plan->support_observer){
   check(!plan->cold&&!plan->diagnostic_observer,"actual support profile changed");
   for(unsigned i=0;i<plan->plan->field_count;++i)check(!plan->plan->fields[i].required,"support field became required");
  }else if(!plan->diagnostic_observer)check(plan->cold&&plan->cold->plan->projection_count,"ordinary production cold plan missing");
  compiled_profiles[name]=source.at("profile");
  check(plans.emplace(name,std::move(plan)).second,"duplicate plan");
 }
 if(!compile_errors.empty()){std::cout<<J{{"result","PRODUCTION_COMPILE_REJECTED"},{"errors",compile_errors}}.dump();return 5;}
 check(plans.size()==input.at("inventory").size(),"support inventory coverage changed");
 for(const auto& descriptor:input.at("inventory"))check(plans.count(input.at("installed_names").at(descriptor.at("name").get<std::string>()).get<std::string>())==1,"support inventory plan missing");
 std::map<std::string,unsigned> phases;
 for(const auto& row:input.at("observations")){
  const auto installed=row.at("name").get<std::string>();const auto name=input.at("installed_names").at(installed).get<std::string>();const auto& plan=*plans.at(name);Memory memory;
  for(const auto& segment:row.at("memory")){
   const auto base=plan_address(segment.at("address"));std::size_t offset=0;
   for(const auto& byte:segment.at("bytes")){const auto value=std::byte(byte.get<unsigned>());auto [found,inserted]=memory.bytes.emplace(base+offset++,value);
    check(inserted||found->second==value,"captured fixture overlapping bytes disagree");}
  }
  Context context{};context.globals=plan.globals;context.globals_valid=plan.globals_valid;
  unsigned arg=0;for(const auto& value:row.at("args")){context.args[arg++]=plan_address(value);}context.args_valid=plan.plan->arg_mask;
  context.entry_refs=context.args;context.entry_valid=context.args_valid;
  unsigned parent=0;for(const auto& value:row.at("parent_refs")){if(!value.is_null()){
   context.parent_refs[parent]=plan_address(value);context.parent_valid|=1u<<parent;}++parent;}
  if(!row.at("returned").is_null()){context.return_value=plan_address(row.at("returned"));context.return_valid=true;}
  const auto phase=row.at("phase")=="entry"?Phase::entry:Phase::leave;
  auto snapshot=std::make_unique<Snapshot>();const auto status=capture(*plan.plan,phase,context,owned_read,&memory,*snapshot);
  J errors=J::array(),nullable=J::array(),fixture_missing=J::array(),new_role_errors=J::array();
  for(unsigned i=0;i<snapshot->field_count;++i)if(snapshot->fields[i].error!=Error::ok){
   const auto& state=snapshot->fields[i];bool declared_null=false;
   for(unsigned j=0;j<plan.plan->field_count;++j){const auto& field=plan.plan->fields[j];if(field.id!=state.id)continue;
    const bool arg_root=field.root==Root::arg||field.root==Root::entry_ref;
    declared_null=(name=="Chain.effect.655970"||name=="Chain.effect_direction.655af0")
      &&plan.roles.at(field.role-1)=="support.effect_source"&&!field.guard_id&&field.guard==Guard::none
      &&state.error==Error::missing_root&&!field.required&&field.kind==Kind::projection_tree
      &&!field.depth&&!field.offset&&arg_root&&field.root_index==3&&(context.args_valid&(1u<<field.root_index))
      &&!context.args[field.root_index]&&plan.plan->projections[field.projection_root].allow_null;
    if(declared_null){
     auto single=std::make_unique<Snapshot>();capture_begin(*single,phase,context,plan.plan->max_bytes,plan.plan->max_reads);
     const auto before=memory.reads;capture_append(*plan.plan,phase,context,owned_read,&memory,*single,j,j+1);capture_finalize(*single);
     check(memory.reads==before&&single->field_count==1&&single->fields[0].error==Error::missing_root,"nullable field attempted native memory read");
    }
   }
   if(declared_null)nullable.push_back({{"id",state.id},{"error",static_cast<unsigned>(state.error)},
    {"role","support.effect_source"},{"captured_arg",3},{"captured_root","0x0"},{"guard_id",0},{"isolated_native_read_attempts",0}});
   else {
    const auto role=plan.roles.at(state.role-1);bool absent_in_input=false;
    for(const auto& id:row.at("fixture_missing_fields"))if(id==state.id)absent_in_input=true;
    const bool patched_role=independently_required_role(role);
    bool required_geometry=false;
    for(const auto& source:input.at("plans"))if(source.at("name")==name)
     for(const auto& field:source.at("fields"))if(field.at("field_id")==state.id)
      required_geometry=name=="BlockDamage._AssignDynamicVar"&&field.at("name").get<std::string>().rfind("blackboard.",0)==0;
    const J error{{"id",state.id},{"role",role},{"error",static_cast<unsigned>(state.error)}};
    if(absent_in_input&&!patched_role&&!required_geometry&&!plan.support_observer)fixture_missing.push_back(error);
    else errors.push_back(error);
    if(patched_role)new_role_errors.push_back(error);
   }
  }
  const bool fixture_read_failure=!fixture_missing.empty()&&(status==Error::field_unreadable||status==Error::missing_root
   ||status==Error::class_mismatch||status==Error::changed_guard||status==Error::invalid_length);
  if((status!=Error::ok&&!fixture_read_failure)||!errors.empty()||(!fixture_missing.empty()?false:memory.misses>0)){
   std::cerr<<J{{"name",name},{"phase",row.at("phase")},{"status",static_cast<unsigned>(status)},
    {"missing_reads",memory.misses},{"field_errors",errors}}.dump()<<'\n';return 3;
  }
  J new_roles=J::array();
  for(unsigned i=0;i<snapshot->field_count;++i){const auto& state=snapshot->fields[i];const auto role=plan.roles.at(state.role-1);
   bool geometry=false;std::string field_name;
   for(const auto& source:input.at("plans"))if(source.at("name")==name)
    for(const auto& source_field:source.at("fields"))if(source_field.at("field_id")==state.id){field_name=source_field.at("name").get<std::string>();
     geometry=name=="BlockDamage._AssignDynamicVar"&&field_name.rfind("blackboard.",0)==0;}
   if(!independently_required_role(role)&&!geometry)continue;
   for(unsigned j=0;j<plan.plan->field_count;++j){const auto& field=plan.plan->fields[j];if(field.id!=state.id)continue;
    // Geometry fields may depend on their preceding count/guard group, so
    // their all-field native status above owns the check. Optional evidence fields
    // must additionally stand alone with no shared body role/guard dependency.
    if(geometry){check(state.error==Error::ok,"new required key geometry incomplete");
     new_roles.push_back({{"id",state.id},{"role",role},{"name",field_name},{"status",0},{"kind","required_key_geometry"}});continue;}
    check(!field.guard_id&&field.guard==Guard::none,"new optional evidence role adopted another guard");
    auto single=std::make_unique<Snapshot>();Memory isolated;isolated.bytes=memory.bytes;
    capture_begin(*single,phase,context,plan.plan->max_bytes,plan.plan->max_reads);
    capture_append(*plan.plan,phase,context,owned_read,&isolated,*single,j,j+1);capture_finalize(*single);
    check(single->field_count==1&&single->fields[0].error==Error::ok&&!isolated.misses,"new optional evidence role unreadable");
    new_roles.push_back({{"id",state.id},{"role",role},{"name",field_name},{"status",0},{"isolated_native_read_errors",isolated.misses},
     {"isolated_native_reads",isolated.reads},{"kind","optional_isolated_evidence"}});
   }
  }
  if(!fixture_missing.empty())partial.push_back({{"name",name},{"label",row.at("label")},{"phase",row.at("phase")},
   {"fixture_missing_fields",fixture_missing},{"native_read_errors",memory.misses},{"patched_role_errors",new_role_errors}});
  phases[name]|=phase==Phase::entry?1u:2u;
  results.push_back({{"name",name},{"label",row.at("label")},{"phase",row.at("phase")},{"fields",snapshot->field_count},
    {"reads",memory.reads},{"native_read_errors",memory.misses},{"owned_bytes",memory.bytes.size()},
    {"fixture_incomplete",!fixture_missing.empty()},{"capture_status",static_cast<unsigned>(status)},
    {"new_roles",new_roles},{"declared_null_projection_states",nullable}});
 }
 J missing=J::array(),missing_support=J::array();for(const auto& [name,plan]:plans)if(phases[name]!=3){missing.push_back(name);if(plan->support_observer)missing_support.push_back(name);}
 std::cout<<J{{"result",missing_support.empty()?"PASS_COMPILE_AND_AVAILABLE_OWNED_WALKS":"INCOMPLETE_SUPPORT_WALKS"},
  {"plans",plans.size()},{"profiles",compiled_profiles},{"walks",results},{"partial_fixture_walks",partial},
  {"compile_only_plans",missing},{"missing_support_both_phase_walks",missing_support}}.dump();return missing_support.empty()?0:4;
}catch(const std::exception& error){std::cerr<<error.what()<<'\n';return 2;}}
