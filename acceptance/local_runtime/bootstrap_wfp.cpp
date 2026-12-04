// ARK-40: hold a dynamic block policy, or send an owned socket probe.
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <fwpmu.h>
#include <rpc.h>
#include <cwchar>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

#ifndef FWPM_SESSION_FLAG_DYNAMIC
#define FWPM_SESSION_FLAG_DYNAMIC 0x00000001
#endif
#ifndef FWPM_FILTER_FLAG_CLEAR_ACTION_RIGHT
#define FWPM_FILTER_FLAG_CLEAR_ACTION_RIGHT 0x00000008
#endif

// Windows SDK fwpmu.h GUIDs, also used with SDKs that omit their declarations.
const GUID app_id = {0xd78e1e87, 0x8644, 0x4ea5, {0x94, 0x37, 0xd8, 0x09, 0xec, 0xef, 0xc9, 0x71}};
const GUID layers[] = {
    {0xc38d57d1, 0x05a7, 0x4c33, {0x90, 0x4f, 0x7f, 0xbc, 0xee, 0xe6, 0x0e, 0x82}},
    {0x4a72393b, 0x319f, 0x44bc, {0x84, 0xc3, 0xba, 0x54, 0xdc, 0xb3, 0xb6, 0xb4}},
    {0xe1cd9fe7, 0xf4b5, 0x4273, {0x96, 0xc0, 0x59, 0x2e, 0x48, 0x7b, 0x86, 0x50}},
    {0xa3b42c97, 0x9f04, 0x4672, {0xb8, 0x7e, 0xce, 0xe9, 0xc4, 0x83, 0x25, 0x7f}},
};
const char* layer_names[] = {"connect-v4", "connect-v6", "accept-v4", "accept-v6"};
const wchar_t name[] = L"ArkDPS ARK-40 temporary observation";

void check(DWORD status, const char* api) {
    if (status != ERROR_SUCCESS) {
        throw std::runtime_error(std::string(api) + " status=" + std::to_string(status));
    }
}

struct Engine {
    HANDLE handle = nullptr;
    ~Engine() { if (handle) FwpmEngineClose0(handle); }
};

struct OwnedHandle {
    HANDLE handle;
    ~OwnedHandle() { if (handle) CloseHandle(handle); }
};

int job_probe(const wchar_t* image) {
    OwnedHandle job{CreateJobObjectW(nullptr, nullptr)};
    if (!job.handle) check(GetLastError(), "CreateJobObjectW");
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job.handle, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
        check(GetLastError(), "SetInformationJobObject");
    }
    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION child{};
    std::wstring command = std::wstring(L"\"") + image + L"\" job-wait";
    if (!CreateProcessW(image, command.data(), nullptr, nullptr, FALSE, CREATE_SUSPENDED | CREATE_NO_WINDOW,
                        nullptr, nullptr, &startup, &child)) {
        check(GetLastError(), "CreateProcessW");
    }
    OwnedHandle process{child.hProcess};
    OwnedHandle thread{child.hThread};
    if (!AssignProcessToJobObject(job.handle, process.handle)) {
        const DWORD error = GetLastError();
        TerminateProcess(process.handle, 1);
        WaitForSingleObject(process.handle, 2000);
        check(error, "AssignProcessToJobObject");
    }
    if (ResumeThread(thread.handle) == static_cast<DWORD>(-1)) check(GetLastError(), "ResumeThread");
    if (WaitForSingleObject(process.handle, 200) != WAIT_TIMEOUT) {
        throw std::runtime_error("owned child did not remain live");
    }
    FILETIME born{}, exited{}, kernel{}, user{};
    if (!GetProcessTimes(process.handle, &born, &exited, &kernel, &user)) check(GetLastError(), "GetProcessTimes");
    ULARGE_INTEGER time{};
    time.LowPart = born.dwLowDateTime;
    time.HighPart = born.dwHighDateTime;
    check(CloseHandle(job.handle) ? 0 : GetLastError(), "CloseHandle(job)");
    job.handle = nullptr;
    if (WaitForSingleObject(process.handle, 2000) != WAIT_OBJECT_0) {
        TerminateProcess(process.handle, 1);
        throw std::runtime_error("job did not clean up owned child");
    }
    std::cout << child.dwProcessId << ' ' << time.QuadPart << std::endl;
    return 0;
}

