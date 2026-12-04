// ARK-40 Stage B: real Windows process and Job evidence, file marker for the boundary.
// This program can create only copies of its own process image. It has no networking APIs.
#define WIN32_LEAN_AND_MEAN
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <cstddef>
#include <cstdlib>
#include <iostream>
#include <iterator>
#include <memory>
#include <stdexcept>
#include <string>

struct Handle {
    HANDLE value;
    ~Handle() { if (value && value != INVALID_HANDLE_VALUE) CloseHandle(value); }
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
    explicit Handle(HANDLE handle) : value(handle) {}
};

[[noreturn]] void win_error(const char* operation) {
    const DWORD error = GetLastError();
    throw std::runtime_error(std::string(operation) + " win32=" + std::to_string(error));
}

bool wait_signaled(HANDLE object, DWORD milliseconds) {
    const DWORD status = WaitForSingleObject(object, milliseconds);
    if (status == WAIT_FAILED) win_error("WaitForSingleObject");
    if (status != WAIT_OBJECT_0 && status != WAIT_TIMEOUT) throw std::runtime_error("unexpected wait status");
    return status == WAIT_OBJECT_0;
}

void terminate(HANDLE process) {
    if (!TerminateProcess(process, 70)) win_error("TerminateProcess");
    if (!wait_signaled(process, 3000)) throw std::runtime_error("terminated fixture process did not signal");
}

void resume(HANDLE thread) {
    if (ResumeThread(thread) != 1) win_error("ResumeThread");
}

ULONGLONG filetime(FILETIME value) {
    ULARGE_INTEGER number{};
    number.LowPart = value.dwLowDateTime;
    number.HighPart = value.dwHighDateTime;
    return number.QuadPart;
}

LONGLONG qpc() {
    LARGE_INTEGER ticks{};
    if (!QueryPerformanceCounter(&ticks)) win_error("QueryPerformanceCounter");
    return ticks.QuadPart;
}

struct Process {
    Handle handle;
    Handle thread;
    DWORD pid;

    explicit Process(PROCESS_INFORMATION info) : handle(info.hProcess), thread(info.hThread), pid(info.dwProcessId) {}
    ~Process() {
        if (WaitForSingleObject(handle.value, 0) == WAIT_TIMEOUT) {
            TerminateProcess(handle.value, 71);
            WaitForSingleObject(handle.value, 3000);
        }
    }
};

std::wstring image_path() {
    wchar_t image[32768];
    const DWORD size = GetModuleFileNameW(nullptr, image, static_cast<DWORD>(std::size(image)));
    if (!size || size == std::size(image)) win_error("GetModuleFileNameW");
    return {image, size};
}

struct JobAttribute {
    std::unique_ptr<void, decltype(&std::free)> storage{nullptr, &std::free};
    LPPROC_THREAD_ATTRIBUTE_LIST list = nullptr;

    explicit JobAttribute(HANDLE* job) {
        if (!job) return;
        SIZE_T size = 0;
        InitializeProcThreadAttributeList(nullptr, 1, 0, &size);
        if (!size) win_error("InitializeProcThreadAttributeList(size)");
        storage.reset(std::malloc(size));
        if (!storage) throw std::bad_alloc();
        auto* attributes = static_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(storage.get());
        if (!InitializeProcThreadAttributeList(attributes, 1, 0, &size)) {
            win_error("InitializeProcThreadAttributeList");
        }
        if (!UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST, job, sizeof(*job),
                                       nullptr, nullptr)) {
            const DWORD error = GetLastError();
            DeleteProcThreadAttributeList(attributes);
            SetLastError(error);
            win_error("UpdateProcThreadAttribute(JOB_LIST)");
        }
        list = attributes;
    }
    ~JobAttribute() { if (list) DeleteProcThreadAttributeList(list); }
};

Process spawn(const wchar_t* role, const std::wstring& event, HANDLE job = nullptr) {
    const auto image = image_path();
    std::wstring command = L"\"" + image + L"\" " + role + L" " + event;
    STARTUPINFOEXW startup{};
    JobAttribute attributes(job ? &job : nullptr);
    startup.StartupInfo.cb = job ? sizeof(startup) : sizeof(startup.StartupInfo);
    startup.lpAttributeList = attributes.list;
    DWORD flags = CREATE_SUSPENDED | CREATE_NO_WINDOW;
    if (job) flags |= EXTENDED_STARTUPINFO_PRESENT;
    PROCESS_INFORMATION info{};
    if (!CreateProcessW(image.c_str(), command.data(), nullptr, nullptr, FALSE, flags, nullptr, nullptr,
                        &startup.StartupInfo, &info)) {
        win_error("CreateProcessW");
    }
    return Process(info);
}

int worker(const std::wstring& name, bool root) {
    Handle signal(OpenEventW(SYNCHRONIZE, FALSE, name.c_str()));
    if (!signal.value) win_error("OpenEventW");
    if (root) {
        auto descendant = spawn(L"--leaf", name);
        resume(descendant.thread.value);
        return wait_signaled(signal.value, 15000) && wait_signaled(descendant.handle.value, 2000) ? 0 : 2;
    }
    return wait_signaled(signal.value, 15000) ? 0 : 2;
}

