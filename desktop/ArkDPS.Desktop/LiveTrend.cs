using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace ArkDPS.Desktop;

public enum LiveTrendKind { Compact, Operator }

internal static class ChartLine
{
    internal static void DrawGap(DrawingContext dc, Pen pen, Point from, Point to, double baseline)
    {
        var start = new Point(from.X, baseline);
        var end = new Point(to.X, baseline);
        if (from != start) dc.DrawLine(pen, from, start);
        dc.DrawLine(pen, start, end);
        if (end != to) dc.DrawLine(pen, end, to);
    }
}

internal sealed record LiveTrendOperator(string Id, string Name, int ColorIndex);

internal sealed record LiveTrendPoint(double Time, long Segment, bool StartsSegment,
    double? Team, double? ObservedTeam, IReadOnlyDictionary<string, double?> Operators,
    IReadOnlySet<string> ObservedOperators, IReadOnlyDictionary<string, double?>? ObservedContributions)
{
    internal double? Total => Team ?? ObservedTeam;
    // A short deployment can have a different denominator in the inspector.
    // Only use amounts that actually went into this point's displayed total.
    internal IReadOnlyDictionary<string, double?>? Contributions => Team.HasValue ? Operators : ObservedContributions;
    internal bool CanStack => Contributions != null || ObservedTeam == 0;
    internal string ContributionTitle => ObservedTeam.HasValue ? "已观察构成" : "近 5 秒贡献";
}

internal sealed class LiveTrendModel
{
    private const int OperatorDuration = 600;
    private const int MaxInterval = 5;
    private readonly List<LiveTrendPoint> points = new();
    private readonly List<LiveTrendPoint> teamPoints = new();
    private readonly HashSet<string> contributors = new(StringComparer.Ordinal);
    private readonly Dictionary<string, LiveTrendOperator> operators = new(StringComparer.Ordinal);
    private bool breakPending;

    internal string BattleId { get; private set; } = "";
    internal string Status { get; private set; } = "waiting";
    internal IReadOnlyList<LiveTrendPoint> Points => points;
    internal IReadOnlyList<LiveTrendPoint> TeamPoints => teamPoints;
    internal IReadOnlySet<string> Contributors => contributors;
    internal IReadOnlyCollection<LiveTrendOperator> Operators => operators.Values;
    internal event Action? Changed;

    internal void Interrupt()
    {
        breakPending = true;
        if (Status == "stale") return;
        Status = "stale";
        Changed?.Invoke();
    }

    internal void Apply(JsonElement state) => Apply(state, state.Get("live_analysis"), trackTeam: true);

    internal void Apply(JsonElement state, JsonElement data, bool trackTeam = false)
    {
        var battle = data.Text("battle_id");
        if (battle.Length == 0) battle = state.Text("battle_id");
        bool newBattle = battle.Length > 0 && BattleId != battle;
        if (newBattle)
        {
            BattleId = battle;
            points.Clear();
            teamPoints.Clear();
            contributors.Clear();
            operators.Clear();
            breakPending = false;
        }

        string status = state.Text("status");
        bool statusChanged = Status != status;
        Status = status;
        bool settling = status is "finalizing" or "ended";
        double time = data.Get("game_time").TryNumber(double.NaN);
        if (!double.IsFinite(time) || time < 0 || battle.Length == 0 ||
            status is "disconnected" or "stale" or "locating" or "waiting" or "frozen" or "preparing")
        {
            breakPending = true;
            if (newBattle || statusChanged) Changed?.Invoke();
            return;
        }
        if (points.Count > 0 && (status == "paused" || time < points[^1].Time ||
            (breakPending && !settling && time == points[^1].Time)))
        {
            if (statusChanged) Changed?.Invoke();
            return;
        }

        var segmentValue = data.Get("segment");
        if (segmentValue.ValueKind != JsonValueKind.Number || !segmentValue.TryGetInt64(out long segment))
        {
            breakPending = true;
            if (newBattle || statusChanged) Changed?.Invoke();
            return;
        }

        var rates = new Dictionary<string, double?>(StringComparer.Ordinal);
        var observedOperators = new HashSet<string>(StringComparer.Ordinal);
        bool operatorChanged = false;
        foreach (var row in data.Get("operators").Items().OrderByDescending(item => Nonnegative(item.Get("recent_dps"))))
        {
            string id = row.Text("owner_id");
            if (id.Length == 0) continue;
            string name = row.Text("name");
            if (name.Length == 0) name = id;
            if (!operators.TryGetValue(id, out var op) || op.Name != name)
            {
                operators[id] = new(id, name, op?.ColorIndex ?? operators.Count);
                operatorChanged = true;
            }
            var complete = Nonnegative(row.Get("recent_dps"));
            var observed = Nonnegative(row.Get("observed_recent_dps"));
            rates[id] = complete ?? observed;
            if (!complete.HasValue && observed.HasValue) observedOperators.Add(id);
        }

        double? team = Nonnegative(data.Get("team_recent_dps"));
        double? observedTeam = team.HasValue ? null : Nonnegative(data.Get("observed_team_recent_dps"));
        var contributions = trackTeam && observedTeam is > 0
            ? ReadContributions(data.Get("observed_contributions"), observedTeam.Value, rates) : null;
        bool replace = points.Count > 0 && Math.Floor(points[^1].Time) == Math.Floor(time);
        bool starts = breakPending || (points.Count > 0 &&
            (points[^1].Segment != segment || time - points[^1].Time > MaxInterval));
        if (replace && !starts && settling)
        {
            // Settlement can revise the cumulative total in the current bucket
            // while clearing rate fields. Keep that bucket's observed rates.
            var previous = points[^1];
            if (!team.HasValue && !observedTeam.HasValue)
            {
                team = previous.Team;
                observedTeam = previous.ObservedTeam;
                contributions = previous.ObservedContributions;
            }
            foreach (var (id, rate) in previous.Operators)
                if (!rates.TryGetValue(id, out var latest) || !latest.HasValue)
                {
                    rates[id] = rate;
                    if (previous.ObservedOperators.Contains(id)) observedOperators.Add(id);
                }
        }
        if (replace && !operatorChanged && !statusChanged)
        {
            var last = points[^1];
            if (last.Time == time && last.Segment == segment && (!starts || last.StartsSegment) &&
                last.Team == team && last.ObservedTeam == observedTeam &&
                SameRates(last.ObservedContributions, contributions) &&
                last.ObservedOperators.SetEquals(observedOperators) && SameRates(last.Operators, rates)) return;
        }

        var point = new LiveTrendPoint(time, segment, starts, team, observedTeam, rates, observedOperators, contributions);
        if (trackTeam && (teamPoints.Count > 0 || (team ?? observedTeam) > 0))
        {
            // Share the per-second samples with the inspector, keeping the first
            // output pinned even if another update arrives in that same second.
            bool pinFirst = teamPoints.Count == 1 && time > teamPoints[0].Time;
            StoreSample(teamPoints, point, replace && teamPoints.Count > 0 && !pinFirst);
            if (point.Total > 0 && point.Contributions is { } parts)
                foreach (var (id, rate) in parts)
                    if (rate > 0) contributors.Add(id);
        }
        StoreSample(points, point, replace);
        breakPending = false;
        int expired = points.FindIndex(item => item.Time >= time - OperatorDuration);
        if (expired > 0) points.RemoveRange(0, expired);
        Changed?.Invoke();
    }

