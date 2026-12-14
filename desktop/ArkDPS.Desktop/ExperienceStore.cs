using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;

namespace ArkDPS.Desktop;

internal sealed record Erasure(string Secret, DateOnly Requested);
internal sealed class ExperienceProfile
{
    public int Schema { get; set; } = ExperienceContract.Schema;
    public string Revision { get; set; } = "";
    public string[] Groups { get; set; } = [];
    public string? Secret { get; set; }
    public DateOnly? Joined { get; set; }
    public List<ExperienceReport> Pending { get; set; } = [];
    public List<ExperienceReport> Running { get; set; } = [];
    public List<Erasure> Erasures { get; set; } = [];
    public List<FeedbackReceipt> Feedback { get; set; } = [];
    public ExperienceReport? Latest { get; set; }
    public DateOnly? Sent { get; set; }
    public bool Started { get; set; }

    internal bool Enabled => Secret != null;
    internal bool Decided => Revision.Length != 0;
    internal bool NeedsDelivery(DateOnly today) => Erasures.Count != 0 || Feedback.Any(x => x.Due(today));

    internal void Validate()
    {
        if (Schema != ExperienceContract.Schema || Revision == null ||
            (Decided && !Guid.TryParseExact(Revision, "N", out _)) ||
            Groups == null || !Groups.SequenceEqual(ExperienceContract.Groups.Intersect(Groups)) ||
            (Enabled && (!Decided || !ExperienceContract.ValidSecret(Secret) || Groups.Length == 0 || Joined == null)) ||
            Pending == null || Running == null || Erasures == null ||
            Feedback == null || Feedback.Count > 90 || Feedback.Any(x => x == null || !x.Valid()) ||
            Feedback.Select(x => x.Key).Distinct().Count() != Feedback.Count ||
            Pending.Count > ExperienceContract.MaxReports || Running.Count > 16 ||
            (!Enabled && (Groups.Length != 0 || Pending.Count != 0 || Running.Count != 0 || Latest != null)) ||
            Pending.Concat(Running).Any(r => r == null || !r.Valid(Groups)) ||
            Latest != null && !Latest.Valid(Groups) ||
            Erasures.Any(x => x == null || !ExperienceContract.ValidSecret(x.Secret)))
            throw new InvalidDataException("体验计划配置无效，已停止汇总和发送。");
    }

    internal bool Prune(DateOnly day)
    {
        bool Expired(ExperienceReport r) => day.DayNumber - r.Day.DayNumber >= ExperienceContract.PendingDays || r.Day > day;
        int removed = Pending.RemoveAll(r => Expired(r)) + Running.RemoveAll(r => Expired(r));
        if (Latest != null && Expired(Latest)) { Latest = null; removed++; }
        removed += Erasures.RemoveAll(e => day.DayNumber - e.Requested.DayNumber > ExperienceContract.RetentionDays);
        // A lost response cannot tell us whether the receiver stored a ticket.
        // Keep its deletion capability through expiry but never retry an old ticket.
        removed += Feedback.RemoveAll(x => x.Day > day || day.DayNumber - x.Day.DayNumber >= ExperienceContract.FeedbackDays);
        for (int i = 0; i < Feedback.Count; i++)
        {
            var item = Feedback[i];
            if (day.DayNumber - item.Day.DayNumber < ExperienceContract.PendingDays ||
                item.Note.Length == 0 && item.Trace.Length == 0) continue;
            Feedback[i] = item with { Note = "", Trace = [] };
            removed++;
        }
        return removed != 0;
    }

    internal void Enqueue(ExperienceReport report, bool localOnly)
    {
        Latest = report;
        if (localOnly) return;
        Pending.Add(report);
        if (Pending.Count > ExperienceContract.MaxReports) Pending.RemoveAt(0);
    }
}

// The profile and queue are replaced together. A stale instance can never append
// to another consent revision, even across two independent portable copies.
internal sealed class ExperienceStore(string folder, bool localOnly, TimeProvider clock)
{
    private string FileName => Path.Combine(folder, "plan.json");
    private string Lease(string id) => Path.Combine(folder, id + ".active");
    internal DateOnly Today => ExperienceContract.Day(clock.GetUtcNow());
    internal bool LocalOnly => localOnly;

    // A second copy finishing concurrently must not send the same daily batch.
    // The state mutex remains available for opt-out during a slow request.
    internal FileStream? TryStartDelivery()
    {
        try
        {
            return new FileStream(Path.Combine(folder, ".sending"), FileMode.OpenOrCreate,
                FileAccess.Write, FileShare.None, 1, FileOptions.DeleteOnClose);
        }
        catch (IOException) { return null; }
    }

    internal ExperienceProfile LoadForStartup() =>
        File.Exists(FileName) ? Locked(() => ReadCore(persistExpiry: true)) : new();

    internal ExperienceProfile Read() => ReadCore(persistExpiry: false);

    private ExperienceProfile ReadCore(bool persistExpiry)
    {
        if (!File.Exists(FileName)) return new();
        ExperienceProfile state;
        using (var stream = new FileStream(FileName, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete))
        {
            if (stream.Length is <= 0 or > 256 * 1024) throw new InvalidDataException();
            state = JsonSerializer.Deserialize<ExperienceProfile>(stream, ExperienceContract.Json)
                ?? throw new InvalidDataException();
        }
        state.Validate();
        if (state.Prune(Today) && persistExpiry) Save(state);
        return state;
    }