JOBOBJECT_BASIC_ACCOUNTING_INFORMATION accounting(HANDLE job) {
    JOBOBJECT_BASIC_ACCOUNTING_INFORMATION info{};
    if (!QueryInformationJobObject(job, JobObjectBasicAccountingInformation, &info, sizeof(info), nullptr)) {
        win_error("QueryInformationJobObject(accounting)");
    }
    return info;
}

void assert_membership(HANDLE process, HANDLE job, bool expected) {
    BOOL member = FALSE;
    if (!IsProcessInJob(process, job, &member)) win_error("IsProcessInJob");
    if ((member != FALSE) != expected) throw std::runtime_error("unexpected fixture Job membership");
}

void wait_until_count(HANDLE job, DWORD count) {
    const auto deadline = GetTickCount64() + 3000;
    do {
        if (accounting(job).ActiveProcesses == count) return;
        Sleep(5);
    } while (GetTickCount64() < deadline);
    alignas(JOBOBJECT_BASIC_PROCESS_ID_LIST) std::byte snapshot[
        sizeof(JOBOBJECT_BASIC_PROCESS_ID_LIST) + sizeof(ULONG_PTR) * 7]{};
    auto* ids = reinterpret_cast<JOBOBJECT_BASIC_PROCESS_ID_LIST*>(snapshot);
    if (QueryInformationJobObject(job, JobObjectBasicProcessIdList, snapshot, sizeof(snapshot), nullptr)) {
        for (DWORD index = 0; index < ids->NumberOfProcessIdsInList; ++index) {
            const DWORD pid = static_cast<DWORD>(ids->ProcessIdList[index]);
            Handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid));
            wchar_t name[1024]{};
            DWORD size = std::size(name);
            if (process.value && QueryFullProcessImageNameW(process.value, 0, name, &size)) {
                const std::wstring path(name, size);
                std::wcerr << pid << L' ' << path.substr(path.find_last_of(L"\\/") + 1) << L'\n';
            } else {
                std::wcerr << pid << L" <image unavailable>\n";
            }
        }
    }
    throw std::runtime_error("Job accounting deadline exceeded wanted=" + std::to_string(count) +
                             " active=" + std::to_string(accounting(job).ActiveProcesses));
}

DWORD leaf_pid(HANDLE job, DWORD root) {
    alignas(JOBOBJECT_BASIC_PROCESS_ID_LIST) std::byte buffer[
        sizeof(JOBOBJECT_BASIC_PROCESS_ID_LIST) + sizeof(ULONG_PTR)]{};
    auto* processes = reinterpret_cast<JOBOBJECT_BASIC_PROCESS_ID_LIST*>(buffer);
    if (!QueryInformationJobObject(job, JobObjectBasicProcessIdList, buffer, sizeof(buffer), nullptr)) {
        win_error("QueryInformationJobObject(process list)");
    }
    if (processes->NumberOfAssignedProcesses != 2 || processes->NumberOfProcessIdsInList != 2) {
        throw std::runtime_error("unexpected roster in owned Job");
    }
    if (processes->ProcessIdList[0] == root && processes->ProcessIdList[1] != root) {
        return static_cast<DWORD>(processes->ProcessIdList[1]);
    }
    if (processes->ProcessIdList[1] == root && processes->ProcessIdList[0] != root) {
        return static_cast<DWORD>(processes->ProcessIdList[0]);
    }
    throw std::runtime_error("invalid Job member roster");
}

void assert_marker(const wchar_t* path) {
    if (GetFileAttributesW(path) == INVALID_FILE_ATTRIBUTES) win_error("marker missing");
}

void remove_marker(const wchar_t* path) {
    if (!DeleteFileW(path)) win_error("DeleteFileW(marker)");
    if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND) {
        throw std::runtime_error("marker removal unconfirmed");
    }
}

void print_process(HANDLE process, DWORD pid) {
    FILETIME born{}, stopped{}, kernel{}, user{};
    DWORD status = 0;
    if (!GetProcessTimes(process, &born, &stopped, &kernel, &user)) win_error("GetProcessTimes");
    if (!GetExitCodeProcess(process, &status)) win_error("GetExitCodeProcess");
    std::cout << "{\"pid\":" << pid << ",\"born_filetime\":\"" << filetime(born)
              << "\",\"exit_filetime\":\"" << filetime(stopped) << "\",\"exit_code\":" << status << '}';
}

