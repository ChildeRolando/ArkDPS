#include "engine_vm_allocator.h"
#include <cassert>
#include <cstdint>
#include <cstring>

// Fail a particular backing operation without exhausting the host.
struct CheckedHeap {
    static inline int fail_after = -1;
    static inline int live = 0;
    static bool fail() noexcept {
        if (fail_after < 0) return false;
        if (fail_after) { --fail_after; return false; }
        fail_after = -1;
        return true;
    }
    static void* get(std::size_t n) noexcept {
        if (fail()) return nullptr;
        auto* p = std::malloc(n);
        if (p) ++live;
        return p;
    }
    static void* resize(void* p, std::size_t n) noexcept {
        assert(p && n);
        return fail() ? nullptr : std::realloc(p, n);
    }
    static void put(void* p) noexcept {
        assert(p && live > 0);
        --live;
        std::free(p);
    }
};
using Pool = arkdps::vm::detail::SmallBlocks<CheckedHeap>;
constexpr auto unlimited = std::numeric_limits<std::size_t>::max();
constexpr auto header = sizeof(Pool::Header);

struct TestRuntime {
    Pool* pool = new Pool;
    JSMallocState s{0, 0, unlimited, pool};
    TestRuntime() {
        pool->runtime = static_cast<JSRuntime*>(Pool::allocate(&s, 2048));
        assert(pool->runtime && s.malloc_size == sizeof(Pool) + 2048 + header);
    }
    ~TestRuntime() {
        assert(s.malloc_count == 1);
        Pool::release(&s, pool->runtime);
        assert(!s.malloc_count && !s.malloc_size && !s.opaque);
    }
};

static void bound_and_reuse() {
    TestRuntime vm;
    auto& s = vm.s;
    auto& pool = *vm.pool;
    const auto initial = s.malloc_size;
    assert(!Pool::allocate(&s, 0) && !Pool::resize(&s, nullptr, 0));
    assert(!Pool::usable(nullptr));
    Pool::release(&s, nullptr);
    assert(!Pool::allocate(&s, unlimited) && !Pool::allocate(&s, Pool::max_request));
    assert(s.malloc_size == initial && s.malloc_count == 1);
    for (std::size_t cap = Pool::step; cap <= Pool::largest; cap += Pool::step) {
        void* blocks[Pool::per_class + 1];
        for (auto& p : blocks) {
            p = Pool::allocate(&s, cap - 1);
            assert(p && reinterpret_cast<std::uintptr_t>(p) % alignof(std::max_align_t) == 0);
            assert(Pool::usable(p) == cap);
        }
        for (auto* p : blocks) Pool::release(&s, p);
    }
    assert(pool.cached == Pool::cache_limit && pool.cached <= 1200 * 1024);
    assert(s.malloc_size == initial + pool.cached && s.malloc_count == 1);
    s.malloc_limit = s.malloc_size;
    const auto blocks = CheckedHeap::live;
    auto* p = Pool::allocate(&s, 19);
    assert(p && Pool::usable(p) == 32 && CheckedHeap::live == blocks);
    Pool::release(&s, p);
    assert(CheckedHeap::live == blocks && pool.cached == Pool::cache_limit);
    s.malloc_limit = initial + 1024 + header;
    p = Pool::allocate(&s, 1024);
    assert(p && !pool.cached && s.malloc_size == s.malloc_limit && CheckedHeap::live == 2);
    assert(!Pool::allocate(&s, 1) && !Pool::resize(&s, p, 1025));
    Pool::release(&s, p);
    assert(s.malloc_size == initial);
}

static void resize_and_failure() {
    TestRuntime vm;
    auto& s = vm.s;
    const auto initial = s.malloc_size;
    auto* p = static_cast<unsigned char*>(Pool::resize(&s, nullptr, 33));
    assert(p && Pool::usable(p) == 48 && Pool::resize(&s, p, 47) == p);
    std::memset(p, 0xac, 33);
    const auto prior = s.malloc_size;
    CheckedHeap::fail_after = 0;
    assert(!Pool::resize(&s, p, 8000) && !Pool::resize(&s, p, unlimited));
    assert(s.malloc_size == prior && s.malloc_count == 2 && p[32] == 0xac);
    CheckedHeap::fail_after = 0;
    assert(!Pool::allocate(&s, 1000) && s.malloc_size == prior && s.malloc_count == 2);
    s.malloc_limit = prior + 8000 - 48;
    p = static_cast<unsigned char*>(Pool::resize(&s, p, 8000));
    assert(p && p[32] == 0xac && s.malloc_size == s.malloc_limit);
    s.malloc_limit = initial;
    assert(!Pool::allocate(&s, 1) && !Pool::resize(&s, p, 8001));
    CheckedHeap::fail_after = 0;
    assert(!Pool::resize(&s, p, 33) && p[32] == 0xac && Pool::usable(p) == 8000);
    p = static_cast<unsigned char*>(Pool::resize(&s, p, 33));
    assert(p && p[32] == 0xac && s.malloc_size == prior);
    s.malloc_limit = unlimited;
    auto* free_block = Pool::allocate(&s, 200);
    Pool::release(&s, free_block);
    p = static_cast<unsigned char*>(Pool::resize(&s, p, 200));
    assert(p && p[32] == 0xac && Pool::usable(p) == 208);
    assert(!Pool::resize(&s, p, 0) && s.malloc_count == 1);
}

static void real_quickjs() {
    for (int fail : {0, 1, 8}) {
        CheckedHeap::fail_after = fail;
        auto* attempt = Pool::create();
        assert(!attempt && !CheckedHeap::live);
    }
    auto* a = Pool::create();
    auto* b = Pool::create();
    assert(a && b && a != b);
    const auto other = JS_ArkDpsMallocSize(b);
    auto* c = JS_NewContext(a);
    assert(c && JS_ArkDpsPrepareResourceErrors(c) == 0);
    JSMemoryUsage memory{};
    JS_ComputeMemoryUsage(a, &memory);
    assert(memory.malloc_size > 0 && std::size_t(memory.malloc_size) == JS_ArkDpsMallocSize(a));
    for (bool limit : {false, true}) {
        if (limit) JS_SetMemoryLimit(a, 1);
        else CheckedHeap::fail_after = 0;
        assert(!js_malloc(c, 100000));
        auto ex = JS_GetException(c);
        assert(JS_ArkDpsResourceErrorKind(c, ex) == 1);
        JS_FreeValue(c, ex);
        JS_SetMemoryLimit(a, 512 * 1024 * 1024);
    }
    const char code[] = "Array.from({length:700},(_,i)=>({i}))[42].i";
    auto result = JS_Eval(c, code, sizeof(code) - 1, "allocator.js", JS_EVAL_TYPE_GLOBAL);
    assert(JS_IsNumber(result) && JS_VALUE_GET_INT(result) == 42);
    JS_FreeValue(c, result);
    JS_RunGC(a);
    JS_FreeContext(c);
    JS_FreeRuntime(a);
    assert(JS_ArkDpsMallocSize(b) == other && CheckedHeap::live);
    JS_FreeRuntime(b);
    assert(!CheckedHeap::live);
}

int main() {
    bound_and_reuse();
    assert(!CheckedHeap::live);
    resize_and_failure();
    assert(!CheckedHeap::live);
    real_quickjs();
}
