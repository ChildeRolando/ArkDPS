using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

internal sealed partial class ReleaseUpdates
{
    private const string CatalogueUrl = "https://rolando.top/arkdps/updates/v1.json";
    private const int PrefixSize = 1024;
    private const int CatalogueLimit = 2 * 1024 * 1024;
    private const int MaxAge = 600;
    private sealed record Catalogue(long Generated, ReleaseVersion Latest, JsonElement? Releases);
    private volatile Catalogue? recent;
    private long reuseUntil;
    private long retryCacheAt;
    private volatile Dictionary<ReleaseAsset, byte[]> cachedNotes = new();

    private async Task<ReleaseDiscovery> Discover(ReleaseVersion installed, Task? gate)
    {
        if (gate != null)
        {
            // Distribute automatic checks. A manual click releases this same task immediately.
            try { await gate.WaitAsync(TimeSpan.FromMilliseconds(Random.Shared.Next(1000, 31001))).ConfigureAwait(false); }
            catch (TimeoutException) { }
        }
        if (preferCache && await TryCached(installed).ConfigureAwait(false) is { } cached) return cached;
        return await FindUpdates(installed).ConfigureAwait(false);
    }

    private async Task<ReleaseDiscovery?> TryCached(ReleaseVersion installed)
    {
        long now = time.GetUtcNow().ToUnixTimeSeconds();
        var previous = recent;
        if (previous != null && now < Interlocked.Read(ref reuseUntil) && Fresh(previous.Generated, now)
            && (previous.Releases != null || previous.Latest.CompareTo(installed) <= 0))
            return await SelectCached(previous, installed).ConfigureAwait(false);

        if (now < Interlocked.Read(ref retryCacheAt)) return null;
        try
        {
            var feed = await FetchCatalogue(installed, previous).ConfigureAwait(false);
            var result = await SelectCached(feed, installed).ConfigureAwait(false);
            recent = feed;
            Interlocked.Exchange(ref reuseUntil, now + 60);
            return result;
        }
        catch (Exception ex) when (ex is HttpRequestException or IOException or InvalidDataException or
            JsonException or OperationCanceledException or InvalidOperationException)
        {
            // Never loop on a busy origin. GitHub has a separate timeout and rate-limit clock.
            Interlocked.Exchange(ref retryCacheAt, now + Random.Shared.Next(60, 121));
            return null;
        }
    }

    private Task<ReleaseDiscovery> SelectCached(Catalogue feed, ReleaseVersion installed) =>
        feed.Releases is { } rows ? FindUpdates(installed, rows) :
        Task.FromResult(new ReleaseDiscovery([], []));

    // Check the authoritative source before switching or after an asset conflict.
    internal async Task<ReleaseDiscovery> Revalidate(ReleaseVersion installed)
    {
        if (!preferCache) return await Check(installed).ConfigureAwait(false);
        Interlocked.Exchange(ref reuseUntil, 0);
        try { return await FindUpdates(installed).ConfigureAwait(false); }
        catch (Exception error) when (PortableUpdateHost.IsUpdateError(error))
        {
            if (await TryCached(installed).ConfigureAwait(false) is { } cached) return cached;
            throw;
        }
    }

