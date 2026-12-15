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

    internal static void Run()
    {
        if (Application.Current is null) new App().InitializeComponent();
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
        }
        Theme.Apply(previous);
        Console.WriteLine("PASS_LIVE_TREND (synthetic samples, four offscreen skins, no window or input)");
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
