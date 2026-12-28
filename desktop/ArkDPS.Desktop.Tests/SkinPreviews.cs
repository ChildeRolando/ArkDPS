using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using ArkDPS.Desktop;

// Invoked by acceptance/render_wpf_skins.py. Render the product trees without showing a window.
internal static class SkinPreviews
{
    private const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;

    private static void Check(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException($"{Theme.Key}: {message}");
    }

    private static Rect Bounds(FrameworkElement element, FrameworkElement parent) =>
        element.TransformToAncestor(parent).TransformBounds(new Rect(element.RenderSize));

    private static bool IncludesMark(Drawing drawing, Geometry mark) => drawing switch
    {
        DrawingGroup group => group.Children.Any(child => IncludesMark(child, mark)),
        GeometryDrawing ink => ink.Geometry?.ToString() == mark.ToString(),
        _ => false
    };

    private static void CheckLayout(MainWindow window, StatisticPanel panel, int width)
    {
        var root = window.WindowSurface;
        var filters = Bounds(panel.Selectors, root);
        var actions = Bounds(panel.Actions, root);
        Check(actions.Top > 0 && actions.Bottom <= filters.Top + 1 &&
              Bounds(panel.Heading, root).Right <= actions.Left + 1 &&
              panel.OpenHudButton.ActualWidth > 0 && panel.PanelMenuButton.ActualWidth > 0,
              $"panel actions crowd the heading or fields at {width}");
        foreach (var item in new FrameworkElement[] { panel.Category, panel.Ranking, panel.Rate, panel.BossOnly, panel.DamageBasis })
        {
            var rect = Bounds(item, root);
            Check(rect.Width > 0 && rect.Right <= filters.Right + 1 &&
                  Math.Abs(rect.Bottom - Bounds(panel.Category, root).Bottom) <= 1,
                  $"{item.Name} does not fit the filter row at {width}: {rect}");
        }
        var label = window.CurrentMetricLabel;
        var labelWidth = new FormattedText(label.Text, label.Language.GetSpecificCulture(), label.FlowDirection,
            new Typeface(label.FontFamily, label.FontStyle, label.FontWeight, label.FontStretch),
            label.FontSize, label.Foreground, VisualTreeHelper.GetDpi(label).PixelsPerDip).Width;
        var readout = Bounds(window.CurrentDps, root);
        Check(Bounds(label, root).Width >= labelWidth - 2 && readout.Right <= Bounds(window.CurrentMetric, root).Right + 1,
            $"team DPS or time window clipped at {width}: {label.ActualWidth} / {labelWidth}");
        if (window.CurrentDps.Text.Length <= 6)
            Check(readout.Height >= Bounds(window.AverageDps, root).Height + 4, $"team DPS lost emphasis at {width}");
        if (Theme.IsPeople)
            Check(Bounds(window.PressIllustration, root).Left >= Math.Max(readout.Right, Bounds(label, root).Right) - 1,
                  $"press illustration overlaps the metric at {width}");
        if (Theme.IsBabel)
        {
            var title = Bounds(window.BabelMastheadTitle, root);
            var art = Bounds(window.BabelStageImage, root);
            Check(title.Right <= art.Left + 1 && art.Right <= Bounds(window.CurrentMetric, root).Left + 1 &&
                  window.BabelMastheadArtwork.ActualHeight > 0, $"archive heading overlaps illustration or team DPS at {width}");
        }
        if (width >= 1320)
            Check(window.RankingFrame.ActualWidth > Math.Max(window.EnemySummary.ActualWidth, window.LiveDetail.ActualWidth),
                  "ranking is not the widest panel");
        if (width < 1100)
            Check(Bounds(window.TrendSection, root).Bottom <= Bounds(window.EnemySummary, root).Top,
                  $"the trend must precede the enemies at {width}");
        var chart = Bounds(window.TrendSection, root);
        var ranking = Bounds(window.RankingFrame, root);
        bool below = width < 1100 || window.ContentRoot.ActualHeight < 600;
        Check((window.TrendShortcut.Visibility == Visibility.Visible) == below &&
              (window.RankingShortcut.Visibility == Visibility.Visible) == below &&
              chart.Height > 0 && (below ? ranking.Bottom <= chart.Top : chart.Bottom <= ranking.Top),
              $"ranking / trend order incorrect at {width} × {root.ActualHeight}");
        for (int i = 0; i < 3; i++)
        {
            var item = (FrameworkElement)panel.Rows.ItemContainerGenerator.ContainerFromIndex(i);
            var row = Bounds(item, root);
            Check(row.Height > 0 && row.Top >= filters.Bottom && row.Bottom <= root.ActualHeight &&
                  row.Bottom <= Bounds(panel.Rows, root).Bottom + 1 && row.Right <= root.ActualWidth,
                  $"row {i + 1} clipped at {width}: {row}");
        }
    }

