// Self-owned ARK-50 timing fixture. It exposes observation wrappers around its own I/O.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winhttp.h>

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <string>

namespace {
constexpr wchar_t loopback[] = L"127.0.0.1";
constexpr char response_body[] = "{\"fixture\":\"ark50\",\"ready\":true}\n";
constexpr uint32_t cycle_count = 32;

struct HttpHandle {
    HINTERNET value = nullptr;
    ~HttpHandle() { if (value) WinHttpCloseHandle(value); }
};

uint64_t ticks() {
    LARGE_INTEGER value;
    QueryPerformanceCounter(&value);
    return static_cast<uint64_t>(value.QuadPart);
}

bool is_nonce(const std::wstring& value) {
    return value.size() == 32 && value.find_first_not_of(L"0123456789abcdef") == std::wstring::npos;
}

struct Cycle {
    uint64_t elapsed;
    uintptr_t handle;
    uint32_t bytes;
};
}

extern "C" __declspec(dllexport) __declspec(noinline)
HANDLE Ark50OwnedOpen(const wchar_t* name, uint32_t, uint32_t) {
    return CreateFileW(name, GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                       FILE_ATTRIBUTE_NORMAL, nullptr);
}

extern "C" __declspec(dllexport) __declspec(noinline)
int32_t Ark50OwnedRead(HANDLE handle, uint32_t, char* output, uint32_t size) {
    DWORD read = 0;
    return ReadFile(handle, output, size, &read, nullptr) ? static_cast<int32_t>(read) : -1;
}

extern "C" __declspec(dllexport) __declspec(noinline)
BOOL Ark50OwnedClose(HANDLE handle, uint32_t) {
    // Materialize the result here so this export is never just a jump to the system API.
    return CloseHandle(handle) != FALSE ? TRUE : FALSE;
}

struct HttpReceipt {
    DWORD status;
    DWORD bytes;
};
static_assert(sizeof(HttpReceipt) == 8, "fixture observation ABI");

