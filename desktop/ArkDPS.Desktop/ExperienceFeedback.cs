using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace ArkDPS.Desktop;

// Never store an input JsonElement or a diagnostic string in a feedback ticket.
internal sealed record FeedbackObservation(DateOnly Day, string Version, string Platform, string Status, string Fps)
{
    internal static FeedbackObservation Freeze(JsonElement state, bool disconnected, bool stale,
        string displayedFps, DateOnly day, ReleaseVersion version)
    {
        string platform = state.Get("effective_connection_config").Text("platform");
        if (platform is not ("mumu" or "native_pc"))
            platform = state.Get("connection_config").Text("platform");
        if (platform is not ("mumu" or "native_pc")) platform = "unknown";
        string status = disconnected ? "disconnected" : stale ? "stale" : state.Text("status") switch
        {
            "live" or "degraded" => "playing",
            "paused" or "finalizing" or "ended" => "connected",
            "waiting" or "preparing" or "frozen" or "locating" => "waiting",
            "disconnected" => "disconnected",
            "stale" => "stale",
            _ => "unknown"
        };
        string bucket = "unknown";
        if (!disconnected && !stale && displayedFps.StartsWith("FPS ", StringComparison.Ordinal) &&
            double.TryParse(displayedFps.AsSpan(4), NumberStyles.AllowDecimalPoint,
                CultureInfo.InvariantCulture, out double fps) && fps is >= 0 and <= 1000)
            bucket = fps < 30 ? "low" : fps < 55 ? "mid" : "high";
        return new(day, version.ToString(), platform, status, bucket);
    }

    internal string Summary()
    {
        string source = Platform switch { "native_pc" => "PC", "mumu" => "MuMu", _ => "平台未知" };
        string reading = Status switch
        {
            "playing" => "统计中", "connected" => "已连接", "stale" => "统计已过期",
            "disconnected" => "连接断开", "waiting" => "等待中", _ => "状态未知"
        };
        string fps = Fps switch
        {
            "low" => "低于 30 FPS", "mid" => "30 至低于 55 FPS", "high" => "至少 55 FPS", _ => "帧率未知"
        };
        return $"{Day:yyyy-MM-dd}　v{Version}\n{source} · {reading} · {fps}";
    }
}

internal sealed record FeedbackReceipt(FeedbackObservation Observation, string Issue, string Key, bool Sent = false)
{
    internal DateOnly Day => Observation.Day;
    public string Note { get; init; } = "";
    public DiagnosticEvent[] Trace { get; init; } = [];
    internal string Reference => Convert.ToHexString(SHA256.HashData(
        Encoding.ASCII.GetBytes("ArkDPS/v1/" + ExperienceContract.Identifier(Key))))[..12];
    internal bool Due(DateOnly today) => !Sent && today.DayNumber - Day.DayNumber is >= 0 and var age
        && age < ExperienceContract.PendingDays;

    internal static FeedbackReceipt Create(FeedbackObservation snapshot, string issue) =>
        new(snapshot, issue, Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)));

    internal bool Valid() => Observation != null && ExperienceContract.ValidVersion(Observation.Version)
        && ExperienceContract.ValidSecret(Key) && ExperienceContract.FeedbackAllows("issue", Issue)
        && ExperienceContract.FeedbackAllows("platform", Observation.Platform)
        && ExperienceContract.FeedbackAllows("status", Observation.Status)
        && ExperienceContract.FeedbackAllows("fps", Observation.Fps)
        && FeedbackDiagnostics.ValidNote(Note) && FeedbackDiagnostics.ValidTrace(Issue, Trace, Observation.Platform);

    internal byte[] Encode()
    {
        if (!Valid()) throw new InvalidDataException("反馈字段未通过校验。");
        var request = new Dictionary<string, object>
        {
            ["schema"] = ExperienceContract.Schema, ["ticket"] = ExperienceContract.Identifier(Key),
            ["day"] = Day, ["version"] = Observation.Version, ["issue"] = Issue,
            ["platform"] = Observation.Platform, ["status"] = Observation.Status, ["fps"] = Observation.Fps
        };
        if (Note.Length != 0) request["note"] = Note;
        if (Trace.Length != 0) request["trace"] = Trace;
        return JsonSerializer.SerializeToUtf8Bytes(request, ExperienceContract.Json);
    }
}
