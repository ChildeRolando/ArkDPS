using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;

namespace ArkDPS.Desktop;

// The only representation of a journal line permitted in a one-off feedback ticket.
internal sealed record DiagnosticEvent(int Ago, string Event, string Detail)
{
    internal string Describe(bool showAge = true)
    {
        string when = !showAge ? "" : Ago == 0 ? "刚刚　" : $"约 {Ago} 秒前　";
        if (MuMuIncident.IsField(this)) return when + MuMuIncident.Describe(Event, Detail);
        string label = Event switch
        {
            "attempt" => "尝试连接", "connected" => "连接成功", "connection_failed" => "连接失败",
            "observer_error" => "采集异常", "observer_ready" => "采集就绪", "fallback" => "切换到快照",
            "recovery" => "连接恢复流程", "sample" => "收到统计", "paused" => "手动暂停",
            "capture_error" => "读取失败", "capture_retry" => "重试读取", "gap" => "事件缺口",
            "stale" => "统计停更", "recovered" => "统计恢复", "history" => "战绩保存",
            "fps" => "帧率区间最低档", _ => "未知"
        };
        string reason = Detail switch
        {
            "ok" or "events" or "user" or "snapshot" or "seen" => "",
            "written" => "成功", "skipped" => "跳过", "error" => "失败", "notice_failed" => "通知失败",
            "low" => "低于 30", "mid" => "30 至低于 55", "high" => "至少 55", "unknown" => "未知",
            "under_5s" => "不足 5 秒", "5_to_10s" => "5 至 10 秒", "over_10s" => "超过 10 秒",
            "unsupported" => "版本不支持", "timeout" => "超时", "permission" => "权限不足",
            "other" => "其他", "native_pc" => "PC", "mumu" => "MuMu",
            "callback_busy" => "回调繁忙", "read_failed" => "读取失败", "sample_gap" => "采样中断",
            "event_barrier_busy" => "等待事件", "native_clock_busy" => "时钟繁忙",
            "publication_delay" => "采样发布延迟", "observer_retry" => "事件观察器重试",
            "mapping_unavailable" => "统计归属待确认", "autochess_scope_unverified" => "卫戍统计范围待确认",
            "lifecycle_transition" => "战斗状态切换", "sample_unavailable" => "采样暂不可用",
            "capture_retry" => "采集重试",
            "attempting" => "尝试中", "recovered" => "已恢复", "retry" => "重试", "rejected" => "未恢复",
            _ => "未知"
        };
        return when + label + (reason == "" ? "" : " · " + reason);
    }
}

internal sealed record FeedbackPreview(DiagnosticEvent[] Current, DiagnosticEvent[] Last, bool FromOtherRun = false);

internal static class FeedbackDiagnostics
{
    private static readonly JsonElement Rules = ExperienceContract.Diagnostics;
    private static readonly int Limit = Rules.GetProperty("max_events").GetInt32();
    internal static readonly int Seconds = Rules.GetProperty("seconds").GetInt32();
    internal static readonly int NoteLimit = Rules.GetProperty("note_limit").GetInt32();
    private static readonly Regex Alphabet = new(@"\A" + Rules.Text("note_alphabet") + @"\z",
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);
    private static readonly Regex Rejected = new(Rules.Text("note_reject"),
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);
    private static readonly Regex Segment = new(
        @"\Awpf-[0-9]{8}-[0-9]{6}-[0-9]{6}-[a-f0-9]{32}-part-[0-9]{6}\.jsonl\z");
    internal static bool ValidNote(string note) => note != null && (note.Length == 0 ||
        note.Length <= NoteLimit && note == note.Trim() && Alphabet.IsMatch(note) && !Rejected.IsMatch(note));

    internal static bool Allows(string group, string name, string value) =>
        name != null && value != null && Rules.GetProperty(group).TryGetProperty(name, out var options) &&
        options.EnumerateArray().Any(x => x.ValueEquals(value));

