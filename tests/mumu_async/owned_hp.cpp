// A self-contained nested HP transaction for the owned ARM64 probe.
#include <cstdint>

using std::uint64_t;

#if defined(_WIN32)
#define EDGE extern "C" __declspec(dllexport) __attribute__((noinline, aligned(16)))
#else
#define EDGE extern "C" __attribute__((visibility("default"), noinline, aligned(16)))
#endif

namespace {
thread_local volatile uint64_t frame;

void discard_context(volatile uint64_t* context) {
    for (unsigned i = 0; i < 5; ++i) context[i] = UINT64_MAX;
}
}

extern "C" uint64_t owned_frame() {
    return frame;
}

EDGE void owned_set(volatile uint64_t* target, uint64_t hp) {
    target[1] = hp;
}

// context = {source, target, type, nominal, real_delta}, target = {uid, hp}.
// Unsigned subtraction encodes the signed change in two's complement.
EDGE void owned_apply(volatile uint64_t* context, volatile uint64_t* target,
                      volatile uint64_t* child) {
    const uint64_t before = target[1];
    const uint64_t nominal = context[3];
    owned_set(target, before > nominal ? before - nominal : 0);
    context[4] = target[1] - before;
    if (child) {
        owned_apply(child, target, nullptr);
        discard_context(child);
    }
}

extern "C" uint64_t owned_scene() {
    volatile uint64_t target[] = {510, 100};
    volatile uint64_t parent[] = {10, 510, 1, 20, 0};
    volatile uint64_t child[] = {11, 510, 1, 7, 0};
    frame = 30;
    owned_apply(parent, target, child);
    discard_context(parent);
    const uint64_t final_hp = target[1];
    target[0] = UINT64_MAX;
    target[1] = UINT64_MAX;
    frame = 0;
    return final_hp;
}
