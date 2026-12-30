// Production callbacks and queue decoder on the JS fixture's own memory.
// Reuse the engine, inert hook stubs and the production JS identity reader.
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

static void verify_identity(const Json& labels,const CompiledPlan& plan,const Snapshot& snap,bool closing=false) {
    namespace owned=arkdps::owned_js;
    const auto b=plan_address(labels.at("buff")),m=plan_address(labels.at("modifier"));
    auto* rt=JS_NewRuntime();auto* c=JS_NewContext(rt);
    owned::install(c,nullptr);
    script(c,"function __pid(){return 1;}\n"+file("native_pc/native_event_runtime/bridge.js"));
    const auto section=[](const std::string& src,const char* start,const char* stop) {
        const auto first=src.find(start),last=src.find(stop,first);
        assert(first!=std::string::npos && last!=std::string::npos);
        return src.substr(first,last-first);
    };
    const auto runtime=file("event_probe_runtime.js");
    script(c,"const labels="+labels.dump()+",atomicShieldTotal=false,probeAdapter={"+
        section(file("event_probe_native_pc.js")," captureBuffIdentity("," captureRead(role,read)")+"};\n"+
        section(runtime,"function str(p)","\n")+'\n'+section(runtime,"function fp(p)","\n")+'\n'+
        section(runtime,"function atomicShieldOpeningValid(","function atomicShieldComponentBegin(")+
        file("tests/owned_buff_identity.js"));
    auto verify=[&](const Snapshot& sample,const char* name,bool concurrent=false,Phase phase=Phase::entry) {
        assert(owned::begin(sample.segments.data(),sample.segment_count,sample.fields.data(),sample.field_count,
            sample.bytes.data(),sample.byte_count,state().configurations.roles,1,sample.error,concurrent)==Error::ok);
        owned::bind_hp_observation(&plan,phase,b,sample.checkpoint,0,m);
        script(c,std::string("verifyIdentity('")+name+"',"+(plan.buff_identity_demand?"true":"false")+");");
        owned::end();
        script(c,"checkIdentity(__nativeOwnedBuffIdentity(b.value,m.value)===null,'retired lease');");
    };
    if(closing){
        // v2 defers the actual UTF-16 read to a payment/writeback checkpoint.
        auto copy=std::make_unique<Snapshot>(snap);
        unsigned texts=0;
        for(unsigned i=0;i<copy->segment_count;++i) {
            const auto& s=copy->segments[i];
            if(s.size!=24)continue;
            const std::uint16_t prefix[]{0x6d4b,0,0xd83d,0xde80,0xdc00};
            std::memcpy(copy->bytes.data()+s.offset,prefix,sizeof prefix);++texts;
        }
        assert(texts==1);verify(*copy,"unicode",false,Phase::leave);
        JS_FreeContext(c);JS_FreeRuntime(rt);return;
    }
    verify(snap,"normal");
    verify(snap,"concurrent",true);
    verify(snap,"leave",false,Phase::leave);
    auto changed=std::make_unique<Snapshot>(snap);
    auto replace=[&](std::uintptr_t at,std::uint64_t value) {
        unsigned count=0;
        for(unsigned i=0;i<changed->segment_count;++i) {
            const auto& s=changed->segments[i];
            if(s.address==at && s.size>=8) {
                if(s.size==12)std::memset(changed->bytes.data()+s.offset+8,0,4);
                std::memcpy(changed->bytes.data()+s.offset,&value,8);++count;
            }
        }
        assert(count);
    };
    replace(b+0x18,0);
    replace(b,UINT64_MAX);
    replace(m+0x30,(UINT64_C(20)<<32)+1);
    verify(*changed,"null_source");
    *changed=snap;
    bool found=false;
    for(unsigned i=0;i<changed->field_count;++i) {
        auto& f=changed->fields[i];
        if(f.final_segment<changed->segment_count && changed->segments[f.final_segment].address==b+0x218) {
            f.error=Error::field_unreadable;found=true;
        }
    }
    assert(found);verify(*changed,"unreadable");
    *changed=snap;
    unsigned links=0;
    for(unsigned i=0;i<changed->segment_count;++i){
        auto& s=changed->segments[i];
        // Two disagreeing actor records at the same address are not a
        // usable witness. No v2 field normally repeats this read.
        if(s.address==m+0x10 && s.size==12)s.address=b+0x18;
        if(s.address==b+0x18 && s.size==12)++links;
    }
    assert(links==2);verify(*changed,"conflict");
    JS_FreeContext(c);JS_FreeRuntime(rt);
}

