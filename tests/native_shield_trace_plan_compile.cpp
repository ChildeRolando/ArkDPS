#include "engine_capture_plan.h"
#include <fstream>
#include <iostream>
#include <stdexcept>
using namespace arkdps::capture;
using J=nlohmann::json;
void check(bool value){if(!value)throw std::runtime_error("trace production plan check failed");}
int main(int argc,char** argv){
 if(argc==1){std::cout<<capture_capabilities(true).dump();return 0;}
 check(argc==2);J input;std::ifstream(argv[1])>>input;
 const auto& source=input.at("contract");const auto address=plan_address(input.at("address"));
 check(source.at("profile")=="formula"&&!source.at("required_projections").empty());
 auto plan=compile_plan(source,address);
 check(plan.cold&&plan.cold->plan->projection_count>0&&!plan.diagnostic_observer);
 auto results=J::array();
 for(const auto* phase:{"entry","leave"}){
  unsigned entries=0;
  for(const auto& field:source.at("fields"))
   if(field.at("phase")==phase&&field.at("name")=="trace.bb.entries"){
    check(!field.at("required").get<bool>()&&field.at("kind")=="utf16_array");++entries;
   }
  check(entries==1);
  for(const auto* fault:{"remove_close","remove_entries_guard","remove_count_guard"}){
   auto bad=source;auto& fields=bad["fields"];
   if(std::string(fault)=="remove_close"){
    const auto previous=fields.size();
    fields.erase(std::remove_if(fields.begin(),fields.end(),[&](const auto& f){
     return f.at("phase")==phase&&f.at("name")=="trace.bb.close";
    }),fields.end());check(fields.size()+1==previous);
   }else{
    unsigned changed=0;const auto name=std::string(fault)=="remove_entries_guard"?"trace.bb.entries":"trace.bb.count";
    for(auto& field:fields)if(field.at("phase")==phase&&field.at("name")==name){
     field["guard_id"]=0;field["guard_side"]="none";++changed;
    }
    check(changed==1);
   }
   bool rejected=false;std::string error;
   try{auto invalid=compile_plan(bad,address);(void)invalid;}
   catch(const std::runtime_error& e){error=e.what();rejected=error=="invalid native capture plan";}
   check(rejected);
   results.push_back({{"phase",phase},{"fault",fault},{"rejected_by_real_compiler",true},{"error",error}});
  }
 }
 std::cout<<J{{"result","PASS"},{"profile",source.at("profile")},{"cold_compiled",true},
  {"plan",input.at("name")},{"strict_guard_negatives",results}}.dump();
}
