using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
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
            var first = history.Ready(a, Notes(0), PortableLaunchKind.Selected, true);
            Check(first.LastSuccess == a && first.Notices is [{ CurrentVersionOnly: true, Read: false }] &&
                first.Notices[0].Snapshot.Versions.Count == 1, "first run commits identity with current-only body");
            Check(!first.Notices[0].Title.Contains("未知"), "first title does not expose internal state");
            history.Acknowledge([first.Notices[0].Id]);
            Check(UpgradeHistory.Visible(history.Ready(a, Notes(0), PortableLaunchKind.Selected, true), a, true).Length == 0,
                "closing current-only notice prevents same-version auto notification");
            var toB = history.Ready(b, Notes(1), PortableLaunchKind.Selected, true);
            string bId = toB.Notices.Last().Id;
            Check(toB.Notices.Last().Snapshot.From == a.Version && toB.LastSuccess == b,
                "manual migration reuses the durable successful baseline");
            history = new UpgradeHistory(Path.Combine(root, "runtime")); // crash before acknowledgement
            var restart = history.Ready(b, Notes(1), PortableLaunchKind.Selected, true);
            Check(restart.Notices.Length == 2 && UpgradeHistory.Visible(restart, b, true).Single().Id == bId,
                "crash restart restores unread group without inventing a new one");
            var toC = history.Ready(c, Notes(2), PortableLaunchKind.Selected, true);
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
            var downgrade = copied.Ready(a, Notes(0), PortableLaunchKind.Selected, true);
            Check(downgrade.Notices.Length == 3 && UpgradeHistory.Visible(downgrade, a, true).Length == 0,
                "downgrade never creates a success notice or displays higher notices");
            Check(copied.Ready(c, Notes(2), PortableLaunchKind.Selected, true).Notices.Length == 3,
                "return to an already recorded identity preserves its read state");

            var automatic = new UpgradeHistory(Path.Combine(root, "automatic"));
            var target = new ReleaseUpdate(c.Version, 11, 100, new string('a', 64)) { ReleaseId = 22 };
            var staged = new StagedUpdate(target, root) { Notes = Notes(2) };
            var binding = UpdateNotesBinding.Create(b.Version, staged, [new(V(1) with { Patch = 1 }, null, false)]);
            var bound = automatic.Ready(c, Notes(2), PortableLaunchKind.Activate, true, binding, target);
            Check(bound.Notices.Single().Snapshot.From == b.Version && !bound.Notices.Single().CurrentVersionOnly &&
                bound.Notices.Single().Snapshot.Gaps.Count == 1,
                "committed pre-install binding preserves source and known public gaps");
            var stale = new UpgradeHistory(Path.Combine(root, "stale-binding"));
            stale.Ready(Identity(3), Notes(3), PortableLaunchKind.Selected, true);
            var lower = stale.Ready(c, Notes(2), PortableLaunchKind.Selected, true, binding, target);
            Check(lower.Notices.Length == 1 && UpgradeHistory.Visible(lower, c, true).Length == 0,
                "stale selection binding cannot turn a downgrade into a successful upgrade");
            var reissued = new SuccessfulRelease(c.Version, new string('9', 64));
            Check(automatic.Ready(reissued, Notes(2), PortableLaunchKind.Selected, true, binding, target).Notices.Length == 1 &&
                UpgradeHistory.Visible(automatic.Read(), reissued, true).Length == 0,
                "same-version reissue does not replay another manifest's success notice");
            var legacy = new UpgradeHistory(Path.Combine(root, "legacy"));
            Check(legacy.Ready(c, Notes(2), PortableLaunchKind.Activate, true, verifiedPrevious: a.Version)
                .Notices.Single().Snapshot.Versions.Count == 2, "legacy verified source uses cumulative notes with repeats");
            var fallback = new UpgradeHistory(Path.Combine(root, "fallback"));
            Check(fallback.Ready(c, Notes(2), PortableLaunchKind.Activate, true).Notices.Single().CurrentVersionOnly,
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
            Check(atomic.Ready(c, Notes(2), PortableLaunchKind.Selected, true).Notices.Last().Snapshot.From == a.Version,
                "restart after failed replace retains the original upgrade interval");
            File.WriteAllText(Path.Combine(migrated, UpgradeHistory.FileName), "{broken");
            rejected = false;
            try { copied.Ready(c, Notes(2), PortableLaunchKind.Selected, true); }
            catch (JsonException) { rejected = true; }
            Check(rejected && File.ReadAllText(Path.Combine(migrated, UpgradeHistory.FileName)) == "{broken",
                "corrupt journal is preserved rather than silently resetting unread data");
            CheckLegacyRoot(root, a, c);
            Console.WriteLine($"Upgrade history: {passed} checks passed");
        }
        finally { Directory.Delete(root, recursive: true); }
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