    private static bool Allowed(string issue, DiagnosticEvent item) =>
        item != null && item.Ago >= 0 && item.Ago <= Seconds && item.Ago % 5 == 0 &&
        Allows("related", issue, item.Event) && Allows("events", item.Event, item.Detail);

    internal static bool ValidTrace(string issue, DiagnosticEvent[] trace, string platform = "unknown")
    {
        if (trace == null || trace.Length > Limit) return false;
        int previous = Seconds;
        foreach (var item in trace)
        {
            if (!Allowed(issue, item) || item.Ago > previous) return false;
            previous = item.Ago;
        }
        return MuMuIncident.ValidGroup(trace, platform);
    }

    internal static DiagnosticEvent[] Relevant(IEnumerable<DiagnosticEvent> source, string issue,
        string platform = "unknown")
    {
        var entries = source.Where(x => Allowed(issue, x)).ToArray();
        if (!MuMuIncident.ValidGroup(entries, platform))
            entries = entries.Where(x => !MuMuIncident.IsField(x)).ToArray();
        if (entries.Length <= Limit) return entries;
        // A retry storm must not push the last distinct evidence out of the preview.
        // Select by index so repeated events in the same five-second bin still count.
        var newest = Enumerable.Range(0, entries.Length).Reverse();
        var representatives = newest.DistinctBy(i => (entries[i].Event, entries[i].Detail));
        // Reserve the complete incident as one unit, even when reconnects fill every other slot.
        var incident = newest.Where(i => MuMuIncident.IsField(entries[i]));
        return incident.Concat(representatives).Concat(newest).Distinct().Take(Limit).Order().Select(i => entries[i]).ToArray();
    }

    private static string Failure(JsonElement row) => row.Text("error_type") switch
    {
        "UnsupportedVersion" => "unsupported",
        "TimeoutError" or "TimeoutExpired" => "timeout",
        "PermissionError" => "permission",
        _ => row.Text("code") switch
        {
            "native_permission_denied" => "permission",
            "native_unsupported_build" or "android_build_unsupported" or "android_loaded_build_mismatch" => "unsupported",
            "loader_preparation_timeout" or "loader_verification_timeout" or "module_read_timeout" or "io_timeout" => "timeout",
            _ => "other"
        }
    };

    private static DiagnosticEvent? Project(string kind, JsonElement row, int age, bool outcomes)
    {
        string Detail(string name, string key) =>
            Allows("events", name, row.Text(key)) ? row.Text(key) : name == "attempt" ? "unknown" : "other";
        return kind switch
        {
            "connection_attempt" => new(age, "attempt", Detail("attempt", "platform")),
            "connected" when !outcomes => new(age, "connected", "ok"),
            "capture_connected" => new(age, "connected", "ok"),
            "connection_failed" or "observer_error" or "capture_error" or "capture_retry" => new(age, kind, Failure(row)),
            "observer_ready" => new(age, "observer_ready", "ok"),
            "observer_snapshot_fallback" => new(age, "fallback", "snapshot"),
            "native_hook_transport_recovery" when Allows("events", "recovery", row.Text("outcome")) =>
                new(age, "recovery", row.Text("outcome")),
            "lifecycle_state" when !outcomes && row.Text("state") == "sample" => new(age, "sample", "seen"),
            "first_sample" => new(age, "sample", "seen"),
            "event_capture_segment" when row.Text("reason") == "event_capture_paused" => new(age, "paused", "user"),
            "event_gap" => new(age, "gap", "events"),
            "capture_health" when row.Text("phase") == "stale" ||
                row.Text("phase") == "still_stale" && row.Text("code").Length > 0 =>
                new(age, "stale", Detail("stale", "code")),
            "capture_health" when row.Text("phase") == "recovered" =>
                new(age, "recovered", row.Number("gap_ms", -1) switch
                    { < 0 => "unknown", < 5000 => "under_5s", <= 10000 => "5_to_10s", _ => "over_10s" }),
            "history_saved" => new(age, "history", row.Bool("written") ? "written" : "skipped"),
            "history_notice_error" => new(age, "history", "notice_failed"),
            "history_error" => new(age, "history", "error"),
            _ => null
        };
    }

