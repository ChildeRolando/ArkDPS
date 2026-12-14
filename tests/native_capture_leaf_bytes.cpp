#include "native_capture.h"
#include "owned_replay_view.h"
#include "engine_capture_plan.h"
#include <cassert>
#include <cstring>
#include <iostream>
#include <memory>
#include <string>
#include <vector>
#ifdef _WIN32
#include "engine_capture_lane.h"
#endif
#ifdef ARKDPS_LEAF_QUICKJS
extern "C" {
#include "quickjs.h"
}
#include "owned_replay_js.h"
#endif
using namespace arkdps::capture;
struct Memory {
    static constexpr std::uintptr_t base=0x10000;
    std::array<std::byte,4096> bytes{};
    enum class Fault {none,opening,closing,body,count,klass,items,parent,second_role};
    Fault fault=Fault::none;unsigned data_reads=0,reads=0;bool inlined=true;
    std::uintptr_t data()const{return base+(inlined?0x120:0x320);}
    template<class T>void set(std::size_t at,T value){std::memcpy(bytes.data()+at,&value,sizeof value);}
    void init(bool inline_items=true,unsigned count=113){bytes.fill(std::byte{});fault=Fault::none;reads=data_reads=0;inlined=inline_items;
        set<std::uintptr_t>(0,0x555);set<std::uintptr_t>(16,base+0x100);set<std::uintptr_t>(0x100,0x777);
        set<std::uintptr_t>(0x110,base+0x300);set<std::uint32_t>(0x118,count);bytes[0x800]=std::byte{71};
        for(unsigned i=0;i<128;++i)bytes[data()-base+i]=std::byte(i);}
    static bool read(void*u,std::uintptr_t at,void*out,std::size_t n)noexcept{
        auto&m=*static_cast<Memory*>(u);++m.reads;
        if(at==m.data()&&n>=1){++m.data_reads;
            if(m.data_reads==1&&m.fault==Fault::opening)return false;
            if(m.data_reads==2){
                if(m.fault==Fault::closing)return false;
                if(m.fault==Fault::body)m.bytes[at-base+57]=std::byte{255};
                if(m.fault==Fault::count)m.set<std::uint32_t>(0x118,114);
                if(m.fault==Fault::klass)m.set<std::uintptr_t>(0x100,0x778);
                if(m.fault==Fault::items)m.set<std::uintptr_t>(0x110,base+0x380);
                if(m.fault==Fault::parent)m.bytes[7]=std::byte{255};
            }
            if(m.data_reads==3&&m.fault==Fault::second_role)m.bytes[at-base]=std::byte{99};
        }
        if(at<base||at-base>m.bytes.size()||n>m.bytes.size()-(at-base))return false;
        std::memcpy(out,m.bytes.data()+at-base,n);return true;
    }
};
static std::unique_ptr<HookCapturePlan> make_plan(bool inlined=true){
    auto p=std::make_unique<HookCapturePlan>();p->arg_count=2;p->arg_mask=3;p->max_bytes=4096;p->max_reads=2048;
    p->field_count=2;p->projection_count=2;
    auto&f=p->fields[0];f.id=1;f.role=1;f.kind=Kind::projection_tree;f.required=false;
    auto&marker=p->fields[1];marker.id=2;marker.role=2;marker.root_index=1;marker.bytes=1;
    auto&parent=p->projections[0];parent.bytes=32;parent.gate=TypeGate::exact;parent.expected_class=0x555;parent.child_begin=1;parent.child_count=1;
    auto&array=p->projections[1];array.kind=ProjectionKind::array;array.depth=1;array.pointer_offsets[0]=16;
    array.gate=TypeGate::exact;array.expected_class=0x777;array.count_offset=24;array.items_offset=inlined?0:16;array.inline_items=inlined;
    array.data_offset=32;array.element_bytes=1;array.max_count=128;
    assert(validate_plan(*p)==Error::ok);return p;
}
static Context context(){Context c;c.args[0]=Memory::base;c.args[1]=Memory::base+0x800;c.args_valid=3;c.checkpoint=7;return c;}
static void initialize_view(OwnedReplayView&v,const Snapshot&s){assert(v.initialize(s.segments.data(),s.segment_count,s.fields.data(),s.field_count,s.bytes.data(),s.byte_count,2,s.error)==Error::ok);}
static void owned_checks(const Snapshot&s,std::uintptr_t data,unsigned first=0){
    static OwnedReplayView v;initialize_view(v,s);
    const auto point=v.point_info(1,7),group=v.group_info(1,7);assert(point.field_count==1&&point.single_field_id==1&&point.single_field_error==Error::ok);
    assert(group.field_count==1&&group.single_field_error==Error::ok);assert(v.field_present(1,7,1));
    for(unsigned i=0;i<113;++i){auto r=v.read(1,7,1,data+i,1);assert(r.error==Error::ok&&std::to_integer<unsigned>(*r.data)==(i?i:first));}
    auto all=v.read(1,7,1,data,113);assert(all.error==Error::ok);
    assert(v.read(1,7,1,data+112,2).error==Error::missing_plan_field);
    assert(v.read(2,7,1,data,1).error==Error::missing_plan_field);
    assert(v.read(1,8,1,data,1).error==Error::missing_plan_field);
}
#ifdef ARKDPS_LEAF_QUICKJS
static void js_checks(const Snapshot&s,std::uintptr_t data){
    auto*rt=JS_NewRuntime();auto*c=JS_NewContext(rt);assert(c);arkdps::owned_js::install(c,nullptr);
    const std::vector<std::string> roles{"body","marker"};
    assert(arkdps::owned_js::begin(s.segments.data(),s.segment_count,s.fields.data(),s.field_count,s.bytes.data(),s.byte_count,roles,9,s.error)==Error::ok);
    const auto script="const p=__nativeOwnedPoint('body',7);if(p!==16777217)throw Error('point cardinality');"
        "if(__nativeOwnedGroupStatus('body',7)!==16777217)throw Error('group cardinality');"
        "const a="+std::to_string(data)+";for(let i=0;i<113;i++){const b=new Uint8Array(__nativeOwnedRead('body',7,1,a+i,1));if(b.length!==1||b[0]!==i)throw Error('byte '+i);}"
        "const all=new Uint8Array(__nativeOwnedRead('body',7,1,a,113));if(all.length!==113||all[112]!==112)throw Error('union');"
        "if(__nativeOwnedRead('marker',7,1,a,1)!==undefined)throw Error('role permit');"
        "if(__nativeOwnedRead('body',7,1,a+112,2)!==undefined)throw Error('outside permit');";
    auto value=JS_Eval(c,script.c_str(),script.size(),"leaf-owned.js",JS_EVAL_TYPE_GLOBAL);
    if(JS_IsException(value)){auto exception=JS_GetException(c);const char*t=JS_ToCString(c,exception);std::cerr<<(t?t:"JS exception");JS_FreeCString(c,t);JS_FreeValue(c,exception);assert(false);}
    JS_FreeValue(c,value);arkdps::owned_js::end();JS_FreeContext(c);JS_FreeRuntime(rt);
}
#endif
int main(){
    for(bool ready:{false,true}){const auto caps=capture_capabilities(ready);const auto&version=caps.at("projection_leaf_byte_array_version");
        assert(version.is_number_integer()&&!version.is_boolean()&&version.get<unsigned>()==1);}
    static Snapshot s;Memory m;auto p=make_plan();auto c=context();m.init();
    assert(capture(*p,Phase::entry,c,Memory::read,&m,s)==Error::ok);assert(m.data_reads==2);assert(s.field_count==2);
    // This fixture needs 13 reads: parent witnesses 4, array witnesses 6,
    // independent data copies 2 and marker 1. Allow three extra reads, while
    // rejecting per-byte syscall work even if its output segments are merged.
    assert(m.reads<=16);
    unsigned body_segments=0;for(unsigned i=0;i<s.segment_count;++i)if(s.segments[i].address==m.data()){++body_segments;assert(s.segments[i].size==113);}assert(body_segments==1);
    owned_checks(s,m.data());m.bytes.fill(std::byte{255});owned_checks(s,m.data());
#ifdef ARKDPS_LEAF_QUICKJS
    js_checks(s,m.data());
#endif
    for(auto fault:{Memory::Fault::opening,Memory::Fault::closing,Memory::Fault::body,Memory::Fault::count,Memory::Fault::klass,Memory::Fault::parent}){
        m.init();m.fault=fault;assert(capture(*p,Phase::entry,c,Memory::read,&m,s)==Error::ok);
        const auto expected=fault==Memory::Fault::opening?Error::field_unreadable:Error::changed_guard;
        assert(s.fields[0].error==expected&&s.fields[1].error==Error::ok);static OwnedReplayView v;initialize_view(v,s);
        assert(v.point_info(1,7).single_field_error==expected);assert(v.group_info(1,7).single_field_error==expected);
        assert(v.read(1,7,1,m.data(),1).error!=Error::ok);assert(v.read(2,7,2,Memory::base+0x800,1).error==Error::ok);
    }
    p->fields[0].required=true;m.init();m.fault=Memory::Fault::body;assert(capture(*p,Phase::entry,c,Memory::read,&m,s)==Error::changed_guard);p->fields[0].required=false;
    auto indirect=make_plan(false);m.init(false);assert(capture(*indirect,Phase::entry,c,Memory::read,&m,s)==Error::ok);owned_checks(s,m.data());
    assert(m.reads<=18); // The items pointer adds two reads to the inline 13.
    m.init(false);m.fault=Memory::Fault::items;assert(capture(*indirect,Phase::entry,c,Memory::read,&m,s)==Error::ok&&s.fields[0].error==Error::changed_guard);
    for(unsigned n:{0u,1u,128u,129u}){m.init(true,n);assert(capture(*p,Phase::entry,c,Memory::read,&m,s)==Error::ok);
        assert(s.fields[0].error==(n>128?Error::invalid_length:Error::ok));assert(m.data_reads==(n&&n<=128?2u:0u));assert(m.reads<=16);}
    // Other element widths and child projections retain their original path.
    p->projections[1].element_bytes=2;m.init(true,8);assert(capture(*p,Phase::entry,c,Memory::read,&m,s)==Error::ok);
    for(unsigned i=0;i<s.segment_count;++i)if(s.segments[i].address==m.data())assert(s.segments[i].size==2);
    p->projections[1].element_bytes=1;p->projection_count=3;p->projections[1].child_begin=2;p->projections[1].child_count=1;
    p->projections[2].bytes=1;p->projections[2].max_visits=128;m.init();assert(capture(*p,Phase::entry,c,Memory::read,&m,s)==Error::ok&&s.read_count>450);
    p->projection_count=2;p->projections[1].child_begin=0;p->projections[1].child_count=0;
    // Same-address fields keep independent bytes, roles and cardinality.
    p->fields[1]=p->fields[0];p->fields[1].id=2;p->fields[1].role=2;m.init();m.fault=Memory::Fault::second_role;
    assert(capture(*p,Phase::entry,c,Memory::read,&m,s)==Error::ok);static OwnedReplayView roles;initialize_view(roles,s);
    assert(*roles.read(1,7,1,m.data(),1).data==std::byte{0});assert(*roles.read(2,7,2,m.data(),1).data==std::byte{99});
    p->fields[1].role=1;m.init();m.fault=Memory::Fault::second_role;assert(capture(*p,Phase::entry,c,Memory::read,&m,s)==Error::ok);initialize_view(roles,s);
    assert(roles.point_info(1,7).field_count==2&&roles.group_info(1,7).field_count==2);assert(roles.read(1,7,{},m.data(),1).error==Error::ambiguous_read);
    assert(*roles.read(1,7,1,m.data(),1).data==std::byte{0});assert(*roles.read(1,7,2,m.data(),1).data==std::byte{99});
#ifdef _WIN32
    auto*pages=static_cast<std::byte*>(VirtualAlloc(nullptr,8192,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE));assert(pages);
    p=make_plan();p->projection_count=1;p->projections[0]=p->projections[1];p->projections[0].depth=0;p->projections[0].pointer_offsets[0]=0;
    auto*array=pages+4096-64;std::uintptr_t klass=0x777;std::uint32_t count=113;std::memcpy(array,&klass,8);std::memcpy(array+24,&count,4);
    for(unsigned i=0;i<113;++i)array[32+i]=std::byte(i);
    c.args[0]=reinterpret_cast<std::uintptr_t>(array);std::byte marker{71};c.args[1]=reinterpret_cast<std::uintptr_t>(&marker);
    assert(capture(*p,Phase::entry,c,capture_read,nullptr,s)==Error::ok);owned_checks(s,c.args[0]+32);
    DWORD previous=0;assert(VirtualProtect(pages+4096,4096,PAGE_READONLY,&previous));assert(capture(*p,Phase::entry,c,capture_read,nullptr,s)==Error::ok);
    assert(VirtualProtect(pages+4096,4096,PAGE_NOACCESS,&previous));assert(capture(*p,Phase::entry,c,capture_read,nullptr,s)==Error::ok&&s.fields[0].error==Error::field_unreadable);
    assert(s.fields[1].error==Error::ok);assert(VirtualProtect(pages+4096,4096,PAGE_READWRITE|PAGE_GUARD,&previous));
    assert(capture(*p,Phase::entry,c,capture_read,nullptr,s)==Error::ok&&s.fields[0].error==Error::field_unreadable);MEMORY_BASIC_INFORMATION mbi{};
    assert(VirtualQuery(pages+4096,&mbi,sizeof mbi)&& (mbi.Protect&PAGE_GUARD));assert(VirtualProtect(pages+4096,4096,PAGE_READWRITE,&previous));assert(VirtualFree(pages,0,MEM_RELEASE));
#endif
    std::cout<<"PASS leaf bytes: merged owned union, double read mutation/count/type/items/parent guards, optional isolation, role/cardinality, page protections";
#ifdef ARKDPS_LEAF_QUICKJS
    std::cout<<", actual QuickJS owned reads";
#endif
    std::cout<<'\n';
}