    internal static void Run(string snapshot, string output, string skin)
    {
        new App().InitializeComponent();
        Directory.CreateDirectory(output);
        var snapshots = JsonNode.Parse(File.ReadAllBytes(snapshot))!;
        var fixture = snapshots["live"]!;
        var window = new MainWindow { FindLaunchers = _ => Array.Empty<string>() };
        var hud = new HudWindow(fixture["panels"]![0]!["config"]!["panel_id"]!.GetValue<string>())
            { SuppressClose = true, Opacity = .8 };
        var type = typeof(MainWindow);
        // Skip placement restoration and target attachment. Neither is needed for a layout pass.
        type.GetField("initialized", Private)!.SetValue(window, true);
        var arrange = type.GetMethod("ArrangePanels", Private)!;
        void Apply(JsonNode state) => window.ApplyState(JsonSerializer.SerializeToElement(state));
        void Render(string? name, FrameworkElement root, int width, int height)
        {
            var size = new Size(width, height);
            // The dashboard fits nested scroll viewers using the previous measured viewport.
            for (int i = 0; i < 3; i++)
            {
                root.Measure(size);
                root.Arrange(new Rect(size));
                if (root == window.WindowSurface && window.SideRoot.Visibility != Visibility.Visible)
                    arrange.Invoke(window, null);
                root.UpdateLayout();
            }
            Check(new WindowInteropHelper(window).Handle == IntPtr.Zero && new WindowInteropHelper(hud).Handle == IntPtr.Zero,
                "offscreen views must not create native windows");
            if (name != null)
                File.WriteAllBytes(Path.Combine(output, $"{Theme.Key}-{name}.png"), Screenshot.Capture(root));
        }
        void RenderHud(string name)
        {
            var surface = (FrameworkElement)hud.Content;
            // Simulate SizeToContent.Height. After the previous single-row filter the first measure
            // can still report the old height until WPF arranges the updated ItemsPresenter.
            for (int i = 0; i < 3; i++)
            {
                surface.Measure(new Size(hud.Width, double.PositiveInfinity));
                surface.Arrange(new Rect(0, 0, hud.Width, Math.Ceiling(surface.DesiredSize.Height)));
                surface.UpdateLayout();
            }
            var rows = hud.Panel.Rows;
            var lastRow = (FrameworkElement)rows.ItemContainerGenerator.ContainerFromIndex(StatisticPanel.HudVisibleRows - 1);
            Check(lastRow != null && Bounds(lastRow, surface).Bottom <= surface.ActualHeight + 1 &&
                  Bounds(lastRow, rows).Bottom <= rows.ActualHeight + 1 &&
                  (VisualTreeHelper.GetClip(surface) is not Geometry clip || clip.Bounds.Height >= surface.ActualHeight - 1),
                $"{name} clipped after skin or row count change");
            Render(name, surface, (int)hud.Width, (int)Math.Ceiling(surface.ActualHeight));
        }
        try
        {
            var keys = Theme.Keys.Where(key => skin == "all" || skin == key).ToArray();
            foreach (string key in keys)
            {
                var waiting = snapshots["waiting"]!;
                waiting["layout"]!["theme"] = key;
                Apply(waiting);
                type.GetMethod("InitializeSettings", Private)!.Invoke(window, null);
                Render("waiting", window.WindowSurface, 1380, 900);
                Check(window.WaitingTrend.Visibility == Visibility.Visible && window.LiveInspector.Owner == null &&
                      window.LiveInspector.ActualHeight is > 0 and < 160, "waiting screen must guide selection without empty gauges");
                Render("waiting-medium", window.WindowSurface, 830, 640);
                Render("waiting-compact", window.WindowSurface, 560, 540);
                var disconnected = waiting.DeepClone();
                disconnected["status"] = "disconnected";
                disconnected["diagnostic"] = new JsonObject { ["status"] = "no_instance" };
                Apply(disconnected);
                foreach (var (w, h, scene) in new[] { (1380, 900, "welcome"), (830, 640, "welcome-medium"), (560, 540, "welcome-compact") })
                {
                    Render(scene, window.WindowSurface, w, h);
                    var banner = Bounds(window.WaitingTrend, window.WindowSurface);
                    var pc = Bounds(window.ChooseOtherPlatform, window.WindowSurface);
                    var emulator = Bounds(window.WaitingTrendSettings, window.WindowSurface);
                    Check(window.WaitingTrendTitle.Text == "选择游戏平台" && pc.Width > 0 && emulator.Width > 0 &&
                          window.WaitingTrendStatus.ActualHeight <= window.WaitingTrendStatus.LineHeight + 1 &&
                          banner.Contains(pc) && banner.Contains(emulator) && emulator.Right < pc.Left &&
                          window.CurrentMetric.Visibility == Visibility.Collapsed &&
                          window.TrendShortcut.Visibility == Visibility.Collapsed, $"platform shortcuts at {w}");
                    if (window.WaitingArtwork.Visibility == Visibility.Visible)
                        Check(Bounds(window.WaitingContent, window.WindowSurface).Right <=
                              Bounds(window.WaitingArtwork, window.WindowSurface).Left + 125,
                              $"connection advice overlaps the printed artwork at {w}");
                }
                window.PresentSideContent(true);
                Render("side-guidance", window.WindowSurface, 280, 510);
                Check(window.SideSettingsButton.Visibility == Visibility.Visible && window.SideAction.ActualHeight > 0 &&
                      Bounds(window.SideAction, window.SideRoot).Bottom <= window.SideRoot.ActualHeight,
                      "missing next step in the disconnected sidebar");
                window.PresentSideContent(false);
                Render(null, window.WindowSurface, 560, 540);
                if (Theme.IsPeople)
                {
                    var mark = (Geometry)window.FindResource("ReunionMark");
                    var poster = (DrawingImage)window.FindResource("NavigationIllustration");
                    var press = (DrawingImage)window.FindResource("CampaignBanner");
                    foreach (var image in new[] { poster, press, (DrawingImage)window.SkinMotif.Source, (DrawingImage)hud.Panel.PeopleHudArtwork.Source })
                        Check(IncludesMark(image.Drawing, mark), "an unprinted flag was used in the People skin");
                    Check(window.FindResource("SideTabGlyph") == mark, "the docked tab lost the Reunion symbol");
                    Render("poster", new System.Windows.Controls.Image { Source = poster }, 560, 1680);
                    Render("press", new System.Windows.Controls.Image { Source = press }, 1122, 374);
                }
            }
            // Illustrate the last twelve seconds of a 96-second battle. Finish at the exact sum of the panel's rate column.
            var analysis = fixture["live_analysis"]!;
            var entries = fixture["panels"]![0]!["entries"]!.AsArray();
            double sum = entries.Sum(row => row!["rate"]!.GetValue<double>());
            double[] rates = { 1710, 2650, 5090, 4570, 3080, 4380, 8080, 7140, 6010, 5860, 6390, sum };
            analysis["team_average_dps"] = analysis["team_total_damage"]!.GetValue<double>() / 96;
            for (int i = 0; i < rates.Length; i++)
            {
                fixture["game_time"] = 97 - rates.Length + i;
                analysis["game_time"] = 97 - rates.Length + i;
                analysis["team_recent_dps"] = rates[i];
                analysis["observed_peak_dps"] = rates.Take(i + 1).Max();
                analysis["operators"] = JsonSerializer.SerializeToNode(entries.Select(row => new
                {
                    owner_id = row!["owner_id"]!.GetValue<string>(), name = row["name"]!.GetValue<string>(),
                    recent_dps = rates[i] * row["rate"]!.GetValue<double>() / sum,
                }));
                Apply(fixture);
            }
            var panel = window.Panels.Values.First();
            foreach (string key in keys)
            {
                fixture["layout"]!["theme"] = key;
                Apply(fixture);
                panel.ClearSelection();
                window.LiveInspector.Reset();
                Render("unselected", window.WindowSurface, 1380, 900);
                Check(window.LiveInspector.ActualHeight is > 0 and < 160, "unselected inspector shows empty instruments");
                panel.Rows.SelectedIndex = 0;
                panel.PinRequested?.Invoke(panel.View.Get("entries").Items().First().Text("owner_id"));
                window.Navigate("live").GetAwaiter().GetResult();
                // Hidden windows do not raise IsVisibleChanged. Refresh the graph legend and readout, too.
                window.CompactTrend.RefreshTheme();
                window.OperatorTrend.RefreshTheme();
                var widths = new[] { 1920, 1672, 1380, 1366, 1320, 1319, 1200, 1100, 1099, 920, 919, 710, 709, 560 };
                foreach (int width in widths)
                {
                    string? name = width switch
                    {
                        1672 => "default", 1380 => "live", 1366 => "short",
                        1200 => "split", 920 => "medium", 560 => "compact", _ => null
                    };
                    int height = width switch
                    {
                        1920 => 1080, 1672 => 941, 1366 => 768, 1200 => 820, >= 1100 => 900, 920 => 680, _ => 540
                    };
                    Render(name, window.WindowSurface, width, height);
                    CheckLayout(window, panel, width);
                    if (width == 560)
                    {
                        foreach (int dpi in new[] { 120, 144 })
                            File.WriteAllBytes(Path.Combine(output, $"{key}-compact-{dpi}dpi.png"),
                                Screenshot.Capture(window.WindowSurface, dpi));
                        var rows = panel.Rows;
                        ScrollViewer? inner = null;
                        for (DependencyObject? node = rows.ItemContainerGenerator.ContainerFromIndex(0);
                             node != null && node != rows; node = VisualTreeHelper.GetParent(node))
                            if (node is ScrollViewer viewer) inner = viewer;
                        Check(inner != null && inner.ScrollableHeight > 0 &&
                              MainWindow.WheelParent(window.LivePage, inner, -120) == null,
                              "ranking must receive wheel input before the page");
                        inner!.ScrollToBottom();
                        Render(null, window.WindowSurface, width, height);
                        Check(MainWindow.WheelParent(window.LivePage, inner, -120) == window.LivePage &&
                              MainWindow.WheelParent(window.LivePage, inner, 120) == null,
                              "wheel input did not leave the ranking at its lower edge");
                        inner.ScrollToTop();
                        window.TrendShortcut.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                        Render("trend-compact", window.WindowSurface, width, height);
                        var section = Bounds(window.TrendSection, window.LivePage);
                        Check(Math.Abs(section.Top) < 2 && section.Bottom <= window.LivePage.ActualHeight &&
                              MainWindow.WheelParent(window.LivePage, inner, 120) == window.LivePage,
                              $"trend shortcut or upward wheel handoff failed: {section}");
                        window.RankingShortcut.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                        Render(null, window.WindowSurface, width, height);
                        Check(window.LivePage.VerticalOffset == 0, "return shortcut missed the top");
                        CheckLayout(window, panel, width);
                    }
                }
                var failure = fixture.DeepClone();
                failure["status"] = "disconnected";
                failure["error"] = "injected raw diagnostic";
                failure["diagnostic"] = new JsonObject { ["status"] = "no_instance" };
                Apply(failure);
                Render("connection-error", window.WindowSurface, 560, 540);
                Check(window.LiveConnectionHelp.Visibility == Visibility.Visible &&
                      window.LiveConnectionAction.Text.Contains("MuMu") && !window.LiveConnectionAction.Text.Contains("injected") &&
                      window.WaitingTrend.Visibility == Visibility.Collapsed && window.CurrentMetric.Visibility == Visibility.Visible &&
                      Bounds(window.LiveConnectionHelp, window.WindowSurface).Bottom <= Bounds(window.RankingFrame, window.WindowSurface).Top,
                      "a connection problem during battle must keep the readings and explain what to do");
                CheckLayout(window, panel, 560);
                Apply(fixture);
                Check(window.LiveConnectionHelp.Visibility == Visibility.Collapsed, "connection advice did not clear on recovery");
                Render("tall", window.WindowSurface, 920, 1080);
                CheckLayout(window, panel, 920);
                Render("low", window.WindowSurface, 1380, 540);
                CheckLayout(window, panel, 1380);
                Check(window.BrandIcon.Source != null && window.BrandIcon.Source == window.CompactBrandMark.Source &&
                      window.BrandIcon.Source == window.SideBrandMark.Source, "inconsistent A symbol");
                foreach (string page in new[] { "history", "enemies", "settings" })
                {
                    window.Navigate(page).GetAwaiter().GetResult();
                    Render(page, window.WindowSurface, 1380, 900);
                    Render(page + "-compact", window.WindowSurface, 560, 540);
                    if (page == "history")
                    {
                        var list = window.HistoryList;
                        Check(list.ActualHeight >= 58 && window.Search.ActualWidth >= 118,
                              "history filters or the selected record do not fit");
                        var held = list.SelectedItem;
                        Check(held != null, "no selected history fixture");
                        void CheckSelection()
                        {
                            var entry = (FrameworkElement)list.ItemContainerGenerator.ContainerFromItem(held);
                            Check(entry != null && Bounds(entry, list).Top >= -1 &&
                                  Bounds(entry, list).Bottom <= list.ActualHeight + 1,
                                  "history selection is not fully visible after shrinking the list");
                        }
                        CheckSelection();
                        var summary = window.HistorySummary.Text;
                        var listHeight = window.HistoryListRow.ActualHeight;
                        window.Search.Text = "无匹配";
                        Render("history-filter", window.WindowSurface, 560, 540);
                        Check(window.HistoryFilterFeedback.Visibility == Visibility.Visible &&
                              window.HistoryFilterHint.Text.Contains("之前选中") && list.Items.Count == 0 &&
                              window.HistoryListRow.ActualHeight < listHeight - 50 &&
                              Bounds(window.HistoryFilterFeedback, window.HistoryDetailHost).Right <= window.HistoryDetailHost.ActualWidth &&
                              window.HistorySummary.Text == summary && window.HistoryPanel.Visibility == Visibility.Visible,
                              "history export or filter guidance lost its active record");
                        window.Search.Clear();
                        var longer = fixture.DeepClone();
                        var records = longer["history"]!.AsArray();
                        for (int i = 0; i < 6; i++)
                        {
                            var extra = records[0]!.DeepClone();
                            extra["battle_id"] = $"older-battle-{i}";
                            records.Insert(0, extra);
                        }
                        Apply(longer);
                        held = list.SelectedItem;
                        Check(held != null && list.SelectedIndex >= 6, "history fixture did not keep its selection");
                        Render(null, window.WindowSurface, 1380, 900);
                        Render(null, window.WindowSurface, 560, 540);
                        CheckSelection();
                        Apply(fixture);
                    }
                    if (page == "enemies")
                        Check(window.EnemyPageScroll.ScrollableHeight > 0 && window.EnemyChartHost.ActualHeight >= 300,
                              "compact enemy trend is unreachable");
                    if (page == "settings")
                        Check(window.SettingsPage.ScrollableWidth <= 1 && window.SettingsPage.ScrollableHeight > 0,
                              "settings do not fit compact width");
                }
                hud.Update(panel.View, "");
                RenderHud("hud");
                Check(Equals(hud.Panel.Heading.Foreground, Theme.Resource("Ink")), "HUD heading retained previous palette");
                var stale = ConnectionGuidance.Describe(window.State, "stale");
                hud.Update(panel.View, new HudDataStatus("stale", stale.Title, false, false));
                RenderHud("hud-stale");

                window.SideFriendly.Update("", default);
                window.PresentSideContent(true);
                foreach (int width in new[] { 280, 320 })
                {
                    type.GetMethod("SetStackCaptureAction", Private)!.Invoke(window, new object[] { width == 280, true });
                    Render(width == 280 ? "side-min" : "side", window.WindowSurface, width, 740);
                    var brand = Bounds(window.SideBrandText, window.SideRoot);
                    Check(window.SideToolbar.ActualHeight < 48 && brand.Height >= 11 &&
                          brand.Left >= Bounds(window.SideBrandMark, window.SideRoot).Right &&
                          brand.Right <= Bounds(window.SideStackCaptureButton, window.SideRoot).Left,
                          $"oversized or crowded side toolbar at {width}: {brand}");
                    var side = window.SideFriendly.RankingPanel;
                    var fields = Bounds(side.Selectors, window.SideRoot);
                    var rate = Bounds(side.Rate, window.SideRoot);
                    var damage = Bounds(side.DamageBasis, window.SideRoot);
                    var overflow = Bounds(side.OverflowDamage, window.SideRoot);
                    Check(fields.Width > 0 && fields.Right < width && rate.Width >= 90 && damage.Width >= 112 &&
                          overflow.Right < fields.Right && overflow.Width >= 56 &&
                          rate.Bottom <= damage.Top && Bounds(side.BossOnly, window.SideRoot).Right <= damage.Left + 1 &&
                          Math.Abs(fields.Right - damage.Right) < 2 && Math.Abs(fields.Right - rate.Right) < 2 &&
                          fields.Bottom <= Bounds(side.Rows, window.SideRoot).Top,
                          $"clipped side filters at {width}: {fields}, {rate}, {damage}, {overflow}");
                }
                window.SideFriendly.RankingPanel.Rows.SelectedIndex = 0;
                Render("side-detail", window.WindowSurface, 320, 740);
                Check(window.SideFriendly.Details.Owner != null && window.SideFriendly.DetailViewport.ActualHeight > 0 &&
                      Bounds(window.SideFriendly.DetailViewport, window.SideRoot).Bottom <= window.SideRoot.ActualHeight + 1,
                      "first side ranking cannot reveal its operator details");
                window.SideTabs.SelectedIndex = 1;
                Render("side-enemies", window.WindowSurface, 320, 740);
                Check(window.TargetSummary.ActualWidth > 0 && window.TargetSummary.ActualWidth <= 320, "docked enemies exceed width");
                window.PresentSideContent(false);

                window.Navigate("live").GetAwaiter().GetResult();
                var filters = fixture.DeepClone();
                filters["panels"] = snapshots["filters"]!["panels"]!.DeepClone();
                filters["layout"]!["panels"] = snapshots["filters"]!["layout"]!["panels"]!.DeepClone();
                window.Huds.Add(hud.PanelId, hud);
                Apply(filters);
                Render("filters", window.WindowSurface, 1380, 900);
                Check(window.Panels.Count == 2 && panel.EffectiveOnly.IsChecked == true && panel.BossOnly.IsChecked == true,
                    "multiple panel or filter state lost");
                Check(window.HudFooterControls.Visibility == Visibility.Visible && window.HudFooterOpacity.Value == 20 &&
                      Bounds(window.HudFooterControls, window.RankingFooter).Right <=
                      Bounds(window.RankingFooterMenuButton, window.RankingFooter).Left + 1, "HUD controls not attached to their panel");
                window.Huds.Remove(hud.PanelId);
                var stress = fixture.DeepClone();
                stress["stage_name"] = "一段足够长的关卡名称用来检查窄窗口";
                stress["stage"] = "OF-8 " + stress["stage_name"];
                stress["live_analysis"]!["team_recent_dps"] = 123456789;
                Apply(stress);
                Render(null, window.WindowSurface, 920, 680);
                if (Theme.IsPeople)
                    Check(window.PressIllustration.ActualWidth >= 60 || window.PressPlate.Visibility != Visibility.Visible,
                          "long DPS leaves a cut-off Reunion seal");
                Render("long", window.WindowSurface, 560, 540);
                CheckLayout(window, panel, 560);
                Console.WriteLine($"PASS {key} — {widths.Length} widths, 4 pages, HUD, side, platform choice, connection advice, filters, long labels");
            }
        }
        finally
        {
            type.GetField("quitting", Private)!.SetValue(window, true);
            hud.Close();
            window.Close();
        }
    }
}
