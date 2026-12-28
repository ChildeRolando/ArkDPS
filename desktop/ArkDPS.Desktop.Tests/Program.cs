using System;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Text.Json;
using ArkDPS.Desktop;

// Headless tests inject ordinary query results and instantiate WPF controls only.
// They never query a real target, show a window, run the app or send input.
internal static class Program
{
    private const uint Pid = 24804;
    private const long Birth = 134397034780587831;
    private const string Root = @"C:\Games\Arknights";
    private static int passed;

    private static JsonElement Config(string platform = "native_pc", string? root = Root) =>
        JsonSerializer.SerializeToElement(new { platform, native_game_root = root });

    private static JsonElement Diagnostic(string platform = "native_pc", string status = "ready_unique",
        bool connected = true, string? root = Root, long? birth = Birth, uint pid = Pid) =>
        JsonSerializer.SerializeToElement(new { platform, status, connection_ok = connected,
            native_game_root = root, process_pid = pid, process_created_filetime = birth });

    private static NativePcWindowCandidate Window(long handle = 100) =>
        new(new nint(handle), Pid, true, true, true, false, false, false, 1280, 720, 1280, 720);

    private static void Check(string name, bool condition)
    {
        if (!condition) throw new InvalidOperationException(name);
        passed++;
    }

    private static void BindPortraitFixture()
    {
        var root = new DirectoryInfo(AppContext.BaseDirectory);
        while (root is not null && !File.Exists(Path.Combine(root.FullName, "assets", "game-assets.json")))
            root = root.Parent;
        App.Root = root?.FullName ?? throw new InvalidOperationException("game asset snapshot not found");
        Check("desktop opens the portrait fixture's bundled snapshot",
            GameAssetPortraits.Pin(App.Root).Split(';').Contains("assets/game-assets.json"));
        using var fixture = JsonDocument.Parse(
            File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Fixtures", "game-assets-hello.json")));
        GameAssetPortraits.Bind(fixture.RootElement);
    }

    private static void CheckStatusTiming()
    {
        long now = 100;
        int reads = 0;
        var jobs = new System.Collections.Generic.List<Action>();
        var writes = new System.Collections.Generic.List<string>();
        var timer = new PerformanceTimings(writes.Add, () => { reads++; return now; }, jobs.Add);
        void Flush()
        {
            long start = timer.Begin();
            now += System.Diagnostics.Stopwatch.Frequency;
            timer.End(PerformanceTimings.Phase.BridgeRead, start);
        }
        timer.StatusAssigned(PerformanceTimings.StaleState.Snapshot);
        Check("no status clock when disabled", reads == 0);
        timer.Enabled = true;
        timer.StatusAssigned(PerformanceTimings.StaleState.Clear);
        now += 2;
        timer.StatusAssigned(PerformanceTimings.StaleState.Clear);
        timer.StatusAssigned(PerformanceTimings.StaleState.Snapshot);
        now += 2;
        timer.StatusAssigned(PerformanceTimings.StaleState.ResponseTimeout);
        timer.StatusAssigned(PerformanceTimings.StaleState.ResponseTimeout);
        Check("only label transitions read the clock", reads == 3 && jobs.Count == 0);
        Flush();
        now += 5;
        timer.StatusAssigned(PerformanceTimings.StaleState.UpdateError);
        timer.StatusAssigned(PerformanceTimings.StaleState.Clear);
        jobs[0]();
        using var row = JsonDocument.Parse(writes[0]);
        var first = row.RootElement.GetProperty("stale_status");
        Check("status snapshots are immutable while writer is pending",
              first.GetProperty("before").GetInt32() == 0 && first.GetProperty("after").GetInt32() == 3 &&
              first.GetProperty("changes_qpc").GetRawText() == "[100,1,102,2,104,3]");
        Flush();
        jobs[1]();
        using var recovery = JsonDocument.Parse(writes[1]);
        var second = recovery.RootElement.GetProperty("stale_status");
        Check("response timeout survives a window until a status is assigned",
              second.GetProperty("before").GetInt32() == 3 && second.GetProperty("after").GetInt32() == 1 &&
              second.GetProperty("changes_qpc")[1].GetInt32() == 4 &&
              second.GetProperty("changes_qpc")[3].GetInt32() == 1);
        for (int i = 0; i < 19; i++) {
            now++;
            timer.StatusAssigned(i % 2 == 0 ? PerformanceTimings.StaleState.Snapshot : PerformanceTimings.StaleState.Clear);
        }
        Flush();
        jobs[2]();
        using var burst = JsonDocument.Parse(writes[2]);
        var full = burst.RootElement.GetProperty("stale_status");
        Check("status overflow counts omissions and carries the exact latest state",
              full.GetProperty("omitted").GetInt32() == 3 && full.GetProperty("changes_qpc").GetArrayLength() == 32 &&
              full.GetProperty("after").GetInt32() == 2 && jobs.Count == 3);
        timer.Enabled = false;
        timer.Enabled = true;
        Flush();
        jobs[3]();
        using var reset = JsonDocument.Parse(writes[3]);
        var empty = reset.RootElement.GetProperty("stale_status");
        Check("reenabling cannot invent a prior status", empty.GetProperty("before").GetInt32() == 0 &&
              empty.GetProperty("after").GetInt32() == 0 && empty.GetProperty("changes_qpc").GetArrayLength() == 0);
    }

    private static void CheckApplyClockPairs()
    {
        long now = 100;
        int reads = 0;
        var jobs = new System.Collections.Generic.List<Action>();
        var writes = new System.Collections.Generic.List<string>();
        var timer = new PerformanceTimings(writes.Add, () => { reads++; return now; }, jobs.Add);
        void Span(PerformanceTimings.Phase phase, long elapsed)
        {
            var start = timer.Begin();
            now += elapsed;
            timer.End(phase, start);
        }
        timer.Enabled = true;
        Span(PerformanceTimings.Phase.ApplyState, 2);
        Span(PerformanceTimings.Phase.BridgeRead, System.Diagnostics.Stopwatch.Frequency);
        for (int i = 0; i < 18; i++) Span(PerformanceTimings.Phase.ApplyState, 3);
        Check("apply timing uses only original endpoints and one queued write", reads == 40 && jobs.Count == 1);
        jobs[0]();
        using var first = JsonDocument.Parse(writes[0]);
        var batch = first.RootElement.GetProperty("apply_state");
        Check("published apply endpoints are separate from the next window",
            batch.GetProperty("version").GetInt32() == 1 && batch.GetProperty("omitted").GetInt32() == 0 &&
            batch.GetProperty("pairs_qpc").GetRawText() == "[100,102]");
        Span(PerformanceTimings.Phase.BridgeRead, System.Diagnostics.Stopwatch.Frequency);
        jobs[1]();
        using var second = JsonDocument.Parse(writes[1]);
        var full = second.RootElement.GetProperty("apply_state");
        var aggregate = second.RootElement.GetProperty("phases").EnumerateArray()
            .Single(row => row.GetProperty("phase").GetString() == "ApplyState");
        Check("apply overflow is bounded and totals still include every call",
            full.GetProperty("omitted").GetInt32() == 2 && full.GetProperty("pairs_qpc").GetArrayLength() == 32 &&
            aggregate.GetProperty("calls").GetInt32() == 18 && aggregate.GetProperty("ticks").GetInt32() == 54);
        Span(PerformanceTimings.Phase.ApplyState, 99);
        timer.Enabled = false;
        timer.Enabled = true;
        Span(PerformanceTimings.Phase.BridgeRead, System.Diagnostics.Stopwatch.Frequency);
        jobs[2]();
        using var last = JsonDocument.Parse(writes[2]);
        Check("an empty or reset window cannot replay old apply endpoints",
            last.RootElement.GetProperty("apply_state").GetProperty("pairs_qpc").GetArrayLength() == 0);
    }

    [STAThread]
    private static void Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "--game-assets-package-case")
        {
            GameAssetPackageTests.Run(args[1]);
            return;
        }
        if (args is ["--upgrade-history-ack", var directory, var signal, var index])
        {
            UpgradeHistoryTests.AcknowledgeChild(directory, signal, int.Parse(index));
            return;
        }
        if (args is ["--upgrade-history", var regression])
        {
            UpgradeHistoryTests.RunRegression(regression);
            return;
        }
        if (args is [] or ["--native-game-directory"]) NativeGameDirectoryTests.Run();
        if (args is ["--native-game-directory"]) return;
        if (args is [] or ["--connection-guidance"]) ConnectionGuidanceTests.Run();
        if (args is ["--connection-guidance"]) return;
        // Host real product resource dictionaries without launching its Application.
        System.Reflection.Assembly.SetEntryAssembly(null);
        System.Windows.Application.ResourceAssembly = typeof(App).Assembly;
        BindPortraitFixture();
        if (args is ["--experience-journals", var journals])
        {
            ExperienceTests.Integration(journals).GetAwaiter().GetResult();
            return;
        }
        if (args is ["--experience-loopback", var port, var folder])
        {
            ExperienceTests.Integration(folder, int.Parse(port)).GetAwaiter().GetResult();
            return;
        }
        if (args is ["--experience"])
        {
            ExperienceTests.Run();
            GameFpsSidebarTests.Run();
            return;
        }
        if (args is ["--refresh-budget"])
        {
            RefreshBudgetTests.Run();
            return;
        }
        if (args is ["--live-trend"])
        {
            LiveTrendTests.Run();
            return;
        }
        if (args is ["--onboarding"])
        {
            OnboardingTests.Run();
            return;
        }
        if (args is ["--render-skins", var snapshot, var output, var skin])
        {
            SkinPreviews.Run(snapshot, output, skin);
            return;
        }
        CheckApplyClockPairs();
        CheckStatusTiming();
        Check("queue unknown is not reported effective", MainWindow.QueueMemoryStatusText(1024,double.NaN,true).Contains("尚未确认实际生效值"));
        Check("queue changed preference waits for game", MainWindow.QueueMemoryStatusText(2048,1024,true).Contains("待下次游戏启动生效"));
        Check("queue matching effective is current", !MainWindow.QueueMemoryStatusText(512,512,true).Contains("待下次"));
        Check("queue other backend not applied", MainWindow.QueueMemoryStatusText(1024,double.NaN,false).Contains("当前后端未应用"));
        Check("queue CLI override does not invent pending restart", MainWindow.QueueMemoryStatusText(512,512,true,1024).Contains("本次启动配置 512") && !MainWindow.QueueMemoryStatusText(512,512,true,1024).Contains("待下次"));
        Check("old component budget remains unknown", MainWindow.QueueMemoryStatusText(2048,double.NaN,true,2048,false).Contains("实际生效值未知") && !MainWindow.QueueMemoryStatusText(2048,double.NaN,true,2048,false).Contains("时应用"));
        long timingClock=1;
        int timingReads=0;
        var timingWrites=new System.Collections.Generic.List<string>();
        var timingJobs=new System.Collections.Generic.List<Action>();
        var timings=new PerformanceTimings(timingWrites.Add,()=>{timingReads++;return timingClock;},timingJobs.Add);
        Check("disabled performance timer does not read clock",timings.Begin()==0 && timingReads==0);
        timings.Enabled=true;
        long timingStart=timings.Begin();
        timingClock+=System.Diagnostics.Stopwatch.Frequency;
        timings.End(PerformanceTimings.Phase.ApplyState,timingStart);
        Check("performance output is deferred",timingJobs.Count==1 && timingWrites.Count==0);
        timingStart=timings.Begin();
        timingClock+=System.Diagnostics.Stopwatch.Frequency;
        timings.End(PerformanceTimings.Phase.ApplyState,timingStart);
        Check("slow sink cannot create a task backlog",timingJobs.Count==1);
        timingJobs[0]();
        Check("performance summary has phase and clock identity",timingWrites.Count==1 &&
            timingWrites[0].Contains("ApplyState") && timingWrites[0].Contains("qpc_frequency"));
        timings.Enabled=false;
        timingReads=0;
        Check("disabled timer stops reading clock again",timings.Begin()==0 && timingReads==0);
        if (args is ["--update-staging"])
        {
            var scratch = Directory.CreateTempSubdirectory("ArkDPS-stage-");
            try
            {
                MainWindow.VerifyUpdateStaging(scratch.FullName, new ReleaseVersion(1, 0, 0, 0))
                    .GetAwaiter().GetResult();
                Console.WriteLine("PASS_UPDATE_STAGING");
            }
            finally { scratch.Delete(true); }
            return;
        }
        if (args is ["--release-notes"])
        {
            ReleaseNotesTests.Run();
            UpgradeHistoryTests.Run();
            return;
        }
        if (args is ["--event-capture-pause"])
        {
            EventCapturePauseTests.Run();
            return;
        }
        var normal = new NativePcWindowResolver(_ => Birth, _ => new[] { Window() });
        Check("unique suitable window", normal.Resolve(Diagnostic(), Config(), 0) is
            { State: NativePcWindowState.Available, Handle: 100 });
        Check("case and trailing root separator", normal.Resolve(Diagnostic(root: Root + "\\"),
            Config(root: Root.ToLowerInvariant()), 0).State == NativePcWindowState.Available);

