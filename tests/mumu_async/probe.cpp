// Android-only test library, linked to our arithmetic fixture. The measured
// thread calls no controller API. Each record owns every value before return.
#include "../../native_pc/native_event_runtime/capture_queue.h"
#include "../../native_pc/native_event_runtime/engine_worker.h"
#include "owned_plan.h"
#include <jni.h>
#include <array>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <sstream>
#include <thread>
#include <time.h>
#include <unistd.h>
#include <vector>

#define EXPORT extern "C" __attribute__((visibility("default")))
using U = std::uint64_t;
using arkdps::capture::CaptureQueue;
extern "C" U mumu_batch(std::uint32_t, std::uint32_t);
extern "C" U owned_scene();
extern "C" U owned_frame();
std::string owned_worker_replay(const std::string& records);

EXPORT jlong Java_org_arkdps_owned_armprobe_MainActivity_selfCheck(JNIEnv*, jclass) {
    return static_cast<jlong>(mumu_batch(0, 1));
}

namespace {
struct Record {
    U ticket, kind, phase, id, parent, depth;
    U data[12];
};
static_assert(sizeof(Record)==18*sizeof(U));
struct Frame { U kind,id,parent; const volatile U *address,*target; };
struct Result { Record record; std::size_t size; };
struct Run {
    CaptureQueue queue;
    std::unique_ptr<OwnedPlan> plan=std::make_unique<OwnedPlan>();
    bool reject=false,miss_checkpoint=false;
    U planned_bytes=0,plan_reads=0;
    U preclose=0,last_id=0;
    std::array<U,4> replay{}, kinds{};
    unsigned open=0;
    std::atomic<bool> done{false};
    std::array<Frame, 4> stack{};
    unsigned depth=0;
    U ticket=0,id=0,accepted=0,copied=0,bytes=0;
    int error=0;
    bool bad_read=false;
    std::vector<Result> drained;
    explicit Run(unsigned slots) : queue({slots, slots*sizeof(Record)}) {}
    void publish(Record& record,unsigned length) noexcept {
        const auto n=(6+length)*sizeof(U);
        if (!queue.push(record.ticket,&record,n)) {error=1;return;}
        ++accepted;
        bytes+=n;
        copied+=length*sizeof(U);
    }
    bool hp_edge(const Frame& frame, unsigned phase, Record& row, unsigned& length) noexcept {
        using Hp = OwnedPlan::Hp;
        auto* data = row.data;
        data[0]=gettid();
        data[1]=owned_frame();
        if (!data[1]) return false;
        if (frame.kind==7) {
            if (!plan->hp(Hp::setter,phase,frame.id,frame.parent,frame.address,data+2,false))
                return false;
            ++plan_reads;
            planned_bytes+=16;
            length=4;
            return true;
        }
        U target[2];
        if (!plan->hp(Hp::modifier,phase,frame.id,frame.parent,frame.address,data+2,false) ||
            !plan->hp(Hp::target,phase,frame.id,frame.parent,frame.target,target,false) ||
            target[0]!=data[3]) return false;
        plan_reads+=2;
        planned_bytes+=56;
        data[7]=target[1];
        length=8;
        if (!phase && frame.parent) {
            const auto& parent=stack[depth-2];
            if (parent.kind!=6 || !parent.address ||
                !plan->hp(Hp::parent_delta,phase,frame.id,frame.parent,
                          parent.address+4,data+8,miss_checkpoint)) return false;
            ++plan_reads;
            planned_bytes+=8;
            ++length;
        }
        return true;
    }
    // Called only by the same EngineWorker used by both PC entrances.
    bool consume(bool delayed) noexcept {
        try { return drain(delayed); }
        catch (...) { bad_read=true;return false; }
    }
    bool drain(bool delayed) {
        if (bad_read || (delayed && !done.load(std::memory_order_acquire))) return false;
        for (unsigned i=0;i<64;++i) {
            U t=0; Result row{};
            auto status=queue.try_pop(t,&row.record,sizeof(row.record),row.size);
            if (status==CaptureQueue::PopResult::empty) return false;
            const auto& edge=row.record;
            if (status!=CaptureQueue::PopResult::popped || t!=edge.ticket ||
                    t!=drained.size()+1 || row.size<6*sizeof(U) || row.size%sizeof(U)) {
                bad_read=true;return false;
            }
            constexpr unsigned words[][2]={{0,0},{12,1},{1,4},{2,1},{3,3},{3,3},{8,8},{4,4}};
            if (!edge.kind || edge.kind>7 || edge.phase>1 ||
                row.size!=(6+words[edge.kind][edge.phase]+
                           (edge.kind==6 && !edge.phase && edge.parent))*sizeof(U)) {
                bad_read=true;return false;
            }
            if (edge.phase==0) {
                if (open==replay.size() || edge.id!=++last_id || edge.depth!=open+1 ||
                        edge.parent!=(open?replay[open-1]:0)) {bad_read=true;return false;}
                kinds[open]=edge.kind;
                replay[open++]=edge.id;
            } else {
                if (edge.phase!=1 || !open || edge.depth!=open || edge.id!=replay[open-1] ||
                    edge.kind!=kinds[open-1] || edge.parent!=(open>1?replay[open-2]:0)) {
                    bad_read=true;return false;
                }
                --open;
            }
            if (!done.load(std::memory_order_acquire)) ++preclose;
            drained.push_back(row);
        }
        return true;
    }
};
thread_local Run* current=nullptr;
std::mutex owner;
std::string answer;
U ns(clockid_t clock) {
    timespec t{};
    if (clock_gettime(clock,&t)!=0) return 0;
    return U(t.tv_sec)*1000000000+t.tv_nsec;
}
}

