using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Linq;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

internal readonly record struct ReleaseVersion(int Major, int Minor, int Patch, int Candidate)
    : IComparable<ReleaseVersion>
{
    private static readonly Regex Pattern = new(
        @"\A(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-rc\.([1-9][0-9]*))?\z");

    public static bool TryParse(string text, out ReleaseVersion version)
    {
        version = default;
        Match match = Pattern.Match(text);
        int candidate = 0;
        if (!match.Success ||
            !int.TryParse(match.Groups[1].Value, out int major) ||
            !int.TryParse(match.Groups[2].Value, out int minor) ||
            !int.TryParse(match.Groups[3].Value, out int patch) ||
            (match.Groups[4].Success && !int.TryParse(match.Groups[4].Value, out candidate)))
            return false;
        version = new(major, minor, patch, candidate);
        return true;
    }

    public int CompareTo(ReleaseVersion other) =>
        (Major, Minor, Patch, Candidate == 0, Candidate)
        .CompareTo((other.Major, other.Minor, other.Patch, other.Candidate == 0, other.Candidate));

    public override string ToString() => Candidate == 0
        ? FormattableString.Invariant($"{Major}.{Minor}.{Patch}")
        : FormattableString.Invariant($"{Major}.{Minor}.{Patch}-rc.{Candidate}");
}

internal sealed record ReleaseUpdate(ReleaseVersion Version, long AssetId, long Size, string? Sha256)
{
    internal const long MaximumDownloadSize = 512L * 1024 * 1024;
    internal const string AssetNameFormat = "ArkDPS-{0}-win-x64.zip";
    internal const string LayeredAssetSuffix = "-update.zip";

    public bool CanDownload => AssetId > 0 && Size is > 0 and <= MaximumDownloadSize &&
        Sha256 is { } sha256 && IsSha256(sha256);

    internal static string AssetName(ReleaseVersion version) =>
        string.Format(CultureInfo.InvariantCulture, AssetNameFormat, version);

    internal static string LayeredAssetName(ReleaseVersion version) =>
        AssetName(version)[..^4] + LayeredAssetSuffix;

    internal bool IsLayered { get; init; }
    internal ReleaseAsset? Full { get; init; }
    internal ReleaseAsset? Layered { get; init; }
    internal ReleaseAsset? Notes { get; init; }
    internal long ReleaseId { get; init; }
    internal DateTimeOffset? Published { get; init; }
    internal string Tag => $"v{Version}";

    // Publication time is display metadata. The tag, Release and asset identities own reuse.
    internal string SourceFingerprint() => Convert.ToHexStringLower(SHA256.HashData(
        JsonSerializer.SerializeToUtf8Bytes(new { ReleaseId, Tag, AssetId, Size, Sha256, IsLayered, Full, Layered, Notes })));

    internal bool SameCandidate(ReleaseUpdate other) =>
        Version == other.Version && ReleaseId == other.ReleaseId && AssetId == other.AssetId &&
        Size == other.Size && Sha256 == other.Sha256 && IsLayered == other.IsLayered &&
        Full == other.Full && Layered == other.Layered && Notes == other.Notes;

    internal static bool IsSha256(string text)
    {
        if (text.Length != 64) return false;
        foreach (char character in text)
            if (!Uri.IsHexDigit(character)) return false;
        return true;
    }
}

internal sealed record ReleaseAsset(long AssetId, long Size, string? Sha256)
{
    public bool IsValid => AssetId > 0 && Size is > 0 and <= ReleaseUpdate.MaximumDownloadSize &&
        Sha256 is { } sha256 && ReleaseUpdate.IsSha256(sha256);
}

internal sealed record StagedUpdate(ReleaseUpdate Release, string Directory)
{
    internal string Preparation { get; init; } = "stage_cached";
    internal ReleaseNotesResult? Notes { get; init; }
}

