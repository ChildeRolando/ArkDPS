using System;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using ArkDPS.Desktop;

internal static class LiveTrendTests
{
    private static void Check(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    private static JsonElement Sample(double time, double? team, double? observed = null,
        string status = "live", string battle = "a") => JsonSerializer.SerializeToElement(new
    {
        status,
        live_analysis = new
        {
            battle_id = battle, game_time = time, segment = 0,
            team_recent_dps = team, observed_team_recent_dps = observed,
            operators = new[] { new { owner_id = "a", name = "干员", recent_dps = team ?? observed } },
        },
    });

    private static JsonElement Partial(double time, object? parts) => JsonSerializer.SerializeToElement(new
    {
        status = "live",
        live_analysis = new
        {
            battle_id = "a", game_time = time, segment = 0,
            observed_team_recent_dps = 400, observed_contributions = parts,
            operators = new[]
            {
                new { owner_id = "a", name = "甲", recent_dps = (double?)100 },
                new { owner_id = "b", name = "乙", recent_dps = (double?)null },
                new { owner_id = "c", name = "丙", recent_dps = (double?)null },
            },
        },
    });

    private static void CheckObservedShares()
    {
        var model = new LiveTrendModel();
        model.Apply(Partial(7, new { a = 100, b = 300 }));
        var point = model.TeamPoints.Single();
        var shares = LiveTrendView.Participation(point, model.Operators);
        Check(point.Team == null && point.ObservedTeam == 400 && point.Operators["b"] == null &&
              point.ContributionTitle == "已观察构成" && model.Contributors.SetEquals(new[] { "a", "b" }) &&
              shares is [{ Name: "乙", Rate: 300 }, { Name: "甲", Rate: 100 }],
            "observed shares were lost, promoted to complete, leaked into operator rates, or not ordered high to low");
        Check(LiveTrendView.Participation(point, model.Operators.Take(1)) is
            [{ Name: "其他", Rate: 300 }, { Name: "甲", Rate: 100 }], "hidden contributors lost their share");
        model.Apply(Partial(7, new { a = 150, b = 250 }));
        model.Apply(Sample(7, null, status: "ended"));
        Check(model.TeamPoints.Single().Contributions?["b"] == 250,
            "same-time revision or settlement lost the latest contribution split");

        foreach (var invalid in new object?[] { null, new { a = 100 }, new { a = -1, b = 401 },
                                               new { a = 100, d = 300 }, new { a = "100", b = 300 } })
        {
            model = new LiveTrendModel();
            model.Apply(Partial(7, invalid));
            var unverified = model.TeamPoints.Single();
            Check(!unverified.CanStack && unverified.ObservedTeam == 400 && model.Contributors.Count == 0 &&
                  LiveTrendView.Participation(unverified, model.Operators).Count == 0,
                "missing or inconsistent contributions must leave only the observed trace");
        }
    }

    private static void CheckVisibleContributionOrder()
    {
        var model = new LiveTrendModel();
        model.Apply(JsonSerializer.SerializeToElement(new
        {
            status = "live",
            live_analysis = new
            {
                battle_id = "ordered", game_time = 8.0, segment = 0, team_recent_dps = 1000.0,
                operators = new[]
                {
                    new { owner_id = "zero", name = "零", recent_dps = (double?)0 },
                    new { owner_id = "low", name = "微", recent_dps = (double?)2 },
                    new { owner_id = "a", name = "甲", recent_dps = (double?)200 },
                    new { owner_id = "c", name = "丙", recent_dps = (double?)500 },
                    new { owner_id = "f", name = "己", recent_dps = (double?)298 },
                },
            },
        }));
        var point = model.TeamPoints.Single();
        Check(LiveTrendView.Participation(point, model.Operators) is
              [{ Name: "丙", Rate: 500 }, { Name: "己", Rate: 298 }, { Name: "甲", Rate: 200 }],
            "contributions were not ordered high to low with zero and rounded zero shares hidden");
        Check(LiveTrendView.Participation(point, model.Operators.Where(op => op.Id is "a" or "c")) is
              [{ Name: "丙", Rate: 500 }, { Name: "其他", Rate: 300 }, { Name: "甲", Rate: 200 }],
            "remainder contribution was ordered outside its share");
    }

    internal static void Run()
    {
        if (Application.Current is null) new App().InitializeComponent();
        CheckObservedShares();
        CheckVisibleContributionOrder();
        var model = new LiveTrendModel();
        var view = new LiveTrendView();
        view.Bind(model);
        model.Apply(Sample(0, null));
        model.Apply(Sample(7.1, 0));
        Check(view.VisiblePoints().Count == 0, "idle samples started the team chart");
        model.Apply(Sample(7.2, 120));
        Check(view.VisiblePoints() is [{ Time: 7.2, Team: 120 }], "first damage did not appear immediately");
        model.Apply(Sample(7.5, 230));
        model.Apply(Sample(7.8, 340));
        Check(view.VisiblePoints() is [{ Time: 7.2, Team: 120 }, { Time: 7.8, Team: 340, StartsSegment: false }],
            "same-second updates must preserve the first hit and latest sample");
        model.Apply(Sample(8, 0));
        model.Apply(Sample(9, 999, status: "paused"));
        Check(view.VisiblePoints()[^1] is { Time: 8, Team: 0 }, "pause advanced the chart or lost a known zero");
        model.Apply(Sample(9, null, status: "disconnected"));
        model.Apply(Sample(10, 85));
        Check(view.VisiblePoints()[^1] is { Time: 10, StartsSegment: true }, "recovery bridged a gap");
        model.Apply(Sample(11, null));
        for (int second = 12; second <= 640; second++)
            model.Apply(Sample(second, second == 373 ? 2000 : 90));
        var points = view.VisiblePoints();
        Check(points[0].Time == 7.2 && points[^1].Time == 640 &&
              points.Any(p => p.Time == 11 && p.Team == null && p.ObservedTeam == null),
            "long battle lost its start, missing sample or latest value");
        var plot = LiveTrendView.PlotSamples(points, 120);
        Check(plot.Count < points.Count && plot[0] == points[0] && plot[^1] == points[^1] &&
              plot.Any(p => p.Team == 2000) && plot.Any(p => p.Time == 8 && p.Team == 0) &&
              plot.Any(p => p.Time == 10 && p.StartsSegment) && plot.Any(p => p.Time == 11 && p.Team == null),
            "drawing at reduced resolution hid a peak, endpoint or gap");
        var detail = new LiveTrendView { Kind = LiveTrendKind.Operator };
        detail.Bind(model);
        detail.SetOwner("a");
        Check(detail.VisiblePoints()[0].Time == 40 && detail.VisiblePoints()[^1].Time == 640,
            "team timeline changed the operator detail window");
        model.Apply(Sample(0, 0, battle: "b"));
        Check(view.VisiblePoints().Count == 0, "new battle retained an old team chart");
        model.Apply(Sample(1, null, 320, battle: "b"));
        Check(view.VisiblePoints() is [{ Time: 1, Team: null, ObservedTeam: 320 }],
            "first observed output was hidden or promoted to complete team damage");
        model.Apply(Sample(1, null, status: "ended", battle: "b"));
        Check(view.VisiblePoints() is [{ Team: null, ObservedTeam: 320 }],
            "settlement discarded the last observed rate");

        string previous = Theme.Key;
        foreach (string skin in new[] { Theme.LoneTrail, Theme.LoneTrailModern, Theme.People, Theme.Babel })
        {
            Theme.Apply(skin);
            // Both rates use the same 0–400 axis. At this width there is no contribution ring.
            foreach (bool observed in new[] { false, true })
                Check(!RenderFirst(320, observed).SequenceEqual(RenderFirst(390, observed)),
                    $"{skin}: first point did not change the plot (observed={observed})");
            // Same total and inspector values. Only the observed breakdown changes.
            Check(!RenderSplit(100, 520).SequenceEqual(RenderSplit(300, 520)),
                $"{skin}: observed stack is missing in narrow charts");
            Check(!RenderSplit(100, 900).SequenceEqual(RenderSplit(300, 900)),
                $"{skin}: single-point observed ring or ledger is missing");
        }
        Theme.Apply(previous);
        Console.WriteLine("PASS_LIVE_TREND (synthetic samples, four offscreen skins, no window or input)");
    }

    private static byte[] RenderSplit(int a, int width)
    {
        var model = new LiveTrendModel();
        var view = new LiveTrendView();
        view.Bind(model);
        model.Apply(Partial(7, new { a, b = 400 - a }));
        if (width < 690) model.Apply(Partial(8, new { a, b = 400 - a }));
        view.RefreshTheme();
        view.Measure(new Size(width, 200));
        view.Arrange(new Rect(0, 0, width, 200));
        view.UpdateLayout();
        return Screenshot.Capture(((Panel)view.Child).Children.OfType<FrameworkElement>().Single(child => child.Focusable));
    }

    private static byte[] RenderFirst(int rate, bool observed)
    {
        var model = new LiveTrendModel();
        var view = new LiveTrendView();
        view.Bind(model);
        model.Apply(observed ? Sample(7.2, null, rate) : Sample(7.2, rate));
        view.RefreshTheme(); // Detached controls do not receive IsVisibleChanged.
        view.Measure(new Size(520, 200));
        view.Arrange(new Rect(0, 0, 520, 200));
        view.UpdateLayout();
        var body = (Panel)view.Child;
        if (observed)
            Check(body.Children.OfType<TextBlock>().Any(text => text.Visibility == Visibility.Visible &&
                  text.Text.Contains("已观察") && text.Text.Contains(rate.ToString())),
                $"{Theme.Key}: first observed rate lacks a visible qualifier");
        return Screenshot.Capture(body.Children.OfType<FrameworkElement>().Single(child => child.Focusable));
    }
}
