#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>

#include <atomic>
#include <cstdio>
#include <map>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace {
constexpr DWORD payload_size = 1024 * 1024;
constexpr DWORD completion_limit_ms = 2000;

[[noreturn]] void fail(const char* stage, DWORD status) {
    std::fprintf(stderr, "%s: %lu\n", stage, static_cast<unsigned long>(status));
    // The process owns all handles and buffers. Preserve them until exit on
    // a failed drain, rather than destroying an OVERLAPPED Windows can still use.
    ExitProcess(1);
}

struct Handle {
    HANDLE value;
    explicit Handle(HANDLE handle, const char* stage) : value(handle) {
        if (!value || value == INVALID_HANDLE_VALUE) fail(stage, GetLastError());
    }
    ~Handle() { CloseHandle(value); }
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
};

struct Operation {
    Handle event{CreateEventW(nullptr, TRUE, FALSE, nullptr), "CreateEvent"};
    OVERLAPPED overlapped{};
    DWORD bytes = 0;

    Operation() { overlapped.hEvent = event.value; }

    DWORD status(HANDLE pipe) {
        return GetOverlappedResult(pipe, &overlapped, &bytes, FALSE)
            ? ERROR_SUCCESS : GetLastError();
    }

    DWORD drain(HANDLE pipe) {
        const DWORD waited = WaitForSingleObject(event.value, completion_limit_ms);
        if (waited != WAIT_OBJECT_0) fail("drain wait", waited);
        const DWORD finished = status(pipe);
        if (finished == ERROR_IO_INCOMPLETE) fail("drain incomplete", finished);
        return finished;
    }
};

DWORD submit(HANDLE pipe, Operation& io, std::vector<char>& buffer, bool write) {
    const BOOL immediate = write
        ? WriteFile(pipe, buffer.data(), payload_size, nullptr, &io.overlapped)
        : ReadFile(pipe, buffer.data(), payload_size, nullptr, &io.overlapped);
    return immediate ? ERROR_SUCCESS : GetLastError();
}

void probe(bool cancel_write, unsigned count, LARGE_INTEGER frequency) {
    const char* direction = cancel_write ? "server write" : "client read";
    const auto name = L"\\\\.\\pipe\\ArkDPS.CancelProbe." + std::to_wstring(GetCurrentProcessId())
        + (cancel_write ? L".write" : L".read");
    const Handle server(CreateNamedPipeW(name.c_str(),
        PIPE_ACCESS_OUTBOUND | FILE_FLAG_OVERLAPPED | FILE_FLAG_FIRST_PIPE_INSTANCE,
        PIPE_TYPE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS, 1, 4096, 4096, 0, nullptr),
        "CreateNamedPipe");
    std::vector<char> written(payload_size, 'x');
    std::vector<char> received(payload_size);
    std::map<std::pair<DWORD, DWORD>, unsigned> counts;
    unsigned diagnostics = 0;
    for (unsigned index = 0; index < count; ++index) {
        Operation connecting;
        if (ConnectNamedPipe(server.value, &connecting.overlapped)
                || GetLastError() != ERROR_IO_PENDING) fail("ConnectNamedPipe pending", GetLastError());
        const Handle client(CreateFileW(name.c_str(), GENERIC_READ, 0, nullptr,
            OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr), "CreateFile read-only");
        if (const DWORD connected = connecting.drain(server.value); connected)
            fail("ConnectNamedPipe completion", connected);

        const HANDLE target = cancel_write ? server.value : client.value;
        const HANDLE peer = cancel_write ? client.value : server.value;
        Operation old_io;
        Operation peer_io;
        const DWORD initial = submit(target, old_io, cancel_write ? written : received, cancel_write);
        if (initial != ERROR_IO_PENDING) fail("old I/O submission", initial);
        if (const DWORD pending = old_io.status(target); pending != ERROR_IO_INCOMPLETE)
            fail("old I/O no longer pending before race", pending);

        std::atomic<bool> ready{false};
        std::atomic<bool> release{false};
        std::atomic<bool> entering_peer{false};
        DWORD peer_status = ERROR_SUCCESS;
        std::thread partner([&] {
            ready.store(true, std::memory_order_release);
            while (!release.load(std::memory_order_acquire)) YieldProcessor();
            entering_peer.store(true, std::memory_order_release);
            peer_status = submit(peer, peer_io, cancel_write ? received : written, !cancel_write);
        });
        while (!ready.load(std::memory_order_acquire)) YieldProcessor();
        release.store(true, std::memory_order_release);
        // Some trials shift cancellation until the other thread enters its
        // call, while others race from the shared release gate.
        if (index % 2 == 0)
            while (!entering_peer.load(std::memory_order_acquire)) YieldProcessor();
        LARGE_INTEGER start, now;
        QueryPerformanceCounter(&start);
        const LONGLONG offset = frequency.QuadPart * ((index / 2) % 128) / 1000000;
        do {
            QueryPerformanceCounter(&now);
        } while (now.QuadPart - start.QuadPart < offset);

        const BOOL canceled = CancelIoEx(target, &old_io.overlapped);
        const DWORD cancel_status = canceled ? ERROR_SUCCESS : GetLastError();
        const DWORD first_query = old_io.status(target);
        if (cancel_status != ERROR_SUCCESS && cancel_status != ERROR_NOT_FOUND)
            fail("CancelIoEx", cancel_status);
        ++counts[{cancel_status, first_query}];
        const DWORD final = first_query == ERROR_IO_INCOMPLETE ? old_io.drain(target) : first_query;
        if (final != ERROR_SUCCESS && final != ERROR_OPERATION_ABORTED)
            fail("old I/O completion", final);
        if (first_query == ERROR_IO_INCOMPLETE && diagnostics++ < 8) {
            std::printf("%s trial=%u cancel=%lu first_query=%lu final=%lu bytes=%lu\n",
                direction, index, static_cast<unsigned long>(cancel_status),
                static_cast<unsigned long>(first_query), static_cast<unsigned long>(final),
                static_cast<unsigned long>(old_io.bytes));
            std::fflush(stdout);
        }
        partner.join();
        if (peer_status != ERROR_IO_PENDING && peer_status != ERROR_SUCCESS)
            fail("peer I/O submission", peer_status);
        if (peer_status == ERROR_IO_PENDING) {
            CancelIoEx(peer, &peer_io.overlapped);
            peer_io.drain(peer);
        }
        if (!DisconnectNamedPipe(server.value)) fail("DisconnectNamedPipe", GetLastError());
    }
    for (const auto& [statuses, trials] : counts) {
        std::printf("%s cancel=%lu first_query=%lu count=%u\n",
            direction, static_cast<unsigned long>(statuses.first),
            static_cast<unsigned long>(statuses.second), trials);
    }
}
}  // namespace

int main() {
    LARGE_INTEGER frequency;
    QueryPerformanceFrequency(&frequency);
    probe(true, 4096, frequency);
    probe(false, 4096, frequency);
}
