// Includes a generated, hash-bound copy of the existing owned actual-engine
// harness with its main renamed. Production engine/native_capture are unmodified.
#include "capture-demand-engine-base.inc"
struct DemandWrite{std::uintptr_t at;std::uint64_t value;unsigned size;};
struct DemandStep{unsigned hook;bool leave;std::array<std::uint64_t,16> args{};std::uint64_t result=0;std::vector<DemandWrite> writes;};
struct DemandTiming{std::uint64_t samples=0,callback=0,capture=0,rpm=0,enqueuing=0,read_calls=0;};
struct DemandReadTiming{bool sampled=false;std::uint64_t ticks=0,reads=0;};
static bool demand_timed_read(void* user,std::uintptr_t at,void* out,std::size_t bytes)noexcept{
 auto& p=*static_cast<DemandReadTiming*>(user);if(!p.sampled)return capture_read(nullptr,at,out,bytes);
 const auto begin=ticks_now();const bool ok=capture_read(nullptr,at,out,bytes);p.ticks+=ticks_now()-begin;++p.reads;return ok;
}
static std::vector<std::vector<DemandStep>> demand_routes;
static std::string demand_input_path;
template<class T> static auto leaf_count(const T& r,int)->decltype(r.buff_leaf_pairs){return r.buff_leaf_pairs;}
template<class T> static std::uint64_t leaf_count(const T&,...){return 0;}
// Keep a single driver for the old runtime and the measured candidate.
template<class T> static auto work_report(const T& r,int)->decltype(r.replay_work.report()){
 return r.replay_work.report();
}
template<class T> static J work_report(const T&,...){return nullptr;}
template<class T> static auto add_snapshot_fields(J& row,const T& value,int)->decltype(void(value.snapshots)){
 row["snapshots"]=value.snapshots;
 row["snapshot_ticks"]=value.snapshot_ticks;
}
template<class T> static void add_snapshot_fields(J&,const T&,...){}
template<class T> static auto add_query_cost(J& row,const T& value,int)->decltype(void(value.query_count)){
 row["query_count"]=value.query_count;row["query_pages"]=value.query_pages;
 row["query_accepted"]=value.query_accepted;row["query_qpc"]=value.query_qpc;
}
template<class T> static void add_query_cost(J&,const T&,...){}
template<class T> static auto read_cost(T& timing,unsigned lane,unsigned hook,bool leave,std::uint64_t generation,int)
    ->decltype(timing.system_cell(lane,hook,leave),J{}){
 const auto cost=timing.system_cell(lane,hook,leave).snapshot(generation);
 if(!cost)return nullptr;
 J row{{"callback_count",cost->callback_count},{"read_count",cost->read_count},
       {"read_qpc",cost->read_qpc},{"snapshot_qpc",cost->snapshot_qpc}};
 add_query_cost(row,*cost,0);
 return row;
}
template<class T> static J read_cost(T&,unsigned,unsigned,bool,std::uint64_t,...){return nullptr;}
template<class T> static auto bind_leaf(T& h,JSContext* c,int)->decltype(h.bind_buff_leaf(c)){h.bind_buff_leaf(c);}
template<class T> static void bind_leaf(T&,JSContext*,...){}
static JSValue demand_configure(JSContext* c,JSValueConst,int n,JSValueConst* args){return guarded(c,[&]{
 if(n!=4||!fixture_configured)throw std::runtime_error("damage setup arity");auto j=J::parse(string(c,args[0]));auto& r=state();
 if(!demand_input_path.empty())std::ofstream(demand_input_path)<<J{{"routes",j.at("routes")},{"ranges",j.at("ranges")}}.dump();
 regions.clear();for(const auto& v:j.at("ranges")){Region part;part.address=plan_address(v.at("address"));for(const auto& b:v.at("bytes"))part.data.push_back(std::byte(b.get<unsigned>()));regions.push_back(std::move(part));}
 const auto first=regions.front().address&~std::uintptr_t(65535),last=(regions.back().address+regions.back().data.size()+65535)&~std::uintptr_t(65535);
 if(first<65536||last<=first||last-first>64*1024*1024)throw std::runtime_error("damage owned mapping bounds");
 if(VirtualAlloc(reinterpret_cast<void*>(first),last-first,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE)!=reinterpret_cast<void*>(first))throw std::runtime_error("damage fixed owned mapping unavailable");
 for(const auto& part:regions)std::memcpy(reinterpret_cast<void*>(part.address),part.data.data(),part.data.size());
 for(unsigned i=0;i<j.at("plans").size();++i){const auto& p=j.at("plans")[i];auto h=std::make_unique<Hook>();h->capture_plan=compile_plan(p,plan_address(p.at("address")));r.configurations.intern(h->capture_plan);h->callbacks=JS_GetPropertyUint32(c,args[1],i);bind_leaf(*h,c,0);h->timing_name=p.at("name");h->timing_id=static_cast<unsigned>(r.hooks.size());r.hooks.push_back(std::move(h));}
 for(const auto& route:j.at("routes")){std::vector<DemandStep> steps;for(const auto& v:route){DemandStep s{};s.hook=v.at("hook").get<unsigned>()+1;s.leave=v.at("edge")=="leave";if(v.contains("args"))for(unsigned i=0;i<v.at("args").size();++i)s.args[i]=plan_address(v.at("args")[i]);if(v.contains("return_value"))s.result=plan_address(v.at("return_value"));for(const auto& w:v.value("writes",J::array()))s.writes.push_back({plan_address(w.at("address")),plan_address(w.at("value")),w.at("bytes").get<unsigned>()});steps.push_back(s);}demand_routes.push_back(std::move(steps));}
 auto g=JS_GetGlobalObject(c);r.replay_dispatch=JS_GetPropertyStr(c,g,"__arkdpsReplayDispatch");r.replay_batch=JS_GetPropertyStr(c,g,"__arkdpsReplayBatch");r.materialization_count=JS_GetPropertyStr(c,g,"__arkdpsReplayMaterializationCount");r.publication_publish=JS_GetPropertyStr(c,g,"__arkdpsPublishClosedRecord");JS_FreeValue(c,g);r.prefix_projection=JS_DupValue(c,args[2]);r.graph_retire=JS_DupValue(c,args[3]);r.initialized=true;
 return JS_UNDEFINED;
});}
static JSValue demand_run(JSContext* c,JSValueConst,int n,JSValueConst* args){return guarded(c,[&]{
 if(n!=1)throw std::runtime_error("damage run arity");const auto options=J::parse(string(c,args[0]));auto& r=state();
 const unsigned count=options.at("count").get<unsigned>(),rate=options.value("rate",0u),pause_at=options.value("pause_at_ms",1000u),pause_ms=options.value("pause_ms",0u),pub_every=options.value("pub_every",100u);
 const bool profile=options.value("profile",false);std::vector<std::array<DemandTiming,2>> timings(r.hooks.size());std::uint32_t random=0x9e3779b9;std::uint64_t drain_ticks=0,drain_calls=0,drain_busy_ticks=0,drain_idle_ticks=0;
 if(!count||count>1000000||rate>30000||pause_ms>7000||!pub_every)throw std::runtime_error("damage workload bounds");
 const auto burst=options.value("burst_rate",0u),burst_ms=options.value("burst_ms",0u);
 const auto burst_at=std::uint64_t(rate)*pause_at/1000,burst_count=std::uint64_t(burst)*burst_ms/1000;
 if(burst || burst_ms) {
    if(!rate || burst<rate || burst>30000 || !burst_count || burst_at+burst_count>=count)
        throw std::runtime_error("invalid burst window");
 }
 const auto offset_ns=[&](std::uint64_t cycle) {
    if(!burst || cycle<burst_at)return cycle*1000000000/rate;
    const auto extra=cycle-burst_at;
    return burst_at*1000000000/rate+(std::min)(extra,burst_count)*1000000000/burst+
        (extra>burst_count?(extra-burst_count)*1000000000/rate:0);
 };
 std::uint64_t burst_start_bytes=0,burst_end_bytes=0;
 double burst_start_ms=0,burst_end_ms=0;
 // One final publication by default. With periodic requests the producer
 // never waits for replay. A busy tick cannot supersede an in-flight mark.
 const bool callbacks=options.value("callbacks",false);
 const bool measure_callbacks=callbacks&&options.value("measure_callbacks",false);
 const bool periodic=callbacks && pub_every<count;
 const bool worker_marks=options.value("worker_marks",false);
 // Optional logical-tick workload. Only the producer pace changes. The
 // independent mark deadlines and every route, including empty HP, stay put.
 struct Tick {
     unsigned hits=0;
     std::uint64_t edges=0, callback_ticks=0;
     double start_ms=0, finish_ms=0;
 };
 std::vector<Tick> ticks;
 std::uint64_t tick_ns=0;
 // Keep this timer private to the fixture. A coarse sleep_until on Windows
 // can return before the requested tick or bunch several slots together.
 struct TickTimer {
     HANDLE handle=nullptr;
     ~TickTimer(){if(handle)CloseHandle(handle);}
     void wait(std::chrono::steady_clock::time_point deadline) {
         for(;;) {
             const auto remaining=deadline-std::chrono::steady_clock::now();
             if(remaining<=std::chrono::steady_clock::duration::zero())return;
             LARGE_INTEGER due{};
             due.QuadPart=-(std::chrono::duration_cast<std::chrono::nanoseconds>(remaining).count()+99)/100;
             if(!SetWaitableTimer(handle,&due,0,nullptr,nullptr,FALSE)
                 || WaitForSingleObject(handle,85000)!=WAIT_OBJECT_0)
                 throw std::runtime_error("logical tick timer failed");
         }
     }
 } timer;
 if(options.contains("tick_hits")) {
     const auto& hits=options.at("tick_hits");
     if(!measure_callbacks || !worker_marks || !rate || count>80u*rate || burst || burst_ms ||
             !hits.is_array() || hits.empty() || hits.size()>4096)
         throw std::runtime_error("invalid logical tick workload");
     unsigned remaining=count;
     for(const auto& amount:hits) {
         if(!amount.is_number_unsigned() || amount.get<std::uint64_t>()>remaining)
             throw std::runtime_error("invalid logical tick count");
         auto& tick=ticks.emplace_back();
         tick.hits=amount.get<unsigned>();
         remaining-=tick.hits;
     }
     if(remaining)throw std::runtime_error("incomplete logical tick schedule");
     tick_ns=offset_ns(count)/ticks.size();
     timer.handle=CreateWaitableTimerExW(nullptr,nullptr,CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
                                         TIMER_MODIFY_STATE | SYNCHRONIZE);
     if(!timer.handle)throw std::runtime_error("high resolution logical tick timer unavailable");
 }
 const auto cold_every=options.value("cold_every",0u);
 if(cold_every&&!worker_marks)throw std::runtime_error("cold schedule requires worker marks");
 if(worker_marks&&(!periodic||!options.value("deliver",false)))throw std::runtime_error("worker marks require periodic delivery");
 if(callbacks) {
    if(profile || (periodic && (!rate || !r.sampling_plan)))
        throw std::runtime_error("actual callbacks require no profiling and periodic mode needs pacing and sampling");
    timing_state.enabled.store(options.value("runtime_timing",false));
    r.lanes->enabled.store(true);
 }
 std::atomic<bool> done{false},release{false},abort{false};std::atomic<Lane*> used{nullptr};std::string producer_error;
 std::uint64_t reads=0,read_bytes=0,abi_reads=0,packed_bytes=0,cycles=0,edges=0,peak_lag=0;double produce_ms=0,catchup=-1;
 const auto first=r.lanes->reserved.load();const auto started=std::chrono::steady_clock::now();
 const auto elapsed_ms=[&]{return std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();};
 // Only the producer posts a request. The worker clears outstanding after
 // recording the verified ticket and sequence, transferring the slot back.
 std::atomic<std::uint64_t> outstanding{0};
 unsigned requested_cycle=0,skipped_busy=0;
 double requested_ms=0;
 bool final_busy=false;
 J publications=J::array();
 const auto observe_publication=[&]{
    const auto ticket=outstanding.load();
    if(!ticket || r.published_ticket<ticket)return;
    if(r.published_ticket!=ticket || r.published_ticket>r.closed_ticket || r.closed_ticket>r.processed_ticket
            || r.lanes->pending_publication.load() || (!worker_marks&&r.lanes->publication_claim.load()))
        throw std::runtime_error("publication did not close its exact requested prefix");
    publications.push_back({{"cycle",requested_cycle},{"ticket",ticket},{"sequence",r.published_sequence},
                            {"requested_ms",requested_ms},{"observed_ms",elapsed_ms()}});
    if(options.value("deliver",false)){
        auto global=JS_GetGlobalObject(c);
        auto deliver=JS_GetPropertyStr(c,global,"__ownedDemandDeliver");
        JS_FreeValue(c,global);
        if(!JS_IsFunction(c,deliver))throw std::runtime_error("missing delivery driver");
        JSValue argument=JS_NewFloat64(c,static_cast<double>(r.published_sequence));
        if(r.replay_active)throw std::runtime_error("overlapping delivery");
        r.replay_active=true;
        const auto reply=JS_Call(c,deliver,JS_UNDEFINED,1,&argument);
        r.replay_active=false;
        JS_FreeValue(c,deliver);JS_FreeValue(c,argument);
        if(JS_IsException(reply))throw std::runtime_error("owned delivery failed: "+exception(c));
        JS_FreeValue(c,reply);
        publications.back()["ack_ms"]=elapsed_ms();
    }
    outstanding.store(0);
 };
 // Independent host clock. Exercise the production mark loop while the
 // producer continues. No preselected ticket or artificial producer claim.
 const auto worker_mark=[&](unsigned tick){
    requested_cycle=tick;
    requested_ms=elapsed_ms();
    const auto attempts=r.sampling_attempts;
    const auto cold=r.sampling_cold_work.attempts;
    const bool force=cold_every && (publications.size()+1)%cold_every==0;
    if(force)require_cold_publication(r.cold_publication_request,r.lanes->request_serial.load()+1);
    J command={{"operation","mark"},{"sampling","fresh"}};
    for(unsigned retries=0;retries<64;++retries) {
        const auto reply=J::parse(arkdps::request_on_worker(command.dump()));
        if(reply.value("retry",false)) {
            command["sample_request"]=reply.at("native_sample_request");
            continue;
        }
        const auto& point=reply.at("native_publication");
        if(!r.published_ticket || point.at("closed_ticket")!=std::to_string(r.published_ticket)
                || point.at("token")!=r.completed_sample_token || point.at("sequence")!=r.published_sequence)
            throw std::runtime_error("worker mark did not certify current prefix");
        outstanding.store(r.published_ticket);
        observe_publication();
        publications.back()["retries"]=retries;
        publications.back()["independent"]=point.value("kind","")=="sampling_checkpoint";
        publications.back()["attempts"]=r.sampling_attempts-attempts;
        publications.back()["forced_cold"]=force;
        publications.back()["cold_attempts"]=r.sampling_cold_work.attempts-cold;
        publications.back()["journal_token"]=point.at("token");
        return;
    }
    throw std::runtime_error("worker mark failed to converge");
 };
 auto produce=[&]{auto* lane=r.lanes->current();used.store(lane);try{if(!lane)throw std::runtime_error("damage lane missing");
 unsigned through=0,position=0;
 std::uint64_t charged=0;
 for(unsigned cycle=0;cycle<count&&!abort.load()&&!r.lanes->failure.load();++cycle){
  if(!ticks.empty()) {
      if(cycle==through) {
          while(!ticks.at(position).hits)++position;
          auto& tick=ticks[position];
          through+=tick.hits;
          timer.wait(started+std::chrono::nanoseconds(tick_ns*position));
          tick.start_ms=elapsed_ms();tick.edges=edges;tick.callback_ticks=charged;
      }
  } else if(rate)std::this_thread::sleep_until(started+std::chrono::nanoseconds(offset_ns(cycle)));
  if(burst && (cycle==burst_at || cycle==burst_at+burst_count)) {
     const auto ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();
     const auto bytes=lane->submitted.bytes.load();
     if(cycle==burst_at){burst_start_ms=ms;burst_start_bytes=bytes;}
     else {burst_end_ms=ms;burst_end_bytes=bytes;}
  }
  const auto route_count=options.value("route_count",5u);if(!route_count||route_count>demand_routes.size())throw std::runtime_error("damage route count");
  const auto& route=demand_routes.at(options.value("route",-1)<0?cycle%route_count:options.at("route").get<unsigned>());
  for(unsigned index=0;index<route.size();++index){const auto& step=route[index];auto& hook=*r.hooks.at(step.hook);
   bool sampled=false;if(profile){random^=random<<13;random^=random>>17;random^=random<<5;sampled=(random&127u)==0;}const auto callback_begin=sampled?ticks_now():0;
   for(const auto& w:step.writes){if(!region(w.at,w.size)||!w.size||w.size>8)throw std::runtime_error("damage write outside owned range");std::memcpy(reinterpret_cast<void*>(w.at),&w.value,w.size);}
   if(callbacks) {
    if(step.leave) {
        if(!lane->depth || lane->calls[lane->depth-1].hook!=&hook)throw std::runtime_error("actual callback topology");
        if(!worker_marks && index+1==route.size() && (cycle+1==count || (periodic && (cycle+1)%pub_every==0))) {
            if(lane->depth!=1)throw std::runtime_error("final callback is not a root");
            if(outstanding.load()) {
                ++skipped_busy;
                final_busy=cycle+1==count;
            } else {
                const auto ticket=r.lanes->reserved.load()+1;
                requested_cycle=cycle+1;
                requested_ms=elapsed_ms();
                outstanding.store(ticket);
                r.lanes->minimum_publication_ticket.store(ticket);
                r.lanes->publication_attempts.store(0);
                r.lanes->pending_publication.store(ticket);
            }
        }
        ReturnFrame frame{};frame.rax=step.result;
        const auto start=measure_callbacks?ticks_now():0;
        arkdps_on_leave(&frame,1);
        if(measure_callbacks){const auto duration=ticks_now()-start;auto& t=timings[step.hook][1];++t.samples;t.callback+=duration;charged+=duration;}
    } else {
        std::array<std::uint64_t,17> stack{};
        stack[0]=0x1234;
        std::copy(step.args.begin()+4,step.args.end(),stack.begin()+5);
        EntryFrame frame{};
        frame.stack=reinterpret_cast<std::uintptr_t>(stack.data());
        frame.rcx=step.args[0];frame.rdx=step.args[1];frame.r8=step.args[2];frame.r9=step.args[3];
        const auto start=measure_callbacks?ticks_now():0;
        arkdps_on_enter(&hook,&frame);
        if(measure_callbacks){const auto duration=ticks_now()-start;auto& t=timings[step.hook][0];++t.samples;t.callback+=duration;charged+=duration;}
        if(frame.return_target!=1)throw std::runtime_error("actual entry not admitted");
    }
    if(r.lanes->failure.load())throw std::runtime_error("actual callback failure");
    ++edges;
    continue;
   }
   InvocationState* call=nullptr;
   if(!step.leave){const auto mode=pin_mode_entry(r.active,r.activity_generation,r.capture_mode_epoch);if(lane->depth>=invocation_depth)throw std::runtime_error("damage nesting budget");call=&lane->calls[lane->depth];*call={};call->hook=&hook;call->mode_epoch=mode;call->configuration=r.configurations.pin(mode);call->apply_modifier=hook.capture_plan.apply_modifier;call->buff_damage=hook.capture_plan.buff_damage;call->id=r.lanes->reserved.fetch_add(1)+1;call->parent=lane->depth?lane->calls[lane->depth-1].id:0;call->context.args=step.args;call->context.args_valid=hook.capture_plan.plan->arg_mask;call->context.entry_refs=step.args;call->context.entry_valid=call->context.args_valid;call->context.globals=hook.capture_plan.globals;call->context.globals_valid=hook.capture_plan.globals_valid;
    const std::uintptr_t own_return=0x1234;if(!capture_read(nullptr,reinterpret_cast<std::uintptr_t>(&own_return),&call->return_address,8))throw std::runtime_error("owned ABI return read");++abi_reads;
    for(unsigned arg=4;arg<hook.capture_plan.plan->arg_count;++arg)if(hook.capture_plan.plan->arg_mask&(1u<<arg)){if(!capture_read(nullptr,reinterpret_cast<std::uintptr_t>(&step.args[arg]),&call->context.args[arg],8))throw std::runtime_error("owned ABI argument read");++abi_reads;}
    call->context.entry_refs=call->context.args;
    for(unsigned p=lane->depth;p>0;--p)if(lane->calls[p-1].buff_damage){call->context.parent_refs[0]=lane->calls[p-1].context.args[0];call->context.parent_valid|=1;break;}++lane->depth;
   }else{if(!lane->depth)throw std::runtime_error("damage leave without entry");call=&lane->calls[lane->depth-1];if(call->hook!=&hook)throw std::runtime_error("damage hook topology");call->context.return_value=step.result;call->context.return_valid=true;}
   RecordHeader h{};h.ticket=step.leave?r.lanes->reserved.fetch_add(1)+1:call->id;h.invocation=call->id;h.parent=call->parent;h.mode_epoch=call->mode_epoch;h.scope_mode_epoch=r.capture_mode_epoch.load();h.phase=step.leave?Phase::leave:Phase::entry;h.args=call->context.args;h.arg_mask=call->context.args_valid;h.return_value=step.result;h.return_address=0x1234;h.hook_id=step.hook;h.depth=lane->depth;h.thread_id=lane->owner.load();h.thread_birth=lane->birth.load();for(unsigned i=0;i<lane_count;++i)if(r.lanes->lanes[i].get()==lane)h.lane=i;
   h.active=r.active.load();h.activity_begin=r.activity_generation.load();h.activity=h.activity_begin;h.captured_qpc=profile?ticks_now():0;
   if(step.leave&&lane->depth==1&&index+1==route.size()&&((cycle+1)%pub_every==0||cycle+1==count))h.publication_request=h.ticket;
   DemandReadTiming read_profile{sampled,0,0};const auto capture_begin=sampled?ticks_now():0;
   capture_scope_point(hook.capture_plan,h.phase,call->context,call->configuration,profile?demand_timed_read:capture_read,profile?&read_profile:nullptr,lane->snapshot,h,lane);
   const auto capture_end=sampled?ticks_now():0;
   if(lane->snapshot.error!=Error::ok)throw std::runtime_error("damage capture error "+std::to_string(unsigned(lane->snapshot.error)));
   if(!step.leave)save_entry_roots(hook.capture_plan,lane->snapshot,call->context);
   reads+=lane->snapshot.read_count;read_bytes+=lane->snapshot.read_bytes;packed_bytes+=sizeof(h)+h.parent_checkpoint_count*sizeof(ParentCheckpoint)+lane->snapshot.segment_count*sizeof(Segment)+lane->snapshot.field_count*sizeof(FieldState)+lane->snapshot.byte_count;
   if(step.leave){h.activity=r.activity_generation.fetch_add(1)+1;h.active_after=r.active.fetch_sub(1)-1;h.closed_after=!h.active_after&&h.activity==h.activity_begin+1;h.capture_concurrent=leave_capture_concurrent(h.active,h.depth,h.activity_begin,h.activity,h.active_after);}else h.capture_concurrent=entry_capture_concurrent(h.active,h.depth,h.activity_begin,r.activity_generation.load(),r.active.load());
   const auto queue_begin=sampled?ticks_now():0;
   if(!r.lanes->publish(*lane,h))throw std::runtime_error("damage queue_full");++edges;if(step.leave)--lane->depth;
   if(sampled){const auto end=ticks_now();auto& t=timings.at(step.hook)[step.leave?1:0];++t.samples;t.callback+=end-callback_begin;t.capture+=capture_end-capture_begin;t.rpm+=read_profile.ticks;t.read_calls+=read_profile.reads;t.enqueuing+=end-queue_begin;}
  }++cycles;
  if(!ticks.empty() && through==cycles) {
      auto& tick=ticks[position++];
      tick.finish_ms=elapsed_ms();
      tick.edges=edges-tick.edges;
      tick.callback_ticks=charged-tick.callback_ticks;
  }
 }
 // Preserve the requested duration and mark opportunities during silent tails.
 if(!ticks.empty() && cycles==count)
     timer.wait(started+std::chrono::nanoseconds(offset_ns(count)));
 }catch(const std::exception& e){producer_error=e.what();}produce_ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();done.store(true);while(!release.load())std::this_thread::yield();};
 std::thread producer(produce);J samples=J::array();double next=0;bool paused_once=false;
 unsigned next_tick=pub_every;
 try{while(!done.load()||r.processed_ticket<r.lanes->reserved.load()){
  const auto ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();if(ms>90000){abort.store(true);break;}
  const bool paused=pause_ms&&ms>=pause_at&&ms<pause_at+pause_ms;if(paused){paused_once=true;std::this_thread::sleep_for(std::chrono::milliseconds(1));}else{const auto begin=profile?ticks_now():0,processed_before=r.processed_ticket;drain_captures();if(profile){const auto elapsed=ticks_now()-begin;drain_ticks+=elapsed;++drain_calls;if(r.processed_ticket>processed_before)drain_busy_ticks+=elapsed;else drain_idle_ticks+=elapsed;}}
  if(worker_marks) {
    if(!paused && next_tick<count && ms>=offset_ns(next_tick)/1e6 && r.lanes->reserved.load()>first) {
        worker_mark(next_tick);
        next_tick+=pub_every;
        const auto now=elapsed_ms();
        while(next_tick<count && now>=offset_ns(next_tick)/1e6){next_tick+=pub_every;++skipped_busy;}
    }
  } else if(callbacks)observe_publication();
  const auto raw=r.lanes->reserved.load();peak_lag=(std::max)(peak_lag,raw-r.processed_ticket);const auto after_ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count();if(paused_once&&after_ms>=pause_at+pause_ms&&catchup<0&&raw==r.processed_ticket)catchup=after_ms-pause_at-pause_ms;
  if(ms>=next){samples.push_back({{"ms",ms},{"raw",raw},{"processed",r.processed_ticket},{"closed",r.closed_ticket},{"published",r.published_ticket}});next=ms+50;}
  if(r.lanes->failure.load()||!r.fatal.empty()){abort.store(true);break;}if(!paused&&raw==r.processed_ticket)std::this_thread::yield();
 }
 // Keep the lane owner alive through the final worker poll. A dead owner's
 // lane can be retired (including metrics) by the ordinary housekeeping.
 if(worker_marks&&done.load()&&!r.lanes->failure.load()&&r.fatal.empty()&&producer_error.empty()) {
    while(next_tick<count){next_tick+=pub_every;++skipped_busy;}
    worker_mark(count);
 }
 }catch(...){abort.store(true);release.store(true);producer.join();throw;}
 abort.store(true);while(!done.load())std::this_thread::yield();const auto* lane=used.load();const auto peak_bytes=lane?lane->submitted.peak_bytes.load():0,peak_records=lane?lane->submitted.peak_records.load():0;release.store(true);producer.join();
 // A busy last tick has no later root to carry a request. Take a separate
 // fresh observation after drain. This adds no producer edge or game event.
 if(final_busy && !outstanding.load() && !r.lanes->failure.load() && r.fatal.empty() && producer_error.empty()) {
    const auto ticket=r.lanes->reserved.load();
    if(r.processed_ticket!=ticket || r.closed_ticket!=ticket || r.active.load())
        throw std::runtime_error("final sample needs a fully drained closed prefix");
    requested_cycle=count;
    requested_ms=elapsed_ms();
    outstanding.store(ticket);
    r.sample_kind="fresh";
    r.sample_request=ticket;
    r.sample_mode_epoch=r.capture_mode_epoch.load();
    if(!arkdps::sample_checkpoint(r,ticket) || r.completed_sample_request!=ticket || r.completed_sample_token.empty())
        throw std::runtime_error("final sampling checkpoint failed: "+r.sampling_retry_reason);
    observe_publication();
 }
 J report{{"cycles",cycles},{"edges",edges},{"first_ticket",first},{"raw",r.lanes->reserved.load()},{"processed",r.processed_ticket},{"closed",r.closed_ticket},{"published",r.published_ticket},{"sequence",r.published_sequence},{"failure",r.lanes->failure.load()},{"fatal",r.fatal},{"producer_error",producer_error},{"capture_reads",reads},{"capture_read_bytes",read_bytes},{"abi_reads",abi_reads},{"packed_bytes",packed_bytes},{"planned_hp_edges",r.planned_hp_edges},{"produce_ms",produce_ms},{"elapsed_ms",std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-started).count()},{"peak_lag_edges",peak_lag},{"peak_records",peak_records},{"peak_bytes",peak_bytes},{"pause_observed",paused_once},{"catchup_ms",catchup},{"samples",samples}};
 if(callbacks) {
    // The callback path has no synthetic per-field counters. Do not
    // mistake the unused counters for a measurement of zero traffic.
    for(auto key:{"capture_reads","capture_read_bytes","abi_reads","packed_bytes"})report.erase(key);
    report["actual_callbacks"]=true;
    report["buff_leaf_pairs"]=leaf_count(r,0);
    if(options.value("runtime_timing",false)&&lane) {
        report["work"]=work_report(r,0);
        J rows=J::array();
        for(unsigned h=0;h<r.hooks.size()&&h<timing_hooks;++h)for(unsigned side=0;side<2;++side) {
            auto cell=r.callback_timings.cell(lane->index,h,side!=0).snapshot(lane->generation);
            if(!cell)continue;
            J row{{"hook",r.hooks[h]->timing_name},{"leave",side!=0},{"draws",cell->samples},{"ticks",cell->ticks}};
            row["enqueued_bytes"]=cell->enqueued_bytes;
            row["logical_reads"]=cell->reads;
            add_snapshot_fields(row,*cell,0);
            row["system_reads"]=read_cost(r.callback_timings,lane->index,h,side!=0,lane->generation.load(),0);
            rows.push_back(std::move(row));
        }
        report["draws"]=std::move(rows);
    }
    if(measure_callbacks){
        LARGE_INTEGER frequency;QueryPerformanceFrequency(&frequency);
        J rows=J::array();
        std::uint64_t total=0;
        for(unsigned id=0;id<timings.size();++id)for(unsigned edge=0;edge<2;++edge){
            const auto& t=timings[id][edge];if(!t.samples)continue;
            rows.push_back({{"hook",r.hooks[id]->timing_name},{"phase",edge?"leave":"entry"},
                            {"edges",t.samples},{"ticks",t.callback}});
            total+=t.callback;
        }
        report["callback_timing"]={{"qpc_frequency",frequency.QuadPart},{"total_ticks",total},{"rows",rows}};
    }
    if(!ticks.empty()) {
        auto& rows=report["logical_ticks"]=J::array();
        for(const auto& t:ticks)
            rows.push_back({{"hits",t.hits},{"edges",t.edges},{"callback_ticks",t.callback_ticks},
                            {"start_ms",t.start_ms},{"finish_ms",t.finish_ms}});
    }
    report["publication_ticks"]=(count-1)/pub_every+1;
    report["publication_skipped_busy"]=skipped_busy;
    report["final_sampling_checkpoint"]=final_busy;
    report["publications"]=std::move(publications);
    if(burst) {
        if(burst_end_ms<=burst_start_ms || burst_end_bytes<=burst_start_bytes)throw std::runtime_error("burst not measured");
        report["burst_ms"]=burst_end_ms-burst_start_ms;
        report["burst_bytes"]=burst_end_bytes-burst_start_bytes;
    }
    if(r.active.load() || !lane || lane->depth.load() || r.lanes->publication_claim.load() || outstanding.load()
            || report["publications"].size()+skipped_busy-final_busy!=(count-1)/pub_every+1
            || r.lanes->pending_publication.load() || r.lanes->reserved.load()-first!=edges)
        {
            report.erase("samples");
            report.erase("publications");
            report.erase("callback_timing");
            report["queue_failure"]=arkdps::queue_failure_json(*r.lanes);
            report["publication_failure"]=r.publication_failure;
            report["active"]=r.active.load();
            report["claim"]=r.lanes->publication_claim.load();
            report["pending"]=r.lanes->pending_publication.load();
            std::cerr<<report.dump()<<'\n';
            throw std::runtime_error("actual callbacks did not close: "+report.dump());
        }
    report["captured_bytes"]=lane->submitted.bytes.load();
    report["consumed_bytes"]=lane->consumed.bytes.load();
    if(lane->submitted.bytes.load()!=lane->consumed.bytes.load())
        throw std::runtime_error("owned byte accounting drift");
 }
 if(profile){LARGE_INTEGER frequency;QueryPerformanceFrequency(&frequency);J rows=J::array();for(unsigned hook=0;hook<timings.size();++hook)for(unsigned edge=0;edge<2;++edge){const auto& t=timings[hook][edge];if(t.samples)rows.push_back({{"hook",r.hooks[hook]->timing_name},{"hook_id",hook},{"edge",edge?"leave":"enter"},{"samples",t.samples},{"callback_ticks",t.callback},{"capture_ticks",t.capture},{"rpm_ticks",t.rpm},{"queue_ticks",t.enqueuing},{"sampled_native_reads",t.read_calls}});}report["profile"]={{"qpc_frequency",frequency.QuadPart},{"sample_rate","xorshift 1/128 per boundary"},{"producer",rows},{"consumer_drain_ticks",drain_ticks},{"consumer_drain_busy_ticks",drain_busy_ticks},{"consumer_empty_poll_ticks",drain_idle_ticks},{"consumer_drain_calls",drain_calls}};}
 return JS_NewString(c,report.dump().c_str());
});}
int main(int argc,char** argv){if(argc<2||argc>4)return 2;if(argc>=3)demand_input_path=argv[2];auto& r=state();
 // Compile against the selected source tree, including pre-pool baselines.
#if __has_include("engine_vm_allocator.h")
 r.runtime=arkdps::vm::new_runtime();
#else
 r.runtime=JS_NewRuntime();
#endif
 if(!r.runtime)return 1;
 r.context=JS_NewContext(r.runtime);auto* c=r.context;JS_SetMemoryLimit(r.runtime,512*1024*1024);assert(JS_ArkDpsPrepareResourceErrors(c)==0);
 CaptureLanes::Config capacity;capacity.lane_queue={8192,8*1024*1024};capacity.spill={32768,32*1024*1024};
 if(argc==4){
    capacity=CaptureLanes::budget_config(static_cast<unsigned>(std::stoul(argv[3])));
    JS_SetMaxStackSize(r.runtime,256*1024);
 }
 r.lanes=std::make_unique<CaptureLanes>(capacity);arkdps::owned_js::install(c,[]()noexcept{state().lanes->poison(LaneFault::replay_structure);},true,true);auto g=JS_GetGlobalObject(c);
 for(auto pair:std::array<std::pair<const char*,JSCFunction*>,4>{{{"print",print},{"__monotonicMs",timer},{"__ownedPut",put},{"__sealReadonlyPlans",seal_plans}}})function(c,g,pair.first,pair.second,1);
 function(c,g,"__nativeSamplingCheckpoint",js_sampling_checkpoint,1);
 function(c,g,"__ownedConfigureSampler",production_sampling_configure,1);
 function(c,g,"__ownedConfigure",actual_configure,1);function(c,g,"__ownedGraphPublish",actual_graph_publish,2);function(c,g,"__ownedDemandConfigure",demand_configure,4);function(c,g,"__ownedDemandRun",demand_run,1);function(c,g,"__nativeReplayHealthy",js_replay_healthy,0);function(c,g,"__nativeActive",js_active,0);function(c,g,"__pid",js_pid,0);install_controlled_advance(c,g);r.batch_advance=JS_GetPropertyStr(c,g,"__nativeBoundedReplayAdvance");JS_FreeValue(c,g);
 std::ifstream stream(argv[1]);std::string source((std::istreambuf_iterator<char>(stream)),{});auto result=JS_Eval(c,source.data(),source.size(),"actual-mixed-damage.js",JS_EVAL_TYPE_GLOBAL);if(JS_IsException(result)){std::cerr<<exception(c)<<'\n';return 1;}JS_FreeValue(c,result);return 0;}
