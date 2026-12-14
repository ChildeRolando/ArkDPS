#pragma once
#include "capture_queue.h"
#include "capture_planned_span.h"
#include "capture_spill_pool.h"
#include "native_capture.h"
#include "capture_descriptor.h"
#include <windows.h>
#ifdef ARKDPS_OBSERVED_PAGE_READ
#include <psapi.h>
#endif
#include <array>
#include <atomic>
#include <cstring>
#include <memory>

namespace arkdps::capture {
#ifdef ARKDPS_NATIVE_THREAD_BIRTH_TLS
extern "C" unsigned long long* arkdps_thread_birth_cache() noexcept;
#endif
struct CaptureConfiguration;
constexpr unsigned lane_count = 16, invocation_depth = 256;
inline bool structural_error(Error error) noexcept {
    return error==Error::invalid_plan || error==Error::invalid_phase || error==Error::bounds
        || error==Error::missing_plan_field || error==Error::ambiguous_read
        || static_cast<unsigned>(error)>static_cast<unsigned>(Error::ambiguous_read);
}
// Entry must become visible to a retirement grace check before reading any
// reclaimable epoch/configuration pointer. A writer publishes its new pointer,
// executes a seq_cst fence, then checks active==0 and processed==reserved.
inline std::uint64_t pin_mode_entry(std::atomic<unsigned>& active,
                                    std::atomic<std::uint64_t>& activity,
                                    const std::atomic<std::uint64_t>& epoch,bool retained_activity=true) noexcept {
    active.fetch_add(1,std::memory_order_acq_rel);
    if(retained_activity)activity.fetch_add(1,std::memory_order_acq_rel);
    return epoch.load(std::memory_order_acquire);
}
enum class LaneFault : unsigned { none=0, thread_identity=1, threads_full=2, depth_full=3, queue_full=4,
    invalid_stack=5, replay_structure=6, invalid_record=7, live_replay_access=8, publication_failure=9,
    retention_full=10, replay_exception=11, capture_budget=12, entry_unavailable=13,
    owner_tag_exhausted=14 };
inline bool recoverable_queue_fault(unsigned fault) noexcept {
    return fault==static_cast<unsigned>(LaneFault::threads_full)
        || fault==static_cast<unsigned>(LaneFault::depth_full)
        || fault==static_cast<unsigned>(LaneFault::queue_full)
        || fault==static_cast<unsigned>(LaneFault::retention_full)
        || fault==static_cast<unsigned>(LaneFault::replay_exception)
        || fault==static_cast<unsigned>(LaneFault::capture_budget)
        || fault==static_cast<unsigned>(LaneFault::entry_unavailable);
}
inline void record_lane_fault(std::atomic<unsigned>& failure,LaneFault fault,
                              std::atomic<unsigned>* terminal_failure=nullptr) noexcept {
    const auto requested=static_cast<unsigned>(fault);
    if (terminal_failure && !recoverable_queue_fault(requested)) {
        unsigned zero=0;
        terminal_failure->compare_exchange_strong(zero,requested,std::memory_order_release,std::memory_order_relaxed);
    }
    unsigned zero=0;
    failure.compare_exchange_strong(zero,requested,std::memory_order_release,std::memory_order_relaxed);
}
struct InvocationState {
    void* hook = nullptr;
    bool apply_modifier=false, buff_damage=false, hp_ignored=false;
    bool buff_writeback=true;
    bool hp_before_valid=false, hp_exact_enemy=false, hp_nested_dirty=false;
    bool planned_hp_omission=false;
    std::uint64_t hp_before=0;
    std::uint32_t hp_uid=0;
    std::uint64_t id = 0, parent = 0, mode_epoch = 0;
    std::uintptr_t return_address = 0;
    const CaptureConfiguration* configuration=nullptr;
    Context context;
};
struct ParentCheckpoint { std::uint64_t invocation=0; std::uint32_t checkpoint=0, reserved=0; };
struct RecordHeader {
    std::uint64_t ticket = 0, invocation = 0, parent = 0, activity = 0, activity_begin = 0;
    std::uint64_t return_value = 0, thread_birth = 0, captured_qpc = 0;
    std::uint64_t publication_request = 0, mode_epoch = 0, scope_mode_epoch = 0;
    std::uint64_t configuration_id=0, scope_revision=0, publication_revision=0, cold_revision=0;
    bool scope_unavailable=true, publication_captured=false, projection_candidate=false, capture_concurrent=false;
    // Uses existing header padding. Planned telemetry omission is not a gap;
    // tickets, topology, activity and publication fences remain complete.
    bool planned_hp_omission=false;
    bool zero_finish_cold=false;
    // Mechanical capture policy only; it grants no shared scope or authority.
    bool support_local_scope=false;
    std::uint8_t descriptor_version=0;
    std::uintptr_t return_address = 0;
    std::array<std::uint64_t, 16> args{};
    std::uint32_t hook_id = 0, thread_id = 0, lane = 0, depth = 0;
    std::uint32_t checkpoint = 0, byte_count = 0, active = 0, active_after = 0;
    bool closed_after = false;
    std::uint16_t arg_mask = 0, segment_count = 0, field_count = 0, parent_checkpoint_count=0;
    Phase phase = Phase::entry;
    Error error = Error::ok;
};
static_assert(sizeof(RecordHeader)==312,"capture header changed: update its version and owned consumers");
// The producer may have no payload at all. Keep only dynamic boundary facts
// until a timestamp, a publication or a non-simple edge needs a full record.
struct CallbackBoundary {
    std::uint64_t ticket, invocation, parent, activity, activity_begin;
    std::uint64_t thread_birth, mode_epoch, scope_mode_epoch;
    std::uint32_t hook_id, thread_id, lane, depth, active, active_after;
    bool closed_after, capture_concurrent;
    Phase phase;