    private static bool SameRates(IReadOnlyDictionary<string, double?>? a, IReadOnlyDictionary<string, double?>? b) =>
        ReferenceEquals(a, b) || (a != null && b != null && a.Count == b.Count &&
            b.All(pair => a.TryGetValue(pair.Key, out var value) && value == pair.Value));

    private static IReadOnlyDictionary<string, double?>? ReadContributions(JsonElement data, double total,
        IReadOnlyDictionary<string, double?> rates)
    {
        if (data.ValueKind != JsonValueKind.Object) return null;
        var parts = new Dictionary<string, double?>(StringComparer.Ordinal);
        double sum = 0;
        foreach (var item in data.EnumerateObject())
        {
            if (!rates.ContainsKey(item.Name) || Nonnegative(item.Value) is not double rate ||
                !parts.TryAdd(item.Name, rate)) return null;
            sum += rate;
        }
        // Old or inconsistent payloads still have a valid dashed trace, but no breakdown.
        return Math.Abs(sum - total) <= total * 1e-8 ? parts : null;
    }

    private static void StoreSample(List<LiveTrendPoint> series, LiveTrendPoint point, bool replace)
    {
        if (!replace) series.Add(point);
        else series[^1] = series[^1].StartsSegment && !point.StartsSegment
            ? point with { StartsSegment = true } : point;
    }

    private static double? Nonnegative(JsonElement value)
    {
        double number = value.TryNumber(double.NaN);
        return double.IsFinite(number) && number >= 0 ? number : null;
    }
}

public sealed class LiveTrendView : Border
{
    private const int MaxSeries = 6;
    private static readonly string[] SeriesColors =
    {
        "#FF912D", "#5AC8E5", "#54AACA", "#548EB9", "#688CB8", "#A6B6C5",
        "#FFD672", "#69ADFF", "#FF9A9C", "#B9E07B", "#D9A2F5", "#91CDD0",
        "#FFBDAB", "#ACB6FF", "#F9AD71", "#B6DBED",
    };
    private static readonly string[] PeopleSeriesColors =
    {
        "#C53B26", "#D99A48", "#486977", "#90627E", "#908032", "#698455",
        "#F0B274", "#BBACED", "#DCA8AD", "#B2CBB4", "#C6C2B8", "#97CDD0",
        "#F1BDAC", "#A4B5DB", "#D6AA81", "#D3C6D9",
    };
    private static readonly string[] BabelSeriesColors =
    {
        "#DED0CE", "#A6B0C2", "#BDACCA", "#D6CDC2", "#A8B8AE", "#B1A0AA",
        "#C8B59E", "#C7A6AC", "#B3B9A2", "#A0B7BC", "#B3ACCA", "#CED2D3",
        "#BCA7A0", "#A2B8B4", "#BAA8BA", "#D2C4AE",
    };
    private sealed record PlotPalette(Brush[] Series, Brush[] Areas, Brush MajorGrid, Brush MinorGrid, Brush Other);
    private static PlotPalette BuildPlotPalette(string[] colors, string majorGrid, string minorGrid, string other, double fillOpacity = .75)
    {
        var series = colors.Select(ColorBrush).ToArray();
        return new(series, series.Select(color => AreaBrush(color, fillOpacity)).ToArray(), ColorBrush(majorGrid), ColorBrush(minorGrid), ColorBrush(other));
    }

    private static readonly PlotPalette LonePlot = BuildPlotPalette(SeriesColors, "#37424D", "#263039", "#8797A7");
    private static readonly PlotPalette PeoplePlot = BuildPlotPalette(PeopleSeriesColors, "#CFC5B3", "#ECE4D4", "#918474");
    private static readonly PlotPalette BabelPlot = BuildPlotPalette(BabelSeriesColors, "#4B4048", "#776A72", "#968A92", .18);
    private static PlotPalette Palette => Theme.Key switch
    {
        Theme.People => PeoplePlot,
        Theme.Babel => BabelPlot,
        _ => LonePlot,
    };
    private static readonly Brush LoneChartWell = ColorBrush("#171F27");
    private static readonly Brush HeaderAccent = ColorBrush("#F48729");
    private static readonly Transform Slant = new SkewTransform(-21, 0);
    private static readonly Brush LoneAxisInk = ColorBrush("#CBD7E3");
    private static Brush ChartWell => Theme.IsLoneTrail ? LoneChartWell : Theme.Resource("Console");
    private static Brush AxisInk => Theme.IsLoneTrail ? LoneAxisInk : Theme.Resource("ConsoleMuted");