int exercise(const std::wstring& mode, const wchar_t* marker) {
    const bool negative = mode == L"early-release";
    const bool normal = mode == L"normal";
    const bool lost_controller = mode == L"controller-exit";
    const bool lost_guard = mode == L"guard-exit";
    const bool timeout = mode == L"timeout";
    const bool hold = mode == L"proof-withheld";
    if (!(negative || normal || lost_controller || lost_guard || timeout || hold)) {
        throw std::runtime_error("unknown fixture scenario");
    }
    const std::wstring event = L"Local\\ARK40-job-" + std::to_wstring(GetCurrentProcessId()) +
                               L"-" + std::to_wstring(qpc());
    SetLastError(ERROR_SUCCESS);
    Handle signal(CreateEventW(nullptr, TRUE, FALSE, event.c_str()));
    if (!signal.value || GetLastError() == ERROR_ALREADY_EXISTS) win_error("CreateEventW");
    Handle job(CreateJobObjectW(nullptr, nullptr));
    if (!job.value) win_error("CreateJobObjectW");
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job.value, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
        win_error("SetInformationJobObject");
    }
    {
        Handle file(CreateFileW(marker, GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
        if (file.value == INVALID_HANDLE_VALUE) win_error("CreateFileW(marker)");
    }
    const auto armed = qpc();
    auto controller = spawn(L"--leaf", event);
    auto guard = spawn(L"--leaf", event);
    assert_membership(controller.handle.value, job.value, false);
    assert_membership(guard.handle.value, job.value, false);
    resume(controller.thread.value);
    resume(guard.thread.value);
    auto root = spawn(L"--root", event, job.value);
    assert_membership(root.handle.value, job.value, true);
    resume(root.thread.value);
    wait_until_count(job.value, 2);
    const DWORD descendant_id = leaf_pid(job.value, root.pid);
    Handle descendant(OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, FALSE, descendant_id));
    if (!descendant.value) win_error("OpenProcess(owned descendant)");
    assert_membership(descendant.value, job.value, true);

    if (lost_controller) terminate(controller.handle.value);
    if (lost_guard || negative) terminate(guard.handle.value);
    if (timeout && wait_signaled(root.handle.value, 250)) {
        throw std::runtime_error("fixture exited before modeled deadline");
    }
    const auto stop = qpc();
    assert_marker(marker);
    const auto live = accounting(job.value).ActiveProcesses;
    if (live != 2 || wait_signaled(root.handle.value, 0) || wait_signaled(descendant.value, 0)) {
        throw std::runtime_error("fault did not find the expected live tree active=" + std::to_string(live));
    }
    auto release = 0LL;
    DWORD active_at_release = 0;
    if (negative) {
        // Model the independent disappearance of the boundary before the watchdog runs.
        remove_marker(marker);
        release = qpc();
        active_at_release = accounting(job.value).ActiveProcesses;
        if (active_at_release != 2 || wait_signaled(root.handle.value, 0) || wait_signaled(descendant.value, 0)) {
            throw std::runtime_error("negative control failed to expose a live tree at release");
        }
    }
    if (normal) {
        if (!SetEvent(signal.value)) win_error("SetEvent");
    } else if (!TerminateJobObject(job.value, 72)) {
        win_error("TerminateJobObject");
    }
    if (!wait_signaled(root.handle.value, 3000) || !wait_signaled(descendant.value, 3000)) {
        throw std::runtime_error("fixture process handle not signaled; preserve boundary");
    }
    wait_until_count(job.value, 0);
    const auto drained = qpc();
    const auto final_accounting = accounting(job.value);
    if (!negative) {
        assert_marker(marker);
        if (!hold) {
            active_at_release = accounting(job.value).ActiveProcesses;
            if (active_at_release != 0) throw std::runtime_error("Job reactivated; preserve boundary");
            remove_marker(marker);
            release = qpc();
        }
    }
    if (!SetEvent(signal.value)) win_error("SetEvent(auxiliary cleanup)");
    if (!wait_signaled(controller.handle.value, 3000) || !wait_signaled(guard.handle.value, 3000)) {
        throw std::runtime_error("auxiliary fixture cleanup did not finish");
    }
    if ((negative && release >= drained) || (!negative && !hold && release <= drained)) {
        throw std::runtime_error("unexpected boundary ordering");
    }
    std::cout << "{\"boundary\":\"file-marker\",\"qpc_armed\":" << armed
              << ",\"qpc_stop\":" << stop << ",\"qpc_drained\":" << drained
              << ",\"qpc_release\":" << release << ",\"active_at_release\":";
    if (hold) std::cout << "null";
    else std::cout << active_at_release;
    std::cout
              << ",\"active_after_drain\":" << final_accounting.ActiveProcesses
              << ",\"job_total_accounting\":" << final_accounting.TotalProcesses << ",\"root\":";
    print_process(root.handle.value, root.pid);
    std::cout << ",\"descendant\":";
    print_process(descendant.value, descendant_id);
    std::cout << ",\"controller\":";
    print_process(controller.handle.value, controller.pid);
    std::cout << ",\"guard\":";
    print_process(guard.handle.value, guard.pid);
    std::cout << ",\"boundary_held\":" << (hold ? "true" : "false")
              << ",\"ordered\":" << (release > drained ? "true" : "false")
              << ",\"bootstrap_observation\":\"not_executed\",\"runtime_ready\":false}\n";
    if (hold) return 4;
    return negative ? 3 : 0;
}

int wmain(int argc, wchar_t** argv) {
    try {
        if (argc != 3) throw std::runtime_error("usage: bootstrap_lifecycle_fixture <scenario> <new marker>");
        const std::wstring mode = argv[1];
        if (mode == L"--root" || mode == L"--leaf") return worker(argv[2], mode == L"--root");
        return exercise(mode, argv[2]);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
