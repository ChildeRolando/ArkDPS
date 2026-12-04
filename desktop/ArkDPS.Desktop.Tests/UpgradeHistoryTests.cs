using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading;
using ArkDPS.Desktop;

internal static class UpgradeHistoryTests
{
    private static int passed;
    private static void Check(bool condition, string name)
    {
        if (!condition) throw new InvalidOperationException("Upgrade history: " + name);
        passed++;
    }
    private static ReleaseVersion V(int number) => new(1, number, 0, 0);
    private static SuccessfulRelease Identity(int version) => new(V(version), new string((char)('a' + version), 64));
    private static ReleaseNotesResult Notes(int version) => new(new("Repeated entry.",
        Enumerable.Range(0, version).Select(n => new ReleaseNote(V(n), null, false, "Repeated entry.")).ToArray(), []),
        new string('f', 64), null);

    internal static void Run()
    {
        string root = Path.Combine(Path.GetTempPath(), "ArkDPS-upgrade-history-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        try
        {
            var a = Identity(0); var b = Identity(1); var c = Identity(2);
            var history = new UpgradeHistory(Path.Combine(root, "runtime"));
            history.Ready(a, Notes(0), PortableLaunchKind.Probe, true);
            history.Ready(a, Notes(0), PortableLaunchKind.Recover, true);
            history.Ready(a, Notes(0), PortableLaunchKind.Activate, false);
            Check(!File.Exists(Path.Combine(root, "runtime", UpgradeHistory.FileName)), "pre-readiness does not persist");
            var first = history.Ready(a, Notes(0), PortableLaunchKind.Selected, true).State;
            Check(first.LastSuccess == a && first.Notices is [{ CurrentVersionOnly: true, Read: false }] &&
                first.Notices[0].Snapshot.Versions.Count == 1, "first run commits identity with current-only body");
            Check(!first.Notices[0].Title.Contains("未知"), "first title does not expose internal state");
            history.Acknowledge([first.Notices[0].Id]);
            Check(UpgradeHistory.Visible(history.Ready(a, Notes(0), PortableLaunchKind.Selected, true).State, a, true).Length == 0,
                "closing current-only notice prevents same-version auto notification");
            var toB = history.Ready(b, Notes(1), PortableLaunchKind.Selected, true).State;
            string bId = toB.Notices.Last().Id;
            Check(toB.Notices.Last().Snapshot.From == a.Version && toB.LastSuccess == b,
                "manual migration reuses the durable successful baseline");
            history = new UpgradeHistory(Path.Combine(root, "runtime")); // crash before acknowledgement
            var restart = history.Ready(b, Notes(1), PortableLaunchKind.Selected, true).State;
            Check(restart.Notices.Length == 2 && UpgradeHistory.Visible(restart, b, true).Single().Id == bId,
                "crash restart restores unread group without inventing a new one");
            var toC = history.Ready(c, Notes(2), PortableLaunchKind.Selected, true).State;
            var current = toC.Notices.Last();
            Check(current.Snapshot.From == b.Version && current.Snapshot.Target == c.Version &&
                toC.Notices.Single(n => n.Id == bId).Snapshot.From == a.Version,
                "A-B and B-C are separate intervals");
            history.Acknowledge([current.Id]);
            Check(UpgradeHistory.Visible(history.Read(), c, true).Single().Id == bId,
                "only the actually presented group becomes read");
            Check(UpgradeHistory.Visible(history.Read(), c, false).First().Id == current.Id,
                "offline settings defaults to the saved current interval even when read");
            // No references to a bundle survive in the journal: delete all source content.
            string migrated = Path.Combine(root, "migrated");
            Directory.CreateDirectory(migrated);
            File.Copy(Path.Combine(root, "runtime", UpgradeHistory.FileName), Path.Combine(migrated, UpgradeHistory.FileName));
            var copied = new UpgradeHistory(migrated);
            Check(copied.Read().Notices.Last().Snapshot.Versions.Single().Body == "Repeated entry.",
                "runtime migration and pruned source directories retain the full offline body");
            byte[] beforeRecover = File.ReadAllBytes(Path.Combine(migrated, UpgradeHistory.FileName));
            copied.Ready(b, Notes(1), PortableLaunchKind.Recover, true);
            Check(beforeRecover.SequenceEqual(File.ReadAllBytes(Path.Combine(migrated, UpgradeHistory.FileName))),
                "failed rollback recovery leaves successful state and read flags byte-for-byte unchanged");
            var downgrade = copied.Ready(a, Notes(0), PortableLaunchKind.Selected, true).State;
            Check(downgrade.Notices.Length == 3 && UpgradeHistory.Visible(downgrade, a, true).Length == 0,
                "downgrade never creates a success notice or displays higher notices");
            Check(copied.Ready(c, Notes(2), PortableLaunchKind.Selected, true).State.Notices.Length == 4,
                "a new upgrade after downgrade creates a distinct unread group");

            var automatic = new UpgradeHistory(Path.Combine(root, "automatic"));
            var target = new ReleaseUpdate(c.Version, 11, 100, new string('a', 64)) { ReleaseId = 22 };
            var staged = new StagedUpdate(target, root) { Notes = Notes(2) };
            var binding = UpdateNotesBinding.Create(b.Version, staged, [new(V(1) with { Patch = 1 }, null, false)]);
            var bound = automatic.Ready(c, Notes(2), PortableLaunchKind.Activate, true, binding, target).State;
            Check(bound.Notices.Single().Snapshot.From == b.Version && !bound.Notices.Single().CurrentVersionOnly &&
                bound.Notices.Single().Snapshot.Gaps.Count == 1,
                "committed pre-install binding preserves source and known public gaps");
            var stale = new UpgradeHistory(Path.Combine(root, "stale-binding"));
            stale.Ready(Identity(3), Notes(3), PortableLaunchKind.Selected, true);
            var lower = stale.Ready(c, Notes(2), PortableLaunchKind.Selected, true, binding, target).State;
            Check(lower.Notices.Length == 1 && UpgradeHistory.Visible(lower, c, true).Length == 0,
                "stale selection binding cannot turn a downgrade into a successful upgrade");
            var reissued = new SuccessfulRelease(c.Version, new string('9', 64));
            Check(automatic.Ready(reissued, Notes(2), PortableLaunchKind.Selected, true, binding, target).State.Notices.Length == 1 &&
                UpgradeHistory.Visible(automatic.Read(), reissued, true).Length == 0,
                "same-version reissue does not replay another manifest's success notice");
            var legacy = new UpgradeHistory(Path.Combine(root, "legacy"));
            Check(legacy.Ready(c, Notes(2), PortableLaunchKind.Activate, true, verifiedPrevious: a.Version).State
                .Notices.Single().Snapshot.Versions.Count == 2, "legacy verified source uses cumulative notes with repeats");
            var fallback = new UpgradeHistory(Path.Combine(root, "fallback"));
            Check(fallback.Ready(c, Notes(2), PortableLaunchKind.Activate, true).State.Notices.Single().CurrentVersionOnly,
                "legacy parent requires no new receipt and falls back without source evidence");

            // Force a failure at the atomic replace, after the new snapshot was serialized and flushed.
            string blocked = Path.Combine(root, "blocked");
            var atomic = new UpgradeHistory(blocked);
            atomic.Ready(a, Notes(0), PortableLaunchKind.Selected, true);
            string atomicFile = Path.Combine(blocked, UpgradeHistory.FileName);
            byte[] beforeWrite = File.ReadAllBytes(atomicFile);
            bool rejected = false;
            using (var lease = new FileStream(atomicFile, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                try { atomic.Ready(c, Notes(2), PortableLaunchKind.Selected, true); }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException) { rejected = true; }
            }
            Check(rejected && File.ReadAllBytes(atomicFile).SequenceEqual(beforeWrite) &&
                !Directory.GetFiles(blocked, "*.tmp").Any(), "failed atomic replace preserves the old baseline and unread group");
            Check(atomic.Ready(c, Notes(2), PortableLaunchKind.Selected, true).State.Notices.Last().Snapshot.From == a.Version,
                "restart after failed replace retains the original upgrade interval");
            File.WriteAllText(Path.Combine(migrated, UpgradeHistory.FileName), "{broken");
            rejected = false;
            try { copied.Ready(c, Notes(2), PortableLaunchKind.Selected, true); }
            catch (JsonException) { rejected = true; }
            Check(rejected && File.ReadAllText(Path.Combine(migrated, UpgradeHistory.FileName)) == "{broken",
                "corrupt journal is preserved rather than silently resetting unread data");
            CheckLegacyRoot(root, a, c);
            CheckReinstall(root);
            CheckDowngradeAcknowledgement(root);
            CheckRecoveryReinstall(root);
            CheckConcurrentAcknowledgements(root);
            CheckOversizedNotes(root);
            CheckNoticeGrouping();
            Console.WriteLine($"Upgrade history: {passed} checks passed");
        }
        finally { Directory.Delete(root, recursive: true); }
    }

    private static void CheckNoticeGrouping()
    {
        var release = Identity(2);
        var earlier = new UpgradeNotice("earlier", release, Notes(2).View(V(0), new(V(2), 0, 0, null), []), false);
        var current = new UpgradeNotice("current", release, Notes(2).View(V(1), new(V(2), 0, 0, null), []), false);
        var state = new UpgradeHistoryState(1, release, [earlier, current]);
        var window = new UpdateNotesWindow(); // Construct controls only; no Show/input.
        try
        {
            window.PresentNotices(UpgradeHistory.Visible(state, release, false), UpgradeHistory.CurrentNoticeId(state, release));
            Check(((string)window.NoticeGroups.Items[0]).StartsWith("本次更新") &&
                ((string)window.NoticeGroups.Items[1]).StartsWith("此前未读"),
                "same-target notices are labelled by the installation's notice ID");
            Check(window.RangeTitle.Text.Contains("v1.1.0 → v1.2.0"), "the reader defaults to this installation's interval");
        }
        finally { window.Close(); }
    }

    internal static void RunRegression(string name)
    {
        string root = Path.Combine(Path.GetTempPath(), "ArkDPS-upgrade-regression-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        try
        {
            switch (name)
            {
                case "reinstall": CheckReinstall(root); break;
                case "downgrade": CheckDowngradeAcknowledgement(root); break;
                case "recovery-reinstall": CheckRecoveryReinstall(root); break;
                case "concurrent": CheckConcurrentAcknowledgements(root); break;
                case "oversized": CheckOversizedNotes(root); break;
                default: throw new ArgumentException("Unknown upgrade regression: " + name);
            }
            Console.WriteLine($"Upgrade regression {name}: {passed} checks passed");
        }
        finally { Directory.Delete(root, recursive: true); }
    }

    private static void CheckReinstall(string root)
    {
        foreach (bool read in new[] { false, true })
        {
            var history = new UpgradeHistory(Path.Combine(root, "reinstall-" + read));
            var a = Identity(0); var b = Identity(1); var c = Identity(2);
            history.Ready(a, Notes(0), PortableLaunchKind.Selected, true);
            history.Acknowledge(history.Read().Notices.Select(n => n.Id));
            var old = history.Ready(c, Notes(2), PortableLaunchKind.Selected, true).State.Notices.Last();
            if (read) history.Acknowledge([old.Id]);
            history.Ready(b, Notes(1), PortableLaunchKind.Selected, true);
            var target = new ReleaseUpdate(c.Version, 11, 100, new string('a', 64));
            var binding = UpdateNotesBinding.Create(b.Version, new StagedUpdate(target, root) { Notes = Notes(2) }, []);
            var state = history.Ready(c, Notes(2), PortableLaunchKind.Activate, true, binding, target).State;
            var current = state.Notices.Last();
            Check(current.Id != old.Id && current.Snapshot.From == b.Version && !current.Read &&
                state.Notices.Single(n => n.Id == old.Id).Snapshot.From == a.Version,
                "reinstall uses this installation's interval and preserves the older group (read=" + read + ")");
            var visible = UpgradeHistory.Visible(state, c, false);
            Check(visible.First().Id == current.Id && visible.Any(n => n.Id == old.Id) == !read,
                "offline settings selects the latest installation and only retains older unread groups");
            Check(history.Ready(c, Notes(2), PortableLaunchKind.Selected, true).State.Notices.Length == state.Notices.Length,
                "same-version restart reuses the latest installation");
        }
    }

    private static void CheckDowngradeAcknowledgement(string root)
    {
        var history = new UpgradeHistory(Path.Combine(root, "downgrade-unread"));
        var a = Identity(0); var b = Identity(1); var c = Identity(2);
        history.Ready(a, Notes(0), PortableLaunchKind.Selected, true);
        history.Acknowledge(history.Read().Notices.Select(n => n.Id));
        var unread = history.Ready(b, Notes(1), PortableLaunchKind.Selected, true).State.Notices.Last();
        history.Ready(c, Notes(2), PortableLaunchKind.Selected, true);
        var ready = history.Ready(b, Notes(1), PortableLaunchKind.Selected, true);
        Check(!ready.CanAcknowledge, "downgrade session cannot acknowledge even its running target's unread notice");
        Check(ready.State.LastSuccess == b && ready.State.Notices.Length == 3,
            "manual downgrade records the actual baseline without inventing an upgrade notice");
        var visible = UpgradeHistory.Visible(ready.State, b, false);
        Check(visible.Single().Id == unread.Id, "downgrade settings can still reopen the saved lower notice");
        if (ready.CanAcknowledge) history.Acknowledge(visible.Select(n => n.Id));
        Check(!history.Read().Notices.Single(n => n.Id == unread.Id).Read,
            "closing presented notes in a downgrade session preserves unread state");
        Check(history.Ready(c, Notes(2), PortableLaunchKind.Selected, true).State.Notices.Last().Snapshot.From == b.Version,
            "upgrade after a manual downgrade uses the actual lower baseline");
    }

    private static void CheckRecoveryReinstall(string root)
    {
        foreach (bool read in new[] { false, true })
        {
            string directory = Path.Combine(root, "recovery-reinstall-" + read);
            var history = new UpgradeHistory(directory);
            var b = Identity(1); var c = Identity(2);
            var target = new ReleaseUpdate(c.Version, 11, 100, new string('a', 64));
            var binding = UpdateNotesBinding.Create(b.Version, new StagedUpdate(target, root) { Notes = Notes(2) }, []);
            history.Ready(b, Notes(1), PortableLaunchKind.Selected, true);
            history.Acknowledge(history.Read().Notices.Select(n => n.Id));
            var old = history.Ready(c, Notes(2), PortableLaunchKind.Activate, true, binding, target,
                installationId: new string('1', 32)).State.Notices.Last();
            if (read) history.Acknowledge([old.Id]);
            byte[] before = File.ReadAllBytes(Path.Combine(directory, UpgradeHistory.FileName));
            var recovered = history.Ready(b, Notes(1), PortableLaunchKind.Recover, true);
            Check(!recovered.CanAcknowledge && recovered.State.LastSuccess == c &&
                before.SequenceEqual(File.ReadAllBytes(Path.Combine(directory, UpgradeHistory.FileName))),
                "recovery preserves higher successful identity and read flags");
            history.Ready(c, Notes(2), PortableLaunchKind.Probe, true, binding, target, installationId: new string('2', 32));
            history.Ready(c, Notes(2), PortableLaunchKind.Activate, false, binding, target, installationId: new string('2', 32));
            Check(before.SequenceEqual(File.ReadAllBytes(Path.Combine(directory, UpgradeHistory.FileName))),
                "probe and incomplete activation do not consume the new installation");
            bool rejected = false;
            using (var lease = new FileStream(Path.Combine(directory, UpgradeHistory.FileName), FileMode.Open,
                FileAccess.Read, FileShare.Read))
            {
                try { history.Ready(c, Notes(2), PortableLaunchKind.Activate, true, binding, target,
                    installationId: new string('2', 32)); }
                catch (Exception error) when (error is IOException or UnauthorizedAccessException) { rejected = true; }
            }
            Check(rejected && before.SequenceEqual(File.ReadAllBytes(Path.Combine(directory, UpgradeHistory.FileName))),
                "failed atomic commit cannot consume the installation ID or discard its unread interval");
            // Selected also covers a crash after Proceed but before the history's atomic commit.
            var ready = history.Ready(c, Notes(2), PortableLaunchKind.Selected, true, binding, target,
                installationId: new string('2', 32));
            var current = ready.State.Notices.Last();
            Check(current.Id != old.Id && current.Snapshot.From == b.Version && !current.Read,
                "reinstall after recovery creates the actual bound interval despite identical LastSuccess (read=" + read + ")");
            Check(ready.State.Notices.Single(n => n.Id == old.Id).Read == read &&
                UpgradeHistory.Visible(ready.State, c, true).Length == (read ? 1 : 2),
                "new installation preserves the older group's independent read state");
            history = new UpgradeHistory(directory);
            Check(history.Ready(c, Notes(2), PortableLaunchKind.Selected, true, binding, target,
                installationId: new string('2', 32)).State.Notices.Length == ready.State.Notices.Length,
                "restart deduplicates the same committed installation after reopening the journal");
        }
    }

    // Separate processes share a runtime, with large offline bodies to exercise overlapping read/modify/write.
    private static void CheckConcurrentAcknowledgements(string root)
    {
        string directory = Path.Combine(root, "concurrent");
        Directory.CreateDirectory(directory);
        var release = Identity(1);
        var snapshot = new ReleaseNotesSnapshot(V(0), V(1), [new(V(1), null, false, new string('x', 32768))], [], null);
        var notices = Enumerable.Range(0, 24).Select(n => new UpgradeNotice(n.ToString(), release, snapshot, false)).ToArray();
        File.WriteAllBytes(Path.Combine(directory, UpgradeHistory.FileName),
            JsonSerializer.SerializeToUtf8Bytes(new UpgradeHistoryState(1, release, notices)));
        string signal = Path.Combine(directory, "start");
        Process Start(int index)
        {
            var start = new ProcessStartInfo(Environment.ProcessPath!) { UseShellExecute = false };
            if (string.Equals(Path.GetFileNameWithoutExtension(Environment.ProcessPath), "dotnet", StringComparison.OrdinalIgnoreCase))
                start.ArgumentList.Add(typeof(UpgradeHistoryTests).Assembly.Location);
            foreach (string argument in new[] { "--upgrade-history-ack", directory, signal, index.ToString() })
                start.ArgumentList.Add(argument);
            return Process.Start(start)!;
        }
        using var left = Start(0);
        using var right = Start(1);
        try
        {
            Check(SpinWait.SpinUntil(() => File.Exists(signal + ".0") && File.Exists(signal + ".1"), 10000),
                "both acknowledgement processes reach the gate");
            File.WriteAllText(signal, "go");
            Check(left.WaitForExit(20000) && right.WaitForExit(20000) && left.ExitCode == 0 && right.ExitCode == 0,
                "both acknowledgement processes complete normally");
            Check(new UpgradeHistory(directory).Read().Notices.All(n => n.Read),
                "concurrent processes retain every presented group's acknowledgement");
        }
        finally
        {
            foreach (var process in new[] { left, right })
                if (!process.HasExited) { process.Kill(); process.WaitForExit(); }
        }
    }

    internal static void AcknowledgeChild(string directory, string signal, int index)
    {
        var history = new UpgradeHistory(directory);
        var ids = history.Read().Notices.Where((_, n) => n % 2 == index).Select(n => n.Id).ToArray();
        File.WriteAllText(signal + "." + index, "ready");
        if (!SpinWait.SpinUntil(() => File.Exists(signal), 10000)) throw new TimeoutException("Acknowledgement gate");
        foreach (string id in ids) history.Acknowledge([id]);
    }

    private static void CheckOversizedNotes(string root)
    {
        string bundle = Path.Combine(root, "oversized-bundle");
        Directory.CreateDirectory(Path.Combine(bundle, "metadata"));
        Directory.CreateDirectory(Path.Combine(bundle, "collector"));
        byte[] bytes = Enumerable.Repeat((byte)' ', ReleaseNotes.MaximumBytes + 1).ToArray();
        File.WriteAllBytes(Path.Combine(bundle, "collector", "release-notes.json"), bytes);
        File.WriteAllBytes(Path.Combine(bundle, "metadata", "release.json"), JsonSerializer.SerializeToUtf8Bytes(new
        {
            version = V(2).ToString(),
            files = new System.Collections.Generic.Dictionary<string, string>
            {
                [ReleaseNotes.PackagePath] = Convert.ToHexStringLower(SHA256.HashData(bytes)),
            },
        }));
        var history = new UpgradeHistory(Path.Combine(root, "oversized-history"));
        var earlier = history.Ready(Identity(0), Notes(0), PortableLaunchKind.Selected, true).State.Notices.Single();
        var package = UpgradeHistory.ReadPackage(bundle, V(2)).GetAwaiter().GetResult();
        Check(package.Notes.Notes == null && package.Notes.Problem != null, "digest-matched oversized body becomes a notes gap");
        var ready = history.Ready(package.Identity, package.Notes, PortableLaunchKind.Selected, true).State;
        Check(ready.LastSuccess == package.Identity && ready.Notices.Last().Snapshot.Gaps.Count > 0,
            "oversized notes do not prevent the ready identity from being saved");
        Check(UpgradeHistory.Visible(history.Read(), package.Identity, false).Single(n => n.Id == earlier.Id)
            .Snapshot.Versions.Single().Body == "Repeated entry.", "oversized current body leaves previous offline content readable");
    }

    private static void CheckLegacyRoot(string scratch, SuccessfulRelease old, SuccessfulRelease current)
    {
        string root = Path.Combine(scratch, "legacy-root");
        WriteBundle(root, old.Version);
        var target = new ReleaseUpdate(current.Version, 11, 100, new string('a', 64));
        string running = UpdatePackage.BundleDirectory(root, target);
        WriteBundle(running, current.Version);
        string manifest = Path.Combine(running, "metadata", "release.json");
        File.WriteAllText(running + ".receipt", UpdatePackage.ReceiptContents(target,
            Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(manifest)))));
        string selection = Path.Combine(root, ".arkdps-update", "selection.json");
        File.WriteAllBytes(selection, JsonSerializer.SerializeToUtf8Bytes(new { Current = target, Previous = (object?)null }));
        var host = new PortableUpdateHost(root);
        Check(host.ReadUpgradeContext(running) is { Target: not null, Notes: null, Previous: var previous } &&
            previous == old.Version, "old parent Previous=null recovers a fully verified root identity");
        Check(host.ReadUpgradeContext(running + Path.DirectorySeparatorChar).Previous == old.Version,
            "AppContext trailing directory separator resolves the sibling receipt");
        File.AppendAllText(Path.Combine(root, "ArkDPS.Desktop.exe"), "tamper");
        Check(host.ReadUpgradeContext(running).Previous == null, "unverifiable root identity cannot become the baseline");
        host.ReadUpgradeContext(root);
        Check(host.RecoveringSelection, "old launcher Selected fallback is identified from the committed selection");
    }

    private static void WriteBundle(string root, ReleaseVersion version)
    {
        var files = new[] { "ArkDPS.Desktop.exe", "README.txt", "collector/desktop_bridge.py", "python/python.exe", "licenses/LICENSE" };
        var hashes = files.ToDictionary(name => name, name =>
        {
            string path = Path.Combine(root, name.Replace('/', Path.DirectorySeparatorChar));
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllText(path, name);
            return Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(path)));
        });
        Directory.CreateDirectory(Path.Combine(root, "metadata"));
        File.WriteAllBytes(Path.Combine(root, "metadata", "release.json"), JsonSerializer.SerializeToUtf8Bytes(new
        {
            format = 2, version = version.ToString(), protocol = 1, update_protocol = 1, frida = "test",
            target_framework = "net10.0-windows", collector_sha256 = hashes["collector/desktop_bridge.py"], files = hashes,
        }));
    }
}