// Each pointer is valid solely in the matched fixture call. For the 32-byte
// aggregate x8 belongs to entry. Never assume that the callee preserves x8.
EXPORT void owned_edge(unsigned kind, unsigned phase, const U* x, const U* stack,
                       const double* d0, const double* d1) noexcept {
    auto* r=current;
    if (!r || r->error) return;
    if (kind<1 || kind>7 || phase>1 || (!phase && r->depth==r->stack.size()) ||
            (phase && (!r->depth || r->stack[r->depth-1].kind!=kind))) {r->error=2;return;}
    if (!phase) {
        auto& frame=r->stack[r->depth];
        frame={kind,++r->id,r->depth?r->stack[r->depth-1].id:0,nullptr,nullptr};
        if (kind>=6) frame.address=reinterpret_cast<const volatile U*>(x[0]);
        if (kind==6) frame.target=reinterpret_cast<const volatile U*>(x[1]);
        if (kind==2 || kind==4 || kind==5)
            frame.address=reinterpret_cast<const volatile U*>(x[kind==2?8:1]);
        ++r->depth;
    }
    const auto frame=r->stack[r->depth-1];
    Record row{++r->ticket,kind,phase,frame.id,frame.parent,r->depth,{}};
    unsigned length=1;
    if (kind>=6) {
        if (!r->hp_edge(frame,phase,row,length)) {r->error=3;return;}
    } else if (kind==3) {
        row.data[0]=static_cast<U>(*d0*4);
        if (!phase) { row.data[1]=static_cast<U>(*d1*4);length=2; }
    } else if (kind==1 && !phase) {
        std::memcpy(row.data,x,8*sizeof(U));
        std::memcpy(row.data+8,stack,4*sizeof(U));
        length=12;
    } else if ((kind==2 && phase) || kind>=4) {
        const bool aggregate=kind==2;
        if (!aggregate) row.data[0]=x[0];
        if (!r->plan->copy(kind,phase,frame.id,frame.parent,frame.address,
                           row.data+(aggregate?0:1),r->reject)) {r->error=3;return;}
        r->planned_bytes+=aggregate?32:16;
        ++r->plan_reads;
        length=aggregate?4:3;
    } else {
        row.data[0]=x[0];
    }
    r->publish(row,length);
    if (phase) --r->depth;
}

