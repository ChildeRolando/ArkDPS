#include "native_capture.h"
#include <cassert>
#include <cstring>
#include <iostream>

using namespace arkdps::capture;
#include "shield_plan_fixture.inc"

struct Memory {
    static constexpr std::uintptr_t base=0x10000, array=0x11000, text=0x12000;
    std::array<std::byte,65536> bytes{};
    bool replace_array=false;
    unsigned count_reads=0;
    template<class T> void put(std::uintptr_t address,T value) {
        assert(address>=base&&address-base+sizeof(value)<=bytes.size());
        std::memcpy(bytes.data()+address-base,&value,sizeof(value));
    }
    static bool read(void* context,std::uintptr_t address,void* out,std::size_t size) noexcept {
        auto& self=*static_cast<Memory*>(context);
        if(address==base+0x18&&size==4&&++self.count_reads==2&&self.replace_array)
            self.put<std::uintptr_t>(base+0x10,0x14000);
        if(address<base||address-base>self.bytes.size()||size>self.bytes.size()-(address-base))return false;
        std::memcpy(out,self.bytes.data()+address-base,size);return true;
    }
};

int main() {
    static HookCapturePlan plan;load_shield_plan(plan);
    assert(validate_plan(plan)==Error::ok);
    Memory memory;
    memory.put<std::uintptr_t>(Memory::base+0x10,Memory::array);
    memory.put<std::int32_t>(Memory::base+0x18,1);
    memory.put<std::uintptr_t>(Memory::array+0x20,Memory::text);
    memory.put<float>(Memory::array+0x28,10);
    memory.put<std::uintptr_t>(Memory::text,0x13000);
    memory.put<std::int32_t>(Memory::text+0x10,7);
    const char16_t key[]=u"dynamic";
    std::memcpy(memory.bytes.data()+Memory::text-Memory::base+0x14,key,14);
    Context context;context.args[1]=Memory::base;context.args_valid=22;
    static Snapshot snapshot;
    assert(capture(plan,Phase::entry,context,Memory::read,&memory,snapshot)==Error::ok);
    assert(snapshot.guard_valid[2]&&snapshot.guard_valid[3]);
    memory.count_reads=0;memory.replace_array=true;
    assert(capture(plan,Phase::entry,context,Memory::read,&memory,snapshot)==Error::changed_guard);
    assert(snapshot.guard_valid[2]&&!snapshot.guard_valid[3]);
    std::cout<<"owned shield capture: same-count array replacement rejected by independent pointer guard\n";
}
