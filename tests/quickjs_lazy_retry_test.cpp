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
    std::cout<<"PASS_QUICKJS_LAZY_RETRY cases=3\n";
}
