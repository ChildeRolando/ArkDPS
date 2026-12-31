#pragma once
#include "engine_platform.h"
#ifndef __ANDROID__
#include <MinHook.h>
#endif
#include <array>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>

extern "C" void arkdps_hook_entry();

namespace arkdps {
// The pinned image outlives a Frida session. Retain only the closed gate
// for delayed callbacks. A pin covers a native adapter call, never arbitrary
// game code between entry and leave. No producer waits on the server.
class FridaCall {
    static constexpr unsigned closed = 1u << 31;
    inline static std::atomic<unsigned> users_{0};
    inline static std::atomic<bool> retired_{false};
    const bool admitted_ = !(users_.fetch_add(1,std::memory_order_acquire) & closed);
public:
    FridaCall() = default;
    FridaCall(const FridaCall&) = delete;
    ~FridaCall() { users_.fetch_sub(1,std::memory_order_release); }
    explicit operator bool() const noexcept { return admitted_; }
    static bool retired() noexcept { return retired_.load(std::memory_order_acquire); }
    static void mark_retired() noexcept { retired_.store(true,std::memory_order_release); }
    static void seal() noexcept {
        users_.fetch_or(closed,std::memory_order_acq_rel);
        while (users_.load(std::memory_order_acquire)!=closed) platform::pause_worker();
    }
};

// Installation only. A DLL instance owns one immutable hook table and one
// interceptor. The pipe never supplies call arguments or callback addresses.
class Interceptor {
    enum class Phase { idle, native, bound, installing, installed, lost, stopped };
    std::atomic<Phase> phase_{Phase::idle};
    std::array<void*,512> targets_{};
    unsigned count_=0;
    bool frida_=false;
public:
    bool frida() const noexcept { return frida_; }
    bool bind_frida() noexcept {
        auto expected=Phase::idle;
        return phase_.compare_exchange_strong(expected,Phase::bound);
    }
    void initialize(bool frida) {
        // Both the owner and the authenticated config must name Frida. A
        // stale or incomplete config cannot silently install MinHook.
        auto expected=Phase::idle;
        if (frida ? phase_.load()!=Phase::bound : !phase_.compare_exchange_strong(expected,Phase::native))
            throw std::runtime_error("PC capture interceptor mismatch");
        frida_=frida;
#ifdef __ANDROID__
        if (!frida) throw std::runtime_error("Android requires the native Frida listener");
#else
        if (!frida && MH_Initialize()!=MH_OK)
            throw std::runtime_error("could not initialize native hook library");
#endif
    }
    template<class Hook>
    void prepare(Hook* hook) {
        if (frida_) return;
#ifdef __ANDROID__
        throw std::runtime_error("Android capture owner unavailable");
#else
        // A leaf thunk: movabs volatile r11,Hook*; jmp [rip+0]; .quad entry.
        // It changes no stack slots, so ordinary Windows leaf unwind remains valid.
        std::array<std::uint8_t, 24> code{{0x49,0xbb}};
        const auto identity = reinterpret_cast<std::uintptr_t>(hook);
        std::memcpy(code.data() + 2, &identity, 8);
        code[10]=0xff;code[11]=0x25;
        const auto entry = reinterpret_cast<std::uintptr_t>(&arkdps_hook_entry);
        std::memcpy(code.data() + 16, &entry, 8);
        hook->thunk = VirtualAlloc(nullptr, code.size(), MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
        if (!hook->thunk) throw std::runtime_error("hook thunk allocation failed");
        std::memcpy(hook->thunk, code.data(), code.size());
        DWORD old = 0;
        if (!VirtualProtect(hook->thunk, code.size(), PAGE_EXECUTE_READ, &old)) throw std::runtime_error("hook thunk protection failed");
        FlushInstructionCache(GetCurrentProcess(), hook->thunk, code.size());
        const auto status = MH_CreateHook(hook->address, hook->thunk, &hook->original);
        if (status != MH_OK) throw std::runtime_error(std::string("native hook creation failed: ") + MH_StatusToString(status));
#endif
    }
    template<class Hook>
    bool queue(Hook& hook, bool enable) noexcept {
#ifndef __ANDROID__
        if (!frida_) return (enable?MH_QueueEnableHook(hook.address):MH_QueueDisableHook(hook.address))==MH_OK;
#endif
        // Stop admitting new entries, never suppress the leave of a pinned
        // invocation. Physical Frida listeners belong to the script until stop.
        hook.admitting.store(enable,std::memory_order_release);
        return true;
    }
    bool apply() noexcept {
#ifndef __ANDROID__
        if (!frida_) return MH_ApplyQueued()==MH_OK;
#endif
        return phase_.load(std::memory_order_acquire)==Phase::installed;
    }
    template<class Hooks>
    void install(const Hooks& hooks) {
        if (!frida_) {
            if (!apply()) throw std::runtime_error("could not enable native hooks");
            return;
        }
        // The worker publishes the complete table only after authentication,
        // planning and VM setup. Only startup may wait for the script.
        if (hooks.empty() || hooks.size()>targets_.size()) throw std::runtime_error("invalid Frida hook count");
        count_=static_cast<unsigned>(hooks.size());
        for (unsigned i=0;i<count_;++i) targets_[i]=hooks[i]->address;
        auto expected=Phase::bound;
        if (!phase_.compare_exchange_strong(expected,Phase::installing))
            throw std::runtime_error("Frida capture owner unavailable");
        const auto deadline=platform::milliseconds()+10000;
        while (phase_.load(std::memory_order_acquire)==Phase::installing && platform::milliseconds()<deadline) platform::pause_worker();
        if (!apply()) throw std::runtime_error("Frida capture installation failed");
    }
    int pending() const noexcept {
        const auto phase=phase_.load(std::memory_order_acquire);
        return phase==Phase::bound?0:phase==Phase::installing?static_cast<int>(count_):-1;
    }
    void* target(unsigned index) const noexcept {
        return pending()>0 && index<count_?targets_[index]:nullptr;
    }
    bool installed(unsigned count) noexcept {
        auto expected=Phase::installing;
        return pending()>0 && count==count_ && phase_.compare_exchange_strong(expected,Phase::installed);
    }
    bool lost() noexcept {
        return phase_.exchange(Phase::lost)==Phase::installed;
    }
    bool live() const noexcept { return phase_.load(std::memory_order_acquire)==Phase::installed; }
    void stop() noexcept { phase_.store(Phase::stopped,std::memory_order_release); }
    template<class Hook>
    void disable(Hook& hook) noexcept {
        if (frida_) hook.admitting.store(false,std::memory_order_release);
#ifndef __ANDROID__
        else MH_DisableHook(hook.address);
#endif
    }
};
} // namespace arkdps
