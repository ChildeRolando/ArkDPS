using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using ArkDPS.Desktop;

// Only temporary fixtures. Offline checks inject Transport and never connect to a service.
internal static class ExperienceTests
{
    private static readonly DateTimeOffset Start = new(2026, 11, 30, 15, 59, 00, TimeSpan.Zero);
    private static readonly ReleaseVersion Version = new(1, 0, 0, 61);
    private static readonly string RunId = new('f', 32);
    private static readonly Uri Sink = new("https://experience.invalid/");
    private const string Private = "private-player-account-1234567";
    private static int checks;
    private static void Check(bool ok, string why)
    {
        if (!ok) throw new InvalidOperationException(why);
        checks++;
    }

    private sealed class Clock : TimeProvider
    {
        internal DateTimeOffset Now = Start;
        public override DateTimeOffset GetUtcNow() => Now;
    }

    private sealed class Transport : HttpMessageHandler
    {
        public HttpStatusCode Code = HttpStatusCode.NoContent;
        public readonly List<(string Path, string Body)> Sent = [];
        public bool Stall;
        public int ResponseDelayMs;
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            Check(request.Method == HttpMethod.Post && request.RequestUri!.Host == Sink.Host, "fixed destination");
            Sent.Add((request.RequestUri!.AbsolutePath, await request.Content!.ReadAsStringAsync(ct).ConfigureAwait(false)));
            if (Stall) await Task.Delay(Timeout.Infinite, ct).ConfigureAwait(false);
            if (ResponseDelayMs > 0) await Task.Delay(ResponseDelayMs, ct).ConfigureAwait(false);
            return new(Code);
        }
    }

    internal static void Run()
    {
        var tmp = Directory.CreateTempSubdirectory("ArkExperience-");
        try
        {
            string root = tmp.FullName;
            BuildFixture(root);
            Reducer(root);
            CaptureOutcomes(root);
            DiagnosticSlice(root);
            DiagnosticContext(root);
            MuMuDiagnostics(root);
            Consent(root);
            Task.Run(() => Delivery(root)).GetAwaiter().GetResult();
            Task.Run(() => DelayedAcknowledgement(root)).GetAwaiter().GetResult();
            Task.Run(() => Feedback(root)).GetAwaiter().GetResult();
            Ui(root);
            Console.WriteLine($"PASS_EXPERIENCE {checks} checks (synthetic fixtures, offscreen)");
        }
        finally { tmp.Delete(true); }
    }

    private static string Row(string kind, object data) => JsonSerializer.Serialize(new { kind, data });

    private static string Header(string source = "desktop_capture", string? id = null, bool debug = false) =>
        Row("log_header", new
        {
            schema = 1, desktop_run_id = id ?? RunId, source, debug_mode = debug,
            settings = new { platform = "native_pc", native_pc_event_backend = "native" },
            system = new { logical_cores = 12, memory_mb = 16500, cpu = Private },
            environment = new { provenance = "last_observed", game_client_version = "2.7.91" }
        });

    private static string FileFor(string dir, char id, int part = 1)
    {
        Directory.CreateDirectory(dir);
        return Path.Combine(dir, $"wpf-20261130-155900-000000-{new string(id, 32)}-part-{part:D6}.jsonl");
    }

    private static void BuildFixture(string root)
    {
        DateTimeOffset utc = Start.AddSeconds(2);
        var captures = Path.Combine(root, "captures");
        File.WriteAllLines(FileFor(captures, 'a'), [
            Header(id:new string('9',32)), Row("connection_attempt", new { utc, platform = "mumu" })]);
        File.SetLastWriteTimeUtc(FileFor(captures, 'a'), Start.AddMilliseconds(-500).UtcDateTime);
        File.WriteAllLines(FileFor(captures, 'b'), [
            Header(), Row("worker_started", new { utc, pid = 123456789 }),
            Row("connection_attempt", new { utc, platform = "native_pc", event_observation = true }),
            Row("environment", new { utc, provenance = "observed", game_client_version = "2.8.01" }),
            Row("connected", new { utc = Start.AddSeconds(10), raw = Private }),
            Row("observer_ready", new { utc }), Row("lifecycle_state", new { utc, state = "sample" }),
            Row("capture_health", new { utc, phase = "stale", generation = 1, lifecycle = "preparing" }),
            Row("capture_health", new { utc, phase = "stale", code = "event_barrier_busy", generation = 2, lifecycle = "playing" }),
            Row("capture_health", new { utc, phase = "still_stale", generation = 2, lifecycle = "playing" })]);
        File.WriteAllLines(FileFor(captures, 'b', 2), [
            Header(), Row("capture_health", new { utc, phase = "recovered", gap_ms = 3321, generation = 2 }),
            Row("capture_health", new { utc, phase = "recovered", gap_ms = 3321, generation = 2 }),
            Row("history_error", new { utc, error = Private }),
            Row("history_saved", new { utc = Start.AddSeconds(32), written = true }),
            Row("history_saved", new { utc, written = false }),
            Row("event_capture_segment", new { utc, reason = "event_capture_paused" }),
            Row("worker_stopped", new { utc, pending_history_count = 0 })]);
        var fps = Path.Combine(root, "performance", "fps");
        File.WriteAllLines(FileFor(fps, 'c'), [
            Header("game_fps"), Row("game_fps", new { observed_at_utc = utc, source = "dxgi_present", fps = 0, status = "ok" }),
            Row("game_fps", new { observed_at_utc = utc, source = "surfaceflinger", fps = 60, status = "ok", serial = Private }),
            Row("game_fps", new { observed_at_utc = utc, source = "dxgi_present", fps = 0, status = "error" })]);
        string archive = Path.Combine(Directory.CreateDirectory(Path.Combine(root,"history")).FullName, new string('b',64)+".json");
        File.WriteAllText(archive,JsonSerializer.Serialize(new
        {
            schema_version = 1, recorded_at = Start.AddSeconds(30), event_status = "finished",
            battle_id = Private, statistics = new
            {
                rows = new Dictionary<string,object> { [Private] = new { shield_unknown = true, event_coverage_complete = false } },
                mapping_conflicts = new[] {Private}
            }
        }));
        File.SetLastWriteTimeUtc(archive,Start.AddSeconds(31).UtcDateTime);
        File.WriteAllText(Path.Combine(root, "layout.json"), JsonSerializer.Serialize(new
        {
            side_mode = true, multiplayer_enabled = false, theme = "babel", number_units = Private, huds = new[] {Private}
        }));
    }

    private static ExperienceReport Collect(string root, string[] groups)
    {
        var report = new ExperienceReport(Guid.NewGuid().ToString("N"), ExperienceContract.Day(Start), Version.ToString(), "new", groups);
        new ExperienceReducer(report, root, RunId, Start, CancellationToken.None).Collect();
        return report;
    }

    private static void Reducer(string root)
    {
        var all = Collect(root, ExperienceContract.Groups);
        Check(all.Valid(ExperienceContract.Groups) && all.Outcome == "complete", "valid envelope");
        Check(all.Count("connection_attempt") == 1 && all.Labels["connect_time"] == "5_to_29s" &&
              all.Labels["first_result"] == "connected" && all.Labels["game"] == "2.8.01", "only this run, only observed version");
        Check(all.Count("connected") == 1 && all.Count("sample_seen") == 1,
            "legacy journals without explicit outcomes retain their original evidence");
        Check(all.Labels["cores"] == "9-16" && all.Labels["memory"] == "16-31", "no hardware model");
        Check(all.Count("stale") == 1 && all.Count("stale_busy") == 1 && all.Count("recovered_10s") == 1,
            "preparation excluded, repeated alerts across chunks are not incidents");
        Check(all.Count("pc_fps_low") == 1 && all.Count("pc_fps_unknown") == 1 && all.Count("mumu_fps_high") == 1,
            "unknown and zero samples, platform split");
        Check(all.Count("history_saved") == 1 && all.Count("history_error") == 1 && all.Count("coverage_incomplete") == 1 &&
            all.Count("mapping_conflict") == 1 && all.Count("shield_unknown") == 1 && all.Count("user_pause") == 1, "history evidence");
        Check(!all.Labels.ContainsKey("units") && all.Labels["theme"] == "babel" && all.Count("hud_configured") == 1,
            "preferences are finite");
        foreach (var group in ExperienceContract.Groups)
        {
            var single = Collect(root, [group]);
            Check(single.Valid([group]) && single.Counts.All(p => all.Count(p.Key) == p.Value) &&
                single.Labels.All(p => all.Labels[p.Key] == p.Value), group + " scope");
        }
        string secret = new('7',64);
        string body = Encoding.UTF8.GetString(ExperienceContract.Encode(secret, all.Groups, [all]));
        Check(!new[] {Private, RunId, "123456789", "16500", "2026-11-30T", secret}.Any(body.Contains), "no private payload");
        all.Labels["theme"] = Private;
        try { ExperienceContract.Encode(secret, all.Groups, [all]); Check(false, "reject modified cache"); }
        catch (InvalidDataException) { checks++; }

        string history = Directory.GetFiles(Path.Combine(root, "history"), "*.json").Single();
        var stamp = Start.AddSeconds(32).UtcDateTime;
        File.SetLastWriteTimeUtc(history, stamp.AddTicks(9));
        var sameMicrosecond = Collect(root, ["quality"]);
        Check(sameMicrosecond.Outcome == "complete" && sameMicrosecond.Count("history_reviewed") == 1,
            "a sub-microsecond NTFS remainder belongs to the same Python timestamp");
        File.SetLastWriteTimeUtc(history, stamp.AddMicroseconds(1));
        var later = Collect(root, ["quality"]);
        Check(later.Outcome == "partial" && later.Count("history_reviewed") == 0,
            "a file from a later microsecond cannot match an earlier save");
        File.SetLastWriteTimeUtc(history, Start.AddSeconds(31).UtcDateTime);

        var other = FileFor(Path.Combine(root, "captures"), 'a');
        File.SetLastWriteTimeUtc(other, Start.AddSeconds(42).UtcDateTime);
        var overlap = Collect(root, ["quality"]);
        Check(overlap.Outcome == "partial" && overlap.Count("history_saved") == 1 &&
            overlap.Count("history_reviewed") == 0, "no ambiguous cross-run history attribution");
        File.SetLastWriteTimeUtc(other, Start.AddMilliseconds(-500).UtcDateTime);
        Check(Collect(Path.Combine(root, "missing"), ["performance"]).Outcome == "partial",
            "missing logs are not proof of a healthy session");
        var bad = Path.Combine(root,"boundary");
        string captures = Path.Combine(bad,"captures");
        File.WriteAllLines(FileFor(captures,'a'), [Header(debug:true), Row("connected", new { utc = Start })]);
        File.WriteAllLines(FileFor(captures,'b'), [Header(), Row("connected",new { utc=Start.AddMinutes(-1) }),
            Row("debug_mode",new { enabled=true }), Row("connected",new { utc=Start })]);
        File.WriteAllLines(FileFor(captures,'c'), [Header(), "not-json"]);
        var partial = Collect(bad, ExperienceContract.Groups);
        Check(partial.Outcome == "partial" && partial.Count("connected") == 0, "debug, pre-consent and malformed logs excluded");
        using var cancelled = new CancellationTokenSource();
        cancelled.Cancel();
        try { new ExperienceReducer(all, root, RunId, Start, cancelled.Token).Collect(); Check(false, "cancel"); }
        catch (OperationCanceledException) { checks++; }
    }

    private static void CaptureOutcomes(string root)
    {
        string Worker(bool outcomes) => Row("worker_started", new { utc = Start, connection_outcomes = outcomes });
        string Attempt(int seconds) => Row("connection_attempt", new
            { utc = Start.AddSeconds(seconds), platform = "mumu", event_observation = true, connection_outcomes = true });
        string At(string kind, int seconds) => Row(kind, new { utc = Start.AddSeconds(seconds) });
        string Health(int seconds, string phase, int generation = 1) => Row("capture_health", new
            { utc = Start.AddSeconds(seconds), phase, generation, code = "read_failed", lifecycle = "playing", gap_ms = 5000 });
        string proposal = Row("lifecycle_state", new { utc = Start.AddSeconds(3), state = "sample" });
        string failure = Row("connection_failed", new { utc = Start.AddSeconds(4),
            error_type = "RuntimeFailure", code = "android_loaded_build_mismatch" });
        var run = Path.Combine(root, "session-outcomes");
        var captures = Path.Combine(run, "captures");
        string[] selected = ["connection", "quality", "performance"];
        string path = FileFor(captures, 'a');

        File.WriteAllLines(path, [Header(), Worker(true), At("connection_attempt", 1), At("connected", 2), proposal, failure,
            Attempt(5), At("connected", 6), At("capture_connected", 11), At("worker_stopped", 12)]);
        var lateFailure = Collect(run, selected);
        Check(lateFailure.Valid(selected) && lateFailure.Count("connection_attempt") == 2 &&
            lateFailure.Count("connected") == 1 && lateFailure.Count("connection_failed") == 1 &&
            lateFailure.Count("unsupported") == 1 && lateFailure.Labels["first_result"] == "failed" &&
            !lateFailure.Labels.ContainsKey("connect_time") && lateFailure.Count("sample_seen") == 0,
            "transport and proposed observations cannot establish usable connection or publication");

        File.WriteAllLines(path, [Header(), Worker(false), Attempt(1), At("connected", 2), proposal,
            At("observer_ready", 4), At("capture_connected", 6), At("first_sample", 8), Health(10, "stale")]);
        File.WriteAllLines(FileFor(captures, 'a', 2), [Header(), Health(11, "still_stale"),
            Row("mumu_incident", new { utc = Start.AddSeconds(12), reason = Private }),
            Health(13, "recovered"), Attempt(14), At("connected", 15), At("capture_connected", 18),
            At("first_sample", 19), Health(20, "stale"), Health(21, "recovered"), Health(22, "recovered"),
            At("worker_stopped", 23)]);
        var recovered = Collect(run, selected);
        Check(recovered.Valid(selected) && recovered.Labels["first_result"] == "connected" &&
            recovered.Labels["connect_time"] == "5_to_29s" && recovered.Count("connected") == 2 &&
            recovered.Count("sample_seen") == 1 && recovered.Count("stale_read") == 2 &&
            recovered.Count("recovered_10s") == 1 && recovered.Count("recovered") == 1,
            "measure usable connection, count first publication once and isolate recovery after process loss");
        Check(!JsonSerializer.Serialize(recovered).Contains(Private) &&
            !recovered.Counts.ContainsKey("mumu_incident") && !recovered.Counts.ContainsKey("first_sample"),
            "one-off incident evidence never enters automatic reports");
        foreach (var group in selected)
        {
            var single = Collect(run, [group]);
            Check(single.Valid([group]) && single.Counts.Count > 0 &&
                single.Counts.All(p => recovered.Count(p.Key) == p.Value) &&
                single.Labels.All(p => recovered.Labels[p.Key] == p.Value), "capture outcome scope " + group);
        }

        run = Path.Combine(root, "interrupted-outcomes");
        path = FileFor(Path.Combine(run, "captures"), 'b');
        File.WriteAllLines(path, [Header(), Worker(true), Attempt(1), At("connected", 2),
            Health(3, "stale"), Attempt(5), At("capture_connected", 7), Health(8, "recovered"),
            Health(9, "stale"), Health(10, "recovered", 2), Health(11, "recovered"), At("worker_stopped", 12)]);
        var interrupted = Collect(run, selected);
        Check(interrupted.Valid(selected) && interrupted.Labels["first_result"] == "unknown" &&
            interrupted.Count("connected") == 1 && interrupted.Count("recovered") == 0,
            "an interrupted attempt or mismatched generation cannot be completed by a later session");
        File.WriteAllLines(path, [Header(), Worker(true), Attempt(1), At("connected", 2), At("worker_stopped", 3)]);
        var incomplete = Collect(run, selected);
        Check(incomplete.Valid(selected) && incomplete.Labels["first_result"] == "unknown" &&
            incomplete.Count("connected") == 0 && incomplete.Count("connection_failed") == 0,
            "no inferred outcome when shutdown interrupted setup");
        File.WriteAllLines(path, [Header(), Worker(true), Attempt(1), At("connected", 2), At("debug_mode", 3)]);
        File.WriteAllLines(FileFor(Path.Combine(run, "captures"), 'b', 2),
            [Header(), At("capture_connected", 4), At("worker_stopped", 5)]);
        var skipped = Collect(run, selected);
        Check(skipped.Outcome == "partial" && skipped.Count("connected") == 0 &&
            skipped.Labels["first_result"] == "unknown", "attempt cannot span skipped detailed records");

        run = Path.Combine(root, "rotated-outcomes");
        path = FileFor(Path.Combine(run, "captures"), 'a', 2);
        string rotatedHeader = Row("log_header", new { schema = 1, desktop_run_id = RunId,
            source = "desktop_capture", debug_mode = false, connection_outcomes = true });
        File.WriteAllLines(path, [rotatedHeader, At("connected", 2), proposal, At("worker_stopped", 4)]);
        var rotated = Collect(run, selected);
        Check(rotated.Outcome == "partial" && rotated.Count("connected") == 0 && rotated.Count("sample_seen") == 0,
            "rotated header prevents legacy inference when earlier segments are gone");

        run = Path.Combine(root, "delayed-loss");
        path = FileFor(Path.Combine(run, "captures"), 'a');
        File.WriteAllLines(path, [Header(), Worker(true), Attempt(1), At("capture_connected", 2), Health(3, "stale"),
            Attempt(5), At("capture_connected", 6), Health(7, "stale", 2), At("mumu_incident", 4),
            Health(9, "recovered", 2), At("worker_stopped", 10)]);
        var delayed = Collect(run, selected);
        Check(delayed.Valid(selected) && delayed.Count("stale") == 2 && delayed.Count("recovered") == 1,
            "asynchronous evidence of earlier loss cannot end a newer stall");

        run = Path.Combine(root, "session-restarts");
        path = FileFor(Path.Combine(run, "captures"), 'c');
        File.WriteAllLines(path, [Header(), Worker(true), Attempt(1), At("connected", 2), At("capture_connected", 3),
            At("capture_connected", 3), At("capture_error", 4), Health(5, "stale"), At("capture_error", 6),
            Health(7, "recovered"), Health(8, "stale"), At("worker_stopped", 9),
            Worker(true), Attempt(10), At("connection_failed", 11), Health(12, "recovered"),
            At("worker_stopped", 13)]);
        var restarted = Collect(run, selected);
        Check(restarted.Valid(selected) && restarted.Count("connected") == 1 && restarted.Count("connection_failed") == 1 &&
            restarted.Count("connection_attempt") == 2 && restarted.Count("stale") == 2 && restarted.Count("recovered") == 0 &&
            restarted.Count("worker_unconfirmed") == 0 && restarted.Count("sample_seen") == 0,
            "one outcome per attempt, no cross-error or cross-worker recovery, no inferred crash or sample");
    }

    private static void Consent(string root)
    {
        var clock = new Clock();
        var store = new ExperienceStore(Path.Combine(root,"local"), true, clock);
        Check(!store.Read().Decided && !store.Read().Enabled, "no implicit consent");
        Check(ExperienceDeployment.Parse("http://example.com","test").Origin == null &&
            ExperienceDeployment.Parse("https://example.com/path","test").Origin == null &&
            ExperienceDeployment.Parse("https://example.com","").Origin == null &&
            ExperienceDeployment.Parse("https://example.com","test").Origin != null, "deployment must be explicit");
        Check(MainWindow.ExperienceEligible([], null) && !MainWindow.ExperienceEligible(["--offline"], null) &&
            !MainWindow.ExperienceEligible(["--state-dir", root], null) && !MainWindow.ExperienceEligible([], PortableLaunchKind.Probe),
            "offline and probes bypass plan");
        var declined = store.Configure("", []);
        Check(declined.Decided && !declined.Enabled && store.Begin(declined.Revision, Version, "new", "selected") == null,
            "decline is remembered");
        var opted = store.Configure(declined.Revision, ["connection"]);
        using var run = store.Begin(opted.Revision, Version, "new", "selected")!;
        using var another = store.Begin(opted.Revision, new(1,0,0,62), "existing", "selected")!;
        Check(run.Report.Entry == "new" && another.Report.Entry == "returning" && store.Read().Running.Count == 2 &&
            store.Read().Secret == opted.Secret, "stable across releases, active copies are not crashes");
        var reset = store.Configure(opted.Revision, opted.Groups, true);
        Check(reset.Secret != opted.Secret && reset.Erasures.Count == 0 && !store.Complete(run), "reset blocks stale copy");
        var left = store.Configure(reset.Revision, []);
        Check(!left.Enabled && left.Pending.Count == 0 && left.Running.Count == 0 && left.Latest == null, "clear on revoke");
        try { store.Configure(reset.Revision, ["updates"]); Check(false,"stale dialog"); }
        catch (IOException) { checks++; }
        Check(ExperienceContract.Day(Start.AddMinutes(1)) == new DateOnly(2026,12,1), "Beijing midnight");
    }

    private static async Task Delivery(string root)
    {
        var clock = new Clock();
        var store = new ExperienceStore(Path.Combine(root, "delivery"), false, clock);
        using var transport = new Transport { Code = HttpStatusCode.ServiceUnavailable };
        var delivery = new ExperienceDelivery(store, Sink, transport);
        await delivery.Flush(default);
        Check(transport.Sent.Count == 0, "no request if off");
        var state = store.Configure("", ExperienceContract.Groups);
        var session = new ExperienceSession(store, delivery);
        session.Begin(state, Version, "new", "selected");
        var check = Task.CompletedTask;
        session.UpdateCheck(check, true, true);
        session.UpdateCheck(check, true, true);
        session.Stage("stage_fallback");
        Check(transport.Sent.Count == 0 && store.Read().Pending.Count == 0, "zero in-session upload");
        var failure = await session.Finish(root, RunId, true, false).ConfigureAwait(false);
        Check(failure == "http_503", "only the HTTP status is available for the shutdown log");
        Check(store.Read().Pending.Count == 1 && transport.Sent.Count == 1, "offline backlog");
        using (var other = store.TryStartDelivery())
        {
            await delivery.Flush(default);
            Check(other != null && transport.Sent.Count == 1 && store.Read().Pending.Count == 1,
                "concurrent delivery coalesced");
        }
        string payload = transport.Sent[0].Body;
        Check(!payload.Contains(state.Secret!) && !payload.Contains(Private) && !payload.Contains(RunId) &&
            payload.Contains("\"check_ok\":1") && payload.Contains("\"stage_fallback\":1"), "one check, allowlisted updates");
        transport.Code = HttpStatusCode.Redirect;
        await delivery.Flush(default);
        Check(store.Read().Pending.Count == 1 && transport.Sent.Count == 2, "redirect is never an acknowledgement");
        transport.Code = HttpStatusCode.NoContent;
        await delivery.Flush(default);
        Check(store.Read().Pending.Count == 0 && transport.Sent.Last().Body == payload, "stable retransmission");
        session.Begin(state, Version, "existing", "selected");
        await session.Finish(root, RunId, true, false).ConfigureAwait(false);
        Check(transport.Sent.Count == 3 && store.Read().Pending.Count == 1, "daily delivery cap");
        Check(ExperienceWindow.ReportStatus(store.Read(), store.Today).Contains("今天已成功发送一批。1 份待发送，明天起") &&
            ExperienceWindow.ReportStatus(store.Read(), store.Today.AddDays(1)).Contains("上次成功发送于 2026-11-30。1 份待发送，下次正常退出"),
            "distinguish today's cap from an eligible backlog");
        var withdrawn = store.Configure(state.Revision, []);
        Check(!withdrawn.Enabled && withdrawn.Erasures.Count == 1 && withdrawn.Pending.Count == 0, "opt-out queues deletion only");
        await delivery.Flush(default);
        Check(transport.Sent.Last().Path == "/v1/forget" && store.Read().Erasures.Count == 0, "deletion acknowledged");
        var next = store.Configure(withdrawn.Revision,["updates"]);
        Check(next.Secret != state.Secret, "no identifier resurrection");
        using (var abandoned = store.Begin(next.Revision, Version, "existing", "activated")!) { }
        session.Begin(next, Version, "existing", "selected");
        Check(store.Read().Pending.Single().Outcome == "unconfirmed", "missing exit not reported as crash");
        await session.Finish(root, RunId, true, true).ConfigureAwait(false);
        Check(transport.Sent.Count == 4 && store.Read().Pending.Count == 2, "no request in upgrade path");
        session.Begin(next, Version, "existing", "selected");
        await session.Finish(root, RunId, false, false).ConfigureAwait(false);
        Check(transport.Sent.Count == 4 && store.Read().Latest?.Outcome == "unconfirmed",
            "no delivery if cleanup was not confirmed");
        for (int i = 0; i < 20; i++)
        {
            using var bounded = store.Begin(next.Revision, Version, "existing", "selected")!;
            store.Complete(bounded);
        }
        Check(store.Read().Pending.Count == ExperienceContract.MaxReports, "offline queue is bounded");
        clock.Now = Start.AddDays(7);
        Check(store.LoadForStartup().Pending.Count == 0 && store.Read().Latest == null, "queue TTL");
        clock.Now = Start;
        Check(store.Read().Pending.Count == 0 && store.Read().Latest == null, "expired reports are removed on startup");
        clock.Now = Start.AddDays(7);
        transport.Stall = true;
        session.Begin(next, Version, "existing", "selected");
        var watch = Stopwatch.StartNew();
        var timeout = await session.Finish(root, RunId, true, false).ConfigureAwait(false);
        Check(watch.Elapsed.TotalSeconds < 2 && store.Read().Pending.Count == 1, "stuck receiver cannot block exit");
        Check(timeout == "timeout" && store.Read().Sent == null, "timeout preserves the retry and its daily allowance");
        Console.WriteLine($"Timeout fixture returned in {watch.Elapsed.TotalMilliseconds:F0} ms");
    }

    private static async Task DelayedAcknowledgement(string root)
    {
        var clock = new Clock();
        var store = new ExperienceStore(Path.Combine(root, "delayed"), false, clock);
        var state = store.Configure("", ExperienceContract.Groups);
        using var transport = new Transport { Code = HttpStatusCode.ServiceUnavailable };
        var session = new ExperienceSession(store, new ExperienceDelivery(store, Sink, transport));
        session.Begin(state, Version, "new", "selected");
        await session.Finish(root, RunId, true, false).ConfigureAwait(false);
        var first = store.Read().Pending.Single();
        Check(store.Read().Sent == null, "a failed request does not consume today's delivery");

        clock.Now = Start.AddDays(1);
        transport.Code = HttpStatusCode.NoContent;
        transport.ResponseDelayMs = 650;
        session.Begin(store.LoadForStartup(), Version, "existing", "selected");
        Check(transport.Sent.Count == 1, "no automatic upload during startup");
        var watch = Stopwatch.StartNew();
        var result = await session.Finish(root, RunId, true, false).ConfigureAwait(false);
        var after = store.Read();
        Console.WriteLine($"Delayed 204 fixture returned in {watch.Elapsed.TotalMilliseconds:F0} ms, pending={after.Pending.Count}");
        Check(result == null && transport.Sent.Count == 2 && transport.Sent.Last().Body.Contains(first.ReportId) &&
            after.Pending.Count == 0 && after.Sent == store.Today,
            "normal exit must accept a 650 ms acknowledgement and clear both days' reports");
        Check(ExperienceWindow.ReportStatus(after, store.Today) == "今天已成功发送一批。",
            "no pending label for a confirmed batch");
    }

    private static void CheckJournalRequests(Transport transport, string secret, string feedbackKey, string incidentKey)
    {
        var sent = transport.Sent;
        Check(sent.Select(r => r.Path).SequenceEqual(["/v1/feedback", "/v1/feedback", "/v1/reports",
            "/v1/forget", "/v1/forget", "/v1/forget"]), "two tickets, one report and separate deletion requests");
        Check(!sent[0].Body.Contains("utc") && sent.Take(3).All(r => !r.Body.Contains("private-player") &&
              !r.Body.Contains("_utc") && !r.Body.Contains("\"utc\"") &&
              !r.Body.Contains(RunId) && !r.Body.Contains(secret) && !r.Body.Contains(feedbackKey) &&
              !r.Body.Contains(incidentKey)),
            "no raw journal data or deletion secrets in reports");
        using var feedback = JsonDocument.Parse(sent[0].Body);
        var ticket = feedback.RootElement;
        Check(ticket.GetProperty("ticket").GetString() == ExperienceContract.Identifier(feedbackKey) &&
            ticket.GetProperty("note").GetString() == "打开侧栏时帧率下降" &&
            ticket.GetProperty("trace").EnumerateArray().Any(x => x.GetProperty("event").GetString() == "stale"),
            "selected feedback and redacted diagnostics");
        using var incident = JsonDocument.Parse(sent[1].Body);
        var crash = incident.RootElement;
        Check(crash.Text("ticket") == ExperienceContract.Identifier(incidentKey) &&
            crash.Text("issue") == "disconnect" && crash.Text("platform") == "mumu" &&
            crash.Get("trace").Items().Any(x => x.Text("event") == "mumu_exit" && x.Text("detail") == "native_crash") &&
            !sent[2].Body.Contains("mumu_exit"), "MuMu incident is part of the independent feedback only");
        using var summary = JsonDocument.Parse(sent[2].Body);
        Check(summary.RootElement.GetProperty("experience_id").GetString() == ExperienceContract.Identifier(secret) &&
            feedbackKey != secret, "independent identifiers");
        var counts = summary.RootElement.GetProperty("reports").EnumerateArray().Single().GetProperty("counts");
        Check(counts.GetProperty("coverage_incomplete").GetInt32() == 1 &&
            counts.GetProperty("history_reviewed").GetInt32() == 1 && counts.GetProperty("connected").GetInt32() == 1 &&
            counts.GetProperty("stale").GetInt32() == 1 && counts.GetProperty("recovered").GetInt32() == 1 &&
            counts.GetProperty("pc_fps_high").GetInt32() == 3240 && counts.GetProperty("pc_fps_low").GetInt32() == 360,
            "existing journal counts in the encoded report");
        var expected = new HashSet<string> { feedbackKey, incidentKey, secret };
        foreach (var request in sent.Skip(3))
        {
            using var deletion = JsonDocument.Parse(request.Body);
            var item = deletion.RootElement;
            Check(item.EnumerateObject().Count() == 2 && item.GetProperty("schema").GetInt32() == ExperienceContract.Schema &&
                expected.Remove(item.GetProperty("secret").GetString()!), "separate deletion capability for each record");
        }
    }

    internal static async Task Integration(string root, int? port = null)
    {
        var store = new ExperienceStore(Path.Combine(root,"integration"), false, TimeProvider.System);
        var state = store.Configure("", ExperienceContract.Groups);
        using var run = store.Begin(state.Revision, Version, "new", "selected")!;
        var timings = new List<double>();
        var memory = new List<long>();
        var start = DateTimeOffset.UtcNow.AddMinutes(-10);
        for (int i = 0; i < 11; i++)
        {
            var report = i == 0 ? run.Report : new ExperienceReport(Guid.NewGuid().ToString("N"),
                store.Today, Version.ToString(), "new", ExperienceContract.Groups);
            var allocated = GC.GetAllocatedBytesForCurrentThread();
            var watch = Stopwatch.StartNew();
            new ExperienceReducer(report, root, RunId, start, default).Collect();
            timings.Add(watch.Elapsed.TotalMilliseconds);
            memory.Add(GC.GetAllocatedBytesForCurrentThread() - allocated);
            Check(report.Outcome == "complete" && report.Count("pc_fps_high") == 3240 &&
                report.Count("coverage_incomplete") == 1 && report.Count("history_reviewed") == 1 &&
                report.Count("recovered_10s") == 1,
                $"actual journal contract, iteration {i}: {report.Outcome}, counts={JsonSerializer.Serialize(report.Counts)}");
        }
        var warmed = timings.Skip(1).Order().ToArray();
        Check(memory.Last() < 2 * 1024 * 1024, "bounded working allocations for an hour of synthetic FPS records");
        Check(ExperienceContract.Encode(state.Secret!, state.Groups, [run.Report]).Length < 2048,
            "a synthetic hour is reduced to a small report");
        Console.WriteLine(FormattableString.Invariant($"Reducer on 3600 existing FPS rows: cold={timings[0]:F2} ms, warm median={warmed[5]:F2} ms, warm max={warmed[9]:F2} ms, allocated={memory.Last()} B, body={ExperienceContract.Encode(state.Secret!, state.Groups, [run.Report]).Length} B"));
        Check(store.Complete(run), "integration fixture queued");
        var watchLog = Stopwatch.StartNew();
        var trace = FeedbackDiagnostics.Relevant(FeedbackDiagnostics.Read(root, RunId, DateTimeOffset.UtcNow,
            CancellationToken.None), "lag");
        Check(trace.Any(x => x.Event == "fps" && x.Detail == "low") &&
              trace.Any(x => x.Event == "stale"), "existing journal tail and coarse FPS diagnostics");
        Console.WriteLine($"Diagnostic preview from existing logs: {trace.Length} events in {watchLog.Elapsed.TotalMilliseconds:F2} ms");
        var ticket = FeedbackReceipt.Create(FeedbackSample() with { Day = store.Today }, "lag") with
            { Note = "打开侧栏时帧率下降", Trace = trace };
        store.AddFeedback(ticket);
        var latest = FeedbackDiagnostics.ReadPreview(root, RunId, DateTimeOffset.UtcNow, default, "mumu", true);
        var incident = FeedbackReceipt.Create(FeedbackSample() with
            { Platform = "mumu", Day = store.Today, Status = "disconnected", Fps = "unknown" }, "disconnect") with
            { Note = "游戏闪退", Trace = latest.Last };
        Check(latest.Last.Any(x => x.Event == "mumu_signal" && x.Detail == "segv") &&
            latest.Last.Any(x => x.Event == "mumu_agent" && x.Detail == "reuse") && incident.Valid(),
            "Python summary can be included as a standalone feedback attachment");
        store.AddFeedback(incident);
        using var capture = port == null ? new Transport() : null;
        var delivery = new ExperienceDelivery(store, port == null ? Sink : new Uri($"http://127.0.0.1:{port}/"), capture);
        await delivery.Flush(default);
        Check(store.Read().Sent == store.Today && store.Read().Pending.Count == 0, "report acknowledged");
        Check(store.Read().Feedback.Count == 2 &&
            store.Read().Feedback.All(x => x is { Sent: true, Trace.Length: 0, Note.Length: 0 }),
            "confirmed content is purged locally");
        store.ClearFeedback([ticket.Key, incident.Key]);
        store.Configure(state.Revision, []);
        await delivery.Flush(default);
        Check(store.Read().Erasures.Count == 0, "deletions acknowledged");
        if (capture != null)
        {
            CheckJournalRequests(capture, state.Secret!, ticket.Key, incident.Key);
            Console.WriteLine("PASS_EXPERIENCE_OFFLINE synthetic journals, feedback and separate deletions");
        }
    }

    private static FeedbackObservation FeedbackSample(bool stale = false)
    {
        using var doc = JsonDocument.Parse(JsonSerializer.Serialize(new
        {
            effective_connection_config = new { platform = "native_pc", serial = Private },
            status = "live", player = Private, game_fps = new { pid = 12345, fps = 73 }
        }));
        return FeedbackObservation.Freeze(doc.RootElement, false, stale, "FPS 24.5",
            ExperienceContract.Day(Start), Version);
    }

    private static void DiagnosticSlice(string root)
    {
        var at = Start.AddSeconds(35);
        var trace = FeedbackDiagnostics.Read(root, RunId, at, default);
        var lag = FeedbackDiagnostics.Relevant(trace, "lag");
        Check(lag.Any(x => x.Event == "fps" && x.Detail == "low") &&
            lag.All(x => x.Event != "history" && x.Ago % 5 == 0), "only relevant diagnostics, bucketed times");
        Check(FeedbackDiagnostics.Relevant(trace, "history").Any(x => x.Detail == "written") &&
            FeedbackDiagnostics.Relevant(trace, "disconnect").All(x => x.Detail != "mumu" && x.Event != "fps"),
            "correct category and run only");
        Check(FeedbackDiagnostics.Read(root, RunId, Start.AddMinutes(20), default).Length == 0 &&
            FeedbackDiagnostics.Read(root, RunId, Start, default).Length == 0, "no old or future diagnostics");
        var file = FileFor(Path.Combine(root, "diag", "captures"), 'd');
        File.WriteAllLines(file, [Header(debug:true), Row("history_error", new { utc = at })]);
        Check(FeedbackDiagnostics.Read(Path.Combine(root, "diag"), RunId, at, default).Length == 0,
            "debug captures excluded");
        File.WriteAllLines(file, [Header(), .. Enumerable.Range(1, 27).Select(i => Row("capture_error",
            new { utc = at.AddSeconds(-i), error_type = Private, pid = 123456789 })), Row("debug_mode", new { }),
            Row("history_error", new { utc = at })]);
        var sliced = FeedbackDiagnostics.Relevant(FeedbackDiagnostics.Read(Path.Combine(root, "diag"),
            RunId, at, default), "other");
        Check(sliced.Length == 24 && sliced.All(x => x.Detail == "other") &&
            FeedbackDiagnostics.ValidTrace("other", sliced), "bounded, sorted, no raw error strings or debug rows");
        Check(!FeedbackDiagnostics.ValidTrace("lag", [new(2,"fps","low")]) &&
            !FeedbackDiagnostics.ValidTrace("lag", [new(5,"fps",Private)]) &&
            !FeedbackDiagnostics.ValidTrace("lag", [new(5,"history","written")]) &&
            !FeedbackDiagnostics.ValidTrace("lag", [new(0,"fps","low"),new(5,"fps","high")]),
            "reject altered, irrelevant or unsorted diagnostic details");
        Check(FeedbackDiagnostics.ValidNote("切换 HUD 后没有更新，重启可恢复。") &&
            new[] { Private, " UID 123", "a@b.com", "C:\\abc", "123 4567", "example.com", "x\ny" }
                .All(x => !FeedbackDiagnostics.ValidNote(x)), "description constraints");
    }

    private static void DiagnosticContext(string root)
    {
        var at = Start.AddMinutes(4);
        var folder = Path.Combine(root, "context");
        var file = FileFor(Path.Combine(folder, "captures"), 'a');
        DiagnosticEvent[] Read(string category) =>
            FeedbackDiagnostics.Relevant(FeedbackDiagnostics.Read(folder, RunId, at, default), category);
        string Health(int ago, string phase, int generation, string code) => Row("capture_health",
            new { utc = at.AddSeconds(-ago), phase, generation, code, gap_ms = 15000 });

        File.WriteAllLines(file, [Header(),
            Row("connected", new { utc = at.AddSeconds(-115) }),
            Row("connection_failed", new { utc = at.AddSeconds(-110), code = "native_permission_denied",
                error_type = "SampleUnavailable", reason = Private }),
            Row("observer_error", new { utc = at.AddSeconds(-105), code = "loader_verification_timeout" }),
            Row("connection_failed", new { utc = at.AddSeconds(-100), code = "android_build_unsupported" }),
            Row("connection_failed", new { utc = at.AddSeconds(-95), error_type = "PermissionError" }),
            .. Enumerable.Range(0, 30).Select(i => Row("connection_failed", new
                { utc = at.AddSeconds(-90 + 3 * i), code = Private, reason = "PermissionError" }))]);
        var context = Read("disconnect");
        Check(context.Length == 24 && FeedbackDiagnostics.ValidTrace("disconnect", context) &&
            context[0] == new DiagnosticEvent(115, "connected", "ok") &&
            context[1] == new DiagnosticEvent(105, "observer_error", "timeout") &&
            context[2] == new DiagnosticEvent(100, "connection_failed", "unsupported") &&
            context[3] == new DiagnosticEvent(95, "connection_failed", "permission") &&
            context[4].Ago == 60 && context[^1].Ago == 0 && context.Skip(4).All(x => x.Detail == "other"),
            "keep the latest distinct evidence and fill the remaining slots with the newest repeats");
        Check(Read("lag").Length == 0, "reserve context only after filtering by issue");

        File.WriteAllLines(file, [Header(),
            Row("connection_failed", new { utc = at, error_type = "SampleUnavailable", code = "native_permission_denied" }),
            Row("capture_error", new { utc = at, error_type = "TimeoutExpired" }),
            Row("connection_failed", new { utc = at, code = "native_root_required", reason = "timeout" })]);
        Check(Read("disconnect").Select(x => x.Detail).SequenceEqual(["permission", "timeout", "other"]),
            "classify known codes and exception types without guessing from messages");

        File.WriteAllLines(file, [Header(), Health(150, "stale", 1, "read_failed"),
            Health(119, "still_stale", 1, "callback_busy"), Health(89, "still_stale", 1, "observer_retry"),
            Health(86, "recovered", 1, "observer_retry"), Health(80, "stale", 1, "read_failed"),
            Health(50, "still_stale", 1, "mapping_unavailable"),
            Health(40, "still_stale", 2, "publication_delay"),
            Row("connected", new { utc = at.AddSeconds(-35) }), Health(30, "still_stale", 2, "sample_gap"),
            Row("capture_error", new { utc = at.AddSeconds(-28), error_type = "TimeoutError" }),
            Health(20, "still_stale", 2, "read_failed"),
            Row("capture_health", new { utc = at.AddSeconds(-16), phase = "still_stale", generation = 2 }),
            Health(15, "still_stale", -1, "observer_retry")]);
        File.WriteAllLines(FileFor(Path.Combine(folder, "captures"), 'a', 2),
            [Header(), Health(2, "still_stale", 2, "native_clock_busy")]);
        var health = Read("lag");
        Check(FeedbackDiagnostics.ValidTrace("lag", health) && health.SequenceEqual([
            new DiagnosticEvent(85, "stale", "observer_retry"), new DiagnosticEvent(85, "recovered", "over_10s"),
            new DiagnosticEvent(50, "stale", "mapping_unavailable"), new DiagnosticEvent(40, "stale", "publication_delay"),
            new DiagnosticEvent(30, "stale", "sample_gap"), new DiagnosticEvent(25, "capture_error", "timeout"),
            new DiagnosticEvent(20, "stale", "read_failed"), new DiagnosticEvent(0, "stale", "native_clock_busy")]),
            "one observation per continuing stall, isolated across recoveries, generations, connections and segments");
        Check(health.All(x => !x.Describe().Contains('_')), "localized reasons in the preview");
    }

    private static Dictionary<string, string> Incident() => new()
    {
        ["mumu_exit"] = "native_crash", ["mumu_stage"] = "playing", ["mumu_observer"] = "ready",
        ["mumu_evidence"] = "both", ["mumu_android"] = "12", ["mumu_module"] = "unity",
        ["mumu_since_ready"] = "5_to_30s", ["mumu_signal"] = "segv"
    };

    private static Dictionary<string, string> SelfExit() => new()
    {
        ["mumu_exit"] = "self_exit", ["mumu_stage"] = "attaching", ["mumu_observer"] = "failed",
        ["mumu_evidence"] = "exit_info", ["mumu_android"] = "15",
        ["mumu_attach"] = "first_in_worker", ["mumu_attach_step"] = "session", ["mumu_exit_code"] = "zero"
    };

    private static void MuMuDiagnostics(string root)
    {
        var at = Start.AddDays(2);
        var folder = Path.Combine(root, "incident");
        var file = FileFor(Path.Combine(folder, "captures"), 'a');
        var side = Path.Combine(folder, "captures", "mumu-last-incident.json");
        FeedbackPreview Read(bool debug = false, string platform = "mumu") =>
            FeedbackDiagnostics.ReadPreview(folder, RunId, at, default, platform, debug);
        void Save(int seconds, string run, object details) => File.WriteAllText(side, JsonSerializer.Serialize(
            new { schema = 1, desktop_run_id = run, utc = at.AddSeconds(-seconds), details }));
        var suspect = Incident();
        suspect.Add("source", Private);
        File.WriteAllLines(file, [Header(),
            Row("mumu_incident", new { utc = at.AddSeconds(-90), details = new
                { mumu_exit = "unknown", mumu_stage = "idle", mumu_observer = "disabled",
                  mumu_android = "15", mumu_evidence = "conflict" } }),
            Row("mumu_incident", new { utc = at.AddSeconds(-86), details = Incident(), raw = Private }),
            Row("mumu_incident", new { utc = at.AddSeconds(-80), details = suspect }),
            .. Enumerable.Range(0, 40).Select(i => Row("connection_failed", new
                { utc = at.AddSeconds(-79 + i), code = Private }))]);
        var preview = Read();
        var selected = FeedbackDiagnostics.Relevant(preview.Current, "disconnect", "mumu");
        Check(selected.Length == 24 && selected.Take(8).SequenceEqual(preview.Last) &&
            selected.Take(8).All(x => x.Ago == 85 && x.Describe().Contains("85 秒") &&
                !x.Describe().Contains('_')) &&
            selected.Skip(8).All(x => x.Event == "connection_failed") &&
            FeedbackDiagnostics.ValidTrace("disconnect", selected, "mumu"),
            "retain one complete newest valid incident across a reconnect storm");
        Check(FeedbackDiagnostics.Relevant(preview.Current, "lag", "mumu").Length == 0 &&
            FeedbackDiagnostics.Relevant(preview.Current, "other", "native_pc").All(x => !MuMuIncident.IsField(x)) &&
            Read(platform:"native_pc").Last.Length == 0 && Read(true).Current.Length == 0 && Read(true).Last.Length == 0,
            "bounded to supported issues and MuMu, no debug journal reads");
        var sample = FeedbackSample() with { Platform = "mumu" };
        var ticket = FeedbackReceipt.Create(sample, "other") with { Trace = selected };
        string body = Encoding.UTF8.GetString(ticket.Encode());
        Check(body.Contains("mumu_exit") && !body.Contains(Private) && !body.Contains(RunId) &&
            !body.Contains("utc") && !body.Contains("desktop_run_id"), "only typed fields reach the ticket");
        var values = preview.Last;
        Check(!(ticket with { Observation = FeedbackSample() }).Valid() &&
            !(ticket with { Issue = "lag" }).Valid() &&
            !(ticket with { Trace = [.. values, values[0]] }).Valid() &&
            !(ticket with { Trace = values.Skip(1).ToArray() }).Valid() &&
            !(ticket with { Trace = [values[0] with { Ago = 90 }, .. values.Skip(1)] }).Valid() &&
            !(ticket with { Trace = [.. values, new(85, "mumu_recency", "under_1h")] }).Valid(),
            "invalid platform, issue, duplicate, partial, split or misdated incident groups are rejected");
        var extra = Incident();
        extra["mumu_thread"] = "observer";
        extra["mumu_attach"] = "repeat_in_worker";
        Save(5, RunId, extra);
        Check(Read(true).Last.Length == 10 && Read(true).Last.Any(x => x.Describe().Contains("再次")) &&
            Read(true).Last.Any(x => x.Event == "mumu_thread" && x.Describe().Contains("观察器")),
            "allow only the categories of the crashing thread and same-process attach attempt");
        extra["mumu_attach_step"] = "ready";
        Save(5, RunId, extra);
        Check(Read(true).Last.Any(x => x.Event == "mumu_attach_step" && x.Detail == "ready"),
            "keep the last observed step even when no self-exit code applies");
        foreach (var (mode, label) in new[] { ("first", "首次加载"), ("reuse", "复用原服务"),
            ("conflict", "归属冲突"), ("waiting", "等待中") })
        {
            var details = Incident();
            details["mumu_agent"] = mode;
            if (mode is "conflict" or "waiting")
            {
                details.Remove("mumu_since_ready");
                details["mumu_observer"] = "waiting";
            }
            Save(5, RunId, details);
            Check(Read(true).Last.Any(x => x.Event == "mumu_agent" && x.Describe().Contains(label)),
                "display the agent's service ownership independently of the worker attempt");
        }
        extra.Remove("mumu_module");
        extra["mumu_evidence"] = "exit_info";
        Save(5, RunId, extra);
        Check(Read(true).Last.Length == 0, "an exit summary alone cannot identify a crashing thread");

        foreach (var (step, label) in new[] { ("session", "建立会话"), ("prepare_script", "准备脚本"),
            ("create_script", "创建脚本"), ("load_script", "加载脚本"), ("wait_ready", "等待就绪"), ("ready", "已就绪") })
        {
            var details = SelfExit();
            details["mumu_attach_step"] = step;
            if (step == "ready")
            {
                details["mumu_stage"] = "idle";
                details["mumu_observer"] = "ready";
            }
            Save(5, RunId, details);
            var trace = FeedbackDiagnostics.Relevant(Read().Current, "disconnect", "mumu");
            var progress = trace.Single(x => x.Event == "mumu_attach_step");
            Check(progress.Detail == step && progress.Describe().Contains(label) &&
                progress.Describe().Contains("最后到达") && progress.Describe().Contains("无法据此判断退出原因") &&
                trace.Single(x => x.Event == "mumu_exit_code").Describe().Contains("退出码 · 0") &&
                (ticket with { Issue = "disconnect", Trace = trace }).Valid(),
                "display the last step separately from the exit cause and preserve the zero exit code bucket");
        }
        var oldExit = SelfExit();
        oldExit.Remove("mumu_exit_code");
        oldExit.Remove("mumu_attach_step");
        Save(5, RunId, oldExit);
        var legacy = Read(true).Last;
        Check(legacy.Length == 6 && (ticket with { Trace = legacy }).Valid(),
            "older self exits need neither an exit code nor a last step");
        oldExit.Remove("mumu_attach");
        oldExit["mumu_exit_code"] = "nonzero";
        Save(3600, RunId, oldExit);
        var codeOnly = Read(true).Last;
        Check(codeOnly.Any(x => x.Event == "mumu_exit_code" && x.Describe().Contains("非零")) &&
            (ticket with { Trace = codeOnly }).Valid(),
            "a nonzero self exit can be reported without an observer attempt");
        foreach (var (field, value) in new[] { ("mumu_attach", ""), ("mumu_attach_step", Private),
            ("mumu_exit", "user_requested"), ("mumu_exit_code", "0") })
        {
            var invalid = SelfExit();
            if (value.Length == 0) invalid.Remove(field);
            else invalid[field] = value;
            Save(5, RunId, invalid);
            var trace = invalid.Select(pair => new DiagnosticEvent(5, pair.Key, pair.Value)).ToArray();
            Check(Read(true).Last.Length == 0 && !(ticket with { Trace = trace }).Valid(),
                "reject invalid step or exit code provenance in both preview and ticket: " + field);
        }

        File.WriteAllLines(file, [Header(),
            Row("worker_started", new { utc = at.AddMinutes(-3), connection_outcomes = true }),
            Row("connected", new { utc = at.AddSeconds(-70) }),
            Row("lifecycle_state", new { utc = at.AddSeconds(-65), state = "sample" }),
            Row("capture_connected", new { utc = at.AddSeconds(-60) }),
            Row("first_sample", new { utc = at.AddSeconds(-55) })]);
        Check(Read().Current.SequenceEqual([new DiagnosticEvent(60, "connected", "ok"),
            new DiagnosticEvent(55, "sample", "seen")]), "new journals distinguish transport from confirmed acquisition");

        foreach (var (field, value) in new[] { ("mumu_exit", "user_requested"), ("mumu_exit", "java_crash"),
            ("mumu_signal", Private), ("mumu_agent", Private), ("mumu_agent", "waiting"),
            ("mumu_observer", "disabled"), ("mumu_evidence", "exit_info"),
            ("mumu_evidence", "conflict"), ("mumu_recency", "under_1h"), ("mumu_android", "11") })
        {
            var invalid = Incident();
            invalid[field] = value;
            Save(5, RunId, invalid);
            Check(Read(true).Last.Length == 0, "reject contradictory or untrusted " + field);
        }
        foreach (var (exit, evidence) in new[] { ("unknown", "conflict"), ("still_running", "process_check"),
            ("low_memory", "exit_info"), ("java_crash", "crash_log"), ("unverified", "unavailable") })
        {
            Save(5, RunId, new { mumu_exit = exit, mumu_evidence = evidence, mumu_observer = "unknown",
                mumu_android = "unknown", mumu_stage = "connecting" });
            var last = Read(true).Last;
            Check(last.Length == 5 && last[0].Detail == exit,
                "keep exit evidence distinct from native crashes and omit unsupported optional fields");
        }
        File.WriteAllLines(file, [Header(), Row("connected", new { utc = at })]);
        Save(9, RunId, Incident());
        Check(Read().Current.Count(MuMuIncident.IsField) == 8 && Read(true).Current.Length == 0 &&
            Read(true).Last.Length == 8, "only normal same-run preview can include the recent summary automatically");
        Save(9, new string('1', 32), Incident());
        Check(Read().FromOtherRun && Read().Current.Length == 1 && Read().Last.All(x => x.Ago == 5),
            "recent summary from another run remains a separate opt-in");
        foreach (var seconds in new[] { -1, 86400, 86401 })
        {
            Save(seconds, RunId, Incident());
            Check(Read().Last.Length == 0, "reject future or expired summaries");
        }
        foreach (var seconds in new[] { 120, 121, 3599, 3600, 86399 })
        {
            Save(seconds, RunId, Incident());
            var last = Read().Last;
            Check(last.All(x => x.Ago == 120) && FeedbackDiagnostics.ValidTrace("other", last, "mumu") &&
                (seconds == 120 ? last.Length == 8 && Read().Current.Length == 9 :
                last.Length == 9 && Read().Current.Length == 1 &&
                last[^1].Detail == (seconds < 3600 ? "under_1h" : "1_to_24h") &&
                !FeedbackDiagnostics.ValidTrace("other", [.. last, new(0,"connected","ok")], "mumu")),
                "hour buckets are separate from the ordinary two-minute preview");
        }
        foreach (string malformed in new[] { "{", new string('a', 8200), "{\"schema\":1,\"details\":{}}" })
        {
            File.WriteAllText(side, malformed);
            Check(Read().Last.Length == 0 && Read().Current.Length == 1, "invalid summary cannot block normal feedback");
        }
    }

    private static async Task Feedback(string root)
    {
        var clock = new Clock();
        var store = new ExperienceStore(Path.Combine(root, "feedback"), false, clock);
        var no = store.Configure("", []);
        var origin = ExperienceDeployment.Parse("https://experience.invalid/arkdps/experience/", "Test");
        using var transport = new Transport();
        var delivery = new ExperienceDelivery(store, origin.Origin, transport);
        var first = FeedbackReceipt.Create(FeedbackSample(), "lag");
        var second = FeedbackReceipt.Create(FeedbackSample(true), "stalled");
        Check(first.Key != second.Key && first.Observation.Fps == "low" && second.Observation.Fps == "unknown",
            "independent feedback tickets and stale readings");
        store.AddFeedback(first);
        store.AddFeedback(second);
        Check(store.Read().Secret == null && store.Read().Revision == no.Revision && transport.Sent.Count == 0,
            "one-off approval does not enroll or send during play");
        await delivery.Flush(default);
        Check(transport.Sent.Count == 2 && transport.Sent.All(s => s.Path == "/arkdps/experience/v1/feedback") &&
            store.Read().Feedback.All(f => f.Sent), "scoped service origin and feedback receipt");
        Check(!transport.Sent.Any(s => new[] { first.Key, second.Key, Private, "experience_id", "pid", "serial",
            "24.5", "player" }.Any(s.Body.Contains)), "no raw state fields, exact reading or enrollment id");
        await delivery.Flush(default);
        Check(transport.Sent.Count == 2, "feedback not sent twice");
        var joined = store.Configure(no.Revision, ExperienceContract.Groups);
        store.ClearFeedback([first.Key]);
        await delivery.Flush(default);
        Check(transport.Sent.Last().Path.EndsWith("/forget") && store.Read().Secret == joined.Secret &&
            store.Read().Feedback.Single().Key == second.Key, "feedback deletion leaves plan and other reports intact");
        var planOff = store.Configure(joined.Revision, []);
        Check(planOff.Feedback.Single().Key == second.Key, "plan and feedback have separate consent");
        var lost = FeedbackReceipt.Create(FeedbackSample(), "lag") with { Note = "帧率低", Trace = [new(0,"fps","low")] };
        store.AddFeedback(lost);
        clock.Now = Start.AddDays(ExperienceContract.PendingDays);
        var retained = store.LoadForStartup().Feedback.Single(x => x.Key == lost.Key);
        Check(!retained.Due(store.Today) && retained.Note.Length == 0 && retained.Trace.Length == 0 &&
            retained.Reference == lost.Reference, "unconfirmed submission keeps only deletion capability after retry window");
        clock.Now = Start.AddDays(ExperienceContract.FeedbackDays);
        Check(store.LoadForStartup().Feedback.Count == 0, "one-time receipts expire");
    }

    private static void Ui(string root)
    {
        if (Application.Current == null) { var app = new App(); app.InitializeComponent(); }
        var store = new ExperienceStore(Path.Combine(root,"ui"), false, new Clock());
        var deploy = new ExperienceDeployment(Sink, "ArkDPS 项目组 · https://github.com/ChildeRolando/ArkDPS/issues");
        var cancelled = new ExperienceStore(Path.Combine(root, "cancelled"), false, new Clock());
        var refusal = new ExperienceWindow(cancelled, cancelled.Read(), deploy).FinishInvitation();
        Check(refusal.Decided && !refusal.Enabled && cancelled.Read().Secret == null && refusal.Erasures.Count == 0,
            "dismissal records refusal without an identifier or delivery");
        var dialog = new ExperienceWindow(store, store.Read(), deploy);
        static bool PublicCopy(string text) =>
            !text.Contains(Sink.Host, StringComparison.OrdinalIgnoreCase) &&
            !text.Contains("未满") && !text.Contains("周岁");
        bool PlanCopy(ExperienceWindow view) =>
            PublicCopy(view.Purpose.Text + view.Disclosure.Text + view.Basis.Text + view.ControlInfo.Text) &&
            view.ControlInfo.Text.Contains(deploy.Contact) && view.Disclosure.Text.Contains("绝不会") &&
            view.Disclosure.Text.Contains("个人隐私信息") && view.Disclosure.Text.Contains("游戏账号") &&
            view.Basis.Text.Contains("随机标识") && view.Basis.Text.Contains("原始日志");
        Check(PlanCopy(dialog) && dialog.Purpose.Text.Contains("自愿"),
            "invitation explains privacy without exposing the delivery host");
        Check(dialog.Decision == null && !store.Read().Decided && dialog.DataList.Items.Count == 6 &&
            (string)dialog.Back.Content == "不同意" && (string)dialog.SavePlan.Content == "同意加入" &&
            dialog.Back.IsCancel && !dialog.SavePlan.IsDefault, "viewing is not consent, explicit binary choice");
        Render(dialog, "invite", 600, 660);
        Check(dialog.Payload.Text.Contains("pc_fps_high") && dialog.Payload.Text.Contains("connection_attempt") &&
            !store.Read().Enabled, "read-only preview of the full plan");
        dialog.Preview.IsExpanded = true;
        Render(dialog, "narrow", 360, 520);
        dialog.SavePlan.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        var state = store.Read();
        Check(state.Enabled && state.Groups.SequenceEqual(ExperienceContract.Groups),
            "one click opts in to the listed items");
        for (int i = 0; i < 2; i++)
        {
            using var run = store.Begin(state.Revision, Version, "existing", "selected")!;
            run.Report.Add("pc_fps_mid", i + 1);
            run.Report.Outcome = "complete";
            store.Complete(run);
        }
        var settings = new ExperienceWindow(store, store.Read(), deploy);
        Check(PlanCopy(settings) && settings.Disclosure.Text == dialog.Disclosure.Text,
            "management repeats the privacy commitment and public contact");
        Check(settings.Management.Visibility == Visibility.Visible && settings.DataList.Items.Count == 6 &&
            settings.SavePlan.Visibility == Visibility.Collapsed, "settings display consent");
        Render(settings,"settings",600,660);
        Check(settings.PreviewLabel.Text.Contains("2 份待发送，下次正常退出") &&
            !settings.PreviewLabel.Text.Contains("已成功"), "preview explains the first send opportunity");
        Check(settings.ReportPicker.Items.Count == 2 && settings.Payload.Text.Contains("\"pc_fps_mid\": 2") &&
            !settings.Payload.Text.Contains(state.Secret!), "queued report preview without deletion secret");
        settings.ReportPicker.SelectedIndex = 1;
        Check(settings.Payload.Text.Contains("\"pc_fps_mid\": 1"), "older pending report is inspectable");
        using var active = store.Begin(state.Revision, Version, "existing", "selected")!;
        settings.Leave.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(!store.Read().Enabled && store.Read().Erasures.Count == 1 && store.Read().Pending.Count == 0 &&
            !store.Complete(active), "withdraw during active session drops all summaries");
        var returning = new ExperienceWindow(store, store.Read(), deploy);
        returning.SavePlan.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(store.Read().Groups.SequenceEqual(ExperienceContract.Groups) && store.Read().Secret != state.Secret,
            "explicit full consent uses a new identifier");
        var preview = new ExperienceStore(Path.Combine(root, "preview"), true, new Clock());
        var local = new ExperienceWindow(preview, preview.Read(), new(null, ""));
        Render(local, "local-preview", 600, 660);
        local.SavePlan.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(preview.Read().Enabled && preview.Read().Secret != store.Read().Secret &&
            (string)local.SavePlan.Content == "开启本机预览", "local preview is separate from network consent");
        DiagnosticEvent[] events = [new(25, "fps", "low"), new(15, "stale", "callback_busy"),
            new(10, "recovered", "5_to_10s"), new(5, "history", "error")];
        var once = new FeedbackWindow(cancelled, deploy, FeedbackSample(), preview: new(events, []));
        Check(PublicCopy(once.Disclosure.Text + once.NoteHint.Text) && once.Disclosure.Text.Contains(deploy.Contact) &&
            once.Disclosure.Text.Contains("「仅发问题」不附带日志") && once.Disclosure.Text.Contains("脱敏记录") &&
            once.NoteHint.Text.Contains("描述会随反馈发送") && once.NoteHint.Text.Contains("个人信息"),
            "one-time feedback distinguishes typed details from optional redacted diagnostics");
        Check(!once.SendOnce.IsEnabled && once.Options.Children.Count == 6 && !cancelled.Read().Enabled,
            "no preselection or implicit enrollment");
        ((RadioButton)once.Options.Children[0]).IsChecked = true;
        Check(once.SendOnce.IsEnabled && once.Summary.Text.Contains("低于 30 FPS") &&
            cancelled.Read().Feedback.Count == 0, "selecting a reason is not approval");
        once.Description.Text = "user@example.com";
        Check(!once.SendOnce.IsEnabled && !once.WithTrace.IsEnabled, "reject contact details before sending");
        once.Description.Text = "打开侧栏后画面卡住，几秒后恢复。";
        RenderFeedback(once, "feedback", 566, 640);
        Check(once.WithTrace.IsEnabled && !once.TraceLines.Text.Contains("战绩保存"), "relevant preview only");
        once.PreviewTrace.IsExpanded = true;
        RenderFeedback(once, "feedback-trace", 566, 748);
        RenderFeedback(once, "feedback-trace-narrow", 340, 508);
        once.SendOnce.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(!once.SendOnce.IsEnabled && cancelled.Read().Feedback.Count == 1 && cancelled.Read().Secret == null,
            "consent sends only a separate feedback ticket");
        var plain = cancelled.Read().Feedback.Single();
        Check(plain.Trace.Length == 0 && plain.Note == once.Description.Text &&
            !Encoding.UTF8.GetString(plain.Encode()).Contains("trace"), "preview is never implicit attachment");
        once.History.IsExpanded = true;
        RenderFeedback(once, "feedback-narrow", 340, 480);
        once.Forget.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(cancelled.Read().Feedback.Count == 0 && cancelled.Read().Erasures.Count == 1,
            "withdraw an unsent feedback receipt");
        var explicitLog = new FeedbackWindow(cancelled, deploy, FeedbackSample(), preview: new(events, []));
        ((RadioButton)explicitLog.Options.Children[0]).IsChecked = true;
        ((RadioButton)explicitLog.Options.Children[3]).IsChecked = true;
        explicitLog.WithTrace.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        var saved = cancelled.Read().Feedback.Single();
        Check(saved.Issue == "history" && saved.Trace.SequenceEqual(events.Skip(1)) &&
            !cancelled.Read().Enabled, "attached exactly the new issue preview without joining");

        var incidentStore = new ExperienceStore(Path.Combine(root, "ui-incidents"), false, new Clock());
        var previous = Incident().Select(x => new DiagnosticEvent(120, x.Key, x.Value))
            .Append(new DiagnosticEvent(120, "mumu_recency", "under_1h")).ToArray();
        var recent = new DiagnosticEvent(10, "connection_failed", "timeout");
        var incident = new FeedbackWindow(incidentStore, deploy, FeedbackSample() with { Platform = "mumu" },
            preview: new([recent], previous, true));
        ((RadioButton)incident.Options.Children[4]).IsChecked = true;
        Check(incident.UseIncident.Visibility == Visibility.Visible &&
            incident.UseIncident.IsChecked != true && incident.TraceLines.Text == recent.Describe() &&
            incidentStore.Read().Feedback.Count == 0, "past incident is not attached by category selection");
        incident.UseIncident.IsChecked = true;
        Check(incident.TraceLines.Text.Contains("原生崩溃") && incident.TraceLines.Text.Contains("SIGSEGV") &&
            incident.TraceLines.Text.Contains("1 小时") && !incident.TraceLines.Text.Contains("120 秒") &&
            !incident.TraceLines.Text.Contains("连接失败"), "preview one hour-bucketed incident without unrelated context");
        incident.PreviewTrace.IsExpanded = true;
        RenderFeedback(incident, "mumu-summary-narrow", 340, 508);
        ((RadioButton)incident.Options.Children[2]).IsChecked = true;
        Check(incident.UseIncident.Visibility == Visibility.Collapsed && !incident.WithTrace.IsEnabled,
            "changing issues clears prior incident selection");
        ((RadioButton)incident.Options.Children[5]).IsChecked = true;
        Check(incident.UseIncident.IsChecked != true && incident.TraceLines.Text == recent.Describe(),
            "the older summary is a separate choice each time");
        incident.UseIncident.IsChecked = true;
        incident.WithTrace.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(incidentStore.Read().Feedback.Single().Trace.SequenceEqual(previous) &&
            !incidentStore.Read().Enabled, "explicit attachment contains just the selected incident");
        var summaryOnly = new FeedbackWindow(incidentStore, deploy, FeedbackSample() with { Platform = "mumu" },
            preview: new([], previous, true));
        ((RadioButton)summaryOnly.Options.Children[4]).IsChecked = true;
        Check(summaryOnly.UseIncident.Visibility == Visibility.Visible && !summaryOnly.WithTrace.IsEnabled &&
            summaryOnly.TraceLines.Text == "", "debug or previous-run summaries need explicit preview selection");
        summaryOnly.UseIncident.IsChecked = true;
        Check(summaryOnly.WithTrace.IsEnabled && summaryOnly.TraceLines.Text.Contains("SIGSEGV"),
            "a summary can be selected even when ordinary logs are unavailable");
        summaryOnly.SendOnce.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(incidentStore.Read().Feedback.Last().Trace.Length == 0,
            "previewing a saved summary never implies consent to attach it");

        var selfExit = SelfExit().Select(x => new DiagnosticEvent(5, x.Key, x.Value)).ToArray();
        var progress = new FeedbackWindow(incidentStore, deploy, FeedbackSample() with { Platform = "mumu" },
            preview: new([], selfExit, true));
        ((RadioButton)progress.Options.Children[4]).IsChecked = true;
        progress.UseIncident.IsChecked = true;
        progress.PreviewTrace.IsExpanded = true;
        Check(progress.WithTrace.IsEnabled && progress.TraceLines.Text.Contains("应用自行退出") &&
            progress.TraceLines.Text.Contains("退出码 · 0") && progress.TraceLines.Text.Contains("建立会话") &&
            progress.TraceLines.Text.Contains("无法据此判断退出原因") && !progress.TraceLines.Text.Contains("崩溃"),
            "a self exit is not presented as a crash or attributed to the observer's last step");
        RenderFeedback(progress, "mumu-self-exit-narrow", 340, 508, showTrace: true);
    }

    private static void RenderFeedback(FeedbackWindow dialog, string label, int w, int h, bool showTrace = false)
    {
        var surface = (FrameworkElement)dialog.Content;
        surface.Measure(new Size(w,h));
        surface.Arrange(new Rect(0,0,w,h));
        surface.UpdateLayout();
        if (showTrace)
        {
            dialog.TraceLines.BringIntoView();
            surface.UpdateLayout();
        }
        bool Fits(Button b)
        {
            var p = b.TranslatePoint(new Point(), surface);
            return b.ActualWidth > 0 && b.ActualHeight > 0 && p.X >= 0 && p.Y >= 0 &&
                p.X + b.ActualWidth <= w && p.Y + b.ActualHeight <= h;
        }
        Check(Fits(dialog.Cancel) && (dialog.SendOnce.Visibility == Visibility.Collapsed || Fits(dialog.SendOnce)) &&
            (dialog.WithTrace.Visibility == Visibility.Collapsed || Fits(dialog.WithTrace)) &&
            surface.ActualWidth <= w, "offscreen " + label);
        var output = Environment.GetEnvironmentVariable("ARKDPS_EXPERIENCE_EVIDENCE_DIR");
        if (!string.IsNullOrWhiteSpace(output))
            File.WriteAllBytes(Path.Combine(output, label + ".png"), Screenshot.Capture(surface));
    }

    private static void Render(ExperienceWindow dialog, string label, int w, int h)
    {
        var surface = (FrameworkElement)dialog.Content;
        surface.Measure(new Size(w,h));
        surface.Arrange(new Rect(0,0,w,h));
        surface.UpdateLayout();
        bool Visible(Button button)
        {
            var at = button.TranslatePoint(new Point(), surface);
            return button.ActualWidth > 0 && button.ActualHeight > 0 && at.X >= 0 && at.Y >= 0 &&
                at.X + button.ActualWidth <= w && at.Y + button.ActualHeight <= h;
        }
        Check(surface.ActualWidth <= w && Visible(dialog.Back) &&
            Visible(dialog.Management.Visibility == Visibility.Visible ? dialog.Leave : dialog.SavePlan), "offscreen " + label);
        var output = Environment.GetEnvironmentVariable("ARKDPS_EXPERIENCE_EVIDENCE_DIR");
        if (string.IsNullOrWhiteSpace(output)) return;
        Directory.CreateDirectory(output);
        File.WriteAllBytes(Path.Combine(output, label + ".png"), Screenshot.Capture(surface));
    }
}
