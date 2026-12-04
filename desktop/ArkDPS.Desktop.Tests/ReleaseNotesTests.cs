using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using ArkDPS.Desktop;

internal static class ReleaseNotesTests
{
    private const long PackageId = 60;
    private const long NotesId = 61;
    private static readonly ReleaseVersion Installed = new(1, 0, 0, 0);
    private static readonly ReleaseVersion Target = new(2, 0, 0, 0);
    private static readonly ReleaseVersion Withdrawn = new(2, 0, 0, 9);
    private static readonly ReleaseVersion Rc = new(2, 0, 0, 10);
    private static string Hash(byte[] data) => Convert.ToHexStringLower(SHA256.HashData(data));
    private static void Require(bool condition, string name)
    {
        if (!condition) throw new InvalidOperationException(name);
    }

    internal static void Run()
    {
        Task.Run(RunAsync).GetAwaiter().GetResult();
        var target = new ReleaseUpdate(Target, PackageId, 1, new string('a', 64));
        var result = ReleaseNotes.Parse(Notes("Verified package body."), target, default);
        var window = new UpdateNotesWindow();
        try
        {
            window.Present("v1.0.0 → v2.0.0 的更新内容", result.View(Installed, target), "部分版本的更新说明暂不可用。", true);
            var reader = (FlowDocumentScrollViewer)window.FindName("NotesReader");
            string displayed = new TextRange(reader.Document.ContentStart, reader.Document.ContentEnd).Text;
            Require(displayed.Split("- Repeated entry.").Length == 3 &&
                displayed.IndexOf("v2.0.0-rc.10", StringComparison.Ordinal) <
                displayed.IndexOf("v2.0.0-rc.9（已撤回）", StringComparison.Ordinal) &&
                displayed.Contains("Verified package body.") && !displayed.Contains("Exclude A.") &&
                ((Button)window.FindName("RetryNotes")).Visibility == Visibility.Visible,
                "WPF reading surface keeps repeated entries, withdraw label, target body and retry");
        }
        finally { window.Close(); }
        Console.WriteLine("PASS_RELEASE_NOTES (controlled API, cancellation, staged package, identity and headless WPF)");
    }

