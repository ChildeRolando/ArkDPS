// Authenticated local transport. No engine or JavaScript work runs in DllMain.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <sddl.h>
#include <algorithm>
#include <cstdint>
#include <optional>
#include <set>
#include <regex>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>
#include "json.hpp"
#include "engine.h"

namespace {
using Json = nlohmann::json;
constexpr std::size_t config_limit = 4 * 1024 * 1024;
constexpr std::size_t wire_limit = 8 * 1024 * 1024;
constexpr DWORD io_timeout = 15000;
constexpr DWORD startup_timeout = 120000;
constexpr DWORD stop_receipt_window = 15000;

struct Handle {
    HANDLE value = INVALID_HANDLE_VALUE;
    explicit Handle(HANDLE handle = INVALID_HANDLE_VALUE) : value(handle) {}
    ~Handle() { reset(); }
    void reset(HANDLE handle = INVALID_HANDLE_VALUE) {
        if (value && value != INVALID_HANDLE_VALUE) CloseHandle(value);
        value = handle;
    }
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
};

struct SafeError : std::runtime_error { using std::runtime_error::runtime_error; };

Json parse(const std::string& text) {
    // nlohmann's default parser accepts duplicate keys; reject ambiguous credentials.
    std::vector<std::set<std::string>> fields;
    return Json::parse(text, [&fields](int depth, Json::parse_event_t event, Json& value) {
        if (depth > 64) throw std::runtime_error("JSON nesting limit exceeded");
        if (event == Json::parse_event_t::object_start) fields.emplace_back();
        if (event == Json::parse_event_t::key && !fields.back().insert(value.get<std::string>()).second)
            throw std::runtime_error("duplicate JSON field");
        if (event == Json::parse_event_t::object_end) fields.pop_back();
        return true;
    });
}

std::wstring wide(const std::string& input) {
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, input.data(), static_cast<int>(input.size()), nullptr, 0);
    if (!count) throw std::runtime_error("invalid UTF-8");
    std::wstring result(count, L'\0');
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, input.data(), static_cast<int>(input.size()), result.data(), count))
        throw std::runtime_error("invalid UTF-8");
    return result;
}

bool safe_ascii(const std::string& value, std::size_t minimum, std::size_t maximum) {
    return value.size() >= minimum && value.size() <= maximum
        && std::all_of(value.begin(), value.end(), [](unsigned char c) {
            return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
                || (c >= '0' && c <= '9') || c == '_' || c == '-';
        });
}

std::uint64_t creation_time() {
    FILETIME created{}, exited{}, kernel{}, user{};
    if (!GetProcessTimes(GetCurrentProcess(), &created, &exited, &kernel, &user))
        throw std::runtime_error("cannot verify process instance");
    return (std::uint64_t(created.dwHighDateTime) << 32) | created.dwLowDateTime;
}

struct Security {
    PSECURITY_DESCRIPTOR descriptor = nullptr;
    SECURITY_ATTRIBUTES attributes{sizeof(SECURITY_ATTRIBUTES), nullptr, FALSE};
    Security() {
        HANDLE raw = nullptr;
        if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &raw))
            throw std::runtime_error("cannot obtain runtime user");
        Handle token(raw);
        DWORD size = 0;
        GetTokenInformation(token.value, TokenUser, nullptr, 0, &size);
        if (!size || size > 65536) throw std::runtime_error("invalid runtime user");
        std::vector<unsigned char> storage(size);
        if (!GetTokenInformation(token.value, TokenUser, storage.data(), size, &size))
            throw std::runtime_error("cannot obtain runtime user");
        LPWSTR sid = nullptr;
        if (!ConvertSidToStringSidW(reinterpret_cast<TOKEN_USER*>(storage.data())->User.Sid, &sid))
            throw std::runtime_error("cannot encode runtime user");
        std::wstring rule = L"D:P(A;;GA;;;" + std::wstring(sid) + L")";
        LocalFree(sid);
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(rule.c_str(), SDDL_REVISION_1, &descriptor, nullptr))
            throw std::runtime_error("cannot protect runtime transport");
        attributes.lpSecurityDescriptor = descriptor;
    }
    ~Security() { if (descriptor) LocalFree(descriptor); }
};

struct Config { std::string pipe, token, source; bool frida = false; };

