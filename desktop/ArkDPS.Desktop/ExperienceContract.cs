using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace ArkDPS.Desktop;

// This is the only automatic telemetry payload. No JsonElement, string diagnostics, paths,
// user settings, event rows or runtime ids can be attached to it.
internal sealed record ExperienceReport(
    string ReportId, DateOnly Day, string Version, string Entry, string[] Groups)
{
    public string Outcome { get; set; } = "unconfirmed";
    public Dictionary<string, string> Labels { get; init; } = new();
    public Dictionary<string, int> Counts { get; init; } = new();

    internal bool Has(string group) => Groups.Contains(group);
    internal int Count(string name) => Counts.GetValueOrDefault(name);

    internal void Add(string name, int amount = 1)
    {
        if (amount > 0 && ExperienceContract.Allows(Groups, name))
            Counts[name] = (int)Math.Min(1_000_000L, Count(name) + (long)amount);
    }

    internal void Label(string name, string value)
    {
        if (ExperienceContract.Allows(Groups, name, value))
            Labels[name] = value;
    }

    internal void Merge(string name, string value)
    {
        if (ExperienceContract.Allows(Groups, name, value))
            Label(name, Labels.TryGetValue(name, out string? old) && old != value ? "mixed" : value);
    }

    internal bool Valid(string[] scopes) =>
        ReportId is { Length: 32 } && Guid.TryParseExact(ReportId, "N", out _) &&
        ReportId == ReportId.ToLowerInvariant() &&
        ExperienceContract.ValidVersion(Version) &&
        Entry is "new" or "existing" or "returning" or "unknown" &&
        Outcome is "complete" or "partial" or "unconfirmed" &&
        Groups != null && Groups.SequenceEqual(scopes) &&
        Counts != null && Counts.All(kv => kv.Value is > 0 and <= 1_000_000 &&
            ExperienceContract.Allows(scopes, kv.Key)) &&
        Labels != null && Labels.All(kv => kv.Value != null && ExperienceContract.Allows(scopes, kv.Key, kv.Value)) &&
        (!Labels.TryGetValue("first_result", out var first) ||
            Count("connection_attempt") > 0 && (first != "connected" || Count("connected") > 0) &&
            (first != "failed" || Count("connection_failed") > 0)) &&
        (!Labels.ContainsKey("connect_time") || first == "connected") &&
        Count("coverage_complete") + Count("coverage_incomplete") <= Count("event_finished") &&
        Count("event_finished") <= Count("history_reviewed") && Count("history_reviewed") <= Count("history_saved") &&
        Count("shield_unknown") <= Count("event_finished") && Count("mapping_conflict") <= Count("history_reviewed") &&
        Count("recovered_10s") <= Count("recovered") && Count("recovered") <= Count("stale") &&
        Count("stale_busy") + Count("stale_read") <= Count("stale") &&
        Count("update_found") <= Count("check_ok") && Count("sample_seen") <= 1 &&
        Count("layout_seen") <= 1 && Count("side_enabled") <= Count("layout_seen") &&
        Count("multiplayer_enabled") <= Count("layout_seen") && Count("hud_configured") <= Count("layout_seen");
}

internal static class ExperienceContract
{
    internal static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        MaxDepth = 12
    };

    private static readonly JsonElement Rules = Load();
    private static readonly Dictionary<string, string> Counters = new();
    private static readonly Dictionary<string, (string Group, HashSet<string> Allowed)> Labels = new();
    internal static readonly string[] Groups;
    internal static readonly int Schema = Rules.GetProperty("schema").GetInt32();
    internal static readonly int MaxBytes = Rules.GetProperty("max_bytes").GetInt32();
    internal static readonly int MaxReports = Rules.GetProperty("max_reports").GetInt32();
    internal static readonly int PendingDays = Rules.GetProperty("pending_days").GetInt32();
    internal static readonly int RetentionDays = Rules.GetProperty("retention_days").GetInt32();
    internal static readonly int FeedbackDays = Rules.GetProperty("feedback_days").GetInt32();
    internal static readonly JsonElement Diagnostics = Rules.GetProperty("diagnostics");
    internal static bool FeedbackAllows(string name, string value) =>
        Rules.GetProperty("feedback").GetProperty(name).EnumerateArray().Any(x => x.ValueEquals(value));

    internal static bool ValidVersion(string value) =>
        value is { Length: > 0 and <= 26 } && ReleaseVersion.TryParse(value, out var version) &&
        version is { Major: < 10000, Minor: < 10000, Patch: < 10000, Candidate: < 1000000 };

    static ExperienceContract()
    {
        var groups = Rules.GetProperty("groups").EnumerateObject().ToArray();
        Groups = groups.Select(g => g.Name).ToArray();
        foreach (var group in groups)
        {
            foreach (var item in group.Value.GetProperty("counters").EnumerateArray())
                Counters.Add(item.GetString()!, group.Name);
            foreach (var field in group.Value.GetProperty("labels").EnumerateObject())
                Labels.Add(field.Name, (group.Name, field.Value.EnumerateArray().Select(x => x.GetString()!).ToHashSet()));
        }
    }

    private static JsonElement Load()
    {
        using var stream = typeof(ExperienceContract).Assembly.GetManifestResourceStream("ArkDPS.ExperienceContract")!;
        return JsonSerializer.Deserialize<JsonElement>(stream);
    }

    internal static DateOnly Day(DateTimeOffset time) =>
        DateOnly.FromDateTime(time.ToOffset(TimeSpan.FromHours(8)).DateTime);

    internal static bool Allows(string[] groups, string name) =>
        Counters.TryGetValue(name, out var group) && groups.Contains(group);

    internal static bool Allows(string[] groups, string name, string value) =>
        Labels.TryGetValue(name, out var label) && groups.Contains(label.Group) && label.Allowed.Contains(value);

    internal static bool ValidSecret(string? secret) =>
        secret is { Length: 64 } && secret.All(c => char.IsAsciiHexDigitLower(c));

    // Domain-local 128-bit identifier. A report never reveals the 256-bit deletion capability.
    internal static string Identifier(string secret) =>
        Convert.ToHexStringLower(SHA256.HashData(Convert.FromHexString(secret)).AsSpan(0, 16));

    internal static byte[] Encode(string secret, string[] groups, IReadOnlyCollection<ExperienceReport> reports)
    {
        if (!ValidSecret(secret) || groups.Length == 0 || !groups.SequenceEqual(Groups.Intersect(groups)) ||
            reports.Count == 0 || reports.Count > MaxReports || reports.Any(r => !r.Valid(groups)) ||
            reports.Select(r => r.ReportId).Distinct().Count() != reports.Count)
            throw new InvalidDataException("报告字段校验失败。");
        byte[] data = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schema = Schema, experience_id = Identifier(secret), reports
        }, Json);
        if (data.Length > MaxBytes) throw new InvalidDataException("报告容量超出上限。");
        return data;
    }
}