    private static async Task RunAsync()
    {
        byte[] preview = Notes("Preview version.");
        byte[] canonical = Notes("Package version.");
        byte[] archive = Archive(canonical);
        byte[] oldArchive = Archive(null);
        string scratch = Path.Combine(Path.GetTempPath(), "ArkDPS-notes-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(scratch);
        try
        {
            var handler = new Service { Sidecar = preview, Archive = archive };
            handler.Releases = Releases(preview, archive);
            using var http = new HttpClient(handler);
            var updates = new ReleaseUpdates(http);
            var discovery = await updates.Check(Installed);
            var target = discovery.Latest([]) ?? throw new InvalidOperationException("Stable release not discovered.");
            Require(target.Version == Target && target.CanDownload, "stable target channel and package digest");
            var candidate = (await updates.Check(new(2, 0, 0, 8))).Latest([]);
            Require(candidate?.Version == new ReleaseVersion(3, 0, 0, 1), "RC channel offers newer RC");

            var result = await updates.ReadNotesAsync(target, default);
            updates.ObserveWithdrawals(result);
            var view = result.View(Installed, target);
            Require(view.Versions.Select(item => item.Version).SequenceEqual([Target, Rc, Withdrawn]),
                "exclusive lower bound and public RC ordering by numeric version");
            Require(view.Versions[1].Body == view.Versions[2].Body && view.Versions[2].Withdrawn,
                "repeated body and withdrawn history retained");
            Require(view.Gaps.Any(gap => gap.Contains("v2.0.0-rc.8")) && view.Gaps.Any(gap => gap.Contains("之间")),
                "specific missing version and unverified range");
            Require(result.View(Withdrawn, target).Gaps.Count == 0, "recompute and clip to selected interval");

            handler.Releases = Releases(preview, archive, settings: Settings.NewerStable);
            var rescan = await updates.Check(Installed);
            Require(rescan.Latest([])?.Version == new ReleaseVersion(3, 0, 0, 0) && rescan.Contains(target),
                "a newer release leaves the existing target eligible");
            handler.Releases = Releases(preview, archive, settings: Settings.Replacement);
            var reissue = await updates.Check(Installed);
            var replacement = reissue.Latest([]) ?? throw new InvalidOperationException("Replacement missing.");
            Require(!reissue.Contains(target) && reissue.Latest([target]) == replacement &&
                replacement.Version == target.Version && replacement.SourceFingerprint() != target.SourceFingerprint(),
                "same-tag replacement cannot reuse old result or stage");
            handler.Releases = Releases(preview, archive, settings: Settings.AssetReplacement);
            var changedAsset = await updates.Check(Installed);
            Require(!changedAsset.Contains(target) && changedAsset.Latest([])?.ReleaseId == target.ReleaseId,
                "sidecar asset replacement retires the old identity within the same Release");
            handler.Releases = Releases(preview, archive, settings: Settings.AmbiguousNotes);
            Require((await updates.Check(Installed)).Latest([]) is { CanDownload: true, Notes.IsValid: false },
                "ambiguous sidecar must not block a valid package");
            handler.Releases = Releases(preview, archive, settings: Settings.WithdrawnOnly);
            var withdrawn = await updates.Check(new(2, 0, 0, 8));
            Require(withdrawn.Latest([]) == null && !withdrawn.Contains(target), "verified withdrawal and removal retire old target");
            handler.Releases = Releases(preview, archive, settings: Settings.PackageConflict);
            Require((await updates.Check(Installed)).Latest([]) == null, "conflicting package digests retire the tag");

            handler.FailSidecar = true;
            Require((await updates.ReadNotesAsync(target, default)).View(Installed, target).Gaps.Count != 0,
                "network failure shows an unknown interval");
            handler.FailSidecar = false;
            Require((await updates.ReadNotesAsync(target, default)).Sha256 == Hash(preview), "sidecar retries recover");
            Require((await updates.ReadNotesAsync(target with { Notes = null }, default)).Notes == null, "legacy sidecar absent");
            Require((await updates.ReadNotesAsync(target with { Notes = target.Notes! with { Sha256 = null } }, default)).Notes == null,
                "sidecar without digest cannot claim a verified source");
            handler.Sidecar = preview.Concat(new byte[] { 0 }).ToArray();
            Require((await updates.ReadNotesAsync(target, default)).Notes == null, "chunked read bound");
            handler.Sidecar = canonical;
            Require((await updates.ReadNotesAsync(target, default)).Notes == null, "sidecar conflicting digest");
            var invalid = Encoding.UTF8.GetBytes(Encoding.UTF8.GetString(preview).Replace("v2.0.0\"", "v8.0.0\""));
            Require(ReleaseNotes.Parse(invalid, target, default).Notes == null, "wrong target tag is rejected");

            handler.HoldSidecar = true;
            using var cancellation = new CancellationTokenSource(TimeSpan.FromSeconds(8));
            Task<ReleaseNotesResult> pending = updates.ReadNotesAsync(target, cancellation.Token);
            await handler.SidecarRequested.Task.WaitAsync(cancellation.Token);
            cancellation.Cancel();
            try
            {
                await pending;
                throw new InvalidOperationException("A canceled note read returned a result.");
            }
            catch (OperationCanceledException) when (pending.IsCanceled) { }
            handler.HoldSidecar = false;

            var staged = await updates.StageAsync(target, scratch, null, default);
            var binding = UpdateNotesBinding.Create(Installed, staged);
            Require(staged.Notes?.Notes?.TargetBody == "Package version." && staged.Notes.Sha256 == Hash(canonical) &&
                staged.Notes.Sha256 != result.Sha256 && binding.Sha256 == Hash(canonical) &&
                binding.From == Installed.ToString() && binding.Target == Target.ToString() &&
                binding.Tag == target.Tag && binding.ReleaseId == target.ReleaseId && binding.SidecarSha256 == Hash(preview),
                "verified package replaces preview and records the handoff identity");
            Require(handler.Downloads == 1, "download counted");
            await updates.StageAsync(target, scratch, null, default);
            Require(handler.Downloads == 1, "same identity reuses staged bytes");
            await updates.StageAsync(replacement, scratch, null, default);
            Require(handler.Downloads == 2, "changed Release identity forces stage refresh even for identical ZIP bytes");
            UpdatePackage.VerifyStaged(replacement, staged.Directory);

            handler.Archive = oldArchive;
            var legacy = await updates.StageAsync(target with { Sha256 = Hash(oldArchive), Size = oldArchive.Length },
                scratch, null, default);
            Require(legacy.Notes is { Notes: null, Problem: not null }, "valid legacy package can stage without any notes");
            try
            {
                await updates.StageAsync(target with { Sha256 = new string('a', 64), Size = oldArchive.Length },
                    scratch, null, default);
                throw new InvalidOperationException("Wrong package digest was accepted.");
            }
            catch (UpdateAssetConflictException) { }
        }
        finally { Directory.Delete(scratch, recursive: true); }
    }

    private enum Settings { Default, NewerStable, Replacement, AssetReplacement, AmbiguousNotes, WithdrawnOnly, PackageConflict }

    private static string Releases(byte[] notes, byte[] archive, Settings settings = Settings.Default)
    {
        object Asset(ReleaseVersion version, long id) => new
        {
            name = ReleaseUpdate.AssetName(version), id, size = archive.Length,
            state = "uploaded", digest = "sha256:" + Hash(archive),
        };
        object Release(ReleaseVersion version, long id, params object[] assets) => new
        {
            id, tag_name = $"v{version}", draft = false, prerelease = version.Candidate > 0,
            published_at = "2026-11-22T00:00:00Z", assets,
        };

        var latestRc = new ReleaseVersion(3, 0, 0, 1);
        var latestStable = new ReleaseVersion(3, 0, 0, 0);
        object sidecar = new
        {
            name = ReleaseNotes.AssetName(Target), id = settings == Settings.AssetReplacement ? NotesId + 100 : NotesId, size = notes.Length,
            state = "uploaded", digest = "sha256:" + Hash(notes),
        };
        object stable = Release(Target, settings == Settings.Replacement ? 800 : 100, Asset(Target, PackageId), sidecar);
        object conflicting = Release(Target, 100, Asset(Target, PackageId), new
        {
            name = ReleaseUpdate.AssetName(Target), id = PackageId, size = archive.Length,
            state = "uploaded", digest = "sha256:" + new string('d', 64),
        });
        object[] revisions = settings switch
        {
            Settings.WithdrawnOnly => [Release(Withdrawn, 88, Asset(Withdrawn, PackageId))],
            Settings.NewerStable => [Release(latestStable, 104, Asset(latestStable, PackageId)), stable],
            Settings.PackageConflict => [conflicting],
            Settings.AmbiguousNotes => [Release(Target, 100, Asset(Target, PackageId), sidecar, sidecar)],
            _ => [Release(latestRc, 110, Asset(latestRc, PackageId)), stable],
        };
        return JsonSerializer.Serialize(revisions);
    }

    private static byte[] Notes(string body)
    {
        const string evidence = "https://github.com/ChildeRolando/ArkDPS/releases";
        string head = new('c', 40);
        var same = new { tag = $"v{Installed}", version = Installed.ToString(), status = "published", body = "Exclude A.",
            evidence, head, release_id = 74, published_at = "2026-11-22T00:00:00Z" };
        var withdrawn = new { tag = $"v{Withdrawn}", version = Withdrawn.ToString(), status = "withdrawn",
            withdrawal_evidence = evidence, body = "- Repeated entry.", evidence, head, release_id = 88, published_at = "2026-11-22T00:00:00Z" };
        var rc = new { tag = $"v{Rc}", version = Rc.ToString(), status = "published", body = "- Repeated entry.",
            evidence, head, release_id = 99, published_at = "2026-11-22T00:00:00Z" };
        return JsonSerializer.SerializeToUtf8Bytes(new
        {
            schema_version = 1,
            target = new { tag = $"v{Target}", version = Target.ToString(), body, intent = "planned", head = new string('f', 40) },
            source = new { changelog_sha256 = new string('a', 64), catalog_sha256 = new string('b', 64) },
            history = new object[] { same, withdrawn, rc },
            missing = new object[] { new { version = "2.0.0-rc.8", reason = "public_history_unverified" },
                new { after_version = "1.1.0", before_version = "2.0.0-rc.8", evidence, reason = "public_history_unverified" } },
        });
    }

    private static byte[] Archive(byte[]? canonical)
    {
        var files = new Dictionary<string, byte[]>
        {
            ["ArkDPS.Desktop.exe"] = "desktop"u8.ToArray(), ["README.txt"] = "readme"u8.ToArray(),
            ["collector/desktop_bridge.py"] = "worker"u8.ToArray(), ["python/python.exe"] = "python"u8.ToArray(),
            ["licenses/LICENSE"] = "license"u8.ToArray(),
        };
        if (canonical != null) files.Add(ReleaseNotes.PackagePath, canonical);
        files.Add("metadata/release.json", JsonSerializer.SerializeToUtf8Bytes(new
        {
            format = 2, version = Target.ToString(), protocol = 1, update_protocol = UpdatePackage.Protocol,
            target_framework = "net10.0-windows", frida = "test",
            collector_sha256 = Hash(files["collector/desktop_bridge.py"]),
            files = files.ToDictionary(entry => entry.Key, entry => Hash(entry.Value)),
        }));
        using var buffer = new MemoryStream();
        using (var zip = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
            foreach (var (path, content) in files)
            {
                using var file = zip.CreateEntry("ArkDPS/" + path).Open();
                file.Write(content);
            }
        return buffer.ToArray();
    }

    private sealed class Service : HttpMessageHandler
    {
        internal byte[] Sidecar = [];
        internal byte[] Archive = [];
        internal string Releases = "[]";
        internal bool FailSidecar;
        internal bool HoldSidecar;
        internal int Downloads;
        internal TaskCompletionSource SidecarRequested = new(TaskCreationOptions.RunContinuationsAsynchronously);

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            string path = request.RequestUri!.AbsolutePath;
            if (path.EndsWith($"/assets/{NotesId}", StringComparison.Ordinal))
            {
                if (FailSidecar) return new(HttpStatusCode.ServiceUnavailable);
                if (HoldSidecar)
                {
                    SidecarRequested.TrySetResult();
                    await Task.Delay(Timeout.InfiniteTimeSpan, token);
                }
                return new(HttpStatusCode.OK)
                {
                    Content = new StreamContent(new MemoryStream(Sidecar)),
                };
            }
            if (path.EndsWith($"/assets/{PackageId}", StringComparison.Ordinal))
            {
                Downloads++;
                return new(HttpStatusCode.OK) { Content = new ByteArrayContent(Archive) };
            }
            return new(HttpStatusCode.OK) { Content = new StringContent(Releases) };
        }
    }
}