Config configuration(HMODULE module) {
    std::vector<wchar_t> name(32768);
    DWORD length = GetModuleFileNameW(module, name.data(), static_cast<DWORD>(name.size()));
    if (!length || length >= name.size()) throw std::runtime_error("runtime module path unavailable");
    std::wstring path(name.data(), length);
    const auto dot = path.find_last_of(L'.');
    if (dot == std::wstring::npos) throw std::runtime_error("invalid runtime module path");
    path.replace(dot, path.size() - dot, L".json");
    Handle file(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL | FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
    LARGE_INTEGER size{};
    if (file.value == INVALID_HANDLE_VALUE || !GetFileSizeEx(file.value, &size)
            || size.QuadPart <= 0 || size.QuadPart > static_cast<LONGLONG>(config_limit))
        throw std::runtime_error("runtime configuration unavailable or oversized");
    std::string contents(static_cast<std::size_t>(size.QuadPart), '\0');
    DWORD read = 0;
    if (!ReadFile(file.value, contents.data(), static_cast<DWORD>(contents.size()), &read, nullptr)
            || read != contents.size()) throw std::runtime_error("runtime configuration truncated");
    Json config = parse(contents);
    const std::set<std::string> required{"pipe", "token", "process_instance", "source"};
    if (!config.is_object() || config.size() != required.size() + config.count("interceptor")) throw std::runtime_error("invalid runtime configuration");
    for (const auto& key : required) if (!config.contains(key)) throw std::runtime_error("invalid runtime configuration");
    if (!config["pipe"].is_string() || !config["token"].is_string() || !config["source"].is_string())
        throw std::runtime_error("invalid runtime configuration fields");
    const auto& instance = config["process_instance"];
    if (!instance.is_array() || instance.size() != 2 || !instance[0].is_number_unsigned()
            || !instance[1].is_number_unsigned() || instance[0].get<std::uint64_t>() != GetCurrentProcessId()
            || instance[1].get<std::uint64_t>() != creation_time())
        throw std::runtime_error("runtime configuration belongs to another process instance");
    Config result{config["pipe"].get<std::string>(), config["token"].get<std::string>(), config["source"].get<std::string>()};
    if (config.contains("interceptor")) {
        if (config.at("interceptor")!="frida") throw std::runtime_error("invalid interceptor");
        result.frida=true;
    }
    const std::string prefix = "\\\\.\\pipe\\ArkDPS.NativeEvents.";
    if (result.pipe.compare(0, prefix.size(), prefix) != 0
            || !safe_ascii(result.pipe.substr(prefix.size()), 1, 128)
            || !safe_ascii(result.token, 32, 128) || result.source.empty() || result.source.size() > config_limit)
        throw std::runtime_error("invalid runtime transport configuration");
    return result;
}

enum class IoResult { completed, timed_out, failed };

IoResult wait_io(HANDLE pipe, OVERLAPPED& operation, BOOL immediate, DWORD& bytes, DWORD timeout) {
    if (immediate) return IoResult::completed;
    if (GetLastError() != ERROR_IO_PENDING) return IoResult::failed;
    const auto wait = WaitForSingleObject(operation.hEvent, timeout);
    if (wait == WAIT_OBJECT_0)
        return GetOverlappedResult(pipe, &operation, &bytes, FALSE) ? IoResult::completed : IoResult::failed;
    CancelIoEx(pipe, &operation);
    // A completion can race cancellation. Keep its bytes instead of losing part of a frame.
    if (GetOverlappedResult(pipe, &operation, &bytes, TRUE)) return IoResult::completed;
    return wait == WAIT_TIMEOUT && GetLastError() == ERROR_OPERATION_ABORTED
        ? IoResult::timed_out : IoResult::failed;
}

IoResult connect(HANDLE pipe, DWORD timeout) {
    Handle event(CreateEventW(nullptr, TRUE, FALSE, nullptr));
    if (!event.value) return IoResult::failed;
    OVERLAPPED operation{};
    operation.hEvent = event.value;
    BOOL immediate = ConnectNamedPipe(pipe, &operation);
    if (!immediate && GetLastError() == ERROR_PIPE_CONNECTED) return IoResult::completed;
    DWORD bytes = 0;
    return wait_io(pipe, operation, immediate, bytes, timeout);
}

enum class ReadResult { line, idle, disconnected };

ReadResult read_line(HANDLE pipe, std::string& pending, std::string& line, DWORD timeout) {
    const ULONGLONG deadline = GetTickCount64() + timeout;
    while (true) {
        const auto newline = pending.find('\n');
        if (newline != std::string::npos) {
            if (newline > wire_limit) return ReadResult::disconnected;
            line = pending.substr(0, newline);
            pending.erase(0, newline + 1);
            return line.empty() ? ReadResult::disconnected : ReadResult::line;
        }
        if (pending.size() > wire_limit) return ReadResult::disconnected;
        char block[4096];
        DWORD bytes = 0;
        Handle event(CreateEventW(nullptr, TRUE, FALSE, nullptr));
        if (!event.value) return ReadResult::disconnected;
        OVERLAPPED operation{};
        operation.hEvent = event.value;
        BOOL immediate = ReadFile(pipe, block, sizeof(block), &bytes, &operation);
        const ULONGLONG now = GetTickCount64();
        const auto result = wait_io(pipe, operation, immediate, bytes,
                                    now < deadline ? static_cast<DWORD>(deadline - now) : 0);
        if (result == IoResult::timed_out && pending.empty()) return ReadResult::idle;
        if (result != IoResult::completed || !bytes) return ReadResult::disconnected;
        pending.append(block, bytes);
    }
}

bool write_payload(HANDLE pipe, std::string data) {
    if (data.size() > wire_limit) return false;
    data.push_back('\n');
    const ULONGLONG deadline = GetTickCount64() + io_timeout;
    std::size_t offset = 0;
    while (offset < data.size()) {
        Handle event(CreateEventW(nullptr, TRUE, FALSE, nullptr));
        if (!event.value) return false;
        OVERLAPPED operation{};
        operation.hEvent = event.value;
        DWORD bytes = 0;
        DWORD count = static_cast<DWORD>(std::min<std::size_t>(65536, data.size() - offset));
        BOOL immediate = WriteFile(pipe, data.data() + offset, count, &bytes, &operation);
        const ULONGLONG now = GetTickCount64();
        if (wait_io(pipe, operation, immediate, bytes,
                    now < deadline ? static_cast<DWORD>(deadline - now) : 0) != IoResult::completed || !bytes)
            return false;
        offset += bytes;
    }
    return true;
}

bool write_line(HANDLE pipe, const Json& value) {
    return write_payload(pipe, value.dump());
}

Json response_limit_error(std::size_t bytes, const std::string& operation, const Json& request) {
    Json error{{"code", "response_too_large"}, {"bytes", bytes}, {"limit", wire_limit}};
    if ((operation == "read" || operation == "terminal_read") && request.contains("after")
            && request["after"].is_number_unsigned() && request.contains("through")
            && request["through"].is_number_unsigned()) {
        const auto after = request["after"].get<std::uint64_t>();
        const auto through = request["through"].get<std::uint64_t>();
        if (through >= after) error["requested_event_count"] = through - after;
    }
    return error;
}

std::string legacy_rejection(const Json& error) {
    if (error.at("code") != "response_too_large")
        return error.value("diagnostic", std::string("native runtime request rejected"));
    auto message = "response_too_large; bytes=" + error.at("bytes").dump()
        + "; limit=" + error.at("limit").dump();
    if (error.contains("requested_event_count"))
        message += "; requested_event_count=" + error.at("requested_event_count").dump();
    return message;
}

bool equal_token(const std::string& left, const std::string& right) {
    unsigned difference = static_cast<unsigned>(left.size() ^ right.size());
    for (std::size_t i = 0; i < right.size(); ++i)
        difference |= static_cast<unsigned char>(right[i]) ^ (i < left.size() ? static_cast<unsigned char>(left[i]) : 0);
    return difference == 0;
}

Json hello(std::uint64_t queue_epoch) {
    auto ready=parse(arkdps::readiness());
    Json reply{{"provider", "arkdps-native-hooks"}, {"protocol", 1}, {"capture_pause_version", 1},{"ready",ready}};
    reply.update({{"transport_resume_version", 1}, {"transport_resume_select_version", 1},
                  {"queue_epoch", queue_epoch}});
    if(ready.value("native_mark_scheduler_version",Json())==1&&ready.value("mode_control_version",Json())==1)
        reply.update({{"native_mark_scheduler_version",1},{"mode_control_version",1}});
    return reply;
}

std::string safe_diagnostic(const char* message, const char* phase) {
    // Diagnostics are reconstructed from fixed vocabulary, never returned as a
    // truncated exception: a short first line can itself contain credentials.
    std::size_t length = 0;
    if (message) while (length < 4096 && message[length]) ++length;
    const std::string bounded(message ? message : "", length);
    const auto end = bounded.find_first_of("\r\n");
    const std::string first = bounded.substr(0, std::min<std::size_t>(end, 512));
    std::string type = "std::exception";
    for (const char* name : {"Error", "InternalError", "TypeError", "ReferenceError", "RangeError", "SyntaxError"}) {
        if (first.rfind(std::string(name) + ":", 0) == 0) { type = name; break; }
    }
    std::string detail;
    const std::vector<std::string> classes{"Entity", "Unit", "Buff", "BuffContainer", "BlockDamage", "Modifier",
        "BattleController", "Character", "BasicSkill", "SkillData", "LevelData", "Enemy", "BObject", "Attributes",
        "BattleFormula", "Ability", "BattleCharacterData"};
    const std::vector<std::string> fields{"m_hp", "<id>k__BackingField", "m_source", "m_blackboard",
        "<key>k__BackingField", "<instanceUid>k__BackingField", "<hasShield>k__BackingField", "m_target",
        "m_originalSource", "m_value", "realDelta", "<targetType>k__BackingField", "<damageType>k__BackingField",
        "<cancelReason>k__BackingField", "s_fixedFrameCnt", "s_fixedPlayTime", "m_logger", "m_levelData", "m_state",
        "levelId", "<data>k__BackingField", "uniqueId", "m_skill", "m_owner", "m_data", "prefabKey", "skillId",
        "name", "m_waitForSkillEnd", "m_currentTile", "<borned>k__BackingField", "<isDisappeared>k__BackingField"};
    for (const char* prefix : {"unsupported layout ", "missing field "}) {
        const std::string expected = std::string("Error: ") + prefix;
        if (first.rfind(expected, 0) != 0) continue;
        detail = expected;
        for (const auto& klass : classes) for (const auto& field : fields) {
            const auto symbol = klass + "." + field;
            if (first.substr(expected.size()) == symbol) detail += symbol;
        }
        if (detail == expected) detail.pop_back();
    }
    for (const char* prefix : {"class not found ", "ambiguous class "}) {
        const std::string expected = std::string("Error: ") + prefix;
        if (first.rfind(expected, 0) != 0) continue;
        detail = expected;
        for (const auto& klass : classes) if (first.substr(expected.size()) == klass) detail += klass;
        if (detail == expected) detail.pop_back();
    }
    for (const char* prefix : {"required method missing ", "missing or ambiguous method "}) {
        const std::string expected = std::string("Error: ") + prefix;
        if (first.rfind(expected, 0) != 0) continue;
        detail = expected;
        for (const char* method : {"Entity.ApplyModifier", "Buff.OnTakeDamage", "BlockDamage._AssignDynamicVar",
                                  "OnDestroy", "set_state", "OnCastFinish", "OnSkillStart", "OnSkillEnd"})
            if (first.substr(expected.size()) == method) detail += method;
        if (detail == expected) detail.pop_back();
    }
    for (const char* text : {"unreadable native memory", "module unavailable", "required IL2CPP export missing",
            "IL2CPP domain is not initialized", "IL2CPP thread could not attach", "Assembly-CSharp not found",
            "invalid field metadata", "field metadata count mismatch", "field metadata table missing",
            "field metadata iterator mismatch", "field owner mismatch", "invalid method metadata",
            "method metadata count mismatch", "method metadata table missing", "method metadata iterator mismatch",
            "hook thunk allocation failed", "hook thunk protection failed", "could not initialize native hook library",
            "could not create JavaScript runtime", "could not create JavaScript context", "probe did not publish readiness",
            "could not queue native hooks", "could not enable native hooks", "could not apply native hook changes",
            "memory length exceeds the bounded runtime limit", "allocation limit exceeded", "unsafe integer",
            "native async capture plan is absent, incomplete or unbound",
            "native hook requires a complete capture contract", "native callback replay has structural gaps",
            "native capture replay failed", "native capture failed during replay",
            "native replay violated the capture boundary", "native capture record exceeds worker buffer",
            "native capture record has structural error", "cold metadata unreadable",
            "cold metadata changed during setup", "cold field type unavailable", "cold generic cache mismatch",
            "cold class hierarchy cycle", "cold class hierarchy incomplete", "cold class hierarchy budget",
            "cold class hierarchy relation budget", "cold class hierarchy address"}) {
        if (first == text || first == type + ": " + text) detail = text;
    }
    // Sampling failures are exact finite diagnostics, never exception text.
    for (const char* text : {"sampling plan requires independent clock roots and cold fallback",
            "sampling clock bracket is not independent and paired",
            "invalid sampling capture plan",
            "sampling checkpoint serial exhausted",
            "sampling owned view rejected structural capture",
            "sampling checkpoint violated owned boundary",
            "sampling publication failed",
            "sampling publication certificate mismatch",
            "invalid sampling transaction operation",
            "native mark requires a sampling transaction",
            "native preference requires mode control",
            "mode control requires a preference",
            "invalid sample request identity",
            "sample request no longer active",
            "sample request transaction binding changed",
            "sample request identity exhausted",
            "native sampling capture plan changed during setup",
            "sampling checkpoint lacks native authority",
            "invalid sampling checkpoint",
            "sampling publication lacks native authority"}) {
        if (first == text || first == type + ": " + text) detail = text;
    }
    for (unsigned code = 0; code <= 10; ++code) {
        const auto fixed = std::string("sampling structural capture error: ") + std::to_string(code);
        if (first == fixed || first == type + ": " + fixed) detail = fixed;
    }
    // The finite producer fault code contains no pointer, token or game text.
    // Preserve it instead of reducing queue exhaustion to an opaque exception.
    for (unsigned code = 0; code <= 32; ++code) {
        const auto fixed = std::string("native capture failed: code=") + std::to_string(code);
        if (first == fixed || first == type + ": " + fixed) detail = fixed;
    }
    if (first.rfind("InternalError: native hook creation failed:", 0) == 0
            || first.rfind("Error: native hook creation failed:", 0) == 0
            || first.rfind("native hook creation failed:", 0) == 0) {
        detail = "native hook creation failed";
        for (const char* code : {"MH_UNKNOWN", "MH_ERROR_ALREADY_INITIALIZED", "MH_ERROR_NOT_INITIALIZED",
                "MH_ERROR_ALREADY_CREATED", "MH_ERROR_NOT_CREATED", "MH_ERROR_ENABLED", "MH_ERROR_DISABLED",
                "MH_ERROR_NOT_EXECUTABLE", "MH_ERROR_UNSUPPORTED_FUNCTION", "MH_ERROR_MEMORY_ALLOC",
                "MH_ERROR_MEMORY_PROTECT", "MH_ERROR_MODULE_NOT_FOUND", "MH_ERROR_FUNCTION_NOT_FOUND"}) {
            const std::string suffix = std::string(": ") + code;
            if (first.size() >= suffix.size() && first.compare(first.size() - suffix.size(), suffix.size(), suffix) == 0)
                detail += suffix;
        }
    }
    // Only numeric, bounded replay context crosses this privacy boundary.
    static const std::regex replay_gap(R"(^native_replay_gap:v1,h=[0-9]{1,5},e=[01],t=[0-9]{1,20},r=[0-9]{1,5},p=[0-9]{1,5},f=(-1|[0-9]{1,5}),g=[0-9]{1,2},m=[0-9]{1,7},k=[0-9]{1,2}(\.[0-9]{1,2}){0,15},q=(0|[12]:[0-9]{1,6}(\.[12]:[0-9]{1,6}){0,2})$)");
    if(first.size()<=256 && std::regex_match(first,replay_gap))detail=first;
    for(unsigned code=0;code<=32;++code){
        const auto prefix=std::string("native capture failed: code=")+std::to_string(code)+"; ";
        const auto candidate=first.rfind(type+": ",0)==0 ? first.substr(type.size()+2) : first;
        if(candidate.rfind(prefix,0)!=0)continue;
        const auto suffix=candidate.substr(prefix.size());
        if(suffix.size()<=256&&std::regex_match(suffix,replay_gap))detail=prefix+suffix;
    }
    // Checkpoint failures have no hook identity. Keep only their finite stage
    // and bounded numeric owned-view context, with no original exception text.
    const auto sampling_candidate=first.rfind(type+": ",0)==0 ? first.substr(type.size()+2) : first;
    static const std::regex sampling_failure(R"(^native_sampling_failure:v1,s=[1-7],c=(0|[1-9]|[12][0-9]|3[0-2]),j=(0|[1-5][0-9]{2})$)");
    static const std::regex sampling_gap(R"(^native_sampling_gap:v1,t=(0|[1-9][0-9]{0,19}),r=(0|[1-9][0-9]{0,4}),p=(0|[1-9][0-9]{0,4}),f=(-1|0|[1-9][0-9]{0,4}),g=([1-9]|1[0-6]),m=(0|[1-9][0-9]{0,6}),k=(0|[1-9]|[12][0-9]|3[01])(\.(0|[1-9]|[12][0-9]|3[01])){0,15},q=(0|[12]:[0-9]{1,6}(\.[12]:[0-9]{1,6}){0,2})$)");
    const auto valid_sampling_gap=[&](const std::string& candidate){
        std::smatch match;if(!std::regex_match(candidate,match,sampling_gap))return false;
        try {
            (void)std::stoull(match[1].str());
            return std::stoull(match[2].str())<=65535 && std::stoull(match[3].str())<=65535
                && (match[4]=="-1"||std::stoull(match[4].str())<=65535) && std::stoull(match[6].str())<=1048576;
        } catch (...) {return false;}
    };
    const auto separator=sampling_candidate.find("; ");
    if(std::regex_match(sampling_candidate,sampling_failure)||valid_sampling_gap(sampling_candidate))detail=sampling_candidate;
    else if(separator!=std::string::npos && std::regex_match(sampling_candidate.substr(0,separator),sampling_failure)
            &&valid_sampling_gap(sampling_candidate.substr(separator+2)))detail=sampling_candidate;
    if (type == "TypeError" && first.find("not a function") != std::string::npos)
        detail = "TypeError: not a function";
    std::string result = std::string("native runtime ") + phase + " failed; error_type=" + type;
    if (!detail.empty()) result += "; " + detail;

    const auto limit=(detail.find("native_replay_gap:v1,")!=std::string::npos||detail.find("native_sampling_gap:v1,")!=std::string::npos)?384u:256u;
    if (result.size() > limit) result.resize(limit);
    return result;
}

struct RecoveryState {
    bool healthy;
    std::uint64_t acknowledged, queue_epoch, sequence_floor;
};

RecoveryState recovery_state() {
    const auto state = Json::parse(arkdps::capture_recovery_state());
    return {state.at("healthy").get<bool>(), state.at("acknowledged").get<std::uint64_t>(),
        state.at("queue_epoch").get<std::uint64_t>(), state.at("sequence_floor").get<std::uint64_t>()};
}

bool producer_failed() noexcept {
    // A failed health query is not proof that the capture owner is unusable.
    try { return !recovery_state().healthy; }
    catch (...) { return false; }
}

struct Source {
    bool initialized = false;
    bool resume_enabled = false;
    bool frida = false;
    bool mutex_owned = false;
    HANDLE mutex = nullptr;
    std::uint64_t queue_epoch = 0;
    std::uint64_t sequence_floor = 0;
    std::uint64_t wire_delivered = 0;
    bool stop_attempted = false;
    std::optional<Json> stop_receipt;
    ULONGLONG stop_receipt_until = 0;

    void release_marker() noexcept {
        if (mutex_owned) ReleaseMutex(mutex);
        if (mutex) CloseHandle(mutex);
        mutex_owned=false;
        mutex=nullptr;
    }
    void retire_listener() {
        if (!frida || !mutex_owned) return;
        arkdps::retire_frida();
        release_marker();
    }

    void synchronize(const RecoveryState& state) {
        if (queue_epoch != state.queue_epoch) {
            // A reset floor bounds future reads, but cannot certify an ACK for discarded records.
            wire_delivered = (std::max)(state.acknowledged, state.sequence_floor);
        }
        queue_epoch = state.queue_epoch;
        sequence_floor = state.sequence_floor;
    }

    bool can_ack(std::uint64_t sequence) const {
        return sequence <= wire_delivered && (queue_epoch == 1 || sequence > sequence_floor);
    }

    DWORD transport_wait() const noexcept {
        if (!initialized) return startup_timeout;
        if (!stop_receipt) return io_timeout;
        const auto now = GetTickCount64();
        return now < stop_receipt_until ? static_cast<DWORD>(stop_receipt_until - now) : 0;
    }
};

void initialize_source(Source& source, const Config& config, Security& security, const Json& request) {
    std::uint32_t event_queue_memory_mib = 1024;
    if (request.contains("event_queue_memory_mib")) {
        const auto& value = request.at("event_queue_memory_mib");
        if (!value.is_number_unsigned() || value.get<std::uint64_t>() < 512
                || value.get<std::uint64_t>() > 2048)
            throw SafeError("event queue memory must be an integer from 512 to 2048 MiB");
        event_queue_memory_mib = value.get<std::uint32_t>();
    }
    const auto name = L"Local\\ArkDPS.NativeEvents." + std::to_wstring(GetCurrentProcessId())
        + L"." + std::to_wstring(creation_time());
    source.mutex = CreateMutexW(&security.attributes, TRUE, name.c_str());
    if (!source.mutex || GetLastError() == ERROR_ALREADY_EXISTS)
        throw SafeError("native runtime already active or unavailable");
    source.mutex_owned = true;
    // Pin after authorization. Even after stop, callbacks may be returning through this DLL.
    HMODULE pinned = nullptr;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN,
            reinterpret_cast<LPCWSTR>(&initialize_source), &pinned))
        throw SafeError("cannot preserve runtime callback lifetime");
    source.frida = config.frida;
    source.initialized = true; // Also clean up a partially failed initialize.
    arkdps::initialize(config.source, event_queue_memory_mib, config.frida);
    source.synchronize(recovery_state());
}

