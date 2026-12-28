using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;
using Forms=System.Windows.Forms;

namespace ArkDPS.Desktop;

internal sealed class HistoryItem
{
    public JsonElement Data {get;init;}
    public string Id=>Data.Text("battle_id");
    public string Stage=>Data.Text("stage");
    public string StageDescription=>Data.Text("stage_description");
    public string Outcome=>Data.Text("outcome");
    public string Practice=>Data.Get("labels").Items().ElementAtOrDefault(1).Text();
    public string SourceLabel=>Data.Text("source_label") is {Length:>0} source ? source : Data.Text("platform") switch
    {
        "native_pc"=>"PC", "android"=>"Android（ADB）", _=>"来源未记录",
    };
    public string Summary=>string.Join(" · ",new[]{Data.Text("scope_warning"),SourceLabel,
        Data.Text("capture_segment_label") is {Length:>0} segment ? segment : Outcome,Data.Text("duration")}
        .Where(value=>value.Length>0));
    public string Date=>Data.Text("date");
}

public partial class MainWindow : Window
{
    private BridgeClient? bridge;
    private Task? recoveryTask;
    private readonly CancellationTokenSource recoveryCancellation=new();
    private const int MaxAutomaticRecoveryAttempts=3;
    private static readonly TimeSpan HealthyRecoveryPeriod=TimeSpan.FromMinutes(1);
    private int automaticRecoveryAttempts;
    private long healthyResponsesSince;
    private bool workerUnavailable;
    private string? lastPollError;
    private const string EmptyHistoryText="暂无可读战绩；完成对局归档后自动出现。";
    private static readonly Brush StatusGreen=Theme.Brush("#348447");
    private static readonly Brush StatusRed=Theme.Brush("#C84F49");
    private static readonly Brush StatusAmber=Theme.Brush("#A46A16");
    private static readonly Brush StatusGray=Theme.Brush("#777B80");
    private readonly DispatcherTimer poll=new(){Interval=TimeSpan.FromMilliseconds(200)};
    private readonly DispatcherTimer save=new(){Interval=TimeSpan.FromMilliseconds(600)};
    private readonly LiveTrendModel trendModel = new();
    private readonly LiveTrendModel bossTrendModel = new();
    private readonly LiveTrendModel bossEffectiveTrendModel = new();
    internal readonly Dictionary<string,StatisticPanel> Panels=new();
    internal readonly Dictionary<string,HudWindow> Huds=new();
    internal JsonElement State;
    private Forms.NotifyIcon? tray;
    private bool initialized,applying,polling,quitting,historyUpdating,historyHidden;
    private bool adbPathDetected,serialDetected,fillingDetectedConnection;
    private (string? AdbPath,string? Serial)? workerConnectionTarget;
    private bool syncingHudFooter;
    private bool multiplayerSettingPending;
    private const string MultiplayerPcOnly="卫戍队友DPS仅支持 PC";
    private bool MultiplayerEnabled=>State.Get("layout").Bool("multiplayer_enabled");
    private bool MultiplayerSupported=>State.Bool("multiplayer_supported") &&
        State.Get("effective_connection_config").Text("platform")=="native_pc";
    private bool MultiplayerActive=>MultiplayerSupported && (State.Get("multiplayer_active").ValueKind switch
    {
        JsonValueKind.True=>true,
        JsonValueKind.False=>false,
        _=>MultiplayerEnabled,
    });
    private object? normalGeometry;
    private bool closingRequested;
    private DispatcherOperation? workAreaLayout;
    private long lastResponse=Stopwatch.GetTimestamp();
    private bool responseStale;
    private bool retainBattleSnapshot;
    private bool ShowingPreviousBattle=>retainBattleSnapshot && State.Text("battle_id").Length==0;
    // A received snapshot is healthy before ApplyState clears the prior timeout flag.
    private HudDataStatus CurrentHudStatus=>new(State.Text("status"),Status.Text,ShowingPreviousBattle,
        workerUnavailable || responseStale && !applying);
    private int commands;
    private string activePanel="",lastBattle="",historyBattle="",historySignature="";
    private const int HistoryCacheLimit=8;
    private readonly Dictionary<string,JsonElement> historyViews=new();
    private readonly LinkedList<string> historyViewOrder=new();
    private string historyCacheUnits="";
    private HistoryItem? cachedHistorySelection;
    private string? historySelectionInFlight;
    private bool HistoryCacheOnly=>workerUnavailable || bridge is not {CanSend:true};
    private JsonElement EffectiveConnectionConfig=>State.Get("effective_connection_config").ValueKind==JsonValueKind.Object
        ? State.Get("effective_connection_config") : State.Get("connection_config");
    private bool UsingNativePc=>EffectiveConnectionConfig.Text("platform")=="native_pc";
    private bool ShowingCharacterCounters=>State.Text("native_counter_scope")=="autochess_character_counters";
    private NativePcReadiness PcReadiness=>NativePcReadiness.From(State);
    private bool SamplingRejected=>State.Get("sampling_rejection").Text("code")=="mapping_unavailable" &&
        (State.Text("status") is "sampling_rejected" or "stale") && State.Text("error").Length==0 && !PcReadiness.IsError;
    private string SelectedConnectionPlatform=>(ConnectionPlatform.SelectedItem as ComboBoxItem)?.Tag as string ?? "mumu";
    private string SelectedNativeEventBackend=>(NativeEventBackend.SelectedItem as ComboBoxItem)?.Tag as string ?? "frida";
    private readonly ConnectionDetection connectionDetection = new();
    private string HistorySelectionId=>cachedHistorySelection?.Id ?? State.Get("history_selected").Text("battle_id");
    private JsonElement HistoryRecoveryConfig=>State.Get("history_selected").Get("view").Get("config");
    private string route="live";
    private sealed record HudLayoutTargetItem(string Id,string Label);
    internal string LastUiError="";
    public MainWindow()
    {
        Theme.Apply(Theme.Key);
        InitializeComponent();
        if (App.NativeHookCandidate)
        {
            Title = "ArkDPS · 局内统计";
            ConnectionPlatform.SelectedIndex = NativeEventBackend.SelectedIndex = 1;
            ConnectionPlatform.IsEnabled = NativeEventBackend.IsEnabled = false;
            NativeHookNotes.Visibility = Visibility.Visible;
            SystemTitle.TextTrimming = ModeLabel.TextTrimming = TextTrimming.CharacterEllipsis;
            SystemTitle.ToolTip = "PC ArkPie 事件采集";
        }
        CompactTrend.Bind(trendModel);
        OperatorTrend.Bind(trendModel);
        RankingScroll.SizeChanged += (_, _) => FitLivePanels();
        PanelHost.SizeChanged += (_, _) => FitLivePanels();
        LiveDetailScroll.SizeChanged += (_, _) => FitLivePanels();
        LiveInspector.SizeChanged += (_, _) => FitLivePanels();
        ApplyThemeArtwork();
        SetNavState("live");
        HistoryPanel.IsHistory=true;HistoryPanel.Command=Command;HistoryPanel.RateActionRequested=HandleRateAction;
        HistoryPanel.PinRequested=id=>HistoryInspector.Pin(id,HistoryPanel.View);
        SideFriendly.ConfigureCommands(Command);
        Outcome.SelectedIndex=0;Practice.SelectedIndex=0;
        poll.Tick+=async(_,_)=>await Poll();
        save.Tick+=async(_,_)=>{save.Stop();await SavePlacement();};
        Loaded+=async(_,_)=>await Start();
        ContentRoot.SizeChanged += (_, _) => ArrangePanels();
        StateChanged += (_, _) =>
        {
            if (WindowState != WindowState.Minimized) sideMinimizedWithPlayer = false;
            QueueWorkAreaLayout();
        };
        DpiChanged += (_, _) => QueueWorkAreaLayout();
        LocationChanged += (_, _) => { if(!sideMode) { QueueWorkAreaLayout(); ScheduleSave(); } };
        SideAttachmentTimer.Tick += (_, _) => UpdateSidePlacement();
    }

    protected override void OnSourceInitialized(EventArgs e)
    {
        base.OnSourceInitialized(e);
        if (Native.ApplyMainWindowChrome(this) && System.Windows.Shell.WindowChrome.GetWindowChrome(this) is { } chrome)
        {
            // A zero glass frame makes WindowChrome assign a window region,
            // which prevents the compositor from rounding the window.
            chrome.GlassFrameThickness = new Thickness(1);
        }
    }

    private async Task Start()
    {
        try
        {
            bridge=new BridgeClient(App.Root,App.Python,App.BridgeArguments.ToArray(),App.StateDirectory,
                GameAssetPortraits.Pin(App.Root));
            await bridge.ConnectAsync();
            GameAssetPortraits.Bind(bridge.Hello.Get("game_assets"));
            var reply=await bridge.RequestAsync("snapshot");ApplyState(reply.Get("state"));
            if (App.VerifyInternalCapture)
            {
                await VerifyInternalCaptureAsync();
                await Quit();
                return;
            }
            if (App.UpdateLaunch is { Kind: PortableLaunchKind.Probe } probe)
            {
                await PortableUpdateHost.ReportReadyAsync(probe);
                await Quit();
                return;
            }
            if (App.UpdateVerification == null) CreateTray();
            if (App.UpdateLaunch is { ReadyPipe: not null } activation)
            {
                if (App.UpdateVerification?.Scenario == "failure")
                    throw new IOException("Offline fixture rejected candidate startup.");
                await PortableUpdateHost.ReportReadyAsync(activation);
                if (activation.Kind == PortableLaunchKind.Activate && App.UpdateHost is { } host)
                    App.UpdateLaunch = activation with
                    {
                        Notes = host.ReadCommittedNotes(AppContext.BaseDirectory) ?? activation.Notes,
                    };
                IsEnabled = true;
            }
            poll.Start();
            await InitializeUpgradeHistoryAsync();
            if (App.UpdateVerification is { } fixture)
            {
                await VerifyPortableUpdateAsync(fixture);
                return;
            }
            if (App.InstalledVersion is { } version && !App.BridgeArguments.Contains("--offline")
                && !App.CooperativeEventPackage && !App.NativeHookCandidate && App.DevelopmentLabel is null)
                _ = CheckForUpdates(ReleaseUpdates.Public, version, manual: false);
            if(App.Verification!=null) await Verify(App.Verification);
        }
        catch(Exception ex)
        {
            if (App.VerifyInternalCapture)
            {
                App.WriteInternalCaptureFailure(ex);
                await Quit(1);
            }
            else if(App.Verification!=null)
            {
                DesktopLog.Append(App.Verification, "failure.txt", ex.ToString(), App.StateDirectory);
                await Quit(1);
            }
            else if (App.UpdateLaunch?.ReadyPipe != null) { RecordUiError(ex); await Quit(1); }
            else if (App.UpdateVerification is { } fixture) { fixture.WriteFailure(ex); await Quit(1); }
            else {MessageBox.Show(this,ex.Message,"ArkDPS 启动失败");await Quit(1);}
        }
    }

    private async Task VerifyInternalCaptureAsync()
    {
        bool autochess = MultiplayerActive;
        var records = HistoryList.Items.Cast<HistoryItem>().ToArray();
        int playerCount = State.Get("multiplayer").Get("players").Items().Count();
        string eventStatus = State.Text("event_status");
        string workerPath = bridge!.Hello.Text("executable");
        if (records.Length == 0 || eventStatus != "finished" || State.Text("error").Length > 0 ||
            EventStatus.Text.Length == 0 || (MultiplayerNav.Visibility == Visibility.Visible) != autochess ||
            !Path.GetFullPath(App.Python).Equals(workerPath, StringComparison.OrdinalIgnoreCase))
            throw new IOException($"内部候选的桌面投影未通过：{ErrorText.Text}");
        if (autochess) await Navigate("multiplayer");
        Screenshot.Window(this, Path.Combine(App.StateDirectory, "wpf-internal-capture.png"));
        await Navigate("history");
        Screenshot.Window(this, Path.Combine(App.StateDirectory, "wpf-internal-history.png"));
        await VerifyPcBackendSettingsAsync();
        File.WriteAllText(Path.Combine(App.StateDirectory, "wpf-internal-capture.json"), JsonSerializer.Serialize(new
        {
            scenario = autochess ? "autochess" : "normal",
            event_status = eventStatus,
            event_text = EventStatus.Text,
            battle_ids = records.Select(record => record.Id),
            history_count = records.Length,
            players = playerCount,
            python = bridge.Hello.Text("python"),
            runtime = Environment.Version.ToString(),
        }));
    }