        int queries = 0;
        var guarded = new NativePcWindowResolver(_ => { queries++; return Birth; },
            _ => throw new InvalidOperationException("window query must not run"));
        foreach (var item in new[] {
            (Diagnostic(), Config("mumu")),
            (Diagnostic(platform: "mumu"), Config()),
            (Diagnostic(status: "error"), Config()),
            (Diagnostic(connected: false), Config()),
            (Diagnostic(root: Root + "-other"), Config()),
            (Diagnostic(root: null), Config()),
            (Diagnostic(), Config(root: "relative")),
            (Diagnostic(birth: null), Config()),
            (Diagnostic(birth: 0), Config()),
            (Diagnostic(pid: 0), Config()),
            (Diagnostic(pid: uint.MaxValue), Config()),
        })
            Check("invalid source/config/identity rejected", guarded.Resolve(item.Item1, item.Item2, 0).State ==
                NativePcWindowState.Unavailable);
        Check("invalid diagnostics do not query", queries == 0);

        var reused = new NativePcWindowResolver(_ => Birth + 1,
            _ => throw new InvalidOperationException("reused PID must not enumerate"));
        Check("adjacent Int64 birth mismatch", reused.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Unavailable);
        int raceQueries = 0;
        var race = new NativePcWindowResolver(_ => ++raceQueries == 1 ? Birth : Birth + 1,
            _ => new[] { Window() });
        Check("PID reuse during enumeration", race.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Unavailable);
        Check("birth checked before and after enumeration", raceQueries == 2);
        var exited = new NativePcWindowResolver(_ => null, _ => new[] { Window() });
        Check("process exit", exited.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Unavailable);
        var denied = new NativePcWindowResolver(_ => throw new Win32Exception(5), _ => new[] { Window() });
        Check("query denied", denied.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Unavailable);