static void verify_source(const CompiledPlan& plan,const Snapshot& snap,Phase phase,
                          std::uintptr_t target,std::uintptr_t m,std::uintptr_t source) {
    namespace owned=arkdps::owned_js;
    const auto& roles=state().configurations.roles;
    std::uintptr_t klass=0,statics=0;
    for(unsigned i=0;i<plan.plan->field_count;++i) {
        const auto& f=plan.plan->fields[i];
        if(f.phase==phase && roles.at(f.role-1)=="total.source_getter")klass=plan.globals[f.root_index];
    }
    assert(klass);
    auto* rt=JS_NewRuntime();auto* c=JS_NewContext(rt);owned::install(c,nullptr);
    script(c,"const m="+std::to_string(m)+",k="+std::to_string(klass)+",s="+std::to_string(source)+";"+R"(
        function verify(valid){
            const bytes=__nativeOwnedSourceReference(m,k);
            if(valid){
                const v=new DataView(bytes);
                if(v.byteLength!==40||v.getUint32(0,true)!==1||v.getUint32(4,true)!==301||
                   v.getBigUint64(8,true)!==BigInt(s)||!v.getBigUint64(16,true)||!v.getBigUint64(24,true)||
                   v.getUint32(32,true)!==301||v.getUint32(36,true)!==0)throw Error("bad reference");
            }else if(bytes!==null)throw Error("unsafe reference");
            if(__nativeOwnedSourceReference(m+8,k)!==null||__nativeOwnedSourceReference(m,k+8)!==null||
               __nativeOwnedStatus()!==0)throw Error("speculation changed status");
        }
    )");
    auto check=[&](const Snapshot& sample,bool valid,bool concurrent=false,unsigned checkpoint=0){
        assert(owned::begin(sample.segments.data(),sample.segment_count,sample.fields.data(),sample.field_count,
            sample.bytes.data(),sample.byte_count,roles,1,sample.error,concurrent)==Error::ok);
        owned::bind_hp_observation(&plan,phase,target,checkpoint,0,m);
        script(c,valid?"verify(true)":"verify(false)");
        owned::end();
        script(c,"if(__nativeOwnedSourceReference(m,k)!==null)throw Error('retired source lease');");
    };
    check(snap,true);check(snap,false,true);check(snap,false,false,1);
    auto changed=std::make_unique<Snapshot>();
    for(unsigned i=0;i<snap.segment_count;++i) {
        const auto& seg=snap.segments[i];
        if(roles.at(seg.role-1)=="total.source_getter"&&seg.address==klass+0xb8&&seg.size==8)
            std::memcpy(&statics,snap.bytes.data()+seg.offset,8);
    }
    assert(statics);
    auto modify=[&](const char* role,std::uintptr_t address,bool nonzero){
        *changed=snap;
        for(unsigned i=0;i<changed->segment_count;++i) {
            const auto& seg=changed->segments[i];
            if(roles.at(seg.role-1)==role&&address>=seg.address&&address-seg.address+8<=seg.size) {
                const std::uint64_t word=nonzero?1:0;
                std::memcpy(changed->bytes.data()+seg.offset+(address-seg.address),&word,8);
                check(*changed,false);return;
            }
        }
        assert(false);
    };
    modify("total.source_getter",statics+0xe8,true);
    modify("total.source_reference",m+8,true);
    modify("total.source_reference",m,false);
    modify("total.source_reference",source+0x10,false);
    modify("total.source_reference",source+0x18,true);
    check(snap,true);
    JS_FreeContext(c);JS_FreeRuntime(rt);
}

