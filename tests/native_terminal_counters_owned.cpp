#include "native_capture.h"
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <map>
#include <memory>

using namespace arkdps::capture;
struct Memory {
    std::map<std::uintptr_t,std::byte> cells;
    void put(std::uintptr_t address,unsigned byte){cells[address]=static_cast<std::byte>(byte);}
    template<class T> void word(std::uintptr_t address,T value) {
        const auto* bytes=reinterpret_cast<const unsigned char*>(&value);
        for(unsigned i=0;i<sizeof value;++i)put(address+i,bytes[i]);
    }
};
static bool read(void* opaque,std::uintptr_t address,void* output,std::size_t size) noexcept {
    const auto& cells=static_cast<Memory*>(opaque)->cells;
    for(std::size_t i=0;i<size;++i){const auto found=cells.find(address+i);if(found==cells.end())return false;
        static_cast<std::byte*>(output)[i]=found->second;}
    return true;
}
#include "terminal_counter_plan_fixture.inc"

int main(){
    auto plan=std::make_unique<HookCapturePlan>();Context context;Memory memory;
    load(*plan,context,memory);
    assert(validate_plan(*plan)==Error::ok);
    auto snapshot=std::make_unique<Snapshot>();
    assert(capture(*plan,Phase::leave,context,read,&memory,*snapshot)==Error::ok);
    assert(snapshot->guard_seen[4]&&snapshot->guard_valid[4]);
    assert(snapshot->guard_seen[5]&&snapshot->guard_valid[5]);
    assert(snapshot->guard_seen[6]&&snapshot->guard_valid[6]);
    float values[2]{};
    assert(read_snapshot(*snapshot,counter_role,0,counter_field,stats_address+0xb8,values,sizeof values)==Error::ok);
    assert(values[0]==7.0f&&values[1]==55.0f);
    // Real capture compares the full projection bytes, including an array
    // pointer that changed while its count/version and amounts stayed equal.
    assert(capture_begin(*snapshot,Phase::leave,context,plan->max_bytes,plan->max_reads)==Error::ok);
    assert(capture_append(*plan,Phase::leave,context,read,&memory,*snapshot,0,3)==Error::ok);
    constexpr std::uintptr_t replacement=0x70000000;
    for(unsigned i=0;i<48;++i){const auto found=memory.cells.find(pairs_address+i);
        if(found!=memory.cells.end())memory.cells[replacement+i]=found->second;}
    memory.word(container_address+0x10,replacement);
    capture_append(*plan,Phase::leave,context,read,&memory,*snapshot,3,6);
    capture_finalize(*snapshot);
    assert(!snapshot->guard_valid[4]);
    assert(read_snapshot(*snapshot,counter_role,0,counter_field,stats_address+0xb8,values,sizeof values)!=Error::ok);
    std::cout << "owned terminal counters: fresh float32 captured; same-count pointer replacement rejected\n";
}