FWPM_FILTER_CONDITION0 image_condition(FWP_BYTE_BLOB* blob) {
    FWPM_FILTER_CONDITION0 condition{};
    condition.fieldKey = app_id;
    condition.matchType = FWP_MATCH_EQUAL;
    condition.conditionValue.type = FWP_BYTE_BLOB_TYPE;
    condition.conditionValue.byteBlob = blob;
    return condition;
}

void report_drops(HANDLE engine, FWPM_FILTER_CONDITION0& condition, const FILETIME& start,
                  const std::vector<UINT64>& ids, size_t target) {
    FWPM_NET_EVENT_ENUM_TEMPLATE0 query{};
    query.startTime = start;
    GetSystemTimeAsFileTime(&query.endTime);
    query.numFilterConditions = 1;
    query.filterCondition = &condition;
    HANDLE enumeration = nullptr;
    check(FwpmNetEventCreateEnumHandle0(engine, &query, &enumeration), "FwpmNetEventCreateEnumHandle0");
    FWPM_NET_EVENT0** events = nullptr;
    UINT32 count = 0;
    DWORD status = FwpmNetEventEnum0(engine, enumeration, 4096, &events, &count);
    if (status == ERROR_SUCCESS) {
        for (UINT32 i = 0; i < count; ++i) {
            const auto& event = *events[i];
            if (event.type != FWPM_NET_EVENT_TYPE_CLASSIFY_DROP) continue;
            const UINT64 id = event.classifyDrop->filterId;
            bool owned = false;
            for (size_t layer = 0; layer < std::size(layers); ++layer) {
                if (ids[target * std::size(layers) + layer] == id) owned = true;
            }
            if (!owned) continue;
            ULARGE_INTEGER time{};
            time.LowPart = event.header.timeStamp.dwLowDateTime;
            time.HighPart = event.header.timeStamp.dwHighDateTime;
            char endpoint[INET6_ADDRSTRLEN] = "?";
            if (event.header.ipVersion == FWP_IP_VERSION_V4) {
                const UINT32 addr = htonl(event.header.remoteAddrV4);
                InetNtopA(AF_INET, &addr, endpoint, sizeof(endpoint));
            } else if (event.header.ipVersion == FWP_IP_VERSION_V6) {
                InetNtopA(AF_INET6, event.header.remoteAddrV6.byteArray16, endpoint, sizeof(endpoint));
            }
            std::cout << "drop " << target << ' ' << id << ' ' << time.QuadPart << ' '
                      << event.header.flags << ' ' << unsigned(event.header.ipProtocol) << ' '
                      << endpoint << ' ' << event.header.remotePort << ' ' << event.header.localPort << '\n';
        }
        if (count == 4096) std::cout << "drop-enumeration-saturated " << target << '\n';
    }
    FwpmFreeMemory0(reinterpret_cast<void**>(&events));
    FwpmNetEventDestroyEnumHandle0(engine, enumeration);
    check(status, "FwpmNetEventEnum0");
}

// A fixed deadline and a parent pipe bound the lifetime independently of Python finally.
void wait_for_owner(DWORD seconds) {
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    const ULONGLONG until = GetTickCount64() + 1000ULL * seconds;
    while (GetTickCount64() < until) {
        DWORD pending = 0;
        if (!PeekNamedPipe(input, nullptr, 0, nullptr, &pending, nullptr) || pending) return;
        Sleep(50);
    }
}

