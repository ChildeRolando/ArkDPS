/* Arithmetic fixture for a self-owned AArch64 process. No runtime or headers.
 * Each batch iteration visits args12, quad, fp, parent and its nested child.
 * Only batch owns the transient pair. No pointer may outlive its callback.
 */
typedef __UINT32_TYPE__ u32;
typedef __UINT64_TYPE__ u64;
typedef struct { u64 a, b, c, d; } Quad;

#if defined(_WIN32)
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif
#define ENTRY EXPORT __attribute__((noinline, aligned(16)))

/* Keep the observable call order even when a result is derivable at compile
 * time. This compiler barrier emits no instructions or hardware fence. */
#define VISIT() __asm__ __volatile__("" ::: "memory")

/* AAPCS64 places a0..a7 in x0..x7 and a8..a11 in four stack slots. */
ENTRY u64 mumu_args12(u64 a0, u64 a1, u64 a2, u64 a3, u64 a4, u64 a5,
                      u64 a6, u64 a7, u64 a8, u64 a9, u64 a10, u64 a11) {
    VISIT();
    return a0 + 2*a1 + 3*a2 + 4*a3 + 5*a4 + 6*a5
         + 7*a6 + 8*a7 + 9*a8 + 10*a9 + 11*a10 + 12*a11;
}

/* A 32-byte integer aggregate uses the indirect result location in x8. */
ENTRY Quad mumu_quad(u64 n) {
    VISIT();
    return (Quad){n, n+1, n+2, n+3};
}

ENTRY double mumu_fp(double a, double b) {
    VISIT();
    return 2.0*a + b;
}

ENTRY u64 mumu_child(u64 n, volatile u64 *pair) {
    VISIT();
    pair[1] += 1;
    return n + pair[0] + pair[1];
}

ENTRY u64 mumu_parent(u64 n, volatile u64 *pair) {
    VISIT();
    return mumu_child(n, pair) + 1;
}

/* For each n = first + i (widened before addition), the sum is
 * (78*n+572) + (4*n+6) + (2*n+2) + (3*n+65) = 87*n+645, modulo 2^64.
 * The pair is reused each iteration and poisoned before leaving its scope.
 */
ENTRY u64 mumu_batch(u32 first, u32 count) {
    volatile u64 pair[2];
    u64 total = 0;
    for (u32 i = 0; i < count; ++i) {
        const u64 n = (u64)first + i;
        const u64 args = mumu_args12(n, n+1, n+2, n+3, n+4, n+5,
                                     n+6, n+7, n+8, n+9, n+10, n+11);
        const Quad q = mumu_quad(n);
        const double fp = mumu_fp((double)n + 0.25, 1.5);
        pair[0] = n+31;
        pair[1] = n+32;
        const u64 parent = mumu_parent(n, pair);
        pair[0] = ~(u64)0;
        pair[1] = ~(u64)0;
        total += args + q.a + q.b + q.c + q.d + (u64)fp + parent;
    }
    return total;
}
