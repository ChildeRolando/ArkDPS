// Runs only on the worker, never in a callback. A failed scene cannot leave
// state behind for the next one. The VM has no host file, RPC or memory API.
#include "../../native_pc/native_event_runtime/engine_vm_allocator.h"
#include "../../native_pc/native_event_runtime/engine_gc_policy.h"
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
struct Value {
    JSContext* context;
    JSValue value;
    Value(JSContext* c, JSValue v): context(c),value(v) {
        if (JS_IsException(v)) {
            auto exception=JS_GetException(c);
            auto stack=JS_GetPropertyStr(c,exception,"stack");
            const auto* message=JS_ToCString(c,exception);
            const auto* trace=JS_ToCString(c,stack);
            std::string detail=message?message:"JS exception";
            if (trace) detail+="\n"+std::string(trace);
            JS_FreeCString(c,message);
            JS_FreeCString(c,trace);
            JS_FreeValue(c,stack);
            JS_FreeValue(c,exception);
            throw std::runtime_error(detail);
        }
    }
    Value(const Value&)=delete;
    Value& operator=(const Value&)=delete;
    ~Value() { JS_FreeValue(context,value); }
};

// The embedded in-memory test fixture uses one persistent global lexical
// environment, equivalent to running its fixed scripts in a Node vm context.
JSValue evaluate(JSContext* ctx, JSValueConst, int argc, JSValueConst* argv) {
    if (argc!=1 || !JS_IsString(argv[0])) return JS_ThrowTypeError(ctx,"fixture script required");
    std::size_t size=0;
    const auto* code=JS_ToCStringLen(ctx,&size,argv[0]);
    if (!code) return JS_EXCEPTION;
    auto v=JS_Eval(ctx,code,size,"fixture.js",JS_EVAL_TYPE_GLOBAL);
    JS_FreeCString(ctx,code);
    return v;
}

std::string replay(std::string_view library,const std::string& records) {
    std::unique_ptr<JSRuntime,decltype(&JS_FreeRuntime)> vm(arkdps::vm::new_runtime(),JS_FreeRuntime);
    if (!vm) throw std::bad_alloc();
    JS_SetMemoryLimit(vm.get(),arkdps::gc::memory_limit);
    JS_SetMaxStackSize(vm.get(),256*1024);
    std::unique_ptr<JSContext,decltype(&JS_FreeContext)> context(JS_NewContext(vm.get()),JS_FreeContext);
    auto* c=context.get();
    if (!c) throw std::bad_alloc();
    Value global(c,JS_GetGlobalObject(c));
    if (JS_SetPropertyStr(c,global.value,"__ownedEval",JS_NewCFunction(c,evaluate,"__ownedEval",1))<0)
        throw std::runtime_error("fixture init failed");
    Value setup(c,JS_Eval(c,library.data(),library.size(),"owned.js",JS_EVAL_TYPE_GLOBAL));
    Value entry(c,JS_GetPropertyStr(c,global.value,"replayOwnedHp"));
    Value rows(c,JS_ParseJSON(c,records.c_str(),records.size(),"records.json"));
    Value result(c,JS_Call(c,entry.value,JS_UNDEFINED,1,&rows.value));
    if (!JS_IsObject(result.value)) throw std::runtime_error("missing worker receipt");
    Value json(c,JS_JSONStringify(c,result.value,JS_UNDEFINED,JS_UNDEFINED));
    std::size_t size=0;
    const auto* output=JS_ToCStringLen(c,&size,json.value);
    if (!output) throw std::runtime_error("serialization failed");
    std::string text(output,size);
    JS_FreeCString(c,output);
    return text;
}
} // namespace

#ifdef OWNED_HOST_TEST
#include <fstream>
#include <iostream>
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    try {
        std::ifstream file(argv[1],std::ios::binary);
        std::string code(std::istreambuf_iterator<char>(file),{}),rows(std::istreambuf_iterator<char>(std::cin),{});
        std::cout<<replay(code,rows);
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<e.what();
        return 1;
    }
}
#else
#include "owned_bundle.h"
std::string owned_worker_replay(const std::string& rows) {
    return replay(std::string_view(owned_bundle,sizeof(owned_bundle)-1),rows);
}
#endif
