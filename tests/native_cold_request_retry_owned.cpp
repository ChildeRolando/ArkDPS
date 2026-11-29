#include "engine_capture_pipeline.h"
#include "owned_replay_view.h"
#include <cassert>
#include <iostream>
using namespace arkdps::capture;
using Json=nlohmann::json;
struct OwnedMemory {std::uint64_t word=42;unsigned reads=0;bool mutate=false;};
bool read(void* state,std::uintptr_t address,void* out,std::size_t size) noexcept {
 auto& m=*static_cast<OwnedMemory*>(state);++m.reads;
 if(m.mutate&&m.reads==2)++m.word;
 if(address!=reinterpret_cast<std::uintptr_t>(&m.word)||size!=8)return false;
 std::memcpy(out,&m.word,8);return true;
}

namespace {
constexpr std::uintptr_t clock_address = 0x1000;
constexpr std::uintptr_t fresh_root_address = 0x2000;
constexpr std::uintptr_t stale_host_edge_address = 0x3000;

struct FinishMemory {
    std::array<std::byte, 12> clock{};
    unsigned clock_reads = 0, cold_reads = 0, warm_reads = 0;
    bool clock_readable = true, advance_before_close = false;
};

bool read_finish(void* state, std::uintptr_t address, void* out, std::size_t size) noexcept {
    auto& memory = *static_cast<FinishMemory*>(state);
    if (address == clock_address && size == memory.clock.size()) {
        if (++memory.clock_reads == 2 && memory.advance_before_close)
            memory.clock[4] = std::byte{1};
        if (!memory.clock_readable) return false;
        std::memcpy(out, memory.clock.data(), size);
        return true;
    }
    if (address == fresh_root_address && size == 8) {
        ++memory.cold_reads;
        const std::uint64_t root_class = 0x4000;
        std::memcpy(out, &root_class, size);
        return true;
    }
    if (address == stale_host_edge_address && size == 8) {
        ++memory.warm_reads;
        const std::uint64_t replacement_dictionary = 0x6000;
        std::memcpy(out, &replacement_dictionary, size);
        return true;
    }
    return false;
}

Json clock_field(unsigned id, const char* phase, const char* role, const char* side, unsigned guard) {
    return {{"field_id", id}, {"role", role}, {"phase", phase}, {"root", "global_slot"},
            {"pointer_offsets", Json::array()}, {"offset", 0}, {"bytes", 12}, {"kind", "bytes"},
            {"guard_id", guard}, {"guard_side", side}, {"required", true}};
}

Json root_field(unsigned id, const char* role, const char* side, bool required) {
    return {{"field_id", id}, {"role", role}, {"phase", "checkpoint"}, {"root", "absolute"},
            {"absolute_address", std::to_string(fresh_root_address)}, {"pointer_offsets", Json::array()},
            {"offset", 0}, {"bytes", 8}, {"kind", "projection_tree"}, {"projection_root", 0},
            {"guard_id", required ? 1 : 0}, {"guard_side", side}, {"required", required}};
}

CompiledPlan lifecycle_plan(const char* name) {
    Json cold{{"version", 1}, {"max_bytes", 1024}, {"max_reads", 32},
              {"projections", Json::array({{{"kind", "object"}, {"bytes", 8},
                  {"gate", "exact"}, {"expected_class", "0x4000"}}})},
              {"fields", Json::array({root_field(1, "cold.root_open", "before", true),
                  root_field(2, "cold.body", "none", false),
                  root_field(3, "cold.root_close", "after", true)})}};
    Json raw{{"schema_version", 1}, {"complete", true}, {"profile", "lifecycle"}, {"name", name},
             {"address", "1"}, {"abi", "win64-gp"}, {"arg_count", 0}, {"arg_mask", 0},
             {"globals", Json::array({std::to_string(clock_address)})}, {"max_bytes", 1024}, {"max_reads", 32},
             {"raw_collection", "all"},
             {"required_projections", Json::array({"live_scope_guards", "same_point_class_ancestry"})},
             {"fields", Json::array({clock_field(1, "entry", "clock_open", "before", 1),
                 clock_field(2, "entry", "clock_close", "after", 1),
                 clock_field(3, "leave", "clock_open", "before", 2),
                 clock_field(4, "leave", "clock_close", "after", 2)})},
             {"cold_plan", cold}};
    return compile_plan(raw, 1);
}

void test_zero_finish_uses_fresh_cold_scope() {
    Json edge{{"field_id", 1}, {"role", "scope.host_dictionary"}, {"phase", "checkpoint"},
              {"root", "absolute"}, {"absolute_address", std::to_string(stale_host_edge_address)},
              {"pointer_offsets", Json::array()}, {"offset", 0}, {"bytes", 8}, {"kind", "bytes"},
              {"guard_id", 0}, {"guard_side", "none"}, {"required", true}, {"projection", false},
              {"comparison", {{"version", 1}, {"words", Json::array({{{"offset", 0},
                  {"kind", "u64_number"}, {"value", 0x5000}}})}}}};
    Json scope{{"version", 1}, {"revision", 1}, {"mode_epoch", 0}, {"raw_collection", "all"},
               {"available", true}, {"body_insertion_index", 1}, {"fields", Json::array({edge})}};
    auto configs = std::make_unique<CaptureConfigurations>();
    auto enemy_finish = lifecycle_plan("Enemy.OnFinish");
    auto entity_finish = lifecycle_plan("Entity.OnFinish");
    auto enemy_born = lifecycle_plan("Enemy.Born");
    configs->intern(enemy_finish);
    configs->intern(entity_finish);
    configs->intern(enemy_born);
    configs->publish(scope, false);
    const auto configuration = configs->pin(0);
    assert(configuration->scope->available && configuration->scope->check_ready);

    auto snapshot = std::make_unique<Snapshot>();
    const auto capture = [&](const CompiledPlan& plan, Phase phase, FinishMemory& memory, bool request_cold=false) {
        Context context{};
        context.globals = plan.globals;
        context.globals_valid = plan.globals_valid;
        RecordHeader header{};
        capture_scope_point(plan, phase, context, configuration, read_finish, &memory, *snapshot, header, nullptr, request_cold);
        return header;
    };
    const auto expect_cold = [&](const CompiledPlan& plan, FinishMemory& memory) {
        const auto header = capture(plan, Phase::entry, memory);
        assert(header.cold_revision == 1 && header.scope_revision == 0 && header.zero_finish_cold);
        assert(memory.cold_reads > 0 && memory.warm_reads == 0);
        assert(memory.clock_reads == 2 && snapshot->field_count == 5);
    };
    const auto expect_warm = [&](const CompiledPlan& plan, Phase phase, FinishMemory& memory) {
        const auto header = capture(plan, phase, memory);
        assert(header.cold_revision == 0 && header.scope_revision == 1 && !header.zero_finish_cold);
        assert(memory.cold_reads == 0 && memory.warm_reads == 1);
    };

    FinishMemory enemy_at_zero, entity_at_zero;
    expect_cold(enemy_finish, enemy_at_zero);
    assert(snapshot->error == Error::ok);
    expect_cold(entity_finish, entity_at_zero);
    assert(snapshot->error == Error::ok);

    FinishMemory requested_at_zero;
    const auto requested = capture(enemy_finish, Phase::entry, requested_at_zero, true);
    assert(requested.cold_revision == 1 && !requested.zero_finish_cold);

    FinishMemory nonzero_frame, nonzero_time, missing_clock, unrelated_hook, finish_leave;
    nonzero_frame.clock[0] = std::byte{1};
    nonzero_time.clock[4] = std::byte{1};
    missing_clock.clock_readable = false;
    expect_warm(enemy_finish, Phase::entry, nonzero_frame);
    expect_warm(enemy_finish, Phase::entry, nonzero_time);
    expect_warm(enemy_finish, Phase::entry, missing_clock);
    assert(snapshot->error == Error::field_unreadable);
    expect_warm(enemy_born, Phase::entry, unrelated_hook);
    expect_warm(enemy_finish, Phase::leave, finish_leave);

    FinishMemory advancing_clock;
    advancing_clock.advance_before_close = true;
    expect_cold(enemy_finish, advancing_clock);
    assert(snapshot->error == Error::changed_guard);
}
} // namespace