    private readonly ChartSurface chart;
    private readonly DockPanel header = new() { Margin = new Thickness(0, 0, 0, 3) };
    private readonly TextBlock heading = new();
    private readonly TextBlock readout = new();
    private readonly Border marker = new() { Width = 8, Height = 12, Margin = new Thickness(8, 0, 8, 0),
        VerticalAlignment = VerticalAlignment.Center, Background = HeaderAccent, LayoutTransform = Slant };
    private readonly HashSet<string> selected = new(StringComparer.Ordinal);
    private LiveTrendModel? model;
    private LiveTrendKind kind;
    private string? owner;
    private string operatorScope = "";
    private string displayedBattle = "";
    private double? cursor;
    private bool IsReferenceCompact => Kind == LiveTrendKind.Compact;

    public LiveTrendView()
    {
        SetResourceReference(BackgroundProperty, "ConsoleCard");
        SetResourceReference(BorderBrushProperty, "ConsoleLine");
        SetResourceReference(CornerRadiusProperty, "CardRadius");
        BorderThickness = new Thickness(1);
        Padding = new Thickness(12, 9, 12, 8);
        heading.FontSize = 14;
        heading.FontWeight = FontWeights.SemiBold;
        heading.SetResourceReference(TextBlock.ForegroundProperty, "ConsoleInk");
        readout.FontSize = 11;
        readout.MinHeight = 17;
        readout.SetResourceReference(TextBlock.ForegroundProperty, "ConsoleMuted");
        chart = new ChartSurface(this);
        IsVisibleChanged += (_, _) => { if (IsVisible) Refresh(); };
        Compose();
    }

    public LiveTrendKind Kind
    {
        get => kind;
        set
        {
            if (kind == value) return;
            kind = value;
            Compose();
        }
    }

    internal void Bind(LiveTrendModel value)
    {
        if (ReferenceEquals(value, model)) return;
        if (model != null) model.Changed -= OnData;
        model = value;
        model.Changed += OnData;
        UpdateBattle();
        Refresh();
    }

    internal void SetOwner(string? value)
    {
        if (owner == value) return;
        owner = value;
        cursor = null;
        if (Kind == LiveTrendKind.Operator) Visibility = value == null ? Visibility.Collapsed : Visibility.Visible;
        if (IsVisible) Refresh();
    }

    internal void SetOperatorScope(string scope)
    {
        if(operatorScope==scope) return;
        operatorScope=scope;
        cursor=null;
        UpdateHeading();
        if(IsVisible) Refresh();
    }

    internal void RefreshTheme()
    {
        ApplyAppearance();
        Refresh();
    }

    internal void FitOperatorChart(double availableHeight)
    {
        if (Kind != LiveTrendKind.Operator || Visibility != Visibility.Visible) return;
        double chrome = Math.Max(0, ActualHeight - chart.ActualHeight);
        double height = Math.Max(82, availableHeight - chrome);
        if (Math.Abs(chart.Height - height) >= 1) chart.Height = height;
    }

    private void Compose()
    {
        if (Child is Panel previous)
        {
            foreach (var panel in previous.Children.OfType<Panel>()) panel.Children.Clear();
            previous.Children.Clear();
        }
        AutomationProperties.SetHelpText(chart, "方向键查看相邻采样点，Home 和 End 跳到首尾，Escape 清除选择。");

        DockPanel.SetDock(marker, Dock.Left);
        header.Children.Add(marker);
        header.Children.Add(heading);
        var body = new StackPanel();
        body.Children.Add(header);
        body.Children.Add(chart);
        body.Children.Add(readout);
        Child = body;
        ApplyAppearance();
        if (Kind == LiveTrendKind.Operator && owner == null) Visibility = Visibility.Collapsed;
        Refresh();
    }

    private void ApplyAppearance()
    {
        bool reference = IsReferenceCompact;
        bool paper = reference && Theme.IsPeople;
        bool babel = reference && Theme.IsBabel;
        UpdateHeading();
        chart.Height = reference ? 112 : 108;
        marker.Visibility = reference ? Visibility.Visible : Visibility.Collapsed;
        marker.Background = paper ? Theme.Resource("Accent") : babel ? Theme.Resource("Signal") : HeaderAccent;
        marker.Width = babel ? 16 : 8;
        marker.Height = babel ? 2 : 12;
        marker.LayoutTransform = babel ? Transform.Identity : Slant;
        header.Background = Brushes.Transparent;
        header.MinHeight = paper || babel ? 25 : 0;
        heading.SetResourceReference(TextBlock.ForegroundProperty, paper ? "Ink" : "ConsoleInk");
        heading.SetResourceReference(TextBlock.FontFamilyProperty, paper || babel ? "HeadingFont" : "InterfaceFont");
        heading.FontSize = reference ? 13 : 14;
        heading.VerticalAlignment = VerticalAlignment.Center;
        if (reference) Background = ChartWell;
        else SetResourceReference(BackgroundProperty, "ConsoleCard");
        Padding = reference ? new Thickness(0) : new Thickness(12, 9, 12, 8);
        BorderThickness = IsReferenceCompact ? new Thickness(0) : new Thickness(1);
        readout.Margin = reference ? new Thickness(10, 0, 10, 2) : new Thickness();
    }

    private void UpdateHeading()
    {
        heading.Text = Kind==LiveTrendKind.Operator
            ? (operatorScope.Length>0 ? operatorScope+" · " : "干员")+"近 5 秒 DPS 趋势"
            : Theme.IsBabel ? "实时 DPS 时间轴" : Theme.IsPeople ? "实时 DPS 趋势"
            : "实时 DPS 趋势";
        AutomationProperties.SetName(chart,heading.Text);
    }

