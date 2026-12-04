using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

internal sealed record ReleaseNote(ReleaseVersion Version, DateTimeOffset? Published, bool Withdrawn, string? Body);
internal sealed record ReleaseNotesGap(ReleaseVersion? Version, ReleaseVersion? After, ReleaseVersion? Before, string Reason);
internal sealed record ReleaseNotesSnapshot(
    ReleaseVersion From, ReleaseVersion Target, IReadOnlyList<ReleaseNote> Versions,
    IReadOnlyList<string> Gaps, string? Sha256);

internal sealed record ReleaseNotesResult(ReleaseNotes? Notes, string? Sha256, string? Problem)
{
    internal ReleaseNotesSnapshot View(ReleaseVersion from, ReleaseUpdate target,
        IReadOnlyList<PublicRelease> publicReleases)
    {
        var versions = (Notes?.History ?? []).Where(note => note.Version.CompareTo(from) > 0)
            .ToDictionary(note => note.Version);
        versions.Add(target.Version, new(target.Version, target.Published, false, Notes?.TargetBody));
        var missingPublicVersions = new HashSet<ReleaseVersion>();
        foreach (var release in publicReleases)
        {
            if (release.Version.CompareTo(from) <= 0 || release.Version.CompareTo(target.Version) >= 0) continue;
            if (versions.TryAdd(release.Version, new(release.Version, release.Published, release.Withdrawn, null)))
                missingPublicVersions.Add(release.Version);
            else if (release.Withdrawn)
                versions[release.Version] = versions[release.Version] with { Withdrawn = true };
        }

        var gaps = new List<string>();
        if (Notes == null) gaps.Add(Problem ?? "无法核实此区间的更新说明。");
        foreach (var gap in Notes?.Gaps ?? [])
        {
            if (gap.Version is { } version && version.CompareTo(from) > 0)
            {
                if (!missingPublicVersions.Contains(version))
                    gaps.Add(gap.Reason == "missing_changelog"
                        ? $"v{version} 缺少更新正文。"
                        : $"v{version} 的公开发行记录暂无法核实。");
            }
            else if (gap.After is { } after && gap.Before is { } before && before.CompareTo(from) > 0)
            {
                ReleaseVersion start = after.CompareTo(from) > 0 ? after : from;
                gaps.Add($"v{start} 至 v{before} 之间的公开发行记录暂无法核实。");
            }
        }
        gaps.AddRange(missingPublicVersions.OrderDescending().Select(version => $"v{version} 缺少更新正文。"));
        return new(from, target.Version, versions.Values.OrderByDescending(note => note.Version).ToArray(), gaps, Sha256);
    }
}

