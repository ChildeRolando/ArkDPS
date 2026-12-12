// Narrow MSVC bridge to the fixed SDK's normal UIFrame work queue.
// No process discovery, injection, account storage, UI input or network client.
#define WIN32_LEAN_AND_MEAN
#include <Windows.h>
#include <array>
#include <atomic>
#include <cstddef>
#include <cstring>
#include <functional>
#include <string>

using Dispatch = void (*)(std::function<void()>);
using Post = void (*)(void*, int, void*, void*, void*, std::function<void()>);
using CreateMap = void* (*)();
using Destroy = void (*)(void*);
using Insert = void* (*)(void*, void*, void*, void*);
using Utf8 = void* (*)(void*, const char*, int);
struct Request {
    Dispatch dispatch; Post post; CreateMap map_create; Destroy map_destroy;
    Insert insert; Utf8 string_create; Destroy string_destroy;
    Utf8 bytes_create; Destroy bytes_destroy; void* source;
    const char* phone; const char* password;
    DWORD thread; DWORD schema; unsigned long long expires_unix_ms;
};
static_assert(sizeof(std::function<void()>) == 64);
static_assert(offsetof(Request, thread) == 96 && sizeof(Request) == 112);
static std::atomic<int> state{0}, stage{0};
extern "C" __declspec(dllexport) int Ark50DispatchStage() { return stage.load(); }
static unsigned long long unix_ms() {
    FILETIME t; GetSystemTimeAsFileTime(&t);
    return ((static_cast<unsigned long long>(t.dwHighDateTime) << 32) | t.dwLowDateTime) / 10000 - 11644473600000ULL;
}
extern "C" __declspec(dllexport) void Ark50CancelSynthetic() { state=-5; }
extern "C" __declspec(dllexport) int Ark50DispatchState() { return state.load(); }
extern "C" __declspec(dllexport) int Ark50SubmitSynthetic(const Request* input) {
    if (!input || input->schema != 1 || !input->dispatch || !input->post || !input->source ||
        !input->map_create || !input->map_destroy || !input->insert || !input->string_create ||
        !input->string_destroy || !input->bytes_create || !input->bytes_destroy || !input->thread ||
        !input->phone || !input->password || input->expires_unix_ms <= unix_ms()) return -1;
    const std::string phone(input->phone), password(input->password);
    if (phone.size() != 11 || phone.substr(0,3) != "000" || phone.find_first_not_of("0123456789") != std::string::npos ||
        password.size() < 20 || password.size() > 96 || password.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != std::string::npos) return -1;
    int expected=0; if (!state.compare_exchange_strong(expected,1)) return -4;
    auto api=*input; api.phone=nullptr; api.password=nullptr;
    try {
        api.dispatch([api,phone,password] {
            if (state.load()!=1) return;
            if (GetCurrentThreadId()!=api.thread || unix_ms()>=api.expires_unix_ms) { state=-2; return; }
            state=2;
            alignas(16) std::array<unsigned char,64> cookies{},headers{},key{},value{},body{},iterator{};
            bool c=false,h=false,k=false,v=false,b=false;
            auto release_map=[&](void* container) {
                void* data=nullptr; std::memcpy(&data,container,sizeof data);
                // Fixed Qt QMapDataBase starts with its atomic reference count.
                // SDK password caller's release tests 0/-1 then decrements;
                // 0x15a80 frees DATA, not the one-pointer QMap container.
                auto* ref=static_cast<volatile LONG*>(data);
                const LONG before=InterlockedCompareExchange(ref,0,0);
                if(before==0 || (before!=-1 && InterlockedDecrement(ref)==0)) api.map_destroy(data);
            };
            auto cleanup=[&] {
                stage=16;
                if(b) api.bytes_destroy(body.data()); if(v) api.string_destroy(value.data());
                if(k) api.string_destroy(key.data()); if(h) { h=false; release_map(headers.data()); }
                if(c) { c=false; release_map(cookies.data()); }
            };
            try {
                stage=11; void* data=api.map_create(); std::memcpy(cookies.data(),&data,sizeof data); c=true;
                data=api.map_create(); std::memcpy(headers.data(),&data,sizeof data); h=true;
                stage=12; api.string_create(key.data(),"Content-Type",-1); k=true;
                api.string_create(value.data(),"application/json",-1); v=true;
                stage=13; api.insert(headers.data(),iterator.data(),key.data(),value.data());
                const auto json="{\"phone\":\""+phone+"\",\"password\":\""+password+"\"}";
                stage=14; api.bytes_create(body.data(),json.c_str(),static_cast<int>(json.size())); b=true;
                // Same action and empty callback as the fixed SDK password handler.
                stage=15; api.post(api.source,302,cookies.data(),headers.data(),body.data(),{});
                cleanup(); state=3;
            } catch (...) { cleanup(); state=-3; }
        });
    } catch (...) { state=-3; return -3; }
    return 1;
}
