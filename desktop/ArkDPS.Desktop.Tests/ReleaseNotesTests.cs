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

internal static partial class ReleaseNotesTests
{
    private const long PackageId = 60;
    private const long NotesId = 61;
    private static readonly ReleaseVersion Installed = new(1, 0, 0, 0);
    private static readonly ReleaseVersion Target = new(2, 0, 0, 0);
    private static readonly ReleaseVersion Withdrawn = new(2, 0, 0, 9);
    private static readonly ReleaseVersion Rc = new(2, 0, 0, 10);
    private static readonly ReleaseVersion OmittedStable = new(1, 8, 0, 0);
    private static readonly ReleaseVersion OmittedRc = new(1, 9, 0, 1);
    private static string Hash(byte[] data) => Convert.ToHexStringLower(SHA256.HashData(data));
    private static void Require(bool condition, string name)
    {
        if (!condition) throw new InvalidOperationException(name);
    }

    internal static void Run()
    {
        Task.Run(RunAsync).GetAwaiter().GetResult();
        var target = new ReleaseUpdate(Target, PackageId, 1, new string('a', 64));
        var result = ReleaseNotes.Parse(Notes("Verified package body.\n\nv2.0.0-rc.10\nA heading inside body.\n"), target, default);
        var window = new UpdateNotesWindow();
        try
        {
            window.Present("v1.0.0 → v2.0.0 的更新内容", result.View(Installed, target, []), "部分版本的更新说明暂不可用。", true);
            var reader = (FlowDocumentScrollViewer)window.FindName("NotesReader");
            string displayed = new TextRange(reader.Document.ContentStart, reader.Document.ContentEnd).Text;
            Require(displayed.Split("- Repeated entry.").Length == 3 &&
                displayed.IndexOf("v2.0.0-rc.10", StringComparison.Ordinal) <
                displayed.IndexOf("v2.0.0-rc.9（已撤回）", StringComparison.Ordinal) &&
                displayed.Contains("Verified package body.") && !displayed.Contains("Exclude A.") &&
                ((Button)window.FindName("RetryNotes")).Visibility == Visibility.Visible,
                "WPF reading surface keeps repeated entries, withdraw label, target body and retry");
            UpdateFixture.VerifyNotesParagraphs(reader.Document, window.PresentedSnapshot!);
            var bodies = reader.Document.Blocks.OfType<Paragraph>().Skip(window.PresentedSnapshot!.Gaps.Count).Take(4).ToArray();
            string firstBody = new TextRange(bodies[1].ContentStart, bodies[1].ContentEnd).Text;
            string secondBody = new TextRange(bodies[3].ContentStart, bodies[3].ContentEnd).Text;
            bodies[1].Inlines.Clear();
            bodies[1].Inlines.Add(new Run(secondBody));
            bodies[3].Inlines.Clear();
            bodies[3].Inlines.Add(new Run(firstBody));
            bool rejected = false;
            try { UpdateFixture.VerifyNotesParagraphs(reader.Document, window.PresentedSnapshot!); }
            catch (InvalidOperationException) { rejected = true; }
            Require(rejected, "fixture rejects bodies presented under the wrong version headings");
        }
        finally { window.Close(); }
        Console.WriteLine("PASS_RELEASE_NOTES (controlled API, cancellation, staged package, identity and headless WPF)");
    }

    private sealed class Clock : TimeProvider
    {
        internal DateTimeOffset Now = new(2026, 12, 17, 14, 11, 48, TimeSpan.Zero);
        public override DateTimeOffset GetUtcNow() => Now;
    }

