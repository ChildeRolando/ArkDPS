#pragma once
#include <atomic>
#include <stdexcept>
#include <cstddef>
#include <cstdint>
#include <chrono>
#include <thread>
#ifdef __ANDROID__
#include <cerrno>
#include <cstdlib>
#include <pthread.h>
#include <sys/uio.h>
#include <sys/syscall.h>
#include <unistd.h>
#define ARKDPS_EXPORT __attribute__((visibility("default")))
#else
#include <windows.h>
#define ARKDPS_EXPORT __declspec(dllexport)
#endif

namespace arkdps::platform {
#ifdef __ANDROID__
static_assert(sizeof(void*)==8, "64-bit Android required");
using ThreadId=std::uint32_t;
inline ThreadId current_thread() noexcept { return static_cast<ThreadId>(gettid()); }
inline std::uint32_t process_id() noexcept { return static_cast<std::uint32_t>(getpid()); }
inline std::uint64_t ticks() noexcept {
    timespec t{};
    if(clock_gettime(CLOCK_MONOTONIC,&t))return 0;
    return static_cast<std::uint64_t>(t.tv_sec)*1000000000ull+t.tv_nsec;
}
inline constexpr std::uint64_t frequency() noexcept { return 1000000000ull; }
inline std::uint64_t milliseconds() noexcept { return ticks()/1000000; }
inline void pause_worker() noexcept { std::this_thread::sleep_for(std::chrono::milliseconds(1)); }
inline void* allocate(std::size_t n) noexcept { return std::calloc(1,n); }
inline void release(void* p) noexcept { std::free(p); }
inline bool copy_local(std::uintptr_t address,void* dst,std::size_t n) noexcept {
    // The kernel validates the entire local range. Short reads are failures.
    // No signal handler, borrowed page permissions or replay-time retry.
    const iovec local{dst,n}, remote{reinterpret_cast<void*>(address),n};
    const auto saved=errno;
    const auto result=process_vm_readv(getpid(),&local,1,&remote,1,0);
    errno=saved;
    return result>=0 && static_cast<std::size_t>(result)==n;
}

// One TLS key per live capture. The value is an opaque serial, never a lane
// address. Recycled Android TIDs must not inherit an old invocation stack.
class ThreadBirths {
    pthread_key_t key_{};
    std::atomic<std::uintptr_t> next_{1};
public:
    ThreadBirths() {
        if (pthread_key_create(&key_,nullptr)!=0) throw std::runtime_error("capture TLS unavailable");
    }
    ThreadBirths(const ThreadBirths&)=delete;
    ~ThreadBirths() { pthread_key_delete(key_); }
    std::uint64_t current() noexcept {
        if (auto* cached=pthread_getspecific(key_)) return reinterpret_cast<std::uintptr_t>(cached);
        const auto birth=next_.fetch_add(1,std::memory_order_relaxed);
        if (!birth || pthread_setspecific(key_,reinterpret_cast<void*>(birth))!=0) return 0;
        return birth;
    }
    static bool gone(ThreadId tid) noexcept {
        // A live reused TID merely defers reclamation. Never reclaim on
        // permission/unknown errors, or on the producer's own observation.
        return syscall(SYS_tgkill,getpid(),tid,0)==-1 && errno==ESRCH;
    }
};
#else
using ThreadId=DWORD;
inline ThreadId current_thread() noexcept { return GetCurrentThreadId(); }
inline std::uint32_t process_id() noexcept { return GetCurrentProcessId(); }
inline std::uint64_t ticks() noexcept {
    LARGE_INTEGER t{};
    return QueryPerformanceCounter(&t)&&t.QuadPart>=0 ? static_cast<std::uint64_t>(t.QuadPart) : 0;
}
inline std::uint64_t frequency() noexcept {
    LARGE_INTEGER f{};
    return QueryPerformanceFrequency(&f)&&f.QuadPart>0 ? static_cast<std::uint64_t>(f.QuadPart) : 0;
}
inline std::uint64_t milliseconds() noexcept { return GetTickCount64(); }
inline void pause_worker() noexcept { Sleep(1); }
inline void* allocate(std::size_t n) noexcept { return VirtualAlloc(nullptr,n,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE); }
inline void release(void* p) noexcept { VirtualFree(p,0,MEM_RELEASE); }
inline bool copy_local(std::uintptr_t address,void* dst,std::size_t n) noexcept {
    SIZE_T received=0;
    return ReadProcessMemory(GetCurrentProcess(),reinterpret_cast<void*>(address),dst,n,&received) && received==n;
}
#endif
}
