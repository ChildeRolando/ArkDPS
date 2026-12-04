// Real capture()/OwnedReplayView/QuickJS primitives over self-owned memory.
// The JS file contains the extracted unmodified production reentry helper.
#include "owned_replay_js.h"
#include <cassert>
#include <chrono>
#include <fstream>
#include <iostream>
#include <iterator>
using namespace arkdps::capture;
static Snapshot snapshot;
struct Memory {
 static constexpr std::uintptr_t base=0x10000;
 std::array<std::byte,0x4000> bytes{};
 template<class T>void set(std::size_t at,T value){std::memcpy(bytes.data()+at,&value,sizeof value);}
 void initialize(){
  set<std::uintptr_t>(0xb8,base+0x1000);bytes[0x1020]=std::byte{1};set<std::uintptr_t>(0x1028,base+0x2000);
  set<std::uintptr_t>(0x680,base+0x3000);
  for(const auto offset:{0x2000u,0x3000u}){set<std::uintptr_t>(offset,0x777);set<std::uint32_t>(offset+0x18,112);
   for(unsigned i=0;i<112;++i)bytes[offset+0x20+i]=std::byte(i%5);}
 }
 static bool read(void*opaque,std::uintptr_t address,void*out,std::size_t size)noexcept{
  auto&m=*static_cast<Memory*>(opaque);
  if(address<base||address-base>m.bytes.size()||size>m.bytes.size()-(address-base))return false;
  std::memcpy(out,m.bytes.data()+address-base,size);return true;
 }
};
static JSValue clock_ms(JSContext*c,JSValueConst,int,JSValueConst*){
 return JS_NewFloat64(c,std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now().time_since_epoch()).count());
}
static JSValue print(JSContext*c,JSValueConst,int count,JSValueConst*values){
 for(int i=0;i<count;++i){const char*text=JS_ToCString(c,values[i]);if(!text)return JS_EXCEPTION;std::cout<<text;JS_FreeCString(c,text);}return JS_UNDEFINED;
}
int main(int argc,char**argv){
 assert(argc==2);Memory memory;memory.initialize();auto plan=std::make_unique<HookCapturePlan>();
 plan->arg_count=1;plan->arg_mask=1;plan->max_bytes=4096;plan->max_reads=2048;plan->field_count=5;plan->projection_count=2;
 const std::array<std::uintptr_t,3> addresses{{Memory::base+0xb8,Memory::base+0x1020,Memory::base+0x680}};
 const std::array<unsigned,3> sizes{{8,16,8}};
 for(unsigned i=0;i<5;++i){auto&field=plan->fields[i];field.id=i+1;field.role=1;field.root=Root::absolute;field.required=true;
  if(i<3){field.absolute_address=addresses[i];field.bytes=sizes[i];}
  else{field.absolute_address=Memory::base+(i==3?0x2000:0x3000);field.kind=Kind::projection_tree;field.projection_root=i-3;
   auto&node=plan->projections[i-3];node.kind=ProjectionKind::array;node.gate=TypeGate::exact;node.expected_class=0x777;
   node.count_offset=0x18;node.inline_items=true;node.data_offset=0x20;node.element_bytes=1;node.max_count=128;}
 }
 assert(validate_plan(*plan)==Error::ok);Context input;input.args[0]=Memory::base+0x400;input.args_valid=1;
 assert(capture(*plan,Phase::entry,input,Memory::read,&memory,snapshot)==Error::ok);
 const std::vector<std::byte> original(snapshot.bytes.begin(),snapshot.bytes.begin()+snapshot.byte_count);
 // Both reader strategies must observe exactly the captured owner bytes.
 memory.bytes.fill(std::byte{255});
 auto*runtime=JS_NewRuntime();auto*c=JS_NewContext(runtime);assert(c);arkdps::owned_js::install(c,nullptr);
 const std::vector<std::string> roles{"body"};
 assert(arkdps::owned_js::begin(snapshot.segments.data(),snapshot.segment_count,snapshot.fields.data(),snapshot.field_count,
  snapshot.bytes.data(),snapshot.byte_count,roles,7,snapshot.error)==Error::ok);
 const auto&view=arkdps::owned_js::binding().view;
 const auto bulk=view.read(1,0,4,Memory::base+0x2020,112);
 assert(bulk.error==(snapshot.segment_count==9?Error::ok:Error::missing_plan_field));
 assert(view.read(1,1,4,Memory::base+0x2020,1).error==Error::missing_plan_field);
 assert(view.read(2,0,4,Memory::base+0x2020,1).error==Error::missing_plan_field);
 auto global=JS_GetGlobalObject(c);JS_SetPropertyStr(c,global,"__clockMs",JS_NewCFunction(c,clock_ms,"__clockMs",0));
 JS_SetPropertyStr(c,global,"print",JS_NewCFunction(c,print,"print",1));
 JS_SetPropertyStr(c,global,"capturedSegments",JS_NewUint32(c,snapshot.segment_count));JS_FreeValue(c,global);
 std::ifstream stream(argv[1]);const std::string source((std::istreambuf_iterator<char>(stream)),{});
 auto value=JS_Eval(c,source.c_str(),source.size(),"production-reentry.js",JS_EVAL_TYPE_GLOBAL);
 if(JS_IsException(value)){auto error=JS_GetException(c);const char*text=JS_ToCString(c,error);std::cerr<<(text?text:"JS exception")<<'\n';
  JS_FreeCString(c,text);JS_FreeValue(c,error);return 2;}
 assert(arkdps::owned_js::binding().active&&arkdps::owned_js::binding().error==Error::ok);
 assert(std::memcmp(original.data(),snapshot.bytes.data(),original.size())==0);
 JS_FreeValue(c,value);arkdps::owned_js::end();JS_FreeContext(c);JS_FreeRuntime(runtime);
}
