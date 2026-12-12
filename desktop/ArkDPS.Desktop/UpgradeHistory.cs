using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

internal sealed record SuccessfulRelease(ReleaseVersion Version, string ManifestSha256);
internal sealed record UpgradeNotice(string Id, SuccessfulRelease Release, ReleaseNotesSnapshot Snapshot,
    bool CurrentVersionOnly, bool Read = false)
{
    internal string Title => CurrentVersionOnly ? $"v{Release.Version} 的更新内容"
        : $"v{Snapshot.From} → v{Snapshot.Target} 的更新内容";
}
internal sealed record UpgradeHistoryState(int Schema, SuccessfulRelease? LastSuccess, UpgradeNotice[] Notices,
    string? LastInstallationId = null);
internal sealed record UpgradeHistoryReadiness(UpgradeHistoryState State, bool CanAcknowledge);

/// <summary>The updater owns this journal, independently of settings, statistics and prunable bundles.</summary>
internal sealed class UpgradeHistory(string stateDirectory)
{
    internal const string FileName = "upgrade-history.json";
    private string StateFile => Path.Combine(stateDirectory, FileName);

    // Atomic replacement protects readers from partial files; the runtime lock also prevents lost updates.
    private T Locked<T>(Func<T> operation)
    {
        string path = Path.TrimEndingDirectorySeparator(Path.GetFullPath(stateDirectory)).ToUpperInvariant();
        string key = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(path)));
        using var mutex = new Mutex(false, "ArkDPS.UpgradeHistory." + key);
        bool acquired;
        try { acquired = mutex.WaitOne(TimeSpan.FromSeconds(10)); }
        catch (AbandonedMutexException) { acquired = true; }
        if (!acquired) throw new IOException("升级说明记录正在被另一进程更新。");
        try { return operation(); }
        finally { mutex.ReleaseMutex(); }
    }

    internal UpgradeHistoryState Read() => Locked(ReadState);

    private UpgradeHistoryState ReadState()
    {
        UpdatePackage.RequirePlainFileIfPresent(StateFile);
        try
        {
            var state = JsonSerializer.Deserialize<UpgradeHistoryState>(File.ReadAllBytes(StateFile));
            if (state is not { Schema: 1, Notices: not null } ||
                state.LastInstallationId != null && !Guid.TryParseExact(state.LastInstallationId, "N", out _) ||
                state.LastSuccess is { } last && !ValidIdentity(last) ||
                state.Notices.Any(n => n == null || n.Snapshot == null || n.Release == null ||
                    string.IsNullOrWhiteSpace(n.Id) || !ValidIdentity(n.Release) || n.Snapshot.Target != n.Release.Version ||
                    n.Snapshot.Versions == null || n.Snapshot.Gaps == null ||
                    n.Snapshot.Versions.Any(note => note == null) ||
                    (n.CurrentVersionOnly ? n.Snapshot.From != n.Snapshot.Target
                        : n.Snapshot.From.CompareTo(n.Snapshot.Target) >= 0)) ||
                state.Notices.Select(n => n.Id).Distinct().Count() != state.Notices.Length)
                throw new InvalidDataException("升级说明记录无效。");
            return state;
        }
        catch (FileNotFoundException) { return new(1, null, []); }
        catch (DirectoryNotFoundException) { return new(1, null, []); }
    }

    private static bool ValidIdentity(SuccessfulRelease release) =>
        release.ManifestSha256 is { } digest && ReleaseUpdate.IsSha256(digest) &&
        release.Version.Major >= 0 && release.Version.Minor >= 0 && release.Version.Patch >= 0 && release.Version.Candidate >= 0;

    // Call only after UI, hello, first snapshot and (for activation) the existing Proceed transaction.
    internal UpgradeHistoryReadiness Ready(SuccessfulRelease running, ReleaseNotesResult notes,
        PortableLaunchKind kind, bool startupReady, UpdateNotesBinding? binding = null,
        ReleaseUpdate? committed = null, ReleaseVersion? verifiedPrevious = null, string? installationId = null)
        => Locked<UpgradeHistoryReadiness>(() =>
    {
        var state = ReadState();
        if (!startupReady || kind is PortableLaunchKind.Probe or PortableLaunchKind.Recover) return new(state, false);
        // Decide session permissions before a manual downgrade advances the successful baseline.
        bool canAcknowledge = state.LastSuccess is not { } last || last.Version.CompareTo(running.Version) <= 0;
        string? transaction = committed?.Version == running.Version && Guid.TryParseExact(installationId, "N", out _)
            ? installationId : null;
        bool newInstallation = transaction != null && transaction != state.LastInstallationId;
        bool sameSuccess = state.LastSuccess == running;
        if (sameSuccess && !newInstallation) return new(state, canAcknowledge);

        ReleaseVersion? from = state.LastSuccess?.Version ?? verifiedPrevious;
        ReleaseNotesSnapshot? snapshot = null;
        // The host verified this binding against the committed bundle's .source receipt.
        // Older parents omit discovery-only properties when serializing ReleaseUpdate; do not rederive that identity.
        if ((newInstallation || from == null || from.Value.CompareTo(running.Version) < 0) &&
            committed?.Version == running.Version && binding != null)
        {
            snapshot = binding.Replay(committed, notes);
            if (snapshot != null)
            {
                from = snapshot.From;
                // Recovery can retain a different or higher LastSuccess. The verified new installation
                // is an upgrade from its actual source and may acknowledge its presented notices.
                canAcknowledge = true;
            }
        }
        bool first = from == null;
        bool upgrade = from is { } previous && previous.CompareTo(running.Version) < 0;
        var notices = state.Notices.ToList();
        // A new committed installation can follow recovery without changing LastSuccess.
        // Its verified pre-install binding supplies the actual interval; restarts reuse the transaction ID.
        if (first || upgrade)
        {
            var target = committed ?? new ReleaseUpdate(running.Version, 0, 0, null);
            snapshot ??= notes.View(from ?? running.Version, target, []);
            if (first)
                snapshot = new(running.Version, running.Version,
                    [new(running.Version, target.Published, false, notes.Notes?.TargetBody)],
                    notes.Notes?.TargetBody == null ? ["本版更新正文暂不可用。"] : [], notes.Sha256);
            notices.Add(new(Guid.NewGuid().ToString("N"), running, snapshot, first));
        }
        var next = new UpgradeHistoryState(1, running, notices.ToArray(), transaction ?? state.LastInstallationId);
        Write(next); // Success identity and the complete offline snapshot have one commit point.
        return new(next, canAcknowledge);
    });

    internal static string? CurrentNoticeId(UpgradeHistoryState state, SuccessfulRelease running) =>
        state.Notices.LastOrDefault(n => n.Release == running)?.Id;

    internal static UpgradeNotice[] Visible(UpgradeHistoryState state, SuccessfulRelease running, bool unreadOnly)
    {
        string? currentId = CurrentNoticeId(state, running);
        return state.Notices.Where(n => (!n.Read || !unreadOnly && n.Id == currentId) &&
            n.Release.Version.CompareTo(running.Version) <= 0 &&
            (n.Release.Version != running.Version || n.Release == running)).Reverse().ToArray();
    }

    internal void Acknowledge(IEnumerable<string> presentedIds)
    {
        var ids = presentedIds.ToHashSet(StringComparer.Ordinal);
        Locked(() =>
        {
            var state = ReadState();
            Write(state with { Notices = state.Notices.Select(n => ids.Contains(n.Id) ? n with { Read = true } : n).ToArray() });
            return true;
        });
    }

    private void Write(UpgradeHistoryState state)
    {
        Directory.CreateDirectory(stateDirectory);
        UpdatePackage.RequirePlainFileIfPresent(StateFile);
        string temporary = StateFile + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (var file = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                JsonSerializer.Serialize(file, state);
                file.Flush(flushToDisk: true);
            }
            File.Move(temporary, StateFile, overwrite: true);
        }
        finally { File.Delete(temporary); }
    }

    internal static async Task<(SuccessfulRelease Identity, ReleaseNotesResult Notes)> ReadPackage(
        string bundle, ReleaseVersion version)
    {
        string manifestPath = Path.Combine(bundle, "metadata", "release.json");
        UpdatePackage.RequirePlainFileIfPresent(manifestPath);
        byte[] manifest = await File.ReadAllBytesAsync(manifestPath);
        using var document = JsonDocument.Parse(manifest);
        if (document.RootElement.Text("version") != version.ToString())
            throw new InvalidDataException("运行版本与发行清单不一致。");
        var identity = new SuccessfulRelease(version, Convert.ToHexStringLower(SHA256.HashData(manifest)));
        string expected = document.RootElement.Get("files").Text(ReleaseNotes.PackagePath);
        return (identity, await UpdatePackage.ReadReleaseNotes(new(version, 0, 0, null), bundle, expected,
            CancellationToken.None));
    }
}