    private void Save(ExperienceProfile state)
    {
        state.Validate();
        Directory.CreateDirectory(folder);
        string temp = Path.Combine(folder, Guid.NewGuid().ToString("N") + ".tmp");
        try
        {
            byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(state, ExperienceContract.Json);
            if (bytes.Length > 256 * 1024) throw new InvalidDataException();
            File.WriteAllBytes(temp, bytes);
            File.Move(temp, FileName, true);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
    }

    private T Locked<T>(Func<T> work)
    {
        // Never keep this lock across a network request or a journal scan.
        string key = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(folder.ToUpperInvariant())));
        using var mutex = new Mutex(false, "ArkDPS.Experience." + key);
        try { if (!mutex.WaitOne(100)) throw new IOException("体验计划设置正被占用。"); }
        catch (AbandonedMutexException) { }
        try { return work(); }
        finally { mutex.ReleaseMutex(); }
    }

    internal ExperienceProfile Configure(string expectedRevision, string[] groups, bool reset = false) => Locked(() =>
    {
        var old = Read();
        if (expectedRevision != old.Revision)
            throw new IOException("另一窗口已修改设置，请重新打开。");
        var selected = ExperienceContract.Groups.Intersect(groups).ToArray();
        if (!selected.SequenceEqual(groups)) throw new InvalidDataException();
        if (old.Decided && !reset && selected.SequenceEqual(old.Groups)) return old;
        if (old.Secret != null && !localOnly)
            old.Erasures.Add(new(old.Secret, Today));
        var state = new ExperienceProfile
        {
            Revision = Guid.NewGuid().ToString("N"), Groups = selected, Erasures = old.Erasures, Feedback = old.Feedback,
            Secret = selected.Length == 0 ? null : Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)),
            Joined = selected.Length == 0 ? null : Today
        };
        Save(state);
        return state;
    });

    internal ExperienceRun? Begin(string revision, ReleaseVersion version, string entry, string launch)
    {
        return Locked<ExperienceRun?>(() =>
        {
            var state = Read();
            if (!state.Enabled || state.Revision != revision) return null;
            // A vanished lease only proves a missing end receipt, not a crash.
            foreach (var earlier in state.Running.ToArray())
            {
                if (File.Exists(Lease(earlier.ReportId))) continue;
                state.Running.Remove(earlier);
                earlier.Add("worker_unconfirmed");
                state.Enqueue(earlier, localOnly);
            }
            if (state.Running.Count >= 16) return null;
            var start = clock.GetUtcNow();
            var report = new ExperienceReport(Guid.NewGuid().ToString("N"), ExperienceContract.Day(start),
                version.ToString(), state.Started ? "returning" : entry, state.Groups);
            report.Label("launch", launch);
            var lease = new FileStream(Lease(report.ReportId), FileMode.CreateNew, FileAccess.Write,
                FileShare.Read, 1, FileOptions.DeleteOnClose);
            try
            {
                state.Running.Add(report);
                state.Started = true;
                Save(state);
                return new(revision, start, report, lease);
            }
            catch { lease.Dispose(); throw; }
        });
    }

    internal bool Complete(ExperienceRun run) => Locked(() =>
    {
        var state = Read();
        if (!state.Enabled || state.Revision != run.Revision ||
            state.Running.RemoveAll(r => r.ReportId == run.Report.ReportId) != 1) return false;
        state.Enqueue(run.Report, localOnly);
        Save(state);
        return true;
    });

    internal void Delivered(string revision, HashSet<string> ids) => Locked(() =>
    {
        var state = Read();
        if (state.Enabled && state.Revision == revision)
        {
            state.Pending.RemoveAll(r => ids.Contains(r.ReportId));
            state.Sent = Today;
            Save(state);
        }
        return true;
    });

    internal void Erased(Erasure erased) => Locked(() =>
    {
        var state = Read();
        if (state.Erasures.Remove(erased)) Save(state);
        return true;
    });

    internal ExperienceProfile AddFeedback(FeedbackReceipt receipt) => Locked(() =>
    {
        var state = Read();
        if (receipt.Sent || !receipt.Valid() || receipt.Day != Today ||
            state.Feedback.Count(x => x.Day == Today) >= 3)
            throw new InvalidDataException("反馈已过期或今日已提交三份。");
        state.Feedback.Add(receipt with { Sent = localOnly });
        Save(state);
        return state;
    });

    internal void FeedbackSent(string key) => Locked(() =>
    {
        var state = Read();
        int i = state.Feedback.FindIndex(x => x.Key == key);
        if (i < 0) return false;
        state.Feedback[i] = state.Feedback[i] with { Sent = true, Note = "", Trace = [] };
        Save(state);
        return true;
    });

    internal ExperienceProfile ClearFeedback(string[] keys) => Locked(() =>
    {
        var state = Read();
        foreach (var receipt in state.Feedback.Where(x => keys.Contains(x.Key)).ToArray())
        {
            if (!localOnly) state.Erasures.Add(new(receipt.Key, Today));
            state.Feedback.Remove(receipt);
        }
        Save(state);
        return state;
    });
}

internal sealed record ExperienceRun(string Revision, DateTimeOffset Started, ExperienceReport Report,
    FileStream Lease) : IDisposable
{
    public void Dispose() => Lease.Dispose();
}