int guard(DWORD seconds, int count, wchar_t** targets) {
    if (GetFileType(GetStdHandle(STD_INPUT_HANDLE)) != FILE_TYPE_PIPE) {
        throw std::runtime_error("guard requires a supervising parent pipe");
    }
    Engine engine;
    FWPM_SESSION0 session{};
    session.flags = FWPM_SESSION_FLAG_DYNAMIC;
    session.txnWaitTimeoutInMSec = 2000;
    session.displayData.name = const_cast<wchar_t*>(name);
    check(FwpmEngineOpen0(nullptr, RPC_C_AUTHN_WINNT, nullptr, &session, &engine.handle), "FwpmEngineOpen0");
    FWP_VALUE0* option = nullptr;
    check(FwpmEngineGetOption0(engine.handle, FWPM_ENGINE_COLLECT_NET_EVENTS, &option), "FwpmEngineGetOption0");
    const bool collects = option->type == FWP_UINT32 && option->uint32 != 0;
    FwpmFreeMemory0(reinterpret_cast<void**>(&option));
    if (!collects) throw std::runtime_error("WFP event collection unavailable; policy left unchanged");

    FWPM_SUBLAYER0 sublayer{};
    check(UuidCreate(&sublayer.subLayerKey), "UuidCreate");
    sublayer.displayData.name = const_cast<wchar_t*>(name);
    sublayer.weight = 0xFFFF;
    check(FwpmTransactionBegin0(engine.handle, 0), "FwpmTransactionBegin0");
    check(FwpmSubLayerAdd0(engine.handle, &sublayer, nullptr), "FwpmSubLayerAdd0");
    std::vector<UINT64> ids;
    for (int target = 0; target < count; ++target) {
        FWP_BYTE_BLOB* blob = nullptr;
        check(FwpmGetAppIdFromFileName0(targets[target], &blob), "FwpmGetAppIdFromFileName0");
        auto condition = image_condition(blob);
        for (const GUID& layer : layers) {
            FWPM_FILTER0 filter{};
            filter.displayData.name = const_cast<wchar_t*>(name);
            filter.layerKey = layer;
            filter.subLayerKey = sublayer.subLayerKey;
            filter.weight.type = FWP_EMPTY;
            filter.action.type = FWP_ACTION_BLOCK;
            filter.flags = FWPM_FILTER_FLAG_CLEAR_ACTION_RIGHT;
            filter.numFilterConditions = 1;
            filter.filterCondition = &condition;
            UINT64 id = 0;
            const DWORD status = FwpmFilterAdd0(engine.handle, &filter, nullptr, &id);
            if (status != ERROR_SUCCESS) FwpmFreeMemory0(reinterpret_cast<void**>(&blob));
            check(status, "FwpmFilterAdd0");
            ids.push_back(id);
        }
        FwpmFreeMemory0(reinterpret_cast<void**>(&blob));
    }
    FILETIME start{};
    GetSystemTimeAsFileTime(&start);
    check(FwpmTransactionCommit0(engine.handle), "FwpmTransactionCommit0");
    for (size_t i = 0; i < ids.size(); ++i) {
        std::cout << "filter " << i / std::size(layers) << ' ' << layer_names[i % std::size(layers)]
                  << ' ' << ids[i] << '\n';
    }
    std::cout << "active" << std::endl;
    wait_for_owner(seconds);
    for (int target = 0; target < count; ++target) {
        FWP_BYTE_BLOB* blob = nullptr;
        check(FwpmGetAppIdFromFileName0(targets[target], &blob), "FwpmGetAppIdFromFileName0");
        auto condition = image_condition(blob);
        try {
            report_drops(engine.handle, condition, start, ids, target);
        } catch (...) {
            FwpmFreeMemory0(reinterpret_cast<void**>(&blob));
            throw;
        }
        FwpmFreeMemory0(reinterpret_cast<void**>(&blob));
    }
    check(FwpmEngineClose0(engine.handle), "FwpmEngineClose0");
    engine.handle = nullptr;
    Engine verification;
    check(FwpmEngineOpen0(nullptr, RPC_C_AUTHN_WINNT, nullptr, nullptr, &verification.handle), "verify open");
    for (const auto id : ids) {
        FWPM_FILTER0* filter = nullptr;
        const DWORD status = FwpmFilterGetById0(verification.handle, id, &filter);
        FwpmFreeMemory0(reinterpret_cast<void**>(&filter));
        if (status != static_cast<DWORD>(FWP_E_FILTER_NOT_FOUND)) {
            throw std::runtime_error("filter removal unconfirmed id=" + std::to_string(id) +
                                     " status=" + std::to_string(status));
        }
    }
    FWPM_SUBLAYER0* removed_sublayer = nullptr;
    const DWORD status = FwpmSubLayerGetByKey0(verification.handle, &sublayer.subLayerKey, &removed_sublayer);
    FwpmFreeMemory0(reinterpret_cast<void**>(&removed_sublayer));
    if (status != static_cast<DWORD>(FWP_E_SUBLAYER_NOT_FOUND)) {
        throw std::runtime_error("sublayer removal unconfirmed status=" + std::to_string(status));
    }
    std::cout << "removed " << ids.size() << std::endl;
    return 0;
}