    void materialize(RecordHeader& h) const noexcept {
        h.ticket=ticket;h.invocation=invocation;h.parent=parent;
        h.activity=activity;h.activity_begin=activity_begin;
        h.thread_birth=thread_birth;h.mode_epoch=mode_epoch;h.scope_mode_epoch=scope_mode_epoch;
        h.hook_id=hook_id;h.thread_id=thread_id;h.lane=lane;h.depth=depth;
        h.active=active;h.active_after=active_after;
        h.closed_after=closed_after;h.capture_concurrent=capture_concurrent;
        h.phase=phase;
    }
};
template<class Edge>
inline bool simple_hp_topology(const Edge& h) noexcept {
    if(!h.ticket || !h.thread_birth || !h.thread_id || h.depth!=1 || h.parent || h.active!=1
            || h.active_after || h.capture_concurrent || h.mode_epoch!=h.scope_mode_epoch)return false;
    if(h.phase==Phase::entry)return h.invocation==h.ticket && !h.closed_after && h.activity==h.activity_begin;
    return h.phase==Phase::leave && h.ticket>1 && h.invocation==h.ticket-1 && h.closed_after
        && h.activity_begin!=UINT64_MAX && h.activity==h.activity_begin+1;
}
inline bool simple_planned_hp_edge(const RecordHeader& h) noexcept {
    return h.planned_hp_omission && !h.support_local_scope && h.error==Error::ok && !h.byte_count
        && !h.segment_count && !h.field_count && !h.parent_checkpoint_count && !h.checkpoint
        && !h.configuration_id && !h.scope_revision && !h.publication_revision && !h.cold_revision
        && !h.publication_request && !h.publication_captured && !h.projection_candidate
        && !h.zero_finish_cold && h.scope_unavailable && simple_hp_topology(h);
}
inline bool entry_capture_concurrent(unsigned active,unsigned depth,std::uint64_t begin,std::uint64_t end,unsigned active_end,unsigned suppressed=0) noexcept {
    const auto physical_depth=std::uint64_t(depth)+suppressed;
    return active>physical_depth || active_end>physical_depth || begin!=end;
}
inline bool leave_capture_concurrent(unsigned active,unsigned depth,std::uint64_t begin,std::uint64_t end,unsigned active_end,unsigned suppressed=0) noexcept {
    const auto physical_depth=std::uint64_t(depth)+suppressed;
    return !depth || active>physical_depth || end!=begin+1 || active_end>physical_depth-1;
}
constexpr std::size_t record_capacity = invocation_depth*sizeof(ParentCheckpoint) + sizeof(RecordHeader) + max_segments*sizeof(Segment)
    + max_fields*sizeof(FieldState) + max_bytes;
#ifdef ARKDPS_OBSERVED_PAGE_READ
// Producer-private *page numbers* only, with no permissions or field data.
// A bucket collision can change the cost but not the reads. Hints are never
// dereferenced; all use requires a current successful OS query and an exact
// address independently selected by the current plan.
struct PageRequests {
    std::uint64_t epoch=0,configuration=0;
    std::uint32_t generation=0,hook=0;
    static constexpr unsigned capacity=24, groups=4, width=capacity/groups;
    // One ordinary list or four independent short Buff lists. All four
    // share the same producer, hook and revision; a change clears all four.
    struct Cursor {std::uint8_t count=0,replace=0;};
    Cursor cursors[groups]{};
    std::uintptr_t pages[capacity]{};
    void reset_if_changed(const RecordHeader& h,std::uint32_t gen,std::uint64_t id) noexcept {
        if(h.mode_epoch!=epoch || gen!=generation || h.hook_id!=hook || id!=configuration) {
            for(auto& cursor:cursors)cursor={};
            epoch=h.mode_epoch;generation=gen;hook=h.hook_id;configuration=id;
        }
    }
    struct Window {
        Cursor* cursor=nullptr;
        std::uintptr_t* list=nullptr;
        unsigned limit=0;
        void remember(std::uintptr_t page) noexcept {
            auto& c=*cursor;
            for(unsigned i=0;i<c.count;++i)if(list[i]==page)return;
            if(c.count<limit)list[c.count++]=page;
            else {
                list[c.replace]=page;
                if(++c.replace==limit)c.replace=0;
            }
        }
        void retain(std::uint64_t used) noexcept {
            // Avoid churning a small working set on conditional reads. For
            // larger sets keep only buckets visited in this observation.
            // A hash collision retains a candidate, never a validation.
            if(!cursor || cursor->count<=4 || cursor->count>limit)return;
            unsigned keep=0;
            for(unsigned i=0;i<cursor->count;++i) {
                const auto page=list[i];
                if(used & (std::uint64_t{1}<<bucket(page)))list[keep++]=page;
            }
            if(keep!=cursor->count) {
                cursor->count=static_cast<std::uint8_t>(keep);
                cursor->replace=0;
            }
        }
    };
    static constexpr unsigned bucket(std::uintptr_t page) noexcept {
        return static_cast<unsigned>((page^(page>>6))&63);
    }
    Window all() noexcept {return {cursors,pages,capacity};}
    Window buff(unsigned slot) noexcept {
        const auto group=slot%groups;
        return {cursors+group,pages+group*width,width};
    }
};
static_assert(sizeof(PageRequests)<=32+24*sizeof(std::uintptr_t), "keep the per-lane prediction budget");
#endif
struct Lane {
    Lane() : Lane({8192,8*1024*1024},1) {}
    Lane(CaptureQueue::Config capacity, std::uint32_t tag, std::atomic<DWORD>* table_slot=nullptr)
        : index(tag-1), owner(table_slot?*table_slot:local_owner), spill_owner_tag(tag), queue(capacity) {}
    ~Lane() { if (worker_thread_handle) CloseHandle(worker_thread_handle); }
    const std::uint32_t index; // Fixed at construction, independent of spill-owner generations.
    // A standalone lane owns its own slot. In a pool this reference aliases
    // the one atomic used for every claim, reset and lookup.
    std::atomic<DWORD> local_owner{0};
    std::atomic<DWORD>& owner;
    std::atomic<std::uint64_t> birth{0};
    std::atomic<unsigned> depth{0}, suppressed_depth{0}, generation{0};
    // Off-domain support thunks retain active/grace protection but reserve no
    // ticket. Count them only for physical same-thread concurrency comparison;
    // they never become captured parents or prove a closed raw prefix.
    std::atomic<std::uint32_t> spill_owner_tag{1};
    // Written only by this lane's producer; owner CAS validates stale hints.
    CaptureSpillPool::ProducerCursor spill_cursor;
    // Only worker reads/writes these handles; producers never OpenThread.
    HANDLE worker_thread_handle=nullptr;
    DWORD worker_handle_tid=0;
    std::uint64_t worker_handle_birth=0;
    std::array<InvocationState, invocation_depth> calls{};
    CaptureQueue queue;
    PlannedHpSpanQueue planned_spans;
#ifdef ARKDPS_OBSERVED_PAGE_READ
    // Keep the common lifecycle, modifier and formula hook IDs separate.
    // Higher IDs may share predictions, never a validated tag or field.
    static constexpr unsigned page_request_hooks=64;
    PageRequests page_requests[2*page_request_hooks]{};
    // Alignments and allocation strides can repeatedly select the same
    // low bits. Spread the high product bits across a bounded direct table.
    // Each slot still carries only candidate page numbers and its epoch.
    static constexpr unsigned buff_bits=10, buff_slots=1u<<buff_bits;
    static constexpr unsigned buff_request_slot(std::uintptr_t address) noexcept {
        return static_cast<unsigned>(((address>>6)*0x9e3779b97f4a7c15ULL)>>(64-buff_bits));
    }
    PageRequests buff_requests[buff_slots/PageRequests::groups]{};
#endif
    unsigned planned_timing_phase=0;
    Snapshot snapshot{};
    std::array<ParentCheckpoint,invocation_depth> parent_checkpoints{};
    static constexpr auto descriptor_capacity=max_segments*sizeof(descriptor::Range)
        +max_fields*(sizeof(descriptor::State)+descriptor::attempt_size);
    std::array<std::byte,descriptor_capacity> scratch{};
    // One producer writes this cache line; only worker reads diagnostic mirrors.
    struct alignas(64) ProducerCounts {
        std::atomic<std::uint64_t> records{0}, bytes{0}, peak_records{0}, peak_bytes{0}, uncertain_records{0};
        std::atomic<std::uint64_t> ordinary_cold_edges{0};
        std::atomic<std::uint64_t> planned_span_edges{0}, planned_span_records{0}, planned_timing_samples{0};
    } submitted;
    // Only worker writes this cache line; producer reads reclamation mirrors.
    struct alignas(64) ConsumerCounts {
        std::atomic<std::uint64_t> records{0}, bytes{0};
        std::uint64_t observed_pending_qpc=0, observed_pending_ticket=0;
        std::uint64_t last_age=0, maximum_age=0, age_samples=0;
    } consumed;
};
struct LaneMetricSnapshot {
    DWORD thread_id=0;
    std::uint64_t thread_birth=0;
    unsigned generation=0;
    std::uint64_t submitted=0, consumed=0, submitted_bytes=0, consumed_bytes=0;
    std::uint64_t peak_records=0, peak_bytes=0, age_samples=0, uncertain_records=0;
    std::uint64_t ordinary_cold_edges=0;
    std::uint64_t planned_span_edges=0, planned_span_records=0, planned_timing_samples=0;
    bool consistent=false, age_available=false;
    std::optional<std::uint64_t> resident_records, resident_bytes, last_age, maximum_age, observed_pending_age;
};
inline void observe_pending_head(Lane& lane, std::optional<std::uint64_t> ticket, std::uint64_t now) noexcept {
    if (!ticket) { lane.consumed.observed_pending_ticket=0; lane.consumed.observed_pending_qpc=0; }
    else if (*ticket!=lane.consumed.observed_pending_ticket) {
        lane.consumed.observed_pending_ticket=*ticket; lane.consumed.observed_pending_qpc=now;
    }
}
// Worker only. Mirrors can straddle publication/reclamation; never turn an
// inconsistent observation into a known empty queue or wait for the producer.
inline LaneMetricSnapshot lane_metric_snapshot(const Lane& lane, bool timing_enabled, std::uint64_t now) noexcept {
    LaneMetricSnapshot result;
    result.thread_id=lane.owner.load(std::memory_order_acquire);
    result.thread_birth=lane.birth.load(std::memory_order_acquire);
    result.generation=lane.generation.load(std::memory_order_acquire);
    result.submitted=lane.submitted.records.load(std::memory_order_acquire);
    result.consumed=lane.consumed.records.load(std::memory_order_relaxed);
    const auto storage=lane.planned_spans.storage();
    result.submitted_bytes=lane.submitted.bytes.load(std::memory_order_acquire)
        +storage.created*PlannedHpSpanQueue::descriptor_bytes();
    result.consumed_bytes=lane.consumed.bytes.load(std::memory_order_relaxed)
        +storage.released*PlannedHpSpanQueue::descriptor_bytes();
    result.planned_span_edges=lane.submitted.planned_span_edges.load(std::memory_order_relaxed);
    result.planned_span_records=storage.created;
    result.planned_timing_samples=lane.submitted.planned_timing_samples.load(std::memory_order_relaxed);
    result.uncertain_records=lane.submitted.uncertain_records.load(std::memory_order_relaxed);
    result.ordinary_cold_edges=lane.submitted.ordinary_cold_edges.load(std::memory_order_relaxed);
    result.consistent=result.submitted>=result.consumed && result.submitted_bytes>=result.consumed_bytes && result.uncertain_records<=result.submitted;
    if (result.consistent) {
        result.resident_records=result.submitted-result.consumed;
        result.resident_bytes=result.submitted_bytes-result.consumed_bytes;
    }
    result.peak_records=lane.submitted.peak_records.load(std::memory_order_acquire);
    result.peak_bytes=lane.submitted.peak_bytes.load(std::memory_order_acquire);
    result.age_samples=lane.consumed.age_samples;
    result.age_available=timing_enabled && result.age_samples!=0;
    if (result.age_available) { result.last_age=lane.consumed.last_age; result.maximum_age=lane.consumed.maximum_age; }
    if (timing_enabled && lane.consumed.observed_pending_ticket && lane.consumed.observed_pending_qpc<=now)
        result.observed_pending_age=now-lane.consumed.observed_pending_qpc;
    return result;
}
class CaptureLanes final {
public:
    struct Config {
        CaptureQueue::Config lane_queue{8192,8*1024*1024};
        CaptureSpillPool::Config spill{};
        std::uint32_t requested_budget_mib=0;
    };
    static Config budget_config(std::uint32_t mib) {
        if(mib<512||mib>2048)throw std::invalid_argument("capture queue budget must be 512..2048 MiB");
        Config c;c.requested_budget_mib=mib;c.lane_queue={2048,2*1024*1024};
        c.spill.metadata_slots=65536;c.spill.arena_bytes=16*1024*1024;c.spill.elastic=true;
        const auto fixed=sizeof(CaptureLanes)+lane_count*(sizeof(Lane)-capture_working_per_lane())
            +lane_count*CaptureQueue::storage_bytes(c.lane_queue);
        const auto bank=sizeof(CaptureQueue)+CaptureQueue::storage_bytes({c.spill.metadata_slots,c.spill.arena_bytes},true);
        const auto budget=static_cast<std::uint64_t>(mib)*1024*1024;
        if(budget<=fixed)throw std::invalid_argument("capture queue budget has no spill capacity");
        c.spill.banks=static_cast<std::size_t>((budget-fixed)/bank);
        if(c.spill.banks>CaptureSpillPool::max_bank_count)c.spill.banks=CaptureSpillPool::max_bank_count;
        if(c.spill.banks<c.spill.warm_banks)throw std::invalid_argument("capture queue budget cannot prepare warm banks");
        return c;
    }
    enum class Source : std::uint8_t { private_lane, spill_bank, planned_hp_span };
    struct ReadyRecord { std::uint64_t ticket=0; Source source=Source::private_lane; std::uint16_t index=0; };
    CaptureLanes() : CaptureLanes(Config{}) {}
    explicit CaptureLanes(Config config) : config_(config),spill_(config.spill) {
        for (std::size_t index=0;index<lane_count;++index) {
            auto& lane=lanes[index];
            lane = std::make_unique<Lane>(config.lane_queue,static_cast<std::uint32_t>(index+1),&owner_ids[index]);
            // Members are already constructed; only touch existing zeroed
            // scratch/call storage, never overwrite atomic or queue internals.
            auto* scratch = reinterpret_cast<volatile unsigned char*>(lane->scratch.data());
            for (std::size_t i=0;i<lane->scratch.size();++i) scratch[i]=0;
            auto* calls = reinterpret_cast<volatile unsigned char*>(lane->calls.data());
            for (std::size_t i=0;i<sizeof lane->calls;++i) calls[i]=0;
            auto* snapshot = reinterpret_cast<volatile unsigned char*>(&lane->snapshot);
            for (std::size_t i=0;i<sizeof lane->snapshot;++i) snapshot[i]=0;
        }
        // Standalone builds without the native TLS object use a low slot.
#ifndef ARKDPS_NATIVE_THREAD_BIRTH_TLS
        // Allocate once on the worker. Keep only a low slot so the producer
        // does not need expansion storage on first use of this optional cache.
        if constexpr (sizeof(void*) >= sizeof(std::uint64_t)) {
            const DWORD index=TlsAlloc();
            if (index<TLS_MINIMUM_AVAILABLE) birth_slot_=index;
            else if (index!=TLS_OUT_OF_INDEXES) TlsFree(index);
        }
#endif
    }
    ~CaptureLanes() {
#ifndef ARKDPS_NATIVE_THREAD_BIRTH_TLS
        if (birth_slot_!=TLS_OUT_OF_INDEXES) TlsFree(birth_slot_);
#endif
    }
    bool has_thread_birth_cache_slot() const noexcept {
#ifdef ARKDPS_NATIVE_THREAD_BIRTH_TLS
        return true;
#else
        return birth_slot_!=TLS_OUT_OF_INDEXES;
#endif
    }
    const char* thread_birth_cache_kind() const noexcept {
#ifdef ARKDPS_NATIVE_THREAD_BIRTH_TLS
        return "static_tls";
#else
        return has_thread_birth_cache_slot()?"low_tls_slot":"per_entry_query";
#endif
    }
    void poison(LaneFault fault) noexcept {
        record_lane_fault(failure,fault,&terminal_failure);
    }
    Lane* current(bool entry_unavailable=false) noexcept {
        // Store the immutable FILETIME itself. A new OS thread starts empty
        // even when its TID has been reused; lane ownership is checked below.
#ifdef ARKDPS_NATIVE_THREAD_BIRTH_TLS
        auto* const cached_birth=arkdps_thread_birth_cache();
        std::uint64_t birth=*cached_birth;
#else
        std::uint64_t birth=0;
        if (birth_slot_!=TLS_OUT_OF_INDEXES) {
            const auto last_error=GetLastError(); // TlsGetValue clears it.
            birth=reinterpret_cast<std::uintptr_t>(TlsGetValue(birth_slot_));
            SetLastError(last_error);
        }
#endif
        if (!birth) {
            FILETIME created{}, exited{}, kernel{}, user{};
            if (!GetThreadTimes(GetCurrentThread(), &created, &exited, &kernel, &user)) {
                poison(entry_unavailable?LaneFault::entry_unavailable:LaneFault::thread_identity);
                return nullptr;
            }
            birth=(std::uint64_t(created.dwHighDateTime)<<32)|created.dwLowDateTime;
#ifdef ARKDPS_NATIVE_THREAD_BIRTH_TLS
            *cached_birth=birth;
#else
            if (birth_slot_!=TLS_OUT_OF_INDEXES) {
                const auto last_error=GetLastError();
                TlsSetValue(birth_slot_,reinterpret_cast<void*>(static_cast<std::uintptr_t>(birth)));
                SetLastError(last_error);
            }
#endif
        }
        const auto tid=GetCurrentThreadId();
        for (auto& lane : lanes)
            if (lane->owner.load(std::memory_order_acquire)==tid && lane->birth.load(std::memory_order_relaxed)==birth) return lane.get();
        for (auto& lane : lanes) {
            DWORD zero=0;
            if (lane->owner.compare_exchange_strong(zero, MAXDWORD, std::memory_order_acquire)) {
                lane->birth.store(birth,std::memory_order_relaxed);
                lane->owner.store(tid, std::memory_order_release);
                return lane.get();
            }
        }
        owner_capacity_pending.store(true,std::memory_order_release);
        poison(LaneFault::threads_full); return nullptr;
    }
    // A mode-1 leave is already admitted on this executing thread. Its TID
    // cannot be reused while it is executing, so another OS birth query adds
    // no authority. An orphan with the same TID makes ownership ambiguous.
    Lane* find_admitted_current() noexcept {
        const auto tid=GetCurrentThreadId();Lane* found=nullptr;
        for(unsigned i=0;i<lane_count;++i) {
            if(owner_id(i)!=tid)continue;
            auto& lane=lanes[i];
            if(!lane->birth.load(std::memory_order_relaxed)
                    ||!lane->depth.load(std::memory_order_acquire))continue;
            if(found)return nullptr;
            found=lane.get();
        }
        return found;
    }
    bool publish(Lane& lane, const RecordHeader& header,std::size_t* encoded_bytes=nullptr,bool compact=false) noexcept {
        if(encoded_bytes)*encoded_bytes=0;
        if (header.lane>=lane_count || lanes[header.lane].get()!=&lane) { poison(LaneFault::invalid_record); return false; }
        return publish_to_lane(lane,header,failure,&spill_,&queue_failure_,&queue_failure_state_,&terminal_failure,encoded_bytes,compact);
    }
    // No live snapshot belongs to an omitted boundary. Never inspect scratch
    // from a previous (possibly nested) capture here. Timestamp samples, full
    // queues and non-simple edges fall through to ordinary publication. Only
    // advance the sampling phase on success; fallback owns it otherwise.
    // Only the payload-free, publication-free branch can supply a bare boundary.
    bool try_empty_hp_span(Lane& lane,const CallbackBoundary& h,bool timed,std::size_t* encoded_bytes) noexcept {
        if((timed && !lane.planned_timing_phase) || h.lane>=lane_count || lanes[h.lane].get()!=&lane
                || !simple_hp_topology(h))return false;
        if(encoded_bytes)*encoded_bytes=0;
        if(!append_planned_span(lane,h,encoded_bytes))return false;
        if(timed)lane.planned_timing_phase=(lane.planned_timing_phase+1)%64;
        return true;
    }
private:
    template<class Edge>
    static bool append_planned_span(Lane& lane,const Edge& input,std::size_t* encoded_bytes) noexcept {
        const PlannedHpSpan edge{input.ticket,input.ticket,input.thread_birth,input.mode_epoch,
            input.hook_id,input.lane,input.thread_id,input.phase==Phase::entry};
        const auto write=lane.planned_spans.push(edge);
        if(write!=PlannedHpSpanQueue::Write::full) {
            lane.submitted.planned_span_edges.store(
                lane.submitted.planned_span_edges.load(std::memory_order_relaxed)+1,std::memory_order_relaxed);
            if(write==PlannedHpSpanQueue::Write::created) {
                if(encoded_bytes)*encoded_bytes=PlannedHpSpanQueue::descriptor_bytes();
                lane.submitted.planned_span_records.store(
                    lane.submitted.planned_span_records.load(std::memory_order_relaxed)+1,std::memory_order_relaxed);
                update_peak_bytes(lane);
            }
            count_record(lane);
            return true;
        }
        return false;
    }
public:
    // Three-argument API remains a private-queue-only fixture/legacy entry.
    static bool publish_to_lane(Lane& lane, const RecordHeader& input, std::atomic<unsigned>& failure,
                                CaptureSpillPool* spill=nullptr,QueueFailureSnapshot* diagnostic=nullptr,
                                std::atomic<unsigned>* diagnostic_state=nullptr,
                                std::atomic<unsigned>* terminal_failure=nullptr,std::size_t* encoded_bytes=nullptr,bool compact=false) noexcept {
        if(encoded_bytes)*encoded_bytes=0;
        const auto& snapshot=lane.snapshot;
        bool keep_timestamp=false;
        if(spill && input.planned_hp_omission && !snapshot.segment_count && !snapshot.field_count
                && !snapshot.byte_count && !snapshot.checkpoint && snapshot.error==Error::ok
                && simple_planned_hp_edge(input)) {
            // Retain the original timestamp of one in 64 otherwise equivalent
            // timed boundaries per lane. A span never supplies a queue-age sample.
            if(input.captured_qpc) {
                keep_timestamp=lane.planned_timing_phase==0;
                lane.planned_timing_phase=(lane.planned_timing_phase+1)%64;
            }
            if(!keep_timestamp) {
                if(append_planned_span(lane,input,encoded_bytes))return true;
            }
        }
        lane.planned_spans.seal();
        if (snapshot.segment_count>max_segments || snapshot.field_count>max_fields || snapshot.byte_count>max_bytes
            || input.parent_checkpoint_count>invocation_depth) {
            record_lane_fault(failure,LaneFault::invalid_record,terminal_failure);
            return false;
        }
        if(snapshot.error==Error::budget_exhausted) {
            for(unsigned i=0;i<snapshot.field_count;++i)
                if(snapshot.fields[i].error!=Error::budget_exhausted&&structural_error(snapshot.fields[i].error)) {
                    record_lane_fault(failure,LaneFault::invalid_record,terminal_failure);
                    return false;
                }
            record_lane_fault(failure,LaneFault::capture_budget,terminal_failure);
            return false;
        }
        auto header=input;
        header.segment_count=snapshot.segment_count; header.field_count=snapshot.field_count;
        header.byte_count=snapshot.byte_count; header.error=snapshot.error;
        header.checkpoint=snapshot.checkpoint;
        // Header, parents and owned bytes are written directly into the
        // destination ring. Only packed descriptors use the lane workspace.
        const bool recorded=input.descriptor_version==descriptor::raw_reads;
        header.descriptor_version=recorded?descriptor::raw_reads:0;
        const auto packed=compact && !recorded ? descriptor::encode(snapshot,lane.scratch.data(),lane.scratch.size()) : 0;
        CaptureQueue::Part parts[5];
        std::size_t count=0,offset=0;
        const auto append=[&](const void* data,std::size_t size) noexcept {
            if(size){parts[count++]={data,size};offset+=size;}
        };
        append(&header,sizeof header);
        append(lane.parent_checkpoints.data(),header.parent_checkpoint_count*sizeof(ParentCheckpoint));
        if(packed) {
            header.descriptor_version=descriptor::version;
            append(lane.scratch.data(),packed);
        } else {
            append(snapshot.segments.data(),snapshot.segment_count*sizeof(Segment));
            append(snapshot.fields.data(),snapshot.field_count*sizeof(FieldState));
        }
        append(snapshot.bytes.data(),snapshot.byte_count);
        if (!lane.queue.push_parts(header.ticket,parts,count,offset)
            && !(spill && spill->try_push_parts(lane.spill_owner_tag.load(std::memory_order_relaxed),
                header.ticket,parts,count,offset,&lane.spill_cursor))) {
            unsigned empty=0;
            if(diagnostic&&diagnostic_state&&diagnostic_state->compare_exchange_strong(empty,1,std::memory_order_acq_rel)) {
                diagnostic->ticket=header.ticket;diagnostic->lane=header.lane;diagnostic->attempted_bytes=offset;
                diagnostic->private_queue=lane.queue.producer_occupancy();
                if(spill)diagnostic->spill=spill->failure_snapshot(lane.spill_owner_tag.load(std::memory_order_relaxed),offset);
                diagnostic->available=true;diagnostic_state->store(2,std::memory_order_release);
            }
            record_lane_fault(failure,LaneFault::queue_full); return false;
        }
        if(header.capture_concurrent)lane.submitted.uncertain_records.store(
            lane.submitted.uncertain_records.load(std::memory_order_relaxed)+1,std::memory_order_relaxed);
        if(encoded_bytes)*encoded_bytes=offset;
        if(keep_timestamp)lane.submitted.planned_timing_samples.store(
            lane.submitted.planned_timing_samples.load(std::memory_order_relaxed)+1,std::memory_order_relaxed);
        // Producer-side mirror stays current even when replay is far behind.
        // Forced, publication and explicit zero-finish projections have other causes.
        if(header.cold_revision && !header.projection_candidate && !header.zero_finish_cold)
            lane.submitted.ordinary_cold_edges.store(
                lane.submitted.ordinary_cold_edges.load(std::memory_order_relaxed)+1,std::memory_order_relaxed);
        const auto bytes=lane.submitted.bytes.load(std::memory_order_relaxed)+offset;
        lane.submitted.bytes.store(bytes,std::memory_order_relaxed);
        count_record(lane);
        update_peak_bytes(lane);
        return true;
    }
    static void count_record(Lane& lane) noexcept {
        const auto records=lane.submitted.records.load(std::memory_order_relaxed)+1;
        lane.submitted.records.store(records,std::memory_order_relaxed);
        const auto resident_records=records-lane.consumed.records.load(std::memory_order_acquire);
        if (resident_records>lane.submitted.peak_records.load(std::memory_order_relaxed))
            lane.submitted.peak_records.store(resident_records,std::memory_order_relaxed);
    }
    static void update_peak_bytes(Lane& lane) noexcept {
        const auto bytes=lane.submitted.bytes.load(std::memory_order_relaxed);
        const auto resident_bytes=bytes-lane.consumed.bytes.load(std::memory_order_acquire)
            +lane.planned_spans.allocated_slots()*PlannedHpSpanQueue::descriptor_bytes();
        if (resident_bytes>lane.submitted.peak_bytes.load(std::memory_order_relaxed))
            lane.submitted.peak_bytes.store(resident_bytes,std::memory_order_relaxed);
    }
    // Worker only. The expected raw prefix can be in any private or spill
    // bank; a later head is never treated as permission to skip a reserved ID.
    std::optional<ReadyRecord> next_ready(std::uint64_t expected) const noexcept {
        // Storage hint only. A later head never licenses skipping a ticket.
        if(last_ready_){const auto& previous=*last_ready_;
            const auto head=head_ticket(previous.source,previous.index);
            if(head&&*head==expected)return ReadyRecord{expected,previous.source,previous.index};
        }
        for (std::uint16_t i=0;i<lane_count;++i) {
            const auto head=lanes[i]->queue.head_ticket();
            if (head && *head==expected) {last_ready_=ReadyRecord{expected,Source::private_lane,i};return last_ready_;}
            const auto span=lanes[i]->planned_spans.peek();
            if(span && span->first_ticket==expected){last_ready_=ReadyRecord{expected,Source::planned_hp_span,i};return last_ready_;}
        }
        for (std::uint16_t i=0;i<spill_.configured_banks();++i) {
            const auto head=spill_.head_ticket(i);
            if (head && *head==expected) {last_ready_=ReadyRecord{expected,Source::spill_bank,i};return last_ready_;}
        }
        return std::nullopt;
    }
    std::optional<std::uint64_t> head_ticket(Source source,std::uint16_t index) const noexcept {
        if(source==Source::private_lane)return lanes[index]->queue.head_ticket();
        if(source==Source::spill_bank)return spill_.head_ticket(index);
        const auto span=lanes[index]->planned_spans.peek();
        if(span)return span->first_ticket;
        return std::nullopt;
    }
    std::optional<PlannedHpSpan> take_planned_hp_span(const ReadyRecord& ready,std::uint64_t limit) noexcept {
        if(ready.source!=Source::planned_hp_span || ready.index>=lane_count)return std::nullopt;
        auto& lane=*lanes[ready.index];
        const auto span=lane.planned_spans.take(ready.ticket,limit);
        if(!span)return std::nullopt;
        if(span->lane!=ready.index || span->thread_id!=lane.owner.load(std::memory_order_acquire)
                || span->thread_birth!=lane.birth.load(std::memory_order_acquire)) {
            poison(LaneFault::invalid_record);return std::nullopt;
        }
        observe_pending_head(lane,std::nullopt,0);
        const auto count=span->last_ticket-span->first_ticket+1;
        lane.consumed.records.store(lane.consumed.records.load(std::memory_order_relaxed)+count,std::memory_order_release);
        return span;
    }
    CaptureQueue::PopResult try_pop(const ReadyRecord& ready, std::uint64_t& ticket, void* destination,
                                    std::size_t capacity, std::size_t& size, Lane*& owner) noexcept {
        owner=nullptr;
        CaptureQueue::PopResult result;
        if(ready.source==Source::planned_hp_span){size=0;return CaptureQueue::PopResult::empty;}
        if (ready.source==Source::private_lane && ready.index<lane_count)
            result=lanes[ready.index]->queue.try_pop(ticket,destination,capacity,size);
        else if (ready.source==Source::spill_bank && ready.index<spill_.configured_banks())
            result=spill_.try_pop(ready.index,ticket,destination,capacity,size);
        else { poison(LaneFault::invalid_record); size=0; return CaptureQueue::PopResult::empty; }
        if (result!=CaptureQueue::PopResult::popped) return result;
        RecordHeader header;
        if (size<sizeof header) { poison(LaneFault::invalid_record); return result; }
        std::memcpy(&header,destination,sizeof header);
        if (ticket!=ready.ticket || header.ticket!=ticket || header.lane>=lane_count) {
            poison(LaneFault::invalid_record); return result;
        }
        auto& lane=*lanes[header.lane];
        if (header.thread_birth!=lane.birth.load(std::memory_order_acquire)
            || (ready.source==Source::private_lane && ready.index!=header.lane)
            || (ready.source==Source::spill_bank && spill_.bank_owner(ready.index)!=lane.spill_owner_tag.load(std::memory_order_acquire))) {
            poison(LaneFault::invalid_record); return result;
        }
        owner=&lane;
        if (ready.source==Source::spill_bank) spill_.reap_empty(ready.index);
        // Metrics are intentionally left to engine, exactly once per record.
        return result;
    }
    // Worker must also prove its replay invocation stack for this lane is
    // empty. Reclamation is not a timer, a TID guess or a game-thread syscall.
    bool reclaim_terminated(std::size_t index, bool replay_clear) noexcept {
        if (index>=lane_count || !replay_clear) return false;
        auto& lane=*lanes[index];
        const auto tid=lane.owner.load(std::memory_order_acquire);
        if (!tid || tid==MAXDWORD || lane.depth.load(std::memory_order_acquire)
            || lane.suppressed_depth.load(std::memory_order_acquire)
            || lane.queue.head_ticket() || lane.planned_spans.peek()) return false;
        const auto tag=lane.spill_owner_tag.load(std::memory_order_acquire);
        // Empty assigned banks still retain an owner; release these under the
        // pool's writer exclusion before deciding that a tag is quiescent.
        for (std::size_t bank=0;bank<spill_.configured_banks();++bank)
            if (spill_.bank_owner(bank)==tag) spill_.reap_empty(bank);
        if (spill_.has_owner_pending(tag)) return false;
        if (lane.submitted.records.load(std::memory_order_acquire)!=lane.consumed.records.load(std::memory_order_acquire)
            || lane.submitted.bytes.load(std::memory_order_acquire)!=lane.consumed.bytes.load(std::memory_order_acquire)) return false;
        const auto birth=lane.birth.load(std::memory_order_acquire);
        if (lane.worker_thread_handle && (lane.worker_handle_tid!=tid || lane.worker_handle_birth!=birth)) {
            CloseHandle(lane.worker_thread_handle); lane.worker_thread_handle=nullptr;
        }
        bool terminated=false;
        if (!lane.worker_thread_handle) {
            lane.worker_thread_handle=OpenThread(SYNCHRONIZE|THREAD_QUERY_LIMITED_INFORMATION,FALSE,tid);
            if (!lane.worker_thread_handle) {
                if (GetLastError()!=ERROR_INVALID_PARAMETER) return false;
                terminated=true; // No thread currently has this nonzero ID.
            } else { lane.worker_handle_tid=tid; lane.worker_handle_birth=birth; }
        }
        if (lane.worker_thread_handle) {
            FILETIME created{},exited{},kernel{},user{};
            if (!GetThreadTimes(lane.worker_thread_handle,&created,&exited,&kernel,&user)) return false;
            const auto actual=(std::uint64_t(created.dwHighDateTime)<<32)|created.dwLowDateTime;
            // A reused TID with another creation time proves the ORIGINAL
            // owner ended; it grants no access to the replacement thread.
            terminated=actual!=birth || WaitForSingleObject(lane.worker_thread_handle,0)==WAIT_OBJECT_0;
        }
        if (!terminated) return false;
        auto expected=tid;
        if (!lane.owner.compare_exchange_strong(expected,MAXDWORD,std::memory_order_acq_rel)) return false;
        if (lane.birth.load(std::memory_order_acquire)!=birth || lane.depth.load(std::memory_order_acquire)
            || lane.suppressed_depth.load(std::memory_order_acquire)
            || lane.queue.head_ticket() || lane.planned_spans.peek() || spill_.has_owner_pending(tag)) {
            lane.owner.store(tid,std::memory_order_release); return false;
        }
        const auto next=static_cast<std::uint64_t>(tag)+lane_count;
        if (next>CaptureSpillPool::owner_mask) {
            poison(LaneFault::owner_tag_exhausted); lane.owner.store(tid,std::memory_order_release); return false;
        }
        if (lane.worker_thread_handle) { CloseHandle(lane.worker_thread_handle); lane.worker_thread_handle=nullptr; }
        // This slot's metrics now belong only to its next birth/generation.
        lane.planned_spans.discard_quiescent();
        reset_planned_counters(lane);
        lane.submitted.uncertain_records.store(0,std::memory_order_relaxed);
        lane.submitted.ordinary_cold_edges.store(0,std::memory_order_relaxed);
        lane.submitted.records.store(0,std::memory_order_relaxed); lane.submitted.bytes.store(0,std::memory_order_relaxed);
        lane.submitted.peak_records.store(0,std::memory_order_relaxed); lane.submitted.peak_bytes.store(0,std::memory_order_relaxed);
        lane.consumed.records.store(0,std::memory_order_relaxed); lane.consumed.bytes.store(0,std::memory_order_relaxed);
        lane.consumed.observed_pending_qpc=lane.consumed.observed_pending_ticket=0;
        lane.consumed.last_age=lane.consumed.maximum_age=lane.consumed.age_samples=0;
        lane.generation.fetch_add(1,std::memory_order_relaxed);
        lane.spill_cursor=CaptureSpillPool::ProducerCursor{};
        lane.spill_owner_tag.store(static_cast<std::uint32_t>(next),std::memory_order_relaxed);
        lane.birth.store(0,std::memory_order_relaxed);
        lane.owner.store(0,std::memory_order_release);
        return true;
    }
    CaptureSpillPool& spill_pool() noexcept { return spill_; }
    // Only the consumer can prepare storage. If it stalls, even a mostly
    // unused elastic queue can run out of the four ready banks. Estimate a
    // short interruption from actual bytes, never from diagnostic sampling.
    // This does not change queue capacity, producer admission or watermarks.
    struct SpillReserve {
        std::uint64_t sampled_at=0,bytes=0;
        std::size_t keep=0;
        bool initialized=false;
        bool due(std::uint64_t now)const noexcept{return !initialized||now-sampled_at>=500;}
        void sample(std::uint64_t now,std::uint64_t total,const CaptureSpillPool::Config& config)noexcept {
            if(!due(now))return;
            const auto elapsed=now-sampled_at;
            keep=0;
            if(initialized&&total>=bytes&&elapsed<=1500){
                // Cover the observed 6.22 s reporting gap as a stress case,
                // with a strict ceiling even on the largest queue setting.
                const auto limit=(std::min)(std::size_t{12},config.banks/4);
                const auto demand=static_cast<double>(total-bytes)*6500/elapsed;
                while(keep<limit && keep*config.arena_bytes<demand)++keep;
            }
            bytes=total;sampled_at=now;initialized=true;
        }
    };
    void maintain_spill()noexcept{
        if(config_.requested_budget_mib&&config_.spill.elastic){
            const auto now=GetTickCount64();
            if(reserve_.due(now)){
                std::uint64_t total=0;
                for(const auto& lane:lanes)total+=lane->submitted.bytes.load(std::memory_order_relaxed);
                reserve_.sample(now,total,config_.spill);
            }
        }
        spill_.maintain(reserve_.keep);
    }
    class EntryPin {
    public:
        explicit EntryPin(CaptureLanes& lanes) noexcept : lanes_(lanes) {
            if (!lanes.enabled.load(std::memory_order_relaxed)) return;
            lanes.entry_pins_.fetch_add(1,std::memory_order_seq_cst);
            if (lanes.enabled.load(std::memory_order_seq_cst)) admitted_=true;
            else lanes.entry_pins_.fetch_sub(1,std::memory_order_release);
        }
        ~EntryPin() {
            if (admitted_) lanes_.entry_pins_.fetch_sub(1,std::memory_order_release);
        }
        EntryPin(const EntryPin&)=delete;
        EntryPin& operator=(const EntryPin&)=delete;
        explicit operator bool() const noexcept { return admitted_; }
    private:
        CaptureLanes& lanes_;
        bool admitted_=false;
    };
    bool calls_quiescent() const noexcept {
        // The worker closes enabled before checking pins. An entry that has
        // already set a lane depth can then release its pin; its leave owns
        // that lane until the last queue publish has completed. A filtered
        // support call still has a pending leave that owns its lane index.
        return !entry_pins_.load(std::memory_order_seq_cst) && std::all_of(lanes.begin(),lanes.end(),[](const auto& lane) {
            return lane->depth.load(std::memory_order_acquire)==0
                && lane->suppressed_depth.load(std::memory_order_acquire)==0;
        });
    }
    // Worker only, with callback ingress closed and all admitted writers gone.
    void discard_quiescent() noexcept {
        for (auto& lane : lanes) {
            lane->queue.discard_quiescent();
            lane->planned_spans.discard_quiescent();
            lane->spill_cursor=CaptureSpillPool::ProducerCursor{};
            lane->consumed.records.store(lane->submitted.records.load(std::memory_order_relaxed),std::memory_order_relaxed);
            lane->consumed.bytes.store(lane->submitted.bytes.load(std::memory_order_relaxed),std::memory_order_relaxed);
            lane->consumed.observed_pending_qpc=lane->consumed.observed_pending_ticket=0;
        }
        spill_.discard_quiescent();
        reserve_={};
        last_ready_.reset();
        queue_failure_state_.store(0,std::memory_order_relaxed);
        pending_publication.store(0,std::memory_order_relaxed);
        worker_publication.store(0,std::memory_order_relaxed);
        publication_claim.store(0,std::memory_order_relaxed);
        attempt_request=0;
        publication_attempts.store(0,std::memory_order_relaxed);
        minimum_publication_ticket.store(0,std::memory_order_relaxed);
    }
    // Only after ingress closes, old writers return, and their queued bytes
    // are discarded. Live threads can then acquire a fresh lane on next entry.
    bool reset_quiescent_owners() noexcept {
        if(enabled.load(std::memory_order_acquire)||!calls_quiescent())return false;
        for(const auto& lane:lanes) {
            const auto tag=lane->spill_owner_tag.load(std::memory_order_relaxed);
            if(lane->queue.head_ticket()||lane->planned_spans.peek()||spill_.has_owner_pending(tag))return false;
            if(static_cast<std::uint64_t>(tag)+lane_count>CaptureSpillPool::owner_mask) {
                poison(LaneFault::owner_tag_exhausted);return false;
            }
        }
        for(auto& lane:lanes) {
            lane->planned_spans.discard_quiescent();
            reset_planned_counters(*lane);
            if(lane->worker_thread_handle)CloseHandle(lane->worker_thread_handle);
            lane->worker_thread_handle=nullptr;lane->worker_handle_tid=0;lane->worker_handle_birth=0;
            lane->submitted.uncertain_records.store(0,std::memory_order_relaxed);
            lane->submitted.ordinary_cold_edges.store(0,std::memory_order_relaxed);
            lane->submitted.records.store(0,std::memory_order_relaxed);lane->submitted.bytes.store(0,std::memory_order_relaxed);
            lane->submitted.peak_records.store(0,std::memory_order_relaxed);lane->submitted.peak_bytes.store(0,std::memory_order_relaxed);
            lane->consumed.records.store(0,std::memory_order_relaxed);lane->consumed.bytes.store(0,std::memory_order_relaxed);
            lane->consumed.observed_pending_qpc=lane->consumed.observed_pending_ticket=0;
            lane->consumed.last_age=lane->consumed.maximum_age=lane->consumed.age_samples=0;
            lane->generation.fetch_add(1,std::memory_order_relaxed);
            lane->spill_cursor=CaptureSpillPool::ProducerCursor{};
            lane->spill_owner_tag.store(lane->spill_owner_tag.load(std::memory_order_relaxed)+lane_count,std::memory_order_relaxed);
            lane->birth.store(0,std::memory_order_relaxed);lane->owner.store(0,std::memory_order_release);
        }
        owner_capacity_pending.store(false,std::memory_order_release);
        return true;
    }
    QueueMemoryStatus memory_status()const noexcept {
        QueueMemoryStatus s;s.enabled=config_.requested_budget_mib!=0;s.requested_budget_mib=config_.requested_budget_mib;
        s.budget_bytes=static_cast<std::uint64_t>(config_.requested_budget_mib)*1024*1024;
        const auto c=spill_.capacity();s.maximum_banks=static_cast<std::uint32_t>(c.banks);
        s.prepared_banks=spill_.prepared_banks();s.free_banks=spill_.free_banks();
        const auto fixed=sizeof(CaptureLanes)+lane_count*(sizeof(Lane)-capture_working_per_lane())+lane_count*CaptureQueue::storage_bytes(config_.lane_queue);
        const auto bank=sizeof(CaptureQueue)+CaptureQueue::storage_bytes({c.metadata_slots,c.arena_bytes},c.elastic);
        s.maximum_storage_bytes=fixed+c.banks*bank;s.prepared_storage_bytes=fixed+s.prepared_banks*bank;
        s.fixed_capture_working_bytes=lane_count*capture_working_per_lane();
        s.slot_capacity=lane_count*config_.lane_queue.metadata_slots+c.banks*c.metadata_slots;
        s.arena_capacity=lane_count*config_.lane_queue.arena_bytes+c.banks*c.arena_bytes;
        s.prepared_slot_capacity=lane_count*config_.lane_queue.metadata_slots+s.prepared_banks*c.metadata_slots;
        s.prepared_arena_capacity=lane_count*config_.lane_queue.arena_bytes+s.prepared_banks*c.arena_bytes;
        s.trimmed=spill_.trimmed();s.prepare_failures=spill_.prepare_failures();return s;
    }
    QueueFailureSnapshot queue_failure_snapshot()const noexcept {
        return queue_failure_state_.load(std::memory_order_acquire)==2?queue_failure_:QueueFailureSnapshot{};
    }
private:
    // All 16 TIDs fit in one cache line. Allocate this before the lanes so
    // the backing slots also outlive their destructors. No shadow table.
    alignas(64) std::array<std::atomic<DWORD>,lane_count> owner_ids{};
public:
    DWORD owner_id(unsigned index) const noexcept {
        return owner_ids[index].load(std::memory_order_acquire);
    }
    std::array<std::unique_ptr<Lane>, lane_count> lanes;
    std::atomic<unsigned> failure{0};
    std::atomic<unsigned> terminal_failure{0};
    // Capacity is independent of the first diagnostic cause: an already
    // admitted entry can exhaust owners after another recoverable fault.
    std::atomic<bool> owner_capacity_pending{false};
    std::atomic<std::uint64_t> reserved{0};
    std::atomic<bool> enabled{false};
    // Host writes minimum then pending revision; worker clears only by CAS of
    // the exact served revision, so a concurrent fresh mark cannot be lost.
    std::atomic<std::uint64_t> request_serial{0}, pending_publication{0}, minimum_publication_ticket{0};
    // Keep the pending request visible to the worker (including retention
    // suppression). Only the matching revision defers the optional producer
    // projection. Forced event evidence is independent of this decision.
    std::atomic<std::uint64_t> worker_publication{0};
    std::uint64_t producer_request() const noexcept {
        const auto request=pending_publication.load(std::memory_order_acquire);
        return request && worker_publication.load(std::memory_order_acquire)!=request
            && pending_publication.load(std::memory_order_acquire)==request ? request : 0;
    }
    std::atomic<std::uint64_t> publication_claim{0};
    std::atomic<unsigned> publication_attempts{0};
    // Accessed only by the exclusive producer claim owner, or at quiescent
    // reset. A delayed old claim must never spend the new request's budget.
    std::uint64_t attempt_request=0;
private:
    static void reset_planned_counters(Lane& lane) noexcept {
        lane.planned_spans.reset_quiescent();
        lane.planned_timing_phase=0;
        lane.submitted.planned_span_edges.store(0,std::memory_order_relaxed);
        lane.submitted.planned_span_records.store(0,std::memory_order_relaxed);
        lane.submitted.planned_timing_samples.store(0,std::memory_order_relaxed);
    }
#ifndef ARKDPS_NATIVE_THREAD_BIRTH_TLS
    DWORD birth_slot_=TLS_OUT_OF_INDEXES;
#endif
    std::atomic<unsigned> entry_pins_{0};
    static constexpr std::size_t capture_working_per_lane()noexcept {
        return sizeof(decltype(Lane::calls))+sizeof(decltype(Lane::snapshot))
            +sizeof(decltype(Lane::parent_checkpoints))+sizeof(decltype(Lane::scratch));
    }
    const Config config_;
    CaptureSpillPool spill_;
    SpillReserve reserve_;
    mutable std::optional<ReadyRecord> last_ready_;
    QueueFailureSnapshot queue_failure_;
    std::atomic<unsigned> queue_failure_state_{0};
};
inline bool capture_read(void*, std::uintptr_t address, void* target, std::size_t bytes) noexcept {
    if (!bytes) return true;
    if (!address || address+bytes<address) return false;
    SIZE_T actual=0;
    return ReadProcessMemory(GetCurrentProcess(), reinterpret_cast<void*>(address), target, bytes, &actual)
        && actual==bytes;
}

// Callback-local, never shared with a replay or a publication snapshot.
struct SystemReadTiming {
    std::uint64_t reads=0,ticks=0,queries=0,pages=0,accepted=0,query_ticks=0;
    bool valid=true;
};

#ifdef ARKDPS_OBSERVED_PAGE_READ
extern "C" int arkdps_observed_page_copy(void*, const void*, SIZE_T) noexcept;

// x64 Windows uses 4 KiB base pages. Tags live only until this particular
// capture_scope_point returns. They never hold bytes or authorize an unguarded
// load. Every field, including each closing guard, is read live in plan order.
struct ObservedPages {
    std::uintptr_t tags[64];
    // One collision must not repeatedly evict the clock or a common root.
    // Only page numbers survive within this observation, never their bytes.
    std::uintptr_t previous[64];
    // A few buckets contain three or more pages. Keep the displaced page
    // numbers within this observation. A full list only costs another read.
    std::uintptr_t displaced[8];
    unsigned used=0;
    std::uintptr_t* extra(std::uintptr_t page) noexcept {
        for(unsigned i=0;i<used;++i)if(displaced[i]==page)return displaced+i;
        return nullptr;
    }
    void insert(std::uintptr_t page,unsigned index) noexcept {
        if(previous[index] && used<8)displaced[used++]=previous[index];
        previous[index]=tags[index];
        tags[index]=page;
    }
    SystemReadTiming* timing=nullptr;
    PageRequests::Window requests{};
    std::uint64_t accessed=0;
    // Optional, bounded validation of already planned pages in the current
    // process. Never read field bytes early. Missing, nonresident, protected
    // and unexpected pages all stay on the ordinary first-read path.
    void prepare(const std::uintptr_t* fixed,unsigned count,const Context& context,
                 const DirectReads& direct,bool leave) noexcept {
        // Fixed scope fields and direct roots have priority. Leave excess
        // predictions on the ordinary first-read path, including at max_roots.
        constexpr unsigned limit=51;
        if(count>24 || (count && !fixed) || (!count && !direct.mask && !direct.clock)
                     || (requests.cursor && requests.cursor->count>requests.limit))return;
        PSAPI_WORKING_SET_EX_INFORMATION points[limit]{};
        for(unsigned i=0;i<count;++i)points[i].VirtualAddress=reinterpret_cast<void*>(fixed[i]<<12);
        const auto add=[&](std::uintptr_t at) noexcept {
            if(count<limit && at>=65536 && at<=0x00007fffffffffffULL)
                points[count++].VirtualAddress=reinterpret_cast<void*>(at);
        };
        const auto valid=leave?context.entry_valid:context.args_valid;
        const auto& roots=leave?context.entry_refs:context.args;
        for(unsigned active=direct.mask&valid,i=0;active;active>>=1,++i) {
            if((active&1) && roots[i]>=65536 && roots[i]<=UINTPTR_MAX-direct.offsets[i])
                add(roots[i]+direct.offsets[i]);
        }
        if(direct.clock && (context.globals_valid&1))add(context.globals[0]);
        if(requests.cursor)
            for(unsigned i=0;i<requests.cursor->count;++i)add(requests.list[i]<<12);
        if(count<2)return;
        LARGE_INTEGER begin{},end{};
        const bool started=timing && QueryPerformanceCounter(&begin);
        const bool ok=QueryWorkingSetEx(GetCurrentProcess(),points,static_cast<DWORD>(count*sizeof(points[0])));
        if(timing) {
            ++timing->queries;
            timing->pages+=count;
            if(!QueryPerformanceCounter(&end) || !started || end.QuadPart<begin.QuadPart)timing->valid=false;
            else timing->query_ticks+=static_cast<std::uint64_t>(end.QuadPart-begin.QuadPart);
        }
        if(!ok)return;
        for(unsigned i=0;i<count;++i) {
            const auto& a=points[i].VirtualAttributes;
            if(!a.Valid || a.Bad || a.LargePage ||
               (a.Win32Protection!=PAGE_READWRITE && a.Win32Protection!=PAGE_READONLY))continue;
            if(timing)++timing->accepted;
            const auto page=reinterpret_cast<std::uintptr_t>(points[i].VirtualAddress)>>12;
            const auto index=PageRequests::bucket(page);
            if(tags[index]!=page && previous[index]!=page && !extra(page))insert(page,index);
        }
    }
    static bool read(void* state, std::uintptr_t address, void* target, std::size_t bytes) noexcept {
        return read_impl<false>(state,address,target,bytes);
    }
    static bool measured(void* state, std::uintptr_t address, void* target, std::size_t bytes) noexcept {
        return read_impl<true>(state,address,target,bytes);
    }
private:
    template<bool Measure>
    static bool system_read(void* state,std::uintptr_t address,void* target,std::size_t bytes) noexcept {
        if constexpr(Measure) {
            auto* timing=static_cast<ObservedPages*>(state)->timing;
            // Do not count local short circuits as ReadProcessMemory calls.
            if(timing && bytes && address && address<=UINTPTR_MAX-bytes) {
                LARGE_INTEGER begin{},end{};
                const auto started=QueryPerformanceCounter(&begin);
                const bool ok=capture_read(nullptr,address,target,bytes);
                if(!QueryPerformanceCounter(&end) || !started || end.QuadPart<begin.QuadPart)timing->valid=false;
                else {
                    ++timing->reads;
                    timing->ticks+=static_cast<std::uint64_t>(end.QuadPart-begin.QuadPart);
                }
                return ok;
            }
        }
        return capture_read(nullptr,address,target,bytes);
    }
    template<bool Measure>
    static bool read_impl(void* state, std::uintptr_t address, void* target, std::size_t bytes) noexcept {
        constexpr std::size_t page_size = 4096;
        if (address < 65536 || address > UINTPTR_MAX - bytes || !bytes || bytes > 256 ||
            (address & (page_size - 1)) + bytes > page_size)
            return system_read<Measure>(state, address, target, bytes);
        const auto page = address >> 12;
        auto& pages = *static_cast<ObservedPages*>(state);
        const auto index = PageRequests::bucket(page);
        pages.accessed |= std::uint64_t{1}<<index;
        auto& tag = pages.tags[index];
        auto& prior = pages.previous[index];
        if (auto* slot = tag == page ? &tag : prior == page ? &prior : pages.extra(page)) {
            if (arkdps_observed_page_copy(target, reinterpret_cast<const void*>(address), bytes)) return true;
            *slot = 0;
            return false;
        }
        if (!system_read<Measure>(state, address, target, bytes)) return false;
        pages.insert(page,index);
        if(pages.requests.cursor && page<=0x7ffffffffULL)pages.requests.remember(page);
        return true;
    }
};
#endif

// The entry frame itself supplies one observation: reading its stack member
// already accessed that page. Reuse it only for words on this same entry.
// Never borrow a page from a caller, an earlier callback or a return.
class EntryWords {
public:
    explicit EntryWords(const std::uint64_t& slot) noexcept : stack_(slot) {
#ifdef ARKDPS_OBSERVED_PAGE_READ
        observed_=reinterpret_cast<std::uintptr_t>(&slot)>>12;
#endif
    }
    bool read(std::size_t offset,std::uint64_t& word) noexcept {
        if(!stack_ || stack_>UINTPTR_MAX-offset)return false;
        const auto address=stack_+offset;
#ifdef ARKDPS_OBSERVED_PAGE_READ
        if(address>=65536 && address<=UINTPTR_MAX-sizeof word &&
                (address&4095)<=4096-sizeof word) {
            const auto page=address>>12;
            if(observed_==page) {
                if(arkdps_observed_page_copy(&word,reinterpret_cast<const void*>(address),sizeof word))
                    return true;
                observed_=0;
                return false;
            }
            if(!capture_read(nullptr,address,&word,sizeof word))return false;
            observed_=page;
            return true;
        }
#endif
        return capture_read(nullptr,address,&word,sizeof word);
    }
private:
    std::uint64_t stack_;
#ifdef ARKDPS_OBSERVED_PAGE_READ
    std::uintptr_t observed_;
#endif
};
} // namespace arkdps::capture
