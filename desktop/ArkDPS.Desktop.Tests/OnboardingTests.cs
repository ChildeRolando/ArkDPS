using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Collections.Concurrent;
using ArkDPS.Desktop;

// Exercises WPF controls and the actual settings store without showing the window,
// installing a tray icon, connecting to a game or sending desktop input.
internal static class OnboardingTests
{
    private const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    private static int passed;

    private static void Check(bool condition, string label)
    {
        if (!condition) throw new InvalidOperationException(label);
        passed++;
    }

    // Run only task continuations on this STA. Running the WPF dispatcher would
    // also process the real Application.Startup event.
    private sealed class TestContext : SynchronizationContext
    {
        public readonly BlockingCollection<Action> Queue=new();
        public override void Post(SendOrPostCallback callback, object? state) => Queue.Add(()=>callback(state));
    }

    internal static void Run()
    {
        var app = new App();
        app.InitializeComponent();
        var previous=SynchronizationContext.Current;
        var context=new TestContext();
        SynchronizationContext.SetSynchronizationContext(context);
        try
        {
            var task = CheckFlow();
            while (!task.IsCompleted)
            {
                if(!context.Queue.TryTake(out var action, TimeSpan.FromSeconds(20)))
                    throw new TimeoutException("Offline onboarding did not complete");
                action();
            }
            task.GetAwaiter().GetResult();
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(previous);
            context.Queue.Dispose();
        }
        Console.WriteLine($"PASS_ONBOARDING {passed} checks (isolated offline bridge, offscreen WPF)");
    }