namespace {
struct WorkerScope {
    arkdps::EngineWorker worker;
    ~WorkerScope() { worker.close(nullptr); }
};

std::string records_json(const Run& run) {
    std::ostringstream out;
    out<<'[';
    for (const auto& item:run.drained) {
        const auto& v=item.record;
        if (v.ticket>1) out<<',';
        out<<'['<<v.ticket<<','<<v.kind<<','<<v.phase<<','<<v.id<<','<<v.parent<<','<<v.depth;
        for (std::size_t j=0;j<item.size/sizeof(U)-6;++j) {
            out<<',';
            if (v.kind==6 && (j==6 || j==8)) out<<static_cast<std::int64_t>(v.data[j]);
            else out<<v.data[j];
        }
        out<<']';
    }
    out<<']';
    return out.str();
}
}

// The producer never waits for the consumer, a VM or an RPC. A new scene
// always starts with a fresh queue and worker, including after invalidation.
EXPORT const char* owned_run(unsigned first,unsigned count,unsigned mode,unsigned slots) noexcept try {
    std::lock_guard<std::mutex> lock(owner);
    const bool ledger=mode==4 || mode==5;
    if (!count || count>512 || !slots || slots>8192 || mode>5 || (ledger && count!=1)) return "{}";
    Run run(slots);
    if (!run.plan->valid()) return "{}";
    run.reject=mode==3;
    run.miss_checkpoint=mode==5;
    run.drained.reserve(count*10);
    U total=0,cpu=0,wall=0,vm_ns=0;
    int producer=0,consumer=0,vm_thread=0;
    WorkerScope scope;
    scope.worker.start([&]{consumer=gettid();},[&]{return run.consume(mode==2 || ledger);});
    scope.worker.wait_initialized();
    std::thread source([&]{
        producer=gettid();
        current=&run;
        const auto start=ns(CLOCK_MONOTONIC), before=ns(CLOCK_THREAD_CPUTIME_ID);
        total=ledger?owned_scene():mumu_batch(first,count);
        const auto after=ns(CLOCK_THREAD_CPUTIME_ID), end=ns(CLOCK_MONOTONIC);
        if (before && start && before<after && start<end) {
            cpu=after-before;
            wall=end-start;
        } else run.error=4;
        current=nullptr;
        run.done.store(true,std::memory_order_release);
    });
    source.join();
    std::string result="null";
    auto rows=scope.worker.submit([&]{
        while (run.consume(false)) {}
        if (mode && !run.error && (run.bad_read || run.depth || run.open ||
            run.ticket!=(ledger?8:10ULL*count) || run.accepted!=run.drained.size())) run.error=5;
        if (run.error || !mode) return std::string("[]");
        auto records=records_json(run);
        if (ledger) {
            vm_thread=gettid();
            const auto start=ns(CLOCK_MONOTONIC);
            try { result=owned_worker_replay(records); }
            catch (...) { run.error=6;return std::string("[]"); }
            vm_ns=ns(CLOCK_MONOTONIC)-start;
        }
        return records;
    });
    std::ostringstream out;
    out<<"{\"cpu_ns\":"<<cpu<<",\"wall_ns\":"<<wall<<",\"producer\":"<<producer
       <<",\"consumer\":"<<consumer<<(ledger?",\"final_hp\":":",\"total\":")<<total;
    if (ledger)
        out<<",\"vm_thread\":"<<vm_thread<<",\"vm_ns\":"<<vm_ns<<",\"device_c8\":"<<result;
    out<<",\"error\":"<<run.error
       <<",\"attempted\":"<<run.ticket<<",\"accepted\":"<<run.accepted
       <<",\"drained\":"<<run.drained.size()<<",\"depth\":"<<run.depth
       <<",\"preclose\":"<<run.preclose<<",\"plan_reads\":"<<run.plan_reads
       <<",\"planned_bytes\":"<<run.planned_bytes<<",\"open\":"<<run.open
       <<",\"payload_bytes\":"<<run.copied<<",\"queue_bytes\":"<<run.bytes
       <<",\"published\":"<<(mode && !run.error?run.ticket:0)<<",\"records\":"<<rows<<'}';
    answer=out.str();
    return answer.c_str();
} catch (...) {
    return "{}";
}
