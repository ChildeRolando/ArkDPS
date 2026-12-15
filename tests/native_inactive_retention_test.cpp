#include "quickjs.h"
#include <algorithm>
#include <chrono>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {
std::chrono::steady_clock::time_point deadline;
int interrupt(JSRuntime*,void*) { return std::chrono::steady_clock::now()>deadline; }
JSValue yes(JSContext*,JSValueConst,int,JSValueConst*) { return JS_TRUE; }
JSValue pid(JSContext* c,JSValueConst,int,JSValueConst*) { return JS_NewInt32(c,1); }
std::string read(const char* name) {
 std::ifstream input(name,std::ios::binary);if(!input)throw std::runtime_error("fixture input missing");
 std::ostringstream text;text<<input.rdbuf();return text.str();
}
void checked(JSContext* c,JSValue value) {
 if(JS_IsException(value)) {
  const auto error=JS_GetException(c);const char* text=JS_ToCString(c,error);
  const std::string message=text?text:"unprintable fixture error";
  if(text)JS_FreeCString(c,text);
  JS_FreeValue(c,error);throw std::runtime_error(message);
 }
 JS_FreeValue(c,value);
}
void eval(JSContext* c,const std::string& source,const char* name) {
 checked(c,JS_Eval(c,source.data(),source.size(),name,JS_EVAL_TYPE_GLOBAL));
}
void memory(const JSMemoryUsage& m) {
 std::cout<<"{\"malloc_size\":"<<m.malloc_size<<",\"memory_used_size\":"<<m.memory_used_size
  <<",\"malloc_count\":"<<m.malloc_count<<",\"object_count\":"<<m.obj_count
  <<",\"shape_count\":"<<m.shape_count<<",\"array_count\":"<<m.array_count
  <<",\"atom_count\":"<<m.atom_count<<",\"string_count\":"<<m.str_count<<"}";
}
}
int main(int argc,char** argv) {
 if(argc!=7)return 2;
 JSRuntime* runtime=nullptr;JSContext* c=nullptr;
 try {
  deadline=std::chrono::steady_clock::now()+std::chrono::seconds(55);
  runtime=JS_NewRuntime();if(!runtime)throw std::runtime_error("runtime allocation");
  JS_SetMemoryLimit(runtime,64ull*1024*1024);JS_SetMaxStackSize(runtime,256*1024);
  JS_SetInterruptHandler(runtime,interrupt,nullptr);c=JS_NewContext(runtime);
  if(!c||JS_ArkDpsPrepareResourceErrors(c)<0)throw std::runtime_error("context allocation");
  auto global=JS_GetGlobalObject(c);
  for(const char* name:{"__nativeReplayHealthy","__nativeSamplingCheckpoint","__nativeQueueRetentionExhausted"})
   JS_SetPropertyStr(c,global,name,JS_NewCFunction(c,yes,name,0));
  JS_SetPropertyStr(c,global,"__pid",JS_NewCFunction(c,pid,"__pid",0));JS_FreeValue(c,global);
  eval(c,read(argv[2]),"production-bridge.js");
  eval(c,read(argv[3]),"production-inactive-helpers.js");
  eval(c,read(argv[4]),"event_probe_store.js");
  eval(c,read(argv[5]),"publication.js");
  eval(c,read(argv[6]),"inactive-retention-fixture.js");
  eval(c,"__fixtureStart("+std::string("\"")+argv[1]+"\");","fixture-start.js");
  for(unsigned warm=0;warm<3;++warm)eval(c,"__fixtureRound();","warmup.js");
  JS_RunGC(runtime);JSMemoryUsage baseline{};JS_ComputeMemoryUsage(runtime,&baseline);
  const bool active=std::string(argv[1])=="active-owned";
  JSMemoryUsage last=baseline,maximum=baseline;
  auto peak_bytes=baseline.malloc_size,peak_objects=baseline.obj_count;
  for(unsigned round=1;round<=100;++round) {
   // Only this isolated workload suppresses automatic cycle collection.
   // Weak registrations and recursive closures must retire before the sweep.
   if(active)JS_SetGCThreshold(runtime,static_cast<size_t>(-1));
   eval(c,"__fixtureRound();","round.js");
   if(active) {
    JSMemoryUsage before{};JS_ComputeMemoryUsage(runtime,&before);
    peak_bytes=std::max(peak_bytes,before.malloc_size);
    peak_objects=std::max(peak_objects,before.obj_count);
    if(peak_bytes>baseline.malloc_size+65536||peak_objects>baseline.obj_count+128)
     throw std::runtime_error("retained objects grew before explicit GC");
   }
   JS_RunGC(runtime);JS_ComputeMemoryUsage(runtime,&last);
   if(last.malloc_size>maximum.malloc_size)maximum=last;
   // A few new decimal token characters and lazy engine intrinsics fit in
   // this allowance. A retained record per call exceeds it in the first round.
   if(last.malloc_size>baseline.malloc_size+65536||last.obj_count>baseline.obj_count+128)
    throw std::runtime_error("retained objects grew after explicit GC");
  }
  std::cout<<"{\"case\":\""<<argv[1]<<"\",\"pass\":true,\"rounds\":100,\"records_per_round\":1000,\"baseline\":";
  memory(baseline);
  if(active)std::cout<<",\"peak_before_gc\":{\"malloc_size\":"<<peak_bytes<<",\"object_count\":"<<peak_objects<<"}";
  std::cout<<",\"last_after_gc\":";memory(last);std::cout<<",\"max_after_gc\":";memory(maximum);
  std::cout<<"}\n";JS_FreeContext(c);JS_FreeRuntime(runtime);return 0;
 } catch(const std::exception& error) {
  std::cerr<<error.what()<<'\n';if(c)JS_FreeContext(c);if(runtime)JS_FreeRuntime(runtime);return 1;
 }
}