bool valid_resume(const Json& request, const RecoveryState& state, const Source& source) {
    for (const char* key : {"ack_lower", "ack_upper", "queue_epoch"})
        if (!request.contains(key) || !request.at(key).is_number_unsigned()) return false;
    if (request.size() != 6) return false;
    const auto lower = request.at("ack_lower").get<std::uint64_t>();
    const auto upper = request.at("ack_upper").get<std::uint64_t>();
    const auto epoch = request.at("queue_epoch").get<std::uint64_t>();
    if (!epoch || epoch > state.queue_epoch || lower > state.acknowledged || state.acknowledged > upper)
        return false;
    if (epoch != state.queue_epoch) {
        // A lost queue-reset reply can be read again on the immediately previous cursor.
        // Resuming the transport alone cannot adopt or acknowledge the new cursor.
        return state.queue_epoch - epoch == 1 && upper <= state.sequence_floor;
    }
    return (std::max)(upper, state.sequence_floor) <= (std::max)(source.wire_delivered, state.sequence_floor);
}

std::optional<std::uint64_t> delivered_after_reply(const Json& request, const Json& result,
                                                 std::uint64_t delivered) {
    if (result.value("retry", false) || !result.value("error", Json()).is_null()
            || !result.contains("events") || !result.at("events").is_array()
            || !request.contains("after") || !request.at("after").is_number_unsigned()
            || !request.contains("through") || !request.at("through").is_number_unsigned())
        return std::nullopt;
    const auto after = request.at("after").get<std::uint64_t>();
    const auto through = request.at("through").get<std::uint64_t>();
    if (after > through || through - after != result.at("events").size()
            || (after > delivered && !(request.value("baseline", false) && through == after)))
        return std::nullopt;
    auto sequence = after;
    for (const auto& event : result.at("events"))
        if (!event.is_object() || !event.contains("sequence") || !event.at("sequence").is_number_unsigned()
                || event.at("sequence").get<std::uint64_t>() != ++sequence)
            return std::nullopt;
    return through;
}