internal sealed record UpdateNotesBinding(
    string From, string Target, string Tag, long ReleaseId, string CandidateFingerprint,
    string? Sha256, string? SidecarSha256, DateTimeOffset? TargetPublished = null,
    IReadOnlyList<PublicRelease>? PublicHistory = null)
{
    internal static UpdateNotesBinding Create(ReleaseVersion installed, StagedUpdate staged,
        IReadOnlyList<PublicRelease> publicReleases) =>
        new(installed.ToString(), staged.Release.Version.ToString(), staged.Release.Tag,
            staged.Release.ReleaseId, staged.Release.SourceFingerprint(), staged.Notes?.Sha256, staged.Release.Notes?.Sha256,
            staged.Release.Published, publicReleases.Where(release =>
                release.Version.CompareTo(installed) > 0 && release.Version.CompareTo(staged.Release.Version) < 0).ToArray());

    internal ReleaseNotesSnapshot? Replay(ReleaseUpdate target, ReleaseNotesResult verifiedNotes)
    {
        if (!ReleaseVersion.TryParse(From, out var from) || from.CompareTo(target.Version) >= 0 ||
            Target != target.Version.ToString() || Tag != target.Tag || Sha256 != verifiedNotes.Sha256)
            return null;
        return verifiedNotes.View(from, target with { Published = TargetPublished ?? target.Published }, PublicHistory ?? []);
    }
}

internal readonly record struct PublicRelease(ReleaseVersion Version, DateTimeOffset? Published, bool Withdrawn);

internal sealed record ReleaseDiscovery(IReadOnlyList<ReleaseUpdate> Releases, IReadOnlyList<PublicRelease> PublicReleases)
{
    internal bool Contains(ReleaseUpdate target) => Releases.Any(target.SameCandidate);

    internal ReleaseUpdate? Latest(IReadOnlyList<ReleaseUpdate> retired) =>
        Releases.FirstOrDefault(candidate => !retired.Any(candidate.SameCandidate));
}

internal sealed class UpdateAssetConflictException(string message) : IOException(message);
internal readonly record struct UpdateProgress(long Received, long Total);
internal sealed class UpdateRequiresManualDownloadException(string message, Exception? inner = null)
    : IOException(message, inner);

internal sealed class UpdateRateLimitException(DateTimeOffset retryAt, HttpStatusCode status)
    : HttpRequestException("GitHub 暂时限制了更新请求。", null, status)
{
    internal DateTimeOffset RetryAt { get; } = retryAt;
    internal string Hint => $"GitHub 请求已达上限，请在 {RetryAt.ToLocalTime():MM-dd HH:mm:ss} 后重试。";
}