int dial(const wchar_t* transport, const wchar_t* host, const wchar_t* port, const wchar_t* token) {
    WSADATA winsock{};
    check(WSAStartup(MAKEWORD(2, 2), &winsock), "WSAStartup");
    ADDRINFOW hint{};
    hint.ai_flags = AI_NUMERICHOST | AI_NUMERICSERV;
    if (wcscmp(transport, L"tcp") == 0) hint.ai_socktype = SOCK_STREAM;
    else if (wcscmp(transport, L"udp") == 0) hint.ai_socktype = SOCK_DGRAM;
    else throw std::runtime_error("unknown transport");
    ADDRINFOW* address = nullptr;
    check(GetAddrInfoW(host, port, &hint, &address), "GetAddrInfoW");
    SOCKET fd = socket(address->ai_family, address->ai_socktype, address->ai_protocol);
    if (fd == INVALID_SOCKET) check(WSAGetLastError(), "socket");
    const std::wstring wide_token(token);
    const std::string payload(wide_token.begin(), wide_token.end());
    if (payload.empty() || payload.size() > 64) throw std::runtime_error("invalid nonce length");
    const DWORD timeout = 750;
    check(setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout)) == 0
              ? 0 : WSAGetLastError(), "setsockopt");
    const int connected = connect(fd, address->ai_addr, static_cast<int>(address->ai_addrlen));
    FreeAddrInfoW(address);
    if (connected == SOCKET_ERROR) check(WSAGetLastError(), "connect");
    const int sent = send(fd, payload.data(), static_cast<int>(payload.size()), 0);
    if (sent == SOCKET_ERROR) check(WSAGetLastError(), "send");
    char echo[64]{};
    const int size = recv(fd, echo, static_cast<int>(payload.size()),
                          hint.ai_socktype == SOCK_STREAM ? MSG_WAITALL : 0);
    if (size == SOCKET_ERROR) check(WSAGetLastError(), "recv");
    closesocket(fd);
    WSACleanup();
    if (size != static_cast<int>(payload.size()) || std::string(echo, size) != payload) return 2;
    std::cout << "echo" << std::endl;
    return 0;
}

int wmain(int argc, wchar_t** argv) {
    try {
        if (argc == 6 && wcscmp(argv[1], L"dial") == 0) {
            return dial(argv[2], argv[3], argv[4], argv[5]);
        }
        if (argc == 2 && wcscmp(argv[1], L"job-wait") == 0) {
            Sleep(10000);
            return 0;
        }
        if (argc == 3 && wcscmp(argv[1], L"job-probe") == 0) return job_probe(argv[2]);
        if (argc >= 4 && argc <= 7 && wcscmp(argv[1], L"hold-blocks") == 0) {
            const unsigned long seconds = std::stoul(argv[2]);
            if (seconds >= 5 && seconds <= 60) return guard(seconds, argc - 3, argv + 3);
        }
        throw std::runtime_error("usage: dial <tcp|udp> <numeric IP> <port> <nonce>; job-probe <owned executable>; "
                                 "hold-blocks <5..60 seconds> <reviewed absolute image path>...");
    } catch (const std::exception& error) {
        std::cerr << error.what() << std::endl;
        return 1;
    }
}
