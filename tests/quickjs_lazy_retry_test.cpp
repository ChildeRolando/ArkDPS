// Actual QuickJS lazy-property allocation failures over self-owned tables.
// Never starts the engine, a hook, another process, or a game.
#include "quickjs.h"
#include <cassert>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

static JSValue owned_call(JSContext* context,JSValueConst,int,JSValueConst*) {
    return JS_NewInt32(context,73);
}
static const char owned_text[]=
    "Owned lazy text must survive an allocation failure without losing its descriptor."
    " This value is deliberately larger than an inline or cached empty string.";
static const JSCFunctionListEntry children[]{
    JS_PROP_INT32_DEF("ownedNumber",73,JS_PROP_CONFIGURABLE),
    JS_CFUNC_DEF("ownedChildFunction",0,owned_call),
    JS_PROP_STRING_DEF("ownedChildText",owned_text,JS_PROP_CONFIGURABLE),
};
static const JSCFunctionListEntry entries[]{
    JS_CFUNC_DEF("ownedFunction",0,owned_call),
    JS_PROP_STRING_DEF("ownedText",owned_text,JS_PROP_CONFIGURABLE),
    JS_OBJECT_DEF("ownedObject",children,sizeof children/sizeof *children,JS_PROP_CONFIGURABLE),
};
static void require(bool condition,const char* message) {
    if(!condition)throw std::runtime_error(message);
}
static void check_string(JSContext* context,JSValueConst value,const char* expected) {
    require(JS_IsString(value),"lazy string is missing or half initialized");
    const char* text=JS_ToCString(context,value);
    require(text&&std::strcmp(text,expected)==0,"lazy string changed after allocation failure");
    JS_FreeCString(context,text);
}
static void check_function(JSContext* context,JSValueConst value,const char* expected_name) {
    require(JS_IsFunction(context,value),"lazy C function is missing or half initialized");
    auto result=JS_Call(context,value,JS_UNDEFINED,0,nullptr);
    std::int32_t number=0;
    require(!JS_IsException(result)&&JS_ToInt32(context,&number,result)==0&&number==73,"retried C function cannot run");
    JS_FreeValue(context,result);
    const auto name_atom=JS_NewAtom(context,"name"),length_atom=JS_NewAtom(context,"length");
    JSPropertyDescriptor name{},length{};
    require(JS_GetOwnProperty(context,&name,value,name_atom)==1&&!(name.flags&JS_PROP_GETSET),"retried C function lost its own name");
    require(JS_GetOwnProperty(context,&length,value,length_atom)==1&&!(length.flags&JS_PROP_GETSET),"retried C function lost its own length");
    check_string(context,name.value,expected_name);
    require(JS_IsNumber(length.value)&&JS_ToInt32(context,&number,length.value)==0&&number==0,"retried C function changed its own length");
    for(const auto item:{name.value,name.getter,name.setter,length.value,length.getter,length.setter})JS_FreeValue(context,item);
    JS_FreeAtom(context,name_atom);JS_FreeAtom(context,length_atom);
}
static void check_value(JSContext* context,JSValueConst value,unsigned kind) {
    if(kind==0){check_function(context,value,"ownedFunction");return;}
    if(kind==1){check_string(context,value,owned_text);return;}
    require(JS_IsObject(value),"lazy object is missing or half initialized");
    auto child=JS_GetPropertyStr(context,value,"ownedNumber");std::int32_t number=0;
    require(JS_IsNumber(child)&&JS_ToInt32(context,&number,child)==0&&number==73,"retried object lost an immediate child");JS_FreeValue(context,child);
    child=JS_GetPropertyStr(context,value,"ownedChildFunction");check_function(context,child,"ownedChildFunction");JS_FreeValue(context,child);
    child=JS_GetPropertyStr(context,value,"ownedChildText");check_string(context,child,owned_text);JS_FreeValue(context,child);
}
static JSValue evaluate(JSContext* context,const char* source) {
    return JS_Eval(context,source,std::strlen(source),"resource-markers.js",JS_EVAL_TYPE_GLOBAL);
}
static void check_marker(JSContext* context,JSValueConst marker,const char* expected) {
    require(JS_IsError(context,marker)&&JS_IsExtensible(context,marker)==0,"resource marker is not an immutable Error");
    for(const char* name:{"message","stack"}) {
        const auto atom=JS_NewAtom(context,name);
        JSPropertyDescriptor property{};
        require(JS_GetOwnProperty(context,&property,marker,atom)==1&&
                !(property.flags&(JS_PROP_WRITABLE|JS_PROP_CONFIGURABLE|JS_PROP_GETSET)),"resource marker property is mutable");
        if(std::strcmp(name,"message")==0)check_string(context,property.value,expected);
        else require(JS_IsUndefined(property.value),"resource marker acquired a stack");
        for(const auto item:{property.value,property.getter,property.setter})JS_FreeValue(context,item);
        JS_FreeAtom(context,atom);
    }
}
static void check_resource_markers(JSRuntime* runtime,JSContext* context) {
    const auto unlimited=std::numeric_limits<std::size_t>::max();
    unsigned rejected=0;
    bool prepared=false;
    for(unsigned slack=0;slack<=4096;++slack) {
        JSMemoryUsage usage{};JS_ComputeMemoryUsage(runtime,&usage);
        JS_SetMemoryLimit(runtime,static_cast<std::size_t>(usage.malloc_size)+slack);
        const auto status=JS_ArkDpsPrepareResourceErrors(context);
        JS_SetMemoryLimit(runtime,unlimited);
        if(status==0){prepared=true;break;}
        ++rejected;
        require(status==-1&&JS_HasException(context),"marker preparation failed without an exception");
        JS_FreeValue(context,JS_GetException(context));
        JS_ThrowOutOfMemory(context);
        auto fallback=JS_GetException(context);
        require(JS_ArkDpsResourceErrorKind(context,fallback)==0,"failed preparation partially registered a resource marker");
        JS_FreeValue(context,fallback);
    }
    require(prepared&&rejected>0&&!JS_HasException(context),"marker registration did not include real allocation failure and recovery");

    JS_RunGC(runtime);
    JS_SetMemoryLimit(runtime,1);
    require(JS_ArkDpsPrepareResourceErrors(context)==0&&!JS_HasException(context),"repeated marker preparation allocated");
    require(JS_IsException(JS_NewArray(context))&&JS_HasException(context),"expected actual QuickJS memory exhaustion");
    auto oom=JS_GetException(context);
    require(JS_ArkDpsResourceErrorKind(context,oom)==1,"actual OOM did not return its allocation-free identity");
    require(JS_IsException(JS_ThrowInternalError(context,"owned nested error"))&&JS_HasException(context),
            "expected exhaustion during ordinary Error construction");
    auto nested=JS_GetException(context);
    require(JS_StrictEq(context,oom,nested)&&JS_ArkDpsResourceErrorKind(context,nested)==1,
            "ordinary Error construction replaced the actual OOM marker");
    JS_FreeValue(context,nested);
    JS_SetMemoryLimit(runtime,unlimited);
    check_marker(context,oom,"out of memory");
    auto* other=JS_NewContext(runtime);require(other!=nullptr,"cannot create another owned context");
    require(JS_ArkDpsPrepareResourceErrors(other)==0&&JS_ArkDpsResourceErrorKind(other,oom)==0,
            "another context accepted the original resource identity");
    JS_SetMemoryLimit(runtime,1);require(JS_IsException(JS_NewArray(other)),"expected foreign context OOM");
    auto foreign=JS_GetException(other);JS_SetMemoryLimit(runtime,unlimited);
    require(JS_ArkDpsResourceErrorKind(other,foreign)==1&&JS_ArkDpsResourceErrorKind(context,foreign)==0,
            "resource identity crossed its native context");
    JS_FreeValue(other,foreign);JS_FreeContext(other);
    const auto factory_kind=[&](unsigned slack,const char* message) {
        JSMemoryUsage usage{};JS_ComputeMemoryUsage(runtime,&usage);
        JS_SetMemoryLimit(runtime,static_cast<std::size_t>(usage.malloc_size)+slack);
        require(JS_IsException(JS_ThrowInternalError(context,"%s",message))&&JS_HasException(context),
                "the ordinary Error factory did not throw");
        auto error=JS_GetException(context);
        const auto kind=JS_ArkDpsResourceErrorKind(context,error);
        JS_SetMemoryLimit(runtime,unlimited);
        if(kind==1)require(JS_StrictEq(context,error,oom),"the Error factory changed the memory marker");
        else {
            require(kind==0&&JS_IsError(context,error),"the Error factory returned null or a different resource kind");
            auto value=JS_GetPropertyStr(context,error,"message");
            check_string(context,value,message);JS_FreeValue(context,value);
        }
        JS_FreeValue(context,error);
        return kind;
    };
    const std::string long_message(230,'m');
    unsigned message_failures=0;
    for(unsigned slack=0;slack<=1024;++slack) {
        const auto short_kind=factory_kind(slack,"x");
        const auto long_kind=factory_kind(slack,long_message.c_str());
        if(short_kind==0&&long_kind==1)++message_failures;
    }
    require(message_failures>0,"the longer Error message did not exercise a deeper allocation failure");
    auto rethrow=evaluate(context,"(function(value){try {throw value;} finally {void 0;}})");
    require(JS_IsFunction(context,rethrow),"cannot construct marker rethrow fixture");
    require(JS_IsException(JS_Call(context,rethrow,JS_UNDEFINED,1,&oom))&&JS_HasException(context),"expected marker after finally");
    auto repeated=JS_GetException(context);
    require(JS_StrictEq(context,oom,repeated)&&JS_ArkDpsResourceErrorKind(context,repeated)==1,"finally changed the OOM identity");
    JS_FreeValue(context,repeated);JS_FreeValue(context,rethrow);JS_FreeValue(context,oom);

    JS_SetMaxStackSize(runtime,64*1024);
    JS_UpdateStackTop(runtime);
    require(JS_IsException(evaluate(context,"(function recurse(){return 1+recurse();})()"))&&JS_HasException(context),
            "expected actual QuickJS stack exhaustion");
    auto stack=JS_GetException(context);
    JS_SetMaxStackSize(runtime,256*1024);
    JS_UpdateStackTop(runtime);
    require(JS_ArkDpsResourceErrorKind(context,stack)==2,"actual stack exhaustion did not return its identity");
    check_marker(context,stack,"stack overflow");JS_FreeValue(context,stack);

    for(const char* text:{"out of memory","stack overflow"}) {
        const auto code=std::string("throw new Error('")+text+"')";
        require(JS_IsException(evaluate(context,code.c_str()))&&JS_HasException(context),"expected a synthetic Error");
        auto fake=JS_GetException(context),message=JS_GetPropertyStr(context,fake,"message");
        check_string(context,message,text);
        require(JS_ArkDpsResourceErrorKind(context,fake)==0,"ordinary Error acquired a resource identity by matching text");
        JS_FreeValue(context,message);JS_FreeValue(context,fake);
    }
    require(JS_IsException(evaluate(context,"throw null"))&&JS_HasException(context),"expected an explicit null throw");
    auto null_error=JS_GetException(context);
    require(JS_IsNull(null_error)&&JS_ArkDpsResourceErrorKind(context,null_error)==0,"null throw acquired a resource identity");
    JS_FreeValue(context,null_error);
    std::cout<<"{\"kind\":\"resource-markers\",\"rejected_preparations\":"<<rejected
             <<",\"factory_message_failures\":"<<message_failures<<"}\n";
}
int main() {
    auto* runtime=JS_NewRuntime();require(runtime!=nullptr,"cannot create owned QuickJS runtime");
    auto* context=JS_NewContext(runtime);require(context!=nullptr,"cannot create owned QuickJS context");
    // Intern every fixture name before constraining memory. Only the actual
    // lazy value/child construction is under test, not atom lookup admission.
    JSAtom atoms[]{JS_NewAtom(context,"ownedFunction"),JS_NewAtom(context,"ownedText"),JS_NewAtom(context,"ownedObject"),
        JS_NewAtom(context,"ownedNumber"),JS_NewAtom(context,"ownedChildFunction"),JS_NewAtom(context,"ownedChildText"),
        JS_NewAtom(context,"name"),JS_NewAtom(context,"length")};
    for(const auto atom:atoms)require(atom!=JS_ATOM_NULL,"cannot intern owned fixture name");
    try {
        check_resource_markers(runtime,context);
        for(unsigned kind=0;kind<3;++kind) {
            unsigned failures=0,successes=0;
            for(unsigned slack=0;slack<=4096;++slack) {
                auto object=JS_NewObject(context);require(!JS_IsException(object),"cannot create owned lazy table");
                require(JS_SetPropertyFunctionList(context,object,entries+kind,1)==0,"cannot register owned lazy table");
                JSMemoryUsage usage{};JS_ComputeMemoryUsage(runtime,&usage);
                JS_SetMemoryLimit(runtime,static_cast<std::size_t>(usage.malloc_size)+slack);
                auto value=JS_GetProperty(context,object,atoms[kind]);
                const bool pending=JS_HasException(context);
                if(JS_IsException(value)||pending) {
                    ++failures;
                    require(JS_IsException(value)&&pending,"OOM returned a half-initialized lazy value");
                    auto exception=JS_GetException(context);
                    require(JS_ArkDpsResourceErrorKind(context,exception)==1,"lazy value did not preserve actual OOM identity");
                    JS_SetMemoryLimit(runtime,std::numeric_limits<std::size_t>::max());
                    JS_FreeValue(context,exception);JS_FreeValue(context,value);
                    value=JS_GetProperty(context,object,atoms[kind]);
                    require(!JS_IsException(value)&&!JS_HasException(context),"same lazy property cannot retry after OOM");
                } else {
                    ++successes;JS_SetMemoryLimit(runtime,std::numeric_limits<std::size_t>::max());
                }
                check_value(context,value,kind);
                auto again=JS_GetProperty(context,object,atoms[kind]);check_value(context,again,kind);
                require(!JS_HasException(context),"successful retry left a pending exception");
                JS_FreeValue(context,again);JS_FreeValue(context,value);JS_FreeValue(context,object);
            }
            require(failures>0&&successes>0,"owned lazy case did not exercise both actual OOM and successful allocation");
            std::cout<<"{\"kind\":\""<<(kind==0?"cfunc":kind==1?"string":"object")
                     <<"\",\"oom\":"<<failures<<",\"healthy\":"<<successes<<"}\n";
        }
    } catch(const std::exception& error) {
        std::cerr<<"Owned lazy retry failed: "<<error.what()<<'\n';return 1;
    }
    for(const auto atom:atoms)JS_FreeAtom(context,atom);
    JS_FreeContext(context);JS_FreeRuntime(runtime);
    std::cout<<"PASS_QUICKJS_LAZY_RETRY cases=4\n";
}
