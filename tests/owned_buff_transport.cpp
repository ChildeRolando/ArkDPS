// Production callbacks and queue decoder on the JS fixture's own memory.
// Reuse the engine and inert hook stubs. The game and JS reducer are absent.
#define main unused_support_gate_main
#include "native_support_gate_engine.cpp"
#undef main
#ifdef NDEBUG
#error This fixture needs assertions
#endif

// Padding is unspecified after descriptor expansion. Compare every member.
static auto key(const Segment& s) {
    return std::tie(s.address,s.field_id,s.role,s.offset,s.size,s.guard_id,s.checkpoint);
}
static auto key(const FieldState& f) {
    return std::tie(f.id,f.role,f.error,f.final_segment,f.attempted_address,f.attempted_size,
                    f.checkpoint,f.segment_begin,f.segment_end,f.guard_id,f.guard,f.required);
}
template<class T> static void compare(const std::byte*& data,const T* original,unsigned count) {
    for(unsigned i=0;i<count;++i,data+=sizeof(T)) {
        T decoded;
        std::memcpy(&decoded,data,sizeof decoded);
        assert(key(decoded)==key(original[i]));
    }
}

int main(int argc,char** argv) {
    assert(argc==3 || (argc==4 && std::string(argv[3])=="compat"));
    const auto world=Json::parse(file(argv[1]));
    auto* heap=reinterpret_cast<void*>(world.at("heap").at("base").get<std::uintptr_t>());
    const auto bytes=world.at("heap").at("bytes").get<std::size_t>();
    assert(heap && bytes<=64*1024*1024);
    assert(VirtualAlloc(heap,bytes,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE)==heap);
    assert(std::ifstream(argv[2],std::ios::binary).read(static_cast<char*>(heap),bytes));
    auto& r=state();
    auto hook=[&](const char* name)->Hook& {
        for(const auto& item:world.at("hooks"))if(item.at("name")==name) {
            auto plan=item.at("plan");
            if(argc==4)plan.erase("buff_identity_demand"); // Same fields, no opt-in.
            auto h=std::make_unique<Hook>();
            h->timing_id=static_cast<unsigned>(r.hooks.size());
            h->original=h.get();
            h->capture_plan=compile_plan(plan,plan_address(plan.at("address")));
            r.configurations.intern(h->capture_plan);
            r.hooks.push_back(std::move(h));
            return *r.hooks.back();
        }
        throw std::runtime_error(name);
    };
    auto& apply=hook("Entity.ApplyModifier");
    auto& buff=hook("Buff.OnTakeDamage");
    auto& execute=hook("BlockDamage.Execute");
    const bool compact=buff.capture_plan.buff_identity_demand;
    assert(!buff.capture_plan.modifier_profile && buff.capture_plan.compact_descriptors()==compact);
    r.configurations.publish(world.at("scope"),false);
    r.configurations.publish(world.at("publication"),true);
    CaptureLanes::Config config;
    config.lane_queue={32,512*1024};config.spill={32,512*1024};
    r.lanes=std::make_unique<CaptureLanes>(config);
    r.lanes->enabled=true;
    auto* lane=r.lanes->current();
    assert(lane);
    std::uint64_t cursor=0,wire=0;
    auto pop=[&](Hook& h,Phase phase) {
        const auto ready=r.lanes->next_ready(++cursor);
        wire=lane->submitted.bytes.load()-lane->consumed.bytes.load();
        std::size_t size=0;
        assert(ready && pop_replay_record(*ready,size));
        assert(lane->consumed.bytes==lane->submitted.bytes);
        const auto header=decode_replay_record_header(r.consume_buffer.data(),size,cursor);
        assert(header.hook_id==h.timing_id && header.phase==phase && !header.descriptor_version);
        assert(((&h==&buff && compact)||&h==&apply) ? wire<size : wire==size);
        const auto& snap=lane->snapshot;
        assert(header.error==Error::ok && header.field_count==snap.field_count &&
               header.segment_count==snap.segment_count && header.byte_count==snap.byte_count);
        const std::byte* data=r.consume_buffer.data()+sizeof header;
        const auto parents=header.parent_checkpoint_count*sizeof(ParentCheckpoint);
        assert(!std::memcmp(data,lane->parent_checkpoints.data(),parents));
        data+=parents;
        compare(data,snap.segments.data(),snap.segment_count);
        compare(data,snap.fields.data(),snap.field_count);
        assert(!std::memcmp(data,snap.bytes.data(),snap.byte_count));
        return header;
    };
    auto enter=[&](Hook& h,std::uintptr_t a,std::uintptr_t b,std::uintptr_t snapshot=0) {
        std::uintptr_t ret=0x1234;
        EntryFrame frame{};
        frame.stack=reinterpret_cast<std::uintptr_t>(&ret);
        frame.rcx=a;frame.rdx=b;frame.r9=snapshot;
        assert(arkdps_on_enter(&h,&frame)==h.original && frame.return_target==1);
        return pop(h,Phase::entry);
    };
    auto leave=[&](Hook& h) {
        ReturnFrame frame{};
        assert(!arkdps_on_leave(&frame,1));
        return pop(h,Phase::leave);
    };
    const auto label=[&](const char* name){return plan_address(world.at("labels").at(name));};
    const auto actor=label("buff"),mod=label("modifier");
    enter(apply,label("target"),mod);
    const auto full=enter(buff,actor,mod).field_count;
    const auto entry=wire;
    const auto narrow=leave(buff).field_count;
    const auto ordinary=entry+wire;
    assert(full>2 && narrow==(compact?2:full));
    enter(buff,actor,mod);
    std::array<std::uintptr_t,32> node{},snapshot{};
    node[3]=1;snapshot[2]=actor;
    std::memcpy(snapshot.data()+4,reinterpret_cast<void*>(mod),0x98);
    enter(execute,reinterpret_cast<std::uintptr_t>(node.data()),label("blackboard"),
          reinterpret_cast<std::uintptr_t>(snapshot.data()));
    leave(execute);
    assert(leave(buff).field_count==full);
    leave(apply);

    // A real request arriving inside nested Buff callbacks belongs to the root.
    assert(enter(buff,actor,mod).field_count==narrow);
    enter(buff,actor,mod);
    r.lanes->minimum_publication_ticket=cursor+1;
    r.lanes->pending_publication=19;
    const auto child=leave(buff);
    assert(!child.publication_request && !r.lanes->publication_claim && child.field_count==narrow);
    const auto root=leave(buff);
    assert(root.publication_request==19 && root.publication_captured && root.closed_after);
    assert(root.field_count>full && r.lanes->publication_claim==19 && r.lanes->publication_attempts==1);
    assert(!r.active && !lane->depth && !r.lanes->failure && cursor==r.lanes->reserved);
    std::cout<<Json{{"compact",compact},{"edges",cursor},{"full",full},{"ordinary",ordinary},
                    {"publication",wire},{"publication_fields",root.field_count}}.dump()<<'\n';
}