    private void OnData()
    {
        UpdateBattle();
        if (IsVisible) Refresh();
    }

    private void UpdateBattle()
    {
        if (model == null || displayedBattle == model.BattleId) return;
        displayedBattle = model.BattleId;
        cursor = null;
        selected.Clear();
    }

    private void Refresh()
    {
        if (IsReferenceCompact) SelectDefaultOperators();
        UpdateReadout();
        chart.InvalidateVisual();
    }

    private void SelectDefaultOperators()
    {
        if (model == null || selected.Count >= MaxSeries) return;
        foreach (var op in model.Operators)
        {
            if (selected.Count >= MaxSeries) break;
            if (model.Contributors.Contains(op.Id)) selected.Add(op.Id);
        }
    }

    internal IReadOnlyList<LiveTrendPoint> VisiblePoints() =>
        (IsReferenceCompact ? model?.TeamPoints : model?.Points) ?? Array.Empty<LiveTrendPoint>();

    private IEnumerable<LiveTrendOperator> SelectedOperators() =>
        model?.Operators.Where(op => selected.Contains(op.Id)) ?? Enumerable.Empty<LiveTrendOperator>();

    private double? Value(LiveTrendPoint point)
    {
        if (Kind == LiveTrendKind.Operator)
            return owner != null && point.Operators.TryGetValue(owner, out var value) ? value : null;
        return point.Total;
    }

    private void UpdateReadout()
    {
        var points = VisiblePoints();
        string stateNote = model?.Status switch
        {
            "paused" => " · 暂停",
            "stale" or "disconnected" or "locating" => " · 采样中断，保留最近数据",
            "frozen" => " · 战局冻结，保留最近数据",
            "preparing" => " · 战斗准备中，显示上一局",
            _ => "",
        };
        readout.Visibility = !IsReferenceCompact || points.Count <= 1 || points[^1].ObservedTeam.HasValue ||
            cursor.HasValue || stateNote.Length > 0
            ? Visibility.Visible : Visibility.Collapsed;
        if (points.Count == 0)
        {
            readout.Text = (IsReferenceCompact ? "等待首次输出" : "等待可靠战斗采样") + (model?.Status switch
            {
                "paused" => " · 暂停",
                "frozen" => " · 战局冻结",
                "preparing" => " · 战斗准备中",
                "stale" or "disconnected" or "locating" => " · 采样中断",
                _ => "",
            });
            return;
        }
        var point = cursor is double time ? Nearest(points, time) : points[^1];
        bool observed = IsReferenceCompact ? point.ObservedTeam.HasValue :
            owner != null && point.ObservedOperators.Contains(owner);
        readout.Text = TimeLabel(point.Time) + " · " + (observed ? "已观察 " : "") +
            Json.CompactAmount(Value(point)) + (observed && IsReferenceCompact ? "* DPS" : " DPS") + stateNote;
        if (IsReferenceCompact && cursor.HasValue && point.Total is > 0)
        {
            var shares = Participation(point, SelectedOperators());
            if (shares.Count > 0) readout.Text += " · " + point.ContributionTitle + " " + string.Join(" · ", shares.Select(entry =>
                entry.Name + " " + Number(100 * entry.Rate / point.Total.Value) + "%"));
        }
    }

    private static int NearestIndex(IReadOnlyList<LiveTrendPoint> points, double time)
    {
        int start = 0, end = points.Count - 1;
        while (start < end)
        {
            int middle = start + (end - start) / 2;
            if (points[middle].Time < time) start = middle + 1;
            else end = middle;
        }
        if (start > 0 && time - points[start - 1].Time <= points[start].Time - time) return start - 1;
        return start;
    }

    private static LiveTrendPoint Nearest(IReadOnlyList<LiveTrendPoint> points, double time) =>
        points[NearestIndex(points, time)];

    private static string TimeLabel(double seconds)
    {
        int whole = (int)Math.Clamp(seconds, 0, int.MaxValue);
        return $"{whole / 60:00}:{whole % 60:00}";
    }

    private static string Number(double? number) => number is double value
        ? Math.Round(value, MidpointRounding.AwayFromZero).ToString("N0", CultureInfo.CurrentCulture) : "—";