    // One read on the user's request, off the UI thread. Never subscribe to events,
    // wait for the worker, alter logging, open a game handle or read a saved battle.
    internal static DiagnosticEvent[] Read(string root, string run, DateTimeOffset at, CancellationToken stop) =>
        ReadPreview(root, run, at, stop, "unknown", false).Current;

    internal static FeedbackPreview ReadPreview(string root, string run, DateTimeOffset at, CancellationToken stop,
        string platform, bool debug)
    {
        if (string.IsNullOrEmpty(run)) return new([], []);
        stop.ThrowIfCancellationRequested();
        var saved = platform == "mumu" ? MuMuIncident.ReadLast(root, run, at) : null;
        if (debug) return new([], saved?.Entries ?? [], saved?.SameRun == false);
        var incident = saved?.SameRun == true && saved.Stamp >= at.AddSeconds(-Seconds) ? saved : null;
        var items = new List<(DateTimeOffset Stamp, DiagnosticEvent Entry)>();
        var windows = new Dictionary<int, int>();
        byte[] buffer = new byte[192 * 1024];
        void ReadFolder(string folder, bool fps)
        {
            var directory = new DirectoryInfo(folder);
            if (!directory.Exists || directory.Attributes.HasFlag(FileAttributes.ReparsePoint)) return;
            int budget = buffer.Length;
            foreach (var file in directory.EnumerateFiles("wpf-*.jsonl").Take(512)
                .Where(f => Segment.IsMatch(f.Name) && !f.Attributes.HasFlag(FileAttributes.ReparsePoint))
                .OrderByDescending(f => f.Name, StringComparer.Ordinal).Take(6))
            {
                stop.ThrowIfCancellationRequested();
                using var stream = file.Open(FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
                long length = stream.Length;
                int headSize = (int)Math.Min(length, 16 * 1024);
                stream.ReadExactly(buffer.AsSpan(0, headSize));
                int headEnd = Array.IndexOf(buffer, (byte)'\n', 0, headSize);
                if (headEnd < 0) continue;
                using var header = JsonDocument.Parse(buffer.AsSpan(0, headEnd).ToArray());
                var data = header.RootElement.Get("data");
                if (header.RootElement.Text("kind") != "log_header" || data.Number("schema") != 1 ||
                    data.Text("desktop_run_id") != run || data.Text("source") != (fps ? "game_fps" : "desktop_capture") ||
                    (!fps && data.Get("debug_mode").ValueKind != JsonValueKind.False)) continue;
                int size = (int)Math.Min(budget, length - headEnd - 1);
                stream.Position = length - size;
                bool truncated = stream.Position > headEnd + 1;
                stream.ReadExactly(buffer.AsSpan(0, size));
                budget -= size;
                int offset = truncated ? Array.IndexOf(buffer, (byte)'\n', 0, size) + 1 : 0;
                if (truncated && offset == 0) break;
                int staleIndex = -1;
                long staleGeneration = -1;
                bool outcomes = data.Bool("connection_outcomes");
                while (offset < size)
                {
                    stop.ThrowIfCancellationRequested();
                    int end = Array.IndexOf(buffer, (byte)'\n', offset, size - offset);
                    if (end < 0) break; // Never parse a partially written line.
                    int start = offset;
                    offset = end + 1;
                    if (end - start is < 2 or > 8192) continue;
                    using var line = JsonDocument.Parse(buffer.AsMemory(start, end - start));
                    string kind = line.RootElement.Text("kind");
                    if (kind == "debug_mode") break;
                    var row = line.RootElement.Get("data");
                    if (kind is "worker_started" or "connection_attempt") outcomes |= row.Bool("connection_outcomes");
                    var timestamp = row.Get(fps ? "observed_at_utc" : "utc");
                    if (timestamp.ValueKind != JsonValueKind.String || !timestamp.TryGetDateTimeOffset(out var stamp) ||
                        stamp > at || stamp < at.AddSeconds(-Seconds)) continue;
                    int age = (int)(at - stamp).TotalSeconds;
                    if (!fps)
                    {
                        if (kind == "mumu_incident")
                        {
                            staleIndex = -1;
                            if (platform == "mumu" && (incident == null || stamp > incident.Stamp) &&
                                MuMuIncident.FromDetails(row.Get("details"), stamp, at) is { } valid)
                                incident = valid;
                            continue;
                        }
                        if (kind is "worker_started" or "worker_stopped" or "stopped" or "connection_attempt" or
                            "connected" or "capture_connected" or "connection_failed" or "capture_error" ||
                            kind == "lifecycle_state" && row.Text("state") != "sample") staleIndex = -1;
                        if (Project(kind, row, age / 5 * 5, outcomes) is not { } entry) continue;
                        if (entry.Event == "recovered") staleIndex = -1;
                        if (entry.Event == "stale")
                        {
                            // Report an observed stall, never invent its start time. A heartbeat may be
                            // the only evidence left in the time window. Retain one per known episode.
                            var id = row.Get("generation");
                            long generation = id.ValueKind == JsonValueKind.Number && id.TryGetInt64(out var n) ? n : -1;
                            if (row.Text("phase") == "still_stale")
                            {
                                if (generation < 0) continue;
                                if (staleIndex >= 0 && staleGeneration == generation)
                                {
                                    items[staleIndex] = (stamp, entry);
                                    continue;
                                }
                            }
                            staleIndex = items.Count;
                            staleGeneration = generation;
                        }
                        items.Add((stamp, entry));
                    }
                    else if (kind == "game_fps" && row.Text("source") is "dxgi_present" or "surfaceflinger")
                    {
                        double value = row.Number("fps", -1);
                        int band = row.Text("status") != "ok" || value is < 0 or > 1000 ? 3 :
                            value < 30 ? 0 : value < 55 ? 1 : 2;
                        int slot = Math.Min(age, Seconds - 1) / 15 * 15;
                        windows[slot] = Math.Min(windows.GetValueOrDefault(slot, 3), band);
                    }
                }
                if (budget <= 0) break;
            }
        }
        foreach (bool fps in new[] { false, true })
        {
            try
            {
                if (fps && new DirectoryInfo(Path.Combine(root, "performance")) is { Exists: true } parent &&
                    parent.Attributes.HasFlag(FileAttributes.ReparsePoint)) continue;
                ReadFolder(fps ? Path.Combine(root, "performance", "fps") : Path.Combine(root, "captures"), fps);
            }
            catch (OperationCanceledException) when (stop.IsCancellationRequested && saved != null)
            {
                // Preserve the already validated, separately selectable summary
                // if a slow journal exhausts the preview budget.
                return new([], saved.Entries, !saved.SameRun);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or
                InvalidOperationException or JsonException or ArgumentException or System.Security.SecurityException)
            { /* A missing journal never prevents basic feedback. */ }
        }
        foreach (var (slot, band) in windows)
            items.Add((at.AddSeconds(-slot), new(slot, "fps", band switch
                { 0 => "low", 1 => "mid", 2 => "high", _ => "unknown" })));
        if (incident != null)
        {
            items.AddRange(incident.Entries.Select(x => (incident.Stamp, x)));
            if (saved == null || incident.Stamp >= saved.Stamp) saved = incident;
        }
        return new(items.OrderBy(x => x.Stamp).Select(x => x.Entry).ToArray(),
            saved?.Entries ?? [], saved?.SameRun == false);
    }
}
