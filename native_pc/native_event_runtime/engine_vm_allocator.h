#pragma once
#include <array>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <new>
extern "C" {
#include <quickjs.h>
}

namespace arkdps::vm {
namespace detail {
struct SystemHeap {
    static void* get(std::size_t n) noexcept { return std::malloc(n); }
    static void* resize(void* p, std::size_t n) noexcept { return std::realloc(p, n); }
    static void put(void* p) noexcept { std::free(p); }
};

// Private to one worker-owned JSRuntime. No global cache or thread-local
// access from capture callbacks. Heap is replaceable for fault injection.
template<class Heap>
struct SmallBlocks final {
    struct alignas(std::max_align_t) Header {
        std::size_t capacity;
        Header* next;
    };
    struct Bin { Header* head = nullptr; unsigned count = 0; };
    static constexpr std::size_t step = 16, classes = 32, per_class = 128;
    static constexpr std::size_t largest = step * classes;
    static constexpr std::size_t cache_limit =
        per_class * classes * (sizeof(Header) + step * (classes + 1) / 2);
    static constexpr std::size_t max_request = std::numeric_limits<std::size_t>::max() - sizeof(Header);
    SmallBlocks() = default;
    SmallBlocks(const SmallBlocks&) = delete;
    SmallBlocks& operator=(const SmallBlocks&) = delete;
    std::array<Bin, classes> bins{};
    std::size_t cached = 0;
    JSRuntime* runtime = nullptr;

    static std::size_t capacity(std::size_t n) noexcept {
        return n > largest ? n : (n + step - 1) & ~(step - 1);
    }
    static std::size_t usable(const void* p) noexcept {
        return p ? (static_cast<const Header*>(p) - 1)->capacity : 0;
    }
    void trim() noexcept {
        for (auto& bin : bins) {
            while (auto* h = bin.head) {
                bin.head = h->next;
                Heap::put(h);
            }
            bin.count = 0;
        }
        cached = 0;
    }
    ~SmallBlocks() { trim(); }

    // The GC, retention diagnostics and hard limit all see the same
    // charged bytes: pool, headers, rounded capacities and idle blocks.
    // malloc_count is the number of outstanding QuickJS allocations.
    bool reserve(JSMallocState* s, std::size_t extra) noexcept {
        if (extra > s->malloc_limit) return false;
        const auto bound = s->malloc_limit - extra;
        if (s->malloc_size <= bound) return true;
        if (s->malloc_size - cached > bound) return false;
        s->malloc_size -= cached;
        trim();
        return true;
    }
    void* take(JSMallocState* s, std::size_t cap) noexcept {
        if (cap <= largest && s->malloc_size <= s->malloc_limit) {
            auto& bin = bins[cap / step - 1];
            if (auto* h = bin.head) {
                bin.head = h->next;
                --bin.count;
                cached -= cap + sizeof(Header);
                ++s->malloc_count;
                return h + 1;
            }
        }
        return nullptr;
    }
    static void* allocate(JSMallocState* s, std::size_t n) noexcept {
        if (!n || n > max_request) return nullptr;
        auto& pool = *static_cast<SmallBlocks*>(s->opaque);
        const auto cap = capacity(n);
        if (auto* reused = pool.take(s, cap)) return reused;
        // JS_NewRuntime2 starts with a zeroed state. The runtime itself
        // is the first allocation and the last release.
        const auto owner = s->malloc_count ? std::size_t{0} : sizeof(SmallBlocks);
        if (cap > max_request - owner || !pool.reserve(s, owner + sizeof(Header) + cap))
            return nullptr;
        auto* raw = Heap::get(sizeof(Header) + cap);
        if (!raw) return nullptr;
        auto* h = ::new (raw) Header{cap, nullptr};
        ++s->malloc_count;
        s->malloc_size += owner + sizeof(Header) + cap;
        return h + 1;
    }
    static void release(JSMallocState* s, void* p) noexcept {
        if (!p) return;
        auto* pool = static_cast<SmallBlocks*>(s->opaque);
        auto* h = static_cast<Header*>(p) - 1;
        const auto cap = h->capacity;
        --s->malloc_count;
        if (p == pool->runtime) {
            s->malloc_size -= sizeof(SmallBlocks) + pool->cached;
            s->opaque = nullptr;
            delete pool;
        } else if (cap <= largest && s->malloc_size <= s->malloc_limit) {
            auto& bin = pool->bins[cap / step - 1];
            if (bin.count < per_class) {
                h->next = bin.head;
                bin.head = h;
                ++bin.count;
                pool->cached += sizeof(Header) + cap;
                return;
            }
        }
        s->malloc_size -= sizeof(Header) + cap;
        Heap::put(h);
    }
    static void* resize(JSMallocState* s, void* p, std::size_t n) noexcept {
        if (!p) return allocate(s, n);
        if (!n) { release(s, p); return nullptr; }
        if (n > max_request) return nullptr;
        const auto was = usable(p), cap = capacity(n);
        if (was == cap) return p;
        auto& pool = *static_cast<SmallBlocks*>(s->opaque);
        // Reuse a free destination when available. Falling back to realloc
        // keeps growth possible at the exact limit and avoids charging
        // two live blocks for a single resize.
        if (auto* next = pool.take(s, cap)) {
            std::memcpy(next, p, was < cap ? was : cap);
            release(s, p);
            return next;
        }
        // A smaller allocation remains legal after a lowered memory limit.
        // Preserve the old pointer and charge on failed realloc.
        if (cap > was && !pool.reserve(s, cap - was)) return nullptr;
        auto* raw = Heap::resize(static_cast<Header*>(p) - 1, sizeof(Header) + cap);
        if (!raw) return nullptr;
        auto* h = ::new (raw) Header{cap, nullptr};
        s->malloc_size = s->malloc_size - was + cap;
        return h + 1;
    }
    static JSRuntime* create() noexcept {
        static constexpr JSMallocFunctions callbacks{allocate, release, resize, usable};
        auto* pool = new (std::nothrow) SmallBlocks;
        if (!pool) return nullptr;
        // Until construction succeeds this scope owns even a partially
        // populated cache. JS_FreeRuntime frees the runtime block last.
        auto* rt = JS_NewRuntime2(&callbacks, pool);
        if (!rt) delete pool;
        else pool->runtime = rt;
        return rt;
    }
};
} // namespace detail

inline JSRuntime* new_runtime() noexcept {
    return detail::SmallBlocks<detail::SystemHeap>::create();
}
} // namespace arkdps::vm