    private async Task VerifyPcBackendSettingsAsync()
    {
        await Navigate("settings");
        ConnectionPlatform.SelectedIndex = 1;
        NativeEventBackend.SelectedIndex = 0;
        if (NativeEventNotes.Visibility != Visibility.Visible || FridaEventNotes.Visibility != Visibility.Visible
            || NativeEventFeedFields.Visibility != Visibility.Collapsed)
            throw new IOException("PC 的 Frida 后端设置显示错误。");

        NativeEventBackend.SelectedIndex = 1;
        if (FridaEventNotes.Visibility != Visibility.Collapsed || NativeEventFeedFields.Visibility != Visibility.Visible)
            throw new IOException("PC 的 ArkPie 后端设置显示错误。");
        if (EffectiveConnectionConfig.Text("native_pc_event_backend") == "native" && PcReadiness.Active)
            throw new IOException("ArkPie 后端显示了 Frida 的启动状态。");
        Screenshot.Window(this, Path.Combine(App.StateDirectory, "wpf-internal-settings.png"));

        ConnectionPlatform.SelectedIndex = 0;
        if (NativeEventNotes.Visibility != Visibility.Collapsed)
            throw new IOException("MuMu 显示了只供 PC 使用的事件选项。");
    }
    private async Task Poll()
    {
        if(closingRequested || quitting || workerUnavailable || updateShutdownPreparing) return;
        if(initialized && !responseStale && Stopwatch.GetElapsedTime(lastResponse)>TimeSpan.FromSeconds(2))
        {
            MarkDataStaleFrom("stale","数据已过期 · 等待 worker 响应 · 保留最后有效记录",
                PerformanceTimings.StaleState.ResponseTimeout);
        }
        if(polling || commands>0 || bridge is not { } source) return;
        polling=true;
        try
        {
            var reply=await source.RequestAsync("snapshot");
            if(closingRequested || workerUnavailable || bridge!=source) return;
            ApplyState(reply.Get("state"));
            lastPollError=null;
        }
        catch(BridgeTransportException ex){ReportTransportFailure(source,ex);}
        catch(Exception ex)
        {
            if(closingRequested || workerUnavailable || bridge!=source) return;
            ReportSnapshotFailure(ex);
        }
        finally{polling=false;}
    }
    internal async Task Command(string op,Dictionary<string,object?>? fields=null)
    {
        if(bridge is not { CanSend:true } source || workerUnavailable || quitting ||
           (closingRequested && op!="placement") || updateShutdownPreparing ||
           recoveryTask is { IsCompleted:false }) return;
        commands++;
        bool finished=false;
        try
        {
            var progress=new Progress<JsonElement>(state=>
            {
                if(finished || bridge!=source || workerUnavailable || closingRequested || quitting) return;
                try
                {
                    ApplyState(state);
                    Footer.Text="正在保存配置…";
                }
                catch(Exception ex){ReportSnapshotFailure(ex);}
            });
            var reply=await source.RequestAsync(op,fields,savingProgress:progress);
            if(bridge!=source || workerUnavailable || closingRequested || quitting) return;
            ApplyState(reply.Get("state"));
            if(op=="event_queue_memory") App.ClearEventQueueOverride();
            if(op=="connection_apply")
            {
                App.ClearConnectionOverrides();
                InvalidateConnectionDetection();
                UpdateConnectionForm();
            }
            if(reply.Get("result").ValueKind==JsonValueKind.String) Footer.Text=reply.Text("result");
        }
        catch(BridgeTransportException ex){ReportTransportFailure(source,ex);}
        // Never raise a modal dialog once shutdown has begun: it would block the close.
        catch(BridgeCommandException ex)
        {
            if(op=="event_pause") { SetEventCaptureRequestError(ex.Message); return; }
            if(App.Verification!=null)throw;
            if(!closingRequested)MessageBox.Show(this,ex.Message,"操作未完成");else WriteQuitLog("命令失败："+ex.Message);
        }
        catch(Exception ex)
        {
            if(App.Verification!=null) throw;
            if(bridge!=source || workerUnavailable || closingRequested) return;
            RecordUiError(ex);
            ErrorText.Text=ex.Message;
            MarkDataStale("stale","统计更新失败 · 保留最后有效记录");
        }
        finally{finished=true;commands--;}
    }
    internal void RecordUiError(Exception ex)
    {
        LastUiError=ex.ToString();
        try
        {
            DesktopLog.Append(App.StateDirectory, "ui-errors.log", DateTimeOffset.UtcNow.ToString("O")
                + Environment.NewLine + LastUiError);
        }
        catch(IOException){}
        catch(UnauthorizedAccessException){}
    }
    private void MarkDataStale(string status,string label) =>
        MarkDataStaleFrom(status,label,PerformanceTimings.StaleState.UpdateError);
    private void MarkDataStaleFrom(string status,string label,PerformanceTimings.StaleState origin)
    {
        responseStale=true;
        AssignLiveStatus(status,label,origin);
        trendModel.Interrupt();
        bossTrendModel.Interrupt();
        bossEffectiveTrendModel.Interrupt();
        UpdateEnemies(State.Get("enemy"),DisplayedBattleId,
            ShowingPreviousBattle ? "previous" : status=="reconnecting" ? "disconnected" : status);
        UpdateEnemySummary();
        RefreshLiveAvailability();
        RefreshHistoryAvailability();
        foreach(var hud in Huds.Values) if(Panels.TryGetValue(hud.PanelId,out var panel)) hud.Update(panel.View,CurrentHudStatus);
    }
    private void ReportSnapshotFailure(Exception error)
    {
        if(lastPollError!=error.Message) RecordUiError(error);
        lastPollError=error.Message;
        ErrorText.Text=error.Message;
        MarkDataStale("stale","统计刷新失败 · 保留最后有效记录");
    }
    private void ReportTransportFailure(BridgeClient source,BridgeTransportException error)
    {
        if(bridge!=source || workerUnavailable || closingRequested) return;
        RecordUiError(error);
        healthyResponsesSince=0;
        retainBattleSnapshot=lastBattle.Length>0;
        if(automaticRecoveryAttempts<MaxAutomaticRecoveryAttempts)
        {
            ErrorText.Text=error.Message;
            recoveryTask=RecoverWorker(automatic:true);
        }
        else ShowWorkerUnavailable(error.Message,"自动重连次数已用完");
    }
    private void ShowWorkerUnavailable(string message,string label)
    {
        poll.Stop();
        workerUnavailable=true;
        ErrorText.Text=message;
        string reconnect=UsingNativePc ? "重新连接" : "重连观察者";
        MarkDataStale("disconnected",label+" · 点击"+reconnect);
        HistoryNotice.Text="显示已载入的战绩 · 点击"+reconnect+"恢复更新";
        ConnectionStatusSummary.Text=Status.Text;
        ConnectionObserverStatus.Text=message;
        ConnectionDiagnostics.Text=Status.Text+"\n"+message;
    }
    internal void ApplyState(JsonElement state)
    {
        PerformanceTimings.Shared.Enabled=state.Get("layout").Bool("performance_diagnostics");
        long measured=PerformanceTimings.Shared.Begin();
        try { ApplyStateCore(state); }
        finally { PerformanceTimings.Shared.End(PerformanceTimings.Phase.ApplyState,measured); }
    }
    private void ApplyStateCore(JsonElement state)
    {
        if(state.Number("protocol")!=BridgeClient.Version) throw new IOException("不支持的统计消息版本");
        var lastState=State;
        try {ApplySnapshot(state);}
        catch {State=lastState;throw;}
        finally{applying=false;}
        long now=Stopwatch.GetTimestamp();
        if(healthyResponsesSince==0 || responseStale || Stopwatch.GetElapsedTime(lastResponse,now)>TimeSpan.FromSeconds(2))
            healthyResponsesSince=now;
        if(automaticRecoveryAttempts>0 && Stopwatch.GetElapsedTime(healthyResponsesSince,now)>=HealthyRecoveryPeriod)
            automaticRecoveryAttempts=0;
        lastResponse=now;
        responseStale=false;
    }
    private void ApplySnapshot(JsonElement state)
    {
        applying=true;State=state;
        UpdateGameFpsStatus(state);
        var layout=state.Get("layout");string theme=Theme.Normalize(layout.Text("theme"));
        UpdateDebugMode(layout.Bool("debug_mode"));
        PerformanceTimingSetting.IsChecked=layout.Bool("performance_diagnostics");
        string units = layout.Text("number_units") == "chinese" ? "chinese" : "western";
        bool unitsChanged = Json.NumberUnits != units;
        Json.NumberUnits = units;
        NumberUnits.SelectedIndex = units == "chinese" ? 1 : 0;
        if (unitsChanged) EnemyChart.RefreshNumberUnits();
        bool changed=Theme.Key!=theme;
        if(changed)
        {
            Theme.Apply(theme);
            ApplyThemeArtwork();
            SetNavState(route);
        }
        if (changed || unitsChanged)
        {
            CompactTrend.RefreshTheme();
            OperatorTrend.RefreshTheme();
        }
        Skin.SelectedIndex=Theme.IndexOf(theme);
        MultiplayerEnabledSetting.IsChecked=layout.Bool("multiplayer_enabled");
        MultiplayerNav.Visibility=MultiplayerActive ? Visibility.Visible : Visibility.Collapsed;
        bool scopeUnverified=MultiplayerSupported && state.Bool("multiplayer_scope_unverified");
        string scopeDetail=state.Text("multiplayer_scope_detail");
        string scopeNotice=scopeDetail.Length==0 ? "卫戍阶段或本家身份未确认，等待有效小局数据"
            : "卫戍身份未确认 · "+scopeDetail;
        MultiplayerEnabledSetting.ToolTip=MultiplayerSupported
            ? "关闭时只统计本家，保留敌情。战斗中修改，从下一小局生效。" : MultiplayerPcOnly;
        System.Windows.Automation.AutomationProperties.SetHelpText(MultiplayerEnabledSetting, MultiplayerEnabledSetting.ToolTip.ToString());
        MultiplayerSettingStatus.Visibility=!MultiplayerSupported || state.Bool("multiplayer_mode_pending") || scopeUnverified
            ? Visibility.Visible : Visibility.Collapsed;
        MultiplayerSettingStatus.Text=!MultiplayerSupported ? MultiplayerPcOnly : scopeUnverified ? scopeNotice
            : MultiplayerEnabled ? "下一小局开始统计卫戍队友DPS" : "下一小局开始只统计本家";
        if(!MultiplayerActive && route=="multiplayer") _=Navigate("live");
        EventStatus.Text=state.Text("event_text");
        ErrorText.Text=string.Join(" · ",state.Get("warnings").Items().Select(x=>x.Text()).Append(state.Text("error")).Where(x=>x.Length>0));
        bool previousBattle=ShowingPreviousBattle;
        if(!previousBattle) SideFriendlyTab.Header=ShowingCharacterCounters ? "角色累计" : "我方";
        bool panelLayoutChanged=ApplyLiveSnapshot(state,previousBattle,changed || unitsChanged);
        Footer.Text=SamplingRejected ? state.Text("status_text") : PcReadiness.Active ? PcReadiness.Label : state.Text("connection_text");
        if(!initialized)
        {
            Native.Restore(this,layout.Get("gui"));
            foreach(var placement in layout.Get("huds").Items()) OpenHud(placement.Text("panel_id"),placement);
            InitializeSettings();
            normalGeometry = Native.NormalGeometry(this) ?? layout.Get("gui").Clone();
            initialized=true;
            LivePage.ScrollToTop();
            if (layout.Bool("side_mode")) SetSideMode(true);
            panelLayoutChanged = true;
        }
        UpdateHistory();
        MultiplayerPage.Update(MultiplayerActive ? state.Get("multiplayer") : default, scopeUnverified ? scopeNotice : "");
        var diag=state.Get("diagnostic");
        UpdateConnectionFromWorker(diag);
        UpdateEventQueueMemoryStatus();
        ConnectionStatusSummary.Text=SamplingRejected ? state.Text("status_text")
            : PcReadiness.Active ? PcReadiness.Label : state.Text("connection_text");
        ConnectionObserverStatus.Text=state.Text("event_text");
        ConnectionAppliedBackend.Text=UsingNativePc
            ? "已应用后端 · "+(EffectiveConnectionConfig.Text("native_pc_event_backend")=="native" ? "ArkPie" : "Frida") : "";
        ConnectionDiagnostics.Text=string.Join("\n",new[] {
            SamplingRejected ? state.Text("status_text") : PcReadiness.Active ? PcReadiness.Label : state.Text("connection_text"),state.Text("event_text"),
            UsingNativePc ? "已应用后端 · "+(EffectiveConnectionConfig.Text("native_pc_event_backend")=="native" ? "ArkPie" : "Frida") : "",
            UsingNativePc ? state.Get("native_pc_bootstrap").Text("error") : "",
            "版本 "+diag.Text("version_actual")+" / 认证 "+diag.Text("version_expected"),
            diag.Text("message"),diag.Text("error"),diag.Text("code")
        }.Where(text=>text.Length>0));
        EnterSideMode.ToolTip=UsingNativePc ? "将主窗口吸附到已连接的 PC 游戏窗口" : "将主窗口吸附在 MuMu 一侧";
        string reconnectLabel=UsingNativePc ? "重新连接" : "重连观察者";
        LiveReconnectButton.Header=SubpageReconnectButton.Content=reconnectLabel;
        applying=false;
        if (panelLayoutChanged || changed) ArrangePanels();
        bool previousEnemy=previousBattle || (SamplingRejected && DisplayedBattleId.Length>0 &&
            state.Get("sampling_rejection").Text("scope_code")=="native_pc_autochess_scope_unverified");
        UpdateEnemies(state.Get("enemy"),DisplayedBattleId,previousEnemy ? "previous" : state.Text("status"));
        UpdateEnemySummary();
        if(changed){InvalidateVisualTree(this);foreach(var hud in Huds.Values)InvalidateVisualTree(hud);}
    }
    private bool ApplyLiveSnapshot(JsonElement state,bool previousBattle,bool appearanceChanged)
    {
        if(previousBattle)
        {
            // The replacement can be healthy in the lobby before it has any battle
            // samples. Keep the existing rows, pins, and chart points intact.
            UpdateLiveStatus(state.Text("status"),state.Text("status_text"));
            if(appearanceChanged)
            {
                foreach(var (id,panel) in Panels)
                    UpdateLivePanel(id,panel,panel.View,Panels.Count>1);
                if (sideMode) RefreshSideRanking();
            }
            foreach(var hud in Huds.Values) hud.SetStatus(CurrentHudStatus);
            RefreshLiveAvailability();
            return false;
        }
        retainBattleSnapshot=false;
        Stage.Text=state.Text("stage").Length>0 ? state.Text("stage") : "关卡未知";
        Stage.ToolTip=state.Text("stage_detail").Length>0 ? state.Text("stage_detail") : null;
        var analysis = state.Get("live_analysis");
        var totals=state.Get("totals");
        ShowOverviewMetric(CurrentDps, analysis.Get("team_recent_dps"), analysis.Get("observed_team_recent_dps"));
        ShowOverviewMetric(AverageDps, analysis.Get("team_average_dps"), analysis.Get("observed_team_average_dps"));
        PeakDps.Text = OverviewNumber(analysis.Get("observed_peak_dps"));
        ShowOverviewMetric(TotalDamage, analysis.ValueKind == JsonValueKind.Object
            ? analysis.Get("team_total_damage") : totals.Get("damage"), analysis.Get("observed_team_total_damage"));
        UpdateLiveStatus(state.Text("status"),state.Text("status_text"));
        trendModel.Apply(state);
        bossTrendModel.Apply(state,state.Get("boss_live_analysis"));
        bossEffectiveTrendModel.Apply(state,state.Get("boss_effective_live_analysis"));
        double time = state.Get("game_time").TryNumber(double.NaN);
        int elapsed = double.IsFinite(time) ? (int)Math.Clamp(Math.Round(time, MidpointRounding.AwayFromZero), 0, int.MaxValue) : 0;
        Clock.Text = double.IsFinite(time) && time >= 0 ? $"{elapsed / 60:00}:{elapsed % 60:00}" : "—";
        var views=state.Get("panels").Items().ToArray();var ids=views.Select(v=>v.Get("config").Text("panel_id")).ToHashSet();
        bool panelLayoutChanged = !ids.SetEquals(Panels.Keys);
        foreach(string id in Panels.Keys.Where(x=>!ids.Contains(x)).ToArray())
        {
            PanelHost.Children.Remove(Panels[id]);Panels.Remove(id);CloseHud(id);
            if(activePanel==id){activePanel="";ResetLiveInspector();}
        }
        string battle=state.Text("battle_id");
        if(battle!=lastBattle){lastBattle=battle;ResetLiveInspector();foreach(var panel in Panels.Values)panel.ClearSelection();}
        foreach(var view in views)
        {
            string id=view.Get("config").Text("panel_id");
            if(!Panels.TryGetValue(id,out var panel))
            {
                panel=new StatisticPanel{Command=Command,HudRequested=id=>OpenHud(id),RateActionRequested=HandleRateAction};
                panel.PinRequested = owner =>
                {
                    activePanel = id;
                    LiveInspector.Pin(owner, Panels[id].View);
                    UpdateOperatorTrend(Panels[id].View);
                };
                Panels.Add(id,panel);PanelHost.Children.Add(panel);
            }
            UpdateLivePanel(id,panel,view,views.Length>1);
        }
        if (sideMode) RefreshSideRanking();
        RefreshHudLayoutTargets(views);
        RefreshHudFooter();
        RefreshLiveAvailability();
        return panelLayoutChanged;
    }
    private void UpdateBabelMasthead(string status,bool observing,string workerLabel)
    {
        bool waiting=status=="waiting" || State.Bool("battle_waiting") || State.Text("battle_id").Length==0;
        string title, subtitle;
        var readiness=PcReadiness;
        if(SamplingRejected)
        {
            title="采样暂不可用";
            subtitle=workerLabel;
        }
        else if(readiness.Active)
        {
            title=readiness.IsError ? "PC 监听异常" : "PC 事件采集";
            subtitle=readiness.Label;
        }
        else if(waiting)
        {
            title=UsingNativePc ? "PC 版快照" : observing ? "观察中" : "观察停止";
            subtitle="等待进入战斗";
        }
        else
        {
            string code=State.Text("stage_code"), name=State.Text("stage_name");
            if(code.Length==0 && name.Length==0 && State.Text("stage_raw").Length>0)
                code=State.Text("stage");
            title=name.Length>0 ? name : code.Length>0 ? code : "关卡未知";
            subtitle=code==title ? "" : code;
        }
        BabelMastheadTitle.Text=title;
        BabelMastheadStageCode.Text=subtitle;
        BabelMastheadSubtitle.Visibility=subtitle.Length>0 ? Visibility.Visible : Visibility.Collapsed;
        BabelMastheadHeading.ToolTip=subtitle.Length>0 ? $"{title} · {subtitle}" : title;
    }
    private void UpdateLivePanel(string id,StatisticPanel panel,JsonElement view,bool canDelete)
    {
        panel.Update(view,canDelete);
        if(PcReadiness.Active && panel.Rows.Items.Count==0)
        {
            panel.Empty.Text=PcReadiness.Label;
            panel.Empty.Visibility=Visibility.Visible;
        }
        if(SamplingRejected && panel.Rows.Items.Count==0)
        {
            panel.Empty.Text=State.Text("status_text");
            panel.Empty.Visibility=Visibility.Visible;
        }
        if(Huds.TryGetValue(id,out var hud))
            hud.Update(view,CurrentHudStatus);
        if(activePanel==id)
        {
            LiveInspector.Update(view);
            UpdateOperatorTrend(view);
        }
    }
    private void UpdateOperatorTrend(JsonElement view)
    {
        var config=view.Get("config");
        var owner=LiveInspector.Owner;
        if(!StatisticPanel.IsBossScope(config))
        {
            OperatorTrend.Bind(trendModel);
            OperatorTrend.SetOperatorScope("");
            OperatorTrend.SetOwner(owner);
            return;
        }
        bool effective=config.Bool("effective_only");
        var model=effective ? bossEffectiveTrendModel : bossTrendModel;
        OperatorTrend.Bind(model);
        OperatorTrend.SetOperatorScope(effective ? "首领有效伤害" : "首领伤害");
        bool hasPoints=view.Bool("boss_damage_available") && owner!=null &&
            model.Points.Any(point=>point.Operators.TryGetValue(owner,out var rate) && rate.HasValue);
        OperatorTrend.SetOwner(hasPoints ? owner : null);
    }
    private void RefreshLiveAvailability()
    {
        UpdateEventCaptureControl();
        MultiplayerEnabledSetting.IsEnabled=MultiplayerSupported && !multiplayerSettingPending && !workerUnavailable && !closingRequested && !quitting && !updateShutdownPreparing;
        bool available=!workerUnavailable && !ShowingPreviousBattle;
        AddPanelButton.IsEnabled=available;
        foreach(var panel in Panels.Values) panel.SetConfigurationAvailable(available);
        SideFriendly.SetConfigurationAvailable(available);
    }
    private void UpdateLiveStatus(string status,string workerLabel) =>
        AssignLiveStatus(status,workerLabel,PerformanceTimings.StaleState.Snapshot);
    private void AssignLiveStatus(string status,string workerLabel,PerformanceTimings.StaleState origin)
    {
        string observer=State.Text("observer_status");
        string coverage=State.Text("event_status");
        bool disabled=observer=="disabled" || (observer.Length==0 &&
            State.Get("layout").Get("event_observation").ValueKind==JsonValueKind.False);
        bool observing=!disabled && status is not ("disconnected" or "reconnecting" or "locating")
            && (observer=="ready" || (observer.Length==0 && coverage=="recording"));
        bool arkPieListening = UsingNativePc && status == "waiting" && observing &&
            EffectiveConnectionConfig.Text("native_pc_event_backend") == "native";
        UpdateBabelMasthead(status,observing,workerLabel);
        string phase=status switch
        {
            "waiting" => "等待进入战斗",
            "degraded" => "快照统计",
            _ => workerLabel,
        };
        (string label,Brush light) = UsingNativePc ? status switch
        {
            "sampling_rejected" => (workerLabel,StatusAmber),
            "stale" or "disconnected" => (workerLabel,StatusRed),
            "reconnecting" or "locating" => (workerLabel,StatusAmber),
            "waiting" when arkPieListening => ("ArkPie 已就绪 · 等待进入战斗",StatusGreen),
            "waiting" => ("PC 版 · 等待进入战斗",StatusAmber),
            "live" when ShowingCharacterCounters => (workerLabel,StatusAmber),
            "live" when coverage=="recording" && State.Text("native_counter_scope")=="events_only"
                => ("PC 版 · 逐次统计",StatusGreen),
            "live" or "degraded" => ("PC 版 · 累计统计",StatusGreen),
            _ => (workerLabel,StatusGray),
        } : status switch
        {
            "sampling_rejected" => (workerLabel,StatusAmber),
            "stale" or "disconnected" => (workerLabel,StatusRed),
            "reconnecting" => (workerLabel,StatusAmber),
            "locating" => (disabled ? workerLabel : "正在连接观察者",StatusAmber),
            _ when disabled => ($"观察已关闭·{phase}",StatusGray),
            _ when observer=="waiting_game_init" => ("等待游戏初始化",StatusAmber),
            _ when (observer is "failed" or "incompatible" or "stopped") ||
                   ((status is "waiting" or "live" or "degraded") && (coverage is "failed" or "gap"))
                => ($"观察中断·{phase}",StatusRed),
            _ when status!="degraded" && (observer=="ready" || coverage=="recording")
                => ($"观察中·{phase}",StatusGreen),
            "waiting" => ("等待连接观察者",StatusAmber),
            _ => ($"等待观察·{phase}",StatusAmber),
        };
        var readiness=PcReadiness;
        if(readiness.Active && !SamplingRejected && status is not ("stale" or "reconnecting"))
            (label,light)=(readiness.Label,readiness.IsError ? StatusRed : StatusAmber);
        if(ShowingPreviousBattle) label="上次快照 · "+label;
        Status.Text=label;
        PerformanceTimings.Shared.StatusAssigned(status=="stale" ? origin : PerformanceTimings.StaleState.Clear);
        StatusLight.Fill=light;
        StatusBadge.ToolTip=string.Join(" · ",new[] { label,Stage.Text,EventStatus.Text,ErrorText.Text }
            .Where(text=>text.Length>0));
        bool hasBattle = ShowingPreviousBattle || State.Text("battle_id").Length > 0 || trendModel.BattleId.Length > 0;
        UpdateWaitingTrend(status, label, hasBattle, arkPieListening && !readiness.Active);
    }

