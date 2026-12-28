using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Documents;
using System.Windows.Media;
using System.Windows.Threading;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    [StructLayout(LayoutKind.Sequential)] private struct PointNative {public int X,Y;}
    [StructLayout(LayoutKind.Sequential)] private struct RectNative {public int Left,Top,Right,Bottom;}
    [StructLayout(LayoutKind.Sequential)] private struct MouseInput {public int X,Y;public uint Data,Flags,Time;public UIntPtr Extra;}
    [StructLayout(LayoutKind.Sequential)] private struct Input {public uint Type;public MouseInput Mouse;}
    [StructLayout(LayoutKind.Sequential)] private struct IconId {public uint Size;public IntPtr Window;public uint Id;public Guid Guid;}
    [DllImport("user32.dll")] private static extern IntPtr WindowFromPoint(PointNative point);
    [DllImport("user32.dll")] private static extern IntPtr GetAncestor(IntPtr window,uint flags);
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern IntPtr GetWindow(IntPtr window,uint command);
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr window,IntPtr after,int x,int y,int width,int height,uint flags);
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out PointNative point);
    [DllImport("user32.dll")] private static extern bool SetCursorPos(int x,int y);
    [DllImport("user32.dll",SetLastError=true)] private static extern uint SendInput(uint count,Input[] input,int size);
    [DllImport("shell32.dll")] private static extern int Shell_NotifyIconGetRect(ref IconId id,out RectNative rect);
    private static void Require(bool value,string message){if(!value)throw new InvalidOperationException(message);}

    private static void VerifyTextBoxSelection(TextBox input)
    {
        Require(input.Background is SolidColorBrush background &&
            input.SelectionBrush is SolidColorBrush selection && selection.Color != background.Color &&
            Equals(selection, Theme.Resource("Accent")) && input.SelectionOpacity == 1 &&
            Equals(input.SelectionTextBrush, Theme.Resource("AccentInk")),
            $"{Theme.Key} {input.Name} has unreadable selection: " +
            $"background={input.Background}, fill={input.SelectionBrush}, " +
            $"text={input.SelectionTextBrush}, opacity={input.SelectionOpacity}");
    }

    // The collection owner writes validated BattleRecord JSON atomically. The
    // harness writes the same shape so the real reader validates real records.
    private static string ArchiveJson(string stateDirectory,string battleId,string stage)
    {
        string source=Directory.GetFiles(Path.Combine(stateDirectory,"history"),"*.json")
            .OrderBy(x=>x,StringComparer.Ordinal).First();
        var root=System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(source))!;
        root["battle_id"]=battleId;root["statistics"]!["session"]=battleId;
        root["statistics"]!["adapter_session"]=battleId;root["last_sample"]!["session"]=battleId;
        root["metadata"]!["stage_id"]=stage;
        string observed=DateTime.UtcNow.AddSeconds(5).ToString("yyyy-MM-dd'T'HH:mm:ss.ffffff")+"+00:00";
        root["observed_at"]=observed;root["recorded_at"]=observed;
        return root.ToJsonString();
    }
    private static string HistoryPath(string stateDirectory,string battleId)=>
        Path.Combine(stateDirectory,"history",Convert.ToHexString(
            System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(battleId)))
            .ToLowerInvariant()+".json");
    private static void WriteArchive(string stateDirectory,string battleId,string stage)=>
        File.WriteAllText(HistoryPath(stateDirectory,battleId),
            ArchiveJson(stateDirectory,battleId,stage),new System.Text.UTF8Encoding(false));

    private async Task VerifySideMode(HudWindow hud, string output)
    {
        await Navigate("live");
        await Settle();
        Native.Restore(this, JsonSerializer.SerializeToElement(Native.Geometry(this)));
        await Settle();
        string normalGeometryBefore = JsonSerializer.Serialize(Native.Geometry(this));
        WindowState = WindowState.Minimized;
        await Settle();
        Require(WindowState == WindowState.Minimized &&
                JsonSerializer.Serialize(PlacementFields()["gui"]) == normalGeometryBefore,
                "minimizing the main window overwrote its normal physical placement");
        WindowState = WindowState.Normal;
        await Settle();
        ToggleButton? enemyPin = null;
        var originalPanels = State.Get("layout").Get("panels").Items().ToArray();
        string firstId = originalPanels[0].Text("panel_id");
        string? addedSideTestPanel = null;
        var sourceConfig = new { panel_id = firstId, category = "damage", ranking = "total", rate_basis = "full_cycle" };

        var fixture = new Window
        {
            Title = "ArkDPS side mode fixture",
            ResizeMode = ResizeMode.NoResize,
            WindowStyle = WindowStyle.None,
            ShowActivated = false
        };
        var work = System.Windows.Forms.Screen.PrimaryScreen!.WorkingArea;
        var originalPlayer = new System.Drawing.Rectangle(work.Left + 32, work.Top + 20,
            Math.Min(600, work.Width / 2), Math.Min(680, work.Height - 58));
        (nint Handle, long Style, double Opacity, int[] Bounds, string Diagnostic) CaptureHudBaseline()
        {
            var handle = Native.Handle(hud);
            long style = Native.ExStyle(hud);
            double opacity = hud.Opacity;
            var bounds = Native.Bounds(hud);
            string diagnostic = JsonSerializer.Serialize(new
            {
                present = Huds.TryGetValue(hud.PanelId, out var current), same_instance = current == hud,
                hwnd = handle.ToInt64(), style, opacity, bounds, hud.Locked, hud.DisplayScale,
                working_area = System.Windows.Forms.Screen.FromHandle(handle).WorkingArea,
                status = State.Text("status"), status_text = Status.Text,
                notice = ((Grid)hud.Content).Children.OfType<HudStatusNotice>().Single().Message,
                config = hud.Panel.View.Get("config"), footer_total = hud.Panel.View.Get("footer_total"),
                entries = hud.Panel.View.Get("entries").Items().Select(entry => new
                {
                    owner_id = entry.Text("owner_id"), value = entry.Get("value"), rate = entry.Get("rate")
                }).ToArray()
            });
            return (handle, style, opacity, bounds, diagnostic);
        }
        void RequireHudUnchanged((nint Handle, long Style, double Opacity, int[] Bounds, string Diagnostic) before,
                                 string phase)
        {
            var after = CaptureHudBaseline();
            Require(Huds.TryGetValue(hud.PanelId, out var current) && current == hud &&
                    before.Handle == after.Handle && before.Style == after.Style && before.Opacity == after.Opacity &&
                    before.Bounds.SequenceEqual(after.Bounds),
                    $"{phase} changed a running HUD; before={before.Diagnostic}; after={after.Diagnostic}");
        }
        try
        {
            await Command("panel_update", new() { ["config"] = sourceConfig });
            if (originalPanels.Length == 1)
            {
                await Command("panel_add");
                addedSideTestPanel = State.Get("layout").Get("panels").Items().Last().Text("panel_id");
            }
            string secondId = addedSideTestPanel ?? originalPanels[1].Text("panel_id");
            await Command("panel_update", new() { ["config"] = new
            {
                panel_id = secondId, category = "healing", ranking = "dps", rate_basis = "recent_5s"
            }});
            await Settle();
            // This fixture is a single recorded sample. Let the worker's real
            // age threshold settle its notice before testing window geometry.
            for (int wait = 0; State.Text("status") != "stale" && wait < 50; wait++)
            {
                await Task.Delay(100);
                await Command("snapshot");
            }
            await Settle();
            Require(State.Text("status") == "stale",
                $"static side fixture did not reach its stable stale state: {CaptureHudBaseline().Diagnostic}");
            var initialHud = CaptureHudBaseline();

            fixture.Show();
            Native.Place(fixture, originalPlayer);
            await Settle();
            SideAttachment.FixtureWindow = Native.Handle(fixture);
            SetSideMode(true);
            await SavePlacement();
            await Settle();
            RequireHudUnchanged(initialHud, "entering side mode");
            var expected = SideAttachment.GetPlacement(default, Native.Handle(this), SideWidth);
            var current = Native.Bounds(this);
            Require(expected.State == EmulatorPlacementState.Attached && expected.Bounds is { } rectangle &&
                    current.SequenceEqual(new[] { rectangle.X, rectangle.Y, rectangle.Width, rectangle.Height }) &&
                    current[0] == originalPlayer.Right && current[1] == originalPlayer.Top &&
                    current[3] == originalPlayer.Height, "side window did not align with the emulator fixture");
            Require(State.Get("layout").Bool("side_mode") &&
                    JsonElement.DeepEquals(State.Get("layout").Get("gui"), JsonSerializer.SerializeToElement(normalGeometry)) &&
                    !ContentRoot.IsVisible && SideRoot.IsVisible, "side mode did not preserve the full layout geometry");

            Require(Panels[secondId].View.Get("config").Text("category") == "healing" &&
                    Panels[secondId].View.Get("entries").Items().Any(),
                    "alternate source panel must have data and a different category");
            await VerifySideRanking(Panels[firstId].View, "总伤", "全周期 DPS", expectedSegments: 4);
            VerifySideRankingDuringHover(firstId);
            Screenshot.Window(this, Path.Combine(output, "side-friendly.png"));

            await Command("panel_update", new() { ["config"] = new
            {
                panel_id = firstId, category = "damage", ranking = "recent", rate_basis = "recent_5s"
            }});
            var recent = Panels[firstId].View;
            var recentEntry = recent.Get("entries").Items().First();
            Require(recentEntry.Text("cumulative_display_value") != recentEntry.Text("display_value"),
                    "the recent-sort fixture must distinguish cumulative damage from the ranking value");
            await VerifySideRanking(recent, "总伤", "近 5 秒 DPS", expectedSegments: 1);

            await Command("panel_update", new() { ["config"] = new
            {
                panel_id = firstId, category = "damage", ranking = "dps", rate_basis = "full_cycle", title = "侧栏口径验收"
            }});
            var sideRanking = FindVisual<StatisticPanel>(SideFriendly, _ => true)
                ?? throw new InvalidOperationException("missing side ranking");
            var secondConfig = Panels[secondId].View.Get("config").Clone();
            async Task SetSideFilter(ToggleButton button, bool enabled)
            {
                Require(button.IsVisible && button.IsEnabled, "side damage filter is not available");
                var previous = sideRanking.View.Get("config");
                button.IsChecked = enabled;
                button.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
                for(int wait=0;wait<40 && commands>0;wait++) await Task.Delay(50);
                var config = RequireSharedSideConfig();
                Require(config.Text("category") == previous.Text("category") &&
                        config.Text("ranking") == previous.Text("ranking") &&
                        config.Text("rate_basis") == previous.Text("rate_basis") &&
                        button.IsChecked == enabled, "side filter overwrote unrelated settings");
            }
            JsonElement RequireSharedSideConfig()
            {
                var config = Panels[firstId].View.Get("config");
                var saved = State.Get("layout").Get("panels").Items().Single(panel => panel.Text("panel_id") == firstId);
                Require(JsonElement.DeepEquals(config, saved) &&
                        JsonElement.DeepEquals(config, sideRanking.View.Get("config")) &&
                        JsonElement.DeepEquals(config, hud.Panel.View.Get("config")) &&
                        JsonElement.DeepEquals(secondConfig, Panels[secondId].View.Get("config")) &&
                        config.Text("title") == "侧栏口径验收",
                        "side control did not update its shared panel and HUD, or overwrote another panel or the title");
                return config;
            }
            async Task SelectSideOption(ComboBox selector, string option, string category, string ranking, string rate)
            {
                Require(selector.IsVisible && selector.IsEnabled, "side selector is not available");
                selector.SelectedItem = selector.Items.OfType<ComboBoxItem>().Single(item => Equals(item.Tag, option));
                for (int wait = 0; wait < 40 && commands > 0; wait++) await Task.Delay(50);
                await Settle();
                var config = RequireSharedSideConfig();
                Require(config.Text("category") == category && config.Text("ranking") == ranking &&
                        config.Text("rate_basis") == rate && config.Bool("effective_only") && config.Bool("boss_only") &&
                        Equals((selector.SelectedItem as ComboBoxItem)?.Tag, option),
                        "side selector did not persist the selected category/rate or preserve both damage filters");
            }
            await SetSideFilter(sideRanking.EffectiveOnly, true);
            Require(Panels[firstId].View.Get("config").Bool("effective_only"),
                    "side effective filter did not reach the worker");
            await VerifySideRanking(Panels[firstId].View, "有效伤害", "全周期 DPS", expectedSegments: 4);

            await SetSideFilter(sideRanking.BossOnly, true);
            await Settle();
            var scoped = Panels[firstId].View;
            Require(StatisticPanel.IsBossScope(sideRanking.View.Get("config")) &&
                    sideRanking.View.Get("config").Bool("effective_only") &&
                    sideRanking.Heading.Text.Contains("仅首领") &&
                    !sideRanking.View.Bool("boss_damage_available") &&
                    sideRanking.View.Get("entries").Items().Count() == 0 &&
                    sideRanking.RateNotice.IsVisible && sideRanking.RateNotice.Text == scoped.Text("boss_damage_reason"),
                    "side ranking lost the first panel's boss scope or used all-target fallback");

            await SelectSideOption(sideRanking.Rate, "recent_5s", "damage", "dps", "recent_5s");
            Require(sideRanking.SideRateHeading.Text == "DPS" && sideRanking.Heading.Text.Contains("近 5 秒"),
                    "side DPS did not switch to the selected rate basis");
            await Command("panel_update", new() { ["config"] = new
            {
                panel_id = firstId, category = "damage", ranking = "recent", rate_basis = "recent_5s",
                title = "侧栏口径验收", effective_only = true, boss_only = true
            }});
            await SelectSideOption(sideRanking.Category, "healing", "healing", "recent", "recent_5s");
            Require(!sideRanking.EffectiveOnly.IsVisible && !sideRanking.BossOnly.IsVisible,
                    "side healing exposed damage-only filters");
            await SelectSideOption(sideRanking.Rate, "engagement", "healing", "recent", "engagement");
            Require(sideRanking.SideRateHeading.Text == "HPS" && sideRanking.Heading.Text.Contains("接敌"),
                    "side healing did not display the selected HPS basis");
            await SelectSideOption(sideRanking.Category, "shield", "shield", "total", "recent_5s");
            Require(sideRanking.Rate.IsVisible && !sideRanking.Rate.IsEnabled && sideRanking.SideRateHeading.Text == "—" &&
                    !sideRanking.EffectiveOnly.IsVisible && !sideRanking.BossOnly.IsVisible,
                    "side shield retained DPS sorting, enabled a rate basis or exposed damage-only filters");
            await SelectSideOption(sideRanking.Category, "damage", "damage", "total", "recent_5s");
            Require(sideRanking.Rate.IsVisible && sideRanking.Rate.IsEnabled &&
                    sideRanking.EffectiveOnly.IsVisible && sideRanking.EffectiveOnly.IsChecked == true &&
                    sideRanking.BossOnly.IsVisible && sideRanking.BossOnly.IsChecked == true,
                    "side damage did not restore the saved filters and reenable its rate selector");

            await SetSideFilter(sideRanking.OverflowDamage, true);
            Require(sideRanking.View.Get("config").Bool("boss_only") &&
                    !sideRanking.View.Get("config").Bool("effective_only"),
                    "side effective filter cleared the boss scope");
            await SetSideFilter(sideRanking.BossOnly, false);
            Require(!sideRanking.View.Get("config").Bool("boss_only") && sideRanking.Rows.Items.Count > 0,
                    "side boss filter could not leave a scope with unavailable data");

            await Command("panel_update", new() { ["config"] = sourceConfig });
            await Settle();
            // Controls above legitimately resize rows/notices and can clamp a
            // HUD into the work area. Subsequent checks change only side geometry.
            var sideOnlyHud = CaptureHudBaseline();
            int minimumSideWidth = (int)Math.Round(280 * VisualTreeHelper.GetDpi(fixture).DpiScaleX);
            var widePlayer = new System.Drawing.Rectangle(work.Left, originalPlayer.Top,
                work.Width - minimumSideWidth, originalPlayer.Height);
            Native.Place(fixture, widePlayer);
            await Settle();
            UpdateSidePlacement();
            await Settle();
            Require(Math.Abs(Native.Bounds(this)[2] - minimumSideWidth) <= 2,
                    "sidebar fixture did not use the minimum attachment width");
            var controls = new FrameworkElement[] { sideRanking.CategoryField, sideRanking.RateField,
                sideRanking.EffectiveOnly, sideRanking.BossOnly };
            var toolbar = sideRanking.Selectors;
            Require(controls.All(control =>
            {
                var topLeft = control.TranslatePoint(new Point(), toolbar);
                var bottomRight = control.TranslatePoint(new Point(control.ActualWidth, control.ActualHeight), toolbar);
                return control.IsVisible && control.ActualWidth > 0 && control.ActualHeight > 0 &&
                       topLeft.X >= -1 && topLeft.Y >= -1 && bottomRight.X <= toolbar.ActualWidth + 1 &&
                       bottomRight.Y <= toolbar.ActualHeight + 1;
            }),
                    "side selectors or damage filters were clipped at the minimum width");
            Native.Place(fixture, originalPlayer);
            UpdateSidePlacement();
            await Settle();

            SideTabs.SelectedIndex = 1;
            await Settle();
            Require(ReferenceEquals(SideEnemyHost.Content, EnemySummary) && TargetSummary.IsVisible &&
                    HasText(TargetSummary, "源石虫") && HasText(TargetSummary, "180"),
                    "side enemy tab lost the existing enemy unit card");
            enemyPin = (ToggleButton?)FindAutomationElement(TargetSummary, "LockLiveEnemy");
            Require(enemyPin is not null, "side enemy tab lost the original enemy pin control");
            enemyPin!.IsChecked = true;
            Screenshot.Window(this, Path.Combine(output, "side-enemy.png"));

            var moved = new System.Drawing.Rectangle(originalPlayer.X + 60, originalPlayer.Y + 18,
                originalPlayer.Width - 24, originalPlayer.Height - 32);
            Native.Place(fixture, moved);
            UpdateSidePlacement();
            await Settle();
            current = Native.Bounds(this);
            Require(current[0] == moved.Right && current[1] == moved.Top && current[3] == moved.Height,
                    "side window did not follow the fixture move and resize");
            await VerifySideZOrder(fixture, moved, current);
            fixture.WindowState = WindowState.Minimized;
            await Settle();
            UpdateSidePlacement();
            Require(WindowState == WindowState.Minimized && sideMinimizedWithPlayer &&
                    State.Get("layout").Bool("side_mode"),
                    "side panel did not minimize with the attached fixture");
            fixture.WindowState = WindowState.Normal;
            await Settle();
            UpdateSidePlacement();
            Require(WindowState == WindowState.Normal && !sideMinimizedWithPlayer &&
                    SideAttachmentStatus.Visibility == Visibility.Collapsed && current.SequenceEqual(Native.Bounds(this)),
                    "side panel did not restore to the attached bounds");

            MinimizeWindow(this, new RoutedEventArgs());
            fixture.WindowState = WindowState.Minimized;
            UpdateSidePlacement();
            fixture.WindowState = WindowState.Normal;
            UpdateSidePlacement();
            Require(WindowState == WindowState.Minimized && !sideMinimizedWithPlayer,
                    "restoring the fixture undid a manual side panel minimize");
            ShowGui();

            fixture.WindowState = WindowState.Minimized;
            UpdateSidePlacement();
            ShowGui();
            UpdateSidePlacement();
            Require(WindowState == WindowState.Normal && SideAttachmentStatus.Text == "MuMu 已最小化",
                    "manual recovery of the side panel did not stay open");
            fixture.WindowState = WindowState.Normal;
            UpdateSidePlacement();

            fixture.WindowState = WindowState.Minimized;
            UpdateSidePlacement();
            Require(WindowState == WindowState.Minimized, "side panel did not follow a second minimize");
            SideAttachment.FixtureWindow = 0;
            UpdateSidePlacement();
            Require(WindowState == WindowState.Normal && SideAttachmentStatus.Text == "等待 MuMu 窗口",
                    "side panel stayed minimized after the attached player went away");
            fixture.WindowState = WindowState.Normal;
            SideAttachment.FixtureWindow = Native.Handle(fixture);

            var shortPlayer = new System.Drawing.Rectangle(moved.X, moved.Y, moved.Width, Math.Min(moved.Height, 260));
            Native.Place(fixture, shortPlayer);
            UpdateSidePlacement();
            await Settle();
            Require(TargetSummary.Child is ScrollViewer { ScrollableHeight: > 0 },
                    "short side enemy tab did not scroll to its lower unit cards");
            RequireHudUnchanged(sideOnlyHud, "moving and minimizing the side window");
            SetSideMode(false);
            await Settle();
            RequireHudUnchanged(sideOnlyHud, "leaving side mode");
        }
        finally
        {
            SetSideMode(false);
            SideAttachment.FixtureWindow = 0;
            fixture.Close();
            await Command("panel_update", new() { ["config"] = originalPanels[0] });
            if (addedSideTestPanel is not null)
                await Command("panel_delete", new() { ["panel_id"] = addedSideTestPanel });
            else if (originalPanels.Length > 1)
                await Command("panel_update", new() { ["config"] = originalPanels[1] });
            await SavePlacement();
            await Settle();
        }
        Require(!State.Get("layout").Bool("side_mode") && LiveBody.Children.Contains(EnemySummary) &&
                normalGeometryBefore == JsonSerializer.Serialize(Native.Geometry(this)) && enemyPin?.IsChecked == true,
                "returning to full mode did not restore the regular window");
        enemyPin!.IsChecked = false;
    }

    private async Task VerifySideZOrder(Window player, System.Drawing.Rectangle playerBounds, int[] sideBounds)
    {
        var side = new System.Drawing.Rectangle(sideBounds[0], sideBounds[1], sideBounds[2], sideBounds[3]);
        nint playerHandle = Native.Handle(player);
        nint sideHandle = Native.Handle(this);
        const uint nextWindow = 2;
        const uint noMoveSizeOrActivate = 0x0013;
        const long topmostStyle = 0x00000008;
        Require(GetCursorPos(out var originalPointer), "could not capture pointer before side z-order verification");

        var cover = new Window
        {
            Title = "ArkDPS side mode covering fixture",
            WindowStyle = WindowStyle.None,
            ResizeMode = ResizeMode.NoResize,
            ShowActivated = false
        };
        try
        {
            // Use only our private windows to change the z-order. This models
            // focus switches without depending on Windows granting foreground access.
            cover.Show();
            Native.Place(cover, System.Drawing.Rectangle.Union(playerBounds, side));
            nint coverHandle = Native.Handle(cover);
            int clickX = playerBounds.Left + 20;
            int clickY = playerBounds.Top + 20;
            bool FixturesAreNotTopmost() =>
                ((Native.ExStyle(cover) | Native.ExStyle(player) | Native.ExStyle(this)) & topmostStyle) == 0;
            string InputDiagnostic()
            {
                nint hit = WindowFromPoint(new PointNative { X = clickX, Y = clickY });
                return $"point=({clickX},{clickY}), hit={hit:X}, root={GetAncestor(hit, 2):X}, " +
                    $"foreground={GetForegroundWindow():X}, " +
                    $"cover={coverHandle:X}/{string.Join(',', Native.Bounds(cover))}/ex={Native.ExStyle(cover):X}, " +
                    $"player={playerHandle:X}/{string.Join(',', Native.Bounds(player))}/ex={Native.ExStyle(player):X}, " +
                    $"side={sideHandle:X}/{string.Join(',', Native.Bounds(this))}/ex={Native.ExStyle(this):X}";
            }
            nint NextFixture(nint window)
            {
                nint next = GetWindow(window, nextWindow);
                while (next != 0 && next != sideHandle && next != coverHandle && next != playerHandle)
                    next = GetWindow(next, nextWindow);
                return next;
            }
            Require(SetWindowPos(coverHandle, playerHandle, 0, 0, 0, 0, noMoveSizeOrActivate) &&
                    SetWindowPos(sideHandle, coverHandle, 0, 0, 0, 0, noMoveSizeOrActivate) &&
                    NextFixture(playerHandle) == coverHandle && NextFixture(coverHandle) == sideHandle,
                    $"could not set up an occluded side window: player={playerHandle:X} cover={coverHandle:X} " +
                    $"side={sideHandle:X}, next player={NextFixture(playerHandle):X}, next cover={NextFixture(coverHandle):X}");
            nint foreground = GetForegroundWindow();
            UpdateSidePlacement();
            Require(WindowState == WindowState.Normal && player.WindowState == WindowState.Normal &&
                    NextFixture(playerHandle) == sideHandle && NextFixture(sideHandle) == coverHandle &&
                    GetForegroundWindow() == foreground,
                    "side window stayed behind the cover when the emulator came forward without minimizing: " +
                    $"next player={NextFixture(playerHandle):X}, next side={NextFixture(sideHandle):X}, " +
                    $"foreground before={foreground:X}, after={GetForegroundWindow():X}");

            // Acquire foreground through real input. HWND_TOP alone cannot
            // put this non-topmost fixture above an existing topmost HUD.
            // This temporary promotion is preparation, not the z-order under test.
            cover.Topmost = true;
            await Settle();
            Require(GetAncestor(WindowFromPoint(new PointNative { X = clickX, Y = clickY }), 2) == coverHandle,
                    "covering fixture did not own the verification click position: " + InputDiagnostic());
            Click(clickX, clickY);
            await WaitForClick(() => GetForegroundWindow() == coverHandle);
            Require(GetForegroundWindow() == coverHandle,
                    "covering fixture did not gain focus after the click: " + InputDiagnostic());
            cover.Topmost = false;
            await Settle();
            Require(FixturesAreNotTopmost() && GetForegroundWindow() == coverHandle,
                    "covering fixture preparation did not restore the ordinary z-order band and focus: " + InputDiagnostic());
            Require(SetWindowPos(sideHandle, coverHandle, 0, 0, 0, 0, noMoveSizeOrActivate) &&
                    SetWindowPos(playerHandle, sideHandle, 0, 0, 0, 0, noMoveSizeOrActivate) &&
                    NextFixture(coverHandle) == sideHandle && NextFixture(sideHandle) == playerHandle,
                    $"could not place an active covering fixture: side={NextFixture(coverHandle):X}, " +
                    $"player={NextFixture(sideHandle):X}, foreground={GetForegroundWindow():X}");
            UpdateSidePlacement();
            Require(NextFixture(coverHandle) == playerHandle && NextFixture(playerHandle) == sideHandle &&
                    GetForegroundWindow() == coverHandle,
                    "side window rose above a window that covers the emulator: " + InputDiagnostic());
            Require(FixturesAreNotTopmost(),
                    "side z-order verification promoted a fixture to topmost: " + InputDiagnostic());
        }
        finally
        {
            try { cover.Close(); }
            finally { SetCursorPos(originalPointer.X, originalPointer.Y); }
        }
    }

    private async Task VerifySideRanking(JsonElement source, string expectedMetric, string expectedRateLabel, int expectedSegments)
    {
        var sourcePanel = FindVisual<StatisticPanel>(SideFriendly, _ => true);
        var ranking = sourcePanel is null ? null : FindAutomationElement(sourcePanel, "SideDpsRanking") as ListBox;
        Require(ranking is { Items.Count: > 1 }, "side mode does not reuse the live statistic panel");
        var expectedEntries = source.Get("entries").Items().ToArray();
        Require(ranking!.Items.Cast<RowItem>().Select(row => row.Id)
            .SequenceEqual(expectedEntries.Select(entry => entry.Text("owner_id"))),
            "side ranking did not follow the first live panel's order and owners");
        ranking.SelectedIndex = 0;
        ranking.ScrollIntoView(ranking.SelectedItem);
        await Settle();
        var expected = expectedEntries[0];
        string name = expected.Text("name");
        var primary = FindAutomationElement(SideFriendly, "CompactOperatorStats");
        var totalMetric = primary is null ? null : FindAutomationElement(primary, "CompactOperatorMetric0");
        var rateMetric = primary is null ? null : FindAutomationElement(primary, "CompactOperatorMetric1");
        Require(primary is not null && HasText(primary, name + " · 主要数据") &&
                totalMetric is not null && HasText(totalMetric, expectedMetric) &&
                rateMetric is not null && HasText(rateMetric, expectedRateLabel) &&
                FindAutomationElement(SideFriendly, "CompactOperatorComposition") is null &&
                FindVisual<LiveTrendView>(SideFriendly, _ => true) is null,
                "side details did not use the selected operator's primary data card");
        var container = (ListBoxItem)ranking.ItemContainerGenerator.ContainerFromIndex(0);
        var operatorName = FindAutomationElement(container, "SideRankingOperatorName") as TextBlock;
        Require(operatorName is { IsVisible: true } && operatorName.Text == name &&
                FindVisual<TextBlock>(container, text => text.IsVisible && text.Text == "1") is null &&
                System.Windows.Automation.AutomationProperties.GetName(container) == name,
                "side ranking did not display the accessible operator name without a rank");
        var total = FindAutomationElement(container, "SideRankingTotal") as TextBlock;
        var rate = FindAutomationElement(container, "SideRankingRate") as TextBlock;
        Require(total is { IsVisible: true } && total.Text == expected.Text("cumulative_display_value") &&
                rate is { IsVisible: true } && rate.Text == expected.Text("rate_text") && total.Text != rate.Text,
                "side ranking lost separate cumulative output and selected rate values");
        var bar = FindAutomationElement(container, "SideRankingContribution") as ContributionBar;
        Require(bar is { IsVisible: true, ActualWidth: > 0 } &&
                JsonElement.DeepEquals(bar.Data.Get("segments"), expected.Get("segments")) &&
                bar.Data.Get("segments").Items().Count() == expectedSegments &&
                bar.Data.Number("bar_ratio") == expected.Number("bar_ratio"),
                "side ranking did not render the first panel's segmented contribution bar");
        Require(operatorName!.TranslatePoint(new Point(0,operatorName.ActualHeight),container).Y <=
                bar!.TranslatePoint(new Point(0,0),container).Y,
                "side ranking did not place the operator name above the contribution bar");
        Require(sourcePanel!.ReferenceFooter.IsVisible &&
                sourcePanel.ReferenceFooterTotal.Text == source.Text("footer_total_display") &&
                sourcePanel.ReferenceFooterRate.Text == source.Text("footer_rate_display"),
                "side ranking footer did not render the first panel's team totals");
    }

    private void VerifySideRankingDuringHover(string panelId)
    {
        var ranking = (ListBox)(FindAutomationElement(SideFriendly, "SideDpsRanking")
            ?? throw new InvalidOperationException("side ranking missing during hover test"));
        var pinned = (RowItem)ranking.Items[0];
        var promoted = (RowItem)ranking.Items[1];
        ranking.SelectedItem = pinned;
        var original = State.Clone();
        var next = System.Text.Json.Nodes.JsonNode.Parse(original.GetRawText())!;
        var panel = next["panels"]!.AsArray().First(value =>
            value!["config"]!["panel_id"]!.GetValue<string>() == panelId)!;
        var entries = panel["entries"]!.AsArray();
        var promotedEntry = entries[1]!;
        entries.RemoveAt(1);
        entries.Insert(0, promotedEntry);
        double newTotal = pinned.Entry.Number("value") + 5000;
        promotedEntry["value"] = newTotal;
        string shownTotal = Json.CompactAmount(newTotal);
        promotedEntry["display_value"] = shownTotal;
        promotedEntry["cumulative_display_value"] = shownTotal;

        // Route WPF hover without moving the desktop cursor or obscuring the HUD.
        void Hover(RoutedEvent routedEvent) => ranking.RaiseEvent(new System.Windows.Input.MouseEventArgs(
            System.Windows.Input.Mouse.PrimaryDevice, Environment.TickCount) { RoutedEvent = routedEvent });

        Hover(System.Windows.Input.Mouse.MouseEnterEvent);
        try
        {
            ApplyFixture(next);
            var expected = Panels[panelId].View.Get("entries").Items().Select(entry => entry.Text("owner_id"));
            Require(ranking.Items.Cast<RowItem>().Select(row => row.Id).SequenceEqual(expected) &&
                    ReferenceEquals(ranking.Items[0], promoted) && promoted.CumulativeTotal == shownTotal,
                    "hovering the side ranking delayed a new rank order or cumulative value");
            Require(ReferenceEquals(ranking.SelectedItem, pinned) &&
                    HasText(SideFriendly, pinned.Name + " · 主要数据"),
                    "a live side ranking reorder changed the pinned operator");
        }
        finally
        {
            Hover(System.Windows.Input.Mouse.MouseLeaveEvent);
            ApplyState(original);
        }
    }

    private void ApplyFixture(System.Text.Json.Nodes.JsonNode state)
    {
        using var document = JsonDocument.Parse(state.ToJsonString());
        ApplyState(document.RootElement.Clone());
    }
    private void VerifyEnemyPaging(System.Text.Json.Nodes.JsonNode fixture)
    {
        FrameworkElement Find(string id) => FindAutomationElement(TargetSummary, id)
            ?? throw new InvalidOperationException("missing enemy control: " + id);

        var state=fixture.DeepClone();
        var rows=System.Text.Json.Nodes.JsonNode.Parse("""
            [
              {"instance_uid":"101","eid":"enemy_a","name":"首位敌人","lifecycle":"active","alive":true,"hp":900,"max_hp":1000,"atk":173},
              {"instance_uid":"102","eid":"enemy_a","name":"同型敌人","lifecycle":"active","alive":true,"hp":800,"max_hp":1200,"atk":214},
              {"instance_uid":"103","eid":"enemy_b","name":"次型敌人","lifecycle":"active","alive":true,"hp":600},
              {"instance_uid":"104","eid":"enemy_c","name":"第三型敌人","lifecycle":"active","alive":true,"hp":300},
              {"instance_uid":"105","eid":"enemy_d","name":"已离场敌人","lifecycle":"departed","alive":false,"hp":0,"max_hp":9000},
              {"instance_uid":"106","eid":"enemy_e","name":"推断敌人","lifecycle":"active","alive":true,"hp":10000,"entry_inferred":true}
            ]
            """)!.AsArray();
        state["enemy"]!["rows"]=rows;

        void Publish(string battle = "synthetic-enemy-paging") =>
            TargetSummary.Update(battle, JsonSerializer.SerializeToElement(state["enemy"]), "");

        try
        {
            Publish();
            var first = Find("LiveEnemyCard1");
            var second = Find("LiveEnemyCard2");
            var third = Find("LiveEnemyCard3");
            var previous = (Button)Find("PreviousLiveEnemy");
            var next = (Button)Find("NextLiveEnemy");
            var pin = (System.Windows.Controls.Primitives.ToggleButton)Find("LockLiveEnemy");
            Require(System.Windows.Automation.AutomationProperties.GetName(previous)=="上一名敌人" &&
                    System.Windows.Automation.AutomationProperties.GetName(next)=="下一名敌人",
                    "enemy paging arrows lack accessible names");
            Require(HasText(first,"首位敌人") && HasText(first,"173") &&
                    HasText(second,"次型敌人") && HasText(third,"第三型敌人") &&
                    !HasText(TargetSummary,"推断敌人") && !previous.IsEnabled && next.IsEnabled,
                    "cards did not prefer distinct confirmed live types or render attack");
            next.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
            Require(HasText(first,"同型敌人") && HasText(first,"214") && HasText(second,"次型敌人"),
                    "right arrow did not skip instances already shown on other cards");
            pin.IsChecked = true;
            rows[1]!["hp"]=230;
            Publish();
            Require(HasText(first,"同型敌人") && HasText(first,"230") && !next.IsEnabled && !previous.IsEnabled,
                    "locked card did not follow the exact instance after HP reorder");
            rows[1]!["alive"]=false;
            rows[1]!["lifecycle"]="departed";
            rows[1]!["hp"]=0;
            rows[1]!["atk"]=null;
            Publish();
            Require(pin.IsChecked == true && HasText(first,"同型敌人") && HasText(first,"214"),
                    "locked card lost the departed instance or last confirmed attributes");
            foreach(int index in new[] { 0, 2, 3 })
            {
                rows[index]!["alive"]=false;
                rows[index]!["lifecycle"]="departed";
            }
            Publish();
            pin.IsChecked = false;
            Require(HasText(TargetSummary,"已离场敌人") || next.IsEnabled || previous.IsEnabled,
                    "departed types disappeared from the cards and queue");
            pin.IsChecked = true;
            Publish("synthetic-enemy-paging-next");
            Require(pin.IsChecked == false, "enemy lock carried over to a new battle");
        }
        finally
        {
            UpdateEnemySummary();
        }
    }
    // Frozen Python projections: verification exercises rendering, never a second metric reducer.
    private static System.Text.Json.Nodes.JsonNode VerificationReading(string name,string metric)
    {
        using var stream=typeof(Inspector).Assembly.GetManifestResourceStream("ArkDPS.InspectorReadings")
            ?? throw new InvalidOperationException("missing Python Inspector readings fixture");
        var cases=System.Text.Json.Nodes.JsonNode.Parse(stream)!.AsArray();
        return cases.First(item=>item!["name"]!.GetValue<string>()==name)!["readings"]![metric]!.DeepClone();
    }

    private void VerifyMitigationDisplay()
    {
        var original = Panels.Values.First().View;
        var fixture = System.Text.Json.Nodes.JsonNode.Parse(original.GetRawText())!;
        string owner = original.Get("entries").Items().First().Text("owner_id");
        var inspector = new Inspector { CompactReference = true };
        inspector.Pin(owner, original);
        FrameworkElement Ratio() => FindAutomationElement(inspector, "CompactOperatorRatioMitigation")
            ?? throw new InvalidOperationException("missing mitigation ring");
        void Apply(string name)
        {
            fixture["details_by_owner"]![owner]!["readings"]!["mitigation"]=VerificationReading(name,"mitigation");
            inspector.Update(JsonSerializer.SerializeToElement(fixture));
        }
        Require(HasText(Ratio(),"—"),"unavailable mitigation rendered as zero");
        Apply("verify_observed");
        var observedMitigation=Ratio();
        Require(HasText(observedMitigation,"58%") && HasText(observedMitigation,"已观察减伤率") &&
                observedMitigation.ToolTip is ToolTip {Content:TextBlock observedTip} &&
                observedTip.Text.Contains("护甲/魔抗、物法减伤、脆弱增伤和造成伤害增加类藏品综合作用后的伤害 ÷ 原始伤害") &&
                observedTip.Text.Contains("已配对的 27 击"),
                "partial mitigation did not expose its measured value and sample scope");
        Apply("verify_negative");
        Require(HasText(observedMitigation,"-11%") && HasText(observedMitigation,"已观察减伤率") &&
                observedMitigation.ToolTip is ToolTip {Content:TextBlock negativeTip} &&
                negativeTip.Text.Contains("无法确定差额来自哪项修正") &&
                negativeTip.Text.Contains("已配对的 27 击"),
                "negative observed mitigation did not retain its sign, uncertainty and sample scope");
        Apply("verify_small");
        Require(observedMitigation.ToolTip is ToolTip {Content:TextBlock smallTip} &&
                smallTip.Text.Contains("舍入前比例 0.23%"),
                "a small nonzero rate did not retain its precision in the explanation");
        Apply("verify_observed_zero");
        Require(HasText(observedMitigation,"0%") && HasText(observedMitigation,"已观察减伤率") &&
                observedMitigation.ToolTip is ToolTip {Content:TextBlock zeroTip} &&
                zeroTip.Text.Contains("公式前 166,730，结算 166,730") &&
                zeroTip.Text.Contains("测量精度内相同") && zeroTip.Text.Contains("已配对的 68 击") &&
                zeroTip.Text.Contains("事件覆盖已结束"),
                "verified zero mitigation did not expose its paired values and coverage gap");
        Apply("verify_complete_zero");
        Require(HasText(Ratio(),"0%") &&
                HasText(Ratio(),"被减伤率") &&
                !HasText(Ratio(),"已观察减伤率"),
                "complete zero mitigation did not take precedence over the observed subset");

        Apply("verify_per_hit");
        Require(HasText(Ratio(),"23%") && HasText(Ratio(),"已观察减伤率") &&
                Ratio().ToolTip is ToolTip {Content:TextBlock perHitTip} &&
                perHitTip.Text.Contains("已配对的 3 击") && perHitTip.Text.Contains("仅核实三次命中"),
                "verified per-hit mitigation was replaced by aggregate mitigation");
        Apply("verify_missing");
        Require(HasText(Ratio(),"—") && !HasText(Ratio(),"0%"),
                "missing per-hit mitigation borrowed legacy data");
    }

    // The trimmed source is ranking input; the inspector receives Python's
    // selected metric through details_by_owner, without a legacy fallback.
    private static void VerifySkillSplitContract(JsonElement view,string owner)
    {
        var split=view.Get("details_by_owner").Get(owner).Get("readings")
            .Get("skill_split").Get("nominal");
        Require(split.Get("skill").ValueKind==JsonValueKind.Number &&
                split.Get("non_skill").ValueKind==JsonValueKind.Number,
                "skill / non-skill split missing from canonical operator detail reading");
    }

    private void VerifyPartialMetricCoverage()
    {
        var original=Panels.Values.First().View;
        var fixture=System.Text.Json.Nodes.JsonNode.Parse(original.GetRawText())!;
        string owner=original.Get("entries").Items().First().Text("owner_id");
        fixture["config"]!["effective_only"]=true;
        fixture["details_by_owner"]![owner]!["effective_damage"]=4321;
        var coverage=System.Text.Json.Nodes.JsonNode.Parse("""
            {
              "effective_damage":{"failed_share":0.31,"basis":"累计结算伤害","reason":"部分伤害缺少扣血证据"},
              "shield":{"failed_share":null,"reason":"仅有已观察护盾"}
            }
            """)!;
        fixture["details_by_owner"]![owner]!["coverage"]=coverage;
        fixture["entries"]![0]!["coverage"]=coverage.DeepClone();
        var packed=JsonSerializer.SerializeToElement(fixture);
        var ranked=new RowItem {Entry=packed.Get("entries").Items().First()};
        Require(ranked.DisplayName.StartsWith("* ") &&
                ranked.Tooltip.Contains("统计失败占比 31%") &&
                ranked.Tooltip.Contains("分母：累计结算伤害") &&
                ranked.Tooltip.Contains("有效护盾 统计失败占比 未知"),
                "ranking tooltip did not separate known and unknown coverage");
        var inspector=new Inspector {CompactReference=true};
        inspector.Pin(owner,packed);
        Require(HasText(inspector,"已观察有效伤害") && HasText(inspector,"4,321") &&
                HasText(inspector,"有效伤害 31%") && HasText(inspector,"有效护盾 未知"),
                "inspector hid observed effective damage or displayed an unverified fraction");
        var hudPanel=new StatisticPanel();
        hudPanel.ConfigureHud();
        hudPanel.Update(packed);
        Require(hudPanel.PanelKind.Text.Contains("部分统计") &&
                ((RowItem)hudPanel.Rows.Items[0]).DisplayName.StartsWith("* "),
                "HUD did not mark partial ranking values");
        var historyPanel=new StatisticPanel {IsHistory=true};
        historyPanel.Update(packed);
        Require(historyPanel.Coverage.Text.Contains("统计失败占比"),
                "history ranking did not show partial coverage");

        var verified=System.Text.Json.Nodes.JsonNode.Parse("""
            {"effective_damage":{"failed_share":0.06666666666666667,"basis_kind":"hits",
                "basis":"可对账的伤害命中数","reason":"部分命中无法确认扣盾",
                "unverified_hits":1,"observed_hits":15}}
            """)!;
        fixture["entries"]![0]!["coverage"]=verified;
        var hitView=JsonSerializer.SerializeToElement(fixture);
        ranked.Entry=hitView.Get("entries").Items().First();
        historyPanel.Update(hitView);
        Require(ranked.Tooltip.Contains("未核实命中 1/15（6.7%）") &&
                !ranked.Tooltip.Contains("统计失败占比") &&
                historyPanel.Coverage.Text.Contains("查看命中核实情况"),
                "verified damage coverage used the legacy failed-damage label for a hit count");

        const string teamCoverage="全队有效伤害覆盖不完整 · 30 次伤害命中未归属";
        fixture["team_coverage_note"]=teamCoverage;
        fixture["entries"]![0]!["coverage"]=new System.Text.Json.Nodes.JsonObject();
        fixture["share_scope"]="known";
        fixture["share_known"]=false;
        var teamView=JsonSerializer.SerializeToElement(fixture);
        var sidePanel=new StatisticPanel();
        sidePanel.ConfigureSideRanking();
        foreach(var panel in new[] {historyPanel,sidePanel,hudPanel})
        {
            panel.Update(teamView);
            var label=panel.IsHud ? panel.PanelKind : panel.Coverage;
            var clean=(RowItem)panel.Rows.Items[0];
            string visible=panel.IsHud ? "全队覆盖不完整" : teamCoverage;
            Require(label.Visibility==Visibility.Visible && label.Text.Contains(visible) &&
                    label.ToolTip is string tooltip && tooltip.Contains(teamCoverage) &&
                    clean.CoverageMarker.Length==0 && !clean.Tooltip.Contains(teamCoverage),
                    "team attribution gap must stay in the panel notice and outside operator coverage");
            panel.Update(packed);
            Require(!label.Text.Contains(visible), "cleared team notice remained visible");
        }

        var row=fixture["source"]![owner]!;
        var detail=fixture["details_by_owner"]![owner]!;
        row["types_available"]=true;
        row["types_stale"]=false;
        row["damage_by_type"]=System.Text.Json.Nodes.JsonNode.Parse("""{"physical":100,"arts":200,"elemental":0,"true":0}""");
        detail["effective_damage_by_type"]=null;
        var historyInspector=new Inspector();
        var liveFallback=JsonSerializer.SerializeToElement(fixture);
        inspector.Update(liveFallback);
        historyInspector.Pin(owner,liveFallback);
        var composition=FindAutomationElement(inspector,"CompactOperatorComposition")
            ?? throw new InvalidOperationException("missing damage composition");
        Require(HasText(composition,"溢出总伤属性构成") && HasText(composition,"300") &&
                HasText(composition,"33%") && HasText(composition,"67%") &&
                !HasText(composition,"4,321") &&
                HasText(historyInspector,"溢出总伤属性构成") && HasText(historyInspector,"33%") &&
                HasText(historyInspector,"有效伤害属性未知"),
                "missing effective breakdown hid or mislabeled the published raw damage types");

        coverage["effective_damage_by_type"]=coverage["effective_damage"]!.DeepClone();
        detail["effective_damage_by_type"]=System.Text.Json.Nodes.JsonNode.Parse("""{"physical":10,"arts":15}""");
        void UpdateComposition()
        {
            var current=JsonSerializer.SerializeToElement(fixture);
            inspector.Update(current);
            historyInspector.Update(current);
        }
        UpdateComposition();
        Require(HasText(composition,"已观察有效伤害属性构成") && HasText(composition,"25") &&
                HasText(composition,"40%") && HasText(composition,"60%") &&
                !HasText(composition,"溢出总伤属性构成") && !HasText(composition,"4,321") &&
                HasText(historyInspector,"已观察有效伤害属性构成") && HasText(historyInspector,"60%"),
                "known effective type subset did not replace the raw snapshot composition");

        row["types_stale"]=true;
        detail["effective_damage_by_type"]=null;
        UpdateComposition();
        Require(HasText(composition,"伤害属性未知") && !HasText(composition,"300") &&
                !HasText(composition,"40%") && HasText(historyInspector,"伤害属性未知"),
                "unknown effective types rendered a stale chart or borrowed the effective total");

        fixture["config"]!["effective_only"]=false;
        coverage["damage_by_type"]=coverage["effective_damage"]!.DeepClone();
        detail["damage_by_type"]=System.Text.Json.Nodes.JsonNode.Parse("""{"arts":20,"elemental":30}""");
        UpdateComposition();
        Require(HasText(composition,"已观察溢出总伤属性构成") && HasText(composition,"50") &&
                HasText(composition,"40%") && HasText(composition,"60%") &&
                HasText(historyInspector,"已观察溢出总伤属性构成"),
                "published partial raw types were replaced by stale native types");

        detail["readings"]!["overkill"]=VerificationReading("verify_overflow_partial","overkill");
        detail["overkill_base_damage"]=100;
        detail["overkill_coverage_complete"]=false;
        detail["observed_overkill_damage"]=10;
        detail["overkill_matched_hits"]=3;
        detail["overkill_unverified_share"]=.25;
        UpdateComposition();
        var overflow=FindAutomationElement(inspector,"CompactOperatorRatioOverkill")
            ?? throw new InvalidOperationException("missing operator overkill ratio");
        Require(HasText(overflow,"已观察伤害溢出率") && HasText(overflow,"10%") &&
                overflow.ToolTip is ToolTip {Content:TextBlock overflowTip} &&
                overflowTip.Text.Contains("同一批已核实命中") && overflowTip.Text.Contains("25%") &&
                HasText(historyInspector,"已观察过量伤害"),
                "partial overflow did not use its own confirmed basis or show the evidence gap");
        detail["readings"]!["overkill"]=VerificationReading("verify_overflow_zero","overkill");
        detail["overkill_coverage_complete"]=true;
        detail["observed_overkill_damage"]=0;
        detail["overkill_damage"]=0;
        detail["overkill_unverified_share"]=0;
        UpdateComposition();
        Require(HasText(overflow,"0%") && !HasText(overflow,"已观察伤害溢出率"),
                "confirmed zero overflow was hidden or presented as partial");
    }

    private async Task VerifyLoneTrailLayout(string output, List<string> checks)
    {
        await Command("theme", new() { ["theme"] = Theme.LoneTrail });
        foreach (var (token,family) in new[] { ("DisplayFont","Barlow Semi Condensed"),("DataFont","IBM Plex Mono") })
        {
            Require(Theme.Typeface(token,FontWeights.SemiBold).TryGetGlyphTypeface(out var glyph) &&
                    glyph.FamilyNames.Values.Contains(family) &&
                    glyph.FontUri.AbsoluteUri.Contains("/Assets/Fonts/",StringComparison.OrdinalIgnoreCase),
                    "Lone Trail did not load the packaged "+family+" font");
        }
        await Navigate("live");
        var initial = State.Clone();
        var fixture = System.Text.Json.Nodes.JsonNode.Parse(initial.GetRawText())!;
        var lobby = fixture.DeepClone();
        lobby["status"] = "waiting";
        lobby["status_text"] = "等待战斗数据";
        lobby["event_status"] = null;
        lobby["observer_status"] = "ready";
        ApplyFixture(lobby);
        Require(Status.Text == "已连接 · 等待进入战斗" && StatusLight.Fill == StatusGreen,
            "an attached observer did not show a green waiting status before the battle");
        lobby["observer_status"] = "failed";
        ApplyFixture(lobby);
        Require(Status.Text == "无法记录每次伤害" && StatusLight.Fill == StatusRed,
            "a failed lobby observer left the green status on");
        var analysis = fixture["live_analysis"] ?? new System.Text.Json.Nodes.JsonObject
        {
            ["segment"] = 0,
            ["team_total_damage"] = 711630,
            ["operators"] = System.Text.Json.Nodes.JsonNode.Parse("""
                [{"owner_id":"char_002_amiya","name":"阿米娅","recent_dps":1090},
                 {"owner_id":"char_017_huang","name":"煌","recent_dps":1010},
                 {"owner_id":"char_003_kalts","name":"凯尔希","recent_dps":950}]
                """),
        };
        if (analysis.Parent == null) fixture["live_analysis"] = analysis;
        const string layoutBattle = "synthetic-lone-trail-layout";
        fixture["battle_id"] = layoutBattle;
        analysis["battle_id"] = layoutBattle;
        analysis["team_average_dps"] = 59302.5;
        analysis["observed_peak_dps"] = 8450;
        var owners = new[]
        {
            ("char_002_amiya", "阿米娅", 39), ("char_017_huang", "煌", 22),
            ("char_003_kalts", "凯尔希", 16), ("char_010_chen", "陈", 10),
            ("char_009_12fce", "12F", 8), ("char_103_angel", "能天使", 5),
        };
        void SetIllustrativeRates(int total)
        {
            analysis["team_recent_dps"] = total;
            analysis["operators"] = JsonSerializer.SerializeToNode(owners.Select(owner => new
            {
                owner_id = owner.Item1, name = owner.Item2, recent_dps = total * (owner.Item3 / 100.0),
            }));
        }
        fixture["status"] = "live";
        fixture["status_text"] = "正在统计 · 离线验收";
        for (int second = 13; second <= 23; second++)
        {
            fixture["game_time"] = second;
            analysis["game_time"] = second;
            SetIllustrativeRates(6800 + (second % 5) * 380);
            if (second == 22) analysis["team_recent_dps"] = null;
            ApplyFixture(fixture);
        }
        Require(trendModel.Points.Count > 1 && trendModel.Points[^1].Team == 7940,
            "advancing worker values did not reach live trend");
        Require(CurrentDps.Text == "7,940" && AverageDps.Text == "59,303", "overview did not round DPS");
        Require(trendModel.Points.Any(point => point.Time == 22 && !point.Team.HasValue),
            "an unavailable sample was converted to a measured zero");
        var gapDrawing = new System.Windows.Media.DrawingGroup();
        using (var drawing = gapDrawing.Open())
            ChartLine.DrawGap(drawing, new System.Windows.Media.Pen(System.Windows.Media.Brushes.White, 1),
                new Point(4, 5), new Point(18, 8), 30);
        Require(gapDrawing.Children.OfType<System.Windows.Media.GeometryDrawing>().Any(item =>
            item.Geometry is System.Windows.Media.LineGeometry line &&
            line.StartPoint == new Point(4,30) && line.EndPoint == new Point(18,30)),
            "a sampling gap did not connect the trace to the baseline");
        VerifyEnemyPaging(fixture);
        fixture["status"] = "paused";
        analysis["game_time"] = 24;
        ApplyFixture(fixture);
        Require(trendModel.Points[^1].Time == 23, "pause advanced the chart");
        var preparing = fixture.DeepClone();
        preparing["status"] = "preparing";
        preparing["status_text"] = "战斗准备中 · 保留上一局统计";
        preparing["observer_status"] = "ready";
        ApplyFixture(preparing);
        Require(Status.Text.Contains("战斗准备中") && StatusLight.Fill == StatusGreen &&
                EnemyStatusText.Text.Contains("战斗准备中") && trendModel.Points[^1].Time == 23,
            "preparation lost the attached observer or advanced the previous battle chart");
        fixture["status"] = "disconnected";
        ApplyFixture(fixture);
        fixture["status"] = "live";
        analysis["game_time"] = 25;
        SetIllustrativeRates(0);
        ApplyFixture(fixture);
        Require(trendModel.Points[^1].StartsSegment && trendModel.Points[^1].Team == 0,
            "recovery lost the gap or the reliable zero");
        fixture["game_time"] = 59.5;
        analysis["team_total_damage"] = 1234567.5;
        ApplyFixture(fixture);
        Require(Clock.Text == "01:00" && TotalDamage.Text == "1,234,568",
            "overview time or damage did not round to a whole number");
        analysis["team_total_damage"] = 711630;

        await Navigate("enemies");
        EnemyList.SelectedIndex = 0;
        var selected = (EnemyItem)EnemyList.SelectedItem;
        var firstEnemy = fixture["enemy"]!["rows"]![0]!;
        firstEnemy["hp"] = 2700;
        firstEnemy["max_hp_lower_bound"] = 2700;
        firstEnemy["hp_ratio"] = null;
        fixture["enemy"]!["totals"]!["total_hp_complete"] = false;
        fixture["enemy"]!["series"]![2]!["total_hp_complete"] = false;
        ApplyFixture(fixture);
        Require(ReferenceEquals(selected, EnemyList.SelectedItem) && selected.HpText.Contains("≥") &&
            !selected.HpPercentKnown, "transform replaced selection or represented an unverified denominator as exact");
        Require(EnemyTotalHp.Text.Contains("≥") && !EnemyChart.Points[^1].TotalComplete,
            "enemy total lower bound lost in display or series");
        firstEnemy["max_hp"] = 2800;
        firstEnemy["hp_ratio"] = .964;
        firstEnemy["max_hp_lower_bound"] = null;
        fixture["enemy"]!["totals"]!["total_hp_complete"] = true;
        fixture["enemy"]!["series"]![2]!["total_hp_complete"] = true;
        ApplyFixture(fixture);
        Require(ReferenceEquals(selected, EnemyList.SelectedItem) && selected.HpPercentKnown &&
            !selected.HpText.Contains("≥"), "native MaxHP confirmation did not update the same enemy");
        Require(HasText(EnemyPage, "关卡预估血量"), "stage estimate is not independently labeled");
        var trap = new EnemyItem(JsonSerializer.SerializeToElement(new
        {
            eid="trap_086_larva", name="“汲营枯枝”", lifecycle="active", alive=true
        }), "trap-fixture", "");
        Require(trap.Name=="“汲营枯枝”" && trap.Portrait is System.Windows.Media.Imaging.CroppedBitmap
                { PixelWidth:48, PixelHeight:48 } &&
                GameAssetPortraits.Get(trap.Eid,true) is System.Windows.Media.Imaging.CroppedBitmap
                { PixelWidth:48, PixelHeight:48 } &&
                GameAssetPortraits.Get("trap_missing_fixture",false)==null,
            "enemy cards did not load exact trap portraits and preserve the unknown fallback");

        await Navigate("live");
        fixture["game_time"] = 26;
        analysis["game_time"] = 26;
        SetIllustrativeRates(7630);
        ApplyFixture(fixture);
        if (Panels.Values.FirstOrDefault() is StatisticPanel ranked)
        {
            ranked.Rows.SelectedIndex = 0;
            ranked.PinRequested?.Invoke(ranked.View.Get("entries").Items().First().Text("owner_id"));
        }
        var liveView=fixture["panels"]!.AsArray()[0]!;
        string pinnedOwner=liveView["entries"]!.AsArray()[0]!["owner_id"]!.GetValue<string>();
        liveView["details_by_owner"]![pinnedOwner]!["readings"]!["mitigation"]=VerificationReading("verify_layout","mitigation");
        var pinnedDetail=liveView["details_by_owner"]![pinnedOwner]!;
        var savedCoverage=pinnedDetail["skill_coverage"]?.DeepClone();
        pinnedDetail["skill_coverage"]=0.0036;
        ApplyFixture(fixture);
        var coverageField=FindAutomationElement(LiveInspector,"CompactOperatorMetric3")
            ?? throw new InvalidOperationException("missing skill coverage field");
        Require(HasText(coverageField,"<1%"),
            "short confirmed skill duration rendered as zero coverage");
        pinnedDetail["skill_coverage"]=0;
        ApplyFixture(fixture);
        Require(HasText(coverageField,"0%"),"confirmed zero skill coverage was lost");
        pinnedDetail["skill_coverage"]=savedCoverage;
        ApplyFixture(fixture);
        double savedWidth = Width, savedHeight = Height;
        foreach (var (width, height) in new[] { (1920, 1080), (1672, 941), (1380, 900), (1200, 820), (560, 540) })
        {
            Width = width; Height = height;
            await Settle();
            Require(Math.Abs(ActualWidth - width) < 2 && Math.Abs(ActualHeight - height) < 2,
                $"test window did not reach {width}x{height} DIP: {ActualWidth}x{ActualHeight}, {WindowState}, DPI {System.Windows.Media.VisualTreeHelper.GetDpi(this)}");
            Require(Grid.GetColumnSpan(EnemySummary) == (width >= 1320 ? 1 : 3) &&
                Grid.GetColumn(LiveDetail) == (width < 1100 ? 1 : 2) &&
                LiveNavLabel.IsVisible && SettingsNavLabel.IsVisible && LiveNavLabel.Text == (width < 1100 ? "实时" : "实时战况") &&
                ((StackPanel)LiveNav.Content).Orientation == (width < 1100 ? Orientation.Vertical : Orientation.Horizontal),
                "live dashboard breakpoint did not reflow the expected surfaces");
            if (width >= 1320)
            {
                Require(LivePage.ScrollableHeight < 1 &&
                    Math.Abs(LiveBody.TranslatePoint(new Point(0,LiveBody.ActualHeight),LivePage).Y - LivePage.ActualHeight) < 6,
                    "dashboard body did not fill the available window height");
                var panel = Panels.Values.First();
                Require(panel.ReferenceFooter.IsVisible && panel.ReferenceFooterTotal.Text==panel.View.Text("footer_total_display") &&
                    panel.ReferenceFooterRate.Text==panel.View.Text("footer_rate_display") &&
                    Grid.GetColumn(panel.ReferenceFooterTotal)==3 && Grid.GetColumn(panel.ReferenceFooterRate)==4,
                    "team total or DPS did not render in its ranking column");
            }
            Require(!HasVisibleScrollbar(this), $"visible scrollbar at {width}x{height} DIPs");
            VerifyLiveRankingToolbar(Panels.Values.First(),width>=1380);
            if (width >= 1200)
            {
                VerifyCompactPortraitLayout();
                VerifyCompactRatioLayout();
            }
            Require(ReferenceEquals(TargetSummary.Background,Theme.Resource("Card")) &&
                    TargetSummary.Child is ScrollViewer { VerticalAlignment: VerticalAlignment.Top } &&
                    !HasText(TargetSummary,"敌情 ›"),
                    "enemy cards are misaligned or show a separate background or duplicate navigation");
            Screenshot.Window(this, Path.Combine(output, $"lone-trail-live-{width}x{height}-dip.png"));
            if (width == 1380)
            {
                Screenshot.Window(this, Path.Combine(output, "lone-trail-live-render-125-percent.png"), 120);
                Screenshot.Window(this, Path.Combine(output, "lone-trail-live-render-150-percent.png"), 144);
            }
        }
        await Navigate("enemies");
        await Settle();
        Require(EnemyPageScroll.ScrollableHeight > 0 && EnemyChartHost.ActualHeight >= 300 &&
                !HasVisibleScrollbar(this),
            "minimum window does not scroll to the full enemy chart");
        Screenshot.Window(this, Path.Combine(output, "lone-trail-enemies-minimum.png"));
        await Navigate("live");
        Width = savedWidth; Height = savedHeight;
        await Settle();
        WindowState = WindowState.Maximized;
        await Settle();
        var workArea = System.Windows.Forms.Screen.FromHandle(Native.Handle(this)).WorkingArea;
        var topLeft = ContentRoot.PointToScreen(new Point());
        var bottomRight = ContentRoot.PointToScreen(new Point(ContentRoot.ActualWidth, ContentRoot.ActualHeight));
        var panelBottom = LiveBody.PointToScreen(new Point(0, LiveBody.ActualHeight));
        Require(topLeft.X >= workArea.Left-1 && topLeft.Y >= workArea.Top-1 &&
                bottomRight.X <= workArea.Right+1 && bottomRight.Y <= workArea.Bottom+1 &&
                panelBottom.Y <= workArea.Bottom+1,
                $"maximized frame runs outside monitor work area: {topLeft} to {bottomRight}, {workArea}");
        Require(SidebarNavigation.Children.IndexOf(EnemyNav) == SidebarNavigation.Children.IndexOf(LiveNav)+1 &&
                DockPanel.GetDock(SidebarFooter) == Dock.Bottom &&
                SkinLabel.IsVisible && SkinLabel.Text == "皮肤" &&
                !HasText(SidebarFooter, "解锁 HUD"), "sidebar navigation or skin control placement is wrong");
        Require(TitleBar.ActualHeight <= 38 &&
                TitleBar.ActualHeight-ChromeControls.ActualHeight is >= 2 and <= 10,
                "window controls do not have a compact title bar");
        Screenshot.Window(this, Path.Combine(output, "lone-trail-live-maximized.png"));
        if (ContentRoot.ActualWidth >= 1320 && ContentRoot.ActualHeight >= 640)
            Require(LivePage.ScrollableHeight < 1 &&
                Math.Abs(LiveBody.TranslatePoint(new Point(0,LiveBody.ActualHeight),LivePage).Y - LivePage.ActualHeight) < 6,
                "maximized dashboard left unused space below the panels");
        WindowState = WindowState.Normal;
        Width = 560; Height = 540;
        await Navigate("history");
        await Settle();
        Require(ContentRoot.Margin == new Thickness(), "restored window kept maximized insets");
        Require(HistoryList.ActualHeight >= 58, $"minimum history viewport too short ({HistoryList.ActualHeight:F1} DIPs)");
        Screenshot.Window(this, Path.Combine(output, "lone-trail-history-minimum.png"));
        await Navigate("live");
        fixture["layout"]!["theme"] = Theme.People;
        for (int second = 17; second <= 26; second++)
        {
            fixture["game_time"] = second;
            analysis["game_time"] = second;
            SetIllustrativeRates(second == 26 ? 7630 : 6400 + second % 6 * 410);
            ApplyFixture(fixture);
        }
        var ranking = Panels.Values.First();
        ranking.Rows.SelectedIndex = 0;
        ranking.PinRequested?.Invoke(ranking.View.Get("entries").Items().First().Text("owner_id"));
        foreach (string theme in new[] { Theme.People, Theme.Babel })
        {
            fixture["layout"]!["theme"] = theme;
            ApplyFixture(fixture);
            Require(trendModel.Points.Count > 1 && trendModel.Points[^1].Team == 7630,
                $"{theme} dashboard did not plot the same live sample series");
            foreach (var (width, height) in new[] { (1380, 900), (560, 540) })
            {
                Width = width; Height = height;
                await Settle();
                Require(Theme.Key == theme && (Skin.SelectedItem as ComboBoxItem)?.Tag as string == theme,
                    $"{theme} and the picker are out of sync");
                var mark = width >= 1100 ? BrandIcon : CompactBrandMark;
                Require(mark.IsVisible && mark.Source is not null && mark.Source == SideBrandMark.Source &&
                        SkinMotif.Source is not null && SkinMotif.IsVisible == (width >= 1100),
                        $"{theme} lost the shared A mark or skin picker artwork");
                if (theme == Theme.People)
                    Require(!SystemTitle.IsVisible &&
                        new[] {LiveNavAsset, EnemyNavAsset, HistoryNavAsset, SettingsNavAsset}
                            .Select(icon => icon.Source).OfType<System.Windows.Media.DrawingImage>().Distinct().Count() == 4,
                        "People retained the title text or did not use distinct navigation symbols");
                else
                {
                    Require(BabelMastheadSurface.IsVisible && BabelMastheadArtwork.Source is not null &&
                        BabelMastheadArtwork.ActualHeight > 0 &&
                        BabelMastheadTitle.Text == "汐斯塔狂想曲" && BabelMastheadTitle.IsVisible &&
                        BabelMastheadStageCode.Text == "OF-8" && BabelMastheadStageCode.IsVisible &&
                        !BabelMastheadArtwork.IsHitTestVisible &&
                        new[] { LiveNavAsset, EnemyNavAsset, HistoryNavAsset, SettingsNavAsset }
                            .Select(icon => icon.Source).OfType<System.Windows.Media.ImageSource>().Distinct().Count() == 4,
                        "Babel shell artwork or current stage did not load at the requested width");
                    if (width < 1100)
                        Require(Skin.ActualHeight <= 54, "Babel skin name wrapped in the compact picker");
                }
                Require(Math.Abs(ActualWidth - width) < 2 && Math.Abs(ActualHeight - height) < 2 &&
                    Grid.GetColumnSpan(EnemySummary) == (width >= 1320 ? 1 : 3) &&
                    Grid.GetColumn(LiveDetail) == (width < 1100 ? 1 : 2),
                    $"{theme} dashboard did not reflow at its compact breakpoint");
                Require(CurrentDps.Text == "7,630" && !HasVisibleScrollbar(this),
                    $"{theme} dashboard lost its live rate or showed a scrollbar");
                VerifyLiveRankingToolbar(ranking, width >= 1380);
                if (width >= 1320)
                {
                    Require(ranking.ReferenceFooter.IsVisible, $"{theme} did not use the full ranking layout");
                    VerifyCompactPortraitLayout();
                    VerifyCompactRatioLayout();
                }
                Screenshot.Window(this, Path.Combine(output, $"{theme}-live-{width}x{height}-dip.png"));
                if (theme == Theme.Babel && width < 1100)
                {
                    var nextStage=fixture.DeepClone();
                    nextStage["battle_id"]="verification-babel-next-stage";
                    nextStage["stage_code"]="VEC-SP01";
                    nextStage["stage_name"]="一段足够长的关卡名称用来检查窄窗口";
                    ApplyFixture(nextStage);
                    await Settle();
                    var titleRight=BabelMastheadTitle.TranslatePoint(
                        new Point(BabelMastheadTitle.ActualWidth,0),OverviewGrid).X;
                    var metricLeft=CurrentMetric.TranslatePoint(new Point(),OverviewGrid).X;
                    Require(BabelMastheadTitle.Text=="一段足够长的关卡名称用来检查窄窗口" && titleRight<=metricLeft &&
                            BabelMastheadStageCode.Text=="VEC-SP01" &&
                            Equals(BabelMastheadHeading.ToolTip,"一段足够长的关卡名称用来检查窄窗口 · VEC-SP01"),
                        "Babel stage banner did not switch stage or overlapped the DPS readout");
                    nextStage["stage_code"]=null;
                    nextStage["stage_name"]=null;
                    nextStage["stage_raw"]=null;
                    ApplyFixture(nextStage);
                    Require(BabelMastheadTitle.Text=="关卡未知" && BabelMastheadSubtitle.Visibility==Visibility.Collapsed,
                        "Babel did not distinguish an in-progress stage without metadata");
                    var waiting=fixture.DeepClone();
                    waiting["status"]="waiting";
                    waiting["battle_id"]=null;
                    waiting["event_status"]=null;
                    waiting["observer_status"]="ready";
                    ApplyFixture(waiting);
                    Require(BabelMastheadTitle.Text=="MuMu" && BabelMastheadStageCode.Text=="已连接 · 等待进入战斗" &&
                            BabelMastheadSubtitle.IsVisible,
                        "Babel waiting banner did not show an active observer");
                    waiting["observer_status"]="disabled";
                    ApplyFixture(waiting);
                    Require(BabelMastheadTitle.Text=="MuMu" && BabelMastheadStageCode.Text=="只看总量 · 等待进入战斗",
                        "Babel waiting banner did not show a stopped observer");
                    waiting=fixture.DeepClone();
                    waiting["status"]="ended";
                    waiting["battle_waiting"]=true;
                    waiting["event_status"]="finished";
                    waiting["observer_status"]="ready";
                    ApplyFixture(waiting);
                    Require(BabelMastheadTitle.Text=="MuMu" && BabelMastheadStageCode.Text=="战斗结束 · 等待下一局" &&
                            TotalDamage.Text=="711,630",
                        "Babel lobby after battle did not preserve the last statistics");
                    analysis["team_recent_dps"] = 123456789;
                    ApplyFixture(fixture);
                    await Settle();
                    var text = new System.Windows.Media.FormattedText(CurrentDps.Text,
                        System.Globalization.CultureInfo.CurrentUICulture, CurrentDps.FlowDirection,
                        new System.Windows.Media.Typeface(CurrentDps.FontFamily, CurrentDps.FontStyle,
                            CurrentDps.FontWeight, CurrentDps.FontStretch),
                        CurrentDps.FontSize, System.Windows.Media.Brushes.Black,
                        System.Windows.Media.VisualTreeHelper.GetDpi(CurrentDps).PixelsPerDip);
                    Require(CurrentDps.Text == "123,456,789" && text.Width <= CurrentDps.ActualWidth + 1,
                        "Babel's compact masthead clipped a nine-digit live DPS readout");
                    analysis["team_recent_dps"] = 7630;
                    ApplyFixture(fixture);
                }
            }
            checks.Add($"{theme} uses the live ranking layout and reflows at minimum width");
        }
        Width = savedWidth; Height = savedHeight;
        await Settle();
        ApplyState(initial);
        await Command("theme", new() { ["theme"] = Theme.People });
        checks.Add("compact portrait, three parallel ratio rings and field formula tooltips, themed enemy cards, five Lone Trail layouts and physical maximized bounds");
    }
    private static void VerifyLiveRankingToolbar(StatisticPanel panel,bool singleRow)
    {
        var toolbar=panel.Selectors;
        var tableHeader=panel.ReferenceTableHeader.IsVisible ? panel.ReferenceTableHeader : panel.TableHeader;
        var toolbarBottom=toolbar.TranslatePoint(new Point(0,toolbar.ActualHeight),panel).Y;
        Require(toolbarBottom<=tableHeader.TranslatePoint(new Point(),panel).Y &&
                new[] {panel.Category, panel.Ranking, panel.Rate}.All(selector=>
                    selector.IsVisible && selector.ActualWidth<=80 && selector.ActualHeight==28 &&
                    selector.ToolTip is string {Length:>0}) &&
                panel.CategoryLabel.IsVisible && panel.RankingLabel.IsVisible && panel.RateLabel.IsVisible,
                "live ranking filters do not fit above the table with their guidance");
        if(panel.View.Get("config").Text("category")=="damage")
            Require(panel.BossOnly.IsVisible && panel.BossOnly.ActualHeight==28 &&
                    panel.BossOnly.TranslatePoint(new Point(panel.BossOnly.ActualWidth,0),toolbar).X<=toolbar.ActualWidth,
                    "boss scope control did not fit in the ranking toolbar");
        var title=panel.TitleRegion;
        var actions=new FrameworkElement[] {panel.OpenHudButton, panel.PanelMenuButton};
        double actionBottom=panel.OpenHudButton.TranslatePoint(new Point(0,panel.OpenHudButton.ActualHeight),title).Y;
        Require(actions.All(button=>button.IsVisible && button.Focusable && button.ActualHeight==28 &&
                button.TranslatePoint(new Point(button.ActualWidth,0),title).X<=title.ActualWidth+1 &&
                Math.Abs(button.TranslatePoint(new Point(0,button.ActualHeight),title).Y-actionBottom)<2) &&
                panel.Heading.TranslatePoint(new Point(panel.Heading.ActualWidth,0),title).X <=
                    panel.OpenHudButton.TranslatePoint(new Point(),title).X+1 &&
                actionBottom<=toolbar.TranslatePoint(new Point(),title).Y,
                "HUD and menu must align beside the panel title above the filters");
        if(singleRow)
        {
            double baseline=panel.Category.TranslatePoint(new Point(0,panel.Category.ActualHeight),toolbar).Y;
            Require(new FrameworkElement[] {panel.Ranking,panel.Rate,panel.BossOnly,panel.DamageBasis}
                    .Where(control=>control.IsVisible).All(control=>
                        Math.Abs(control.TranslatePoint(new Point(0,control.ActualHeight),toolbar).Y-baseline)<2 &&
                        control.TranslatePoint(new Point(control.ActualWidth,0),toolbar).X<=toolbar.ActualWidth+1),
                    "live ranking filters do not share a baseline at desktop width");
        }
    }

    private void VerifyCompactPortraitLayout()
    {
        var avatar = FindAutomationElement(LiveInspector,"CompactOperatorPortrait")
            ?? throw new InvalidOperationException("compact detail portrait missing");
        var rows = Enumerable.Range(0,4).Select(index =>
            FindAutomationElement(LiveInspector,"CompactOperatorMetric"+index)
            ?? throw new InvalidOperationException("compact detail metric missing")).ToArray();
        var avatarPosition=avatar.TranslatePoint(new Point(),LiveInspector);
        var positions=rows.Select(row=>row.TranslatePoint(new Point(),LiveInspector)).ToArray();
        Require(avatar.ActualWidth==46 && avatar.ActualHeight==46 && HasText(LiveInspector,"1,167") &&
            positions.Take(3).All(point=>point.X>=avatarPosition.X+avatar.ActualWidth) &&
            avatarPosition.Y>=positions[0].Y-1 &&
            avatarPosition.Y+avatar.ActualHeight<=positions[2].Y+rows[2].ActualHeight+1 &&
            positions[3].X<positions[0].X,
            $"portrait or metrics misaligned at {ActualWidth} DIPs: avatar {avatarPosition} {avatar.ActualWidth}x{avatar.ActualHeight}, " +
            $"rows {string.Join(" / ",positions)}, DPS available {HasText(LiveInspector,"1,167")}");
    }
    private FrameworkElement FindOperatorRatio(string suffix) =>
        FindAutomationElement(LiveInspector,"CompactOperatorRatio"+suffix)
        ?? throw new InvalidOperationException("missing operator ratio "+suffix);

    private void VerifyCompactRatioLayout()
    {
        var ratios=new[] { FindOperatorRatio("Overkill"), FindOperatorRatio("Mitigation"), FindOperatorRatio("SkillShare") };
        var values=new[] { "8%", "18%", "42%" };
        var formulas=new[] { "过量伤害 ÷ 原生累计总伤", "1 − 护甲/魔抗、物法减伤、脆弱增伤和造成伤害增加类藏品综合作用后的伤害 ÷ 原始伤害",
            "技能期伤害 ÷ 已拆分的总伤害" };
        var positions=ratios.Select(field=>field.TranslatePoint(new Point(),LiveInspector)).ToArray();
        var stats=FindAutomationElement(LiveInspector,"CompactOperatorStats")
            ?? throw new InvalidOperationException("main data card missing");
        var presence=FindAutomationElement(stats,"CompactOperatorMetric4")
            ?? throw new InvalidOperationException("presence row missing");
        double presenceBottom=presence.TranslatePoint(new Point(0,presence.ActualHeight),LiveInspector).Y;
        Require(FindAutomationElement(stats,"CompactOperatorRatios") is not null && positions[0].Y>=presenceBottom,
                "ratio rings are not inside the main data card below on-field time");
        Require(positions.All(position=>Math.Abs(position.Y-positions[0].Y)<1) &&
                positions[0].X<positions[1].X && positions[1].X<positions[2].X &&
                ratios.All(field=>field.ActualWidth>=62 && field.ActualHeight>=58),
                "the three ratio rings did not fit side by side");
        for(int index=0;index<ratios.Length;index++)
        {
            Require(HasText(ratios[index],values[index]) &&
                    ratios[index].ToolTip is ToolTip {Content:TextBlock description} &&
                    description.Text.Contains(formulas[index],StringComparison.Ordinal) &&
                    ToolTipService.GetShowsToolTipOnKeyboardFocus(ratios[index])==true,
                    "ratio did not display its value or expose its formula");
        }
        for(int index=0;index<5;index++)
        {
            var field=FindAutomationElement(LiveInspector,"CompactOperatorMetric"+index);
            Require(field?.ToolTip is ToolTip {Content:TextBlock description} &&
                    description.Text.Contains('\n'),"operator field does not explain its calculation");
        }
        Require(!HasText(LiveInspector,"阿米娅") && !HasText(LiveInspector,"非技能伤害占比") &&
                FindAutomationElement(LiveInspector,"CompactOperatorDetails")==null,
                "compact inspector still displays the removed title, row or details button");
    }

    private static FrameworkElement? FindAutomationElement(DependencyObject root,string id) =>
        FindVisual<FrameworkElement>(root,element=>System.Windows.Automation.AutomationProperties.GetAutomationId(element)==id);

    private static T? FindVisual<T>(DependencyObject root,Func<T,bool> match) where T : DependencyObject
    {
        if(root is T visual && match(visual)) return visual;
        for(int index=0;index<System.Windows.Media.VisualTreeHelper.GetChildrenCount(root);index++)
            if(FindVisual(System.Windows.Media.VisualTreeHelper.GetChild(root,index),match) is { } found) return found;
        return null;
    }

    private static async Task Settle()=>await System.Windows.Application.Current.Dispatcher.InvokeAsync(()=>{},DispatcherPriority.ApplicationIdle).Task;
    private static bool HasVisibleScrollbar(DependencyObject root)
    {
        if (root is System.Windows.Controls.Primitives.ScrollBar { IsVisible: true } bar &&
            bar.ActualWidth > 0 && bar.ActualHeight > 0) return true;
        for (int index = 0; index < System.Windows.Media.VisualTreeHelper.GetChildrenCount(root); index++)
            if (HasVisibleScrollbar(System.Windows.Media.VisualTreeHelper.GetChild(root, index))) return true;
        return false;
    }
    private static bool HasText(DependencyObject root,string text)
    {
        if(root is TextBlock block && block.Text.Contains(text,StringComparison.Ordinal)) return true;
        for(int i=0;i<System.Windows.Media.VisualTreeHelper.GetChildrenCount(root);i++)
            if(HasText(System.Windows.Media.VisualTreeHelper.GetChild(root,i),text)) return true;
        return false;
    }
    private async Task VerifyLoneTrailShell(StatisticPanel panel, string output, List<string> checks)
    {
        bool modern = Theme.IsModern;
        Require(CurrentMetric.BorderThickness == (modern ? new Thickness(1) : new Thickness(2)) &&
                CurrentDps.FontSize == (modern ? 32 : 39) &&
                AverageDps.FontSize == (modern ? 20 : 27) &&
                LiveNav.BorderThickness == (modern ? new Thickness(3, 0, 0, 0) : new Thickness(2)) &&
                StatusBadge.IsVisible, $"{Theme.Key} KPI, active rail or title-bar status did not render");
        Require(panel.Filters.IsVisible && panel.Actions.IsVisible && panel.OpenHudButton.IsVisible &&
                panel.Category.ActualHeight == 28 && panel.OpenHudButton.ActualHeight == 28 &&
                panel.PanelMenuButton.ContextMenu.Items.Contains(panel.DeleteButton),
                "ranking toolbar did not separate filters, HUD and secondary actions");
        if (panel.View.Get("config").Text("category") == "damage")
            Require(panel.DamageBasis.IsVisible && panel.DamageBasis.ActualHeight == 28 &&
                    panel.EffectiveOnly.IsChecked != panel.OverflowDamage.IsChecked,
                    "ranking damage basis did not show a single selected segment");
        var root = (FrameworkElement)Content;
        File.WriteAllBytes(Path.Combine(output,Theme.Key+"-actions.png"),Screenshot.CaptureRegion(root,panel.TitleRegion));
        File.WriteAllBytes(Path.Combine(output,Theme.Key+"-toolbar.png"),Screenshot.CaptureRegion(root,panel.Selectors));

        try
        {
            var ready=ConnectionGuidance.Describe(JsonSerializer.SerializeToElement(new {
                status="waiting",observer_status="ready",
                effective_connection_config=new {platform="native_pc",native_pc_event_backend="native"}
            }),"waiting");
            UpdateWaitingTrend(ready,hasBattle:false);
            // Keep the synthetic presentation and its capture in one dispatcher turn.
            root.UpdateLayout();
            Require(WaitingTrend.IsVisible && !CompactTrend.IsVisible && !MetricCards.IsVisible &&
                    WaitingTrendTitle.Text=="已连接 · 等待进入战斗" && WaitingTrendStatus.Text.Contains("自动统计") && WaitingTrendSettings.IsVisible && WaitingTrendSettings.IsEnabled,
                    $"waiting overview did not show its recovery entry: waiting={WaitingTrend.IsVisible}, " +
                    $"trend={CompactTrend.IsVisible}, metrics={MetricCards.IsVisible}, " +
                    $"status={WaitingTrendStatus.Text}, settings={WaitingTrendSettings.IsVisible}/{WaitingTrendSettings.IsEnabled}");
            File.WriteAllBytes(Path.Combine(output,Theme.Key+"-empty.png"),Screenshot.CaptureRegion(root,LiveOverviewFrame));
            UpdateWaitingTrend(ready,hasBattle:true);
            Require(!WaitingTrend.IsVisible && CompactTrend.IsVisible && MetricCards.IsVisible,
                    "waiting after a battle hid the retained overview");
        }
        finally
        {
            UpdateLiveStatus(State.Text("status"),State.Text("status_text"));
            await Settle();
        }
        checks.Add(Theme.Key+" visual hierarchy, grouped ranking controls and waiting overview");
    }

    private async Task RunRateNoticeChecks(string id)
    {
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",ranking="total",rate_basis="engagement"}});
        var panel=Panels[id];var view=panel.View;
        Require(view.Text("rate_reason").Length>0,"engagement without events has no reason");
        Require(view.Text("rate_action").Length>0,"engagement without events has no recovery action");
        Require(view.Text("rate_action_label").Length>0,"engagement recovery action has no label");
        Require(panel.RateNotice.Visibility==Visibility.Visible,"engagement notice is hidden");
        Require(panel.Rate.IsEnabled,"engagement notice disabled switching back to five seconds");
        foreach(var entry in view.Get("entries").Items())
        {
            if(entry.Text("rate_state")=="value") continue;
            Require(entry.Text("rate").Length==0,"unavailable engagement exposed a numeric rate");
            Require(!entry.Text("rate_text").StartsWith("0"),"unavailable engagement rendered as zero");
        }
    }
    private async Task VerifyHudLayoutEditor(string sourceId,string output)
    {
        var existing=Panels.Keys.ToHashSet();
        await Command("panel_duplicate",new(){["panel_id"]=sourceId});
        string id=Panels.Keys.Single(key=>!existing.Contains(key));
        OpenHud(id);
        HudWindow hud=Huds[id];
        try
        {
            Require(HudFooterControls.IsVisible && HudFooterTarget.IsVisible &&
                    Equals(HudFooterTarget.SelectedValue,id) &&
                    RankingFooter.Children.Contains(RankingFooterMenuButton) &&
                    RankingFooterMenuButton.ContextMenu.Items.Contains(AddPanelButton) &&
                    RankingFooterMenuButton.ContextMenu.Items.Contains(LiveReconnectButton) &&
                    RankingFooter.Children.Contains(HudFooterControls),
                    "HUD controls are not beside the ranking footer actions");
            double sourceOpacity=Huds[sourceId].Opacity;
            HudFooterOpacity.Value=100;
            Require(hud.Opacity==0 && Huds[sourceId].Opacity==sourceOpacity,
                    "100% transparency did not make only the selected HUD invisible");
            await SavePlacement();
            Require(State.Get("layout").Get("huds").Items().Single(item=>item.Text("panel_id")==id)
                    .Number("opacity")==0,"fully transparent HUD placement did not save");
            HudFooterLock.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
            Require(hud.Locked && Equals(HudFooterLock.Content,"解锁 HUD"),
                    "HUD footer cannot lock a fully transparent HUD");
            HudFooterTarget.SelectedValue=sourceId;
            Require(HudFooterOpacity.Value==Math.Round((1-sourceOpacity)*100),
                    "HUD footer did not restore the selected HUD's own transparency");
            HudFooterTarget.SelectedValue=id;
            HudFooterLock.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
            HudFooterOpacity.Value=10;
            Require(!hud.Locked && hud.Opacity==.9,
                    "HUD footer cannot recover a fully transparent locked HUD");
            await VerifyHudLayoutEditorPanel(id,hud,output);
        }
        finally
        {
            CloseHud(id);
            await Command("panel_delete",new(){["panel_id"]=id});
            await Navigate("live");
        }
    }

    private async Task VerifyHudLayoutEditorPanel(string id,HudWindow hud,string output)
    {
        await Navigate("settings");
        Require(EditHudLayoutButton.IsEnabled && HudLayoutTarget.Items.Count==Panels.Count,
                "settings cannot select a source HUD panel");
        var empty=JsonSerializer.SerializeToElement(new { config=Panels[id].View.Get("config"), entries=Array.Empty<object>() });
        var sampleEditor=new HudLayoutEditor("示例验收",empty,HudLayout.Default,_=>Task.FromResult(false)){Owner=this};
        sampleEditor.Show();
        try
        {
            await Settle();
            Require(sampleEditor.PreviewLabel.Text=="示例预览" &&
                    FindVisual<StatisticPanel>(sampleEditor,_=>true)?.Rows.Items.Count==5,
                    "HUD editor did not supply a labeled preview outside battle");
        }
        finally { sampleEditor.Close(); }
        var completion=new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        var editor=new HudLayoutEditor("HUD 布局验收",Panels[id].View,HudLayout.Default,async style=>
        {
            bool saved=await SaveHudLayout(id,style);
            completion.TrySetResult(saved);
            return saved;
        }){Owner=this};
        editor.Show();
        try
        {
            await Settle();
            TextBox Field(string key) => (TextBox)(FindAutomationElement(editor,"HudLayout"+key)
                ?? throw new InvalidOperationException("HUD layout field missing: "+key));
            var width=Field("Width");
            width.Text="2200";
            Require(!editor.SaveButton.IsEnabled && editor.StatusText.Text.Contains("HUD 宽度"),
                    "HUD layout editor accepted a width outside its range");
            width.Text="640";
            Field("Scale").Text="49";
            Require(!editor.SaveButton.IsEnabled && editor.StatusText.Text.Contains("整体缩放"),
                    "HUD layout editor accepted a scale outside its range");
            Field("Scale").Text="125";
            Field("NameFont").Text="23";
            Field("NameWidth").Text="160";
            Field("RowGap").Text="5";
            Field("ColumnGap").Text="7";
            Field("BarWidth").Text="0";
            await Settle();
            var preview=FindVisual<StatisticPanel>(editor,_=>true)
                ?? throw new InvalidOperationException("HUD layout preview missing");
            var previewName=FindVisual<TextBlock>(preview,element=>element.Name=="HudOperatorName");
            var previewRow=FindVisual<Grid>(preview,element=>element.Name=="HudOperatorRow");
            Require(editor.SaveButton.IsEnabled && editor.PreviewSurface.Width==640 && previewName?.FontSize==23 &&
                    editor.PreviewSurface.LayoutTransform is ScaleTransform {ScaleX:1.25,ScaleY:1.25} &&
                    previewRow?.ColumnDefinitions[3].ActualWidth==0 && hud.LayoutProfile==HudLayout.Default,
                    "HUD draft did not update only the preview or hide a zero-width column");
            Require(!HasVisibleScrollbar(editor),"HUD layout editor displayed a scrollbar");
            Screenshot.Window(editor,Path.Combine(output,"hud-layout-editor.png"));
            editor.SaveButton.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
            Require(await completion.Task.WaitAsync(TimeSpan.FromSeconds(10)),"HUD layout save did not succeed");
            await Settle();
            var saved=ReadHudLayout(id);
            Require(saved is { Width:640, NameFont:23, NameWidth:160, RowGap:5, ColumnGap:7, BarWidth:0, Scale:1.25 } &&
                    hud.LayoutProfile==saved && Math.Abs(hud.ActualWidth-800)<2,
                    "HUD layout did not persist or apply to the open HUD");
            await VerifyHudScaleDrag(id,hud);
            saved=ReadHudLayout(id);
            CloseHud(id);
            OpenHud(id);
            hud=Huds[id];
            await Settle();
            Require(saved!=null && hud.LayoutProfile==saved && Math.Abs(hud.ActualWidth-640*saved.Scale)<2,
                    "reopened HUD lost its saved style");
            Require(await SaveHudLayout(id,null),"HUD layout reset did not succeed");
            await Settle();
            Require(ReadHudLayout(id)==null && hud.LayoutProfile==HudLayout.Default &&
                    Math.Abs(hud.ActualWidth-HudLayout.Default.Width)<2,
                    "HUD layout reset did not restore default rendering");
        }
        finally
        {
            if(editor.IsVisible) editor.Close();
        }
    }

    private async Task VerifyHudRows(HudWindow hud,string output)
    {
        var style=hud.LayoutProfile;
        Require(style is {
            TitleFont:20, NameFont:15, NumberFont:15, Width:484,
            RowHeight:46, TitleHeight:44, PortraitSize:38,
            RankWidth:28, PortraitWidth:52, NameWidth:92, BarWidth:158,
            TotalWidth:78, RateWidth:76, ShareWidth:68, RowGap:1, ColumnGap:2, Padding:4
        }, "fresh HUD did not use the shipped layout profile");
        var original=hud.Panel.View.Clone();
        var fixture=System.Text.Json.Nodes.JsonNode.Parse(original.GetRawText())!;
        var entries=fixture["entries"]!.AsArray().ToArray();
        var heights=new Dictionary<int,double>();
        bool pollingEnabled=poll.IsEnabled;
        poll.Stop();
        try
        {
            foreach(int count in new[] { 1,4,5,6 })
            {
                fixture["entries"]=new System.Text.Json.Nodes.JsonArray(entries.Take(count)
                    .Select(entry=>entry!.DeepClone()).ToArray());
                hud.Update(JsonSerializer.SerializeToElement(fixture),"");
                await Settle();
                heights[count]=hud.ActualHeight;
                var bounds=Native.Bounds(hud);
                var work=System.Windows.Forms.Screen.FromHandle(Native.Handle(hud)).WorkingArea;
                Require(bounds[0]>=work.Left && bounds[1]>=work.Top &&
                        bounds[0]+bounds[2]<=work.Right+1 && bounds[1]+bounds[3]<=work.Bottom+1,
                        "auto-sized HUD went outside its monitor work area");
                if(count is 1 or 5) Screenshot.Window(hud,Path.Combine(output,$"{Theme.Key}-hud-{count}-rows.png"));
            }
            double rowPitch=style.RowPitch*hud.DisplayScale;
            Require(Math.Abs(heights[4]-heights[1]-3*rowPitch)<2 &&
                    Math.Abs(heights[5]-heights[4]-rowPitch)<2 &&
                    Math.Abs(heights[6]-heights[5])<2,
                    $"HUD height did not fit one through five rows: {string.Join(", ",heights.Values)}");
            var rows=hud.Panel.Rows;
            var row=FindVisual<Grid>(rows,element=>element.Name=="HudOperatorRow");
            var name=FindVisual<TextBlock>(rows,element=>element.Name=="HudOperatorName");
            var amount=FindVisual<TextBlock>(rows,element=>element.Name=="HudOperatorTotal");
            Require(row is not null && row.ColumnDefinitions[2].Width.Value==style.NameWidth &&
                    row.ColumnDefinitions[3].Width.Value==style.BarWidth &&
                    name?.FontSize==style.NameFont && amount?.FontSize==style.NumberFont &&
                    hud.Panel.Heading.FontSize==style.TitleFont &&
                    Math.Abs(hud.Panel.TitleRegion.ActualHeight-style.TitleHeight)<2 &&
                    Math.Abs(hud.ActualWidth-hud.BaseWidth*hud.DisplayScale)<2,
                    "HUD compact dimensions or readable type did not fit");
            var scroll=FindVisual<ScrollViewer>(rows,_=>true);
            Require(scroll is { ScrollableHeight: > 0 } && !HasVisibleScrollbar(hud),
                    "HUD cannot show extra rows without a scrollbar");
            rows.ScrollIntoView(rows.Items[^1]);
            await Settle();
            Require(scroll!.VerticalOffset>0,"sixth HUD row cannot be brought into view");
            scroll.ScrollToTop();
        }
        finally
        {
            hud.Update(original,"");
            await Settle();
            if(pollingEnabled) poll.Start();
        }
    }

    private void VerifyShareScope(string id,HudWindow hud)
    {
        const string knownLabel="伤害占比";
        const string teamLabel="全队同口径占比";
        const string unknownLabel="占比未知";
        const string reason="部分干员累计快照不完整";
        const string note="已排除非队伍来源：场景装置";
        var original=State.Clone();
        var modified=System.Text.Json.Nodes.JsonNode.Parse(original.GetRawText())!.AsObject();
        var live=modified["panels"]!.AsArray().First(panel=>
            panel!["config"]!["panel_id"]!.GetValue<string>()==id)!.AsObject();
        var history=modified["history_selected"]!["view"]!.AsObject();

        void Apply(string? scope,bool teamKnown,string shareText)
        {
            foreach(var view in new[]{live,history})
            {
                if(scope==null)view.Remove("share_scope");else view["share_scope"]=scope;
                view["share_known"]=teamKnown;
                view["share_reason"]=teamKnown ? "" : reason;
                view["share_note"]=note;
                foreach(var entry in view["entries"]!.AsArray())entry!["share_display"]=shareText;
            }
            ApplyState(JsonSerializer.SerializeToElement(modified));
        }

        static string CoverageExplanation(StatisticPanel panel) =>
            panel.Coverage.ToolTip is string tooltip ? tooltip : panel.Coverage.Text;

        try
        {
            Apply("known",false,"42.5%");
            var livePanel=Panels[id];
            LiveInspector.Pin(livePanel.View.Get("entries").Items().First().Text("owner_id"),livePanel.View);
            HistoryInspector.Pin(HistoryPanel.View.Get("entries").Items().First().Text("owner_id"),HistoryPanel.View);
            foreach(var panel in new[]{livePanel,HistoryPanel})
            {
                var explanation=CoverageExplanation(panel);
                Require(panel.Coverage.Visibility==Visibility.Visible && panel.Coverage.Text.Contains(knownLabel) &&
                        explanation.Contains(reason) && explanation.Contains(note),
                        "ranking lost visible known share scope or coverage details");
            }
            Require(hud.Panel.PanelKind.Visibility==Visibility.Visible && hud.Panel.PanelKind.Text==knownLabel &&
                    Equals(hud.Panel.PanelKind.ToolTip,knownLabel+" · "+reason+" · "+note),
                    "HUD did not identify the partial share denominator");
            var row=(RowItem)livePanel.Rows.Items[0];
            Require(row.Share=="42.5%" && row.Tooltip.Contains(knownLabel) && row.Tooltip.Contains(reason),
                    "row share text or tooltip changed its coverage");
            Require(HasText(LiveInspector,knownLabel) && HasText(HistoryInspector,knownLabel),
                    "operator details lost the share denominator");
            var screenshot=Screenshot.StatisticsDocument(State.Get("history_selected"),Theme.Key);
            Require(HasText(screenshot,knownLabel) && HasText(screenshot,reason) && HasText(screenshot,note),
                    "ranking screenshot lost the partial share explanation");

            Apply(null,true,"50%");
            Require(CoverageExplanation(livePanel).Contains(teamLabel) &&
                    Equals(hud.Panel.Heading.ToolTip,teamLabel+" · "+note) &&
                    HasText(HistoryInspector,teamLabel),"legacy complete share scope or history refresh was lost");
            Require(row.Share=="50%" && row.Tooltip.Contains(teamLabel),"reused row retained an old share tooltip");
            Apply(null,false,"—");
            Require(HistoryPanel.Coverage.Text.Contains(unknownLabel) &&
                    CoverageExplanation(HistoryPanel).Contains(reason) &&
                    Equals(hud.Panel.Heading.ToolTip,unknownLabel+" · "+reason+" · "+note) &&
                    row.Share=="—", "legacy unknown shares acquired a denominator");
        }
        finally { ApplyState(original); }
    }

    private async Task VerifyBossScope(string id,HudWindow hud)
    {
        var panel=Panels[id];
        var normalConfig=panel.Configuration();
        var historyConfig=HistoryPanel.Configuration();
        string owner=LiveInspector.Owner ?? panel.View.Get("entries").Items().First().Text("owner_id");
        activePanel=id;
        LiveInspector.Pin(owner,panel.View);
        string wholeBattleDamage=TotalDamage.Text;
        try
        {
            panel.BossOnly.IsChecked=true;
            panel.BossOnly.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
            for(int wait=0;wait<40 && commands>0;wait++) await Task.Delay(50);
            Require(panel.View.Get("config").Bool("boss_only") && !panel.View.Bool("boss_damage_available") &&
                    panel.BossOnly.IsChecked==true && panel.RateNotice.Visibility==Visibility.Visible &&
                    panel.RateNotice.Text==panel.View.Text("boss_damage_reason") && panel.Rows.Items.Count==0,
                    "boss toggle did not reach the worker or displayed full-battle damage as boss damage");
            Require(StatisticPanel.IsBossScope(hud.Panel.View.Get("config")) &&
                    hud.Panel.Heading.Text.StartsWith("仅首领·") && hud.Panel.Rows.Items.Count==0 &&
                    OperatorTrend.Visibility==Visibility.Collapsed && TotalDamage.Text==wholeBattleDamage &&
                    HasText(LiveInspector,"首领总伤"),"boss scope diverged across the HUD, inspector or dashboard");

            var unavailable=State.Clone();
            var scoped=System.Text.Json.Nodes.JsonNode.Parse(unavailable.GetRawText())!.AsObject();
            scoped["status"]="live";
            var scopedPanel=scoped["panels"]!.AsArray().First(value=>
                value!["config"]!["panel_id"]!.GetValue<string>()==id)!;
            scopedPanel["boss_damage_available"]=true;
            scopedPanel["boss_damage_reason"]="";
            scoped["boss_live_analysis"]=ScopedTrend(345);
            scoped["boss_effective_live_analysis"]=ScopedTrend(123);
            try
            {
                ApplyState(JsonSerializer.SerializeToElement(scoped));
                Require(OperatorTrend.Visibility==Visibility.Visible &&
                        HasText(OperatorTrend,"首领伤害 · 近 5 秒 DPS 趋势") && HasText(OperatorTrend,"345 DPS"),
                        "boss raw trend did not consume its own series");
                scopedPanel["config"]!["effective_only"]=true;
                ApplyState(JsonSerializer.SerializeToElement(scoped));
                Require(HasText(OperatorTrend,"首领有效伤害 · 近 5 秒 DPS 趋势") && HasText(OperatorTrend,"123 DPS") &&
                        hud.Panel.Heading.Text.StartsWith("仅首领·有效伤害"),
                        "effective boss scope reused the raw or global trend");
                scoped["boss_effective_live_analysis"]=ScopedTrend(87,observed:true);
                ApplyState(JsonSerializer.SerializeToElement(scoped));
                Require(HasText(OperatorTrend,"已观察 87 DPS") &&
                        bossEffectiveTrendModel.Points[^1].Operators[owner]==87 &&
                        bossEffectiveTrendModel.Points[^1].Team==null,
                        "observed boss operator rate was mislabeled as a complete or team rate");
            }
            finally { ApplyState(unavailable); }

            var healing=new Dictionary<string,object?>(panel.Configuration()){["category"]="healing"};
            await Command("panel_update",new(){["config"]=healing});
            Require(panel.BossOnly.Visibility==Visibility.Collapsed && panel.View.Get("config").Bool("boss_only") &&
                    !hud.Panel.Heading.Text.StartsWith("仅首领·"),"healing was filtered or lost the saved boss preference");

            var historyBoss=new Dictionary<string,object?>(historyConfig){["category"]="damage",["boss_only"]=true};
            await Command("history_config",new(){["config"]=historyBoss});
            Require(HistoryPanel.BossOnly.IsChecked==true && HistoryPanel.BossOnly.Visibility==Visibility.Visible &&
                    HistoryPanel.RateNotice.Visibility==Visibility.Visible && HistoryPanel.Rows.Items.Count==0,
                    "an older history record showed all-target rows under boss scope");
        }
        finally
        {
            await Command("history_config",new(){["config"]=historyConfig});
            await Command("panel_update",new(){["config"]=normalConfig});
        }
        Require(!panel.View.Get("config").Bool("boss_only") && panel.Rows.Items.Count>0 &&
                OperatorTrend.Visibility==Visibility.Visible,"clearing boss scope did not restore the normal views");

        System.Text.Json.Nodes.JsonNode ScopedTrend(int dps,bool observed=false) => JsonSerializer.SerializeToNode(new
        {
            battle_id=State.Text("battle_id"), game_time=State.Number("game_time"), segment=1,
            team_recent_dps=observed ? (int?)null : dps, operators=new[]{new{owner_id=owner,name="合成验收",
                recent_dps=observed ? (int?)null : dps,observed_recent_dps=observed ? dps : (int?)null}},
        })!;
    }
    private static void Click(int x,int y)
    {
        Require(SetCursorPos(x,y),"SetCursorPos failed");
        var input=new[]{new Input{Mouse=new MouseInput{Flags=2}},new Input{Mouse=new MouseInput{Flags=4}}};
        Require(SendInput(2,input,Marshal.SizeOf<Input>())==2,"SendInput failed");
    }

    private async Task VerifyHudScaleDrag(string id,HudWindow hud)
    {
        var initial=hud.LayoutProfile;
        var bounds=Native.Bounds(hud);
        var grip=(Thumb)(FindAutomationElement(hud,"HudScaleGrip")
            ?? throw new InvalidOperationException("HUD scale grip missing"));
        hud.Activate();
        await Settle();
        var start=grip.PointToScreen(new Point(grip.ActualWidth/2,grip.ActualHeight/2));
        var work=System.Windows.Forms.Screen.FromHandle(Native.Handle(hud)).WorkingArea;
        double fraction=start.X+bounds[2]*.2<work.Right && start.Y+bounds[3]*.2<work.Bottom ? .2 : -.2;
        var destination=start+new Vector(bounds[2]*fraction,bounds[3]*fraction);
        GetCursorPos(out var originalPointer);
        bool pressed=false;
        void Press(uint flag)
        {
            var input=new[]{new Input{Mouse=new MouseInput{Flags=flag}}};
            Require(SendInput(1,input,Marshal.SizeOf<Input>())==1,"HUD grip pointer button failed");
        }
        try
        {
            Require(SetCursorPos((int)start.X,(int)start.Y),"HUD grip cursor move failed");
            Require(GetAncestor(WindowFromPoint(new PointNative{X=(int)start.X,Y=(int)start.Y}),2)==
                    Native.Handle(hud),"unlocked HUD grip is not hit-testable");
            Press(2);pressed=true;
            await WaitForClick(()=>grip.IsDragging);
            Require(grip.IsDragging,"HUD corner did not capture the pointer");
            Require(SetCursorPos((int)destination.X,(int)destination.Y),"HUD grip drag failed");
            await WaitForClick(()=>Math.Abs(hud.LayoutProfile.Scale-initial.Scale)>.1);
            Require(grip.IsDragging && Math.Abs(hud.LayoutProfile.Scale-initial.Scale*(1+fraction))<.01 &&
                    ReadHudLayout(id)==initial,"HUD drag did not preview the overall scale");
            await Settle();
            double ratio=hud.LayoutProfile.Scale/initial.Scale;
            var scaled=Native.Bounds(hud);
            Require(Math.Abs(scaled[2]-bounds[2]*ratio)<3 && Math.Abs(scaled[3]-bounds[3]*ratio)<3 &&
                    Math.Abs(hud.DisplayScale-hud.LayoutProfile.Scale)<.001,
                "HUD drag resized the window without scaling its contents proportionally");
            Press(4);pressed=false;
            await WaitForClick(()=>ReadHudLayout(id)?.Scale==hud.LayoutProfile.Scale);
            Require(ReadHudLayout(id)==hud.LayoutProfile && hud.LayoutProfile.Width==initial.Width,
                "HUD grip did not persist the editor's overall scale or changed the base width");
        }
        finally
        {
            if(pressed) Press(4);
            SetCursorPos(originalPointer.X,originalPointer.Y);
        }
    }
    private static async Task WaitForClick(Func<bool> delivered)
    {
        long deadline=Environment.TickCount64+1000;
        while(!delivered() && Environment.TickCount64<deadline) await Task.Delay(25);
    }

    private sealed class ReleaseFixture(Func<Task<HttpResponseMessage>> reply) : HttpMessageHandler
    {
        public int Requests { get; private set; }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Require(request.RequestUri?.Host == "api.github.com" &&
                    request.RequestUri.AbsolutePath == "/repos/ChildeRolando/ArkDPS/releases" &&
                    request.Headers.UserAgent.Count == 1, "incorrect public Release request");
            Requests++;
            return reply();
        }
    }

    private async Task VerifyReleaseUpdates(string output)
    {
        if (App.InstalledVersion is { } installed)
            Require(ReleaseSettings.Visibility == Visibility.Visible && !CheckUpdateButton.IsEnabled &&
                InstalledVersion.Text.StartsWith($"当前版本 v{installed}", System.StringComparison.Ordinal),
                "offline portable version settings");
        else
            Require(ReleaseSettings.Visibility == Visibility.Collapsed, "source build exposed release controls");

        const string releases = """
            [
              {"id":65,"tag_name":"v1.0.0-rc.10","draft":false,"prerelease":true,"assets":[{"name":"ArkDPS-1.0.0-rc.10-win-x64.zip","state":"uploaded"}]},
              {"id":212,"tag_name":"v1.0.0","draft":false,"prerelease":false,"assets":[{"name":"ArkDPS-1.0.0-win-x64.zip","state":"uploaded","id":123,"size":250,"digest":"sha256:ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789"}]},
              {"id":451,"tag_name":"v1.0.0-rc.9","draft":false,"prerelease":true,"assets":[{"name":"ArkDPS-1.0.0-rc.9-win-x64.zip","state":"uploaded"}]},
              {"id":596,"tag_name":"v2.0.0-rc.1","draft":false,"prerelease":true,"assets":[{"name":"ArkDPS-2.0.0-rc.1-win-x64.zip","state":"uploaded"}]},
              {"id":741,"tag_name":"v3.0.0","draft":false,"prerelease":false,"assets":[{"name":"ArkDPS-3.0.0-win-x64-snapshot.zip","state":"uploaded"}]},
              {"id":886,"tag_name":"v4.0.0","draft":false,"prerelease":false,"assets":[{"name":"ArkDPS-4.0.0-win-x64.zip","state":"new"}]},
              {"id":1017,"tag_name":"v5.0.0","draft":true,"prerelease":false,"assets":[{"name":"ArkDPS-5.0.0-win-x64.zip","state":"uploaded"}]}
            ]
            """;
        static HttpResponseMessage ReleaseList(string body) => new(HttpStatusCode.OK) { Content = new StringContent(body) };
        using var data = new HttpClient(new ReleaseFixture(() => Task.FromResult(ReleaseList(releases))));
        var updates = new ReleaseUpdates(data);
        var stable = new ReleaseVersion(1, 0, 0, 0);
        var rc = new ReleaseVersion(1, 0, 0, 9);
        Require((await updates.Check(stable)).Latest([]) == null && (await updates.Check(new(1, 0, 1, 0))).Latest([]) == null &&
                (await updates.Check(new(0, 9, 0, 0))).Latest([]) is { CanDownload: true, AssetId: 123, Size: 250 } stableUpdate &&
                stableUpdate.Version == stable &&
                stableUpdate.Sha256 == "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
            "stable channel update filtering and digest");
        Require((await updates.Check(rc)).Latest([]) is { CanDownload: false } rcUpdate &&
                rcUpdate.Version == new ReleaseVersion(2, 0, 0, 1), "RC channel update filtering and browser fallback");
        using var rcData = new HttpClient(new ReleaseFixture(() => Task.FromResult(ReleaseList(releases
            .Replace("v2.0.0-rc.1", "v0.2.0-rc.1").Replace("v1.0.0\"", "v0.1.0\"")))));
        Require((await new ReleaseUpdates(rcData).Check(rc)).Latest([])?.Version == new ReleaseVersion(1, 0, 0, 10), "numeric RC precedence");
        using var stableData = new HttpClient(new ReleaseFixture(() => Task.FromResult(
            ReleaseList(releases.Replace("v2.0.0-rc.1", "v0.2.0-rc.1")))));
        Require((await new ReleaseUpdates(stableData).Check(new(1, 0, 0, 10))).Latest([])?.Version == stable, "RC to stable promotion");

        var fullDigest = "sha256:" + new string('a', 64);
        var layeredDigest = "sha256:" + new string('b', 64);
        Require(await SelectAssets(layeredDigest) is { CanDownload: true, IsLayered: true, AssetId: 456,
                Full: { AssetId: 123 } }, "preferred valid layered asset did not retain the full fallback");
        Require(await SelectAssets("invalid") is { CanDownload: true, IsLayered: false, AssetId: 123 },
            "invalid layered metadata hid the downloadable full asset");

        async Task<ReleaseUpdate?> SelectAssets(string digest)
        {
            string assets = JsonSerializer.Serialize(new[]
            {
                new
                {
                    id = 42, tag_name = "v" + stable, draft = false, prerelease = false,
                    assets = new[]
                    {
                        new { name = ReleaseUpdate.AssetName(stable), state = "uploaded", id = 123, size = 250,
                            digest = fullDigest },
                        new { name = ReleaseUpdate.LayeredAssetName(stable), state = "uploaded", id = 456, size = 25,
                            digest },
                    },
                },
            });
            using var fixtureClient = new HttpClient(new ReleaseFixture(() => Task.FromResult(ReleaseList(assets))));
            return (await new ReleaseUpdates(fixtureClient).Check(new(0, 9, 0, 0))).Latest([]);
        }

        var reply = new TaskCompletionSource<HttpResponseMessage>(TaskCreationOptions.RunContinuationsAsynchronously);
        var fixture = new ReleaseFixture(() => reply.Task);
        using var shared = new HttpClient(fixture);
        var sharedUpdates = new ReleaseUpdates(shared);
        await Command("snapshot");
        poll.Start();
        try
        {
            var automatic = CheckForUpdates(sharedUpdates, new(0, 9, 0, 0), manual: false);
            var manual = CheckForUpdates(sharedUpdates, new(0, 9, 0, 0), manual: true);
            await Command("snapshot");
            Require(fixture.Requests == 1 && !manual.IsCompleted && !CheckUpdateButton.IsEnabled &&
                    UpdateDownload.Visibility == Visibility.Collapsed, "update check blocked or duplicated");
            reply.SetResult(ReleaseList(releases));
            await Task.WhenAll(automatic, manual);
            Require(availableUpdate?.Version == stable && UpdateDownload.Visibility == Visibility.Visible &&
                ReleaseUpdates.DownloadPage(stable) == "https://github.com/ChildeRolando/ArkDPS/releases/tag/v1.0.0",
                "missing or incorrect release download action");

            UpdateDownload.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
            Require(updateNotesWindow is { IsVisible: true } && updateNotesWindow.Owner == this,
                "the notice did not open the modeless release notes");
            var firstNotesWindow = updateNotesWindow!;
            if (notesRequest != null)
            {
                using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(5));
                while (notesRequest != null) await Task.Delay(20, deadline.Token);
            }
            var title = (TextBlock)firstNotesWindow.FindName("RangeTitle");
            var notesStatus = (TextBlock)firstNotesWindow.FindName("NotesStatus");
            Require(title.Text == "v0.9.0 → v1.0.0 的更新内容" &&
                notesStatus.Text.Contains("暂不可用") && ((Button)firstNotesWindow.FindName("RetryNotes")).IsVisible,
                "missing sidecar did not render its interval, gap and retry");
            static string NotesText(UpdateNotesWindow window)
            {
                var reader = (FlowDocumentScrollViewer)window.FindName("NotesReader");
                return new TextRange(reader.Document.ContentStart, reader.Document.ContentEnd).Text;
            }
            string noticeNotes = NotesText(firstNotesWindow);
            Require(noticeNotes.Contains("v1.0.0-rc.10 缺少更新正文。") &&
                !noticeNotes.Contains("v2.0.0-rc.1"), "notice did not show the public RC gap within the target interval");
            Screenshot.Window(firstNotesWindow, Path.Combine(output, "update-notes-missing-sidecar.png"));
            firstNotesWindow.Close();

            if (App.InstalledVersion == null) InitializeReleaseUpdates(new(0, 9, 0, 0), offline: true);
            await Navigate("settings");
            await Settle();
            Require(UpdateNotesButton.IsVisible, "settings did not expose release notes");
            UpdateNotesButton.RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
            Require(updateNotesWindow is { IsVisible: true } settingsNotes &&
                !ReferenceEquals(settingsNotes, firstNotesWindow) && NotesText(settingsNotes) == noticeNotes,
                "settings did not reopen the same release notes view");
            updateNotesWindow!.Close();

            foreach (var failure in new Func<Task<HttpResponseMessage>>[]
            {
                () => Task.FromException<HttpResponseMessage>(new HttpRequestException("offline")),
                () => Task.FromException<HttpResponseMessage>(new TaskCanceledException("timeout")),
                () => Task.FromResult(new HttpResponseMessage(HttpStatusCode.TooManyRequests))
            })
            {
                using var failed = new HttpClient(new ReleaseFixture(failure));
                var failedUpdates = new ReleaseUpdates(failed);
                UpdateStatus.Text = "";
                await CheckForUpdates(failedUpdates, stable, manual: false);
                Require(UpdateStatus.Text == "", "automatic check exposed a network failure");
                await CheckForUpdates(failedUpdates, stable, manual: true);
                Require(CheckUpdateButton.IsEnabled && (failedUpdates.CurrentLimit is { } rate
                    ? UpdateCheckStatus.Text == rate.Hint && rate.Hint.Contains("请求已达上限")
                    : UpdateCheckStatus.Text == "暂时无法检查更新"), "manual failure feedback");
            }
        }
        finally
        {
            poll.Stop();
            updateNotesWindow?.Close();
            availableUpdate = null;
            UpdateDownload.Visibility = Visibility.Collapsed;
            UpdateDownload.ToolTip = null;
            UpdateNotesButton.Visibility = Visibility.Collapsed;
            UpdateReleasePage.Visibility = Visibility.Collapsed;
            if (App.InstalledVersion == null) ReleaseSettings.Visibility = Visibility.Collapsed;
            UpdateCheckStatus.Text = "";
            UpdateStatus.Text = "";
            CheckUpdateButton.IsEnabled = false;
        }
        await VerifyUpdateStaging(output, stable);
    }

    private sealed class UpdateAssetFixture(byte[] bytes, string host = "release-assets.githubusercontent.com",
        Func<HttpContent>? content = null) : HttpMessageHandler
    {
        public int Requests { get; private set; }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Requests++;
            Require(request.Headers.Accept.ToString() == "application/octet-stream", "release asset media type");
            if (Requests == 1)
            {
                Require(request.RequestUri?.AbsoluteUri == "https://api.github.com/repos/ChildeRolando/ArkDPS/releases/assets/123",
                    "release asset URL must use the fixed repository");
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.Redirect)
                    { Headers = { Location = new Uri($"https://{host}/asset") } });
            }
            Require(request.RequestUri?.Host == "release-assets.githubusercontent.com", "unexpected asset redirect");
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
                { Content = content?.Invoke() ?? new ByteArrayContent(bytes) });
        }
    }

    private sealed class InterruptedUpdateBody(byte[] bytes) : MemoryStream(bytes)
    {
        private readonly TaskCompletionSource waiting = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public Task WaitingForCancellation => waiting.Task;

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (Position == 0) return await base.ReadAsync(buffer[..Math.Min(64, buffer.Length)], cancellationToken);
            waiting.TrySetResult();
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            return 0;
        }
    }

    private static byte[] UpdateArchive(ReleaseVersion version, string? extraPath = null, bool badFileHash = false,
        int updateProtocol = UpdatePackage.Protocol, bool linkedWorker = false, int workerProtocol = BridgeClient.Version)
    {
        var files = new Dictionary<string, string>
        {
            ["ArkDPS.Desktop.exe"] = "desktop", ["README.txt"] = "readme", ["collector/desktop_bridge.py"] = "worker",
            ["python/python.exe"] = "python", ["licenses/LICENSE"] = "license",
        };
        var hashes = files.ToDictionary(file => file.Key,
            file => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(file.Value))));
        if (badFileHash) hashes["ArkDPS.Desktop.exe"] = new string('0', 64);
        files.Add("metadata/release.json", JsonSerializer.Serialize(new
        {
            format = 2, version = version.ToString(), protocol = workerProtocol, update_protocol = updateProtocol,
            target_framework = "net11.0-windows10.0.19041.0", frida = "test", collector_sha256 = hashes["collector/desktop_bridge.py"],
            files = hashes,
        }));
        using var buffer = new MemoryStream();
        using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
        {
            foreach (var file in files)
            {
                var entry = archive.CreateEntry("ArkDPS/" + file.Key);
                if (linkedWorker && file.Key == "collector/desktop_bridge.py")
                    entry.ExternalAttributes = unchecked((int)0xa0000000); // Unix symbolic link
                using var stream = entry.Open();
                stream.Write(Encoding.UTF8.GetBytes(file.Value));
            }
            if (extraPath != null) archive.CreateEntry(extraPath);
        }
        return buffer.ToArray();
    }

    private static (byte[] Layered, byte[] Full, Dictionary<string, string> Shared, Dictionary<string, string> Files)
        LayeredUpdateArchives(ReleaseVersion version)
    {
        var shared = new Dictionary<string, string>
        {
            ["python/python.exe"] = "python",
            ["python/python312.zip"] = "stdlib",
            ["python/Lib/site-packages/frida/__init__.py"] = "frida",
            ["collector/dotnet/host/fxr/10.0.0/hostfxr.dll"] = "hostfxr",
        };
        var app = new Dictionary<string, string>
        {
            ["ArkDPS.Desktop.exe"] = "desktop2", ["README.txt"] = "readme2",
            ["collector/desktop_bridge.py"] = "worker2", ["licenses/LICENSE"] = "license2",
        };
        var files = shared.Concat(app).ToDictionary(file => file.Key, file => file.Value);
        var hashes = files.ToDictionary(file => file.Key,
            file => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(file.Value))));
        var manifest = JsonSerializer.Serialize(new Dictionary<string, object>
        {
            ["format"] = 2, ["version"] = version.ToString(), ["protocol"] = BridgeClient.Version,
            ["update_protocol"] = UpdatePackage.Protocol, ["target_framework"] = "net10.0-windows",
            ["frida"] = "test", ["collector_sha256"] = hashes["collector/desktop_bridge.py"],
            ["update_executable"] = "ArkDPS.Desktop.exe",
            ["update_shared_paths"] = shared.Keys.ToArray(),
            ["files"] = hashes,
        });
        return (Archive(app), Archive(files), shared, files);

        byte[] Archive(Dictionary<string, string> contents)
        {
            using var buffer = new MemoryStream();
            using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
            {
                foreach (var (path, content) in contents.Append(new("metadata/release.json", manifest)))
                {
                    using var stream = archive.CreateEntry("ArkDPS/" + path).Open();
                    stream.Write(Encoding.UTF8.GetBytes(content));
                }
            }
            return buffer.ToArray();
        }
    }

    internal static async Task VerifyUpdateStaging(string output, ReleaseVersion version)
    {
        static ReleaseUpdate Asset(ReleaseVersion version, byte[] bytes) =>
            new(version, 123, bytes.LongLength, Convert.ToHexStringLower(SHA256.HashData(bytes)));

        string portable = Path.Combine(output, "mock-update");
        Directory.CreateDirectory(portable);
        Require(new PortableUpdateHost(portable + Path.DirectorySeparatorChar).Root == Path.GetFullPath(portable),
            "the fixed portable entry must recognize a path ending with a separator");
        byte[] archive = UpdateArchive(version, workerProtocol: BridgeClient.Version + 1);
        ReleaseUpdate release = Asset(version, archive);
        string destination = UpdatePackage.BundleDirectory(portable, release);
        string abandoned = Path.Combine(Path.GetDirectoryName(destination)!, ".stage-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(abandoned);
        var fixture = new UpdateAssetFixture(archive);
        using var client = new HttpClient(fixture);
        var updates = new ReleaseUpdates(client);
        var staged = await updates.StageAsync(release, portable, null, CancellationToken.None);
        Require(staged.Preparation == "stage_full" && staged.Directory == destination &&
            fixture.Requests == 2 && !Directory.Exists(abandoned) &&
            File.ReadAllText(Path.Combine(staged.Directory, "collector", "desktop_bridge.py")) == "worker", "update staging and interrupted download cleanup");
        UpdatePackage.VerifyStagedLaunch(release, staged.Directory);
        var cached = await updates.StageAsync(release, portable, null, CancellationToken.None);
        Require(cached == (staged with { Preparation = "stage_cached" }) && fixture.Requests == 2,
            "verified staged package was not reused");
        string receipt = staged.Directory + ".receipt";
        File.WriteAllText(receipt, new string('0', 130));
        var repair = new UpdateAssetFixture(archive);
        using var repairClient = new HttpClient(repair);
        Require(await new ReleaseUpdates(repairClient).StageAsync(release, portable, null, CancellationToken.None) == staged &&
            repair.Requests == 2, "damaged inactive staged bundle was not downloaded again");
        UpdatePackage.VerifyStaged(release, staged.Directory);

        string selection = Path.Combine(portable, ".arkdps-update", "selection.json");
        File.WriteAllText(selection, JsonSerializer.Serialize(new { Current = release }));
        File.WriteAllText(receipt, new string('0', 130));
        try
        {
            await updates.StageAsync(release, portable, null, CancellationToken.None);
            throw new InvalidOperationException("updater accepted a damaged retained package");
        }
        catch (UpdateRequiresManualDownloadException)
        {
            Require(fixture.Requests == 2 && Directory.Exists(staged.Directory), "updater altered a retained bundle");
        }
        finally { File.Delete(selection); }

        foreach (string path in new[]
        {
            "ArkDPS/collector/../../outside.txt", "ArkDPS/collector/COM1.txt", "ArkDPS/collector/layout:ads",
            "ArkDPS/collector/runtime/settings.json", "ArkDPS/collector/Desktop_Bridge.py", "ArkDPS/collector/unlisted",
        })
        {
            byte[] rejected = UpdateArchive(version, path);
            await RequireRejected(Asset(version, rejected), rejected);
        }
        byte[] wrongManifest = UpdateArchive(version, badFileHash: true);
        await RequireRejected(Asset(version, wrongManifest), wrongManifest);
        byte[] oldManifest = UpdateArchive(version, updateProtocol: 0);
        await RequireRejected(Asset(version, oldManifest), oldManifest);
        byte[] linkedWorker = UpdateArchive(version, linkedWorker: true);
        await RequireRejected(Asset(version, linkedWorker), linkedWorker);
        await RequireRejected(release with { Sha256 = new string('f', 64) }, archive);

        var unsafeRedirect = new UpdateAssetFixture(archive, "example.com");
        using var redirectClient = new HttpClient(unsafeRedirect);
        var unsafeAsset = release with { Sha256 = new string('e', 64) };
        try
        {
            await new ReleaseUpdates(redirectClient).StageAsync(unsafeAsset, portable, null, CancellationToken.None);
            throw new InvalidOperationException("updater accepted an untrusted redirect");
        }
        catch (HttpRequestException)
        {
            Require(unsafeRedirect.Requests == 1, "updater followed an untrusted redirect");
            RequireNoStage(portable, unsafeAsset);
        }

        string interrupted = Path.Combine(output, "interrupted-update");
        Directory.CreateDirectory(interrupted);
        using var body = new InterruptedUpdateBody(archive);
        var slowAsset = new UpdateAssetFixture(archive, content: () => new StreamContent(body));
        using var slowClient = new HttpClient(slowAsset);
        using var cancel = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        var slowUpdates = new ReleaseUpdates(slowClient);
        var pending = slowUpdates.StageAsync(release, interrupted, null, cancel.Token);
        try
        {
            await body.WaitingForCancellation.WaitAsync(cancel.Token);
            try
            {
                await slowUpdates.StageAsync(release, interrupted, null, cancel.Token);
                throw new InvalidOperationException("updater allowed two staging operations for the same portable install");
            }
            catch (IOException) { Require(slowAsset.Requests == 2 && !pending.IsCompleted, "second staging operation reached HTTP"); }
        }
        finally { cancel.Cancel(); }
        try
        {
            await pending.WaitAsync(TimeSpan.FromSeconds(5));
            throw new InvalidOperationException("updater published an incomplete download");
        }
        catch (OperationCanceledException) { Require(pending.IsCanceled, "in-flight download did not cancel"); }
        RequireNoStage(interrupted, release);

        string writeBlocked = Path.Combine(output, "blocked-update-write");
        Directory.CreateDirectory(writeBlocked);
        string versions = Path.GetDirectoryName(UpdatePackage.BundleDirectory(writeBlocked, release))!;
        var blockedAsset = new UpdateAssetFixture(archive, content: () =>
        {
            string inProgress = Directory.EnumerateDirectories(versions, ".stage-*").Single();
            Directory.CreateDirectory(Path.Combine(inProgress, "download.zip"));
            return new ByteArrayContent(archive);
        });
        using var blockedClient = new HttpClient(blockedAsset);
        try
        {
            await new ReleaseUpdates(blockedClient).StageAsync(release, writeBlocked, null, CancellationToken.None);
            throw new InvalidOperationException("updater ignored an unavailable download destination");
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Require(blockedAsset.Requests == 2, "test did not reach the file write");
            RequireNoStage(writeBlocked, release);
        }

        async Task RequireRejected(ReleaseUpdate rejected, byte[] bytes)
        {
            using var failed = new HttpClient(new UpdateAssetFixture(bytes));
            try
            {
                await new ReleaseUpdates(failed).StageAsync(rejected, portable, null, CancellationToken.None);
                throw new InvalidOperationException("invalid update package was accepted");
            }
            catch (Exception error) when (error is InvalidDataException or UpdateRequiresManualDownloadException or UpdateAssetConflictException)
            {
                RequireNoStage(portable, rejected);
                Require(!File.Exists(Path.Combine(portable, "outside.txt")), "invalid update package changed the portable install");
            }
        }

        await VerifyLayeredStaging(output, version);

        static void RequireNoStage(string root, ReleaseUpdate target)
        {
            string bundle = UpdatePackage.BundleDirectory(root, target);
            Require(!Directory.Exists(bundle) && !File.Exists(bundle + ".receipt") &&
                !Directory.EnumerateFileSystemEntries(Path.GetDirectoryName(bundle)!, ".stage-*").Any(),
                "failed staging left a temporary archive, receipt or candidate");
        }
    }

    private static async Task VerifyLayeredStaging(string output, ReleaseVersion version)
    {
        const long layeredId = 456;
        const long fullId = 123;
        var (layered, full, shared, expected) = LayeredUpdateArchives(version);
        var update = new ReleaseUpdate(version, layeredId, layered.LongLength,
            Convert.ToHexStringLower(SHA256.HashData(layered))) { IsLayered = true };
        var complete = new ReleaseUpdate(version, fullId, full.LongLength, Convert.ToHexStringLower(SHA256.HashData(full)));

        string layeredRoot = CreateDonor("layered-donor", damaged: false);
        var fixture = new LayeredAssetFixture(layered, layeredId);
        using var client = new HttpClient(fixture);
        var updates = new ReleaseUpdates(client);
        var staged = await updates.StageAsync(update, layeredRoot, null, CancellationToken.None);
        RequireComplete(staged);
        Require(staged.Preparation == "stage_delta" && fixture.Requests.SequenceEqual([layeredId]),
            "layered staging did not fetch exactly the incremental asset");
        var cached = await updates.StageAsync(update, layeredRoot, null, CancellationToken.None);
        Require(cached == (staged with { Preparation = "stage_cached" }) &&
            fixture.Requests.SequenceEqual([layeredId]), "verified layered bundle was not reused");

        string fallbackRoot = CreateDonor("layered-fallback", damaged: true);
        var fallback = update with { Full = new(fullId, complete.Size, complete.Sha256!) };
        var combined = new LayeredAssetFixture(layered, layeredId, full, fullId);
        using var combinedClient = new HttpClient(combined);
        var repaired = await new ReleaseUpdates(combinedClient).StageAsync(fallback, fallbackRoot, null, CancellationToken.None);
        RequireComplete(repaired);
        Require(repaired.Preparation == "stage_fallback" && combined.Requests.SequenceEqual([layeredId, fullId]),
            "damaged donor did not fetch both assets in order");

        string fullRoot = CreateDonor("layered-full-only", damaged: false);
        var fullFixture = new LayeredAssetFixture(full, fullId);
        using var fullClient = new HttpClient(fullFixture);
        RequireComplete(await new ReleaseUpdates(fullClient).StageAsync(complete, fullRoot, null, CancellationToken.None));
        Require(fullFixture.Requests.SequenceEqual([fullId]), "full-only release did not fetch exactly the complete asset");

        string refusedRoot = CreateDonor("layered-refused", damaged: true);
        var refusedFixture = new LayeredAssetFixture(layered, layeredId);
        using var refusedClient = new HttpClient(refusedFixture);
        try
        {
            await new ReleaseUpdates(refusedClient).StageAsync(update, refusedRoot, null, CancellationToken.None);
            throw new InvalidOperationException("layered staging ignored a damaged donor without a full fallback");
        }
        catch (UpdateRequiresManualDownloadException)
        {
            string refusedBundle = UpdatePackage.BundleDirectory(refusedRoot, update);
            Require(!Directory.Exists(refusedBundle) && !File.Exists(refusedBundle + ".receipt") &&
                refusedFixture.Requests.SequenceEqual([layeredId]), "refused staging left a bundle or requested another asset");
        }

        string CreateDonor(string name, bool damaged)
        {
            string root = Path.GetFullPath(Path.Combine(output, name));
            Directory.CreateDirectory(root);
            var previous = new ReleaseUpdate(new(0, 9, 0, 0), 1, 1, new string('a', 64));
            string donor = UpdatePackage.BundleDirectory(root, previous);
            Directory.CreateDirectory(donor);
            foreach (var (relative, content) in shared)
            {
                string path = Path.Combine(donor, relative);
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                File.WriteAllText(path, damaged && relative == "python/python312.zip" ? "corrupted" : content);
            }
            File.WriteAllText(Path.Combine(root, ".arkdps-update", "selection.json"),
                JsonSerializer.Serialize(new { Current = previous }));
            return root;
        }

        void RequireComplete(StagedUpdate bundle)
        {
            foreach (var (relative, content) in expected)
                Require(File.ReadAllText(Path.Combine(bundle.Directory, relative)) == content, "staged update lost " + relative);
            UpdatePackage.VerifyStaged(bundle.Release, bundle.Directory);
        }
    }

    private sealed class LayeredAssetFixture(byte[] bytes, long assetId, byte[]? fullBytes = null, long fullAssetId = 0)
        : HttpMessageHandler
    {
        public List<long> Requests { get; } = [];

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            string path = request.RequestUri?.AbsolutePath ?? "";
            if (path == $"/repos/ChildeRolando/ArkDPS/releases/assets/{assetId}")
            {
                Requests.Add(assetId);
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
                    { Content = new ByteArrayContent(bytes) });
            }
            if (fullBytes != null && path == $"/repos/ChildeRolando/ArkDPS/releases/assets/{fullAssetId}")
            {
                Requests.Add(fullAssetId);
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
                    { Content = new ByteArrayContent(fullBytes) });
            }
            throw new InvalidOperationException("Unexpected update fixture request: " + path);
        }
    }

    private static void VerifyConnectionSettings()
    {
        // These forms are never shown or connected to a worker. Exercise the real
        // controls without changing the running verifier's form or tracking state.
        var automatic = new MainWindow();
        var detected = new MainWindow();
        static JsonElement Diagnostic(string adb, string serial, string status = "ready_unique") =>
            JsonSerializer.SerializeToElement(new
            {
                adb_path = adb, selected_serial = serial, status, message = "", error = "",
                instances = status == "needs_selection"
                    ? new[] { Instance("127.0.0.1:16384"), Instance("127.0.0.1:16416") }
                    : new[] { Instance(serial) }
            });
        static object Instance(string serial) => new
        {
            model = "Synthetic MuMu", primary_serial = serial,
            accessible = true, certified = true, problem = ""
        };
        const string firstAdb = @"C:\fixture-a\android-bridge.exe", secondAdb = @"C:\fixture-b\android-bridge.exe";
        const string manualAdb = @"C:\manual\android-bridge.exe";
        const string firstSerial = "127.0.0.1:16384", secondSerial = "127.0.0.1:16416";
        try
        {
            automatic.AutoDetect.IsChecked = true;
            automatic.ShowDetection(Diagnostic("", "", "needs_selection"));
            Require(automatic.Instances.Items.Count == 2 && automatic.Instances.SelectedItem is null &&
                    automatic.Serial.Text.Length == 0 && automatic.ConfiguredSerial.Length == 0,
                    "multiple detected instances guessed or saved a target");
            automatic.UpdateConnectionFromWorker(Diagnostic(firstAdb, firstSerial));
            automatic.UpdateConnectionFromWorker(Diagnostic(secondAdb, secondSerial));
            Require(automatic.AdbPath.Text == secondAdb && automatic.Serial.Text == secondSerial &&
                    automatic.ConfiguredAdbPath.Length == 0 && automatic.ConfiguredSerial.Length == 0,
                    "automatic connection target did not refresh or became a permanent preference");
            automatic.UpdateConnectionFromWorker(JsonSerializer.SerializeToElement(new { }));
            Require(automatic.AdbPath.Text == secondAdb && automatic.Serial.Text == secondSerial,
                    "missing worker target fields cleared the displayed connection");
            automatic.UpdateConnectionFromWorker(JsonSerializer.SerializeToElement(new { adb_path = firstAdb }));
            Require(automatic.AdbPath.Text == firstAdb && automatic.Serial.Text == secondSerial,
                    "a partial worker target cleared an unavailable connection field");
            automatic.AutoDetect.IsChecked = false;
            Require(automatic.ConfiguredAdbPath.Length == 0 && automatic.ConfiguredSerial == secondSerial,
                    "manual instance mode lost its displayed target or fixed the automatically found adb");
            automatic.AutoDetect.IsChecked = true;
            automatic.AdbPath.Text = manualAdb;
            automatic.Serial.Text = "127.0.0.1:16512";
            automatic.UpdateConnectionFromWorker(Diagnostic(firstAdb, firstSerial));
            Require(automatic.AdbPath.Text == manualAdb && automatic.Serial.Text == "127.0.0.1:16512" &&
                    automatic.ConfiguredAdbPath == automatic.AdbPath.Text && automatic.ConfiguredSerial == automatic.Serial.Text,
                    "worker diagnostics replaced manually entered connection settings");

            detected.AutoDetect.IsChecked = true;
            var oldWorker = Diagnostic(firstAdb, firstSerial);
            detected.UpdateConnectionFromWorker(oldWorker);
            detected.ShowDetection(Diagnostic(secondAdb, secondSerial));
            Require(detected.Instances.Items.Count == 1 && detected.AdbPath.Text == secondAdb && detected.Serial.Text == secondSerial,
                    "explicit detection did not fill the resolved connection target");
            detected.UpdateConnectionFromWorker(oldWorker);
            Require(detected.AdbPath.Text == secondAdb && detected.Serial.Text == secondSerial,
                    "repeated old worker diagnostics replaced an explicit detection result");
        }
        finally
        {
            foreach (var form in new[] { automatic, detected })
            {
                form.quitting = true;
                form.Close();
                form.recoveryCancellation.Dispose();
            }
        }
    }

    internal async Task Verify(string output)
    {
        Directory.CreateDirectory(output);poll.Stop();save.Stop();
        var checks=new List<string>();
        // Check the initial worker reply before any later fixture or layout changes.
        var restoredLayout=State.Get("layout").Clone();
        var restoredConnection=State.Get("connection_config").Clone();
        await Settle();
        VerifyConnectionSettings();
        checks.Add("connection form fills resolved targets, preserves manual input and avoids stale detection or permanent auto-target preferences");
        foreach(var placement in restoredLayout.Get("huds").Items())
        {
            Require(Huds.TryGetValue(placement.Text("panel_id"),out var hud) && hud is not null,
                    "saved HUD was not opened");
            Require(hud!.Locked==placement.Bool("locked"),"HUD lock restore");
            Require(Math.Abs(hud.Opacity-placement.Number("opacity"))<.001,"HUD alpha restore");
            var actual=Native.Bounds(hud);
            var dpi=System.Windows.Media.VisualTreeHelper.GetDpi(hud);
            var work=System.Windows.Forms.Screen.FromHandle(Native.Handle(hud)).WorkingArea;
            double width=Math.Clamp(placement.Number("width"),hud.MinWidth*dpi.DpiScaleX,work.Width);
            var statusNotice=((Grid)hud.Content).Children.OfType<HudStatusNotice>().Single();
            double statusHeight=statusNotice.Visibility==Visibility.Visible ? statusNotice.ActualHeight : 0;
            double rateNoticeHeight=hud.Panel.RateNoticePanel.Visibility==Visibility.Visible
                ? hud.Panel.RateNoticePanel.ActualHeight+hud.Panel.RateNoticePanel.Margin.Bottom : 0;
            double height=Math.Min(work.Height,(hud.Panel.TitleRegion.Height+hud.Panel.Rows.Height+statusHeight+rateNoticeHeight)
                *hud.DisplayScale*dpi.DpiScaleY);
            double x=Math.Clamp(placement.Number("x"),work.Left,Math.Max(work.Left,work.Right-width));
            double y=Math.Clamp(placement.Number("y"),work.Top,Math.Max(work.Top,work.Bottom-height));
            Require(Math.Abs(actual[0]-x)<=2 && Math.Abs(actual[1]-y)<=2,
                    $"HUD restored outside expected position: ({actual[0]}, {actual[1]}) expected ({x}, {y})");
            Require(Math.Abs(actual[2]-width)<=2 && Math.Abs(actual[3]-height)<=2,
                    $"HUD did not restore width and fit its current rows: {actual[2]}x{actual[3]} expected {width}x{height}");
            checks.Add("saved HUD position, width, lock and opacity restored with current-row height");
        }
        string sideSource = Panels.Keys.First();
        bool sideHudAlreadyOpen = Huds.ContainsKey(sideSource);
        OpenHud(sideSource);
        await VerifySideMode(Huds[sideSource], output);
        if (!sideHudAlreadyOpen) CloseHud(sideSource);
        checks.Add("side mode follows a private emulator window, mirrors the first live ranking and restores the full GUI with HUD and enemy panel intact");
        checks.Add("side category, rate and damage controls update the first panel and HUD while preserving the remaining configuration");
        checks.Add("hovering the side ranking does not delay snapshot order or change the pinned operator");
        checks.Add("side mode follows emulator minimize and restore, honors manual minimize and recovers when the emulator exits");
        checks.Add("side mode follows emulator z-order without taking focus or staying above unrelated windows");
        VerifyMitigationDisplay();
        checks.Add("mitigation distinguishes missing data, verified zero and small nonzero ratios");
        VerifyPartialMetricCoverage();
        checks.Add("observed values and failed share reach ranking, inspector, history and HUD");
        string fakeRoot=Path.Combine(output,"crashing-worker");Directory.CreateDirectory(fakeRoot);
        File.WriteAllLines(Path.Combine(fakeRoot,"desktop_bridge.py"),new[]{
            "import json,sys", "c=json.loads(sys.stdin.readline())",
            "print(json.dumps(dict(version=1,id=c['id'],ok=True,kind='hello',result=dict(transport='stdio-jsonl'))),flush=True)",
            "raise SystemExit(17)"});
        var crashing=new BridgeClient(fakeRoot,App.Python,Array.Empty<string>());
        bool crashObserved=false,exitObserved=false;
        try{await crashing.ConnectAsync();await crashing.RequestAsync("snapshot");}
        catch(IOException){crashObserved=true;}
        finally{try{await crashing.DisposeAsync();}catch(IOException){exitObserved=true;}}
        Require(crashObserved && exitObserved,"worker crash / nonzero exit not observable");
        checks.Add("simulated worker crash after valid hello rejects snapshots and reports nonzero exit");
        // Display names come from the Python catalog, never the native path.
        Require(Stage.Text=="OF-8 汐斯塔狂想曲","live stage display was not resolved");
        foreach(var item in State.Get("history").Items())
        {
            // ARK-23 synthetic archives intentionally carry a non-levelId stage.
            if(item.Text("battle_id").StartsWith("ark-23-"))continue;
            string label=item.Get("labels").Items().First().Text();
            Require(!label.Contains('/'),"history stage label leaked the native levelId");
            var display=new HistoryItem{Data=item};
            Require(!display.StageDescription.Contains("原始关卡 ID"),"history tooltip leaked the native levelId");
            string sourceLabel=item.Text("source_label") is {Length:>0} recordedSource
                ? recordedSource : "来源未记录";
            Require(display.SourceLabel==sourceLabel &&
                    display.Summary==$"{sourceLabel} · {item.Text("outcome")} · {item.Text("duration")}" &&
                    !display.Summary.Contains("最后可靠游戏时刻"),"history row leaked practice or timing metadata");
            Require(DateTime.TryParseExact(display.Date,"yyyy-MM-dd HH:mm",System.Globalization.CultureInfo.InvariantCulture,
                    System.Globalization.DateTimeStyles.None,out _),"history timestamp was not displayed to the minute");
        }
        Require(!HistorySummary.Text.Contains("原始关卡 ID") && !HistorySummary.Text.Contains("最后观察") &&
                !HistorySummary.Text.Contains("最后可靠游戏时刻"),"history detail leaked raw stage or observation labels");
        checks.Add("history rows and details use readable stage names, minute timestamps and a compact summary");
        string partialRoot=Path.Combine(output,"partial-worker");Directory.CreateDirectory(partialRoot);
        File.WriteAllLines(Path.Combine(partialRoot,"desktop_bridge.py"),new[]{
            "import json,sys",
            "hello=json.loads(sys.stdin.readline())",
            "print(json.dumps(dict(version=1,id=hello['id'],ok=True,kind='hello',result=dict(transport='stdio-jsonl'))),flush=True)",
            "request=json.loads(sys.stdin.readline())",
            "sys.stdout.write('{\\\"version\\\":1,')",
            "sys.stdout.flush()",
            "sys.stdin.readline()"});
        var partial=new BridgeClient(partialRoot,App.Python,Array.Empty<string>());
        bool timedOut=false,followupRejected=false;
        try
        {
            await partial.ConnectAsync();
            try{await partial.RequestAsync("snapshot",timeoutOverride:TimeSpan.FromSeconds(1));}
            catch(BridgeTransportException ex){timedOut=ex.InnerException is TimeoutException && ex.Message.Contains("snapshot #2");}
            try{await partial.RequestAsync("snapshot");}
            catch(IOException ex){followupRejected=ex.Message.Contains("通道已失效");}
        }
        finally{await partial.DisposeAsync();}
        Require(timedOut&&followupRejected,"partial response timeout allowed a later command or failed to reject it");
        string partialLog=File.ReadAllText(partial.LogPath);
        Require(partialLog.Contains("op=snapshot id=2 phase=read") && partialLog.Contains("reply_bytes=13"),
            "partial reply timeout did not retain operation, phase and received bytes");
        checks.Add("partial JSONL timeout marks transport unusable, rejects follow-up, and closes via stdin EOF");
        string alignedRoot=Path.Combine(output,"aligned-worker");Directory.CreateDirectory(alignedRoot);
        File.WriteAllLines(Path.Combine(alignedRoot,"desktop_bridge.py"),new[]{
            "import json,sys",
            "def reply(c,kind,**body): return dict(version=1,id=c['id'],ok=True,kind=kind,**body)",
            "def encode(value): return json.dumps(value,ensure_ascii=False,separators=(',',':')).encode('utf-8')+b'\\r\\n'",
            "def send(data): sys.stdout.buffer.write(data); sys.stdout.buffer.flush()",
            "label='敌情状态·等待 🐱 '",
            "for line in sys.stdin:",
            "    c=json.loads(line)",
            "    if c['op']=='hello': send(encode(reply(c,'hello',result={'transport':'stdio-jsonl'}))); continue",
            "    if c['op']=='quit': send(encode(reply(c,'bye'))); break",
            "    text={'label':label,'padding':''}",
            "    result=reply(c,'snapshot',state=text)",
            "    remaining=c['size']-len(encode(result))",
            "    copies,tail=divmod(remaining,len(label.encode('utf-8')))",
            "    text['padding']=label*copies+'x'*tail",
            "    data=encode(result)",
            "    assert len(data)==c['size']",
            "    send(data)"});
        await using(var aligned=new BridgeClient(alignedRoot,App.Python,Array.Empty<string>()))
        {
            await aligned.ConnectAsync();
            foreach(int size in new[]{4095,4096,4097,8192,114688})
            {
                var reply=await aligned.RequestAsync("snapshot",new(){["size"]=size},TimeSpan.FromSeconds(3));
                Require(reply.Get("state").Text("label")=="敌情状态·等待 🐱 ","aligned UTF-8 worker response did not decode");
            }
        }
        checks.Add("UTF-8 worker replies complete at the pipe buffer boundary while the worker awaits the next request");
        string replayRoot=Path.Combine(output,"replaying-worker");Directory.CreateDirectory(replayRoot);
        File.WriteAllText(Path.Combine(replayRoot,"desktop_bridge.py"),"""
            import json, sys, time

            def reply(command, kind, **extra):
                return json.dumps(dict(version=1, id=command['id'], ok=True, kind=kind, **extra))

            def send(payload):
                print(payload, flush=True)

            applied = 0
            previous = None
            ignored = set()
            for line in sys.stdin:
                cmd = json.loads(line)
                op = cmd['op']
                if op == 'hello':
                    send(reply(cmd, 'hello', result=dict(transport='stdio-jsonl', request_replay=True)))
                elif op == 'quit':
                    send(reply(cmd, 'bye'))
                    break
                elif op == 'snapshot':
                    send(reply(cmd, 'snapshot', state=dict(applied=applied)))
                elif op == 'panel_add':
                    mode = cmd['test']
                    if mode == 'drop_request' and cmd['id'] not in ignored:
                        ignored.add(cmd['id'])
                        continue
                    if previous is not None and cmd['id'] == previous[0]:
                        assert line == previous[1]
                        send(previous[2])
                        continue
                    applied += 1
                    payload = reply(cmd, 'state', state=dict(applied=applied))
                    previous = cmd['id'], line, payload
                    if mode == 'late_reply':
                        time.sleep(0.7)
                        send(payload)
                    elif mode != 'drop_reply':
                        send(payload)
            """);
        var replaying=new BridgeClient(replayRoot,App.Python,Array.Empty<string>());
        await using(replaying)
        {
            await replaying.ConnectAsync();
            int applied=0;
            foreach(string mode in new[]{"drop_request","drop_reply","late_reply"})
            {
                var reply=await replaying.RequestAsync("panel_add",new(){["test"]=mode},TimeSpan.FromSeconds(1.2));
                Require(reply.Get("state").Number("applied")==++applied,"retried action applied more than once: "+mode);
                var following=await replaying.RequestAsync("snapshot");
                Require(following.Get("state").Number("applied")==applied,"late duplicate broke the next request: "+mode);
            }
        }
        string replayLog=File.ReadAllText(replaying.LogPath);
        Require(replayLog.Split("event=retry").Length==4 && replayLog.Contains("ignored_duplicate_id="),
            "retry and duplicate reply diagnostics missing");
        checks.Add("lost command, lost reply and late duplicate recover with one mutation and a healthy pipe");
        string errorRoot=Path.Combine(output,"error-reply-worker");Directory.CreateDirectory(errorRoot);
        File.WriteAllLines(Path.Combine(errorRoot,"desktop_bridge.py"),new[]{
            "import json,sys",
            "def send(c,ok=True,kind='state',result=None): print(json.dumps(dict(version=1,id=c['id'],ok=ok,kind=kind,result=result,error='expected' if not ok else None)),flush=True)",
            "hello=json.loads(sys.stdin.readline()); send(hello,kind='hello',result=dict(transport='stdio-jsonl'))",
            "first=json.loads(sys.stdin.readline()); send(first,ok=False,kind='error')",
            "second=json.loads(sys.stdin.readline()); send(second,kind='snapshot')",
            "quit=json.loads(sys.stdin.readline()); send(quit,kind='bye')"});
        var errorReply=new BridgeClient(errorRoot,App.Python,Array.Empty<string>());
        bool validErrorPreserved=false,recoveredAfterError=false;
        try
        {
            await errorReply.ConnectAsync();
            try{await errorReply.RequestAsync("snapshot");}catch(BridgeCommandException){validErrorPreserved=true;}
            await errorReply.RequestAsync("snapshot");recoveredAfterError=true;
        }
        finally{await errorReply.DisposeAsync();}
        Require(validErrorPreserved&&recoveredAfterError,"valid worker error reply poisoned the JSONL transport");
        checks.Add("valid worker error response remains non-fatal to the synchronized transport");
        string malformedRoot=Path.Combine(output,"malformed-worker");Directory.CreateDirectory(malformedRoot);
        File.WriteAllLines(Path.Combine(malformedRoot,"desktop_bridge.py"),new[]{
            "import json,sys",
            "hello=json.loads(sys.stdin.readline())",
            "print(json.dumps(dict(version=1,id=hello['id'],ok=True,kind='hello',result=dict(transport='stdio-jsonl'))),flush=True)",
            "request=json.loads(sys.stdin.readline())",
            "print(json.dumps(dict(version=1,id=request['id'],ok='false',kind='error',error='malformed')),flush=True)",
            "line=sys.stdin.readline()",
            "open('after-request.txt','w').write(line if line else 'EOF')"});
        var malformed=new BridgeClient(malformedRoot,App.Python,Array.Empty<string>());
        bool malformedRejected=false,malformedFollowupRejected=false;
        try
        {
            await malformed.ConnectAsync();
            try{await malformed.RequestAsync("snapshot");}catch(IOException){malformedRejected=true;}
            try{await malformed.RequestAsync("snapshot");}
            catch(IOException ex){malformedFollowupRejected=ex.Message.Contains("通道已失效");}
        }
        finally{await malformed.DisposeAsync();}
        Require(malformedRejected&&malformedFollowupRejected&&
                File.ReadAllText(Path.Combine(malformedRoot,"after-request.txt"))=="EOF",
                "malformed ok response was not rejected / stdin EOF was not used");
        checks.Add("malformed ok envelope poisons transport and shutdown closes stdin without quit");
        string badHelloRoot=Path.Combine(output,"bad-transport-worker");Directory.CreateDirectory(badHelloRoot);
        File.WriteAllLines(Path.Combine(badHelloRoot,"desktop_bridge.py"),new[]{
            "import json,sys",
            "hello=json.loads(sys.stdin.readline())",
            "print(json.dumps(dict(version=1,id=hello['id'],ok=True,kind='hello',result=dict(transport='unexpected'))),flush=True)",
            "line=sys.stdin.readline()",
            "open('after-hello.txt','w').write(line if line else 'EOF')",
            "if line: sys.stdout.write(json.dumps(dict(version=1,id=json.loads(line)['id'],ok=True,kind='bye'))+'\\n'); sys.stdout.flush()"});
        var badHello=new BridgeClient(badHelloRoot,App.Python,Array.Empty<string>());
        bool badTransportRejected=false;
        try{await badHello.ConnectAsync();}catch(IOException){badTransportRejected=true;}
        finally{await badHello.DisposeAsync();}
        Require(badTransportRejected&&File.ReadAllText(Path.Combine(badHelloRoot,"after-hello.txt"))=="EOF",
                "invalid hello transport did not fail closed before disposal");
        checks.Add("invalid hello transport poisons channel before disposal");
        foreach(string numericField in new[]{"version","id"})
        {
            string numericRoot=Path.Combine(output,"numeric-"+numericField);Directory.CreateDirectory(numericRoot);
            File.WriteAllLines(Path.Combine(numericRoot,"desktop_bridge.py"),new[]{
                "import json,sys",
                "hello=json.loads(sys.stdin.readline())",
                "reply=dict(version=1,id=hello['id'],ok=True,kind='hello',result=dict(transport='stdio-jsonl'))",
                $"reply['{numericField}']=1.0",
                "print(json.dumps(reply),flush=True)",
                "line=sys.stdin.readline()",
                "open('after-hello.txt','w').write(line if line else 'EOF')",
                "if line: sys.stdout.write(json.dumps(dict(version=1,id=json.loads(line)['id'],ok=True,kind='bye'))+'\\n'); sys.stdout.flush()"});
            var numeric=new BridgeClient(numericRoot,App.Python,Array.Empty<string>());
            bool numericRejected=false;
            try{await numeric.ConnectAsync();}catch(IOException){numericRejected=true;}
            finally{await numeric.DisposeAsync();}
            Require(numericRejected&&File.ReadAllText(Path.Combine(numericRoot,"after-hello.txt"))=="EOF",
                    "floating JSON "+numericField+" was accepted or quit was sent after rejection");
        }
        checks.Add("floating response version and id values are rejected fail-closed");
        // A worker that stops answering quit and never exits must not hold the UI
        // open: disposal has to give up in bounded time, end its own child handle
        // and keep the diagnostic.
        string stubbornRoot=Path.Combine(output,"stubborn-worker");Directory.CreateDirectory(stubbornRoot);
        File.WriteAllLines(Path.Combine(stubbornRoot,"desktop_bridge.py"),new[]{
            "import json,sys,time",
            "hello=json.loads(sys.stdin.readline())",
            "print(json.dumps(dict(version=1,id=hello['id'],ok=True,kind='hello',result=dict(transport='stdio-jsonl'))),flush=True)",
            "time.sleep(120)"});
        var stubborn=new BridgeClient(stubbornRoot,App.Python,Array.Empty<string>());
        bool stubbornReported=false;long stubbornStart=Environment.TickCount64;
        try{await stubborn.ConnectAsync();await stubborn.DisposeAsync();}
        catch(IOException){stubbornReported=true;}
        long stubbornElapsed=Environment.TickCount64-stubbornStart;
        Require(stubbornReported,"a worker that ignored quit was not reported as a cleanup failure");
        Require(stubbornElapsed<=(BridgeClient.QuitSeconds+BridgeClient.ExitSeconds+5)*1000L,
                "worker that ignored quit blocked exit for "+stubbornElapsed+"ms");
        Require(File.ReadAllText(stubborn.LogPath).Contains("[exit]"),"bounded worker exit left no diagnostic");
        checks.Add("worker that ignores quit is ended by handle inside the bounded exit window and logged");
        // The worker can be gone while a grandchild still holds the inherited stderr
        // pipe; waiting for that pipe EOF used to keep the window alive forever.
        string inheritedRoot=Path.Combine(output,"inherited-stderr-worker");Directory.CreateDirectory(inheritedRoot);
        File.WriteAllLines(Path.Combine(inheritedRoot,"desktop_bridge.py"),new[]{
            "import json,subprocess,sys",
            "hello=json.loads(sys.stdin.readline())",
            "print(json.dumps(dict(version=1,id=hello['id'],ok=True,kind='hello',result=dict(transport='stdio-jsonl'))),flush=True)",
            "quit=json.loads(sys.stdin.readline())",
            "print(json.dumps(dict(version=1,id=quit['id'],ok=True,kind='bye')),flush=True)",
            "subprocess.Popen([sys.executable,'-c','import time; time.sleep(6)'],close_fds=False)",
            "raise SystemExit(0)"});
        var inherited=new BridgeClient(inheritedRoot,App.Python,Array.Empty<string>());
        long inheritedStart=Environment.TickCount64;
        try{await inherited.ConnectAsync();await inherited.DisposeAsync();}catch(IOException){}// pipe EOF is irrelevant to exit
        long inheritedElapsed=Environment.TickCount64-inheritedStart;
        Require(inheritedElapsed<3000,"inherited stderr pipe delayed exit by "+inheritedElapsed+"ms");
        checks.Add("exit follows the worker process, not EOF on a pipe held by a surviving grandchild");
        commands++;lastResponse=System.Diagnostics.Stopwatch.GetTimestamp()-3*System.Diagnostics.Stopwatch.Frequency;
        await Poll();Require(Status.Text=="统计响应慢 · 数据未更新" && StatusLight.Fill == StatusRed,
            $"stalled worker displayed {Status.Text} ({StatusLight.Fill}), last snapshot {State.Text("status")}");commands--;
        checks.Add("UI freshness deadline marks stalled worker responses stale without zeroing data");
        await Command("snapshot");
        string id=Panels.Keys.First();
        // History is a pull cache owned by Python. Entering the page must re-read it,
        // and an archive committed while the page stays open must arrive through the
        // normal snapshot stream. Both use a real BattleRecord on disk, not a stub.
        string stateDirectory=App.BridgeArguments[App.BridgeArguments.IndexOf("--state-dir")+1];
        string fixturePath=App.BridgeArguments[App.BridgeArguments.IndexOf("--fixture")+1];
        string phase=Path.GetFileName(output.TrimEnd(Path.DirectorySeparatorChar));
        string entryBattle="ark-23-entry-"+phase;
        string entryStage="ARK23-ENTRY-"+phase;
        WriteArchive(stateDirectory,entryBattle,entryStage+" · 合成验收");
        await Navigate("history");
        Require(State.Get("history").Items().Any(x=>x.Text("battle_id")==entryBattle),
                "entering history did not re-read an archive written while running");
        Require(HistoryList.Items.Cast<HistoryItem>().Any(x=>x.Id==entryBattle),
                "new archive missing from the rendered history list after page entry");
        Require(HistoryPage.Visibility==Visibility.Visible,"history page entry did not show the page");
        checks.Add("history page entry re-reads archives without pressing 刷新");
        string previousHistory=State.Get("history_selected").Text("battle_id");
        await Command("history_select",new(){["battle_id"]=entryBattle});
        var frozenHistory=State.Get("history_selected").Clone();
        await Command("history_select",new(){["battle_id"]=previousHistory});
        Require(frozenHistory.Text("battle_id")==entryBattle &&
                frozenHistory.Get("record").ValueKind==JsonValueKind.Undefined,
                "history selection did not carry a compact view for the selected battle");
        string exportPath=Path.Combine(output,"frozen-history.json");
        await ExportHistory(frozenHistory,"json",exportPath);
        using(var exported=JsonDocument.Parse(File.ReadAllBytes(exportPath)))
            Require(exported.RootElement.Text("battle_id")==entryBattle &&
                    exported.RootElement.Get("statistics").Get("rows").ValueKind==JsonValueKind.Object,
                    "JSON export used the current selection instead of the frozen archive");
        string eventStatus=frozenHistory.Text("event_status");
        Require(eventStatus.Length>0 && HasText(Screenshot.StatisticsDocument(frozenHistory,Theme.Key),"事件："+eventStatus),
                "ranking PNG lost the selected archive's event status");
        var babelRanking=Screenshot.StatisticsDocument(frozenHistory,Theme.Babel);
        Require(FindAutomationElement(babelRanking,"ExportRank") is TextBlock rank && rank.Text=="1",
                "ranking PNG did not number the first history row as 1");
        byte[] frozenPng=Screenshot.Statistics(frozenHistory,Theme.Key);
        string pngPath=Path.Combine(output,"frozen-history.png");
        await ExportHistory(frozenHistory,"png",pngPath,frozenPng);
        Require(File.ReadAllBytes(pngPath).SequenceEqual(frozenPng),
                "PNG export changed the frozen ranking");
        checks.Add("compact history selection exports the frozen archive after navigation");
        workerUnavailable=true;
        RefreshHistoryAvailability();
        try
        {
            HistoryList.SelectedItem=HistoryList.Items.Cast<HistoryItem>().Single(item=>item.Id==entryBattle);
            Require(State.Get("history_selected").Text("battle_id")==previousHistory && HistorySelectionId==entryBattle &&
                    HistoryPanel.IsVisible && HistorySummary.Text.Contains("ARK23-ENTRY") && !ExportJson.IsEnabled,
                    "history cache did not display the locally selected record during a connection failure");
            string cachedOwner=HistoryPanel.View.Get("entries").Items().First().Text("owner_id");
            HistoryPanel.PinRequested?.Invoke(cachedOwner);
            Require(HistoryInspector.Owner==cachedOwner,"cached history could not inspect an operator");
            string unloaded=HistoryList.Items.Cast<HistoryItem>().First(item=>!historyViews.ContainsKey(item.Id)).Id;
            HistoryList.SelectedItem=HistoryList.Items.Cast<HistoryItem>().Single(item=>item.Id==unloaded);
            Require(HistorySummary.Text.Contains("详情尚未载入") && !HistoryPanel.IsVisible &&
                    !ExportJson.IsEnabled && !ExportPng.IsEnabled,
                    "uncached history showed details or export from a different record");
            Search.Text=entryStage;
            Require(HistoryList.Items.Cast<HistoryItem>().Select(item=>item.Id).SequenceEqual(new[]{entryBattle}),
                    "history search did not work with cached metadata");
            HistoryList.SelectedItem=HistoryList.Items[0];
            Require(HistorySelectionId==entryBattle && HistoryPanel.IsVisible,
                    "cached history did not return to a loaded record after search");
        }
        finally
        {
            Search.Text="";
            workerUnavailable=false;
            await SyncCachedHistorySelection();
            await Command("history_select",new(){["battle_id"]=previousHistory});
        }
        checks.Add("during bridge downtime cached history supports search, selection and operator inspection without stale exports");
        var historyBeforeRapidSelection=State.Clone();
        HistoryList.SelectedItem=HistoryList.Items.Cast<HistoryItem>().Single(item=>item.Id==entryBattle);
        HistoryList.SelectedItem=HistoryList.Items.Cast<HistoryItem>().Single(item=>item.Id==previousHistory);
        ApplyState(historyBeforeRapidSelection);
        Require(HistorySelectionId==previousHistory,
                "an older snapshot overrode the latest history selection while its first command was in flight");
        long rapidSelectionDeadline=Environment.TickCount64+4000;
        while((historySelectionInFlight is not null || cachedHistorySelection is not null) &&
              Environment.TickCount64<rapidSelectionDeadline)
            await Task.Delay(10);
        Require(State.Get("history_selected").Text("battle_id")==previousHistory &&
                HistoryList.SelectedItem is HistoryItem rapidSelection && rapidSelection.Id==previousHistory &&
                historySelectionInFlight is null && cachedHistorySelection is null,
                "rapid history selection did not end on the latest selected record");
        checks.Add("rapid history selections keep the latest selection across an older in-flight worker reply");
        string archiveBattle="ark-23-archive-"+phase;
        string recordPath=Path.Combine(output,"archive-record.json");
        File.WriteAllText(recordPath,ArchiveJson(stateDirectory,archiveBattle,"ARK23-ARCHIVE · 合成验收"),new System.Text.UTF8Encoding(false));
        string triggerPath=Path.Combine(output,"archive-trigger");
        if(File.Exists(triggerPath))File.Delete(triggerPath);
        string workerRoot=Path.Combine(output,"archive-worker");Directory.CreateDirectory(workerRoot);
        File.WriteAllLines(Path.Combine(workerRoot,"desktop_bridge.py"),new[]{
            "import json,queue,sys,threading,time",
            "from pathlib import Path",
            "args=sys.argv[1:]",
            "def opt(name):return args[args.index(name)+1]",
            "sys.path.insert(0,opt('--repo'))",
            "from desktop_bridge import DesktopState,serve",
            "from battle_history import BattleHistory,BattleRecord",
            "state=DesktopState(Path(opt('--state-dir')))",
            "state.accept('sample',json.loads(Path(opt('--fixture')).read_text('utf-8')))",
            "class Worker:",
            "    def __init__(self):self.events=queue.Queue()",
            "    def close(self):pass",
            "    def request(self,*a):pass",
            "worker=Worker()",
            "def watch():",
            "    trigger=Path(opt('--trigger'))",
            "    while not trigger.exists():time.sleep(.05)",
            "    history=BattleHistory(Path(opt('--state-dir'))/'history')",
            "    history.save(BattleRecord.from_dict(json.loads(Path(opt('--record')).read_text('utf-8'))))",
            "    worker.events.put(('history',None))",
            "threading.Thread(target=watch,daemon=True).start()",
            "serve(sys.stdin,sys.stdout,state,worker)"},new System.Text.UTF8Encoding(false));
        var archiveWorker=new BridgeClient(workerRoot,App.Python,new[]{"--state-dir",stateDirectory,"--fixture",fixturePath,"--repo",App.Root,"--record",recordPath,"--trigger",triggerPath});
        var liveBridge=bridge;
        try
        {
            await archiveWorker.ConnectAsync();
            bridge=archiveWorker;await Poll();
            Require(State.Get("history").Items().All(x=>x.Text("battle_id")!=archiveBattle),"archive visible before the worker committed it");
            Search.Text="合成验收";await Settle();
            string heldSelection=State.Get("history_selected").Text("battle_id");
            Require(heldSelection.Length>0,"history list had no selected record to preserve");
            string heldSummary=HistorySummary.Text;
            File.WriteAllText(triggerPath,"archive",new System.Text.UTF8Encoding(false));
            long deadline=Environment.TickCount64+8000;
            while(State.Get("history").Items().All(x=>x.Text("battle_id")!=archiveBattle) && Environment.TickCount64<deadline)
            {await Poll();await Task.Delay(100);}
            Require(State.Get("history").Items().Any(x=>x.Text("battle_id")==archiveBattle),
                    "archived battle never reached the open history page");
            Require(HistoryList.Items.Cast<HistoryItem>().Any(x=>x.Id==archiveBattle),"archived battle missing from the rendered list");
            Require(HistoryList.SelectedItem is HistoryItem held && held.Id==heldSelection,"automatic refresh dropped the list selection");
            Require(State.Get("history_selected").Text("battle_id")==heldSelection,"automatic refresh replaced the selected detail");
            Require(HistorySummary.Text==heldSummary,"automatic refresh replaced the detail summary");
            Require(Search.Text=="合成验收","automatic refresh discarded the search filter");
            checks.Add("archived battle reaches an open history page without 刷新, keeping selection and filter");
        }
        finally
        {
            bridge=liveBridge;
            try{await archiveWorker.DisposeAsync();}catch(IOException){}
            await Poll();
            Search.Text="";await Settle();
        }
        if(Panels.Count==1)
        {
            await Command("panel_add");string second=Panels.Keys.Last();
            await Command("panel_update",new(){["config"]=new{panel_id=second,category="healing",ranking="total",rate_basis="recent_5s"}});
        }
        var archive=State.Get("history").Items().FirstOrDefault(x=>x.Text("search").Contains("level_main_01-07"));
        if(archive.ValueKind==JsonValueKind.Object)await Command("history_select",new(){["battle_id"]=archive.Text("battle_id")});
        if(archive.ValueKind==JsonValueKind.Object)
        {
            // 历史记录不得事后补零；必须注明该局事件未覆盖及恢复入口。
            await Command("history_config",new(){["config"]=new{category="damage",ranking="total",rate_basis="engagement"}});
            Require(HistoryPanel.View.Text("rate_reason").Contains("该局"),"history record without events has no reason");
            Require(HistoryPanel.View.Text("rate_action").Length>0,"history record has no recovery entry");
            Require(HistoryPanel.View.Get("entries").Items().All(e=>!e.Text("rate_text").StartsWith("0") || e.Text("rate_state")=="value"),"history backfilled engagement zero");
            checks.Add("history record explains missing event coverage and is not zero-filled");
            await Command("history_config",new(){["config"]=new{category="damage",ranking="total",rate_basis="recent_5s"}});
        }
        var source=Panels[id].View.Get("source");string owner=source.EnumerateObject().First().Name;
        VerifySkillSplitContract(Panels[id].View,owner);
        checks.Add("canonical skill / non-skill split reaches the operator detail reading");
        activePanel=id;LiveInspector.Pin(owner,Panels[id].View);
        await Navigate("live");await Settle();
        // The right-hand inspector must consume the same effective/overkill
        // switch as the panel, including composition, engagement DPS and the
        // skill split. The synthetic rows carry both datasets.
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",
            ranking="total",rate_basis="recent_5s",effective_only=true}});
        await Settle();
        Require(Panels[id].View.Get("config").Bool("effective_only"),"effective switch did not reach the panel view");
        Require(HasText(LiveInspector,"技能覆盖率"),"inspector did not render skill coverage");
        if (LiveInspector.CompactReference)
        {
            var skillRing=FindOperatorRatio("SkillShare");
            Require(HasText(skillRing,"技能期有效伤害占比") && HasText(skillRing,"37%") &&
                    skillRing.ToolTip is ToolTip {Content:TextBlock skillTip} &&
                    skillTip.Text.Contains("技能期有效伤害 ÷",StringComparison.Ordinal),
                    "skill-period ring did not switch to effective data");
        }
        else Require(HasText(LiveInspector,"技能有效伤害"),"inspector did not switch skill split to effective data");
        var effectiveView = Panels[id].View;
        var partialView = System.Text.Json.Nodes.JsonNode.Parse(effectiveView.GetRawText())!;
        var partialSplit = partialView["details_by_owner"]![owner]!;
        partialSplit["readings"]!["skill_split"]=VerificationReading("verify_skill_partial","skill_split");
        LiveInspector.Update(JsonSerializer.SerializeToElement(partialView));
        if (LiveInspector.CompactReference)
        {
            var skillRing=FindOperatorRatio("SkillShare");
            Require(HasText(skillRing,"已观察技能期有效伤害占比") && HasText(skillRing,"25%") &&
                    skillRing.ToolTip is ToolTip {Content:TextBlock partialTip} &&
                    partialTip.Text.Contains("技能窗口未覆盖全部伤害事件",StringComparison.Ordinal),
                    "partial effective skill share lost its observed ratio or coverage reason");
        }
        else Require(HasText(LiveInspector,"已观察技能有效伤害") &&
                     HasText(LiveInspector,"技能窗口未覆盖全部伤害事件"),
                     "full inspector did not label the observed effective skill share");
        LiveInspector.Update(effectiveView);
        checks.Add("incomplete skill damage displays an observed share with the coverage reason");
        Screenshot.Window(this,Path.Combine(output,"effective-inspector.png"));
        LastUiError="";
        Panels[id].EffectiveOnly.IsChecked=true;
        Panels[id].EffectiveOnly.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
        for(int wait=0;wait<40&&commands>0;wait++) await Task.Delay(50);
        await Settle();
        Require(LastUiError.Length==0,"effective click crashed the UI: "+LastUiError);
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",
            ranking="total",rate_basis="recent_5s",effective_only=false}});
        await Settle();
        if (LiveInspector.CompactReference)
        {
            var skillRing=FindOperatorRatio("SkillShare");
            Require(HasText(skillRing,"技能期伤害占比") && HasText(skillRing,"42%") &&
                    !HasText(skillRing,"技能期有效伤害占比"),
                    "skill-period ring did not restore total damage");
        }
        else Require(HasText(LiveInspector,"技能伤害") && !HasText(LiveInspector,"技能有效伤害"),
                "inspector did not restore total skill split");
        var priorView = Panels[id].View;
        var unranked = System.Text.Json.Nodes.JsonNode.Parse(priorView.GetRawText())!;
        var rankedRows = unranked["entries"]!.AsArray();
        for (int index = rankedRows.Count - 1; index >= 0; index--)
            if (rankedRows[index]!["owner_id"]!.GetValue<string>() == owner) rankedRows.RemoveAt(index);
        using (var unrankedDoc = JsonDocument.Parse(unranked.ToJsonString()))
            LiveInspector.Update(unrankedDoc.RootElement);
        Require(LiveInspector.Owner == owner && HasText(LiveInspector,"技能覆盖率"),
            "pinned operator lost detail after leaving the ranking");
        LiveInspector.Update(priorView);
        checks.Add("effective switch drives inspector composition, engagement rates and skill split");
        OpenHud(id);
        var originalHud=Huds[id];
        await VerifyHudLayoutEditor(id,output);
        originalHud.SetLocked(false);originalHud.SetOpacity(.83);
        checks.Add("HUD layout editor previews and validates scale; physical corner drag uniformly scales and persists the HUD");
        checks.Add("ranking footer locks, selects and restores a fully transparent HUD without affecting other HUDs");
        await Settle();
        VerifyShareScope(id,originalHud);
        await VerifyBossScope(id,originalHud);
        await VerifyHudRows(originalHud,output);
        checks.Add("HUD typography, one/four/five rows auto-fit, sixth row scroll and monitor work area");
        checks.Add("share scope reaches live, history, HUD, details and ranking PNG with legacy fallback");
        checks.Add("boss filter reaches worker, ranking, details, HUD and history without using whole-battle values");
        Require(originalHud.Panel.Heading.Text=="溢出总伤·近5秒DPS","HUD title lost the initial rank and rate basis");
        string ranks=string.Join("|",Panels[id].View.Get("entries").Items().Select(e=>e.Text("owner_id")+e.Text("value")+e.Text("bar_ratio")+e.Text("share")));
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",ranking="total",rate_basis="engagement"}});
        Require(ranks==string.Join("|",Panels[id].View.Get("entries").Items().Select(e=>e.Text("owner_id")+e.Text("value")+e.Text("bar_ratio")+e.Text("share"))),"rate changed ranking / bars / shares");
        Require(originalHud.Panel.Heading.Text=="溢出总伤·接敌DPS","open HUD missed the new rate basis");
        checks.Add("rate basis does not change ranks, bars or shares");
        // 事件不可用时，接敌列必须给出原因与恢复入口，不能显示为空白或 0。
        await RunRateNoticeChecks(id);
        checks.Add("engagement without events shows reason + retry/settings entry, no zero substitute");
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",ranking="total",rate_basis="recent_5s"}});
        Require(Panels[id].RateNotice.Visibility==Visibility.Collapsed,"five-second switch did not clear engagement notice");
        checks.Add("switching back to five-second rate clears the unavailable notice");
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",ranking="total",rate_basis="full_cycle"}});
        Require(Panels[id].View.Text("rate_label")=="全周期DPS","full-cycle label missing");
        Require(Panels[id].View.Get("entries").Items().Any(e=>e.Text("rate_state")=="value" && e.Text("rate_text").EndsWith("/s")),"full-cycle did not expose a numeric DPS");
        checks.Add("full-cycle DPS uses observed presence time and renders /s");
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",ranking="dps",rate_basis="full_cycle"}});
        var dpsEntries=Panels[id].View.Get("entries").Items().ToArray();
        Require(dpsEntries.Length>0 && dpsEntries.All(e=>e.Text("rate_state")=="value"),"DPS ranking does not use the selected algorithm");
        Require(dpsEntries.Zip(dpsEntries.Skip(1)).All(pair=>pair.First.Number("value")>=pair.Second.Number("value")),"DPS ranking is not sorted by rate");
        Require(originalHud.Panel.Heading.Text=="溢出总伤·按全周期DPS","open HUD missed the DPS sorting basis");
        checks.Add("DPS ranking follows the selected full-cycle algorithm");
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",ranking="total",rate_basis="recent_5s",effective_only=true}});
        Require(originalHud.Panel.Heading.Text=="有效伤害·近5秒DPS","open HUD missed the effective damage selection");
        checks.Add("open HUD title follows the damage selection, ranking basis and DPS window");
        await Command("panel_update",new(){["config"]=new{panel_id=id,category="damage",ranking="total",rate_basis="recent_5s"}});
        string placementBeforeTheme=JsonSerializer.Serialize(originalHud.Placement());
        IntPtr handleBeforeTheme=Native.Handle(originalHud);
        Require(Skin.Items.OfType<ComboBoxItem>().Select(item => item.Tag).SequenceEqual(Theme.Keys),
            "the theme picker did not match the supported themes");
        foreach(string theme in Theme.Keys)
        {
            await Command("theme",new(){["theme"]=theme});await Settle();
            await Navigate("live");await Settle();
            Require(ReferenceEquals(originalHud,Huds[id]) && Native.Handle(originalHud)==handleBeforeTheme,"theme recreated HUD");
            Require(!HasVisibleScrollbar(originalHud), "HUD displayed a scrollbar");
            var hudPanel = originalHud.Panel;
            Require(Theme.Key==theme && (Skin.SelectedItem as ComboBoxItem)?.Tag as string==theme &&
                hudPanel.View.Get("entries").GetRawText()==Panels[id].View.Get("entries").GetRawText(),
                "theme switch did not reach the picker and linked HUD");
            var titleRegion = hudPanel.TitleRegion;
            Require(hudPanel.PanelFrame.Margin == new Thickness() &&
                    hudPanel.PanelFrame.BorderThickness == new Thickness() &&
                    titleRegion.ActualWidth*originalHud.DisplayScale >= originalHud.ActualWidth - 2,
                    "HUD does not fill its window or retains the extra frame");
            bool loneTrail=Theme.IsLoneTrail;
            Require(originalHud.IsTitleDragSource(titleRegion.InputHitTest(new Point(2,2)) as DependencyObject) &&
                    originalHud.IsTitleDragSource(titleRegion.InputHitTest(new Point(titleRegion.ActualWidth*.68,
                        titleRegion.ActualHeight/2)) as DependencyObject) &&
                    !originalHud.IsTitleDragSource(hudPanel.HudClose) &&
                    hudPanel.LoneTrailHudMark.IsVisible==loneTrail && hudPanel.LoneTrailHudBackdrop.IsVisible==loneTrail &&
                    hudPanel.LoneTrailHudChevrons.IsVisible==loneTrail &&
                    !hudPanel.LoneTrailHudBackdrop.IsHitTestVisible && !hudPanel.LoneTrailHudChevrons.IsHitTestVisible &&
                    hudPanel.PeopleHudArtwork.IsVisible==Theme.IsPeople &&
                    (!Theme.IsPeople || hudPanel.PeopleHudArtwork.Source!=null) && !hudPanel.PeopleHudArtwork.IsHitTestVisible &&
                    hudPanel.BabelHudMark.IsVisible==Theme.IsBabel && hudPanel.BabelHudRule.IsVisible==Theme.IsBabel &&
                    (!Theme.IsBabel || hudPanel.BabelHudMark.Data!=null &&
                        Equals(titleRegion.Background,Theme.Resource("Console")) && hudPanel.PanelFrame.CornerRadius==new CornerRadius(0)) &&
                    !hudPanel.BabelHudMark.IsHitTestVisible && !hudPanel.BabelHudRule.IsHitTestVisible,
                    "HUD drag surface, close hit target, or theme artwork did not render");
            Require(JsonSerializer.Serialize(originalHud.Placement())==placementBeforeTheme,"theme changed HUD placement / opacity / lock");
            await Navigate("enemies");await Settle();
            Require(EnemyList.Items.Count==3,"enemy list did not render entered enemies");
            Require(EnemyTotalHp.Text.Contains("26000"),"enemy total HP did not render");
            Require(EnemyOurDamageLabel.Text=="我方对敌扣血" && EnemyOurDamage.Text=="≥ 18700" &&
                !EnemyChart.Points[^1].DamageComplete,"scoped damage lower bound did not render");
            Require(EnemyStatusHint.Text.Contains("离场时尚余 600 HP（1 个实例）"),
                "HP remaining at enemy departure did not render");
            Require(EnemyStatusHint.Text.Contains("已观察敌方回血 400 HP") &&
                EnemyStatusHint.Text.Contains("含回血累计可承受量 ≥ 26400 HP"),
                "enemy recovery and damage capacity did not render");
            if (State.Get("enemy").Get("non_team_native_damage").TryNumber() > 0)
                Require(EnemyStatusHint.Text.Contains("其他来源原生伤害 500"),"non-team damage basis did not render");
            Require(!EnemyEmpty.IsVisible,"enemy empty state shown with entered enemies");
            Screenshot.Window(this,Path.Combine(output,theme+"-enemies.png"));
            await Navigate("live");await Settle();
            Screenshot.Window(this,Path.Combine(output,theme+"-main.png"));Screenshot.Window(originalHud,Path.Combine(output,theme+"-hud.png"));
            if (loneTrail) await VerifyLoneTrailShell(Panels[id], output, checks);            var selected=State.Get("history_selected");
            if(selected.ValueKind==JsonValueKind.Object)
            {
                await Navigate("history");
                var selectedView = selected.Get("view");
                HistoryInspector.Pin(selectedView.Get("source").EnumerateObject().First().Name, selectedView);
                await Settle();
                Screenshot.Window(this,Path.Combine(output,theme+"-history.png"));
                File.WriteAllBytes(Path.Combine(output,theme+"-ranking.png"),Screenshot.Statistics(selected,theme));
                string selectedId=selected.Text("battle_id");Search.Text="no-such-record";
                Search.SelectAll();
                Require(Search.SelectionLength == Search.Text.Length, "history search text could not be selected");
                VerifyTextBoxSelection(Search);
                await Command("history_refresh");
                Require(State.Get("history_selected").Text("battle_id")==selectedId,"filter/refresh replaced selected history");Search.Text="";
                checks.Add(theme+" frozen selected history survives search and refresh");
                checks.Add(theme+" history search text selection remains readable");
            }
            await Navigate("settings");await Settle();
            VerifyTextBoxSelection(AdbPath);
            checks.Add(theme+" connection settings text selection remains readable");
            Require(SettingsPage.VerticalScrollBarVisibility == ScrollBarVisibility.Auto &&
                SettingsPage.HorizontalScrollBarVisibility == ScrollBarVisibility.Disabled &&
                SettingsPage.ScrollableWidth <= 1, "settings scrolling policy or horizontal layout is invalid");
            Require(SettingsPage.ComputedVerticalScrollBarVisibility ==
                (SettingsPage.ScrollableHeight > 0 ? Visibility.Visible : Visibility.Collapsed),
                "settings vertical scrollbar does not reflect content overflow");
            SettingsPage.ScrollToEnd();await Settle();
            Require(SettingsPage.VerticalOffset >= SettingsPage.ScrollableHeight - 1,
                "settings lower sections cannot be reached");
            SettingsPage.ScrollToTop();await Settle();
            Screenshot.Window(this,Path.Combine(output,theme+"-settings.png"));await Navigate("live");
            checks.Add(theme+" theme switch keeps HUD HWND, values and source");
        }
        await Navigate("settings");
        await Command("number_units", new() { ["number_units"] = "chinese" });
        Require(NumberUnits.SelectedIndex == 1 && Json.CompactAmount(1_000_000) == "100万" &&
                Json.CompactAmount(120_000_000) == "1.2亿" &&
                Panels[id].View.Get("entries").Items().Any(row => row.Text("display_value").Contains("万")) &&
                originalHud.Panel.View.Get("entries").GetRawText() == Panels[id].View.Get("entries").GetRawText(),
                "Chinese display units did not reach the settings, chart formatter, live panel and HUD");
        Screenshot.Window(this, Path.Combine(output, "number-units-settings.png"));
        await Command("number_units", new() { ["number_units"] = "western" });
        Require(NumberUnits.SelectedIndex == 0 && Json.CompactAmount(1150) == "1.2K" &&
                Json.CompactAmount(1_000_000) == "1M" &&
                Panels[id].View.Get("entries").Items().Any(row => row.Text("display_value").Contains("K")),
                "western display units did not restore without restarting");
        checks.Add("global number units switch updates live ranking, chart labels and existing HUD");
        await VerifyLoneTrailLayout(output,checks);
        await SavePlacement();string normal=State.Get("layout").Get("gui").GetRawText();
        WindowState=WindowState.Minimized;await Settle();await SavePlacement();
        Require(State.Get("layout").Get("gui").GetRawText()==normal,"minimized HWND overwrote normal GUI rectangle");ShowGui();await Settle();
        checks.Add("minimized GUI preserves last normal physical geometry");
        string selectedHistory=State.Get("history_selected").Text("battle_id");
        var next=System.Text.Json.Nodes.JsonNode.Parse(State.GetRawText())!;
        next["battle_id"]="synthetic-next-battle";
        next["panels"]![0]!["entries"]![0]!["value"]=98765;
        using(var nextDoc=JsonDocument.Parse(next.ToJsonString()))ApplyState(nextDoc.RootElement.Clone());
        Require(originalHud.Panel.View.Get("entries").Items().First().Number("value")==98765,"HUD did not follow next live snapshot");
        Require(State.Get("history_selected").Text("battle_id")==selectedHistory,"live battle change replaced history selection");
        checks.Add("explicit synthetic next-battle snapshot updates native HUD, preserves viewed history");
        await Command("snapshot");activePanel=id;LiveInspector.Pin(owner,Panels[id].View);
        await Command("panel_duplicate",new(){["panel_id"]=id});string temporaryId=Panels.Keys.Last();
        OpenHud(temporaryId);Huds[temporaryId].Close();Require(!Huds.ContainsKey(temporaryId) && Panels.ContainsKey(temporaryId),"HUD close deleted its source");
        OpenHud(temporaryId);await Command("panel_delete",new(){["panel_id"]=temporaryId});
        Require(!Huds.ContainsKey(temporaryId) && !Panels.ContainsKey(temporaryId) && Huds.ContainsKey(id),"source deletion did not isolate HUD lifecycle");
        checks.Add("closing HUD leaves source; source deletion closes only linked HUD");
        originalHud.SetLocked(false);var bounds=Native.Bounds(originalHud);
        int hudClicks=0,underClicks=0;
        var under=new Window{Title="ArkDPS private click underlay — NOT MuMu",Width=originalHud.ActualWidth+30,Height=originalHud.ActualHeight+30,Left=originalHud.Left,Top=originalHud.Top,Topmost=true,Background=System.Windows.Media.Brushes.DarkSlateGray};
        under.PreviewMouseDown+=(_,_)=>underClicks++;
        originalHud.PreviewMouseDown+=(_,_)=>hudClicks++;
        GetCursorPos(out var pointer);
        try
        {
            originalHud.Topmost=false;under.Show();under.Activate();originalHud.Topmost=true;originalHud.Activate();await Settle();
            bounds=Native.Bounds(originalHud);int x=bounds[0]+90,y=bounds[1]+Math.Min(130,bounds[3]-14);
            Require(GetAncestor(WindowFromPoint(new PointNative{X=x,Y=y}),2)==Native.Handle(originalHud),"unlocked HUD does not own test point");
            Click(x,y);await WaitForClick(()=>hudClicks>0 || underClicks>0);
            Require(hudClicks==1 && underClicks==0,"unlocked HUD input route");
            originalHud.SetLocked(true);await Settle();
            Require(GetAncestor(WindowFromPoint(new PointNative{X=x,Y=y}),2)==Native.Handle(under),"locked HUD point is not private underlay; no click sent");
            Click(x,y);await WaitForClick(()=>underClicks>0 || hudClicks>1);
            Require(underClicks==1 && hudClicks==1,"locked HUD did not pass input to private underlay");
            originalHud.SetLocked(false);await Settle();
            Require(GetAncestor(WindowFromPoint(new PointNative{X=x,Y=y}),2)==Native.Handle(originalHud),
                "unlocked HUD did not reclaim the private test point");
            Click(x,y);await WaitForClick(()=>hudClicks>1 || underClicks>1);
            Require(hudClicks==2 && underClicks==1,"unlocked input not restored");
            originalHud.SetOpacity(0);
            await Settle();
            Require(!originalHud.Locked && GetAncestor(WindowFromPoint(new PointNative{X=x,Y=y}),2)==Native.Handle(under),
                    "fully transparent unlocked HUD intercepted input");
            originalHud.SetOpacity(.83);
            await Settle();
            await WaitForClick(()=>GetAncestor(WindowFromPoint(new PointNative{X=x,Y=y}),2)==Native.Handle(originalHud));
            Require(GetAncestor(WindowFromPoint(new PointNative{X=x,Y=y}),2)==Native.Handle(originalHud),
                    "restoring opacity did not restore unlocked HUD input");
            checks.Add("Win32 SendInput: HUD -> private underlay -> HUD (NOT game certification)");
        }
        finally{under.Close();SetCursorPos(pointer.X,pointer.Y);}
        string trayEvidence="physical tray double-click NOT VERIFIED";
        if(tray!=null)
        {
            var flags=BindingFlags.Instance|BindingFlags.NonPublic;
            var idField=typeof(System.Windows.Forms.NotifyIcon).GetField("_id",flags);
            var windowField=typeof(System.Windows.Forms.NotifyIcon).GetField("_window",flags);
            if(idField!=null && windowField?.GetValue(tray) is System.Windows.Forms.NativeWindow trayWindow)
            {
                var identifier=new IconId{Size=(uint)Marshal.SizeOf<IconId>(),Window=trayWindow.Handle,Id=Convert.ToUInt32(idField.GetValue(tray))};
                if(Shell_NotifyIconGetRect(ref identifier,out var rect)==0 && rect.Right>rect.Left)
                {
                    GetCursorPos(out pointer);Hide();
                    try
                    {
                        int x=(rect.Left+rect.Right)/2,y=(rect.Top+rect.Bottom)/2;
                        Click(x,y);await Task.Delay(80);Click(x,y);await Task.Delay(350);
                        if(IsVisible)trayEvidence="physical native tray icon double-click restored WPF main window";
                    }
                    finally{ShowGui();SetCursorPos(pointer.X,pointer.Y);}
                }
            }
        }
        checks.Add(trayEvidence);
        await Command("theme",new(){["theme"]=Theme.Babel});originalHud.SetOpacity(.83);originalHud.SetLocked(true);await SavePlacement();
        poll.Stop();save.Stop();
        while(polling || commands>0) await Task.Delay(10);
        var retained=State;
        await bridge!.DisposeAsync();
        var failedWorker=new BridgeClient(fakeRoot,App.Python,Array.Empty<string>());
        bridge=failedWorker;
        await failedWorker.ConnectAsync();
        await Poll();
        Require(workerUnavailable && recoveryTask is { IsCompleted:false } &&
                JsonElement.DeepEquals(State,retained) && Huds[id]==originalHud,
            "a dead worker discarded cached statistics or the HUD");
        await recoveryTask!;
        Require(!workerUnavailable && bridge!=failedWorker && bridge is {CanSend:true} &&
                poll.IsEnabled && Huds[id]==originalHud &&
                State.Get("history_selected").Text("battle_id")==retained.Get("history_selected").Text("battle_id"),
            "automatic worker reconnect did not restore the archive and the original HUD in place");
        var restoredBattle=State;
        var retainedPanel=Panels[id];
        var retainedView=retainedPanel.View;
        var retainedEnemyPoints=EnemyChart.Points.ToArray();
        string retainedDamage=TotalDamage.Text, retainedBattleId=DisplayedBattleId;
        Require(retainedBattleId.Length>0 && retainedDamage!="—" && retainedView.Get("entries").Items().Any(),
            "waiting fallback test lacks a meaningful previous battle");
        var waiting=System.Text.Json.Nodes.JsonNode.Parse(restoredBattle.GetRawText())!;
        waiting["battle_id"]=null;
        waiting["status"]="waiting";
        waiting["live_analysis"]=null;
        waiting["totals"]=new System.Text.Json.Nodes.JsonObject();
        waiting["enemy"]=new System.Text.Json.Nodes.JsonObject();
        waiting["panels"]=new System.Text.Json.Nodes.JsonArray();
        retainBattleSnapshot=true; // A replacement worker may reconnect before its first battle.
        ApplyFixture(waiting);
        Require(ShowingPreviousBattle && State.Text("battle_id").Length==0 &&
                Status.Text.StartsWith("上次数据",StringComparison.Ordinal) && DisplayedBattleId==retainedBattleId &&
                TotalDamage.Text==retainedDamage && Panels[id]==retainedPanel &&
                JsonElement.DeepEquals(retainedPanel.View,retainedView) && Huds[id]==originalHud &&
                EnemyChart.Points.SequenceEqual(retainedEnemyPoints) && !AddPanelButton.IsEnabled &&
                !retainedPanel.Category.IsEnabled && EnemyStatusText.Text.Contains("上次快照"),
            "an empty post-recovery snapshot erased or mislabelled the last battle");
        var nextBattle=System.Text.Json.Nodes.JsonNode.Parse(restoredBattle.GetRawText())!;
        nextBattle["battle_id"]="verification-next-recovery-battle";
        ApplyFixture(nextBattle);
        Require(!ShowingPreviousBattle && !retainBattleSnapshot && DisplayedBattleId=="verification-next-recovery-battle" &&
                AddPanelButton.IsEnabled && retainedPanel.Category.IsEnabled && Huds[id]==originalHud,
            "the first new battle did not replace the read-only recovery snapshot");
        ApplyState(restoredBattle);
        Require(await SaveHudLayout(id,HudLayout.Default with {Scale=.8}),"HUD scale restart setup did not save");
        await Settle();
        await SavePlacement();
        checks.Add("worker transport failure keeps cached statistics and automatically replaces only the worker");
        checks.Add("reconnected worker in the lobby keeps the last battle visible until a new sample arrives");
        var disk=JsonDocument.Parse(File.ReadAllText(Path.Combine(App.BridgeArguments[App.BridgeArguments.IndexOf("--state-dir")+1],"layout.json")));
        Require(disk.RootElement.Text("theme")==Theme.Babel,"theme persistence");checks.Add("shared v3 layout saved: Babel theme / locked HUD / 83% opacity / physical geometry");
        // The notes windows activate their owner when closed. Open them after the foreground and pointer checks.
        await VerifyReleaseUpdates(output);
        checks.Add("notice and settings release notes, release channel, shared request, network failures and verified update staging with mock HTTP");
        File.WriteAllText(Path.Combine(output,"receipt.json"),JsonSerializer.Serialize(new{stack="C# / .NET 10 / WPF",transport="parent-child stdio JSON Lines",dotnet=Environment.Version.ToString(),protocol=BridgeClient.Version,offline=true,worker_runtime=bridge?.Hello,checks,restored_layout=restoredLayout,restored_connection=restoredConnection,layout=State.Get("layout"),limitations=new[]{"Synthetic data only; no MuMu / game input acceptance",trayEvidence}},new JsonSerializerOptions{WriteIndented=true}));
        await Quit();
    }
}