    private static Brush ColorBrush(string hex)
    {
        var brush = new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));
        brush.Freeze();
        return brush;
    }

    private static Brush AreaBrush(Brush color, double opacity)
    {
        var brush = color.Clone();
        brush.Opacity = opacity;
        brush.Freeze();
        return brush;
    }

    private static Brush ChartSignal()
    {
        var signal = Theme.Resource("Signal");
        if (signal is SolidColorBrush line && Theme.Resource("ConsoleCard") is SolidColorBrush surface)
        {
            double a = Luminance(line.Color), b = Luminance(surface.Color);
            if ((Math.Max(a, b) + .05) / (Math.Min(a, b) + .05) >= 3) return signal;
        }
        return Theme.Resource("ConsoleInk");
    }

    private static double Luminance(Color color) => .2126 * Linear(color.R) + .7152 * Linear(color.G) + .0722 * Linear(color.B);

    private static double Linear(byte channel)
    {
        double value = channel / 255d;
        return value <= .04045 ? value / 12.92 : Math.Pow((value + .055) / 1.055, 2.4);
    }

    private static (double Ceiling, int Ticks) ReferenceRange(double maximum)
    {
        double scale = Math.Pow(10, Math.Floor(Math.Log10(maximum / 5)));
        double unit = maximum / (5 * scale);
        double step = (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 2.5 ? 2.5 : unit <= 5 ? 5 : 10) * scale;
        int ticks = (int)Math.Ceiling(maximum / step);
        return (step * ticks, ticks);
    }

    internal static List<(string Name, double Rate, Brush Brush)> Participation(LiveTrendPoint point,
        IEnumerable<LiveTrendOperator> operators)
    {
        var entries = new List<(string Name, double Rate, Brush Brush)>();
        if (point.Total is not > 0 || point.Contributions is not { Count: > 0 } parts) return entries;
        double total = point.Total.Value;
        // The contribution legend and cursor readout only have room for entries
        // the reader can actually see. A rounded 0% is noise, not a contributor.
        bool Visible(double rate) => Math.Round(100 * rate / total, MidpointRounding.AwayFromZero) > 0;
        foreach (var op in operators)
        {
            if (!parts.TryGetValue(op.Id, out var rate)) continue;
            if (!rate.HasValue) return new();
            if (!Visible(rate.Value)) continue;
            entries.Add((op.Name, rate.Value, Palette.Series[op.ColorIndex % Palette.Series.Length]));
        }
        double remainder = total - entries.Sum(entry => entry.Rate);
        double tolerance = total * 1e-8;
        if (remainder < -tolerance) return new();
        if (remainder > tolerance && Visible(remainder)) entries.Add(("其他", remainder, Palette.Other));
        return entries.OrderByDescending(entry => entry.Rate).ToList();
    }

    // Bound long-battle drawing work without reducing the data available
    // to the cursor. Keep the extremes in time order and never skip a gap.
    internal static IReadOnlyList<LiveTrendPoint> PlotSamples(IReadOnlyList<LiveTrendPoint> samples, int width)
    {
        if (samples.Count <= width * 2 || samples[^1].Time <= samples[0].Time) return samples;
        var result = new List<LiveTrendPoint>(width * 2 + 2) { samples[0] };
        double scale = width / (samples[^1].Time - samples[0].Time);
        int Column(int i) => (int)((samples[i].Time - samples[0].Time) * scale);
        double Rate(int i) => samples[i].Total ?? 0;
        for (int i = 1; i < samples.Count - 1;)
        {
            int first = i, low = i, high = i;
            i++;
            while (i < samples.Count - 1 && Column(i) == Column(first) && !samples[i].StartsSegment &&
                   samples[i].CanStack == samples[first].CanStack &&
                   samples[i].Team.HasValue == samples[first].Team.HasValue &&
                   samples[i].ObservedTeam.HasValue == samples[first].ObservedTeam.HasValue)
            {
                if (Rate(i) < Rate(low)) low = i;
                if (Rate(i) > Rate(high)) high = i;
                i++;
            }
            if (samples[first].StartsSegment && first != low && first != high) result.Add(samples[first]);
            result.Add(samples[Math.Min(low, high)]);
            if (low != high) result.Add(samples[Math.Max(low, high)]);
        }
        result.Add(samples[^1]);
        return result;
    }

    private sealed class ChartSurface : FrameworkElement
    {
        private readonly LiveTrendView view;
        private Rect plot;
        private double minTime, maxTime;

        internal ChartSurface(LiveTrendView view)
        {
            this.view = view;
            Focusable = true;
            ClipToBounds = true;
        }

        protected override AutomationPeer OnCreateAutomationPeer() => new ChartAutomationPeer(this);

        private sealed class ChartAutomationPeer(ChartSurface owner) : FrameworkElementAutomationPeer(owner)
        {
            protected override string GetClassNameCore() => "LiveTrendChart";
            protected override AutomationControlType GetAutomationControlTypeCore() => AutomationControlType.Custom;
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            base.OnMouseMove(e);
            var point = e.GetPosition(this);
            if (plot.Width > 0 && plot.Contains(point))
                Select(minTime + (point.X - plot.Left) / plot.Width * (maxTime - minTime));
        }

        protected override void OnMouseLeftButtonDown(MouseButtonEventArgs e)
        {
            base.OnMouseLeftButtonDown(e);
            Focus();
        }

        protected override void OnMouseLeave(MouseEventArgs e)
        {
            base.OnMouseLeave(e);
            if (!IsKeyboardFocused) Select(null);
        }

        protected override void OnGotKeyboardFocus(KeyboardFocusChangedEventArgs e)
        {
            base.OnGotKeyboardFocus(e);
            BringIntoView();
            InvalidateVisual();
        }

        protected override void OnLostKeyboardFocus(KeyboardFocusChangedEventArgs e)
        {
            base.OnLostKeyboardFocus(e);
            InvalidateVisual();
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            base.OnKeyDown(e);
            var points = view.VisiblePoints();
            if (points.Count == 0) return;
            int index = view.cursor is double time ? NearestIndex(points, time) : points.Count - 1;
            switch (e.Key)
            {
                case Key.Left: Select(points[Math.Max(0, index - 1)].Time); break;
                case Key.Right: Select(points[Math.Min(points.Count - 1, index + 1)].Time); break;
                case Key.Home: Select(points[0].Time); break;
                case Key.End: Select(points[^1].Time); break;
                case Key.Escape: Select(null); break;
                default: return;
            }
            view.readout.BringIntoView();
            e.Handled = true;
        }

        private void Select(double? time)
        {
            var points = view.VisiblePoints();
            double? sample = time is double value && points.Count > 0 ? Nearest(points, value).Time : null;
            if (view.cursor == sample) return;
            view.cursor = sample;
            view.UpdateReadout();
            AutomationProperties.SetHelpText(this, view.readout.Text + "。方向键查看相邻采样点。");
            InvalidateVisual();
        }

        protected override void OnRender(DrawingContext dc)
        {
            base.OnRender(dc);
            dc.DrawRectangle(Brushes.Transparent, null, new Rect(RenderSize));
            var samples = view.VisiblePoints();
            plot = Rect.Empty;
            if (ActualWidth < 48 || ActualHeight < 30) return;
            var signal = ChartSignal();
            bool reference = view.IsReferenceCompact;
            bool chronology = reference && Theme.IsBabel;
            if (reference) dc.DrawRectangle(ChartWell, null, new Rect(RenderSize));
            if (IsKeyboardFocused)
                dc.DrawRectangle(null, new Pen(signal, 1), new Rect(.5, .5, ActualWidth - 1, ActualHeight - 1));
            if (samples.Count == 0) return;
            minTime = samples[0].Time;
            maxTime = samples[^1].Time;
            double donutWidth = reference && ActualWidth >= 690 ? Math.Min(360, ActualWidth * .29) : 0;
            var points = reference ? PlotSamples(samples, (int)(ActualWidth - donutWidth)) : samples;
            var selected = view.SelectedOperators().ToArray();
            bool stack = reference && selected.Length > 0;
            var values = points.Select(view.Value).ToArray();
            double ceiling = Math.Max(4, values.Max() ?? 0);
            int ticks = 4;
            if (reference) (ceiling, ticks) = ReferenceRange(Math.Max(5, ceiling));
            var muted = reference ? AxisInk : Theme.Resource("ConsoleMuted");
            double dpi = VisualTreeHelper.GetDpi(this).PixelsPerDip;
            var numberFont=Theme.Typeface("DataFont",FontWeights.Normal);
            FormattedText Label(string label) => new(label, CultureInfo.CurrentUICulture,
                FlowDirection.LeftToRight, numberFont, 10, muted, dpi);
            double left = Math.Min(ActualWidth * .35, Math.Max(49, Label(Json.CompactAmount(ceiling)).Width + 10));
            double top = reference ? 17 : 7;
            plot = new Rect(left, top, Math.Max(1, ActualWidth - left - 13 - donutWidth),
                Math.Max(1, ActualHeight - top - 20));
            double X(double time) => maxTime > minTime
                ? plot.Left + (time - minTime) / (maxTime - minTime) * plot.Width : plot.Left;
            double Y(double value) => plot.Bottom - value / ceiling * plot.Height;
            Point Map(int index, double value) => new(X(points[index].Time), Y(value));

            var grid = Theme.Resource("ConsoleLine").Clone();
            grid.Opacity = .45;
            var gridPen = new Pen(reference ? Palette.MajorGrid : grid, 1);
            var trace = new Pen(signal, chronology ? 1.6 : stack ? 1.2 : 2);
            var observedTrace = new Pen(signal, 1.6) { DashStyle = DashStyles.Dash };
            var missingTrace = new Pen(signal, 1.3) { DashStyle = DashStyles.Dot };
            var cursorPen = new Pen(Theme.Resource("ConsoleInk"), 1) { DashStyle = DashStyles.Dash };
            int preferredTicks = plot.Width < 250 ? 2 : Math.Clamp((int)(plot.Width / 72), 4, 10);
            int timeTicks = Math.Min(preferredTicks, Math.Max(1, (int)Math.Floor(maxTime - minTime)));
            if (reference)
            {
                var subgrid = new Pen(Palette.MinorGrid, 1);
                for (int i = 1; i < timeTicks * 4; i++)
                {
                    double x = plot.Left + plot.Width * i / (timeTicks * 4);
                    bool major = i % 4 == 0;
                    if (chronology)
                        dc.DrawLine(subgrid, new Point(x, plot.Bottom - (major ? 6 : 3)), new Point(x, plot.Bottom));
                    else
                        dc.DrawLine(major ? gridPen : subgrid, new Point(x, plot.Top), new Point(x, plot.Bottom));
                }
                if (!chronology)
                    for (int i = 1; i < ticks * 2; i += 2)
                    {
                        double y = plot.Top + plot.Height * i / (ticks * 2);
                        dc.DrawLine(subgrid, new Point(plot.Left, y), new Point(plot.Right, y));
                    }
                var units = Label("DPS");
                dc.DrawText(units, new Point(plot.Left - units.Width - 7, 1));
            }
            for (int i = 0; i <= ticks; i++)
            {
                double y = plot.Top + plot.Height * i / ticks;
                dc.DrawLine(gridPen, new Point(plot.Left, y), new Point(plot.Right, y));
                double axisValue = ceiling * (ticks - i) / ticks;
                var label = Label(Json.CompactAmount(axisValue));
                dc.DrawText(label, new Point(Math.Max(0, plot.Left - label.Width - 6), y - label.Height / 2));
            }
            for (int i = 0; i <= timeTicks; i++)
            {
                if (i > 0 && Math.Floor(minTime) == Math.Floor(maxTime)) break;
                double time = minTime + (maxTime - minTime) * i / timeTicks;
                var label = Label(TimeLabel(time));
                dc.DrawText(label, new Point(Math.Min(plot.Right + 10 - label.Width, X(time) - label.Width / 2), plot.Bottom + 5));
            }

            if (reference)
            {
                var axis = new Pen(AxisInk, .8);
                dc.DrawLine(axis, plot.BottomLeft, plot.BottomRight);
                dc.DrawLine(axis, plot.BottomLeft, plot.TopLeft);
            }
            if (stack) DrawStack(dc, selected, points, X, Y);
            // The team trace also covers observed output and operators outside
            // the six coloured layers. Missing samples still touch the baseline.
            for (int i = 1; i < points.Count; i++)
            {
                var from = Map(i - 1, values[i - 1].GetValueOrDefault());
                var to = Map(i, values[i].GetValueOrDefault());
                if (points[i].StartsSegment) ChartLine.DrawGap(dc, missingTrace, from, to, plot.Bottom);
                else if (!values[i - 1].HasValue || !values[i].HasValue) dc.DrawLine(missingTrace, from, to);
                else if (reference && (points[i - 1].ObservedTeam.HasValue || points[i].ObservedTeam.HasValue))
                    dc.DrawLine(observedTrace, from, to);
                else dc.DrawLine(trace, from, to);
            }
            if (chronology)
                DrawCheckpoints(dc, values, Map, signal, missingTrace);
            else
                dc.DrawEllipse(values[^1].HasValue ? signal : null, values[^1].HasValue ? null : missingTrace,
                    Map(points.Count - 1, values[^1].GetValueOrDefault()), 3, 3);
            if (view.cursor is double active)
            {
                double x = X(Nearest(samples, active).Time);
                dc.DrawLine(cursorPen, new Point(x, plot.Top), new Point(x, plot.Bottom));
            }
            if (donutWidth > 0)
            {
                var point = view.cursor is double time ? Nearest(samples, time) : samples[^1];
                var shareArea = new Rect(ActualWidth - donutWidth + 12, 4, donutWidth - 22, ActualHeight - 8);
                if (chronology) DrawParticipationLedger(dc, shareArea, point, selected, dpi);
                else DrawParticipation(dc, shareArea, point, selected, dpi);
            }
        }

        private static void DrawCheckpoints(DrawingContext dc, double?[] values,
            Func<int, double, Point> map, Brush signal, Pen missing)
        {
            double previousX = double.NegativeInfinity;
            var outline = new Pen(Theme.Resource("ConsoleInk"), 1);
            for (int i = 0; i < values.Length - 1; i++)
            {
                if (values[i] is not double value) continue;
                var sample = map(i, value);
                if (sample.X - previousX < 42) continue;
                dc.DrawRectangle(ChartWell, outline, new Rect(sample.X - 2, sample.Y - 2, 4, 4));
                previousX = sample.X;
            }
            var last = map(values.Length - 1, values[^1].GetValueOrDefault());
            dc.PushTransform(new RotateTransform(45, last.X, last.Y));
            dc.DrawRectangle(values[^1].HasValue ? signal : null, values[^1].HasValue ? null : missing,
                new Rect(last.X - 2.8, last.Y - 2.8, 5.6, 5.6));
            dc.Pop();
        }

        private static void DrawStack(DrawingContext dc, LiveTrendOperator[] operators,
            IReadOnlyList<LiveTrendPoint> points, Func<double, double> x, Func<double, double> y)
        {
            var cumulative = new double[points.Count];
            var previous = new double[points.Count];
            for (int series = operators.Length - 1; series >= 0; series--)
            {
                var op = operators[series];
                for (int i = 0; i < points.Count; i++)
                    cumulative[i] += points[i].Contributions?.GetValueOrDefault(op.Id) ?? 0;
                int colorIndex = op.ColorIndex % Palette.Series.Length;
                DrawLayer(Palette.Areas[colorIndex], new Pen(Palette.Series[colorIndex], .8));
            }
            // Match the ring's “其他” group when the six named layers are full.
            if (operators.Length == MaxSeries)
            {
                bool hasOther = false;
                for (int i = 0; i < points.Count; i++)
                    if (points[i].CanStack && points[i].Total is double total && total - cumulative[i] > total * 1e-8)
                    {
                        cumulative[i] = total;
                        hasOther = true;
                    }
                if (hasOther) DrawLayer(AreaBrush(Palette.Other, .45), null);
            }

            bool Connect(int i) => !points[i].StartsSegment && points[i - 1].CanStack && points[i].CanStack;

            void DrawLayer(Brush fill, Pen? pen)
            {
                var shape = new StreamGeometry();
                using (var geometry = shape.Open())
                {
                    int start = 0;
                    while (start < points.Count)
                    {
                        int end = start;
                        while (end + 1 < points.Count && Connect(end + 1)) end++;
                        if (end > start)
                        {
                            geometry.BeginFigure(new Point(x(points[start].Time), y(cumulative[start])), true, true);
                            for (int i = start + 1; i <= end; i++)
                                geometry.LineTo(new Point(x(points[i].Time), y(cumulative[i])), true, false);
                            for (int i = end; i >= start; i--)
                                geometry.LineTo(new Point(x(points[i].Time), y(previous[i])), true, false);
                        }
                        start = end + 1;
                    }
                }
                shape.Freeze();
                dc.DrawGeometry(fill, null, shape);
                if (pen == null) return;
                for (int i = 1; i < points.Count; i++)
                {
                    if (!Connect(i)) continue;
                    // Don't cover the dashed edge with a solid series outline.
                    if ((points[i - 1].ObservedTeam.HasValue || points[i].ObservedTeam.HasValue) &&
                        cumulative[i - 1] >= points[i - 1].Total * (1 - 1e-8) &&
                        cumulative[i] >= points[i].Total * (1 - 1e-8)) continue;
                    var from = new Point(x(points[i - 1].Time), y(cumulative[i - 1]));
                    var to = new Point(x(points[i].Time), y(cumulative[i]));
                    dc.DrawLine(pen, from, to);
                }
                Array.Copy(cumulative, previous, points.Count);
            }
        }

        private static void DrawParticipationLedger(DrawingContext dc, Rect bounds, LiveTrendPoint point,
            LiveTrendOperator[] operators, double dpi)
        {
            var labelFont = Theme.Typeface("InterfaceFont", FontWeights.Normal);
            var numberFont = Theme.Typeface("DataFont", FontWeights.Normal);
            FormattedText Label(string value, Typeface font, Brush ink, double size) => new(value,
                CultureInfo.CurrentUICulture, FlowDirection.LeftToRight, font, size, ink, dpi);
            var entries = Participation(point, operators);
            double left = bounds.Left + 14;
            var rule = new Pen(Palette.MajorGrid, 1);
            var ink = Theme.Resource("ConsoleInk");
            dc.DrawLine(rule, bounds.TopLeft, bounds.BottomLeft);
            dc.DrawText(Label(point.ContributionTitle, labelFont, ink, 12), new Point(left, bounds.Top + 1));
            if (entries.Count == 0)
            {
                dc.DrawText(Label(point.Total == 0 ? "暂无输出" : "等待完整采样", labelFont, AxisInk, 11),
                    new Point(left, bounds.Top + 23));
                return;
            }
            double rowHeight = Math.Min(18, (bounds.Height - 21) / entries.Count);
            double barLeft = left + (bounds.Right - left) * .39;
            for (int i = 0; i < entries.Count; i++)
            {
                var entry = entries[i];
                double fraction = entry.Rate / point.Total!.Value;
                double y = bounds.Top + 21 + rowHeight * i;
                var name = Label(entry.Name, labelFont, AxisInk, 11);
                name.MaxTextWidth = Math.Max(5, barLeft - left - 8);
                name.MaxLineCount = 1;
                name.Trimming = TextTrimming.CharacterEllipsis;
                var percent = Label(Number(100 * fraction) + "%", numberFont, ink, 11);
                double barWidth = Math.Max(0, bounds.Right - percent.Width - 12 - barLeft);
                double barY = y + rowHeight * .48;
                dc.DrawLine(rule, new Point(barLeft, barY), new Point(barLeft + barWidth, barY));
                dc.DrawLine(new Pen(entry.Brush, 2), new Point(barLeft, barY), new Point(barLeft + barWidth * fraction, barY));
                dc.DrawText(name, new Point(left, y));
                dc.DrawText(percent, new Point(bounds.Right - percent.Width, y));
            }
        }

        private static void DrawParticipation(DrawingContext dc, Rect bounds, LiveTrendPoint point,
            LiveTrendOperator[] operators, double dpi)
        {
            double radius = Math.Clamp(Math.Min(bounds.Height * .43, bounds.Width * .27), 25, 47);
            var center = new Point(bounds.Left + radius + 6, bounds.Top + bounds.Height / 2);
            double thickness = Math.Clamp(radius * .30, 9, 15);
            dc.DrawEllipse(null, new Pen(Palette.MajorGrid, thickness), center, radius, radius);
            double? team = point.Total;
            var entries = Participation(point, operators);
            double turn = -90;
            foreach (var entry in entries)
            {
                double sweep = entry.Rate / team!.Value * 360;
                DrawArc(dc, new Pen(entry.Brush, thickness), center, radius, turn, sweep);
                turn += sweep;
            }

            var numberFont=Theme.Typeface("DataFont",FontWeights.Normal);
            var textFont=Theme.Typeface("InterfaceFont",FontWeights.Normal);
            var strongText=Theme.Typeface("HeadingFont",FontWeights.SemiBold);
            FormattedText Label(string value, Typeface font, double size) => new(value, CultureInfo.CurrentUICulture,
                FlowDirection.LeftToRight, font, size, AxisInk, dpi);
            double valueSize = Math.Clamp(radius * .45, 13, 20);
            string rounded = Json.CompactAmount(team) + (point.ObservedTeam.HasValue ? "*" : "");
            var valueLabel = Label(rounded, strongText, valueSize);
            double valueWidth = radius * 2 - thickness - 6;
            if (valueLabel.Width > valueWidth) valueLabel = Label(rounded, strongText, valueSize * valueWidth / valueLabel.Width);
            var dpsLabel = Label("DPS", strongText, Math.Clamp(radius * .28, 9, 12));
            double textTop = center.Y - (valueLabel.Height + dpsLabel.Height) / 2;
            dc.DrawText(valueLabel, new Point(center.X - valueLabel.Width / 2, textTop));
            dc.DrawText(dpsLabel, new Point(center.X - dpsLabel.Width / 2, textTop + valueLabel.Height));

            double left = center.X + radius + thickness / 2 + 12;
            double available = bounds.Right - left;
            if (available < 53) return;
            var title = Label(point.ContributionTitle, strongText, 10);
            dc.DrawText(title, new Point(left, bounds.Top));
            if (entries.Count == 0)
            {
                var empty = Label(team == 0 ? "暂无输出" : "等待完整采样", textFont, 10);
                dc.DrawText(empty, new Point(left, bounds.Top + 18));
                return;
            }
            double rowHeight = Math.Min(18, (bounds.Height - 15) / entries.Count);
            for (int i = 0; i < entries.Count; i++)
            {
                var entry = entries[i];
                double y = bounds.Top + 14 + rowHeight * i;
                var percent = Label(Number(100 * entry.Rate / team!.Value) + "%", numberFont, 10);
                double nameWidth = available - percent.Width - 16;
                if (nameWidth < 5) break;
                var name = Label(entry.Name, textFont, 10.5);
                name.MaxTextWidth = nameWidth;
                name.MaxLineCount = 1;
                name.Trimming = TextTrimming.CharacterEllipsis;
                dc.DrawRoundedRectangle(entry.Brush, null, new Rect(left, y + 3, 8, 8), 1, 1);
                dc.DrawText(name, new Point(left + 12, y));
                dc.DrawText(percent, new Point(bounds.Right - percent.Width, y));
            }
        }

        private static void DrawArc(DrawingContext dc, Pen pen, Point center, double radius, double start, double sweep)
        {
            if (sweep <= 0) return;
            if (sweep >= 359.999)
            {
                dc.DrawEllipse(null, pen, center, radius, radius);
                return;
            }
            Point At(double degrees)
            {
                double angle = degrees * Math.PI / 180;
                return new Point(center.X + Math.Cos(angle) * radius, center.Y + Math.Sin(angle) * radius);
            }
            var arc = new StreamGeometry();
            using (var shape = arc.Open())
            {
                shape.BeginFigure(At(start), false, false);
                shape.ArcTo(At(start + sweep), new Size(radius, radius), 0, sweep > 180,
                    SweepDirection.Clockwise, true, false);
            }
            arc.Freeze();
            dc.DrawGeometry(null, pen, arc);
        }
    }
}