    private static async Task CheckFlow()
    {
        var temp = Directory.CreateTempSubdirectory("arkdps-onboarding-");
        var root = temp.FullName;
        var oldStateDirectory=App.StateDirectory;
        App.StateDirectory=root;
        int scans=0;
        var window = new MainWindow
        {
            FindLaunchers = stop =>
            {
                Interlocked.Increment(ref scans);
                return NativeLauncherDiscovery.Find(Array.Empty<string>(),new[]{root},stop);
            }
        };
        static async Task WaitFor(Func<bool> ready)
        {
            for(int i=0;i<100 && !ready();i++) await Task.Delay(25);
        }
        var type = typeof(MainWindow);
        var output = Environment.GetEnvironmentVariable("ARKDPS_ONBOARDING_EVIDENCE_DIR");
        void Invoke(string name, params object[] args) => type.GetMethod(name, Private)!.Invoke(window, args);
        Task Apply() => (Task)type.GetMethod("ApplyConnectionAsync", Private)!.Invoke(window, null)!;
        void Render(string name, int width = 1280, int height = 820, bool side = false)
        {
            var surface = window.WindowSurface;
            for (int i = 0; i < 3; i++)
            {
                surface.Measure(new Size(width, height));
                surface.Arrange(new Rect(0, 0, width, height));
                if (!side) Invoke("ArrangePanels");
                surface.UpdateLayout();
            }
            if (string.IsNullOrWhiteSpace(output)) return;
            Directory.CreateDirectory(output);
            File.WriteAllBytes(Path.Combine(output, name + ".png"), Screenshot.Capture(surface));
        }
        BridgeClient Open() => new(App.Root, Environment.GetEnvironmentVariable("ARKDPS_TEST_PYTHON") ?? "python.exe",
            new[] { "--offline", "--state-dir", root }, root);
        try
        {
            string launcher = temp.CreateSubdirectory(@"games\Hypergryph Launcher").FullName;
            string game = Path.Combine(launcher, "games", "Arknights");
            var data = Directory.CreateDirectory(Path.Combine(game, "Arknights_Data", "il2cpp_data", "Metadata"));
            foreach (string file in new[] { Path.Combine(game, "Arknights.exe"), Path.Combine(game, "GameAssembly.dll"),
                     Path.Combine(data.FullName, "global-metadata.dat") }) File.WriteAllText(file, "");
            await using (var bridge = Open())
            {
                await bridge.ConnectAsync();
                type.GetField("bridge", Private)!.SetValue(window, bridge);
                type.GetField("initialized", Private)!.SetValue(window, true); // Skip native placement.
                var initial = (await bridge.RequestAsync("snapshot")).Get("state");
                window.ApplyState(initial);
                Invoke("InitializeSettings");
                var state = JsonNode.Parse(initial.GetRawText())!.AsObject();
                state["status"] = "disconnected";
                state["error"] = "injected raw diagnostic";
                state["diagnostic"] = new JsonObject { ["status"] = "no_instance" };
                window.ApplyState(JsonSerializer.SerializeToElement(state));
                Render("first");
                Render("first-small", 560, 540);
                Check(window.WaitingTrend.Visibility == Visibility.Visible &&
                      window.WaitingTrendTitle.Text == "选择游戏平台" &&
                      window.ChooseOtherPlatform.Visibility == Visibility.Visible &&
                      window.WaitingTrendStatus.Text.Contains("PC 版") && window.WaitingTrendStatus.Text.Contains("MuMu") &&
                      !window.WaitingTrendStatus.Text.Contains("injected"), "empty dashboard offers both platforms");
                window.WaitingTrendSettings.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                Check(window.SettingsPage.Visibility==Visibility.Visible && window.ConnectionPlatform.SelectedIndex==0 &&
                      window.PendingApplyJump.Visibility==Visibility.Collapsed, "MuMu shortcut opens the unchanged emulator form");
                Invoke("ShowDetection", JsonSerializer.SerializeToElement(new {
                    status="ready_unique", adb_path="automatic-path", selected_serial="127.0.0.1:16384",
                    instances=new[]{ new { model="MuMu", primary_serial="127.0.0.1:16384", accessible=true, certified=true } }
                }));
                Check(window.UndoConnectionButton.Visibility==Visibility.Collapsed, "automatic scan does not edit preferences");
                window.Instances.SelectedIndex=0;
                Check(window.AutoDetect.IsChecked==false && window.PendingApplyJump.Visibility==Visibility.Visible, "choosing a device is an edit");
                window.UndoConnectionButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                Check(window.AutoDetect.IsChecked==true && window.UndoConnectionButton.Visibility==Visibility.Collapsed, "undo restores automatic detection");
                window.AutoDetect.IsChecked=false;
                window.Serial.Clear();
                await Apply();
                Check(window.ManualConnection.IsExpanded && window.ApplyFeedback.Text.Contains("端口") &&
                      window.State.Get("connection_config").Bool("auto_detect"), "manual settings explain a missing address before submit");
                window.UndoConnectionButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                window.ManualConnection.IsExpanded=false;
                Invoke("ShowDetection", JsonSerializer.SerializeToElement(new {
                    status="needs_selection", instances=new[]{
                        new {model="MuMu",primary_serial="127.0.0.1:16384",accessible=true,certified=true},
                        new {model="MuMu",primary_serial="127.0.0.1:16416",accessible=true,certified=true}
                    }
                }));
                await Apply();
                Check(window.Instances.SelectedItem==null && window.ApplyFeedback.Text.Contains("选择") &&
                      !File.Exists(Path.Combine(root,"connection.json")), "multiple devices require a deliberate choice");
                Render("mumu");
                await window.Navigate("live");
                Check(scans==0, "MuMu and the live dashboard do not start drive detection");
                window.ChooseOtherPlatform.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                Check(window.ConnectionPlatform.SelectedIndex==1 && window.SettingsPage.Visibility==Visibility.Visible &&
                      window.PreviousSettingsHint.Visibility==Visibility.Visible && window.ConnectionObserverStatus.Visibility==Visibility.Collapsed &&
                      window.PendingApplyJump.Visibility==Visibility.Visible, "PC shortcut edits only the draft");
                var pickers = window.NativeConnectionFields.Children.OfType<Panel>()
                    .SelectMany(row => row.Children.OfType<Button>()).ToArray();
                Check(pickers.Length == 1 && pickers[0].Content as string == "选择文件夹",
                      "PC installation offers a single folder picker");
                await WaitFor(()=>window.GameDirectoryFeedback.Text.Contains("未自动找到"));
                Check(scans==1 && window.GameDirectoryFeedback.Text.Contains("选择文件夹") &&
                      window.NativeGameRoot.Text.Length==0, "no launcher offers manual selection");
                await Apply();
                Check(window.GameDirectoryFeedback.Text.Contains("选择文件夹") &&
                      !File.Exists(Path.Combine(root,"connection.json")), "missing path points to the visible button");
                File.WriteAllText(Path.Combine(launcher,"Launcher.exe"),"");
                window.ConnectionPlatform.SelectedIndex=0;
                window.ConnectionPlatform.SelectedIndex=1;
                await WaitFor(()=>window.NativeGameRoot.Text==game);
                Check(scans==2 && window.NativeGameRoot.Text==game && window.LauncherChoices.Visibility==Visibility.Collapsed &&
                      !File.Exists(Path.Combine(root,"connection.json")), "one detected launcher fills the draft only");
                Render("autodetected");
                var bili = temp.CreateSubdirectory(@"games\Arknights bilibili").FullName;
                File.WriteAllText(Path.Combine(bili,"Launcher.exe"),"");
                await window.Navigate("live");
                Check(window.PendingConnectionReminder.Visibility==Visibility.Visible, "unapplied PC settings stay visible outside the form");
                window.PendingConnectionReminder.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                Check(window.SettingsPage.Visibility==Visibility.Visible && window.PendingApplyJump.Visibility==Visibility.Visible &&
                      window.PendingConnectionReminder.Visibility==Visibility.Collapsed, "the reminder returns to the pending PC settings");
                Check(scans==2 && window.NativeGameRoot.Text==game &&
                      !window.GameDirectoryFeedback.Text.Contains("正在自动检测"), "never rescan over a configured path");
                window.NativeGameRoot.Clear();
                window.ConnectionPlatform.SelectedIndex=0;
                window.ConnectionPlatform.SelectedIndex=1;
                await WaitFor(()=>window.LauncherChoices.Visibility==Visibility.Visible);
                Check(scans==3 && window.LauncherChoices.Items.Count==2 && window.LauncherChoices.SelectedItem==null &&
                      window.NativeGameRoot.Text.Length==0, "two launchers require an explicit choice");
                Check(window.LauncherChoices.Items.Cast<object>().Any(item=>item.ToString()!.StartsWith("鹰角启动器")) &&
                      window.LauncherChoices.Items.Cast<object>().Any(item=>item.ToString()!.StartsWith("B 站启动器")),
                      "standard folder names get distinct launcher labels");
                Render("launchers");
                Render("launchers-small",560,540);
                await Apply();
                Check(window.ApplyFeedback.Text.Contains("请选择一个启动器") && !File.Exists(Path.Combine(root,"connection.json")),
                      "applying without a choice preserves both launcher candidates");
                window.LauncherChoices.SelectedValue=bili;
                await Apply();
                Check(window.GameDirectoryFeedback.Text.Contains("未找到") && window.LauncherChoices.Items.Count==2 &&
                      !File.Exists(Path.Combine(root,"connection.json")), "launcher without a game is not saved");
                window.LauncherChoices.SelectedValue=launcher;
                await WaitFor(()=>window.NativeGameRoot.Text==game);
                Check(window.NativeGameRoot.Text==game && window.LauncherChoices.SelectedValue as string==launcher &&
                      window.LauncherChoices.Visibility==Visibility.Visible, "selecting another launcher resolves its game folder");
                Render("selected-launcher");
                window.NativeGameRoot.Clear();
                window.ConnectionPlatform.SelectedIndex=0;
                window.ConnectionPlatform.SelectedIndex=1;
                window.NativeGameRoot.Text=temp.CreateSubdirectory("unrelated").FullName;
                await Apply();
                Check(window.GameDirectoryFeedback.Text.Contains("未找到") &&
                      window.State.Get("connection_config").Text("platform")=="mumu" &&
                      !File.Exists(Path.Combine(root,"connection.json")), "unrelated folder cannot replace a working profile");
                Check(window.LauncherChoices.Visibility==Visibility.Collapsed && window.NativeGameRoot.Text.EndsWith("unrelated"),
                      "manual input supersedes an in-flight launcher search");
                Render("wrong-folder");
                Render("wrong-folder-small",560,540);
                Invoke("SetGameFolder",launcher);
                await WaitFor(()=>window.NativeGameRoot.Text==game);
                Check(window.NativeGameRoot.Text==game && window.GameDirectoryChoices.Visibility==Visibility.Collapsed &&
                      window.GameDirectoryFeedback.Text.Contains("已识别") && !File.Exists(Path.Combine(root,"connection.json")),
                      "automatic discovery fills the draft without submitting");
                Render("recognized");
                Render("recognized-small",560,540);
                var copy=Directory.CreateDirectory(Path.Combine(launcher,"其他客户端"));
                foreach(string relative in new[]{"Arknights.exe","GameAssembly.dll",@"Arknights_Data\il2cpp_data\Metadata\global-metadata.dat"})
                {
                    var destination=Path.Combine(copy.FullName,relative);
                    Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
                    File.WriteAllText(destination,"");
                }
                window.NativeGameRoot.Text=launcher;
                await Apply();
                Check(window.GameDirectoryChoices.Visibility==Visibility.Visible && window.GameDirectoryChoices.Items.Count==2 &&
                      window.GameDirectoryChoices.SelectedItem==null && !File.Exists(Path.Combine(root,"connection.json")),
                      "two clients are offered without guessing or persisting");
                Render("multiple-clients");
                window.GameDirectoryChoices.SelectedItem=copy.FullName;
                Check(window.NativeGameRoot.Text==copy.FullName && window.GameDirectoryChoices.Visibility==Visibility.Visible,
                      "first choice keeps the other client reachable");
                window.GameDirectoryChoices.SelectedItem=game;
                Check(window.NativeGameRoot.Text==game && window.GameDirectoryChoices.SelectedItem as string==game &&
                      !File.Exists(Path.Combine(root,"connection.json")), "changing clients updates only the draft");
                window.NativeEventBackend.SelectedIndex=1;
                window.EventsEnabled.IsChecked=false;
                Check(window.NativeEventNotes.Visibility==Visibility.Collapsed && window.PcTotalsNote.Visibility==Visibility.Visible,
                    "totals-only mode does not tell the player to wait for an event listener");
                window.EventsEnabled.IsChecked=true;
                await window.Navigate("live");
                Check(window.PendingConnectionReminder.Visibility==Visibility.Visible, "leaving settings keeps a reminder");
                await window.Navigate("settings");
                window.NativeGameRoot.Text="\""+Path.Combine(game,"Arknights.exe")+"\"";
                // A directory occupying the expected filename makes the real
                // atomic replace fail. No permission changes or external files.
                var blocker=temp.CreateSubdirectory("connection.json");
                await Apply();
                Check(window.NativeGameRoot.Text==game && window.ApplyFeedback.Text.Contains("未能确认") && window.ApplyConnectionButton.IsEnabled &&
                      window.PendingApplyJump.Visibility==Visibility.Visible &&
                      window.State.Get("connection_config").Text("platform")=="mumu",
                      "failed save keeps draft editable and original platform active");
                blocker.Delete();
                window.NativeGameRoot.Text=Path.Combine(launcher,"games");
                await Apply();
                Check(window.NativeGameRoot.Text==game && window.ApplyFeedback.Text.Contains("已应用") &&
                      window.UndoConnectionButton.Visibility==Visibility.Collapsed &&
                      window.State.Get("connection_config").Text("native_game_root")==game, "apply during debounce resolves the intermediate games folder before saving");
                state = JsonNode.Parse(window.State.GetRawText())!.AsObject();
                state["status"]="waiting";
                state["native_pc_bootstrap"]=new JsonObject {
                    ["provider"]="arkdps-native-hooks", ["frida_required"]=false, ["status"]="waiting_for_process",
                    ["thread_alive"]=true, ["cancelled"]=false, ["armed_filetime"]=123456789
                };
                foreach (string theme in Theme.Keys)
                {
                    state["layout"]!["theme"]=theme;
                    window.ApplyState(JsonSerializer.SerializeToElement(state));
                    window.SettingsPage.ScrollToTop();
                    Render("pc-"+theme);
                    Render("pc-compact-"+theme, 560, 540);
                    Check(window.SettingsPage.ScrollableWidth <= 1 && window.SettingsPage.ScrollableHeight > 0 &&
                          window.NativeGameRoot.ActualWidth >= 180 && window.SettingsNavLabel.Text == "设置" &&
                          window.ConnectionForm.ActualWidth <= window.ConnectionFields.ActualWidth,
                          theme+" recognized PC directory fits a narrow settings panel");
                    Check(window.ConnectionStatusSummary.Text.Contains("启动游戏") &&
                          window.ApplyFeedback.Text.Contains("已应用") && window.PendingApplyJump.Visibility==Visibility.Collapsed,
                          theme+" guidance follows the confirmed platform after polling");
                }
                window.EventQueueMemory.Text="1234";
                Check(window.EventQueueMemoryStatus.Text.Contains("保存上限") &&
                      window.PendingApplyJump.Visibility==Visibility.Collapsed,"memory uses a separate action");
                window.NativeEventBackend.SelectedIndex=0;
                window.ApplyState(JsonSerializer.SerializeToElement(state));
                Check(window.ApplyFeedback.Text.Contains("还没生效") && window.NativeEventBackend.SelectedIndex==0,
                    "live updates preserve an unsaved backend and its reminder");
                window.UndoConnectionButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                Check(window.NativeEventBackend.SelectedIndex==1 && window.PendingApplyJump.Visibility==Visibility.Collapsed,
                    "undo uses the latest accepted settings");
                Check(window.EventQueueMemory.Text=="1234" && window.EventQueueMemoryStatus.Text.Contains("保存上限"),
                      "undoing connection edits leaves the independent memory setting untouched");
                var panel=new StatisticPanel();
                panel.Update(JsonSerializer.SerializeToElement(new {
                    config=new {panel_id="test",category="damage",ranking="dps",rate_basis="engagement"},
                    entries=Array.Empty<object>(),rate_action="retry",rate_action_label="retry",
                    rate_reason="internal error 4321",empty_text="internal error 4321"
                }));
                Check(panel.RateAction.Content as string=="重新连接" && panel.RateNotice.Text.Contains("近 5 秒") &&
                      !panel.Empty.Text.Contains("4321") && (panel.RateNotice.ToolTip as string)?.Contains("4321")==true,
                      "missing engagement events show a fallback and retain diagnostics");
                state["layout"]!["theme"]="lone-trail";
                state["history"]=new JsonArray(new JsonObject { ["battle_id"]="test", ["stage"]="A", ["search"]="A" });
                state["history_selected"]=new JsonObject { ["battle_id"]="test", ["stage"]="A" };
                await window.Navigate("history");
                window.ApplyState(JsonSerializer.SerializeToElement(state));
                window.Search.Text="missing";
                Check(window.HistoryList.Items.Count==0 && window.HistoryFilterHint.Text.Contains("之前选中") &&
                      window.HistorySummary.Text.Contains("A"), "filter keeps original details and labels them");
                Render("history",900,720);
                Check(!window.HistorySummary.Text.Contains(" · \n") && !window.HistorySummary.Text.Contains("\n\n") &&
                      window.HistoryExportFeedback.Visibility==Visibility.Collapsed, "missing history fields leave no dangling separator or blank feedback row");
                Invoke("ClearHistoryFilter",window,new RoutedEventArgs());
                Check(window.HistoryFilterFeedback.Visibility==Visibility.Collapsed && window.HistoryList.SelectedItem!=null, "clear filter restores selection");
                type.GetField("sideMode",Private)!.SetValue(window,true); // No native attachment or timer.
                window.SideRoot.Visibility=Visibility.Visible;
                window.ContentRoot.Visibility=Visibility.Collapsed;
                Invoke("RefreshSideRanking");
                Render("side",320,510,true);
                Check(window.SideRoot.ActualWidth==320 && window.SideAction.Visibility==Visibility.Visible && window.SideAction.Text.Contains("启动器"), "sidebar shows the action without hover");
                state["status"]="disconnected";
                state["error"]="raw exception";
                state["diagnostic"]=new JsonObject { ["code"]="native_unsupported_build" };
                window.ApplyState(JsonSerializer.SerializeToElement(state));
                Render("side-error",320,510,true);
                Check(window.SideSettingsButton.Visibility==Visibility.Visible && window.SideAction.Text.Contains("更新") &&
                      window.SideAction.ActualHeight>0 && window.SideSettingsButton.ActualWidth>0 &&
                      window.SideFriendly.RankingPanel.Empty.Text==window.Status.Text &&
                      !window.SideFriendly.RankingPanel.Empty.Text.Contains("启动游戏"),
                      "sidebar error gives an action and a visible settings shortcut");
                type.GetField("sideMode",Private)!.SetValue(window,false);
                Check(new WindowInteropHelper(window).Handle==IntPtr.Zero, "no visible or hidden window handle");
                type.GetField("bridge", Private)!.SetValue(window,null);
            }
            await using var restarted=Open();
            await restarted.ConnectAsync();
            var config=(await restarted.RequestAsync("snapshot")).Get("state").Get("connection_config");
            Check(config.Text("platform")=="native_pc" && config.Text("native_game_root")==game &&
                  config.Text("native_pc_event_backend")=="native", "offline restart restores the chosen directory and backend");
        }
        finally
        {
            (type.GetField("launcherSearch",Private)!.GetValue(window) as CancellationTokenSource)?.Cancel();
            (type.GetField("directorySearch",Private)!.GetValue(window) as CancellationTokenSource)?.Cancel();
            type.GetField("quitting", Private)!.SetValue(window,true);
            window.Close();
            App.StateDirectory=oldStateDirectory;
            temp.Delete(recursive:true);
        }
    }
}