    private static async Task RateLimits(string root)
    {
        var clock = new Clock();
        var service = new Service();
        using var client = new HttpClient(service);
        var updates = new ReleaseUpdates(client, clock: clock);
        var reset = clock.Now.AddSeconds(135);
        var exhausted = new HttpResponseMessage(HttpStatusCode.Forbidden);
        exhausted.Headers.Add("X-RateLimit-Remaining", "0");
        exhausted.Headers.Add("X-RateLimit-Reset", reset.ToUnixTimeSeconds().ToString());
        service.Next = exhausted;
        for (int attempt = 0; attempt < 2; attempt++)
        {
            try { await updates.Check(Installed); Require(false, "rate-limited discovery succeeded"); }
            catch (UpdateRateLimitException error)
            {
                Require(error.RetryAt == reset && error.Hint.Contains(reset.ToLocalTime().ToString("HH:mm:ss")),
                    "show local reset time");
                new PortableUpdateHost(root).LogFailure("check", Installed, error, 330);
            }
        }
        Require(service.Requests == 1, "no repeated discovery during cooldown");
        clock.Now = reset;
        await updates.Check(Installed);
        Require(service.Requests == 2 && updates.CurrentLimit == null, "discovery resumes at reset");

        service.Next = new(HttpStatusCode.Forbidden);
        try { await updates.Check(Installed); Require(false, "plain 403 succeeded"); }
        catch (HttpRequestException error)
        {
            Require(error is not UpdateRateLimitException && updates.CurrentLimit == null, "403 alone does not prove throttling");
        }

        var retry = new HttpResponseMessage(HttpStatusCode.TooManyRequests);
        retry.Headers.RetryAfter = new(TimeSpan.FromSeconds(20));
        service.Next = retry;
        var target = new ReleaseUpdate(Target, PackageId, 1, new string('a', 64));
        try { await updates.StageAsync(target, root, null, default); Require(false, "limited download succeeded"); }
        catch (UpdateRateLimitException error)
        {
            Require(error.RetryAt == reset.AddSeconds(20), "asset retry-after applied");
            new PortableUpdateHost(root).LogFailure("stage", Target, error, 19);
        }
        try { await updates.Check(Installed); Require(false, "asset cooldown not shared"); }
        catch (UpdateRateLimitException) { }
        Require(service.Requests == 4, "API request suppressed across operations");
        var host = new PortableUpdateHost(root);
        host.LogFailure("stage", Target, new UpdateAssetConflictException("private/path?token=private"), 15);
        var log = File.ReadAllText(Path.Combine(host.StateDirectory, "wpf-update.log"));
        Require(log.Contains("phase=check version=1.0.0 reason=rate_limit elapsed_ms=330 http=403") &&
            log.Contains("phase=stage version=2.0.0 reason=rate_limit elapsed_ms=19 http=429") &&
            log.Contains("reason=asset_conflict") && !log.Contains("token=private"), "local failure categories only");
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
            await RateLimits(Path.Combine(scratch, "rate-test"));
            await CacheChecks(scratch, preview, archive);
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
            var view = result.View(Installed, target, discovery.PublicReleases);
            Require(view.Versions.Select(item => item.Version).SequenceEqual([Target, Rc, Withdrawn]),
                "exclusive lower bound and public RC ordering by numeric version");
            Require(view.Versions[1].Body == view.Versions[2].Body && view.Versions[2].Withdrawn,
                "repeated body and withdrawn history retained");
            Require(view.Gaps.Any(gap => gap.Contains("v2.0.0-rc.8")) && view.Gaps.Any(gap => gap.Contains("之间")),
                "specific missing version and unverified range");
            Require(result.View(Withdrawn, target, discovery.PublicReleases).Gaps.Count == 0, "recompute and clip to selected interval");

            handler.Releases = Releases(preview, archive, settings: Settings.OmittedPublicHistory);
            var withOmissions = await updates.Check(Installed);
            Require(withOmissions.Latest([])?.SameCandidate(target) == true &&
                withOmissions.Releases.All(release => release.Version.Candidate == 0),
                "discovering omitted history keeps the stable installation channel");
            RequireOmittedPublicHistory((await updates.ReadNotesAsync(target, default))
                .View(Installed, target, withOmissions.PublicReleases));
            Require(result.View(OmittedStable, target, withOmissions.PublicReleases).Versions.All(note => note.Version != OmittedStable) &&
                result.View(Installed, target, withOmissions.PublicReleases).Versions.All(note => note.Version.CompareTo(Target) <= 0),
                "public metadata is clipped to the selected range");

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
            var unavailable = (await updates.ReadNotesAsync(target, default))
                .View(Installed, target, withOmissions.PublicReleases);
            Require(unavailable.Gaps.Any(gap => gap.Contains("发行服务")) &&
                unavailable.Gaps.Contains("v1.9.0-rc.1 缺少更新正文。"),
                "network failure shows an unknown interval and known missing versions");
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
            Require(staged.Preparation == "stage_full" &&
                (await updates.StageAsync(target, scratch, null, default)).Preparation == "stage_cached",
                "a successful download and reuse of the same package have distinct receipts");
            var latestPublicHistory = withOmissions.PublicReleases.Select(release => release.Version == OmittedRc
                ? release with { Withdrawn = true } : release).ToArray();
            var binding = UpdateNotesBinding.Create(Installed, staged, latestPublicHistory);
            Require(staged.Notes?.Notes?.TargetBody == "Package version." && staged.Notes.Sha256 == Hash(canonical) &&
                staged.Notes.Sha256 != result.Sha256 && binding.Sha256 == Hash(canonical) &&
                binding.From == Installed.ToString() && binding.Target == Target.ToString() &&
                binding.Tag == target.Tag && binding.ReleaseId == target.ReleaseId && binding.SidecarSha256 == Hash(preview),
                "verified package replaces preview and records the handoff identity");
            var beforeInstall = staged.Notes!.View(Installed, target, latestPublicHistory);
            RequireOmittedPublicHistory(beforeInstall);
            var handoffTarget = JsonSerializer.Deserialize<ReleaseUpdate>(JsonSerializer.Serialize(target))!;
            var receivedBinding = await TransferBinding(JsonSerializer.SerializeToUtf8Bytes(binding))
                ?? throw new InvalidOperationException("Update notes did not arrive through the handoff stream.");
            PortableUpdateHost.VerifyHandoffTarget(handoffTarget, staged.Directory, receivedBinding);
            string selection = Path.Combine(scratch, ".arkdps-update", "selection.json");
            File.WriteAllBytes(selection, JsonSerializer.SerializeToUtf8Bytes(new { Current = handoffTarget, Notes = receivedBinding }));
            var host = new PortableUpdateHost(scratch);
            var offlineBinding = host.ReadCommittedNotes(staged.Directory)
                ?? throw new InvalidOperationException("Committed update notes are missing.");
            var verifiedNotes = await UpdatePackage.ReadVerifiedReleaseNotes(handoffTarget, staged.Directory, default);
            var afterInstall = offlineBinding.Replay(handoffTarget, verifiedNotes);
            var committed = host.ReadUpgradeContext(staged.Directory, recoverSource: false);
            var lifecycle = new UpgradeHistory(Path.Combine(scratch, "lifecycle"));
            var durable = lifecycle.Ready(new(Target, Hash("manifest"u8.ToArray())), verifiedNotes,
                PortableLaunchKind.Activate, true, committed.Notes, committed.Target).State;
            Require(durable.Notices.Single().Snapshot.Gaps.SequenceEqual(beforeInstall.Gaps) &&
                durable.Notices.Single().Snapshot.From == Installed,
                "serialized legacy target metadata preserves the pre-install interval and all public gaps");
            Require(committed.InstallationId == null, "legacy selection needs no installation ID");
            lifecycle.Acknowledge(durable.Notices.Select(notice => notice.Id));
            string installationId = Guid.NewGuid().ToString("N");
            File.WriteAllBytes(selection, JsonSerializer.SerializeToUtf8Bytes(new
                { Current = handoffTarget, Notes = receivedBinding, InstallationId = installationId }));
            committed = host.ReadUpgradeContext(staged.Directory, recoverSource: false);
            Require(committed.InstallationId == installationId, "verified selection carries the committed installation ID");
            var reinstalled = lifecycle.Ready(durable.LastSuccess!, verifiedNotes, PortableLaunchKind.Activate, true,
                committed.Notes, committed.Target, installationId: committed.InstallationId).State;
            Require(reinstalled.Notices.Length == 2 && !reinstalled.Notices.Last().Read &&
                reinstalled.Notices.Last().Snapshot.From == Installed,
                "committed selection creates a fresh interval for a previously acknowledged target");
            Require(host.ReadUpgradeContext(scratch).InstallationId == null,
                "fallback source cannot inherit the failed target's installation ID");
            string sourceReceipt = staged.Directory + ".source";
            string originalSource = File.ReadAllText(sourceReceipt);
            File.WriteAllText(sourceReceipt, new string('0', 64));
            Require(host.ReadUpgradeContext(staged.Directory, recoverSource: false).Notes == null,
                "a binding from another candidate source cannot initialize durable upgrade notes");
            File.WriteAllText(sourceReceipt, originalSource);
            Require(afterInstall != null && afterInstall.Versions.SequenceEqual(beforeInstall.Versions) &&
                afterInstall.Gaps.SequenceEqual(beforeInstall.Gaps) && afterInstall.Sha256 == beforeInstall.Sha256,
                "offline handoff preserves the exact package view including known public gaps and withdrawal status");
            Require(offlineBinding.Replay(handoffTarget, result) == null, "handoff cannot replay different notes bytes");
            Require(offlineBinding.PublicHistory!.All(release =>
                release.Version.CompareTo(Installed) > 0 && release.Version.CompareTo(Target) < 0),
                "handoff stores only public history in the selected interval");
            Require(host.ReadCommittedNotes(scratch) == null, "a different running bundle cannot read these upgrade notes");
            File.WriteAllBytes(selection, JsonSerializer.SerializeToUtf8Bytes(new { Current = handoffTarget }));
            Require(host.ReadCommittedNotes(staged.Directory) == null, "legacy selection without notes stays readable");
            File.Delete(selection);
            var longHistory = Enumerable.Range(0, 2000).Select(index =>
                new PublicRelease(new(1, int.MaxValue, int.MaxValue - index, int.MaxValue), target.Published, true)).ToArray();
            byte[] largeBinding = JsonSerializer.SerializeToUtf8Bytes(binding with { PublicHistory = longHistory });
            Require(largeBinding.Length > 32767 &&
                (await TransferBinding(largeBinding))?.PublicHistory?.SequenceEqual(longHistory) == true,
                "the handoff stream can carry the complete public catalog beyond the Windows command line limit");
            Require(await TransferBinding([]) == null, "a legacy handoff accepts Proceed without a notes payload");
            Require(handler.Downloads == 1, "download counted");
            await updates.StageAsync(target, scratch, null, default);
            Require(handler.Downloads == 1, "same identity reuses staged bytes");
            var replacementStage = await updates.StageAsync(replacement, scratch, null, default);
            Require(handler.Downloads == 2, "changed Release identity forces stage refresh even for identical ZIP bytes");
            Require(replacementStage.Directory == staged.Directory, "identical ZIP uses the same bundle path");
            try
            {
                PortableUpdateHost.VerifyHandoffTarget(handoffTarget, staged.Directory, binding);
                throw new InvalidOperationException("The old handoff accepted a replacement Release with identical ZIP bytes.");
            }
            catch (InvalidDataException) { }
            PortableUpdateHost.VerifyHandoffTarget(handoffTarget, replacementStage.Directory,
                UpdateNotesBinding.Create(Installed, replacementStage, []));

            byte[] malformedNotes = Notes("Invalid UTF-8 marker.");
            int marker = malformedNotes.AsSpan().IndexOf("Invalid UTF-8 marker."u8);
            malformedNotes[marker] = 0xff;
            handler.Sidecar = malformedNotes;
            handler.Archive = Archive(malformedNotes);
            handler.Releases = Releases(malformedNotes, handler.Archive);
            var malformedTarget = (await updates.Check(Installed)).Latest([])!;
            Require((await updates.ReadNotesAsync(malformedTarget, default)) is { Notes: null, Problem: not null },
                "sidecar with verified invalid UTF-8 degrades to a notes gap");
            var malformedStage = await updates.StageAsync(malformedTarget, scratch, null, default);
            Require(malformedStage.Notes is { Notes: null, Problem: not null } &&
                malformedStage.Notes.Sha256 == Hash(malformedNotes),
                "manifest-verified package still stages when notes contain invalid UTF-8");
            PortableUpdateHost.VerifyHandoffTarget(malformedTarget, malformedStage.Directory,
                UpdateNotesBinding.Create(Installed, malformedStage, []));

            handler.Archive = oldArchive;
            var legacy = await updates.StageAsync(target with { Sha256 = Hash(oldArchive), Size = oldArchive.Length },
                scratch, null, default);
            Require(legacy.Notes is { Notes: null, Problem: not null }, "valid legacy package can stage without any notes");
            File.Delete(legacy.Directory + ".source");
            PortableUpdateHost.VerifyHandoffTarget(legacy.Release, legacy.Directory, null);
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

    private static async Task<UpdateNotesBinding?> TransferBinding(byte[] payload)
    {
        using var stream = new MemoryStream();
        await PortableUpdateHost.SendHandoffPayloadAsync(stream, payload, default);
        stream.Position = 0;
        return await PortableUpdateHost.ReceiveHandoffPayloadAsync(stream, payload.Length, null, default);
    }

    private static void RequireOmittedPublicHistory(ReleaseNotesSnapshot snapshot)
    {
        Require(snapshot.Versions.Select(note => note.Version).SequenceEqual([Target, Rc, Withdrawn, OmittedRc, OmittedStable]) &&
            snapshot.Versions[3].Body == null && snapshot.Versions[3].Published.HasValue &&
            snapshot.Versions[4].Body == null && snapshot.Versions[4].Published.HasValue &&
            snapshot.Gaps.Contains("v1.9.0-rc.1 缺少更新正文。") &&
            snapshot.Gaps.Contains("v1.8.0 缺少更新正文。"),
            "public stable and RC releases omitted from the artifact appear as specific gaps");
    }

    private enum Settings { Default, NewerStable, Replacement, AssetReplacement, AmbiguousNotes, WithdrawnOnly, PackageConflict, OmittedPublicHistory }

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
            Settings.OmittedPublicHistory =>
            [
                Release(latestRc, 110, Asset(latestRc, PackageId)), Release(OmittedStable, 80, Asset(OmittedStable, PackageId)),
                Release(OmittedRc, 90), Release(Rc, 99), stable,
                new { id = 91, tag_name = "v1.9.1", draft = true, prerelease = false, assets = Array.Empty<object>() },
            ],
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
        internal HttpResponseMessage? Next;
        internal int Requests;
        internal byte[] Sidecar = [];
        internal byte[] Archive = [];
        internal string Releases = "[]";
        internal bool FailSidecar;
        internal bool HoldSidecar;
        internal int Downloads;
        internal TaskCompletionSource SidecarRequested = new(TaskCreationOptions.RunContinuationsAsynchronously);

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            Requests++;
            if (Next is { } response) { Next = null; return response; }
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