        foreach (var item in new[] {
            Window() with { Handle = 0 },
            Window() with { ProcessId = Pid + 1 },
            Window() with { Visible = false },
            Window() with { Ownerless = false },
            Window() with { RootWindow = false },
            Window() with { Cloaked = true },
            Window() with { ToolWindow = true },
            Window() with { Minimized = true, RestoreWidth = 0, RestoreHeight = 0 },
            Window() with { Minimized = true, RestoreWidth = 249 },
            Window() with { Minimized = true, RestoreHeight = 179 },
            Window() with { ClientWidth = 249 },
            Window() with { ClientHeight = 179 },
        })
        {
            var unsuitable = new NativePcWindowResolver(_ => Birth, _ => new[] { item });
            Check("unsuitable window rejected", unsuitable.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Unavailable);
        }
        Check("own window excluded", normal.Resolve(Diagnostic(), Config(), 100).State == NativePcWindowState.Unavailable);
        var duplicate = new NativePcWindowResolver(_ => Birth, _ => new[] { Window(), Window() });
        Check("same handle is one candidate", duplicate.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Available);
        var ambiguous = new NativePcWindowResolver(_ => Birth, _ => new[] { Window(), Window(101) });
        Check("multiple suitable windows rejected", ambiguous.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Ambiguous);
        var iconic = Window() with { Minimized = true, ClientWidth = 0, ClientHeight = 0 };
        var minimizing = new NativePcWindowResolver(_ => Birth, _ => new[] { iconic });
        Check("minimized window retains verified handle via restore bounds", minimizing.Resolve(Diagnostic(), Config(), 0) is
            { State: NativePcWindowState.Minimized, Handle: 100 });
        var mixed = new NativePcWindowResolver(_ => Birth, _ => new[] { iconic, Window(101) });
        Check("minimized and normal candidates stay ambiguous", mixed.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Ambiguous);
        var twoIconic = new NativePcWindowResolver(_ => Birth, _ => new[] { iconic, iconic with { Handle = 101 } });
        Check("multiple minimized candidates stay ambiguous", twoIconic.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Ambiguous);
        var reusedIconic = new NativePcWindowResolver(_ => Birth + 1, _ => new[] { iconic });
        Check("minimized PID reuse rejected", reusedIconic.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Unavailable);

