// Three real target modules: the host's String boundary plus two late DLLs.
// No SDK/game DLL is loaded; each DLL is built from this owned source.
#ifdef ARK50_DELAYED_DLL
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
static volatile unsigned calls = 0;
extern "C" __declspec(dllexport) __declspec(noinline)
void Ark50DelayedInit(const wchar_t* nested) {
    ++calls;
    if (nested) {
        // A covered init may initialize its host and load/initialize a future DLL.
        auto hostInit = reinterpret_cast<void(*)()>(GetProcAddress(GetModuleHandleW(nullptr), "Ark50InitLibrary"));
        if (hostInit) hostInit();
        HMODULE dependency = LoadLibraryW(nested);
        auto dependencyInit = dependency ? reinterpret_cast<void(*)(const wchar_t*)>(GetProcAddress(dependency, "Ark50DelayedInit")) : nullptr;
        if (dependencyInit) dependencyInit(nullptr);
    }
}
extern "C" __declspec(dllexport) __declspec(noinline)
unsigned Ark50DelayedCalls() { return calls; }
#else
#define ARK50_RETURN_FIXTURE_EMBEDDED
#include "sdk_route_fixture.cpp"
#undef ARK50_RETURN_FIXTURE_EMBEDDED

int wmain(int argc, wchar_t** argv) {
    if (argc != 6 || !is_nonce(argv[2])) return 2;
    const std::wstring scenario(argv[3]), nonce(argv[2]);
    unsigned initialCalls = 0;
    uint64_t preinitTicks = 0;
    if (scenario == L"preinitialized_module") {
        HMODULE early = LoadLibraryW(argv[4]);
        if (!early) return 11;
        auto init = reinterpret_cast<void(*)(const wchar_t*)>(GetProcAddress(early, "Ark50DelayedInit"));
        auto count = reinterpret_cast<unsigned(*)()>(GetProcAddress(early, "Ark50DelayedCalls"));
        if (!init || !count) return 12;
        preinitTicks = ticks(); init(nullptr); initialCalls = count();
    }
    const auto gadgetLoad = ticks();
    if (!LoadLibraryW(argv[1])) return 3;
    FILETIME create{}, exit{}, kernel{}, user{};
    LARGE_INTEGER frequency{};
    if (!GetProcessTimes(GetCurrentProcess(), &create, &exit, &kernel, &user) ||
        !QueryPerformanceFrequency(&frequency)) return 4;
    const uint64_t birth = (uint64_t(create.dwHighDateTime) << 32) | create.dwLowDateTime;
    std::printf("{\"pid\":%lu,\"birth_filetime\":%llu,\"qpc_frequency\":%llu,\"initial_sdk_calls\":%u,\"preinit_qpc\":%llu,\"gadget_load_qpc\":%llu}\n", GetCurrentProcessId(),
        static_cast<unsigned long long>(birth), static_cast<unsigned long long>(frequency.QuadPart), initialCalls,
        static_cast<unsigned long long>(preinitTicks), static_cast<unsigned long long>(gadgetLoad));
    std::fflush(stdout);
    if (std::getchar() != 'R') return 5;
    const auto begin = ticks();
    if (scenario == L"delayed_8s") Sleep(8500);
    HMODULE first = LoadLibraryW(argv[4]);
    if (!first) return 6;
    const auto firstLoaded = ticks();
    HMODULE second = nullptr;
    uint64_t initEntered = 0;
    auto init = reinterpret_cast<void(*)(const wchar_t*)>(GetProcAddress(first, "Ark50DelayedInit"));
    if (!init) return 7;
    if (scenario == L"nested_init_load") {
        initEntered = ticks();
        init(argv[5]); // The hooked init entry runs before the dependency is loaded.
        second = GetModuleHandleW(argv[5]);
    } else if (scenario != L"missing_module" && scenario != L"version_before_targets") {
        second = LoadLibraryW(argv[5]);
    }
    const auto secondLoaded = ticks();
    if (scenario != L"missing_module" && scenario != L"version_before_targets" && !second) return 8;
    std::printf("{\"nonce\":\"%ls\",\"load_begin\":%llu,\"first_loaded\":%llu,\"second_loaded\":%llu,"
        "\"init_entered\":%llu,\"second_present\":%s}\n", nonce.c_str(),
        static_cast<unsigned long long>(begin), static_cast<unsigned long long>(firstLoaded),
        static_cast<unsigned long long>(secondLoaded), static_cast<unsigned long long>(initEntered),
        second ? "true" : "false");
    std::fflush(stdout);
    if (scenario == L"version_before_targets") {
        const std::wstring original = L"https://ark50.fixture.invalid/version?appcode=80&source=synthetic";
        versionValue = Ark50StringNew(original.data(), int32_t(original.size()));
        auto blocked = Ark50BuildVersionUrl();
        std::printf("{\"nonce\":\"%ls\",\"early_target_chars\":%ld}\n", nonce.c_str(), long(blocked ? blocked->length : -1));
        std::fflush(stdout);
    }
    // The controller sends C only after full READY; failed cases get Q directly.
    const int command = std::getchar();
    if (command == 'Q') return 0;
    if (command != 'C' || !second) return 9;
    init(nullptr);
    auto dependentInit = reinterpret_cast<void(*)(const wchar_t*)>(GetProcAddress(second, "Ark50DelayedInit"));
    if (!dependentInit) return 13;
    dependentInit(nullptr);
    Ark50InitLibrary();
    const std::wstring json = L"{\"nonce\":\"" + nonce + L"\",\"gameConfig\":{\"env\":\"prod\"}}";
    configValue = Ark50StringNew(json.data(), int32_t(json.size()));
    const std::wstring original = L"https://ark50.fixture.invalid/version?appcode=80&source=synthetic";
    versionValue = Ark50StringNew(original.data(), int32_t(original.size()));
    auto config = Ark50LoadExtraConfig();
    auto target = Ark50BuildVersionUrl();
    HttpReceipt http{};
    const BOOL consumed = target && target->length > 0 &&
        Ark50OwnedGet(target->chars, uint32_t(target->length), &http);
    std::printf("{\"nonce\":\"%ls\",\"consumed\":%s,\"config_chars\":%ld,\"http\":{\"status\":%lu,\"bytes\":%lu}}\n",
        nonce.c_str(), consumed ? "true" : "false", long(config ? config->length : -1), http.status, http.bytes);
    std::fflush(stdout);
    return std::getchar() == 'Q' ? 0 : 10;
}
#endif