static void verify_leaf(Hook& hook,const RecordHeader& a,const std::vector<std::byte>& entry,
                        const RecordHeader& b,std::vector<std::byte> leave){
    auto& r=state();
    assert(plain_buff_edge(a)&&plain_buff_close(a,b));
    for(unsigned i=0;i<16;++i) {
        auto x=b;
        switch(i) {
        case 0:++x.ticket;break;
        case 1:++x.invocation;break;
        case 2:++x.parent;break;
        case 3:++x.hook_id;break;
        case 4:++x.lane;break;
        case 5:++x.thread_birth;break;
        case 6:++x.mode_epoch;++x.scope_mode_epoch;break;
        case 7:++x.args[1];break;
        case 8:++x.activity;break;
        case 9:x.capture_concurrent=true;break;
        case 10:x.publication_request=1;break;
        case 11:x.cold_revision=1;break;
        case 12:x.closed_after=true;break;
        case 13:x.parent_checkpoint_count=1;break;
        case 14:x.error=Error::changed_guard;break;
        case 15:x.field_count=a.field_count;break;
        }
        assert(!plain_buff_close(a,x));
    }
    auto* rt=JS_NewRuntime();auto* c=JS_NewContext(rt);r.context=c;r.runtime=rt;
    arkdps::owned_js::install(c,nullptr);
    auto g=JS_GetGlobalObject(c);function(c,g,"__nativeReplayHealthy",js_replay_healthy,0);
    script(c,"let calls=0,accept=false;function leaf(b,m,tid,mode,clock,clocks,identity){"
        "if(!__nativeReplayHealthy()||!__nativeOwnedLease('"+std::to_string(a.ticket)+"')||"
        "clocks.byteLength!==24||identity.byteLength!==89)throw Error('bad Buff leaf lease');"
        "++calls;return accept;}");
    hook.buff_leaf=JS_GetPropertyStr(c,g,"leaf");
    const auto run=[&] {
        const auto ticket=r.processed_ticket;
        const bool result=replay_buff_leaf(hook,entry.data(),a,leave.data(),b);
        assert(!r.replay_active&&!arkdps::owned_js::binding().active&&r.processed_ticket==ticket);
        return result;
    };
    assert(!run());
    script(c,"accept=true;");
    assert(run());
    ++r.capture_mode_epoch;assert(!run());--r.capture_mode_epoch;
    // Even two internally stable brackets cannot be fused across a clock change.
    assert(b.byte_count==24);
    leave[leave.size()-12]^=std::byte{1};assert(!run());
    leave[leave.size()-24]^=std::byte{1};assert(!run());
    script(c,"if(calls!==2)throw Error('unexpected Buff callback');");
    JS_FreeValue(c,hook.buff_leaf);hook.buff_leaf=JS_UNDEFINED;
    JS_FreeValue(c,g);JS_FreeContext(c);JS_FreeRuntime(rt);r.context=nullptr;r.runtime=nullptr;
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
    std::uint64_t cursor=0,wire=0,ordered=0;
    const Snapshot* decoded=nullptr;
    auto pop=[&](Hook& h,Phase phase) {
        const auto ready=r.lanes->next_ready(++cursor);
        wire=lane->submitted.bytes.load()-lane->consumed.bytes.load();
        std::size_t size=0;
        assert(ready && pop_replay_record(*ready,size));
        assert(lane->consumed.bytes==lane->submitted.bytes);
        const auto header=decode_replay_record_header(r.consume_buffer.data(),size,cursor);
        assert(header.hook_id==h.timing_id && header.phase==phase && !header.descriptor_version);
        assert(((&h==&buff && compact)||&h==&apply) ? wire<size : wire==size);
        const auto& source=lane->snapshot;
        decoded=&source;
        if(!source.field_count && source.read_count) {
            assert(r.replay_reads && !source.segment_count && !header.publication_request);
            assert(wire==sizeof header+header.parent_checkpoint_count*sizeof(ParentCheckpoint)+source.byte_count);
            decoded=r.replay_reads.get();
            assert(source.read_count==decoded->read_count && source.read_bytes==decoded->read_bytes);
            ++ordered;
        }
        const auto& snap=*decoded;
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
    if(apply.capture_plan.plan->projection_count==2)
        verify_source(apply.capture_plan,*decoded,Phase::entry,label("target"),mod,label("source"));
    const auto opening=enter(buff,actor,mod);
    const auto full=opening.field_count;
    const auto bytes_for=[&](const RecordHeader& h){
        const auto size=sizeof h+h.segment_count*sizeof(Segment)+h.field_count*sizeof(FieldState)+h.byte_count;
        return std::vector<std::byte>(r.consume_buffer.data(),r.consume_buffer.data()+size);
    };
    const auto first=bytes_for(opening);
    assert((decoded==r.replay_reads.get())==compact);
    verify_identity(world.at("labels"),buff.capture_plan,*decoded);
    const auto entry=wire;
    const auto closing=leave(buff);
    const auto narrow=closing.field_count;
    if(compact)verify_leaf(buff,opening,first,closing,bytes_for(closing));
    const auto ordinary=entry+wire;
    assert(full==14 && narrow==(compact?2u:21u));
    enter(buff,actor,mod);
    std::array<std::uintptr_t,32> node{},snapshot{};
    node[3]=1;snapshot[2]=actor;
    std::memcpy(snapshot.data()+4,reinterpret_cast<void*>(mod),0x98);
    enter(execute,reinterpret_cast<std::uintptr_t>(node.data()),label("blackboard"),
          reinterpret_cast<std::uintptr_t>(snapshot.data()));
    leave(execute);
    assert(leave(buff).field_count==21);
    verify_identity(world.at("labels"),buff.capture_plan,*decoded,true);
    leave(apply);
    if(apply.capture_plan.plan->projection_count==2)
        verify_source(apply.capture_plan,*decoded,Phase::leave,label("target"),mod,label("source"));

    // A real request arriving inside nested Buff callbacks belongs to the root.
    assert(enter(buff,actor,mod).field_count==(compact?2u:full));
    enter(buff,actor,mod);
    r.lanes->minimum_publication_ticket=cursor+1;
    r.lanes->pending_publication=19;
    const auto child=leave(buff);
    assert(!child.publication_request && !r.lanes->publication_claim && child.field_count==narrow);
    const auto root=leave(buff);
    assert(root.publication_request==19 && root.publication_captured && root.closed_after);
    assert(root.field_count>full && r.lanes->publication_claim==19 && r.lanes->publication_attempts==1);
    assert(!r.active && !lane->depth && !r.lanes->failure && cursor==r.lanes->reserved);
    std::cout<<Json{{"compact",compact},{"edges",cursor},{"ordered",ordered},{"full",full},{"ordinary",ordinary},
                    {"publication",wire},{"publication_fields",root.field_count}}.dump()<<'\n';
}
