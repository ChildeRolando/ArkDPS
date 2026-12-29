using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;

namespace ArkDPS.Desktop;

// Cold path only. Invoked after the bridge and FPS writer have exited.
// Reads the existing, consented desktop run. No worker calls or game interfaces.
internal sealed class ExperienceReducer(
    ExperienceReport report, string directory, string runId, DateTimeOffset started, CancellationToken stop)
{
    private const int MiB = 1024 * 1024;
    private static readonly Regex Segment = new(
        @"\Awpf-[0-9]{8}-[0-9]{6}-[0-9]{6}-[a-f0-9]{32}-part-[0-9]{6}\.jsonl\z");
    private static readonly Regex Archive = new(@"\A[0-9a-f]{64}\.json\z");
    private readonly List<DateTimeOffset> saved = [];
    private DateTimeOffset? attempt;
    private (int Generation, DateTimeOffset Started)? stall;
    private bool connectionOutcomes;
    private bool firstDone;
    private bool overlappingCapture;
    private bool sawWorkerStart;
    private bool sawWorkerStop;
    private int lines;

    internal void Collect()
    {
        report.Outcome = "complete";
        if (report.Has("connection") || report.Has("performance") || report.Has("quality"))
        {
            TryRead(() => ReadSegments(Path.Combine(directory, "captures"), false));
            CloseAttempt();
        }
        if (report.Has("quality") && saved.Count != 0)
        {
            if (overlappingCapture || report.Outcome == "partial") Partial();
            else TryRead(ReviewArchives);
        }
        if (report.Has("features")) TryRead(Features);
        if (report.Has("performance")) TryRead(() =>
            ReadSegments(Path.Combine(directory, "performance", "fps"), true));
    }

    private void Partial() => report.Outcome = "partial";

    private void TryRead(Action read)
    {
        stop.ThrowIfCancellationRequested();
        try { read(); }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or
            JsonException or InvalidOperationException or ArgumentException or System.Security.SecurityException)
        { Partial(); }
    }

    private IEnumerable<FileInfo> Files(string folder, Regex pattern)
    {
        if (!Directory.Exists(folder)) yield break;
        var info = new DirectoryInfo(folder);
        if ((info.Attributes & FileAttributes.ReparsePoint) != 0) { Partial(); yield break; }
        int visited = 0;
        foreach (var file in info.EnumerateFiles())
        {
            stop.ThrowIfCancellationRequested();
            if (++visited > 2048) { Partial(); yield break; }
            if (pattern.IsMatch(file.Name) && (file.Attributes & FileAttributes.ReparsePoint) == 0 &&
                file.LastWriteTimeUtc >= started.UtcDateTime.AddSeconds(-1))
                yield return file;
        }
    }

    private void ReadSegments(string folder, bool fps)
    {
        int remaining = fps ? 8 * MiB : 4 * MiB;
        byte[] buffer = new byte[64 * 1024];
        string? previous = null;
        int part = 0, seen = 0;
        foreach (var file in Files(folder, Segment).OrderBy(f => f.Name, StringComparer.Ordinal))
        {
            stop.ThrowIfCancellationRequested();
            if (++seen > 64) { Partial(); return; }
            using var stream = file.Open(FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            // Read only the header until the existing desktop run id matches.
            int initial = (int)Math.Min(stream.Length, 16 * 1024);
            stream.ReadExactly(buffer.AsSpan(0, initial));
            int end = Array.IndexOf(buffer, (byte)'\n', 0, initial);
            if (end < 0) { Partial(); continue; }
            // The header outlives the reusable read buffer.
            using var header = JsonDocument.Parse(buffer.AsSpan(0, end).ToArray());
            var data = header.RootElement.Get("data");
            if (header.RootElement.Text("kind") != "log_header" || data.Number("schema") != 1 ||
                data.Text("source") != (fps ? "game_fps" : "desktop_capture"))
            { Partial(); continue; }
            if (data.Text("desktop_run_id") != runId)
            {
                if (!fps && file.LastWriteTimeUtc >= started.UtcDateTime) overlappingCapture = true;
                continue;
            }

            string name = file.Name[..^12];
            if (name != previous)
            {
                if (!fps) { CloseAttempt(); connectionOutcomes = false; }
                previous = name;
                part = 0;
            }
            if (int.Parse(file.Name.AsSpan(file.Name.Length - 12, 6)) != ++part)
            {
                Partial();
                if (!fps) CloseAttempt();
            }
            if (!fps)
            {
                if (data.Get("debug_mode").ValueKind != JsonValueKind.False) { Partial(); CloseAttempt(); continue; }
                connectionOutcomes |= data.Bool("connection_outcomes");
                ReadMachine(data.Get("system"));
            }

            int size = (int)Math.Min(remaining, stream.Length);
            if (size < stream.Length) Partial();
            remaining -= size;
            int offset = end + 1, used = Math.Min(size, initial), unread = size - used;
            while (offset < used || unread > 0)
            {
                stop.ThrowIfCancellationRequested();
                int next = Array.IndexOf(buffer, (byte)'\n', offset, used - offset);
                if (next < 0)
                {
                    int carry = used - offset;
                    if (unread == 0 || carry == buffer.Length) { Partial(); break; }
                    if (carry > 0) Array.Copy(buffer, offset, buffer, 0, carry);
                    int chunk = Math.Min(unread, buffer.Length - carry);
                    stream.ReadExactly(buffer.AsSpan(carry, chunk));
                    used = carry + chunk;
                    unread -= chunk;
                    offset = 0;
                    continue;
                }
                if (++lines > 50000) { Partial(); return; }
                using var record = JsonDocument.Parse(buffer.AsMemory(offset, next - offset));
                offset = next + 1;
                var kind = record.RootElement.Get("kind");
                var row = record.RootElement.Get("data");
                // Detailed journals can contain full per-hit records. Stop at the switch.
                if (kind.ValueKind != JsonValueKind.String || kind.ValueEquals("debug_mode"))
                {
                    Partial();
                    if (!fps) CloseAttempt();
                    break;
                }
                if (fps)
                {
                    if (kind.ValueEquals("game_fps")) Fps(row);
                }
                else if (Timestamp(row, "utc") is { } stamp && stamp >= started)
                    Capture(kind.GetString()!, row, stamp, data.Get("settings"));
            }
            if (remaining == 0) { Partial(); break; }
        }
        if (!fps && (!sawWorkerStart || !sawWorkerStop)) Partial();
    }

    private static DateTimeOffset? Timestamp(JsonElement row, string key) =>
        row.Get(key) is { ValueKind: JsonValueKind.String } value &&
        value.TryGetDateTimeOffset(out var time) ? time : null;

    private void ReadMachine(JsonElement system)
    {
        if (!report.Has("performance")) return;
        if (system.Number("logical_cores") is > 0 and var cores)
            report.Label("cores", cores <= 4 ? "1-4" : cores <= 8 ? "5-8" : cores <= 16 ? "9-16" : "17+");
        if (system.Number("memory_mb") is > 0 and var memory)
            report.Label("memory", memory < 8192 ? "under_8" : memory < 16384 ? "8-15" :
                memory < 32768 ? "16-31" : "32+");
    }

    private void CloseAttempt()
    {
        if (attempt != null && !firstDone)
        {
            firstDone = true;
            report.Label("first_result", "unknown");
        }
        attempt = null;
        stall = null;
    }

    private void Capture(string kind, JsonElement row, DateTimeOffset stamp, JsonElement settings)
    {
        switch (kind)
        {
            case "worker_started":
                CloseAttempt();
                connectionOutcomes = row.Bool("connection_outcomes");
                sawWorkerStart = true;
                report.Add(kind);
                break;
            case "observer_ready":
            case "observer_error":
            case "history_error":
            case "history_notice_error":
            case "event_gap":
                report.Add(kind);
                break;
            case "connection_attempt":
                CloseAttempt();
                connectionOutcomes |= row.Bool("connection_outcomes");
                report.Add(kind);
                var platform = row.Text("platform");
                report.Merge("platform", platform);
                if (!row.Bool("event_observation")) report.Merge("backend", "disabled");
                else if (platform == "mumu") report.Merge("backend", "mumu");
                else if (platform == settings.Text("platform"))
                    report.Merge("backend", settings.Text("native_pc_event_backend"));
                attempt = stamp;
                break;
            // Older workers only reported the transport. New workers report
            // one outcome per attempt, after the session can actually run.
            case "connected" when !connectionOutcomes:
            case "capture_connected" when connectionOutcomes:
            case "connection_failed":
                stall = null;
                if (connectionOutcomes && attempt == null) break;
                bool connected = kind != "connection_failed";
                report.Add(connected ? "connected" : "connection_failed");
                if (!connected && (row.Text("error_type") == "UnsupportedVersion" ||
                    row.Text("code") is "native_unsupported_build" or "android_build_unsupported" or "android_loaded_build_mismatch"))
                    report.Add("unsupported");
                if (!firstDone && attempt is { } begin)
                {
                    firstDone = true;
                    report.Label("first_result", connected ? "connected" : "failed");
                    if (connected && stamp >= begin)
                    {
                        double seconds = (stamp - begin).TotalSeconds;
                        report.Label("connect_time", seconds < 5 ? "under_5s" : seconds < 30 ? "5_to_29s" : "30s_plus");
                    }
                }
                attempt = null;
                break;
            case "environment" when row.Text("provenance") == "observed":
                var game = row.Text("game_client_version");
                if (game.Length > 0) report.Merge("game", game is "2.7.91" or "2.8.01" ? game : "other");
                break;
            case "observer_snapshot_fallback": report.Add("snapshot_fallback"); break;
            case "native_hook_transport_recovery": report.Add("transport_recovery"); break;
            // Android evidence can arrive after a later session has already stalled.
            case "mumu_incident" when stall is { } active && stamp >= active.Started:
            case "capture_error":
            case "lifecycle_state" when row.Text("state") != "sample":
                // Only a boundary. Never read incident details into the automatic report.
                stall = null;
                break;
            case "lifecycle_state" when !connectionOutcomes:
            case "first_sample":
                if (report.Count("sample_seen") == 0) report.Add("sample_seen");
                break;
            case "event_capture_segment" when row.Text("reason") == "event_capture_paused":
                report.Add("user_pause");
                break;
            case "worker_stopped":
                sawWorkerStop = true;
                report.Add(kind);
                if (row.Get("pending_history_count") is { ValueKind: JsonValueKind.Number } pending &&
                    pending.TryGetInt32(out int count)) report.Add("pending_history", count);
                CloseAttempt();
                break;
            case "history_saved" when row.Bool("written") && report.Has("quality"):
                report.Add("history_saved");
                if (saved.Count < 100) saved.Add(stamp); else Partial();
                break;
            case "capture_health" when report.Has("performance"):
                Health(row, stamp);
                break;
        }
    }

    private void Health(JsonElement row, DateTimeOffset stamp)
    {
        int? generation = row.Get("generation") is { ValueKind: JsonValueKind.Number } id &&
            id.TryGetInt32(out int value) && value >= 0 ? value : null;
        if (generation != stall?.Generation) stall = null;
        if (row.Text("phase") == "stale")
        {
            stall = null;
            if (row.Text("lifecycle") != "playing") return;
            report.Add("stale");
            if (generation is int known) stall = (known, stamp);
            if (row.Text("code") is "callback_busy" or "native_clock_busy" or "event_barrier_busy")
                report.Add("stale_busy");
            else if (row.Text("code") == "read_failed") report.Add("stale_read");
        }
        else if (row.Text("phase") == "recovered" && stall != null)
        {
            stall = null;
            if (row.Text("lifecycle") is not ("" or "playing")) return;
            report.Add("recovered");
            if (row.Number("gap_ms", -1) is >= 0 and <= 10000) report.Add("recovered_10s");
        }
    }

    private void Fps(JsonElement row)
    {
        if (Timestamp(row, "observed_at_utc") is not { } stamp || stamp < started) return;
        var source = row.Get("source");
        if (source.ValueKind != JsonValueKind.String) return;
        bool pc = source.ValueEquals("dxgi_present");
        if (!pc && !source.ValueEquals("surfaceflinger")) return;
        double value = row.Number("fps", -1);
        var status = row.Get("status");
        if (status.ValueKind != JsonValueKind.String || !status.ValueEquals("ok") || value is < 0 or > 1000)
            report.Add(pc ? "pc_fps_unknown" : "mumu_fps_unknown");
        else if (value < 30) report.Add(pc ? "pc_fps_low" : "mumu_fps_low");
        else if (value < 55) report.Add(pc ? "pc_fps_mid" : "mumu_fps_mid");
        else report.Add(pc ? "pc_fps_high" : "mumu_fps_high");
    }

    private void Features()
    {
        var file = new FileInfo(Path.Combine(directory, "layout.json"));
        if (!file.Exists || file.Length > 256 * 1024 || (file.Attributes & FileAttributes.ReparsePoint) != 0) return;
        using var stream = file.OpenRead();
        using var doc = JsonDocument.Parse(stream);
        var layout = doc.RootElement;
        if (layout.ValueKind != JsonValueKind.Object || layout.Get("huds").ValueKind != JsonValueKind.Array ||
            layout.Get("side_mode").ValueKind is not (JsonValueKind.True or JsonValueKind.False) ||
            layout.Get("multiplayer_enabled").ValueKind is not (JsonValueKind.True or JsonValueKind.False))
        { Partial(); return; }
        report.Add("layout_seen");
        report.Label("theme", layout.Text("theme"));
        report.Label("units", layout.Text("number_units"));
        if (layout.Bool("side_mode")) report.Add("side_enabled");
        if (layout.Bool("multiplayer_enabled")) report.Add("multiplayer_enabled");
        if (layout.Get("huds").Items().Any()) report.Add("hud_configured");
    }

    // Normal journals intentionally have no battle identifier. Only use files whose
    // write and recording times uniquely agree with this run's successful writes.
    private void ReviewArchives()
    {
        int budget = 6 * MiB;
        var files = Files(Path.Combine(directory, "history"), Archive).ToArray();
        if (files.Length != saved.Count) { Partial(); return; }
        var pairs = new List<(FileInfo File, DateTimeOffset Saved)>();
        foreach (var file in files)
        {
            stop.ThrowIfCancellationRequested();
            var write = new DateTimeOffset(file.LastWriteTimeUtc);
            // Python datetime truncates the journal timestamp to microseconds.
            // NTFS can retain nine more 100 ns ticks from the same clock reading.
            var journalWrite = write.AddTicks(-(write.Ticks % TimeSpan.TicksPerMicrosecond));
            var matches = saved.Where(s => s >= journalWrite && (s - write).TotalSeconds <= 3).Take(2).ToArray();
            if (matches.Length != 1 || write < started || pairs.Any(p => p.Saved == matches[0]))
            { Partial(); return; }
            pairs.Add((file, matches[0]));
        }
        foreach (var (file, stamp) in pairs)
        {
            stop.ThrowIfCancellationRequested();
            using var stream = file.OpenRead();
            if (stream.Length > budget) { Partial(); continue; }
            budget -= (int)stream.Length;
            using var doc = JsonDocument.Parse(stream);
            var record = doc.RootElement;
            if (record.Number("schema_version") != 1 || Timestamp(record, "recorded_at") is not { } at ||
                at < started || at > stamp || (stamp - at).TotalSeconds > 5 ||
                record.Get("statistics").Get("rows").ValueKind != JsonValueKind.Object)
            { Partial(); continue; }
            report.Add("history_reviewed");
            var stats = record.Get("statistics");
            if (stats.Get("mapping_conflicts").Items().Any()) report.Add("mapping_conflict");
            if (record.Text("event_status") != "finished") continue;
            report.Add("event_finished");
            bool hasRows = false, incomplete = false, unknown = false, shield = false;
            foreach (var row in stats.Get("rows").EnumerateObject())
            {
                hasRows = true;
                var flag = row.Value.Get("event_coverage_complete").ValueKind;
                incomplete |= flag == JsonValueKind.False;
                unknown |= flag is not (JsonValueKind.False or JsonValueKind.True);
                shield |= row.Value.Bool("shield_unknown");
            }
            if (hasRows && !unknown)
                report.Add(incomplete ? "coverage_incomplete" : "coverage_complete");
            if (shield) report.Add("shield_unknown");
        }
    }
}