        bool minimized = false;
        long? currentBirth = Birth;
        var changing = new NativePcWindowResolver(_ => currentBirth,
            _ => new[] { Window() with { Minimized = minimized } });
        Check("initial attachment", changing.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Available);
        minimized = true;
        Check("minimize retains identity next call", changing.Resolve(Diagnostic(), Config(), 0) is
            { State: NativePcWindowState.Minimized, Handle: 100 });
        minimized = false;
        currentBirth = Birth + 1;
        Check("cached PID never reused", changing.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Unavailable);
        currentBirth = Birth;
        Check("restored identity resolves again", changing.Resolve(Diagnostic(), Config(), 0).State == NativePcWindowState.Available);
        Console.WriteLine($"PASS_NATIVE_PC_WINDOW_RESOLVER {passed} assertions (headless, injected metadata only)");
        LiveTargetSummaryTests.Run();
        ConnectionDetectionTests.Run();
        HudStatusNoticeTests.Run();
        ScreenshotCategoryTests.Run();
        LiveTrendTests.Run();
        HistorySourceLabelTests.Run();
        MetricCoverageTests.Run();
        InspectorReadingTests.Run();
        VerificationSkillSplitTests.Run();
        MultiplayerViewTests.Run();
        MultiplayerSettingsTests.Run();
        NativePcReadinessTests.Run();
        NativeBackendSettingsTests.Run();
        NativeHookReleaseEvidenceTests.Run();
        SamplingRejectionTests.Run();
        GameFpsSidebarTests.Run();
        EventCapturePauseTests.Run();
        RefreshBudgetTests.Run();
        ExperienceTests.Run();
        DesktopLogTests.Run();
        BridgeStartupTests.Run();
        ReleaseNotesTests.Run();
        UpgradeHistoryTests.Run();
        using var recovery = JsonDocument.Parse("""
            [{"game_time":11,"remaining_hp":900,"remaining_hp_complete":true},
             {"game_time":17,"remaining_hp":500,"remaining_hp_complete":true,"break_before":true},
             {"game_time":18,"remaining_hp":200,"remaining_hp_complete":true}]
            """);
        var samples = MainWindow.ReadChartPoints(JsonSerializer.SerializeToElement(new { series = recovery.RootElement }));
        var points = MainWindow.ProjectEnemyPoints(samples, Array.Empty<(double, double)>());
        Check("the producer gap is visible even without an unavailable UI reply",
            !points[0].BreakBefore && points[1].BreakBefore && !points[2].BreakBefore);
        Check("gap keeps the observed HP values", points[0].RemainingHp == 900 && points[1].RemainingHp == 500);
        var legacyPoints = MainWindow.ProjectEnemyPoints(samples, new[] { (11d, 18d) });
        Check("the UI fallback still skips old points inside a gap",
            legacyPoints.Count == 2 && legacyPoints[1].BreakBefore);
        Console.WriteLine("PASS_ENEMY_CHART_GAPS 3 assertions (projection only; no windows/input)");
        using var fixture = JsonDocument.Parse(File.ReadAllText(Path.Combine(
            AppContext.BaseDirectory, "Fixtures", "enemy-chart.json")));
        var named = MainWindow.ReadChartPoints(fixture.RootElement.GetProperty("telemetry"));
        var packed = MainWindow.ReadChartPoints(fixture.RootElement.GetProperty("display"));
        Check("chart projection preserves every reading and flag", packed.SequenceEqual(named) && packed.Count == 4);
        var curve = MainWindow.ProjectEnemyPoints(packed, Array.Empty<(double, double)>());
        Check("a first marker has no prior link; later breaks survive", !curve[0].BreakBefore && curve[2].BreakBefore);
        Check("unknown zero stays unknown, positive lower bound survives",
            curve[0].TotalHp == null && curve[0].RemainingHp == 60 && !curve[0].RemainingComplete && curve[0].Damage == null);
        Check("verified zeros and per-field completeness override the fallback",
            curve[1].TotalHp == 0 && curve[1].RemainingHp == null && curve[1].Damage == 0 && curve[1].DamageComplete);
        var gap = new[] { (1d, 4d) };
        var after = MainWindow.ProjectEnemyPoints(packed, gap);
        Check("stale replies and worker gap handling agree in both formats",
            after.Count == 2 && after[1].BreakBefore && after.SequenceEqual(MainWindow.ProjectEnemyPoints(named, gap)));
        bool malformedRejected = false;
        try { MainWindow.ReadChartPoints(JsonSerializer.SerializeToElement(new { chart_v1 = new[] { new[] { 1, 2 } } })); }
        catch (JsonException) { malformedRejected = true; }
        Check("a truncated compact row is never a complete sample", malformedRejected);
        Console.WriteLine("PASS_ENEMY_CHART_WIRE 6 assertions (shared fixture, coverage and gaps)");
        using var observedEnemy = JsonDocument.Parse("""
            {"name":"源石虫","lifecycle":"departed","first_observed_frame":185,
             "last_present_frame":416,"last_hp_observed_frame":398,
             "departure_observed_frame":429,"last_observed_hp":0}
            """);
        var observed = new EnemyItem(observedEnemy.RootElement, "2115", "");
        Check("PC tooltip names the first, last and departure observations",
            observed.Tooltip.Contains("首次观测帧 185") &&
            observed.Tooltip.Contains("最后在场观测帧 416") &&
            observed.Tooltip.Contains("最后 HP 观测帧 398 · HP 0") &&
            observed.Tooltip.Contains("观测离场帧 429"));
        Check("the observation does not identify a cause of departure", observed.Status == "已离场");
        using var observedEvent = JsonDocument.Parse("""
            {"name":"源石虫","lifecycle":"departed","spawn_frame":184,"end_frame":417,"end_reason":"death"}
            """);
        var fromEvent = new EnemyItem(observedEvent.RootElement, "2115", "");
        Check("event-confirmed arrival and departure still use the exact event fields",
            fromEvent.Tooltip.Contains("入场帧 184") && fromEvent.Tooltip.Contains("离场帧 417") &&
            fromEvent.Status == "已击倒");
        Console.WriteLine("PASS_ENEMY_OBSERVATION_BOUNDS 3 assertions (projection only; no windows/input)");
    }
}
