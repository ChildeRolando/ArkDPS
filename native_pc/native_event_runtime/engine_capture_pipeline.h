#pragma once
#include "engine_capture_config.h"
#include "engine_capture_lane.h"

namespace arkdps::capture {
// Pure worker dispatch selection, shared by the engine and owned harness.
enum class DirectHpReason : unsigned {
    eligible, unsupported_plan, methods_unavailable, argument_contract,
    missing_root, parent_or_nested, concurrent, cold_or_publication
};
inline DirectHpReason direct_hp_reason(const CompiledPlan& plan,const RecordHeader& h,bool has_methods) noexcept {
    if(!plan.hp_normal || !plan.hp_observations_ready)return DirectHpReason::unsupported_plan;
    if(!has_methods)return DirectHpReason::methods_unavailable;
    if(!plan.plan || plan.plan->arg_count!=1 || plan.plan->arg_mask!=1 || h.arg_mask!=1)return DirectHpReason::argument_contract;
    if(!h.args[0])return DirectHpReason::missing_root;
    if(h.depth!=1 || h.parent || h.parent_checkpoint_count)return DirectHpReason::parent_or_nested;
    if(h.capture_concurrent)return DirectHpReason::concurrent;
    if(h.cold_revision || h.publication_captured || h.publication_request || h.projection_candidate)return DirectHpReason::cold_or_publication;
    return DirectHpReason::eligible;
}
inline bool publication_claimable(std::uint64_t request,unsigned attempts,unsigned active) noexcept {
    return request && attempts<2 && active==1;
}
template<class AddressAt>
inline bool observer_ancestor_matches(const CompiledPlan& plan,unsigned depth,AddressAt address_at) noexcept {
    if(!plan.support_observer)return true;
    for(unsigned i=0;i<depth;++i)
        for(unsigned j=0;j<plan.ancestor_hook_count;++j)
            if(address_at(i)==plan.ancestor_hooks[j])return true;
    return false;
}
// This proof belongs to the independently captured checkpoint, not to an empty
// captured callback stack. Off-domain observers may leave closed_ticket behind
// even though their ordinary children have all replayed. Never relax terminal
// closure, or grant a snapshot that crossed native activity/mode/ticket changes.
inline bool sampling_quiet_unchanged(unsigned active,std::uint64_t activity_before,std::uint64_t activity_after,
                                     std::uint64_t cut,std::uint64_t reserved,std::uint64_t mode_before,std::uint64_t mode_after) noexcept {
    return !active && activity_before==activity_after && cut==reserved && mode_before==mode_after;
}
inline bool sampling_prefix_ready(std::uint64_t processed,std::uint64_t closed,std::uint64_t cut,
                                  bool terminal,bool own_quiet_proof,bool replay_stacks_closed) noexcept {
    return own_quiet_proof && replay_stacks_closed && processed==cut && closed<=cut && (!terminal || closed==cut);
}
inline bool claim_publication(const CompiledPlan& plan,std::uint64_t request,unsigned active,
                              std::atomic<std::uint64_t>& claim,std::atomic<unsigned>& attempts,
                              CaptureLanes* owner=nullptr) noexcept {
    if(plan.diagnostic_observer || plan.support_observer || !request || active!=1)
        return false;
    std::uint64_t unclaimed=0;
    if(!claim.compare_exchange_strong(unclaimed,request,std::memory_order_acq_rel))return false;
    if(owner && owner->producer_request()!=request) {
        claim.store(0,std::memory_order_release);
        return false;
    }
    if(owner && owner->attempt_request!=request) {
        owner->attempt_request=request;
        attempts.store(0,std::memory_order_relaxed);
    }
    if(!publication_claimable(request,attempts.load(std::memory_order_relaxed),active)) {
        claim.store(0,std::memory_order_release);
        return false;
    }
    attempts.fetch_add(1,std::memory_order_relaxed);
    return true;
}
// A physical root with no other active callback cannot begin inside a damage
// settlement. Keep its transport boundaries so later nested callbacks and
// concurrent activity remain visible; do not infer a C++ business scope.
inline bool snapshot_hp_root(const CompiledPlan& plan,unsigned depth) noexcept {
    return plan.snapshot_hp && plan.hp_profile && !plan.hp_dirty && depth==1;
}
inline bool omit_hp_telemetry(const CompiledPlan& plan,unsigned active,unsigned depth) noexcept {
    return active==1 && snapshot_hp_root(plan,depth);
}

inline void reset_hp_entry(InvocationState& invocation,bool omitted) noexcept {
    // Stack slots are reused by unrelated calls, including after an empty edge.
    invocation.planned_hp_omission=omitted;
    invocation.hp_ignored=false;invocation.hp_before_valid=false;
    invocation.hp_exact_enemy=false;invocation.hp_nested_dirty=false;
    invocation.hp_scope=HpScopeDemand::none;
    invocation.nested_hp_finish=false;
}

// A lightweight setter normally has no closing scope. The notification
// certificate and the original hit's execution receipt have different
// demands. The latter must check *every* nested same-target boundary
// between the observed finish and the original writer's return.
// These selectors only choose reads. No addresses, clocks or scope proofs
// are shared between records. The worker still checks the full identities.
inline void track_hp_scope(Lane& lane,const Context& context,const CompiledPlan& plan) noexcept {
    const auto depth=lane.depth.load(std::memory_order_relaxed);
    if(!depth || !(context.args_valid&1u) || !context.args[0])return;
    auto& current=lane.calls[depth-1];
    auto& possible=lane.calls[0].nested_hp_finish;
    if(!plan.track_retirement_scope) {
        if(!plan.hp_dirty)current.hp_scope=HpScopeDemand::snapshot;
        if(!possible)return;
    }
    bool in_apply=false;
    for(unsigned i=0;i+1<depth;++i) {
        auto& parent=lane.calls[i];
        in_apply|=parent.apply_modifier;
        if(!in_apply || parent.hp_scope==HpScopeDemand::none ||
                parent.context.args[0]!=context.args[0])continue;
        if(plan.track_retirement_scope) {
            if(parent.hp_scope==HpScopeDemand::snapshot)
                parent.hp_scope=plan.track_execution_scope?HpScopeDemand::execution_pending:HpScopeDemand::finished;
            possible=true;
        } else if(parent.hp_scope==HpScopeDemand::execution_pending ||
                  parent.hp_scope==HpScopeDemand::execution_return) {
            // A new same-target call needs its own entry and leave.
            // Dirty notifications already retain both by construction.
            parent.hp_scope=HpScopeDemand::execution_return;
            if(!plan.hp_dirty)current.hp_scope=HpScopeDemand::execution_nested;
        } else if(parent.hp_scope!=HpScopeDemand::snapshot && parent.hp_scope!=HpScopeDemand::execution_nested) {
            parent.hp_scope=plan.hp_dirty?HpScopeDemand::notified:HpScopeDemand::none;
        }
    }
}

// A failed candidate can be replayed after its host mark deadline. Keep the
// cold retry obligation across later request IDs; a new deadline is not proof
// that the stale warm graph became valid again.
inline bool cold_publication_required(std::uint64_t requested,std::uint64_t required) noexcept {
    return requested && required && requested>=required;
}
inline void require_cold_publication(std::atomic<std::uint64_t>& required,std::uint64_t request) noexcept {
    auto current=required.load(std::memory_order_acquire);
    while(request>current && !required.compare_exchange_weak(current,request,std::memory_order_acq_rel)) {}
}
inline bool clear_cold_publication(std::atomic<std::uint64_t>& required,std::uint64_t request,
                                   std::uint64_t ticket,std::uint64_t minimum_ticket,
                                   std::uint64_t scope_mode,std::uint64_t desired_mode,bool verified_closed) noexcept {
    if(!verified_closed || ticket<minimum_ticket || scope_mode!=desired_mode)return false;
    auto current=required.load(std::memory_order_acquire);
    return cold_publication_required(request,current)
        && required.compare_exchange_strong(current,0,std::memory_order_acq_rel);
}

inline bool captured_zero_finish_clock(const Snapshot& snapshot,std::uint16_t clock_field) noexcept {
    constexpr std::array<std::byte,12> zero_clock{};
    for(unsigned i=0;i<snapshot.field_count;++i) {
        const auto& field=snapshot.fields[i];
        if(field.id!=clock_field || field.checkpoint!=snapshot.checkpoint)continue;
        if(field.error!=Error::ok || field.final_segment>=snapshot.segment_count)return false;
        const auto& segment=snapshot.segments[field.final_segment];
        return segment.field_id==clock_field && segment.checkpoint==snapshot.checkpoint
            && segment.size==zero_clock.size() && segment.offset<=snapshot.byte_count
            && segment.size<=snapshot.byte_count-segment.offset
            && std::memcmp(snapshot.bytes.data()+segment.offset,zero_clock.data(),zero_clock.size())==0;
    }
    return false;
}

// The JS owner is per-thread. An Execute inside a nested Buff can still
// reach an outer window, so mark every active Buff, including same-pointer
// recursion. Flags live on the existing invocation stack and never cross calls.
inline bool need_buff_identity(const CompiledPlan& plan,Phase phase,const Context& context,
                               const RecordHeader& header,Lane& lane,bool request_cold) noexcept {
    const auto depth=lane.depth.load(std::memory_order_relaxed);
    if(phase==Phase::entry && plan.block_execute)
        for(unsigned i=0;i+1<depth;++i)
            if(lane.calls[i].buff_damage)lane.calls[i].buff_writeback=true;
    if(!plan.buff_identity_demand || !depth)return true;
    auto& call=lane.calls[depth-1];
    if(phase==Phase::entry)call.buff_writeback=true; // reused stack slot
    if(!call.buff_damage || !call.id || call.id!=header.invocation || depth!=header.depth
            || header.active!=depth || header.mode_epoch!=header.scope_mode_epoch
            || request_cold || header.publication_request || (context.args_valid&3u)!=3u)
        return true;
    // atomicShieldBuffExit uses the original Modifier only if an Execute
    // produced a child. Keep both clocks even when no writeback is possible.
    if(phase==Phase::leave)return call.buff_writeback;
    if(phase!=Phase::entry)return true;
    call.buff_writeback=false;
    // atomicShieldBuffEnter rejects a null Modifier. Both it and the leaf
    // reducer require the exact top of activeApplyScopes, which includes
    // foreign Apply calls even when they own no damage. A matching outer
    // Modifier cannot authorize a read through a different inner Apply.
    if(!context.args[1])return false;
    for(unsigned i=depth-1;i>0;--i) {
        const auto& parent=lane.calls[i-1];
        if(parent.apply_modifier)
            return !parent.id || parent.mode_epoch!=header.mode_epoch || !(parent.context.args_valid&2u)
                || parent.context.args[1]==context.args[1];
    }
    return false;
}
// The worker replays these ordered reads against the pinned plans. Include
// both string guards and every failed read, never re-fetch an address.
inline bool raw_layout(const CompiledPlan& base,const RecordHeader& h) noexcept {
    return (base.raw_profile || (base.buff_identity_demand && h.phase==Phase::entry))
        && base.ordinary.ready && base.ordinary.recordable && !base.entry_root_count
        && !base.zero_finish_clock_field && !base.terminal_destroy
        && (h.phase==Phase::entry || h.phase==Phase::leave)
        && h.arg_mask==base.plan->arg_mask && !h.checkpoint && !h.publication_request
        && !h.cold_revision && !h.zero_finish_cold && !h.projection_candidate && !h.publication_revision
        && !h.publication_captured && !h.planned_hp_omission && !h.support_local_scope;
}
template<class Append>
inline void raw_ranges(const CompiledPlan& base,Phase phase,const CaptureGraph* scope,
                       bool parent,Append append) noexcept {
    const auto& stages=base.ordinary.stages[phase==Phase::leave];
    const auto part=[&](unsigned stage) {
        stages[stage].each([&](auto range) { append(*base.plan,phase,range.begin,range.end); });
    };
    part(1);
    if(scope)append(*scope->code->plan,Phase::checkpoint,0,scope->body_insertion);
    part(0);
    if(parent)append(*base.plan,Phase::checkpoint,base.ordinary.parents.begin,base.ordinary.parents.end);
    if(scope)append(*scope->code->plan,Phase::checkpoint,scope->body_insertion,scope->code->plan->field_count);
    part(2);
}
inline bool record_reads(const CompiledPlan& base,Phase phase,const Context& context,
                         const CaptureConfiguration* config,bool ordinary_scope,
                         ReadMemory reader,void* user,Snapshot& out,RecordHeader& h,Lane& lane) noexcept {
    if(!raw_layout(base,h) || phase!=h.phase || h.parent_checkpoint_count || context.checkpoint)return false;
    const CaptureGraph* scope=nullptr;
    if(ordinary_scope) {
        if(!config || !config->scope || !config->scope->available || config->mode_epoch!=h.mode_epoch
                || config->scope->mode_epoch!=h.mode_epoch || !config->scope->code->ordinary.recordable)return false;
        scope=config->scope.get();
    }
    const InvocationState* parent=nullptr;
    if(base.needs_parent(phase))for(unsigned i=0;i<lane.depth;++i) {
        const auto& current=lane.calls[i];
        if(!current.apply_modifier || current.id==h.invocation)continue;
        if(parent || !(current.context.args_valid&2u))return false;
        parent=&current;
    }
#ifdef ARKDPS_OBSERVED_PAGE_READ
    if((reader==ObservedPages::read || reader==ObservedPages::measured) && user) {
        auto& pages=*static_cast<ObservedPages*>(user);
        const auto addr=(context.args_valid&1)?context.args[0]:0;
        auto& requests=base.buff_identity_demand ? lane.buff_requests[Lane::buff_request_slot(addr)]
            : lane.page_requests[(h.hook_id%Lane::page_request_hooks)*2+(phase==Phase::leave)];
        requests.reset_if_changed(h,lane.generation.load(std::memory_order_relaxed),config?config->id:0);
        pages.requests=&requests;
        pages.prepare(scope?scope->opening_pages.data():nullptr,
            scope?scope->opening_page_count:0,context,base.ordinary.direct_roots[phase==Phase::leave],
            phase==Phase::leave);
    }
#endif
    // No fallback after the first read. A deeper stack takes the generic
    // route before touching any live value. Parent roots are borrowed once.
    if(parent) {
        lane.parent_checkpoints[h.parent_checkpoint_count++]={parent->id,1,0};
        std::memcpy(out.bytes.data(),&parent->context.args[1],8);out.byte_count=8;
    }
    if(scope) {
        h.configuration_id=config->id;h.scope_revision=scope->revision;h.scope_unavailable=false;
    }
    raw_ranges(base,phase,scope,parent!=nullptr,[&](const auto& plan,Phase selected,auto first,auto end) {
        if(&plan==base.plan.get() && selected==Phase::checkpoint) {
            auto ctx=context;ctx.checkpoint=1;ctx.parent_refs[1]=parent->context.args[1];ctx.parent_valid|=2;
            record_simple(plan,ctx,reader,user,out,first,end);
        }else record_simple(plan,context,reader,user,out,first,end);
    });
    h.descriptor_version=descriptor::raw_reads;
    out.session_open=false;out.finalized=true;
    return true;
}
inline bool restore_reads(const CompiledPlan& base,const CaptureConfiguration* config,
                          RecordHeader& h,std::byte* data,std::size_t capacity,
                          std::size_t& size,Snapshot& snapshot) noexcept {
    if(!raw_layout(base,h) || h.descriptor_version!=descriptor::raw_reads
            || h.error!=Error::ok || h.segment_count || h.field_count || h.byte_count!=size
            || h.parent_checkpoint_count>1 || size>capacity || size>max_bytes)return false;
    const CaptureGraph* scope=nullptr;
    if(base.ordinary_scope_edges&(h.phase==Phase::entry?1u:2u)) {
        if(!config || !config->scope || config->id!=h.configuration_id || h.scope_unavailable
             || config->mode_epoch!=h.mode_epoch || config->scope->mode_epoch!=h.mode_epoch
             || !config->scope->available || config->scope->revision!=h.scope_revision
             || !config->scope->code->ordinary.recordable)return false;
        scope=config->scope.get();
    }else if(!h.scope_unavailable || h.configuration_id || h.scope_revision)return false;
    struct Cursor {
        const std::byte* ptr;
        std::size_t remaining;
        bool bad=false;
        bool reject() noexcept {bad=true;return false;}
        static bool read(void* user,std::uintptr_t address,void* out,std::size_t bytes) noexcept {
            auto& c=*static_cast<Cursor*>(user);
            if(c.bad || c.remaining<10)return c.reject();
            std::uintptr_t actual;std::uint16_t status;
            std::memcpy(&actual,c.ptr,8);std::memcpy(&status,c.ptr+8,2);
            c.ptr+=10;c.remaining-=10;
            if(actual!=address || (status&0x7fffu)!=bytes)return c.reject();
            if(status&0x8000u)return false;
            if(bytes>c.remaining)return c.reject();
            std::memcpy(out,c.ptr,bytes);c.ptr+=bytes;c.remaining-=bytes;
            return true;
        }
    } cursor{data,size};
    Context context{};
    context.args=context.entry_refs=h.args;context.args_valid=context.entry_valid=h.arg_mask;
    context.globals=base.globals;context.globals_valid=base.globals_valid;
    context.invocation_id=h.invocation;context.parent_invocation_id=h.parent;
    if(h.parent_checkpoint_count) {
        if(!base.needs_parent(h.phase) || size<8)return false;
        std::memcpy(&context.parent_refs[1],data,8);context.parent_valid=2;
        cursor.ptr+=8;cursor.remaining-=8;
    }
    if(capture_begin(snapshot,h.phase,context,max_bytes,max_reads)!=Error::ok)return false;
    raw_ranges(base,h.phase,scope,h.parent_checkpoint_count!=0,[&](const auto& plan,Phase selected,auto first,auto end) {
        context.checkpoint=&plan==base.plan.get() && selected==Phase::checkpoint;
        capture_append(plan,selected,context,Cursor::read,&cursor,snapshot,first,end);
    });
    capture_finalize(snapshot);
    if(cursor.bad || cursor.remaining || snapshot.error==Error::budget_exhausted)return false;
    const auto segments=snapshot.segment_count*sizeof(Segment),fields=snapshot.field_count*sizeof(FieldState);
    if(segments+fields+snapshot.byte_count>capacity)return false;
    h.segment_count=snapshot.segment_count;h.field_count=snapshot.field_count;
    h.error=snapshot.error;h.byte_count=snapshot.byte_count;
    std::memcpy(data,snapshot.segments.data(),segments);
    std::memcpy(data+segments,snapshot.fields.data(),fields);
    std::memcpy(data+segments+fields,snapshot.bytes.data(),snapshot.byte_count);
    size=segments+fields+snapshot.byte_count;
    return true;
}

// All pieces share one budget and guard session. In particular the original
// callback clock closes only after the scope graph has closed; independently
// finalized snapshots cannot certify a combined historical observation.
inline void capture_scope_point(const CompiledPlan& base, Phase phase,
                                const Context& context,
                                const CaptureConfiguration* config,
                                ReadMemory reader, void* user,
                                Snapshot& snapshot, RecordHeader& header, Lane* lane=nullptr, bool request_cold=false,
                                bool allow_record=false, [[maybe_unused]] SystemReadTiming* read_timing=nullptr) noexcept {
#ifdef ARKDPS_OBSERVED_PAGE_READ
    ObservedPages observed;
    // Large independent checkpoints and HP publication fallbacks walk the
    // same graphs as a normal callback. Always start with a fresh page set.
    const bool ordinary = lane && phase != Phase::checkpoint && base.plan->field_count >= 4;
    if (reader == capture_read && !user && (ordinary || header.publication_request) &&
        !base.support_observer && !base.diagnostic_observer) {
        observed = {};
        reader = ObservedPages::read;
        user = &observed;
    }
#endif
    header.support_local_scope=base.support_local_scope;
    if(base.diagnostic_observer||base.support_observer) {
        // A reused call slot can still carry an earlier empty HP entry.
        // The fast leave path reads this flag before dispatching observers.
        if (lane && lane->depth && phase==Phase::entry) reset_hp_entry(lane->calls[lane->depth-1],false);
        // Neither observer adopts cold, parent or publication evidence.
        // Support observers capture their own optional warm-scope bracket;
        // diagnostic observers retain only their own callback fields.
        // Optional read/clock failures stay on their own field states. True
        // malformed records/queue loss retain the ordinary global fail-closed path.
        header.publication_request=header.configuration_id=header.scope_revision=header.publication_revision=header.cold_revision=0;
        header.parent_checkpoint_count=0;header.scope_unavailable=true;
        header.publication_captured=header.projection_candidate=header.zero_finish_cold=header.planned_hp_omission=false;
        capture_begin(snapshot,phase,context,base.plan->max_bytes,base.plan->max_reads);
        if(base.support_observer) {
            const auto* scope=!base.support_local_scope&&config&&config->scope&&config->scope->available?config->scope.get():nullptr;
            const auto stage=[&](unsigned value) noexcept {
                for(std::uint16_t i=0;i<base.plan->field_count;++i)
                    if(base.field_stage[i]==value)capture_append(*base.plan,phase,context,reader,user,snapshot,i,i+1);
            };
            stage(1);
            auto graph_context=context;graph_context.checkpoint=0;
            if(scope)capture_append(*scope->code->plan,Phase::checkpoint,graph_context,reader,user,snapshot,0,scope->body_insertion,true);
            stage(0);
            if(scope)capture_append(*scope->code->plan,Phase::checkpoint,graph_context,reader,user,snapshot,scope->body_insertion,scope->code->plan->field_count,true);
            stage(2);
            capture_finalize(snapshot);
            bool complete=scope!=nullptr;
            unsigned scope_fields=0,clock_fields=0;
            const auto& clocks=base.support_clock_fields[phase==Phase::entry?0:1];
            for(unsigned i=0;i<snapshot.field_count;++i) {
                const auto& field=snapshot.fields[i];
                if(field.id==clocks[0]||field.id==clocks[1]) {
                    ++clock_fields;complete&=field.error==Error::ok;
                }
                if(field.id>=scope_field_base&&field.id<publication_field_base) {
                    ++scope_fields;complete&=field.error==Error::ok;
                }
            }
            complete&=scope&&scope_fields==scope->code->plan->field_count&&clock_fields==2;
            if(complete) {
                header.configuration_id=config->id;header.scope_revision=scope->revision;header.scope_unavailable=false;
            }
            return;
        }else capture_append(*base.plan,phase,context,reader,user,snapshot);
        capture_finalize(snapshot);
        return;
    }
    capture_begin(snapshot,phase,context,max_bytes,max_reads);
    InvocationState* invocation=lane && lane->depth ? &lane->calls[lane->depth-1] : nullptr;
    if(invocation && phase==Phase::entry)
        reset_hp_entry(*invocation,omit_hp_telemetry(base,header.active,header.depth));
    header.planned_hp_omission=invocation && invocation->planned_hp_omission;
    if(header.planned_hp_omission && !header.publication_request) {
        capture_finalize(snapshot);return;
    }
    const auto hp_value=[&](unsigned kind,std::size_t bytes) noexcept -> const std::byte* {
        for (unsigned i=0;i<snapshot.field_count;++i) {
            const auto& state=snapshot.fields[i];
            if (state.error!=Error::ok || state.final_segment>=snapshot.segment_count) continue;
            const auto& segment=snapshot.segments[state.final_segment];
            for (unsigned j=0;j<base.plan->field_count;++j)
                if (base.plan->fields[j].id==state.id && base.hp_field_kind[j]==kind && segment.size>=bytes)
                    return snapshot.bytes.data()+segment.offset;
        }
        return nullptr;
    };
    const bool publication_only=base.hp_profile&&invocation&&invocation->hp_ignored
        &&phase==Phase::leave&&header.publication_request;
    bool hp_id_captured=false;
    if (base.hp_profile && invocation) {
        if (phase==Phase::entry) {
            if (base.hp_dirty && (context.args_valid&2u) && static_cast<std::uint32_t>(context.args[1])==0)
                for (unsigned i=0;i+1<lane->depth;++i) lane->calls[i].hp_nested_dirty=true;
        }
        if (phase==Phase::entry)
            invocation->hp_ignored=base.hp_dirty && (context.args_valid&2u)
                && static_cast<std::uint32_t>(context.args[1])!=0;
        if (invocation->hp_ignored&&!publication_only) { capture_finalize(snapshot); return; }
        if (phase==Phase::entry) {
            for (std::uint16_t i=0;i<base.plan->field_count;++i)
                if (base.hp_field_kind[i]==1)
                    capture_append(*base.plan,phase,context,reader,user,snapshot,i,i+1);
            std::uintptr_t klass=0;
            const auto class_bytes=hp_value(1,8),identity=hp_value(1,0x1c);
            if(class_bytes)std::memcpy(&klass,class_bytes,8);
            bool exact_non_enemy=false;
            if(identity)for(unsigned i=0;i<base.hp_non_enemy_count;++i)
                exact_non_enemy|=klass==base.hp_non_enemy_classes[i];
            if(exact_non_enemy) {
                for(std::uint16_t i=0;i<base.plan->field_count;++i) {
                    const auto& field=base.plan->fields[i];
                    if(base.hp_field_kind[i]!=6 ||field.phase!=Phase::entry||field.kind!=Kind::utf16)continue;
                    hp_id_captured=true;
                    capture_append(*base.plan,phase,context,reader,user,snapshot,i,i+1);
                    for(unsigned j=0;j<snapshot.field_count;++j) {
                        const auto& state=snapshot.fields[j];
                        if(state.id!=field.id||state.checkpoint!=context.checkpoint||state.error!=Error::ok
                            ||state.final_segment>=snapshot.segment_count)continue;
                        const auto& text=snapshot.segments[state.final_segment];
                        if(text.field_id!=field.id||text.role!=field.role||text.checkpoint!=context.checkpoint
                            ||text.offset>snapshot.byte_count||text.size>snapshot.byte_count-text.offset||text.size%2)continue;
                        constexpr char16_t trap_prefix[]=u"trap_";
                        if(text.size<10||std::memcmp(snapshot.bytes.data()+text.offset,trap_prefix,10)!=0) {
                            invocation->hp_ignored=true;capture_finalize(snapshot);return;
                        }
                    }
                }
            }
            for (std::uint16_t i=0;i<base.plan->field_count;++i)
                if (base.hp_field_kind[i]==2)
                    capture_append(*base.plan,phase,context,reader,user,snapshot,i,i+1);
            const auto born=hp_value(2,1);
            const bool unborn=born && *born==std::byte{0};
            invocation->hp_exact_enemy=class_bytes && base.hp_enemy_class && klass==base.hp_enemy_class;
            if(identity)std::memcpy(&invocation->hp_uid,identity+0x18,4);
            if (invocation->hp_exact_enemy && unborn) {
                invocation->hp_ignored=true; capture_finalize(snapshot); return;
            }
        }
    }
    if(invocation && phase==Phase::entry && (base.track_retirement_scope || (base.hp_profile && base.snapshot_hp)))
        track_hp_scope(*lane,context,base);
    const bool forced=phase==Phase::entry ? base.force_full_entry
        : phase==Phase::leave && base.force_cold_leave && (!base.force_cold_conditional
          || ((context.args_valid&(1u<<base.force_cold_arg)) && context.args[base.force_cold_arg]==base.force_cold_value));
    const bool terminal_leave=phase==Phase::leave && base.terminal_destroy;
    const bool retirement_scope=base.snapshot_hp && invocation &&
        (invocation->hp_scope==HpScopeDemand::execution_nested ||
         (phase==Phase::leave && (invocation->hp_scope==HpScopeDemand::notified ||
                                 invocation->hp_scope==HpScopeDemand::execution_return)));
    const bool deferred_open_scope=phase==Phase::entry && base.hp_defer_scope && invocation
        && invocation->hp_exact_enemy && !header.publication_request && !retirement_scope;
    const bool snapshot_only_scope=base.snapshot_hp&&!base.hp_dirty&&!header.publication_request&&!retirement_scope;
    const bool ordinary_scope=(base.ordinary_scope_edges&(phase==Phase::entry?1:2))!=0;
    // Required event evidence is independent of host publication scheduling.
    // Otherwise the first ordinary callback between battles can be queued
    // with neither a warm scope nor its original cold roots/state/header.
    const bool missing_scope=!config || !config->scope || !config->scope->available;
    const bool consumer_scope=ordinary_scope&&!snapshot_only_scope&&!deferred_open_scope&&!terminal_leave;
    bool cold=base.cold && (forced || request_cold
        || (missing_scope && (header.publication_request || consumer_scope)));
    header.projection_candidate=forced || header.publication_request || terminal_leave;
    bool nochange=false;
    const bool skip_buff_body=lane && (base.buff_identity_demand || base.block_execute)
        && !need_buff_identity(base,phase,context,header,*lane,request_cold);
    const bool grouped=base.ordinary.ready && phase!=Phase::checkpoint;
#ifdef ARKDPS_OBSERVED_PAGE_READ
    if(read_timing && reader==ObservedPages::read && user==&observed && ordinary
            && !base.hp_profile && !cold && !request_cold && !header.projection_candidate && !base.zero_finish_clock_field
            && (base.raw_profile || base.buff_identity_demand)) {
        observed.timing=read_timing;
        reader=ObservedPages::measured;
    }
#endif
    if(allow_record && grouped && lane && !skip_buff_body && !cold && !request_cold
            && record_reads(base,phase,context,config,ordinary_scope,reader,user,snapshot,header,*lane))return;
    const auto base_stage=[&](unsigned stage) noexcept {
        if((publication_only||skip_buff_body)&&stage==0)return;
        if(grouped) {
            base.ordinary.stages[phase==Phase::leave][stage].each([&](auto range) {
                capture_append(*base.plan,phase,context,reader,user,snapshot,range.begin,range.end);
            });
            return;
        }
        for (std::uint16_t i=0;i<base.plan->field_count;++i)
            if (base.field_stage[i]==stage && (!base.publication_fields[i]||header.projection_candidate||cold)
                && !((nochange || (base.snapshot_hp&&!base.hp_dirty)) && base.hp_field_kind[i]==5)
                && !(phase==Phase::leave && base.hp_profile && invocation && base.hp_field_kind[i]==4) && !(phase==Phase::entry && base.hp_profile && invocation
                && (base.hp_field_kind[i]==1 || base.hp_field_kind[i]==2 || (hp_id_captured&&base.hp_field_kind[i]==6))))
                capture_append(*base.plan,phase,context,reader,user,snapshot,i,i+1);
    };
    base_stage(1);
    // A zero-time finish can run against replacement roots while the previous
    // warm plan is still published. Copy fresh roots in this same callback.
    // Zero selects evidence only; the closing clock and scope still decide.
    header.zero_finish_cold=!cold && base.cold && phase==Phase::entry && base.zero_finish_clock_field
        && captured_zero_finish_clock(snapshot,base.zero_finish_clock_field);
    cold=cold || header.zero_finish_cold;
    if (phase==Phase::leave && base.hp_profile && invocation && !publication_only) {
        for (std::uint16_t i=0;i<base.plan->field_count;++i)
            if (base.hp_field_kind[i]==4)
                capture_append(*base.plan,phase,context,reader,user,snapshot,i,i+1);
        if (base.hp_normal && invocation->hp_exact_enemy && invocation->hp_before_valid
            && !invocation->hp_nested_dirty && !header.publication_request) {
            if (const auto closing=hp_value(4,0x30)) {
                std::uint32_t uid=0;std::uint64_t hp=0;
                std::memcpy(&uid,closing,4);std::memcpy(&hp,closing+0x28,8);
                nochange=uid==invocation->hp_uid && hp==invocation->hp_before;
            }
        }
    }
    if (cold) {
        header.cold_revision=1;
        capture_append(*base.cold->plan,Phase::checkpoint,context,reader,user,snapshot,0,1);
    }
    // The canonical normal setter defers stampEventScope until a changed
    // closing HP. time(false,false) still consumes both independent clocks.
    const CaptureGraph* scope=!cold && (ordinary_scope||header.projection_candidate) && !snapshot_only_scope && !(nochange && base.hp_defer_scope && !retirement_scope) && !deferred_open_scope && !terminal_leave && config && config->scope && config->scope->available
        ? config->scope.get() : nullptr;
    Context graph_context=context;
    if (scope) {
        graph_context.checkpoint=0;
        header.configuration_id=config->id;
        header.scope_revision=scope->revision;
        header.scope_unavailable=false;
        capture_append(*scope->code->plan,Phase::checkpoint,graph_context,reader,user,
                       snapshot,0,scope->body_insertion);
    }
    base_stage(0);
    if (phase==Phase::entry && base.hp_profile && invocation && hp_value(1,0x1c)) {
        if (const auto before=hp_value(3,8)) {
            std::memcpy(&invocation->hp_before,before,8);invocation->hp_before_valid=true;
        }
    }
    if (lane && base.needs_parent(phase)) {
        for (unsigned i=0;i<lane->depth;++i) {
            const auto& parent=lane->calls[i];
            if (!parent.apply_modifier || parent.id==header.invocation) continue;
            Context parent_context=context;
            parent_context.checkpoint=header.parent_checkpoint_count+1;
            parent_context.parent_refs[1]=parent.context.args[1];
            parent_context.parent_valid=(parent_context.parent_valid&~2u)|(parent.context.args_valid&2u);
            lane->parent_checkpoints[header.parent_checkpoint_count++]={parent.id,parent_context.checkpoint,0};
            const auto range=base.ordinary.parents;
            if(grouped)capture_append(*base.plan,Phase::checkpoint,parent_context,reader,user,snapshot,range.begin,range.end);
            else capture_append(*base.plan,Phase::checkpoint,parent_context,reader,user,snapshot);
        }
    }
    const CaptureGraph* publication=!cold && !terminal_leave && header.projection_candidate && config
        && config->publication && config->publication->available ? config->publication.get() : nullptr;
    if (publication) {
        header.publication_revision=publication->revision;
        header.publication_captured=true;
        capture_append(*publication->code->plan,Phase::checkpoint,graph_context,
                       reader,user,snapshot);
    }
    if (cold)
        capture_append(*base.cold->plan,Phase::checkpoint,context,reader,user,snapshot,1,3);
    if (scope)
        capture_append(*scope->code->plan,Phase::checkpoint,graph_context,reader,user,
                       snapshot,scope->body_insertion,scope->code->plan->field_count);
    base_stage(2);
    capture_finalize(snapshot);
}
} // namespace arkdps::capture