internal sealed partial class ReleaseUpdates(HttpClient http, bool allowTestRelease = false, TimeProvider? clock = null,
    bool preferCache = false)
{
    private const string Repository = "ChildeRolando/ArkDPS";
    private const int ReleasesPerPage = 100;
    private const int MaximumReleasePages = 20;
    private static readonly HttpClient GitHub = new(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false });
    internal static readonly ReleaseUpdates Public = new(GitHub, preferCache: true);
    private static readonly Lazy<HashSet<ReleaseVersion>> Withdrawn = new(ReadWithdrawals);
    private readonly ConcurrentDictionary<ReleaseVersion, byte> observedWithdrawals = new();
    private Task<ReleaseDiscovery>? pending;
    private ReleaseVersion pendingFrom;
    private readonly TimeProvider time = clock ?? TimeProvider.System;
    private volatile UpdateRateLimitException? limit;

    // An API cooldown does not block the metadata cache or public GitHub download URLs.
    internal UpdateRateLimitException? CurrentLimit => preferCache ? null : ApiLimit;
    private UpdateRateLimitException? ApiLimit =>
        limit is { } known && known.RetryAt > time.GetUtcNow() ? known : null;

    // The release list, notes and package endpoints share the GitHub API quota.
    // A redirected attachment request uses a different host and no API quota.
    private async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
    {
        bool api = request.RequestUri!.Host == "api.github.com";
        if (api && ApiLimit is { } known)
            throw new UpdateRateLimitException(known.RetryAt, known.StatusCode!.Value);
        var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token).ConfigureAwait(false);
        if (!api || response.StatusCode is not (HttpStatusCode.Forbidden or HttpStatusCode.TooManyRequests))
            return response;
        string? Header(string name) => response.Headers.TryGetValues(name, out var values) ? values.FirstOrDefault() : null;
        var retry = response.Headers.RetryAfter;
        bool exhausted = Header("X-RateLimit-Remaining") == "0";
        if (!exhausted && retry == null && response.StatusCode == HttpStatusCode.Forbidden) return response;

        var now = time.GetUtcNow();
        var at = retry?.Date ?? now + (retry?.Delta ?? TimeSpan.Zero);
        if (exhausted && long.TryParse(Header("X-RateLimit-Reset"), NumberStyles.None, CultureInfo.InvariantCulture,
            out long reset) && reset > at.ToUnixTimeSeconds() && reset <= DateTimeOffset.MaxValue.ToUnixTimeSeconds())
            at = DateTimeOffset.FromUnixTimeSeconds(reset);
        if (at <= now) at = now.AddMinutes(1);
        var error = new UpdateRateLimitException(at, response.StatusCode);
        response.Dispose();
        limit = error;
        throw error;
    }

    private TaskCompletionSource? startupGate;
    private readonly object checkLock = new();
    public Task<ReleaseDiscovery> Check(ReleaseVersion installed, bool automatic = false)
    {
        lock (checkLock)
        {
            if (pending is { IsCompleted: false } && pendingFrom == installed)
            {
                if (!automatic) startupGate?.TrySetResult();
                return pending;
            }
            pendingFrom = installed;
            startupGate = preferCache && automatic ? new(TaskCreationOptions.RunContinuationsAsynchronously) : null;
            return pending = Discover(installed, startupGate?.Task);
        }
    }

    internal static string DownloadPage(ReleaseVersion version) =>
        $"https://github.com/{Repository}/releases/tag/v{version}";

    private static HashSet<ReleaseVersion> ReadWithdrawals()
    {
        using var stream = typeof(ReleaseUpdates).Assembly.GetManifestResourceStream("ArkDPS.PublicReleases")!;
        using var document = JsonDocument.Parse(stream);
        var versions = new HashSet<ReleaseVersion>();
        foreach (var entry in document.RootElement.GetProperty("releases").EnumerateArray())
            if (entry.Text("status") == "withdrawn" && ReleaseVersion.TryParse(entry.Text("version"), out var version))
                versions.Add(version);
        return versions;
    }

    internal bool IsWithdrawn(ReleaseVersion version) =>
        Withdrawn.Value.Contains(version) || observedWithdrawals.ContainsKey(version);

    internal void ObserveWithdrawals(ReleaseNotesResult? result)
    {
        if (result?.Notes != null)
            foreach (var note in result.Notes.History)
                if (note.Withdrawn) observedWithdrawals.TryAdd(note.Version, 0);
    }

    private async Task<JsonDocument> GitHubPage(ReleaseVersion installed, int page, CancellationToken token)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get,
            $"https://api.github.com/repos/{Repository}/releases?per_page={ReleasesPerPage}&page={page.ToString(CultureInfo.InvariantCulture)}");
        request.Headers.UserAgent.ParseAdd("ArkDPS/" + installed);
        request.Headers.Accept.ParseAdd("application/vnd.github+json");
        using var response = await SendAsync(request, token).ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
        using var stream = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
        return JsonDocument.Parse(await ReleaseNotes.ReadBounded(stream, 8 * 1024 * 1024, token).ConfigureAwait(false));
    }

    private async Task<ReleaseDiscovery> FindUpdates(ReleaseVersion installed, JsonElement? cached = null)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(8));
        var releases = new Dictionary<ReleaseVersion, ReleaseUpdate>();
        var publicReleases = new Dictionary<ReleaseVersion, PublicRelease>();
        var conflicts = new HashSet<ReleaseVersion>();
        for (int page = 1; page <= MaximumReleasePages; page++)
        {
            using var document = cached.HasValue ? null : await GitHubPage(installed, page, timeout.Token).ConfigureAwait(false);
            var rows = cached ?? document!.RootElement;
            if (rows.ValueKind != JsonValueKind.Array || (!cached.HasValue && rows.GetArrayLength() > ReleasesPerPage))
                throw new JsonException("Expected a bounded GitHub Release list.");

            foreach (JsonElement release in rows.EnumerateArray())
            {
                string tag = release.Text("tag_name");
                long releaseId = ReadLong(release.Get("id"));
                if (releaseId <= 0 || !tag.StartsWith('v') || !ReleaseVersion.TryParse(tag[1..], out var version) ||
                    release.Get("draft").ValueKind != JsonValueKind.False ||
                    release.Get("prerelease").ValueKind != (version.Candidate == 0 ? JsonValueKind.False : JsonValueKind.True) ||
                    version.CompareTo(installed) <= 0)
                    continue;
                bool testRelease = version == new ReleaseVersion(999, 0, 0, 0);
                bool withdrawn = IsWithdrawn(version);
                DateTimeOffset? published = DateTimeOffset.TryParse(release.Text("published_at"),
                    CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var date) ? date : null;
                if (!testRelease) publicReleases.TryAdd(version, new(version, published, withdrawn));
                if ((installed.Candidate == 0 && version.Candidate != 0) || withdrawn || (testRelease && !allowTestRelease))
                    continue;
                try
                {
                    if (ReadRelease(release, version, releaseId, published) is { } candidate &&
                        !releases.TryAdd(version, candidate) && !releases[version].SameCandidate(candidate))
                        conflicts.Add(version);
                }
                catch (InvalidDataException) { conflicts.Add(version); }
            }
            if (cached.HasValue || rows.GetArrayLength() < ReleasesPerPage)
                return new(releases.Values.Where(candidate => !conflicts.Contains(candidate.Version) && !IsWithdrawn(candidate.Version))
                    .OrderByDescending(candidate => candidate.Version).ToArray(), publicReleases.Values.ToArray());
        }
        // An incomplete view cannot prove that a previously seen release vanished.
        throw new InvalidDataException("未能检查完整的发行目录。");
    }

    private static ReleaseUpdate? ReadRelease(JsonElement release, ReleaseVersion version, long releaseId, DateTimeOffset? published)
    {
        if (release.Get("assets") is not { ValueKind: JsonValueKind.Array } assets) return null;
        string fullName = ReleaseUpdate.AssetName(version);
        string layeredName = ReleaseUpdate.LayeredAssetName(version);
        string notesName = ReleaseNotes.AssetName(version);
        var recognized = new Dictionary<string, ReleaseAsset>(StringComparer.Ordinal);
        foreach (var asset in assets.EnumerateArray())
        {
            if (asset.Text("state") != "uploaded") continue;
            string name = asset.Text("name");
            if (name != fullName && name != layeredName && name != notesName) continue;
            if (recognized.TryAdd(name, ReadAsset(asset))) continue;
            if (name != notesName) throw new InvalidDataException("发行包含重复的程序包资产。");
            // An ambiguous sidecar cannot prevent a verified package from updating.
            recognized[name] = new(0, 0, null);
        }

        var full = recognized.GetValueOrDefault(fullName);
        var layered = recognized.GetValueOrDefault(layeredName);
        bool isLayered = layered is { IsValid: true } || full == null;
        var primary = isLayered ? layered : full;
        if (primary == null) return null;
        return new(version, primary.AssetId, primary.Size, primary.Sha256)
        {
            IsLayered = isLayered,
            Full = full,
            Layered = layered,
            Notes = recognized.GetValueOrDefault(notesName),
            ReleaseId = releaseId,
            Published = published,
        };
    }

    internal Task<ReleaseNotesResult> ReadNotesAsync(ReleaseUpdate target, CancellationToken token) =>
        Task.Run(() => ReadNotes(target, token), token);

    private async Task<ReleaseNotesResult> ReadNotes(ReleaseUpdate target, CancellationToken token)
    {
        if (target.Notes == null)
            return new(null, null, "此发行未提供更新说明资产，区间内可能缺少内容。");
        if (target.Notes is not { IsValid: true, Size: <= ReleaseNotes.MaximumBytes } asset)
            return new(null, null, "说明资产的大小或 SHA-256 无法核实，区间内可能缺少内容。");

        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(TimeSpan.FromSeconds(8));
        try
        {
            if (cachedNotes.TryGetValue(asset, out var verified))
                return ReleaseNotes.Parse(verified, target, deadline.Token);
            using var response = await OpenAsset(target.Version, asset.AssetId, ReleaseNotes.AssetName(target.Version),
                deadline.Token).ConfigureAwait(false);
            if (response.Content.Headers.ContentLength is long declared && declared != asset.Size)
                return new(null, null, "说明资产与发行记录不一致，区间内可能缺少内容。");
            using var stream = await response.Content.ReadAsStreamAsync(deadline.Token).ConfigureAwait(false);
            byte[] bytes = await ReleaseNotes.ReadBounded(stream, (int)asset.Size, deadline.Token).ConfigureAwait(false);
            if (bytes.LongLength != asset.Size ||
                !string.Equals(Convert.ToHexStringLower(SHA256.HashData(bytes)), asset.Sha256, StringComparison.Ordinal))
                return new(null, null, "说明资产与发行记录不一致，区间内可能缺少内容。");
            return ReleaseNotes.Parse(bytes, target, deadline.Token);
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            return new(null, null, "读取更新说明超时，区间内可能缺少内容。");
        }
        catch (InvalidDataException)
        {
            token.ThrowIfCancellationRequested();
            return new(null, null, "说明资产与发行记录不一致，区间内可能缺少内容。");
        }
        catch (Exception error) when (error is HttpRequestException or IOException)
        {
            token.ThrowIfCancellationRequested();
            return new(null, null, "暂时无法从发行服务读取更新说明，区间内可能缺少内容。");
        }
    }

    private static ReleaseAsset ReadAsset(JsonElement asset)
    {
        string digest = asset.Text("digest");
        string? sha256 = digest.StartsWith("sha256:", StringComparison.Ordinal) &&
            ReleaseUpdate.IsSha256(digest[7..]) ? digest[7..].ToLowerInvariant() : null;
        return new(ReadLong(asset.Get("id")), ReadLong(asset.Get("size")), sha256);
    }

    private static long ReadLong(JsonElement value) =>
        value.ValueKind == JsonValueKind.Number && value.TryGetInt64(out long number) ? number : 0;

    public Task<StagedUpdate> StageAsync(ReleaseUpdate update, string portableRoot,
        IProgress<UpdateProgress>? progress, CancellationToken token) =>
        Task.Run(() => Stage(update, portableRoot, progress, token), token);

    private async Task<StagedUpdate> Stage(ReleaseUpdate update, string portableRoot,
        IProgress<UpdateProgress>? progress, CancellationToken token)
    {
        string bundle;
        try { bundle = UpdatePackage.BundleDirectory(portableRoot, update); }
        catch (InvalidDataException error)
        {
            throw new UpdateRequiresManualDownloadException("无法安全使用更新目录，请从发行页手动下载。", error);
        }
        string versions = Path.GetDirectoryName(bundle)!;
        UpdatePackage.CreateVersionsDirectory(portableRoot);
        string updateRoot = Path.GetDirectoryName(versions)!;
        string? installed = update.IsLayered ? InstalledBundle(portableRoot, bundle) : null;

        try
        {
            return await StageWithLease(update, bundle, versions, installed, progress, token).ConfigureAwait(false);
        }
        catch (DamagedStageException)
        {
            // Activation also takes apply.lock before stage.lock when pruning a candidate.
            using var apply = OpenLease(updateRoot, "apply.lock");
            using var stage = OpenLease(updateRoot, "stage.lock");
            token.ThrowIfCancellationRequested();
            if (Directory.Exists(bundle))
            {
                try { UpdatePackage.VerifyStaged(update, bundle, token, update.SourceFingerprint()); }
                catch (Exception error) when (IsDamagedStage(error))
                {
                    if (new PortableUpdateHost(portableRoot).IsRetainedBundle(bundle))
                        throw new UpdateRequiresManualDownloadException("正在使用或保留的版本已损坏，请从发行页手动下载。", error);
                    RequireSafeReceipt(bundle + ".receipt");
                    Directory.Move(bundle, NewStage(versions));
                }
            }
        }

        return await StageWithLease(update, bundle, versions, installed, progress, token).ConfigureAwait(false);
    }

    private static string InstalledBundle(string portableRoot, string target)
    {
        string running = Path.TrimEndingDirectorySeparator(AppContext.BaseDirectory);
        string root = Path.TrimEndingDirectorySeparator(Path.GetFullPath(portableRoot));
        if (string.Equals(running, root, StringComparison.OrdinalIgnoreCase) ||
            string.Equals(PortableUpdateHost.Find(running)?.Root, root, StringComparison.OrdinalIgnoreCase))
            return running;
        try
        {
            return new PortableUpdateHost(portableRoot).DonorBundle(target) ?? running;
        }
        catch (Exception error) when (PortableUpdateHost.IsUpdateError(error))
        {
            return running;
        }
    }

    private sealed class DamagedStageException(Exception inner) : IOException("更新缓存损坏。", inner);

    private static bool IsDamagedStage(Exception error) => error is
        InvalidDataException or JsonException or FileNotFoundException or DirectoryNotFoundException or
        UpdateRequiresManualDownloadException;

    private static void RequireSafeReceipt(string path)
    {
        try { UpdatePackage.RequirePlainFileIfPresent(path); }
        catch (InvalidDataException error)
        {
            throw new UpdateRequiresManualDownloadException("无法安全使用更新记录，请从发行页手动下载。", error);
        }
    }

    private static FileStream OpenLease(string updateRoot, string name)
    {
        string gate = Path.Combine(updateRoot, name);
        UpdatePackage.RequirePlainFileIfPresent(gate);
        return new FileStream(gate, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
    }

    private async Task<StagedUpdate> StageWithLease(ReleaseUpdate update, string bundle, string versions,
        string? installed, IProgress<UpdateProgress>? progress, CancellationToken token)
    {
        using var lease = OpenLease(Path.GetDirectoryName(versions)!, "stage.lock");
        RemoveAbandonedStages(versions);

        string receipt = bundle + ".receipt";
        if (Directory.Exists(bundle))
        {
            try { UpdatePackage.VerifyStaged(update, bundle, token, update.SourceFingerprint()); }
            catch (Exception error) when (IsDamagedStage(error)) { throw new DamagedStageException(error); }
            progress?.Report(new(update.Size, update.Size));
            return await ReadStagedNotes(update, bundle, token).ConfigureAwait(false);
        }
        RequireSafeReceipt(receipt);
        string sourceReceipt = bundle + ".source";
        RequireSafeReceipt(sourceReceipt);

        string staging = NewStage(versions);
        Directory.CreateDirectory(staging);
        try
        {
            string archive = Path.Combine(staging, "download.zip");
            string preparation = update.IsLayered ? "stage_delta" : "stage_full";
            await Download(update, archive, progress, token).ConfigureAwait(false);
            string extracted = Path.Combine(staging, "bundle");
            UpdatePackage.Extract(archive, extracted, token);
            if (update.IsLayered && !UpdatePackage.TryRestoreSharedLayer(extracted, installed, update.Version, token))
            {
                if (update.Full is not { IsValid: true } full)
                    throw new UpdateRequiresManualDownloadException(
                        "此更新需要共享运行时层，但本机没有可复用的完整版本。请从发行页手动下载。");
                token.ThrowIfCancellationRequested();
                Directory.Delete(extracted, recursive: true);
                File.Delete(archive);
                preparation = "stage_fallback";
                await Download(new(update.Version, full.AssetId, full.Size, full.Sha256), archive,
                    progress, token).ConfigureAwait(false);
                UpdatePackage.Extract(archive, extracted, token);
            }
            string manifestHash = UpdatePackage.VerifyDirectory(extracted, update.Version, token);
            string pendingReceipt = Path.Combine(staging, "verified.receipt");
            using (var file = new FileStream(pendingReceipt, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                file.Write(System.Text.Encoding.ASCII.GetBytes(UpdatePackage.ReceiptContents(update, manifestHash)));
                file.Flush(flushToDisk: true);
            }
            token.ThrowIfCancellationRequested();
            File.Move(pendingReceipt, receipt, overwrite: true);
            string pendingSource = Path.Combine(staging, "verified.source");
            File.WriteAllText(pendingSource, update.SourceFingerprint());
            File.Move(pendingSource, sourceReceipt, overwrite: true);
            Directory.Move(extracted, bundle);
            var ready = await ReadStagedNotes(update, bundle, token).ConfigureAwait(false);
            return ready with { Preparation = preparation };
        }
        finally
        {
            TryDeleteStage(staging);
        }
    }

    private static async Task<StagedUpdate> ReadStagedNotes(ReleaseUpdate update, string bundle, CancellationToken token)
    {
        var notes = await UpdatePackage.ReadVerifiedReleaseNotes(update, bundle, token).ConfigureAwait(false);
        return new(update, bundle) { Notes = notes };
    }

    private static string NewStage(string versions) => Path.Combine(versions, ".stage-" + Guid.NewGuid().ToString("N"));

    private static void RemoveAbandonedStages(string versions)
    {
        foreach (string path in Directory.EnumerateDirectories(versions, ".stage-*"))
        {
            string name = Path.GetFileName(path);
            if (name.StartsWith(".stage-", StringComparison.Ordinal) && Guid.TryParseExact(name[7..], "N", out _))
                TryDeleteStage(path);
        }
    }

    private static void TryDeleteStage(string path)
    {
        try
        {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) == 0)
                Directory.Delete(path, recursive: true);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private async Task Download(ReleaseUpdate update, string destination,
        IProgress<UpdateProgress>? progress, CancellationToken token)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromMinutes(15));
        string name = update.IsLayered ? ReleaseUpdate.LayeredAssetName(update.Version) : ReleaseUpdate.AssetName(update.Version);
        using var response = await OpenAsset(update.Version, update.AssetId, name, timeout.Token).ConfigureAwait(false);
        await Consume(response, update, destination, progress, timeout.Token).ConfigureAwait(false);
    }

    private static async Task Consume(HttpResponseMessage response, ReleaseUpdate update,
        string destination, IProgress<UpdateProgress>? progress, CancellationToken token)
    {
        if (response.Content.Headers.ContentLength is long length && length != update.Size)
            throw new UpdateAssetConflictException("更新包大小与 GitHub 记录不一致。");
        await using var source = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
        await using var file = new FileStream(destination, FileMode.CreateNew, FileAccess.Write,
            FileShare.None, 128 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        byte[] buffer = new byte[128 * 1024];
        long received = 0;
        long lastReport = Environment.TickCount64;
        progress?.Report(new(received, update.Size));
        while (true)
        {
            int count = await source.ReadAsync(buffer, token).ConfigureAwait(false);
            if (count == 0) break;
            received += count;
            if (received > update.Size)
                throw new UpdateAssetConflictException("更新包大小超过 GitHub 记录。");
            hash.AppendData(buffer, 0, count);
            await file.WriteAsync(buffer.AsMemory(0, count), token).ConfigureAwait(false);
            if (received == update.Size || Environment.TickCount64 - lastReport >= 100)
            {
                progress?.Report(new(received, update.Size));
                lastReport = Environment.TickCount64;
            }
        }
        if (received != update.Size || !string.Equals(Convert.ToHexString(hash.GetHashAndReset()),
                update.Sha256, StringComparison.OrdinalIgnoreCase))
            throw new UpdateAssetConflictException("更新包 SHA-256 校验失败。");
    }

    private async Task<HttpResponseMessage> OpenAsset(ReleaseVersion version, long assetId, string name, CancellationToken token)
    {
        if (preferCache)
        {
            // Only canonical names computed by this client. The cache cannot supply a download URL.
            var direct = new Uri($"https://github.com/{Repository}/releases/download/v{version}/{name}");
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
            deadline.CancelAfter(TimeSpan.FromSeconds(5));
            try { return await OpenGitHubAsset(version, direct, deadline.Token).ConfigureAwait(false); }
            catch (Exception error) when (!token.IsCancellationRequested &&
                error is HttpRequestException or IOException or OperationCanceledException) { }
        }
        var endpoint = new Uri($"https://api.github.com/repos/{Repository}/releases/assets/{assetId.ToString(CultureInfo.InvariantCulture)}");
        return await OpenGitHubAsset(version, endpoint, token).ConfigureAwait(false);
    }

    private async Task<HttpResponseMessage> OpenGitHubAsset(ReleaseVersion version, Uri uri, CancellationToken token)
    {
        for (int redirects = 0; redirects <= 3; redirects++)
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, uri);
            request.Headers.UserAgent.ParseAdd("ArkDPS/" + version);
            request.Headers.Accept.ParseAdd("application/octet-stream");
            var response = await SendAsync(request, token).ConfigureAwait(false);
            if (response.StatusCode == HttpStatusCode.OK) return response;
            using (response)
            {
                if (response.StatusCode is not (HttpStatusCode.MovedPermanently or HttpStatusCode.Redirect or
                    HttpStatusCode.SeeOther or HttpStatusCode.TemporaryRedirect or HttpStatusCode.PermanentRedirect))
                    throw new HttpRequestException("无法下载更新包。", null, response.StatusCode);

                if (response.Headers.Location is not Uri location ||
                    !Uri.TryCreate(uri, location, out var target) || !IsAssetRedirect(target))
                    throw new HttpRequestException("GitHub 更新包下载地址无效。");
                uri = target;
            }
        }
        throw new HttpRequestException("GitHub 更新包下载重定向次数过多。");
    }

    private static bool IsAssetRedirect(Uri target) =>
        target.Scheme == Uri.UriSchemeHttps && target.IsDefaultPort && target.UserInfo.Length == 0 &&
        target.Fragment.Length == 0 && target.Host is "release-assets.githubusercontent.com" or "objects.githubusercontent.com";
}