bool skips_wire_prefix(const Json& request, std::uint64_t delivered) {
    if (!request.contains("after") || !request.at("after").is_number_unsigned()
            || request.at("after").get<std::uint64_t>() <= delivered)
        return false;
    return !(request.value("baseline", false) && request.contains("through")
             && request.at("through").is_number_unsigned() && request.at("after") == request.at("through"));
}

Json diagnostic_reply(const Json& id, const std::string& diagnostic) {
    Json reply{{"id", id}, {"error", diagnostic}};
    for (const auto& item : {std::pair{"queue_failure", arkdps::queue_failure_diagnostic},
                             std::pair{"publication_failure", arkdps::publication_failure_diagnostic},
                             std::pair{"runtime_failure", arkdps::runtime_failure_diagnostic}}) {
        try {
            auto failure = Json::parse(item.second());
            if (failure.is_object()) reply[item.first] = std::move(failure);
        } catch (...) {} // Diagnostics cannot change the original failure.
    }
    return reply;
}

enum class ConnectionEnd { reconnect, stop };

ConnectionEnd serve(HANDLE pipe, Source& source, const Config& config, Security& security) {
    std::string pending, line;
    std::uint64_t expected = 1;
    bool authenticated = false;
    bool selection_open = false;
    std::uint64_t receipt_generation = 0;
    const auto disconnected = [&] {
        return source.initialized && !source.resume_enabled ? ConnectionEnd::stop : ConnectionEnd::reconnect;
    };
    for (;;) {
        const auto timeout = source.stop_receipt ? source.transport_wait() : io_timeout;
        if (!timeout) return ConnectionEnd::stop;
        const auto read = read_line(pipe, pending, line, timeout);
        if (read == ReadResult::disconnected) return disconnected();
        if (read == ReadResult::idle) {
            if (source.stop_receipt) return ConnectionEnd::stop;
            if (!authenticated) return ConnectionEnd::reconnect;
            if (!source.resume_enabled || producer_failed()) return ConnectionEnd::stop;
            continue; // A paused or otherwise idle owner keeps its pipe and source.
        }

        Json id = nullptr;
        const char* phase = authenticated ? "request" : "authentication";
        Json result;
        // Zero never advances the wire prefix. Only a validated, fully
        // written read may contribute a positive sequence.
        std::uint64_t delivered=0;
        std::string operation;
        Json request;
        try {
            const auto parse_started = arkdps::timing_begin();
            request = parse(line);
            arkdps::timing_transport(0, parse_started, line.size());
            if (!request.is_object() || !request.contains("id") || !request.at("id").is_number_unsigned()
                    || request.at("id").get<std::uint64_t>() != expected || expected > 9007199254740991ULL
                    || !request.contains("operation") || !request.at("operation").is_string())
                throw SafeError("invalid request sequence or operation");
            id = request.at("id");
            operation = request.at("operation").get<std::string>();
            const bool valid_token = request.contains("token") && request.at("token").is_string()
                && equal_token(request.at("token").get<std::string>(), config.token);
            const bool stop_only = operation == "stop" && (authenticated ? request.size() == 2
                : source.initialized && expected == 1 && request.size() == 3 && valid_token);
            if (source.stop_receipt) {
                // After a successful stop the endpoint serves its existing quiet receipt only.
                // It cannot authenticate an event cursor or start another producer.
                if (stop_only) result = *source.stop_receipt;
                else result = {{"native_request_error", {{"code", operation == "resume"
                    ? "resume_rejected" : "request_rejected"}}}};
            } else if (!authenticated && !stop_only) {
                if (!valid_token) throw SafeError("runtime authentication failed");
                if (!source.initialized) {
                    if (operation != "initialize" || request.size() != 3 + request.count("event_queue_memory_mib"))
                        throw SafeError("runtime authentication failed");
                    authenticated = true;
                    phase = "initialize";
                    initialize_source(source, config, security, request);
                    phase = "readiness";
                    result = hello(source.queue_epoch);
                    selection_open = true;
                } else {
                    if (operation != "resume") throw SafeError("runtime already authenticated");
                    if (!source.resume_enabled) throw SafeError("transport recovery was not selected");
                    phase = "resume";
                    const auto state = recovery_state();
                    if (!state.healthy) throw std::runtime_error("native producer is not recoverable");
                    source.synchronize(state);
                    if (!valid_resume(request, state, source)) {
                        result = {{"native_request_error", {{"code", "resume_rejected"}}}};
                    } else {
                        authenticated = true;
                        const auto epoch = request.at("queue_epoch").get<std::uint64_t>();
                        if (epoch != state.queue_epoch) receipt_generation = epoch;
                        result = {{"transport_resume_version", 1}, {"transport_resume_select_version", 1},
                            {"queue_epoch", state.queue_epoch},
                            {"acknowledged", state.acknowledged}, {"delivered", source.wire_delivered},
                            {"sequence_floor", state.sequence_floor}};
                    }
                }
            } else if (receipt_generation && (operation != "queue_reset" || request.size() != 3
                    || !request.contains("generation") || !request.at("generation").is_number_unsigned()
                    || request.at("generation").get<std::uint64_t>() != receipt_generation)) {
                throw SafeError("previous queue epoch authorizes only its reset receipt");
            } else if (!stop_only && (operation == "initialize" || operation == "resume" || request.contains("token"))) {
                throw SafeError("runtime already authenticated");
            } else if (operation == "select_transport_resume") {
                if (!selection_open || request.size() != 4
                        || !request.contains("transport_resume_version")
                        || !request.at("transport_resume_version").is_number_unsigned()
                        || request.at("transport_resume_version") != 1
                        || !request.contains("queue_epoch") || !request.at("queue_epoch").is_number_unsigned()
                        || request.at("queue_epoch") != source.queue_epoch)
                    throw SafeError("invalid transport recovery selection");
                // The authenticated selection is the client's recovery intent.
                // A lost reply must remain discoverable by authenticated resume.
                source.resume_enabled = true;
                selection_open = false;
                result = {{"transport_resume_version", 1}, {"queue_epoch", source.queue_epoch}};
            } else if (operation == "hello") {
                phase = "readiness";
                result = hello(source.queue_epoch);
            } else {
                selection_open = false;
                if (operation == "queue_reset" && !source.resume_enabled)
                    throw SafeError("transport recovery was not selected");
                for (const char* known : {"mark", "read", "terminal_read", "ack", "stop", "capture_control",
                                         "capture_status", "configure_mode"})
                    if (operation == known) phase = known;
                request.erase("id");
                if (operation == "stop" && !stop_only) throw SafeError("invalid stop request");
                if (stop_only) {
                    authenticated = true;
                    request.erase("token");
                    source.stop_attempted = true;
                }
                if (operation == "ack" && (!request.contains("sequence") || !request.at("sequence").is_number_unsigned()
                        || !source.can_ack(request.at("sequence").get<std::uint64_t>()))) {
                    result = {{"native_request_error", {{"code", "request_rejected"},
                        {"diagnostic", "native ACK is outside the current delivered pipe prefix"}}}};
                } else if ((operation == "read" || operation == "terminal_read")
                        && skips_wire_prefix(request, source.wire_delivered)) {
                    result = {{"native_request_error", {{"code", "request_rejected"},
                        {"diagnostic", "native read skips the delivered pipe prefix"}}}};
                } else {
                    const auto response = arkdps::request(request.dump());
                    // Avoid parsing or serializing an already oversized engine reply a second time.
                    const auto reply_bytes = response.size() + sizeof("{\"id\":,\"result\":}") - 1
                        + std::to_string(expected).size();
                    if (reply_bytes > wire_limit) {
                        result = {{"native_request_error", response_limit_error(reply_bytes, operation, request)}};
                    } else {
                        const auto decode_started = arkdps::timing_begin();
                        result = parse(response);
                        arkdps::timing_transport(0, decode_started, response.size());
                        if (result.contains("native_queue_reset")) {
                            source.synchronize(recovery_state());
                            receipt_generation = 0;
                        }
                        if (operation == "read" || operation == "terminal_read")
                            delivered = delivered_after_reply(request, result, source.wire_delivered).value_or(0);
                    }
                }
                result["queue_epoch"] = source.queue_epoch;
                if (stop_only && result.value("error", Json()).is_null()
                        && result.value("native_quiet", false) && result.value("active", 1) == 0) {
                    // A quiet receipt needs no producer. Retain the authenticated
                    // old pipe for lost stop replies, not the process-wide lease.
                    source.retire_listener();
                    source.stop_receipt = result;
                    source.stop_receipt_until = GetTickCount64() + stop_receipt_window;
                }
            }
        } catch (const SafeError& error) {
            if (!source.initialized || !authenticated || !source.resume_enabled) {
                write_line(pipe, Json{{"id", id}, {"error", error.what()}});
                return !authenticated || source.resume_enabled ? ConnectionEnd::reconnect : ConnectionEnd::stop;
            }
            if (id.is_null()) return ConnectionEnd::reconnect;
            result = {{"native_request_error", {{"code", "request_rejected"}, {"diagnostic", error.what()}}}};
        } catch (const std::exception& error) {
            auto diagnostic = std::string("native runtime request failed");
            if (authenticated || phase == std::string_view("resume")) {
                try { diagnostic = safe_diagnostic(error.what(), phase); } catch (...) {}
            }
            const bool initial_failure = !source.initialized;
            if (initial_failure || (authenticated && (!source.resume_enabled || operation == "stop"))
                    || producer_failed()) {
                write_line(pipe, authenticated || phase == std::string_view("resume")
                    ? diagnostic_reply(id, diagnostic) : Json{{"id", id}, {"error", diagnostic}});
                return ConnectionEnd::stop;
            }
            if (id.is_null() || !authenticated) return ConnectionEnd::reconnect;
            result = {{"native_request_error", {{"code", "request_rejected"}, {"diagnostic", diagnostic}}}};
        } catch (...) {
            // The pipe may be replaced, but an unknown request outcome never grants delivery or ACK.
            return source.initialized && source.resume_enabled
                && !source.stop_attempted && !producer_failed()
                ? ConnectionEnd::reconnect : ConnectionEnd::stop;
        }

        bool written = false;
        try {
            if (!source.resume_enabled && result.contains("native_request_error")) {
                write_line(pipe, Json{{"id", id}, {"error", legacy_rejection(result.at("native_request_error"))}});
                return ConnectionEnd::stop;
            }
            const auto encode_started = arkdps::timing_begin();
            auto wire_response = Json{{"id", id}, {"result", std::move(result)}}.dump();
            arkdps::timing_transport(1, encode_started, wire_response.size());
            if (wire_response.size() > wire_limit) {
                auto error = response_limit_error(wire_response.size(), operation, request);
                if (!source.resume_enabled) {
                    write_line(pipe, Json{{"id", id}, {"error", legacy_rejection(error)}});
                    return ConnectionEnd::stop;
                }
                wire_response = Json{{"id", id}, {"result", {{"native_request_error", std::move(error)}}}}.dump();
                delivered=0;
            }
            const auto write_started = arkdps::timing_begin();
            const auto wire_bytes = wire_response.size();
            written = write_payload(pipe, std::move(wire_response));
            arkdps::timing_transport(2, write_started, wire_bytes);
        } catch (...) {} // This connection cannot certify delivery; keep the capture owner available.
        if (source.stop_attempted && !source.stop_receipt) return ConnectionEnd::stop;
        if (!written) return disconnected();
        source.wire_delivered = (std::max)(source.wire_delivered, delivered);
        ++expected;
    }
}