    private void UpdateWaitingTrend(string status, string label, bool hasBattle, bool arkPieListening)
    {
        bool waiting = !hasBattle && status is ("waiting" or "locating" or "reconnecting" or "disconnected" or "stale");
        WaitingTrend.Visibility = waiting ? Visibility.Visible : Visibility.Collapsed;
        CompactTrend.Visibility = waiting ? Visibility.Collapsed : Visibility.Visible;
        LiveOverviewFrame.MinHeight = waiting || Theme.IsBabel ? 0 : 304;
        bool hideEmptyMetrics = waiting && !Theme.IsBabel;
        CurrentMetric.Visibility = MetricCards.Visibility = hideEmptyMetrics ? Visibility.Collapsed : Visibility.Visible;
        if (waiting)
            WaitingTrendStatus.Text = arkPieListening ? "ArkPie 监听中" : label;
    }
    private static void InvalidateVisualTree(DependencyObject obj)
    {
        if(obj is UIElement ui) ui.InvalidateVisual();
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(obj);i++) InvalidateVisualTree(VisualTreeHelper.GetChild(obj,i));
    }
    private void InitializeSettings()
    {
        adbPathDetected=serialDetected=false;
        var config=State.Get(App.NativeHookCandidate ? "effective_connection_config" : "connection_config");AutoDetect.IsChecked=config.Bool("auto_detect");
        AdbPath.Text=config.Text("adb_path");Serial.Text=config.Text("serial");EventsEnabled.IsChecked=State.Get("layout").Bool("event_observation");
        NativeGameRoot.Text=config.Text("native_game_root");
        NativeEventBackend.SelectedIndex=config.Text("native_pc_event_backend")=="native" ? 1 : 0;
        NativeEventFeed.Text=config.Text("native_pc_event_feed");
        EventQueueMemory.Text=((int)State.Get("connection_config").Number("event_queue_memory_mib",1024)).ToString();
        ConnectionPlatform.SelectedIndex=config.Text("platform")=="native_pc" ? 1 : 0;
        UpdateConnectionForm();
    }
    private void UpdateEventQueueMemoryStatus()
    {
        var budget=State.Get("event_queue_memory");
        int saved=(int)State.Get("connection_config").Number("event_queue_memory_mib",1024);
        int configured=(int)budget.Number("configured_mib",saved);
        double effective=budget.Number("effective_mib",double.NaN);
        bool? supported=budget.Get("supported").ValueKind==JsonValueKind.False?false:budget.Get("supported").ValueKind==JsonValueKind.True?true:null;
        EventQueueMemoryStatus.Text=QueueMemoryStatusText(configured,effective,budget.Bool("applicable"),saved,supported);
    }
    internal static string QueueMemoryStatusText(int configured,double effective,bool applicable,int? savedMib=null,bool? supported=null)
    {
        string saved=savedMib is int value ? $"已保存 {value} MiB"+(value==configured?"":$" · 本次启动配置 {configured} MiB") : $"配置 {configured} MiB";
        if(!applicable) return saved+" · 当前后端未应用此预算";
        if(supported is false) return saved+" · 当前采集组件未提供预算回执，实际生效值未知";
        if(!double.IsFinite(effective)) return saved+" · 尚未确认实际生效值；下次游戏启动时应用";
        return saved+$" · 当前进程上限 {effective:0} MiB"+(effective==configured?"":" · 待下次游戏启动生效");
    }
    private async void SaveEventQueueMemory(object sender,RoutedEventArgs e)
    {
        if(!int.TryParse(EventQueueMemory.Text,System.Globalization.NumberStyles.None,
            System.Globalization.CultureInfo.InvariantCulture,out int value)||value<512||value>2048)
        { EventQueueMemoryStatus.Text="请输入 512–2048 MiB 的整数。";return; }
        await Command("event_queue_memory",new(){["value"]=value});
    }
    private void ConnectionPlatformChanged(object sender,SelectionChangedEventArgs e)
    {
        ConnectionFormChanged();
    }
    private void ConnectionAdbChanged(object sender,TextChangedEventArgs e)
    {
        ConnectionFormChanged();
    }
    private void NativeEventBackendChanged(object sender,SelectionChangedEventArgs e)
    {
        if (FridaEventNotes is not null && NativeEventFeedFields is not null)
            UpdateConnectionForm();
    }
    private void InvalidateConnectionDetection()
    {
        connectionDetection.Invalidate();
        Instances?.Items.Clear();
    }
    private void ConnectionFormChanged()
    {
        InvalidateConnectionDetection();
        if(MumuConnectionFields is null || NativeConnectionFields is null || EventsEnabled is null
           || MumuEventNotes is null || NativeEventNotes is null || FridaEventNotes is null
           || NativeEventFeedFields is null) return;
        UpdateConnectionForm();
    }
    private void UpdateConnectionForm()
    {
        bool native=SelectedConnectionPlatform=="native_pc";
        bool useFrida=SelectedNativeEventBackend=="frida";
        MumuConnectionFields.Visibility=native ? Visibility.Collapsed : Visibility.Visible;
        NativeConnectionFields.Visibility=native ? Visibility.Visible : Visibility.Collapsed;
        MumuEventNotes.Visibility=native ? Visibility.Collapsed : Visibility.Visible;
        NativeEventNotes.Visibility=native ? Visibility.Visible : Visibility.Collapsed;
        FridaEventNotes.Visibility=useFrida ? Visibility.Visible : Visibility.Collapsed;
        NativeHookNotes.Visibility=useFrida ? Visibility.Collapsed : Visibility.Visible;
        NativeEventFeedFields.Visibility=!useFrida && (App.CooperativeEventPackage || NativeEventFeed.Text.Length > 0)
            ? Visibility.Visible : Visibility.Collapsed;
        if (App.NativeHookCandidate)
        {
            DetectionNote.Text="PC ArkPie 实时事件采集。应用设置后等待监听就绪，再启动游戏。";
            return;
        }
        DetectionNote.Text=App.BridgeArguments.Any(x=>x is "--adb" or "--serial" or "--no-events"
            or "--frida-remote" or "--platform" or "--native-game-root" or "--native-pc-event-backend" or "--native-pc-event-feed")
            ? "本次启动含命令行覆盖；表单编辑长期设置，应用后以此处为准。"
            : native ? "" : "唯一可用实例会自动填入；多实例时请从列表中选择。";
    }
    private void ChooseNativeGameRoot(object sender,RoutedEventArgs e)
    {
        var dialog=new Microsoft.Win32.OpenFolderDialog {Title="选择明日方舟 PC 游戏目录"};
        if(Directory.Exists(NativeGameRoot.Text)) dialog.InitialDirectory=NativeGameRoot.Text;
        if(dialog.ShowDialog(this)==true) NativeGameRoot.Text=dialog.FolderName;
    }
    private void ChooseNativeEventFeed(object sender,RoutedEventArgs e)
    {
        var dialog=new Microsoft.Win32.OpenFileDialog {Title="选择事件数据文件", Filter="JSON Lines (*.jsonl)|*.jsonl"};
        if(File.Exists(NativeEventFeed.Text) && Path.GetDirectoryName(NativeEventFeed.Text) is string directory)
            dialog.InitialDirectory=directory;
        if(dialog.ShowDialog(this)==true) NativeEventFeed.Text=dialog.FileName;
    }
    private string ConfiguredAdbPath => adbPathDetected ? "" : AdbPath.Text.Trim();
    private string ConfiguredSerial => serialDetected && AutoDetect.IsChecked==true ? "" : Serial.Text.Trim();

    private void ConnectionInputEdited(object sender,TextChangedEventArgs e)
    {
        if(fillingDetectedConnection) return;
        if(sender==AdbPath)
        {
            adbPathDetected=false;
            ConnectionAdbChanged(sender,e);
        }
        if(sender==Serial) serialDetected=false;
    }
    private void FillDetectedValue(TextBox field,ref bool detected,string value)
    {
        if(!detected && !string.IsNullOrWhiteSpace(field.Text)) return;
        bool previous=fillingDetectedConnection;
        try
        {
            fillingDetectedConnection=true;
            if(field.Text!=value) field.Text=value;
        }
        finally{fillingDetectedConnection=previous;}
        detected=value.Length>0;
    }
    private void UpdateConnectionFromWorker(JsonElement diag)
    {
        if(SelectedConnectionPlatform!="mumu") return;
        var adb=diag.Get("adb_path");
        var serial=diag.Get("selected_serial");
        var target=(AdbPath:adb.ValueKind==JsonValueKind.Undefined ? null : adb.Text(),
                    Serial:serial.ValueKind==JsonValueKind.Undefined ? null : serial.Text());
        if(target is (null,null)) return;
        // Polls can repeat an earlier worker target after an explicit scan.
        if(workerConnectionTarget==target) return;
        workerConnectionTarget=target;
        if(target.AdbPath is { } adbValue) FillDetectedValue(AdbPath,ref adbPathDetected,adbValue);
        if(target.Serial is { } serialValue) FillDetectedValue(Serial,ref serialDetected,serialValue);
    }
    private void OnResize(object sender, SizeChangedEventArgs e)
    {
        if(sideMode) return;
        QueueWorkAreaLayout();
        ScheduleSave();
    }
    private void QueueWorkAreaLayout()
    {
        if (WindowSurface == null || workAreaLayout?.Status == DispatcherOperationStatus.Pending) return;
        workAreaLayout = Dispatcher.InvokeAsync(() =>
        {
            var insets = new Thickness();
            if (WindowState == WindowState.Maximized && PresentationSource.FromVisual(WindowSurface) != null)
            {
                // WindowChrome can extend the client past the taskbar. Measure the overlap in the
                // same coordinate system as the content, including the current monitor's DPI.
                var work = Forms.Screen.FromHandle(Native.Handle(this)).WorkingArea;
                var topLeft = WindowSurface.PointFromScreen(new Point(work.Left, work.Top));
                var bottomRight = WindowSurface.PointFromScreen(new Point(work.Right, work.Bottom));
                insets = new Thickness(
                    Math.Max(0, topLeft.X), Math.Max(0, topLeft.Y),
                    Math.Max(0, WindowSurface.ActualWidth - bottomRight.X),
                    Math.Max(0, WindowSurface.ActualHeight - bottomRight.Y));
            }
            ContentRoot.Margin = insets;
        }, DispatcherPriority.Loaded);
    }
    private void ArrangePanels()
    {
        if (sideMode || PanelHost == null || HistoryDetailHost == null || ContentRoot.ActualWidth <= 0) return;
        double width = ContentRoot.ActualWidth;
        bool narrow = width < 1100;
        bool wide = width >= 1320;
        bool scrollLive = narrow || ContentRoot.ActualHeight < (wide ? 640 : 960);
        bool narrowOverview = width < 920;
        NavigationColumn.Width = new GridLength(Theme.IsBabel ? (narrow ? 86 : 184) : (narrow ? 92 : 208));
        BrandBadge.Width = NavigationColumn.Width.Value - (narrow ? 5 : 6);
        if (narrow) Skin.Padding = new Thickness(8, 24, Theme.IsBabel ? 20 : 27, 4);
        else Skin.ClearValue(Control.PaddingProperty);
        ArrangeThemeArtwork(narrow);
        foreach (var (button, label) in new[] { (LiveNav, LiveNavLabel), (HistoryNav, HistoryNavLabel), (EnemyNav, EnemyNavLabel), (MultiplayerNav, MultiplayerNavLabel), (SettingsNav, SettingsNavLabel) })
        {
            button.HorizontalContentAlignment = narrow ? HorizontalAlignment.Center : HorizontalAlignment.Left;
            label.Visibility = narrow ? Visibility.Collapsed : Visibility.Visible;
        }
        ArrangeOverview(narrowOverview, width < 710);

        EnemySummaryColumn.Width = wide ? new GridLength(22, GridUnitType.Star) : new GridLength(0);
        RankingColumn.Width = new GridLength(41, GridUnitType.Star);
        RankingColumn.MinWidth = width >= 1380 ? 495 : 0;
        DetailColumn.Width = wide ? new GridLength(37, GridUnitType.Star) : new GridLength(narrow ? 0 : 340);
        LivePage.VerticalScrollBarVisibility = scrollLive ? ScrollBarVisibility.Hidden : ScrollBarVisibility.Disabled;
        LiveBodyFirstRow.Height = wide && !scrollLive ? new GridLength(1, GridUnitType.Star) : GridLength.Auto;
        LiveBodySecondRow.Height = wide ? new GridLength(0) : scrollLive
            ? GridLength.Auto : new GridLength(1, GridUnitType.Star);
        LiveBodyThirdRow.Height = narrow ? GridLength.Auto : new GridLength(0);
        Grid.SetColumnSpan(EnemySummary, wide ? 1 : 3);
        EnemySummary.Margin = wide ? new Thickness(0, 0, 5, 0) : new Thickness(0, 0, 0, 5);
        Grid.SetRow(RankingFrame, wide ? 0 : 1);
        Grid.SetColumnSpan(RankingFrame, narrow ? 2 : 1);
        RankingFrame.Margin = narrow ? new Thickness(0) : new Thickness(0, 0, 5, 0);
        Grid.SetColumn(LiveDetail, narrow ? 1 : 2);
        Grid.SetColumnSpan(LiveDetail, narrow ? 2 : 1);
        Grid.SetRow(LiveDetail, wide ? 0 : narrow ? 2 : 1);
        LiveDetail.Margin = narrow ? new Thickness(0, 5, 0, 0) : new Thickness(0);
        RankingScroll.MaxHeight = scrollLive ? 390 : double.PositiveInfinity;
        LiveDetailScroll.MaxHeight = scrollLive ? 440 : double.PositiveInfinity;
        foreach (var panel in Panels.Values)
        {
            panel.Width = double.NaN;
            panel.SetReferenceStyle(wide);
        }
        FitLivePanels();
        ArrangeHistory();
        ArrangeEnemyPage();
        bool stackedSettings = width < 1000;
        SettingsRightColumn.Width = stackedSettings ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        Grid.SetColumn(ConnectionEventForm, stackedSettings ? 0 : 1);
        Grid.SetRow(ConnectionEventForm, stackedSettings ? 1 : 0);
        SettingsConnectionColumn.Margin = new Thickness(0, 0, stackedSettings ? 0 : 12, 0);
        SettingsActionColumn.Width = stackedSettings ? new GridLength(0) : GridLength.Auto;
        Grid.SetColumn(SettingsApplyActions, stackedSettings ? 0 : 1);
        Grid.SetRow(SettingsApplyActions, stackedSettings ? 1 : 0);
        SettingsApplyActions.Margin = new Thickness(stackedSettings ? 0 : 24, stackedSettings ? 12 : 0, 0, 0);
    }
    private void ArrangeOverview(bool narrowOverview, bool twoMetricColumns)
    {
        MetricCards.Columns = twoMetricColumns ? 2 : 4;
        if (Theme.IsBabel)
        {
            OverviewTrendColumn.Width = new GridLength(narrowOverview ? 151 : 236);
            OverviewStatsColumn.Width = new GridLength(1, GridUnitType.Star);
            Grid.SetColumn(CurrentMetric, 1);
            Grid.SetColumn(MetricCards, 0);
            Grid.SetColumnSpan(MetricCards, 2);
            Grid.SetRow(MetricCards, 1);
            BabelMastheadSurface.Height = narrowOverview ? 112 : 145;
            BabelMastheadVeilLayer.SetResourceReference(Border.BackgroundProperty,
                narrowOverview ? "BabelMastheadVeilCompact" : "BabelMastheadVeil");
            BabelMastheadHeading.Margin = new Thickness(narrowOverview ? 14 : 22, 0, 8, 0);
            BabelMastheadTitle.FontSize = narrowOverview ? 48 : 72;
            BabelMastheadTitle.LineHeight = BabelMastheadTitle.FontSize;
            CurrentMetric.Margin = new Thickness(8, 0, 12, 0);
            CurrentDps.FontSize = narrowOverview ? 35 : 55;
            return;
        }
        OverviewTrendColumn.Width = new GridLength(1.69, GridUnitType.Star);
        OverviewStatsColumn.Width = narrowOverview ? new GridLength(0) : new GridLength(4.15, GridUnitType.Star);
        Grid.SetColumn(CurrentMetric, 0);
        Grid.SetColumn(MetricCards, narrowOverview ? 0 : 1);
        Grid.SetColumnSpan(MetricCards, 1);
        Grid.SetRow(MetricCards, narrowOverview ? 1 : 0);
        CurrentMetric.Margin = new Thickness(4, 0, 4, narrowOverview ? 4 : 0);
        if (Theme.IsModern) CurrentDps.ClearValue(TextBlock.FontSizeProperty);
        else CurrentDps.FontSize = 39;
    }
    private void FitLivePanels()
    {
        bool fill = LivePage.VerticalScrollBarVisibility == ScrollBarVisibility.Disabled;
        double panelHeight = fill ? RankingScroll.ActualHeight / Math.Max(1,Panels.Count) : 0;
        foreach (var panel in Panels.Values) panel.FitRankingRows(panelHeight);
        double trendHeight = fill ? LiveDetailScroll.ActualHeight - LiveInspector.ActualHeight - OperatorTrend.Margin.Top : 0;
        OperatorTrend.FitOperatorChart(trendHeight);
    }
    private void ArrangeHistory()
    {
        bool stacked = ContentRoot.ActualWidth < 850;
        HistoryListColumn.Width = new GridLength(historyHidden || stacked ? 0 : 285);
        HistoryListRow.Height = new GridLength(!historyHidden && stacked ? 198 : 0);
        Grid.SetRow(HistoryListBorder, stacked ? 0 : 1);
        Grid.SetColumnSpan(HistoryListBorder, stacked ? 2 : 1);
        HistoryListBorder.Margin = stacked ? new Thickness(20, 0, 20, 8) : new Thickness(20, 0, 10, 12);
        HistoryDetailHost.Margin = new Thickness(historyHidden || stacked ? 20 : 0, 0, 20, 12);
    }
    private void ArrangeEnemyPage()
    {
        bool stacked = ContentRoot.ActualWidth < 920;
        EnemyMetrics.Columns = ContentRoot.ActualWidth < 730 ? 2 : 4;
        EnemyPageScroll.VerticalScrollBarVisibility = stacked ? ScrollBarVisibility.Hidden : ScrollBarVisibility.Disabled;
        EnemyChartColumn.Width = stacked ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        EnemyRosterRow.Height = stacked ? new GridLength(300) : new GridLength(1, GridUnitType.Star);
        EnemyChartRow.Height = new GridLength(stacked ? 312 : 0);
        Grid.SetColumn(EnemyChartHost, stacked ? 0 : 1);
        Grid.SetRow(EnemyChartHost, stacked ? 1 : 0);
        EnemyRosterHost.Margin = stacked ? new Thickness(0, 0, 0, 8) : new Thickness(0, 0, 12, 0);
    }
    private void ApplyThemeArtwork()
    {
        bool loneTrail = Theme.IsLoneTrail;
        bool modern = Theme.IsModern;
        string palette = Theme.Key switch
        {
            Theme.People => "People",
            Theme.Babel => "Babel",
            Theme.LoneTrailModern => "LoneTrailModern",
            _ => "LoneTrail"
        };
        var shell = new ResourceDictionary
        {
            Source = new Uri($"pack://application:,,,/Themes/MainWindow.{palette}.xaml")
        };
        Resources.MergedDictionaries.Clear();
        Resources.MergedDictionaries.Add(shell);
        TitleBar.Background = modern ? (Brush)FindResource("ChromeBrandSurface") : Brushes.Transparent;
        HeaderArtwork.Opacity = modern ? .28 : 1;
        LiveInspector.RefreshTheme();
        ApplyShellLayout();
        PageTitle.SetResourceReference(TextBlock.ForegroundProperty, Theme.IsPeople ? "SubpageHeadingInk" : "HeroInk");
        PageSubtitle.SetResourceReference(TextBlock.ForegroundProperty, Theme.IsPeople ? "SubpageHeadingInk" : "HeroMuted");
        Skin.Resources["Focus"] = Theme.Resource("FocusOnDark");
        if (Theme.IsBabel) ChromeControls.Resources["Focus"] = Theme.Resource("FocusOnDark");
        else ChromeControls.Resources.Remove("Focus");
        HeaderArtwork.Visibility = loneTrail ? Visibility.Visible : Visibility.Collapsed;
        PeoplePennant.Visibility = Theme.IsPeople ? Visibility.Visible : Visibility.Collapsed;
        BabelTitlebarSurface.Visibility = BabelSidebarMark.Visibility =
            Theme.IsBabel ? Visibility.Visible : Visibility.Collapsed;
        bool offline = App.BridgeArguments.Contains("--offline");
        SystemTitle.Visibility = Theme.Key == Theme.LoneTrail || App.NativeHookCandidate ? Visibility.Visible : Visibility.Collapsed;
        SystemTitle.Text = "COMBAT DPS ANALYSIS SYSTEM";
        ModeLabel.Visibility = offline || Theme.Key == Theme.LoneTrail || App.NativeHookCandidate ? Visibility.Visible : Visibility.Collapsed;
        ModeLabel.Text = offline ? "离线验收 · 合成数据 · 不访问游戏"
            : "ARKDPS / ORBITAL CONSOLE";
        ModeLabel.ToolTip = null;
        ArrangeThemeArtwork(ContentRoot.ActualWidth is > 0 and < 1100);
    }

    private void ApplyShellLayout()
    {
        bool babel = Theme.IsBabel;
        bool loneTrail = Theme.IsLoneTrail;
        bool modern = Theme.IsModern;
        Resources["FrameBodyBorderThickness"] = new Thickness(modern ? 0 : 1);
        foreach (var frame in new[] { LiveOverviewFrame, EnemySummary, RankingFrame, LiveDetail })
            frame.SetResourceReference(StyleProperty, babel ? "BabelResearchFrame" : "ResearchFrame");
        foreach (var button in new[] { LiveNav, EnemyNav, MultiplayerNav, HistoryNav, SettingsNav })
            button.SetResourceReference(StyleProperty, babel ? "BabelResearchNav" : "ResearchNav");
        foreach (Border metric in MetricCards.Children)
            metric.SetResourceReference(StyleProperty, babel ? "BabelSecondaryMetric" : modern ? "LoneTrailMetric" : "ResearchMetric");
        foreach (var reading in new[] { AverageDps, PeakDps, Clock, TotalDamage })
            reading.SetResourceReference(StyleProperty, modern ? "LoneTrailReadout" : "ResearchReadout");
        CurrentMetric.SetResourceReference(StyleProperty, babel ? "BabelCurrentMetric" : modern ? "LoneTrailCurrentMetric" : "ResearchCurrentMetric");
        CurrentDps.SetResourceReference(StyleProperty, modern ? "ReadoutHero" : "ResearchReadout");

        BabelMastheadSurface.Visibility = BabelMastheadHeading.Visibility = BabelMetricStrip.Visibility =
            babel ? Visibility.Visible : Visibility.Collapsed;
        CurrentMetricPulse.Visibility = CurrentMetricUnit.Visibility = babel ? Visibility.Collapsed : Visibility.Visible;
        LiveOverviewFrame.Padding = babel ? new Thickness(8, 2, 8, 5) : new Thickness(22, 7, 14, 5);
        LiveOverviewFrame.MinHeight = babel ? 0 : 304;
        LiveFrameTitle.Text = babel ? "实时战况" : modern ? "实时 DPS" : "实时DPS / LIVE DPS";
        EnemySummary.Header = sideMode || babel || modern ? "敌方单位" : "敌方单位 / ENEMY UNIT";
        RankingFrame.Header = babel || modern ? "干员 DPS 排行" : "干员DPS排行 / OPERATOR DPS RANKING";
        LiveDetail.Header = babel || modern ? "干员详情" : "干员详情 / OPERATOR DETAIL";
        if (babel)
        {
            CurrentMetricLabel.SetResourceReference(TextBlock.ForegroundProperty, "BabelPaperMuted");
            CurrentDps.SetResourceReference(TextBlock.ForegroundProperty, "BabelPaperInk");
        }
        else
        {
            CurrentMetricLabel.ClearValue(TextBlock.ForegroundProperty);
            CurrentDps.ClearValue(TextBlock.ForegroundProperty);
        }
    }
    private void ArrangeThemeArtwork(bool narrow)
    {
        bool loneTrail = Theme.IsLoneTrail;
        ChromeDescription.Visibility = (App.NativeHookCandidate || ContentRoot.ActualWidth >= 740) && ModeLabel.Visibility == Visibility.Visible
            ? Visibility.Visible : Visibility.Collapsed;
        BrandMark.Visibility = loneTrail && !narrow ? Visibility.Visible : Visibility.Collapsed;
        CompactBrandMark.Visibility = loneTrail && narrow ? Visibility.Visible : Visibility.Collapsed;
        PeopleBrandMark.Visibility = Theme.IsPeople && !narrow ? Visibility.Visible : Visibility.Collapsed;
        PeopleCompactBrandMark.Visibility = Theme.IsPeople && narrow ? Visibility.Visible : Visibility.Collapsed;
        BabelBrandMark.Visibility = Theme.IsBabel && !narrow ? Visibility.Visible : Visibility.Collapsed;
        BabelCompactBrandMark.Visibility = Theme.IsBabel && narrow ? Visibility.Visible : Visibility.Collapsed;
        ChromeLab.Visibility = Theme.Key == Theme.LoneTrail && ContentRoot.ActualWidth >= 940 ? Visibility.Visible : Visibility.Collapsed;
        SideLab.Visibility = SideLabName.Visibility = loneTrail && !narrow ? Visibility.Visible : Visibility.Collapsed;
    }
    private void ResetLiveInspector()
    {
        LiveInspector.Reset();
        OperatorTrend.SetOwner(null);
        OperatorTrend.Visibility = Visibility.Collapsed;
    }
    private string DisplayedBattleId=>ShowingPreviousBattle ? lastBattle : State.Text("battle_id");
    private void UpdateEnemySummary()
    {
        TargetSummary.Update(DisplayedBattleId,shownEnemy,EnemyStatusText.Text);
    }
    private void ScheduleSave()
    {
        if (!initialized || applying || quitting || closingRequested || updateShutdownPreparing) return;
        RememberNormalGeometry();
        save.Stop();
        save.Start();
    }
    private void RememberNormalGeometry()
    {
        if (!sideMode && Native.NormalGeometry(this) is { } bounds)
            normalGeometry = bounds;
    }
    internal async Task SavePlacement()
    {
        if(!initialized || bridge==null) return;
        await Command("placement",PlacementFields());
    }
    private Dictionary<string,object?> PlacementFields()
    {
        RememberNormalGeometry();
        return new(){["gui"]=normalGeometry,
            ["huds"]=Huds.Values.Select(h=>h.Placement()).ToArray(),["side_mode"]=sideMode};
    }
    internal void OpenHud(string id,JsonElement placement=default)
    {
        if(!Panels.ContainsKey(id)) return;
        if(Huds.TryGetValue(id,out var existing))
        {
            RefreshHudFooter(id);
            if(!existing.Locked) existing.Activate();
            return;
        }
        var hud=new HudWindow(id){SaveScale=style=>SaveHudLayout(id,style)};
        hud.Panel.RateActionRequested=HandleRateAction;Huds.Add(id,hud);
        hud.PlacementChanged+=()=>
        {
            if(HudFooterTarget.SelectedValue is string selected && selected==id) SyncHudFooter();
            ScheduleSave();
        };
        hud.ClosedByUser+=()=>
        {
            Huds.Remove(id);
            RefreshHudFooter();
            if(!closingRequested && Huds.Count==0 && (!IsVisible || WindowState==WindowState.Minimized)) ShowGui();
            ScheduleSave();
        };
        var profile=ReadHudLayout(id);
        if(profile!=null) hud.ApplyHudLayout(profile);
        hud.Update(Panels[id].View,CurrentHudStatus);
        hud.Show();
        if(placement.ValueKind==JsonValueKind.Object) hud.RestorePlacement(placement,profile!=null);
        RefreshHudFooter(id);
        ScheduleSave();
    }
    private HudLayout? ReadHudLayout(string panelId)
    {
        var profile=State.Get("layout").Get("hud_styles").Get(panelId);
        return profile.ValueKind==JsonValueKind.Object ? HudLayout.FromJson(profile) : null;
    }

    private void RefreshHudLayoutTargets(JsonElement[] views)
    {
        var choices=views.Select((view,index)=>new HudLayoutTargetItem(
            view.Get("config").Text("panel_id"),$"{index+1}. {view.Text("title")}")).ToArray();
        if(HudLayoutTarget.ItemsSource is HudLayoutTargetItem[] old && old.SequenceEqual(choices)) return;
        string? selected=(HudLayoutTarget.SelectedItem as HudLayoutTargetItem)?.Id;
        HudLayoutTarget.ItemsSource=choices;
        HudLayoutTarget.SelectedItem=choices.FirstOrDefault(item=>item.Id==selected) ?? choices.FirstOrDefault();
        EditHudLayoutButton.IsEnabled=choices.Length>0;
    }

    private void EditHudLayoutClick(object sender,RoutedEventArgs e)
    {
        if(HudLayoutTarget.SelectedItem is not HudLayoutTargetItem item ||
           !Panels.TryGetValue(item.Id,out var panel)) return;
        var initial=ReadHudLayout(item.Id) ?? HudLayout.Default;
        if(Huds.TryGetValue(item.Id,out var hud))
            initial=hud.LayoutProfile with {Width=hud.BaseWidth};
        var editor=new HudLayoutEditor(item.Label,panel.View,initial,style=>SaveHudLayout(item.Id,style)){Owner=this};
        editor.ShowDialog();
    }

    internal async Task<bool> SaveHudLayout(string panelId,HudLayout? layout)
    {
        if(bridge==null || closingRequested || !Panels.ContainsKey(panelId)) return false;
        await Command("hud_style",new(){["panel_id"]=panelId,["style"]=layout});
        if(ReadHudLayout(panelId)!=layout || !Panels.ContainsKey(panelId)) return false;
        if(Huds.TryGetValue(panelId,out var hud))
        {
            hud.ApplyHudLayout(layout ?? HudLayout.Default);
            ScheduleSave();
        }
        return true;
    }

    private void CloseHud(string id)
    {
        if(!Huds.Remove(id,out var hud)) return;
        hud.SuppressClose=true;
        hud.Close();
        RefreshHudFooter();
    }
    private void RefreshHudFooter(string? preferredId=null)
    {
        if(Huds.Count==0)
        {
            HudFooterTarget.ItemsSource=null;
            HudFooterControls.Visibility=Visibility.Collapsed;
            HudFooterTarget.Visibility=Visibility.Collapsed;
            return;
        }
        var choices=PanelHost.Children.OfType<StatisticPanel>()
            .Select((panel,index)=>new HudLayoutTargetItem(panel.PanelId,$"HUD {index+1}"))
            .Where(item=>Huds.ContainsKey(item.Id)).ToArray();
        var previous=HudFooterTarget.SelectedValue as string;
        if(HudFooterTarget.ItemsSource is not HudLayoutTargetItem[] old || !old.SequenceEqual(choices))
            HudFooterTarget.ItemsSource=choices;
        HudFooterTarget.SelectedValue=choices.FirstOrDefault(item=>item.Id==(preferredId??previous))?.Id
            ?? choices.FirstOrDefault()?.Id;
        HudFooterControls.Visibility=Visibility.Visible;
        HudFooterTarget.Visibility=choices.Length>1 ? Visibility.Visible : Visibility.Collapsed;
        SyncHudFooter();
    }
    private void HudFooterSelectionChanged(object sender,SelectionChangedEventArgs e)=>SyncHudFooter();
    private void SyncHudFooter()
    {
        if(HudFooterTarget.SelectedValue is not string id || !Huds.TryGetValue(id,out var hud)) return;
        syncingHudFooter=true;
        try
        {
            HudFooterLock.Content=hud.Locked ? "解锁 HUD" : "锁定 HUD";
            HudFooterOpacity.Value=Math.Round((1-hud.Opacity)*100);
        }
        finally{syncingHudFooter=false;}
    }
    private void ToggleFooterHudLock(object sender,RoutedEventArgs e)
    {
        if(HudFooterTarget.SelectedValue is string id) ToggleLock(id);
    }
    private void FooterHudOpacityChanged(object sender,RoutedPropertyChangedEventArgs<double> e)
    {
        if(!syncingHudFooter && HudFooterTarget?.SelectedValue is string id && Huds.TryGetValue(id,out var hud))
            hud.SetOpacity(1-e.NewValue/100);
    }
    private void ToggleLock(string id)
    {
        if(!Huds.TryGetValue(id,out var hud))return;
        try{hud.SetLocked(!hud.Locked);}
        catch(Exception ex){MessageBox.Show(this,ex.Message,"HUD 锁定失败");}
    }
    private void UnlockAll(object sender,RoutedEventArgs e)
    {
        foreach(string id in Huds.Keys.ToArray())if(Huds[id].Locked)ToggleLock(id);
    }
    private async void Navigate(object sender,RoutedEventArgs e)=>await Navigate((string)((Button)sender).Tag);
    internal async Task Navigate(string page)
    {
        if(page=="multiplayer" && !MultiplayerActive) return;
        route=page;LivePage.Visibility=page=="live" ? Visibility.Visible : Visibility.Collapsed;
        HistoryPage.Visibility=page=="history" ? Visibility.Visible : Visibility.Collapsed;
        EnemyPageScroll.Visibility=page=="enemies" ? Visibility.Visible : Visibility.Collapsed;
        MultiplayerPage.Visibility=page=="multiplayer" ? Visibility.Visible : Visibility.Collapsed;
        SettingsPage.Visibility=page=="settings" ? Visibility.Visible : Visibility.Collapsed;
        bool live=page=="live";
        SubpageHeader.Visibility = live ? Visibility.Collapsed : Visibility.Visible;
        SubpageReconnectButton.Visibility = page == "settings" ? Visibility.Visible : Visibility.Collapsed;
        PageTitle.Text=page switch{"history"=>"历史战绩","enemies"=>"敌情","multiplayer"=>"卫戍队友DPS","settings"=>"设置",_=>"实时战况"};
        PageSubtitle.Text=page switch{"history"=>"本地战绩 · 搜索与导出","enemies"=>"已入场敌人 · 属性与血量走势","multiplayer"=>"本小局队友输出 · 分玩家查看干员","settings"=>"显示与采集连接",_=>"团队输出与干员详情"};
        SetNavState(page);
        ArrangePanels();
        // The list is a pull cache owned by Python: re-read it on every entry so a
        // battle finished a moment ago is visible without pressing 刷新.
        if(page=="history") await Command("history_refresh");
    }
    private void SetNavState(string page)
    {
        foreach(var (button,tag) in new[]{(LiveNav,"live"),(HistoryNav,"history"),(EnemyNav,"enemies"),(MultiplayerNav,"multiplayer"),(SettingsNav,"settings")})
        {
            bool active=tag==page;
            button.SetResourceReference(Control.BackgroundProperty, active ? "ShellNavActive" : "Sidebar");
            button.Foreground=active?Theme.Resource("SidebarInk"):Theme.Resource("SidebarMuted");
            if (Theme.IsBabel)
            {
                if (active) button.SetResourceReference(Control.BorderBrushProperty, "ShellNavSelectedEdge");
                else button.BorderBrush = Brushes.Transparent;
                button.BorderThickness = new Thickness(2, 0, 0, 0);
            }
            else if (Theme.IsModern)
            {
                button.SetResourceReference(Control.BorderBrushProperty, "ShellNavSelectedEdge");
                button.BorderThickness = active ? new Thickness(3, 0, 0, 0) : new Thickness(0);
            }
            else
            {
                button.SetResourceReference(Control.BorderBrushProperty, active ? "ShellNavSelectedEdge" : "SidebarLine");
                button.BorderThickness = new Thickness(active ? 2 : 1);
            }
        }
    }
    private static void ShowOverviewMetric(TextBlock text,JsonElement exact,JsonElement observed)
    {
        bool partial=exact.ValueKind!=JsonValueKind.Number && observed.ValueKind==JsonValueKind.Number;
        text.Text=OverviewNumber(partial ? observed : exact)+(partial ? "*" : "");
        text.ToolTip=partial ? "仅汇总已核实数据 · 统计失败占比未知" : null;
    }

    private static string OverviewNumber(JsonElement value) =>
        value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out double number) && double.IsFinite(number)
            ? Math.Round(number, MidpointRounding.AwayFromZero).ToString("N0", System.Globalization.CultureInfo.InvariantCulture) : "—";
    private async void AddPanel(object sender,RoutedEventArgs e)=>await Command("panel_add");
    private async void OpenConnectionSettings(object sender, RoutedEventArgs e) => await Navigate("settings");
    private void OpenRankingFooterMenu(object sender, RoutedEventArgs e)
    {
        RankingFooterMenuButton.ContextMenu.PlacementTarget = RankingFooterMenuButton;
        RankingFooterMenuButton.ContextMenu.IsOpen = true;
    }
    private void MinimizeWindow(object sender, RoutedEventArgs e)
    {
        sideMinimizedWithPlayer = false;
        WindowState = WindowState.Minimized;
    }
    private void ToggleMaximizeWindow(object sender, RoutedEventArgs e) =>
        WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;
    private void DragTitleBar(object sender, MouseButtonEventArgs e)
    {
        if (e.ClickCount == 2) ToggleMaximizeWindow(sender, e);
        else if (WindowState == WindowState.Normal)
        {
            try { DragMove(); }
            catch (InvalidOperationException) { }
        }
    }
    // 事件不可用时的恢复入口：重试会重新连接采集（不重启应用）；否则打开连接设置。
    private async void HandleRateAction(string action)
    {
        if(action=="retry"){ShowGui();await Navigate("live");await ReconnectObserver();}
        else if(action=="settings")
        {
            ShowGui();
            bool restoreFullPanel = sideMode;
            SetSideMode(false);
            await Navigate("settings");
            if (restoreFullPanel) await SavePlacement();
        }
    }
    private async void Rescan(object sender,RoutedEventArgs e)=>await ReconnectObserver();
    private Task ReconnectObserver()
    {
        if(closingRequested || quitting || updateShutdownPreparing) return Task.CompletedTask;
        if(recoveryTask is {IsCompleted:false}) return recoveryTask;
        if(bridge is {CanSend:true} && !workerUnavailable) return Command("rescan");
        return recoveryTask=RecoverWorker(automatic:false);
    }
    private async Task RecoverWorker(bool automatic)
    {
        poll.Stop();
        save.Stop();
        workerUnavailable=true;
        retainBattleSnapshot=lastBattle.Length>0;
        LiveReconnectButton.IsEnabled=SubpageReconnectButton.IsEnabled=false;
        var stop=recoveryCancellation.Token;
        try
        {
            do
            {
                int attempt=automatic ? ++automaticRecoveryAttempts : 1;
                string reconnect=UsingNativePc ? "连接采集器" : "连接观察者";
                string progress=automatic ? $"正在自动重{reconnect} · {attempt}/{MaxAutomaticRecoveryAttempts}" : "正在重"+reconnect;
                MarkDataStale("reconnecting",progress+" · 保留最后有效记录");
                HistoryNotice.Text=Status.Text;
                ConnectionStatusSummary.Text=Status.Text;
                ConnectionObserverStatus.Text=ErrorText.Text;
                ConnectionDiagnostics.Text=Status.Text+"\n"+ErrorText.Text;
                if(attempt>1) await Task.Delay(TimeSpan.FromSeconds(attempt-1),stop);
                try
                {
                    var state=await RestoreWorkerSnapshot(stop);
                    workerUnavailable=false;
                    lastPollError=null;
                    try {ApplyState(state);}
                    catch(Exception ex){ReportSnapshotFailure(ex);}
                    ScheduleSave();
                    poll.Start();
                    return;
                }
                catch(OperationCanceledException) when(stop.IsCancellationRequested){return;}
                catch(Exception ex)
                {
                    workerUnavailable=true;
                    RecordUiError(ex);
                    ErrorText.Text=ex.Message;
                }
            }
            while(automatic && automaticRecoveryAttempts<MaxAutomaticRecoveryAttempts && !stop.IsCancellationRequested);
            if(!stop.IsCancellationRequested)
                ShowWorkerUnavailable(ErrorText.Text,automatic ? "自动重连失败" : "重连失败");
        }
        catch(OperationCanceledException) when(stop.IsCancellationRequested){}
        finally{LiveReconnectButton.IsEnabled=SubpageReconnectButton.IsEnabled=true;}
    }
    private async Task<JsonElement> RestoreWorkerSnapshot(CancellationToken stop)
    {
        stop.ThrowIfCancellationRequested();
        var retired=bridge;
        bridge=null;
        if(retired!=null)
        {
            try {await retired.DisposeAsync();}
            catch(Exception ex){RecordUiError(ex);}
        }
        stop.ThrowIfCancellationRequested();
        var replacement=new BridgeClient(App.Root,App.Python,App.BridgeArguments.ToArray(),App.StateDirectory,
            GameAssetPortraits.Pin(App.Root));
        bridge=replacement;
        var timeout=TimeSpan.FromSeconds(5);
        await replacement.ConnectAsync(cancellationToken:stop);
        stop.ThrowIfCancellationRequested();
        GameAssetPortraits.Bind(replacement.Hello.Get("game_assets"));
        var reply=await replacement.RequestAsync("snapshot",timeoutOverride:timeout);
        stop.ThrowIfCancellationRequested();
        var state=reply.Get("state");
        string selected=HistorySelectionId;
        if(selected.Length>0 && selected!=state.Get("history_selected").Text("battle_id") &&
           state.Get("history").Items().Any(item=>item.Text("battle_id")==selected))
        {
            reply=await replacement.RequestAsync("history_select",new(){["battle_id"]=selected},timeout);
            stop.ThrowIfCancellationRequested();
            state=reply.Get("state");
        }
        JsonElement historyConfig=HistoryRecoveryConfig;
        if(historyConfig.ValueKind==JsonValueKind.Object &&
           state.Get("history_selected").Get("view").Get("config") is {ValueKind:JsonValueKind.Object} restored &&
           !JsonElement.DeepEquals(historyConfig,restored))
        {
            reply=await replacement.RequestAsync("history_config",new(){["config"]=historyConfig},timeout);
            stop.ThrowIfCancellationRequested();
            state=reply.Get("state");
        }
        return state;
    }
    private async void SkinChanged(object sender,SelectionChangedEventArgs e)
    {
        if(applying || !initialized || Skin.SelectedItem is not ComboBoxItem item)return;
        await Command("theme",new(){["theme"]=item.Tag});
    }
    private async void NumberUnitsChanged(object sender, SelectionChangedEventArgs e)
    {
        if (applying || !initialized || NumberUnits.SelectedItem is not ComboBoxItem item) return;
        await Command("number_units", new() { ["number_units"] = item.Tag });
    }
    private async void MultiplayerEnabledChanged(object sender,RoutedEventArgs e)
    {
        if(applying || !initialized || multiplayerSettingPending) return;
        if(!MultiplayerSupported)
        {
            MultiplayerEnabledSetting.IsChecked=MultiplayerEnabled;
            return;
        }
        bool enabled=MultiplayerEnabledSetting.IsChecked==true;
        multiplayerSettingPending=true;
        RefreshLiveAvailability();
        try { await Command("multiplayer_enabled",new(){["enabled"]=enabled}); }
        finally
        {
            multiplayerSettingPending=false;
            MultiplayerEnabledSetting.IsChecked=MultiplayerEnabled;
            RefreshLiveAvailability();
        }
    }
    private void UpdateHistory()
    {
        var selected=State.Get("history_selected");
        var view=selected.Get("view");
        string id=selected.Text("battle_id");
        string units=State.Get("layout").Text("number_units");
        if(historyCacheUnits!=units)
        {
            historyCacheUnits=units;
            historyViews.Clear();
            historyViewOrder.Clear();
        }
        if(id.Length>0 && view.ValueKind==JsonValueKind.Object &&
           historyViewOrder.Last?.Value!=id)
        {
            historyViewOrder.Remove(id);
            if(historyViewOrder.Count>=HistoryCacheLimit)
            {
                historyViews.Remove(historyViewOrder.First!.Value);
                historyViewOrder.RemoveFirst();
            }
            historyViewOrder.AddLast(id);
        }
        if(id.Length>0 && view.ValueKind==JsonValueKind.Object) historyViews[id]=view;
        var records=State.Get("history");
        if(cachedHistorySelection is { } pending &&
           (pending.Id==id && (historySelectionInFlight is null || historySelectionInFlight==id) ||
            (!HistoryCacheOnly && !records.Items().Any(item=>item.Text("battle_id")==pending.Id))))
            cachedHistorySelection=null;
        string signature=records.GetRawText();
        if(signature!=historySignature){historySignature=signature;ApplyHistoryFilter();}
        else if((HistoryList.SelectedItem as HistoryItem)?.Id!=HistorySelectionId &&
                (HistoryList.SelectedItem!=null || HistoryList.Items.Cast<HistoryItem>().Any(item=>item.Id==HistorySelectionId)))
            SelectHistoryListItem();
        if(!HistoryCacheOnly) HistoryNotice.Text=State.Text("history_notice");
        if(cachedHistorySelection is { } cached)
            RenderHistory(cached,historyViews.GetValueOrDefault(cached.Id));
        else RenderHistory(id.Length>0 ? new HistoryItem{Data=selected} : null,view);
        if(cachedHistorySelection is not null && !HistoryCacheOnly && historySelectionInFlight is null)
            _=Dispatcher.InvokeAsync(SyncCachedHistorySelection);
    }
    private void RenderHistory(HistoryItem? item,JsonElement view)
    {
        string id=item?.Id ?? "";
        if(historyBattle!=id)
        {
            historyBattle=id;HistoryInspector.Reset();HistoryPanel.ClearSelection();
        }
        bool available=view.ValueKind==JsonValueKind.Object;
        HistoryPanel.Visibility=HistoryInspector.Visibility=available ? Visibility.Visible : Visibility.Collapsed;
        RefreshHistoryAvailability();
        if(item is null)
        {
            HistorySummary.Text=EmptyHistoryText;
            return;
        }
        HistorySummary.Text=string.Join(" · ","历史",item.Stage,item.Summary,item.Date)+"\n"+
            item.StageDescription+"\n"+(available ? "查看战绩时，实时 HUD 仍跟随当前战斗。"
                : HistoryCacheOnly ? "这场战绩的详情尚未载入，连接恢复后可查看。" : "正在载入这场战绩的详情。");
        if(!available) return;
        HistoryPanel.Update(view);
        HistoryInspector.Update(view);
    }
    private void RefreshHistoryAvailability()
    {
        bool connected=!HistoryCacheOnly;
        HistoryPanel.SetConfigurationAvailable(connected && cachedHistorySelection is null);
        HistoryRefreshButton.IsEnabled=connected;
        ExportJson.IsEnabled=ExportPng.IsEnabled=connected && cachedHistorySelection is null &&
            State.Get("history_selected").Text("battle_id").Length>0;
    }
    private async Task SyncCachedHistorySelection()
    {
        if(historySelectionInFlight is not null) return;
        while(!HistoryCacheOnly && !closingRequested && recoveryTask is not {IsCompleted:false} &&
              cachedHistorySelection is { } desired)
        {
            historySelectionInFlight=desired.Id;
            try{await Command("history_select",new(){["battle_id"]=desired.Id});}
            finally{historySelectionInFlight=null;}
            if(!HistoryCacheOnly && !closingRequested && cachedHistorySelection?.Id==desired.Id)
            {
                cachedHistorySelection=null;
                UpdateHistory();
            }
        }
    }
    private void ApplyHistoryFilter()
    {
        if(HistoryList==null || State.ValueKind!=JsonValueKind.Object)return;
        string query=Search.Text.Trim();string outcome=(Outcome.SelectedItem as ComboBoxItem)?.Content.ToString()??"全部结果";
        string practice=(Practice.SelectedItem as ComboBoxItem)?.Content.ToString()??"全部模式";
        var values=State.Get("history").Items().Select(data=>new HistoryItem{Data=data}).Where(item=>
            (query.Length==0 || item.Data.Text("search").Contains(query,StringComparison.OrdinalIgnoreCase)) &&
            (outcome=="全部结果" || item.Outcome==outcome) && (practice=="全部模式" || item.Practice==practice)).ToArray();
        historyUpdating=true;
        try
        {
            HistoryList.ItemsSource=values;
            HistoryList.SelectedItem=values.FirstOrDefault(item=>item.Id==HistorySelectionId);
        }
        finally{historyUpdating=false;}
    }
    private void SelectHistoryListItem()
    {
        historyUpdating=true;
        try{HistoryList.SelectedItem=HistoryList.Items.Cast<HistoryItem>().FirstOrDefault(item=>item.Id==HistorySelectionId);}
        finally{historyUpdating=false;}
    }
    private void FilterHistory(object sender,RoutedEventArgs e)=>ApplyHistoryFilter();
    private async void SelectHistory(object sender,SelectionChangedEventArgs e)
    {
        if(historyUpdating || HistoryList.SelectedItem is not HistoryItem item) return;
        if(item.Id==State.Get("history_selected").Text("battle_id") && historySelectionInFlight is null)
        {
            cachedHistorySelection=null;
            UpdateHistory();
            return;
        }
        cachedHistorySelection=item;
        RenderHistory(item,historyViews.GetValueOrDefault(item.Id));
        await SyncCachedHistorySelection();
    }
    private async void RefreshHistory(object sender,RoutedEventArgs e)=>await Command("history_refresh");
    private void ToggleHistoryList(object sender,RoutedEventArgs e)
    {
        historyHidden=!historyHidden;HistoryListBorder.Visibility=historyHidden ? Visibility.Collapsed : Visibility.Visible;
        ArrangeHistory();
    }
    private async void Detect(object sender,RoutedEventArgs e)
    {
        if(SelectedConnectionPlatform=="native_pc") return;
        if(bridge is not {CanSend:true} source || workerUnavailable ||
           recoveryTask is {IsCompleted:false} || closingRequested || updateShutdownPreparing) return;
        string requestedAdb=ConfiguredAdbPath;
        DetectButton.IsEnabled=false;commands++;
        var request=connectionDetection.Begin(SelectedConnectionPlatform,requestedAdb);
        DetectionNote.Text="正在检测 ADB 和 MuMu 实例…";
        try
        {
            var reply=await source.RequestAsync("detect",new(){["adb"]=request.AdbPath,["platform"]=request.Platform});
            if(bridge!=source || workerUnavailable || closingRequested ||
               !connectionDetection.IsCurrent(request,SelectedConnectionPlatform,ConfiguredAdbPath)) return;
            ApplyState(reply.Get("state"));
            if(requestedAdb==ConfiguredAdbPath) ShowDetection(reply.Get("result"));
            else
            {
                Instances.Items.Clear();
                DetectionNote.Text="ADB 路径已修改，请重新检测。";
            }
        }
        catch(BridgeTransportException ex)
        {
            ReportTransportFailure(source,ex);
            if(bridge==source && !closingRequested && connectionDetection.IsCurrent(request,SelectedConnectionPlatform,ConfiguredAdbPath)) DetectionNote.Text=Status.Text;
        }
        catch(Exception ex)
        {
            if(bridge==source && !closingRequested && connectionDetection.IsCurrent(request,SelectedConnectionPlatform,ConfiguredAdbPath)) DetectionNote.Text=ex.Message;
        }
        finally{DetectButton.IsEnabled=true;commands--;}
    }
    private void ShowDetection(JsonElement diag)
    {
        FillDetectedValue(AdbPath,ref adbPathDetected,diag.Text("adb_path"));
        FillDetectedValue(Serial,ref serialDetected,diag.Text("selected_serial"));
        DetectionNote.Text=string.Join(" · ",new[]{diag.Text("message"),diag.Text("error")}.Where(text=>text.Length>0));
        Instances.Items.Clear();
        foreach(var instance in diag.Get("instances").Items())
        {
            string serial=instance.Text("primary_serial");
            Instances.Items.Add(new ListBoxItem
            {
                Content=string.Join(" · ",new[]{instance.Text("model"),serial,instance.Text("problem")}.Where(text=>text.Length>0)),
                Tag=serial,
                IsEnabled=instance.Bool("accessible")&&instance.Bool("certified"),
            });
        }
    }
    private void ChooseInstance(object sender,SelectionChangedEventArgs e)
    {
        if(Instances.SelectedItem is ListBoxItem item)
        {
            Serial.Text=(string)item.Tag;
            serialDetected=false;
            AutoDetect.IsChecked=false;
        }
    }
    private void UpdateDebugMode(bool enabled)
    {
        DebugModeSetting.IsChecked = enabled;
        DebugModeSetting.Content = enabled ? "调试模式已开启 · 点击关闭" : "开启调试模式";
    }
    private async void ChangePerformanceTiming(object sender,RoutedEventArgs e)
    {
        bool enabled=PerformanceTimingSetting.IsChecked==true;
        PerformanceTimingSetting.IsEnabled=false;
        try { await Command("performance_diagnostics",new() { ["enabled"]=enabled }); }
        finally {
            PerformanceTimingSetting.IsChecked=State.Get("layout").Bool("performance_diagnostics");
            PerformanceTimingSetting.IsEnabled=true;
        }
    }
    protected override Size MeasureOverride(Size availableSize)
    {
        long started=PerformanceTimings.Shared.Begin();
        try { return base.MeasureOverride(availableSize); }
        finally { PerformanceTimings.Shared.End(PerformanceTimings.Phase.Measure,started); }
    }
    protected override Size ArrangeOverride(Size finalSize)
    {
        long started=PerformanceTimings.Shared.Begin();
        try { return base.ArrangeOverride(finalSize); }
        finally { PerformanceTimings.Shared.End(PerformanceTimings.Phase.Arrange,started); }
    }
    private async void ChangeDebugMode(object sender,RoutedEventArgs e)
    {
        bool enabled = DebugModeSetting.IsChecked == true;
        UpdateDebugMode(State.Get("layout").Bool("debug_mode"));
        DebugModeSetting.IsEnabled = false;
        try
        {
            await Command("debug_mode", new() { ["enabled"] = enabled });
        }
        finally
        {
            UpdateDebugMode(State.Get("layout").Bool("debug_mode"));
            DebugModeSetting.IsEnabled = true;
        }
    }
    private async void ApplySettings(object sender,RoutedEventArgs e)
    {
        if(closingRequested || quitting || updateShutdownPreparing) return;
        if(bridge is not {CanSend:true} || workerUnavailable)
        {
            await ReconnectObserver();
            if(workerUnavailable || closingRequested || quitting || updateShutdownPreparing) return;
        }
        var config=new{event_queue_memory_mib=(int)State.Get("connection_config").Number("event_queue_memory_mib",1024),adb_path=ConfiguredAdbPath,serial=ConfiguredSerial,auto_detect=AutoDetect.IsChecked==true,
            platform=SelectedConnectionPlatform,
            native_pc_event_backend=SelectedNativeEventBackend,
            native_pc_event_feed=string.IsNullOrWhiteSpace(NativeEventFeed.Text) ? null : NativeEventFeed.Text.Trim(),
            native_game_root=string.IsNullOrWhiteSpace(NativeGameRoot.Text) ? null : NativeGameRoot.Text.Trim()};
        await Command("connection_apply",new(){["config"]=config,["events"]=EventsEnabled.IsChecked==true});
    }
    private async void SaveJson(object sender,RoutedEventArgs e)=>await Export("json");
    private async void SavePng(object sender,RoutedEventArgs e)=>await Export("png");
    private async Task Export(string format)
    {
        if(HistoryCacheOnly || cachedHistorySelection is not null) return;
        var selected=State.Get("history_selected");if(selected.ValueKind!=JsonValueKind.Object)return;
        var frozen=selected.Clone();string theme=Theme.Key;
        byte[]? png=format=="png" ? Screenshot.Statistics(frozen,theme) : null;
        var dialog=new Microsoft.Win32.SaveFileDialog{Title="保存所选战绩",FileName="ArkDPS-历史."+format,Filter=format=="png" ? "PNG 统计截图|*.png" : "JSON 战绩|*.json",AddExtension=true,DefaultExt="."+format,OverwritePrompt=true};
        if(dialog.ShowDialog(this)!=true)return;
        await ExportHistory(frozen,format,dialog.FileName,png);
    }
    private Task ExportHistory(JsonElement frozen,string format,string path,byte[]? png=null)=>
        Command("export",new(){["battle_id"]=frozen.Text("battle_id"),["format"]=format,["path"]=path,["overwrite"]=File.Exists(path),["payload"]=png==null ? null : Convert.ToBase64String(png)});

    private void CreateTray()
    {
        try
        {
            tray=new Forms.NotifyIcon{Text="ArkDPS · 实时统计",Icon=new System.Drawing.Icon(Path.Combine(App.Root,"assets","arkdps.ico")),Visible=true};
            var menu=new Forms.ContextMenuStrip();menu.Items.Add("恢复主界面",null,(_,_)=>Dispatcher.Invoke(ShowGui));
            menu.Items.Add("恢复并解锁全部 HUD",null,(_,_)=>Dispatcher.Invoke(()=>{ShowGui();UnlockAll(this,new RoutedEventArgs());}));
            menu.Items.Add("退出 ArkDPS",null,async(_,_)=>await Dispatcher.InvokeAsync(()=>Quit()).Task.Unwrap());
            tray.ContextMenuStrip=menu;tray.DoubleClick+=(_,_)=>Dispatcher.Invoke(ShowGui);
        }
        catch(Exception ex){tray?.Dispose();tray=null;Footer.Text="托盘不可用；关闭时保留任务栏恢复入口。"+ex.Message;}
    }
    internal void ShowGui(){if(closingRequested || quitting)return;Show();WindowState=WindowState.Normal;UpdateSidePlacement(allowMinimize: false);Activate();}
    private void OnClosing(object? sender,CancelEventArgs e)
    {
        if(quitting)return;e.Cancel=true;
        if(updateShutdownPreparing)return;
        ScheduleSave();
        sideMinimizedWithPlayer = false;
        if(tray?.Visible==true)Hide();else WindowState=WindowState.Minimized;
    }
    private async void QuitClick(object sender,RoutedEventArgs e)=>await Quit();
    internal async Task Quit(int code=0,bool forUpdate=false)
    {
        if(quitting || closingRequested || (updateShutdownPreparing && !forUpdate))return;closingRequested=true;
        RequestStackCaptureStop();
        StopGameFpsStatus();
        recoveryCancellation.Cancel();
        UpdateEventCaptureControl();
        updateDownloadCancellation?.Cancel();
         CancelNotesRequest();
        poll.Stop();save.Stop();SideAttachmentTimer.Stop();
        // Exit must never depend on a healthy worker or on a dialog. Every step is
        // bounded and failures are logged; the window closes even if cleanup stalls.
        try
        {
            var cleanup=Release(code,forUpdate);
            if(await Task.WhenAny(cleanup,Task.Delay(TimeSpan.FromSeconds(20)))!=cleanup)
            {
                code=1;WriteQuitLog("退出清理超过 20 秒，强制结束界面");
            }
            else code=await cleanup;
        }
        catch(Exception ex){code=1;WriteQuitLog("退出流程异常："+ex);}
        WriteQuitLog($"event=desktop_shutdown code={code}");
        System.Windows.Application.Current.Shutdown(code);
    }
    private async Task<int> Release(int code,bool forUpdate)
    {
        if(recoveryTask is {IsCompleted:false} recovery) await recovery;
        if(!forUpdate && code==0 && commands==0 && !polling && !workerUnavailable && bridge is {CanSend:true})
        {
            // Reserve time for quit and the worker's bounded history flush.
            try{await SavePlacement().WaitAsync(TimeSpan.FromSeconds(3));}catch(Exception ex){code=1;WriteQuitLog("保存布局失败："+ex.Message);}
        }
        quitting=true;
        foreach(var hud in Huds.Values.ToArray()){hud.SuppressClose=true;hud.Close();}Huds.Clear();
        tray?.Dispose();tray=null;Footer.Text="正在释放 Python 采集会话…";
        try
        {
            if(forUpdate)
            {
                if(bridge is null) throw new IOException("worker 无法确认已清理，更新未应用");
                await bridge.DisposeForUpdateAsync();
            }
            else if(bridge!=null) await bridge.DisposeAsync();
        }
        catch(Exception ex)
        {
            code=1;WriteQuitLog("退出清理未确认："+ex.Message);
            if(App.Verification!=null)
                try { DesktopLog.Append(App.Verification, "cleanup-error.txt", ex.ToString(), App.StateDirectory); }
                catch (IOException) { }
        }
        return code;
    }
    private static void WriteQuitLog(string message)
    {
        try
        {
            DesktopLog.Append(App.StateDirectory, "wpf-quit.log", $"{DateTimeOffset.UtcNow:O} {message}");
        }
        catch(IOException){}
        catch(UnauthorizedAccessException){}
    }
}
