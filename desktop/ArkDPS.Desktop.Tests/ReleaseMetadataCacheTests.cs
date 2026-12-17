using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using ArkDPS.Desktop;

internal static partial class ReleaseNotesTests
{
    private sealed class CacheHandler : HttpMessageHandler
    {
        internal required byte[] Feed;
        internal required byte[] Package;
        internal required string ReleasesJson;
        internal required byte[] Sidecar;
        internal int Probes, Full, Lists, Direct, ApiAssets;
        internal bool Offline, Busy, Limited, BlockDirect, CorruptPackage, Timeout;
        internal TaskCompletionSource? Block;
        internal TaskCompletionSource Seen = new(TaskCreationOptions.RunContinuationsAsynchronously);

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            var uri = request.RequestUri!;
            Require(request.Method == HttpMethod.Get && uri.Scheme == "https", "only HTTPS GET");
            if (uri.Host == "rolando.top")
            {
                Require(uri.PathAndQuery == "/arkdps/updates/v1.json" && request.Headers.UserAgent.ToString() == "ArkDPS",
                    "fixed metadata URL, no version or installation identity");
                bool range = request.Headers.Range != null;
                if (range) Probes++; else Full++;
                Seen.TrySetResult();
                if (Block != null) await Block.Task.WaitAsync(token);
                if (Timeout) throw new TaskCanceledException();
                if (Offline) throw new HttpRequestException();
                if (Busy) return new(HttpStatusCode.TooManyRequests);
                if (range && Feed.Length > 1024)
                {
                    Require(request.Headers.Range!.ToString() == "bytes=0-1023", "bounded initial range");
                    var content = new ByteArrayContent(Feed[..1024]);
                    content.Headers.ContentRange = new(0, 1023, Feed.Length);
                    content.Headers.ContentType = new("application/json");
                    return new(HttpStatusCode.PartialContent) { Content = content };
                }
                using var output = new MemoryStream();
                using (var gzip = new GZipStream(output, CompressionLevel.SmallestSize, true)) gzip.Write(Feed);
                var body = new ByteArrayContent(output.ToArray());
                body.Headers.ContentType = new("application/json");
                body.Headers.ContentEncoding.Add("gzip");
                return new(HttpStatusCode.OK) { Content = body };
            }
            if (uri.Host == "api.github.com" && uri.AbsolutePath == "/repos/ChildeRolando/ArkDPS/releases")
            {
                Lists++;
                if (Limited)
                {
                    var error = new HttpResponseMessage(HttpStatusCode.Forbidden);
                    error.Headers.Add("X-RateLimit-Remaining", "0");
                    error.Headers.RetryAfter = new(TimeSpan.FromMinutes(10));
                    return error;
                }
                return new(HttpStatusCode.OK) { Content = new StringContent(ReleasesJson) };
            }
            bool notes = uri.AbsolutePath.EndsWith(".json", StringComparison.Ordinal);
            if (uri.Host == "github.com")
            {
                Direct++;
                string file = notes ? ReleaseNotes.AssetName(Target) : ReleaseUpdate.AssetName(Target);
                Require(uri.PathAndQuery == $"/ChildeRolando/ArkDPS/releases/download/v{Target}/{file}",
                    "canonical GitHub download");
                if (BlockDirect) return new(HttpStatusCode.BadGateway);
            }
            else
            {
                Require(uri.Host == "api.github.com" && uri.PathAndQuery == $"/repos/ChildeRolando/ArkDPS/releases/assets/{PackageId}",
                    "only GitHub asset fallback");
                ApiAssets++;
            }
            return new(HttpStatusCode.OK) { Content = new ByteArrayContent(notes ? Sidecar :
                CorruptPackage ? new byte[Package.Length] : Package) };
        }
    }

    private static async Task CacheChecks(string scratch, byte[] preview, byte[] archive)
    {
        var clock = new Clock();
        foreach (string dir in new[] { "cache", "limited", "bad", "retry" })
            Directory.CreateDirectory(Path.Combine(scratch, dir));
        string list = Releases(preview, archive);
        byte[] Feed(long age = 0, int count = 2, string repo = "ChildeRolando/ArkDPS", bool badNote = false) =>
            JsonSerializer.SerializeToUtf8Bytes(new
            {
                schema = 1, repository = repo, generated = clock.Now.ToUnixTimeSeconds() - age, count,
                releases = JsonSerializer.Deserialize<JsonElement>(list),
                notes = new Dictionary<long, byte[]> { [NotesId] = badNote ? new byte[preview.Length] : preview },
            });
        CacheHandler Handler() => new() { Feed = Feed(), Package = archive, ReleasesJson = list, Sidecar = preview };
        var current = new ReleaseVersion(3, 0, 0, 1);
        var server = Handler();
        using var client = new HttpClient(server);
        var updates = new ReleaseUpdates(client, clock: clock, preferCache: true);
        server.Block = new(TaskCreationOptions.RunContinuationsAsynchronously);
        var startup = updates.Check(current, automatic: true);
        Require(server.Probes == 0, "startup is staggered");
        var concurrent = Enumerable.Range(0, 100).Select(_ => updates.Check(current)).ToArray();
        await server.Seen.Task.WaitAsync(TimeSpan.FromSeconds(2));
        server.Block.SetResult();
        await Task.WhenAll(concurrent);
        Require(concurrent.All(task => ReferenceEquals(task, startup)) && (await startup).Latest([]) == null,
            "manual checks release and join delayed startup");
        await updates.Check(current);
        Require(server.Probes == 1 && server.Full == 0 && server.Lists == 0, "1 KiB total while current");
        var target = (await updates.Check(Installed)).Latest([])!;
        Require(target.Version == Target && (await updates.ReadNotesAsync(target, default)).Sha256 == Hash(preview) &&
            server.Full == 1 && server.Direct == 0 && server.Lists == 0, "verified notes in cache, stable channel");
        Require((await updates.Check(new(2, 0, 0, 8))).Latest([])?.Version == current && server.Full == 1,
            "release candidate and stable channels share a fresh catalogue");
        var stage = await updates.StageAsync(target, Path.Combine(scratch, "cache"), null, default);
        Require(stage.Release.SameCandidate(target) && server.Direct == 1 && server.ApiAssets == 0, "direct GitHub package");
        server.ReleasesJson = "[]";
        Require(!(await updates.Revalidate(Installed)).Contains(target) && server.Lists == 1, "withdrawal beats cached metadata");
        server.Limited = true;
        Require((await updates.Revalidate(Installed)).Contains(target) && server.Full == 2 && server.Lists == 2,
            "recheck cache again if GitHub refuses confirmation");
        clock.Now = clock.Now.AddSeconds(61);
        await updates.Check(Installed);
        Require(server.Full == 3, "refresh after sixty seconds");

        foreach (var variant in new[] { "busy", "offline", "timeout", "expired", "future", "repository",
            "count", "invalid", "oversized" })
        {
            var fallback = Handler();
            switch (variant)
            {
                case "busy": fallback.Busy = true; break;
                case "offline": fallback.Offline = true; break;
                case "timeout": fallback.Timeout = true; break;
                case "expired": fallback.Feed = Feed(age: 601); break;
                case "future": fallback.Feed = Feed(age: -120); break;
                case "repository": fallback.Feed = Feed(repo: "another/repository"); break;
                case "count": fallback.Feed = Feed(count: 3); break;
                case "invalid": fallback.Feed = "{"u8.ToArray(); break;
                case "oversized": fallback.Feed = new byte[2 * 1024 * 1024 + 1]; break;
            }
            using var http = new HttpClient(fallback);
            var service = new ReleaseUpdates(http, clock: clock, preferCache: true);
            Require((await service.Check(Installed)).Contains(target) && fallback.Lists == 1, "API fallback " + variant);
            if (variant is "expired" or "future" or "repository" or "busy")
                Require(fallback.Full == 0, "do not request the rest of an unusable feed");
            await service.Check(Installed);
            Require(fallback.Probes == 1 && fallback.Lists == 2, "cache failure cooldown " + variant);
        }

        var throttle = Handler();
        throttle.Busy = throttle.Limited = true;
        using var limitedClient = new HttpClient(throttle);
        var limited = new ReleaseUpdates(limitedClient, clock: clock, preferCache: true);
        try { await limited.Check(Installed); Require(false, "expected throttling"); }
        catch (UpdateRateLimitException) { }
        clock.Now = clock.Now.AddMinutes(3);
        throttle.Busy = false;
        throttle.Feed = Feed(badNote: true);
        var recovered = (await limited.Check(Installed)).Latest([])!;
        Require(limited.CurrentLimit == null && recovered.SameCandidate(target) && throttle.Lists == 1, "independent cooldowns");
        Require((await limited.ReadNotesAsync(recovered, default)).Sha256 == Hash(preview) && throttle.Direct == 1,
            "reject corrupt preview and fetch verified GitHub copy");
        await limited.StageAsync(recovered, Path.Combine(scratch, "limited"), null, default);
        Require(throttle.Direct == 2 && throttle.ApiAssets == 0, "GitHub release download during API cooldown");

        var redirect = Handler();
        using var retryClient = new HttpClient(redirect);
        var retry = new ReleaseUpdates(retryClient, clock: clock, preferCache: true);
        redirect.CorruptPackage = true;
        try
        {
            await retry.StageAsync(target, Path.Combine(scratch, "bad"), null, default);
            Require(false, "corrupt package accepted");
        }
        catch (UpdateAssetConflictException) { }
        Require(redirect.ApiAssets == 0, "never retry an integrity conflict via another address");
        redirect.CorruptPackage = false;
        redirect.BlockDirect = true;
        await retry.StageAsync(target, Path.Combine(scratch, "retry"), null, default);
        Require(redirect.Direct == 2 && redirect.ApiAssets == 1, "original asset API if GitHub download URL is unavailable");
        Console.WriteLine("PASS_RELEASE_CACHE (100 joined checks, channels, fallback, cooldowns, identity, staging)");
    }
}
