using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace ArkDPS.Desktop;

// Local provenance only. The ticket contains just the validated DiagnosticEvent values.
internal sealed record MuMuIncident(DateTimeOffset Stamp, DiagnosticEvent[] Entries, bool SameRun)
{
    private static readonly string[] Fields = ["mumu_exit", "mumu_stage", "mumu_observer", "mumu_android",
        "mumu_evidence", "mumu_exit_code", "mumu_signal", "mumu_module", "mumu_thread", "mumu_attach",
        "mumu_agent", "mumu_attach_step", "mumu_since_ready", "mumu_recency"];

    internal static bool IsField(DiagnosticEvent entry) => entry.Event.StartsWith("mumu_", StringComparison.Ordinal);

    internal static bool ValidGroup(DiagnosticEvent[] trace, string platform)
    {
        var group = trace.Where(IsField).ToArray();
        if (group.Length == 0) return true;
        if (platform != "mumu" || group.Any(x => x.Ago != group[0].Ago)) return false;
        var facts = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var entry in group)
            if (!Fields.Contains(entry.Event) || !FeedbackDiagnostics.Allows("events", entry.Event, entry.Detail) ||
                !facts.TryAdd(entry.Event, entry.Detail)) return false;
        if (Fields.Take(5).Any(name => !facts.ContainsKey(name))) return false;
        string exit = facts["mumu_exit"], evidence = facts["mumu_evidence"];
        if (facts.ContainsKey("mumu_recency") &&
            (group.Length != trace.Length || group[0].Ago != FeedbackDiagnostics.Seconds)) return false;
        if (facts.ContainsKey("mumu_attach_step") && !facts.ContainsKey("mumu_attach")) return false;
        if (facts.ContainsKey("mumu_exit_code") && exit != "self_exit") return false;
        if (facts.ContainsKey("mumu_signal") && exit is not ("native_crash" or "signaled")) return false;
        if ((facts.ContainsKey("mumu_module") || facts.ContainsKey("mumu_thread")) &&
            (exit != "native_crash" || evidence is not ("both" or "crash_log"))) return false;
        if (facts.ContainsKey("mumu_since_ready") &&
            facts["mumu_observer"] is not ("ready" or "failed" or "detached")) return false;
        if (facts.TryGetValue("mumu_agent", out var agent) &&
            (agent is "waiting" or "conflict") != (facts["mumu_observer"] == "waiting")) return false;
        return evidence switch
        {
            "exit_info" => exit is not ("still_running" or "unverified"),
            "crash_log" or "both" => exit is "native_crash" or "java_crash",
            "process_check" => exit is "unknown" or "still_running",
            "unavailable" => exit is "unverified" or "unknown",
            "conflict" => exit == "unknown",
            _ => false
        };
    }

    internal static MuMuIncident? FromDetails(JsonElement details, DateTimeOffset stamp,
        DateTimeOffset at, bool sameRun = true)
    {
        var elapsed = at - stamp;
        if (elapsed < TimeSpan.Zero || elapsed >= TimeSpan.FromDays(1) ||
            details.ValueKind != JsonValueKind.Object) return null;
        int ago = Math.Min(FeedbackDiagnostics.Seconds, (int)elapsed.TotalSeconds / 5 * 5);
        var values = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var prop in details.EnumerateObject())
            if (prop.Name == "mumu_recency" || !Fields.Contains(prop.Name) ||
                prop.Value.ValueKind != JsonValueKind.String || !values.TryAdd(prop.Name, prop.Value.GetString()!))
                return null;
        if (elapsed.TotalSeconds > FeedbackDiagnostics.Seconds)
            values.Add("mumu_recency", elapsed.TotalHours < 1 ? "under_1h" : "1_to_24h");
        var entries = Fields.Where(values.ContainsKey).Select(name => new DiagnosticEvent(ago, name, values[name])).ToArray();
        return entries.Length != 0 && ValidGroup(entries, "mumu") ? new(stamp, entries, sameRun) : null;
    }

    // Only this bounded, enum-only summary is eligible across launches or in debug mode.
    internal static MuMuIncident? ReadLast(string root, string run, DateTimeOffset at)
    {
        try
        {
            var directory = new DirectoryInfo(Path.Combine(root, "captures"));
            var file = new FileInfo(Path.Combine(directory.FullName, "mumu-last-incident.json"));
            if (!directory.Exists || directory.Attributes.HasFlag(FileAttributes.ReparsePoint) ||
                !file.Exists || file.Attributes.HasFlag(FileAttributes.ReparsePoint)) return null;
            using var stream = file.Open(FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            long length = stream.Length;
            if (length is <= 0 or > 8192) return null;
            byte[] bytes = new byte[length];
            stream.ReadExactly(bytes);
            using var doc = JsonDocument.Parse(bytes);
            var row = doc.RootElement;
            if (row.ValueKind != JsonValueKind.Object || row.EnumerateObject().Count() != 4 ||
                row.Number("schema") != 1 || row.Get("desktop_run_id").ValueKind != JsonValueKind.String ||
                row.Text("desktop_run_id").Length != 32 || !row.Text("desktop_run_id").All(char.IsAsciiHexDigitLower) ||
                row.Get("utc").ValueKind != JsonValueKind.String || !row.Get("utc").TryGetDateTimeOffset(out var stamp))
                return null;
            return FromDetails(row.Get("details"), stamp, at, row.Text("desktop_run_id") == run);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or
            JsonException or InvalidOperationException or ArgumentException or System.Security.SecurityException)
        {
            return null;
        }
    }

    internal static string Describe(string field, string value)
    {
        string label = field switch
        {
            "mumu_exit" => "游戏进程", "mumu_stage" => "采集阶段", "mumu_observer" => "事件观察器",
            "mumu_android" => "Android", "mumu_evidence" => "判断依据", "mumu_module" => "崩溃记录中的模块",
            "mumu_thread" => "崩溃线程类别", "mumu_attach" => "本轮采集器对同一游戏进程启动观察器",
            "mumu_agent" => "游戏内事件代理", "mumu_attach_step" => "观察器最后到达的步骤",
            "mumu_exit_code" => "退出码",
            "mumu_signal" => "系统信号", "mumu_since_ready" => "观察器就绪至失联", "mumu_recency" => "记录时间",
            _ => "未知"
        };
        string detail = value switch
        {
            "native_crash" => "原生崩溃", "java_crash" => "Java 崩溃", "anr" => "应用无响应",
            "low_memory" => "内存不足", "user_requested" => "用户请求停止", "self_exit" => "应用自行退出",
            "signaled" => "收到信号退出", "still_running" => "仍在运行", "unverified" => "无法确认",
            "system" => field == "mumu_module" ? "系统库" : "系统终止",
            "connecting" => "连接中", "waiting" => "等待中", "attaching" => "接入中", "idle" => "空闲",
            "playing" => "战斗中", "finalizing" => "结算中", "disabled" => "已关闭",
            "session" => "建立会话", "prepare_script" => "准备脚本", "create_script" => "创建脚本",
            "load_script" => "加载脚本", "wait_ready" => "等待就绪",
            "ready" => field == "mumu_attach_step" ? "已就绪" : "就绪",
            "zero" => "0", "nonzero" => "非零",
            "failed" => "失败", "detached" => "已断开", "12" => "12", "15" => "15",
            "exit_info" => "系统退出记录", "crash_log" => "崩溃记录", "both" => "退出和崩溃记录",
            "process_check" => "进程检查", "unavailable" => "记录不可用",
            "conflict" => field == "mumu_agent" ? "归属冲突" : "证据不一致",
            "first" => "首次加载", "reuse" => "复用原服务",
            "unity" => "Unity", "il2cpp" => "IL2CPP", "translator" => "指令转译", "runtime" => "运行时",
            "observer" => "事件观察器", "segv" => "SIGSEGV", "abrt" => "SIGABRT", "bus" => "SIGBUS",
            "first_in_worker" => "首次", "repeat_in_worker" => "再次",
            "ill" => "SIGILL", "fpe" => "SIGFPE", "trap" => "SIGTRAP", "kill" => "SIGKILL",
            "under_5s" => "不足 5 秒", "5_to_30s" => "5 至 30 秒", "over_30s" => "超过 30 秒",
            "under_1h" => "2 分钟至 1 小时前", "1_to_24h" => "1 至 24 小时前",
            "other" => "其他", _ => "未知"
        };
        string note = field == "mumu_attach_step" ? "（无法据此判断退出原因）" : "";
        return label + " · " + detail + note;
    }
}
