// Windows only. Exercise both cold reads and changes after a successful touch.
// Use isolated private memory and never require an external process.
#include "engine_capture_lane.h"
#include <cassert>
#include <cstdio>

using namespace arkdps::capture;

int main() {
    SetErrorMode(SEM_NOGPFAULTERRORBOX);
    constexpr SIZE_T size = 4096;
    auto* p = static_cast<unsigned char*>(VirtualAlloc(nullptr, 2*size,
        MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE));
    assert(p);
    DWORD old;
    const auto address = reinterpret_cast<std::uintptr_t>(p);
    const auto page = address >> 12;
    const auto index = (page ^ (page >> 6)) & 63;
    ObservedPages point{};
    unsigned char bytes[512]{};
    const auto read = [&](std::uintptr_t at, std::size_t n) {
        return ObservedPages::read(&point, at, bytes, n);
    };
    assert(read(0, 0) && !read(0, 1) && !read(UINTPTR_MAX-1, 8));
    assert(read(address, 512) && !point.tags[index]);
    assert(read(address + size - 2, 4) && !point.tags[index]);
    assert(VirtualProtect(p + size, size, PAGE_NOACCESS, &old));
    assert(!read(address + size - 2, 4) && !point.tags[index]);
    assert(!read(address + size, 4));
    p[0] = 42;
    assert(read(address, 1) && point.tags[index] == page && bytes[0] == 42);
    // Only a sampled fallback into the system reader is counted. An
    // observed-page hit must see a fresh byte without starting a timer.
    ObservedPages metered{};
    SystemReadTiming work{};
    metered.timing=&work;
    const auto measured=[&](std::uintptr_t at,std::size_t n) {
        return ObservedPages::measured(&metered,at,bytes,n);
    };
    assert(measured(0,0)&&!measured(0,1)&&!measured(UINTPTR_MAX-1,8)&&!work.reads);
    assert(measured(address,1)&&work.reads==1&&bytes[0]==42);
    p[0]=39;
    assert(measured(address,1)&&bytes[0]==39&&work.reads==1);
    assert(!measured(address+size-1,2)&&work.reads==2);
    assert(measured(address,512)&&work.reads==3);
    assert(!measured(address+size,1)&&work.reads==4&&work.valid);
    assert(ObservedPages::read(&metered,address,bytes,512)&&work.reads==4);
    ObservedPages independent{};
    assert(!independent.tags[index]);
    for (unsigned n=1; n<=256; ++n) {
        p[0] = static_cast<unsigned char>(n);
        p[size-n] = static_cast<unsigned char>(n+1);
        assert(read(address, n) && bytes[0] == p[0]);
        assert(read(address+size-n, n) && bytes[0] == p[size-n]);
    }
    assert(!read(address+size-1, 2));
    assert(read(address+5, 1));
    for (auto protection : {PAGE_NOACCESS, PAGE_READWRITE | PAGE_GUARD}) {
        assert(point.tags[index] == page);
        assert(VirtualProtect(p, size, protection, &old));
        assert(!read(address, 16) && !point.tags[index]);
        assert(VirtualProtect(p, size, PAGE_READWRITE, &old));
        p[0] = 55;
        assert(read(address, 1) && bytes[0] == 55);
    }
    // Working-set queries are non-authoritative. Only current eligible
    // pages may enter the guarded reader, and the result holds no bytes.
    Context query{};
    query.args_valid=3;
    query.args[0]=address;query.args[1]=address+size;
    ObservedPages batch{};
    SystemReadTiming probe{};
    batch.timing=&probe;
    batch.prepare(nullptr,0,query,{3},false);
    assert(probe.valid && probe.queries==1 && probe.pages==2);
    assert(!batch.tags[((page+1)^((page+1)>>6))&63]);
    assert(probe.accepted==1 && batch.tags[index]==page);
    p[0]=83;
    assert(ObservedPages::measured(&batch,address,bytes,1) && bytes[0]==83 && !probe.reads);
    assert(VirtualProtect(p,size,PAGE_NOACCESS,&old));
    assert(!ObservedPages::measured(&batch,address,bytes,1) && !batch.tags[index] && !probe.reads);
    assert(!ObservedPages::measured(&batch,address,bytes,1) && probe.reads==1);
    assert(VirtualProtect(p,size,PAGE_READWRITE,&old));
    p[0]=27;
    assert(VirtualProtect(p,size,PAGE_READONLY,&old));
    query.entry_valid=1;
    query.entry_refs[0]=address;
    query.globals_valid=1;
    query.globals[0]=address+size;
    const std::uintptr_t opening[]={page,page+1};
    batch={};batch.timing=&probe;
    batch.prepare(nullptr,0,query,{1,true},true);
    assert(batch.tags[index]==page && probe.queries==2);
    assert(ObservedPages::measured(&batch,address,bytes,1) && bytes[0]==27 && probe.reads==1);
    // Prior requests are predictions only. Guard reinstatement before
    // the new callback must survive both a query and the failed first read.
    // A small set of aligned objects must not collapse into just a handful
    // of candidate lists. This is a distribution check, not a uniqueness rule.
    for(unsigned stride : {1u,4u,16u}) {
        std::array<bool,Lane::buff_slots> occupied{};
        unsigned used=0;
        for(unsigned i=0;i<128;++i) {
            const auto slot=Lane::buff_request_slot(0x10000000ULL+size*stride*i);
            assert(slot<occupied.size());
            if(!occupied[slot]){occupied[slot]=true;++used;}
        }
        assert(used>64);
    }
    assert(Lane::buff_request_slot(UINTPTR_MAX)<Lane::buff_slots);
    PageRequests hints{};
    const auto& cursor=hints.cursors[0];
    RecordHeader h{};
    hints.reset_if_changed(h,1,2);hints.all().remember(page);
    assert(VirtualProtect(p,size,PAGE_READWRITE|PAGE_GUARD,&old));
    batch={};batch.timing=&probe;batch.requests=hints.all();
    batch.prepare(opening,2,query,{},false);
    assert(!batch.tags[index] && probe.queries==3 && probe.pages==7 && probe.accepted==2);
    assert(!ObservedPages::measured(&batch,address,bytes,1) && probe.reads==2);
    MEMORY_BASIC_INFORMATION guard{};
    assert(VirtualQuery(p,&guard,sizeof guard) && guard.Protect==(PAGE_READWRITE|PAGE_GUARD));
    assert(VirtualProtect(p,size,PAGE_READWRITE,&old));
    p[0]=63;
    assert(ObservedPages::measured(&batch,address,bytes,1) && bytes[0]==63 && probe.reads==3);
    assert(cursor.count==1); // The failed hint was re-read, never queued twice.
    for(unsigned i=0;i<100;++i)hints.all().remember(page+i);
    assert(cursor.count==PageRequests::capacity && cursor.replace<PageRequests::capacity);
    for(unsigned i=0;i<cursor.count;++i)for(unsigned j=0;j<i;++j)assert(hints.pages[i]!=hints.pages[j]);
    hints.reset_if_changed(h,1,2);assert(cursor.count==PageRequests::capacity);
    hints.reset_if_changed(h,2,2);assert(!cursor.count && !cursor.replace);
    hints.all().remember(page);h.hook_id=9;hints.reset_if_changed(h,2,2);assert(!cursor.count);
    hints.all().remember(page);h.mode_epoch=3;hints.reset_if_changed(h,2,2);assert(!cursor.count);
    hints.all().remember(page);hints.reset_if_changed(h,2,3);assert(!cursor.count);
    // A slot collision must affect at most one short list. Replacement,
    // deduplication and retention must never reach its neighbours.
    static_assert(Lane::buff_slots/PageRequests::groups==256);
    static_assert(PageRequests::width==6);
    PageRequests group{};
    group.reset_if_changed(h,2,3);
    for(unsigned i=0;i<PageRequests::groups;++i) {
        auto entry=group.buff(124+i);
        assert(entry.limit==6 && !entry.cursor->count);
        for(unsigned j=0;j<20;++j)entry.remember(64*i+j);
        const auto next=entry.cursor->replace;
        entry.remember(64*i+19);
        assert(entry.cursor->count==6 && entry.cursor->replace==next && next==2);
    }
    for(unsigned i=0;i<PageRequests::groups;++i) {
        const auto entry=group.buff(i);
        for(unsigned j=0;j<6;++j)
            assert(entry.list[j]==64*i+14+(j+4)%6);
    }
    auto slice=group.buff(1);
    const auto a=slice.list[0],b=slice.list[4];
    // Repeating only a subset does not rewrite the FIFO. Only a new
    // distinct hint can displace an entry.
    const auto next_hint=slice.cursor->replace;
    slice.remember(a);slice.remember(b);
    assert(slice.cursor->count==6 && slice.cursor->replace==next_hint);
    slice.remember(9001);
    assert(slice.list[next_hint]==9001 && slice.cursor->replace==(next_hint+1u)%6);
    assert(slice.list[0]==a && slice.list[4]==b);
    assert(group.buff(0).cursor->count==6 && group.buff(2).cursor->count==6);
    group.reset_if_changed(h,2,4);
    for(auto c:group.cursors)assert(!c.count && !c.replace);
    for(unsigned i=0;i<PageRequests::groups;++i)group.buff(i).remember(page);
    ++h.mode_epoch;
    group.reset_if_changed(h,2,4);
    for(auto c:group.cursors)assert(!c.count && !c.replace);
    batch={};batch.timing=&probe;
    batch.prepare(nullptr,25,query,{3},false);
    batch.prepare(nullptr,1,query,{3},false);
    batch.prepare(nullptr,0,query,{1},false);
    query.args[1]=UINTPTR_MAX;
    batch.prepare(nullptr,0,query,{3},false);
    assert(!batch.tags[index] && probe.queries==3);
    assert(VirtualFree(p, 0, MEM_RELEASE));
    assert(!read(address, 32) && !point.tags[index]);
    assert(!read(address, 1));
    // Two valid pages mapping to the same bucket retain independent state.
    auto* region = static_cast<unsigned char*>(VirtualAlloc(nullptr, 128*size,
        MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE));
    assert(region);
    const auto left = reinterpret_cast<std::uintptr_t>(region);
    // Offset arguments can cross a page. Ignore absent, null and overflowing
    // roots and validate only the planned destination, including the last arg.
    region[size]=31;
    region[2*size]=77;
    Context args{};
    args.args[0]=left;args.args[1]=0;args.args[2]=UINTPTR_MAX-1;
    args.args[4]=left+size-1;args.args[15]=left+size;
    args.args_valid=0x8016;
    DirectReads direct{0x8017};
    direct.offsets[1]=65536;direct.offsets[2]=4;
    direct.offsets[4]=1;direct.offsets[15]=size;
    metered={};work={};metered.timing=&work;
    metered.prepare(nullptr,0,args,direct,false);
    assert(work.queries==1 && work.pages==2 && work.accepted==2);
    assert(measured(left+size,1) && bytes[0]==31 && !work.reads);
    assert(measured(left+size*2,1) && bytes[0]==77 && !work.reads);
    assert(measured(left,1) && work.reads==1);
    // A maximal query must stay bounded, even with all inputs present.
    std::uintptr_t starts[24]{};
    PageRequests full{};
    for(unsigned i=0;i<24;++i) {
        starts[i]=(left>>12)+i;
        full.all().remember((left>>12)+i+48);
    }
    for(unsigned i=0;i<max_roots;++i)args.args[i]=left+(24+i)*size;
    args.args_valid=0xffff;args.globals_valid=1;args.globals[0]=left+40*size;
    metered={};work={};metered.timing=&work;metered.requests=full.all();
    metered.prepare(starts,24,args,{0xffff,true},false);
    assert(work.queries==1 && work.pages==51 && work.accepted<=51);
    assert(measured(left+71*size,1) && work.reads==1);
    const auto bucket = [](std::uintptr_t a){return ((a>>12)^(a>>18))&63;};
    auto right=left+size;
    while(right<left+128*size && bucket(right)!=bucket(left))right+=size;
    assert(right<left+128*size);
    point={};
    assert(read(left,1)&&read(right,1));
    assert(point.previous[bucket(left)]==left>>12 && point.tags[bucket(left)]==right>>12);
    region[0]=7;
    assert(read(left,1)&&bytes[0]==7);
    assert(VirtualProtect(region,size,PAGE_NOACCESS,&old));
    assert(!read(left,1)&&!point.previous[bucket(left)]&&read(right,1));
    assert(VirtualFree(region,0,MEM_RELEASE));
    // A hot bucket can displace more pages than the side list holds.
    // The eleventh page loses a tag, never a field or a protection check.
    region=static_cast<unsigned char*>(VirtualAlloc(nullptr,12*64*size,
        MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE));
    assert(region);
    std::uintptr_t same[11]{};
    unsigned count=0;
    for(unsigned i=0;i<12*64 && count<11;++i) {
        const auto at=reinterpret_cast<std::uintptr_t>(region+i*size);
        if(count && bucket(at)!=bucket(same[0]))continue;
        region[i*size]=static_cast<unsigned char>(count+1);
        same[count++]=at;
    }
    assert(count==11);
    metered={};work={};metered.timing=&work;
    for(unsigned i=0;i<count;++i)assert(measured(same[i],1) && bytes[0]==i+1);
    assert(work.reads==count && metered.used==8);
    *reinterpret_cast<unsigned char*>(same[0])=93;
    assert(measured(same[0],1) && bytes[0]==93 && work.reads==count);
    assert(measured(same[8],1) && bytes[0]==9 && work.reads==count+1);
    assert(VirtualProtect(reinterpret_cast<void*>(same[0]),size,PAGE_NOACCESS,&old));
    assert(!measured(same[0],1) && work.reads==count+1 && !metered.extra(same[0]>>12));
    assert(!measured(same[0],1) && work.reads==count+2);
    assert(measured(same[1],1) && bytes[0]==2 && work.reads==count+2);
    assert(VirtualFree(region,0,MEM_RELEASE));
    // Owned entry frame with the return word and arguments in different
    // positions. Approve neither a second page nor a later entry by accident.
    auto* words=static_cast<std::uint64_t*>(VirtualAlloc(nullptr,2*size,
        MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE));
    assert(words);
    words[0]=reinterpret_cast<std::uintptr_t>(words+511);
    words[511]=53;words[512]=54;words[516]=55;
    EntryWords entry(words[0]);
    std::uint64_t value=0;
    assert(entry.read(0,value)&&value==53);
    words[511]=73;
    assert(entry.read(0,value)&&value==73);
    assert(entry.read(8,value)&&value==54);
    assert(entry.read(40,value)&&value==55);
    assert(VirtualProtect(words+512,size,PAGE_READWRITE|PAGE_GUARD,&old));
    MEMORY_BASIC_INFORMATION info{};
    EntryWords next(words[0]);
    assert(!next.read(40,value));
    assert(VirtualQuery(words+512,&info,sizeof info) && info.Protect==(PAGE_READWRITE|PAGE_GUARD));
    assert(VirtualProtect(words+512,size,PAGE_NOACCESS,&old));
    assert(!entry.read(40,value));
    words[0]+=4;
    assert(!EntryWords(words[0]).read(0,value)); // Straddles a page boundary.
    words[0]=UINTPTR_MAX-7;
    assert(!EntryWords(words[0]).read(0,value) && !EntryWords(words[0]).read(40,value));
    assert(VirtualFree(words,0,MEM_RELEASE));
    std::puts("guarded reads preserve live values and fail closed");
}