DWORD WINAPI worker(void* argument) {
    Source source;
    try {
        const auto config = configuration(static_cast<HMODULE>(argument));
        Security security;
        const auto endpoint = wide(config.pipe);
        const auto open_listener = [&] {
            return CreateNamedPipeW(endpoint.c_str(), PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED
                | FILE_FLAG_FIRST_PIPE_INSTANCE,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                1, 65536, 65536, io_timeout, &security.attributes);
        };
        Handle pipe(open_listener());
        if (pipe.value == INVALID_HANDLE_VALUE) return 0;
        unsigned listener_failures = 0;
        for (;;) {
            const auto timeout = source.transport_wait();
            if (!timeout) break;
            // If a disconnected controller also loses its Frida session,
            // retire it promptly. A healthy producer still preserves its queue.
            const auto wait = source.frida && !source.stop_receipt ? (std::min)(timeout, DWORD{250}) : timeout;
            const auto connected = connect(pipe.value, wait);
            if (connected == IoResult::completed) {
                listener_failures = 0;
                try {
                    if (serve(pipe.value, source, config, security) == ConnectionEnd::stop) break;
                } catch (...) {
                    // Framing/allocation failures outside a request retire only
                    // this connection once recovery ownership was selected.
                    if(!source.initialized||!source.resume_enabled||source.stop_attempted||producer_failed())break;
                }
                DisconnectNamedPipe(pipe.value);
                if (source.frida && !source.stop_receipt && producer_failed()) break;
            } else {
                if (!source.initialized || (!source.stop_receipt && producer_failed())) break;
                if (connected == IoResult::timed_out) continue;
                // Replace a broken listener as well as a disconnected client. Back off after repeated failures.
                pipe.reset();
                listener_failures = (std::min)(listener_failures + 1, 10u);
                Sleep(100 * listener_failures);
                pipe.reset(open_listener());
            }
        }
        // Terminal exit closes the server handle, leaving any final response available to its client.
    } catch (...) {
        // Pre-authentication failures have no trusted recipient and produce no diagnostic file.
    }
    if (source.initialized && source.frida) {
        // Hard loss invalidates all outstanding data. Seal the adapter even
        // if the VM can no longer prove a quiet stop. Never synthesize a reply.
        try { source.retire_listener(); } catch (...) { return 0; }
    } else if (source.initialized && !source.stop_receipt) {
        if (source.stop_attempted) return 0;
        try { arkdps::request("{\"operation\":\"stop\"}"); }
        catch (...) { return 0; } // A failed stop retains the single-owner marker.
    }
    source.release_marker();
    return 0;
}
} // namespace

BOOL WINAPI DllMain(HINSTANCE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(module);
        HANDLE thread = CreateThread(nullptr, 0, worker, module, 0, nullptr);
        if (!thread) return FALSE;
        CloseHandle(thread);
    }
    return TRUE;
}