/// <summary>Reads the packager's versioned CHANGELOG artifact without interpreting its text as UI markup.</summary>
internal sealed record ReleaseNotes(string? TargetBody, IReadOnlyList<ReleaseNote> History, IReadOnlyList<ReleaseNotesGap> Gaps)
{
    internal const string PackagePath = "collector/release-notes.json";
    internal const int MaximumBytes = 2 * 1024 * 1024;
    private const int MaximumEntries = 1000;
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);

    internal static string AssetName(ReleaseVersion version) => $"ArkDPS-{version}-release-notes.json";

    internal static ReleaseNotesResult Parse(byte[] bytes, ReleaseUpdate update, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        string sha256 = Convert.ToHexStringLower(SHA256.HashData(bytes));
        try
        {
            // JsonDocument defers decoding strings until access and may accept invalid bytes in unread fields.
            StrictUtf8.GetCharCount(bytes);
            using var document = JsonDocument.Parse(bytes, new JsonDocumentOptions { MaxDepth = 12 });
            var root = UniqueObject(document.RootElement);
            var target = UniqueObject(root.Get("target"));
            var source = UniqueObject(root.Get("source"));
            bool test = update.Version == new ReleaseVersion(999, 0, 0, 0);
            if (root.Get("schema_version") is not { ValueKind: JsonValueKind.Number } schema ||
                !schema.TryGetInt32(out int number) || number != 1 ||
                Version(target) != update.Version || !IsCommit(target.Text("head")) ||
                target.Text("intent") != (test ? "test" : "planned") ||
                !ReleaseUpdate.IsSha256(source.Text("changelog_sha256")) ||
                !ReleaseUpdate.IsSha256(source.Text("catalog_sha256")))
                throw new JsonException("Invalid release notes target or source.");

            var history = new Dictionary<ReleaseVersion, ReleaseNote>();
            var identities = new HashSet<long>();
            foreach (var item in Entries(root, "history"))
            {
                token.ThrowIfCancellationRequested();
                UniqueObject(item);
                ReleaseVersion version = Version(item);
                string status = item.Text("status");
                bool withdrawn = status == "withdrawn";
                if (version.CompareTo(update.Version) >= 0 || version == new ReleaseVersion(999, 0, 0, 0) ||
                    status is not ("published" or "withdrawn") || !IsCommit(item.Text("head")) ||
                    !IsEvidence(item.Text("evidence")) ||
                    withdrawn && !IsEvidence(item.Text("withdrawal_evidence")) ||
                    !DateTimeOffset.TryParseExact(item.Text("published_at"), "yyyy-MM-dd'T'HH:mm:ss'Z'",
                        CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var published) ||
                    item.Get("release_id") is not { ValueKind: JsonValueKind.Number } id ||
                    !id.TryGetInt64(out long releaseId) || releaseId < 1 || releaseId == update.ReleaseId || !identities.Add(releaseId) ||
                    !history.TryAdd(version, new(version, published, withdrawn, Body(item))))
                    throw new JsonException("Invalid or conflicting release notes history.");
            }

            string? targetBody = Body(target);
            var gaps = new List<ReleaseNotesGap>();
            var missing = new HashSet<ReleaseVersion>();
            var ranges = new HashSet<(ReleaseVersion, ReleaseVersion)>();
            foreach (var item in Entries(root, "missing"))
            {
                token.ThrowIfCancellationRequested();
                UniqueObject(item);
                string reason = item.Text("reason");
                if (item.Get("version").ValueKind != JsonValueKind.Undefined)
                {
                    var version = ParseVersion(item.Text("version"));
                    bool hasEntry = history.TryGetValue(version, out var note);
                    bool missingBody = version == update.Version ? targetBody == null : hasEntry && note!.Body == null;
                    if (version.CompareTo(update.Version) > 0 || !missing.Add(version) ||
                        !(reason == "missing_changelog" && missingBody ||
                          reason == "public_history_unverified" && !hasEntry && version != update.Version))
                        throw new JsonException("Conflicting release notes gap.");
                    gaps.Add(new(version, null, null, reason));
                }
                else
                {
                    var after = ParseVersion(item.Text("after_version"));
                    var before = ParseVersion(item.Text("before_version"));
                    if (reason != "public_history_unverified" || !IsEvidence(item.Text("evidence")) ||
                        after.CompareTo(before) >= 0 || before.CompareTo(update.Version) > 0 || !ranges.Add((after, before)))
                        throw new JsonException("Invalid release notes gap range.");
                    gaps.Add(new(null, after, before, reason));
                }
            }

            if (targetBody == null && missing.Add(update.Version))
                gaps.Add(new(update.Version, null, null, "missing_changelog"));
            foreach (var note in history.Values)
                if (note.Body == null && missing.Add(note.Version))
                    gaps.Add(new(note.Version, null, null, "missing_changelog"));
            return new(new(targetBody, history.Values.ToArray(), gaps), sha256, null);
        }
        catch (Exception error) when (error is JsonException or DecoderFallbackException or InvalidOperationException)
        {
            return new(null, sha256, "无法核实说明格式、来源或历史版本，区间内可能缺少内容。");
        }
    }

    private static JsonElement UniqueObject(JsonElement value)
    {
        if (value.ValueKind != JsonValueKind.Object) throw new JsonException("Expected release notes object.");
        var properties = new HashSet<string>(StringComparer.Ordinal);
        foreach (var property in value.EnumerateObject())
            if (!properties.Add(property.Name)) throw new JsonException("Duplicate release notes property.");
        return value;
    }

    private static bool IsCommit(string value) => value.Length == 40 && value.All(Uri.IsHexDigit);

    private static bool IsEvidence(string text) => Uri.TryCreate(text, UriKind.Absolute, out var uri) &&
        uri.Scheme == Uri.UriSchemeHttps && uri.Host.Length != 0;

    private static JsonElement.ArrayEnumerator Entries(JsonElement root, string property) =>
        root.Get(property) is { ValueKind: JsonValueKind.Array } array && array.GetArrayLength() <= MaximumEntries
        ? array.EnumerateArray() : throw new JsonException("Invalid release notes list.");

    private static ReleaseVersion Version(JsonElement item)
    {
        var version = ParseVersion(item.Text("version"));
        if (item.Text("tag") != $"v{version}") throw new JsonException("Release notes tag mismatch.");
        return version;
    }

    private static ReleaseVersion ParseVersion(string text) => ReleaseVersion.TryParse(text, out var version)
        ? version : throw new JsonException("Invalid release notes version.");

    private static string? Body(JsonElement item) => item.Get("body").ValueKind switch
    {
        JsonValueKind.String => string.IsNullOrWhiteSpace(item.Text("body")) ? null : item.Text("body"),
        JsonValueKind.Null => null,
        _ => throw new JsonException("Missing release notes body field."),
    };

    // Read at most one byte past the accepted bound, including for chunked responses.
    internal static async Task<byte[]> ReadBounded(Stream stream, int limit, CancellationToken token)
    {
        using var output = new MemoryStream();
        byte[] buffer = new byte[32 * 1024];
        while (true)
        {
            int count = await stream.ReadAsync(buffer.AsMemory(0, Math.Min(buffer.Length, limit + 1 - (int)output.Length)),
                token).ConfigureAwait(false);
            if (count == 0) return output.ToArray();
            output.Write(buffer, 0, count);
            if (output.Length > limit) throw new InvalidDataException("更新说明超过大小限制。");
        }
    }
}