    private async Task<Catalogue> FetchCatalogue(ReleaseVersion installed, Catalogue? previous)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(3));
        bool probe = previous == null || previous.Latest.CompareTo(installed) <= 0;
        while (true)
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, CatalogueUrl);
            request.Headers.UserAgent.ParseAdd("ArkDPS");
            if (probe) request.Headers.Range = new(0, PrefixSize - 1);
            else request.Headers.AcceptEncoding.ParseAdd("gzip");
            using var response = await SendAsync(request, timeout.Token).ConfigureAwait(false);
            bool partial = response.StatusCode == HttpStatusCode.PartialContent;
            var headers = response.Content.Headers;
            if (!partial && response.StatusCode != HttpStatusCode.OK)
                throw new HttpRequestException("Update catalogue unavailable.", null, response.StatusCode);
            if (headers.ContentType?.MediaType != "application/json" ||
                headers.ContentLength > CatalogueLimit || headers.ContentEncoding.Count > 1 ||
                (headers.ContentEncoding.Count == 1 && !headers.ContentEncoding.Contains("gzip")))
                throw new InvalidDataException("Invalid catalogue headers.");
            using var stream = await response.Content.ReadAsStreamAsync(timeout.Token).ConfigureAwait(false);
            if (partial)
            {
                if (!probe || headers.ContentEncoding.Count != 0 ||
                    headers.ContentRange is not { Unit: "bytes", From: 0, To: PrefixSize - 1, Length: > PrefixSize and <= CatalogueLimit })
                    throw new InvalidDataException("Invalid catalogue range.");
                var prefix = await ReleaseNotes.ReadBounded(stream, PrefixSize, timeout.Token).ConfigureAwait(false);
                if (prefix.Length != PrefixSize) throw new InvalidDataException("Truncated catalogue range.");
                if (ReadPrefix(prefix) is { } head && head.Latest.CompareTo(installed) <= 0)
                    return head;
                probe = false;
                continue;
            }
            using var gzip = headers.ContentEncoding.Count == 0 ? null : new GZipStream(stream, CompressionMode.Decompress);
            var bytes = await ReleaseNotes.ReadBounded(gzip ?? stream, CatalogueLimit, timeout.Token).ConfigureAwait(false);
            return ParseCatalogue(bytes);
        }
    }

    private static bool Fresh(long generated, long now) => generated > now - MaxAge && generated <= now + 60;

    // v1 is strictly newest-first across both channels. Read only a complete first object.
    // A larger first item requires the complete catalogue.
    private Catalogue? ReadPrefix(byte[] prefix)
    {
        var reader = new Utf8JsonReader(prefix, isFinalBlock: false, state: default);
        if (!reader.Read() || reader.TokenType != JsonTokenType.StartObject ||
            !Property(ref reader, "schema") || !reader.TryGetInt32(out int schema) || schema != 1 ||
            !Property(ref reader, "repository") || !reader.ValueTextEquals(Repository) ||
            !Property(ref reader, "generated") || !reader.TryGetInt64(out long generated) ||
            !Fresh(generated, time.GetUtcNow().ToUnixTimeSeconds()) ||
            !Property(ref reader, "count") || !reader.TryGetInt32(out int count) ||
            count is < 1 or > ReleasesPerPage * MaximumReleasePages ||
            !Property(ref reader, "releases") || reader.TokenType != JsonTokenType.StartArray || !reader.Read())
            throw new InvalidDataException("Invalid or stale update catalogue prefix.");
        if (!JsonDocument.TryParseValue(ref reader, out var first)) return null;
        using (first)
        {
            var latest = CheckRow(first.RootElement, out var target);
            return target is { CanDownload: true } ? new(generated, latest, null) : null;
        }
        static bool Property(ref Utf8JsonReader reader, string name) =>
            reader.Read() && reader.TokenType == JsonTokenType.PropertyName && reader.ValueTextEquals(name) && reader.Read();
    }

    private Catalogue ParseCatalogue(byte[] bytes)
    {
        using var document = JsonDocument.Parse(bytes, new JsonDocumentOptions { MaxDepth = 12 });
        var root = document.RootElement;
        var rows = root.Get("releases");
        long generated = ReadLong(root.Get("generated"));
        if (ReadLong(root.Get("schema")) != 1 || root.Text("repository") != Repository ||
            !Fresh(generated, time.GetUtcNow().ToUnixTimeSeconds()) || rows.ValueKind != JsonValueKind.Array ||
            rows.GetArrayLength() is < 1 or > ReleasesPerPage * MaximumReleasePages ||
            rows.GetArrayLength() != ReadLong(root.Get("count")))
            throw new InvalidDataException("Invalid or stale update catalogue.");

        var notes = new Dictionary<ReleaseAsset, byte[]>();
        ReleaseVersion? last = null;
        ReleaseVersion latest = default;
        foreach (var row in rows.EnumerateArray())
        {
            var version = CheckRow(row, out var target);
            if (last is { } higher && higher.CompareTo(version) <= 0)
                throw new InvalidDataException("Unordered catalogue.");
            if (last == null)
            {
                if (target is not { CanDownload: true }) throw new InvalidDataException("Incomplete latest release.");
                latest = version;
            }
            last = version;
            if (target?.Notes is not { IsValid: true, Size: <= ReleaseNotes.MaximumBytes } asset) continue;
            var note = root.Get("notes").Get(asset.AssetId.ToString(CultureInfo.InvariantCulture));
            if (note.ValueKind == JsonValueKind.String && note.TryGetBytesFromBase64(out var data) &&
                data.LongLength == asset.Size && Convert.ToHexStringLower(SHA256.HashData(data)) == asset.Sha256)
                notes[asset] = data;
        }
        cachedNotes = notes;
        return new(generated, latest, rows.Clone());
    }

    private static ReleaseVersion CheckRow(JsonElement row, out ReleaseUpdate? target)
    {
        string tag = row.Text("tag_name");
        long id = ReadLong(row.Get("id"));
        if (id <= 0 || !tag.StartsWith('v') || !ReleaseVersion.TryParse(tag[1..], out var version) ||
            row.Get("draft").ValueKind != JsonValueKind.False || row.Get("assets").ValueKind != JsonValueKind.Array ||
            row.Get("prerelease").ValueKind != (version.Candidate == 0 ? JsonValueKind.False : JsonValueKind.True) ||
            version == new ReleaseVersion(999, 0, 0, 0))
            throw new InvalidDataException("Invalid cached release.");
        target = ReadRelease(row, version, id, null);
        return version;
    }
}