extern "C" __declspec(dllexport) __declspec(noinline)
BOOL Ark50OwnedGet(const wchar_t* url, uint32_t chars, HttpReceipt* result) {
    URL_COMPONENTS parts{};
    parts.dwStructSize = sizeof(parts);
    parts.dwHostNameLength = parts.dwUrlPathLength = parts.dwExtraInfoLength = DWORD(-1);
    if (!WinHttpCrackUrl(url, chars, 0, &parts) || parts.nScheme != INTERNET_SCHEME_HTTP ||
        std::wstring(parts.lpszHostName, parts.dwHostNameLength) != loopback) return FALSE;
    std::wstring path(parts.lpszUrlPath, parts.dwUrlPathLength);
    if (parts.dwExtraInfoLength) {
        const std::wstring query(parts.lpszExtraInfo, parts.dwExtraInfoLength);
        if (!((path == L"/api/game/get_latest" && query == L"?platform=Windows") ||
              (path == L"/app/v1/config" && query == L"?appCode=0123456789abcdef&platform=3") ||
              (path == L"/user/info/v1/basic" && query == L"?token=0123456789abcdef0123456789abcdef") ||
              (path == L"/u8/user/info/v2/agreement_version" && query == L"?token=0123456789abcdef0123456789abcdef"))) return FALSE;
        path += query;
    }
    HttpHandle session{WinHttpOpen(L"Ark50OwnedFixture/1", WINHTTP_ACCESS_TYPE_NO_PROXY, nullptr, nullptr, 0)};
    if (!session.value || !WinHttpSetTimeouts(session.value, 2000, 2000, 2000, 2000)) return FALSE;
    HttpHandle connection{WinHttpConnect(session.value, loopback, parts.nPort, 0)};
    if (!connection.value) return FALSE;
    HttpHandle request{WinHttpOpenRequest(connection.value, L"GET", path.c_str(), nullptr, nullptr, nullptr, 0)};
    if (!request.value) return FALSE;
    DWORD redirect = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
    if (!WinHttpSetOption(request.value, WINHTTP_OPTION_REDIRECT_POLICY, &redirect, sizeof(redirect)) ||
        !WinHttpSendRequest(request.value, nullptr, 0, nullptr, 0, 0, 0) ||
        !WinHttpReceiveResponse(request.value, nullptr)) return FALSE;
    DWORD size = sizeof(result->status);
    if (!WinHttpQueryHeaders(request.value, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                             nullptr, &result->status, &size, nullptr)) return FALSE;
    std::array<char, 256> body{};
    for (;;) {
        const DWORD wanted = static_cast<DWORD>(body.size()) - result->bytes;
        DWORD count = 0;
        if (!wanted || !WinHttpReadData(request.value, body.data() + result->bytes, wanted, &count)) return FALSE;
        if (!count) break;
        result->bytes += count;
    }
    return result->status == 200 && std::string(body.data(), result->bytes) == response_body;
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 4 || !is_nonce(argv[2])) return 2;
    const std::wstring nonce(argv[2]);
    const unsigned long port = std::wcstoul(argv[3], nullptr, 10);
    if (port == 0 || port > 65535) return 2;
    const HMODULE gadget = LoadLibraryW(argv[1]);
    if (!gadget) { std::printf("{\"load_error\":%lu}\n", GetLastError()); return 3; }

    FILETIME create{}, exit{}, kernel{}, user{};
    LARGE_INTEGER frequency{};
    if (!GetProcessTimes(GetCurrentProcess(), &create, &exit, &kernel, &user) ||
        !QueryPerformanceFrequency(&frequency)) return 4;
    const uint64_t birth = (uint64_t(create.dwHighDateTime) << 32) | create.dwLowDateTime;
    std::printf("{\"pid\":%lu,\"birth_filetime\":%llu,\"qpc_frequency\":%llu}\n",
                GetCurrentProcessId(), static_cast<unsigned long long>(birth),
                static_cast<unsigned long long>(frequency.QuadPart));
    std::fflush(stdout);
    if (std::getchar() != 'R') return 5;

    const std::wstring filename = L"ark50-" + nonce + L".fixture";
    const std::string content(nonce.begin(), nonce.end());
    HANDLE seed = CreateFileW(filename.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (seed == INVALID_HANDLE_VALUE) return 6;
    DWORD written = 0;
    const bool wrote = WriteFile(seed, content.data(), static_cast<DWORD>(content.size()), &written, nullptr) &&
        written == content.size();
    CloseHandle(seed);
    if (!wrote) return 6;

    std::array<Cycle, cycle_count> cycles{};
    for (uint32_t i = 0; i < cycle_count; ++i) {
        std::array<char, 64> output{};
        const uint64_t start = ticks();
        HANDLE handle = Ark50OwnedOpen(filename.c_str(), static_cast<uint32_t>(filename.size()), i);
        if (handle == INVALID_HANDLE_VALUE) return 7;
        const int32_t count = Ark50OwnedRead(handle, i, output.data(), static_cast<uint32_t>(output.size()));
        const BOOL closed = Ark50OwnedClose(handle, i);
        const uint64_t elapsed = ticks() - start;
        if (!closed || count != static_cast<int32_t>(content.size()) ||
            std::string(output.data(), count) != content) return 7;
        cycles[i] = {elapsed, reinterpret_cast<uintptr_t>(handle), static_cast<uint32_t>(count)};
    }
    const std::wstring url = L"http://127.0.0.1:" + std::to_wstring(port) + L"/ark50-fixture/" + nonce;
    HttpReceipt http{};
    if (!Ark50OwnedGet(url.c_str(), static_cast<uint32_t>(url.size()), &http)) return 8;

    std::printf("{\"nonce\":\"%ls\",\"cycles\":[", nonce.c_str());
    for (uint32_t i = 0; i < cycles.size(); ++i) {
        const auto& cycle = cycles[i];
        std::printf("%s{\"cycle\":%u,\"ticks\":%llu,\"handle\":\"0x%llx\",\"bytes\":%u}", i ? "," : "", i,
                    static_cast<unsigned long long>(cycle.elapsed), static_cast<unsigned long long>(cycle.handle), cycle.bytes);
    }
    std::printf("],\"http\":{\"status\":%lu,\"bytes\":%lu}}\n", http.status, http.bytes);
    std::fflush(stdout);
    return std::getchar() == 'Q' ? 0 : 9;
}
