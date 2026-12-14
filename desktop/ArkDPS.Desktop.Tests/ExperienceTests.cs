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

// Tests use only temporary fixtures. No real journal, GUI input, game or release endpoint.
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
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            Check(request.Method == HttpMethod.Post && request.RequestUri!.Host == Sink.Host, "fixed destination");
            Sent.Add((request.RequestUri!.AbsolutePath, await request.Content!.ReadAsStringAsync(ct).ConfigureAwait(false)));
            if (Stall) await Task.Delay(Timeout.Infinite, ct).ConfigureAwait(false);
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
            Consent(root);
            Task.Run(() => Delivery(root)).GetAwaiter().GetResult();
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
        await session.Finish(root, RunId, true, false).ConfigureAwait(false);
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
        await session.Finish(root, RunId, true, false).ConfigureAwait(false);
        Check(watch.Elapsed.TotalSeconds < 2 && store.Read().Pending.Count == 1, "stuck receiver cannot block exit");
        Console.WriteLine($"Timeout fixture returned in {watch.Elapsed.TotalMilliseconds:F0} ms");
    }

    internal static async Task Integration(string root, int port)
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
                report.Count("recovered_10s") == 1, "actual journal contract");
        }
        var warmed = timings.Skip(1).Order().ToArray();
        Check(memory.Last() < 2 * 1024 * 1024, "bounded working allocations for an hour of synthetic FPS records");
        Check(ExperienceContract.Encode(state.Secret!, state.Groups, [run.Report]).Length < 2048,
            "a synthetic hour is reduced to a small report");
        Console.WriteLine(FormattableString.Invariant($"Reducer on 3600 existing FPS rows: cold={timings[0]:F2} ms, warm median={warmed[5]:F2} ms, warm max={warmed[9]:F2} ms, allocated={memory.Last()} B, body={ExperienceContract.Encode(state.Secret!, state.Groups, [run.Report]).Length} B"));
        Check(store.Complete(run), "integration fixture queued");
        var delivery = new ExperienceDelivery(store, new Uri($"http://127.0.0.1:{port}/"));
        await delivery.Flush(default);
        Check(store.Read().Sent == store.Today && store.Read().Pending.Count == 0, "actual loopback receipt");
        store.Configure(state.Revision, []);
        await delivery.Flush(default);
        Check(store.Read().Erasures.Count == 0, "actual loopback erasure");
    }

    private static void Ui(string root)
    {
        if (Application.Current == null) { var app = new App(); app.InitializeComponent(); }
        var store = new ExperienceStore(Path.Combine(root,"ui"), false, new Clock());
        var deploy = new ExperienceDeployment(Sink, "ArkDPS 测试 · contact@example.invalid");
        var cancelled = new ExperienceStore(Path.Combine(root, "cancelled"), false, new Clock());
        var refusal = new ExperienceWindow(cancelled, cancelled.Read(), deploy).FinishInvitation();
        Check(refusal.Decided && !refusal.Enabled && cancelled.Read().Secret == null && refusal.Erasures.Count == 0,
            "dismissal records refusal without an identifier or delivery");
        var dialog = new ExperienceWindow(store, store.Read(), deploy);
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
        Check(settings.Management.Visibility == Visibility.Visible && settings.DataList.Items.Count == 6 &&
            settings.SavePlan.Visibility == Visibility.Collapsed, "settings display consent");
        Render(settings,"settings",600,660);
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