int main(){
 test_zero_finish_uses_fresh_cold_scope();
 OwnedMemory memory;const auto address=std::to_string(reinterpret_cast<std::uintptr_t>(&memory.word));
 auto field=[&](unsigned id,const char* role,const char* phase,const char* side="none",unsigned guard=0){return Json{
  {"field_id",id},{"role",role},{"phase",phase},{"root","absolute"},{"root_index",0},{"absolute_address",address},
  {"pointer_offsets",Json::array()},{"offset",0},{"bytes",8},{"kind","bytes"},{"guard_id",guard},{"guard_side",side},{"required",true}};};
 Json cold{{"version",1},{"max_bytes",1024},{"max_reads",32},{"fields",Json::array({field(1,"cold.root_open","checkpoint","before",1),field(2,"cold.body","checkpoint"),field(3,"cold.root_close","checkpoint","after",1)})}};
 Json raw{{"schema_version",1},{"complete",true},{"profile","owned"},{"name","cold-retry"},{"address","1"},{"abi","win64-gp"},{"arg_count",0},{"arg_mask",0},{"globals",Json::array()},{"max_bytes",1024},{"max_reads",32},{"required_projections",Json::array()},{"fields",Json::array()},{"cold_plan",cold}};
 auto plan=std::make_unique<CompiledPlan>(compile_plan(raw,1));auto configs=std::make_unique<CaptureConfigurations>();configs->intern(*plan);
 Json scope{{"version",1},{"revision",1},{"mode_epoch",0},{"raw_collection","all"},{"available",true},{"body_insertion_index",1},{"fields",Json::array({field(1,"scope.open","checkpoint","before",1),field(2,"scope.close","checkpoint","after",1)})}};
 configs->publish(scope,false);auto snapshot=std::make_unique<Snapshot>();auto view=std::make_unique<OwnedReplayView>();Context context;
 std::atomic<std::uint64_t> required{0};
 const std::uint64_t already_posted_request=12; // New host deadline before old replay failure.
 require_cold_publication(required,10);
 // Host request11/12 already exists when the failed request10 replays.
 // Both must capture actual cold roots/body; changing requests proves nothing.
 for(auto request:{already_posted_request-1,already_posted_request}){
  RecordHeader h;h.publication_request=request;h.ticket=100+request;
  memory.word=request;memory.reads=0;
  capture_scope_point(*plan,Phase::leave,context,configs->pin(0),read,&memory,*snapshot,h,nullptr,
    cold_publication_required(request,required.load()));
  assert(snapshot->error==Error::ok&&h.cold_revision==1&&snapshot->field_count==3);
  assert(view->initialize(snapshot->segments.data(),snapshot->segment_count,snapshot->fields.data(),snapshot->field_count,
    snapshot->bytes.data(),snapshot->byte_count,static_cast<std::uint16_t>(configs->roles.size()))==Error::ok);
  for(unsigned i=0;i<snapshot->field_count;++i){const auto& f=snapshot->fields[i];const auto& segment=snapshot->segments[f.final_segment];
   const auto value=view->read(f.role,f.checkpoint,f.id,segment.address,8);assert(value.error==Error::ok);
   std::uint64_t actual=0;std::memcpy(&actual,value.data,8);assert(actual==request);}
 }
 require_cold_publication(required,12);require_cold_publication(required,10);assert(required==12);
 assert(!clear_cold_publication(required,11,200,100,0,0,true)); // Older successful request.
 assert(!clear_cold_publication(required,12,99,100,0,0,true)); // Not fresh enough for host mark.
 assert(!clear_cold_publication(required,12,200,100,0,1,true)); // UI mode changed.
 assert(!clear_cold_publication(required,12,200,100,0,0,false)); // Not a verified closed prefix.
 assert(required==12);
 memory.reads=0;memory.mutate=true;RecordHeader failed;failed.publication_request=13;
 capture_scope_point(*plan,Phase::leave,context,configs->pin(0),read,&memory,*snapshot,failed,nullptr,true);
 assert(snapshot->error==Error::changed_guard);require_cold_publication(required,13);assert(required==13);
 assert(!clear_cold_publication(required,12,200,100,0,0,true));
 assert(clear_cold_publication(required,13,200,100,1,1,true)&&required==0);
 // A successfully repaired graph permits normal warm capture again.
 memory.mutate=false;memory.reads=0;RecordHeader warm;warm.publication_request=14;
 capture_scope_point(*plan,Phase::leave,context,configs->pin(0),read,&memory,*snapshot,warm,nullptr,cold_publication_required(14,required.load()));
 assert(snapshot->error==Error::ok&&warm.cold_revision==0&&snapshot->field_count==2);
 assert(publication_claimable(14,0,1)&&publication_claimable(14,1,1));
 assert(!publication_claimable(14,2,1)&&!publication_claimable(14,0,2));
 std::cout<<"PASS actual cold request handoff: delayed failure, fresh/mode/closed gates, owned roots and bounded claims\n";
}
