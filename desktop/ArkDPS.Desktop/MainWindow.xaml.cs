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
    private const string EmptyHistoryText="还没有战绩。连接游戏并完成一场战斗后，再来这里查看。";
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
        HistoryList.SizeChanged += (_, e) =>
        {
            if (e.HeightChanged && HistoryList.SelectedItem is HistoryItem selected)
                HistoryList.ScrollIntoView(selected);
        };
        LiveDetailScroll.SizeChanged += (_, _) => FitLivePanels();
        LiveInspector.SizeChanged += (_, _) => FitLivePanels();
        // If a long number leaves less than a full flag, skip the decoration.
        PressIllustration.SizeChanged += (_, e) =>
            PressPlate.Visibility = e.NewSize.Width >= 60 ? Visibility.Visible : Visibility.Hidden;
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
        StartExperience();
        if (quitting || closingRequested) return;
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
    internal Task Command(string op,Dictionary<string,object?>? fields=null)=>SubmitCommand(op,fields);
    private async Task<bool> SubmitCommand(string op,Dictionary<string,object?>? fields)
    {
        if(bridge is not { CanSend:true } source || workerUnavailable || quitting ||
           (closingRequested && op!="placement") || updateShutdownPreparing ||
           recoveryTask is { IsCompleted:false }) return false;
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
            if(bridge!=source || workerUnavailable || closingRequested || quitting) return false;
            ApplyState(reply.Get("state"));
            if(op=="event_queue_memory") App.ClearEventQueueOverride();
            if(op=="connection_apply")
            {
                App.ClearConnectionOverrides();
                InvalidateConnectionDetection();
                UpdateConnectionForm();
            }
            if(reply.Get("result").ValueKind==JsonValueKind.String)
            {
                Footer.Text=reply.Text("result");
                if(op=="export") { HistoryExportFeedback.Text=Footer.Text;HistoryExportFeedback.ToolTip=null; }
            }
            return true;
        }
        catch(BridgeTransportException ex){ReportTransportFailure(source,ex);}
        // Never raise a modal dialog once shutdown has begun: it would block the close.
        catch(BridgeCommandException ex)
        {
            if(op=="event_pause") { SetEventCaptureRequestError(ex.Message); return false; }
            if(App.Verification!=null)throw;
            if(closingRequested) WriteQuitLog("命令失败："+ex.Message);
            else if(op=="connection_apply" || op=="event_queue_memory") RecordUiError(ex);
            else if(op=="export")
            {
                HistoryExportFeedback.Text="保存失败。请换一个能写入的文件夹，或换个文件名再试。";
                HistoryExportFeedback.ToolTip=ex.Message;
            }
            else MessageBox.Show(this,"这次操作没有完成。请重试。\n\n详细信息\n"+ex.Message,"操作未完成");
        }
        catch(Exception ex)
        {
            if(App.Verification!=null) throw;
            if(bridge!=source || workerUnavailable || closingRequested) return false;
            RecordUiError(ex);
            ErrorText.Text=ex.Message;
            MarkDataStale("stale","统计更新失败 · 保留最后有效记录");
        }
        finally{finished=true;commands--;}
        return false;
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
        // A delayed worker can no longer provide fresh startup instructions.
        if(PcReadiness.Active || SamplingRejected)
        {
            foreach(var panel in Panels.Values.Append(SideFriendly.RankingPanel))
                if(panel.Rows.Items.Count==0) panel.Empty.Text=Status.Text;
        }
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
        MarkDataStale("disconnected",label);
        HistoryNotice.Text="只能查看已加载的战绩。请在设置里点「重新连接」。";
        ConnectionStatusSummary.Text=Status.Text;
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
        ConnectionAppliedBackend.Text=UsingNativePc
            ? "当前使用 PC 版"+(state.Text("observer_status") is "disabled" or "snapshot_only" ? "（仅统计总量）"
                : EffectiveConnectionConfig.Text("native_pc_event_backend")=="native" ? " · ArkPie" : " · Frida")
            : "当前使用 MuMu 模拟器";
        ConnectionDiagnostics.Text=string.Join("\n",new[] {
            state.Text("status_text"),state.Text("connection_text"),PcReadiness.Label ?? "",state.Text("event_text"),ErrorText.Text,
            state.Get("sampling_rejection").Text("reason"),
            UsingNativePc ? "已应用后端 · "+(EffectiveConnectionConfig.Text("native_pc_event_backend")=="native" ? "ArkPie" : "Frida") : "",
            UsingNativePc ? state.Get("native_pc_bootstrap").Text("error") : "",
            "版本 "+diag.Text("version_actual")+" / 认证 "+diag.Text("version_expected"),
            diag.Text("message"),diag.Text("error"),diag.Text("code")
        }.Where(text=>text.Length>0));
        EnterSideMode.ToolTip=UsingNativePc ? "将主窗口吸附到已连接的 PC 游戏窗口" : "将主窗口吸附在 MuMu 一侧";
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
        ShowOverviewMetric(PeakDps, analysis.Get("observed_peak_dps"), analysis.Get("partial_peak_dps"),
            "仅显示已核实部分的峰值。取得完整团队采样后，改为显示完整团队峰值。");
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
    private void UpdateBabelMasthead(string status,string userTitle)
    {
        bool waiting=status=="waiting" || State.Bool("battle_waiting") || State.Text("battle_id").Length==0;
        string title, subtitle;
        if(SamplingRejected || PcReadiness.Active || waiting)
        {
            title=UsingNativePc ? "PC 版" : "MuMu";
            subtitle=userTitle;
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
        if((PcReadiness.Active || SamplingRejected) && panel.Rows.Items.Count==0)
        {
            panel.Empty.Text=Status.Text;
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
        var guide=ConnectionGuidance.Describe(State,status,ShowingPreviousBattle,workerUnavailable,workerLabel,
            responseStale: responseStale && !applying);
        Status.Text=guide.Title;
        StatusLight.Fill=guide.Tone switch
        {
            ConnectionTone.Ready => StatusGreen,
            ConnectionTone.Waiting => StatusAmber,
            ConnectionTone.Error => StatusRed,
            _ => StatusGray,
        };
        PerformanceTimings.Shared.StatusAssigned(status=="stale" ? origin : PerformanceTimings.StaleState.Clear);
        StatusBadge.ToolTip=guide.Title+"\n"+guide.Action;
        System.Windows.Automation.AutomationProperties.SetHelpText(Status,guide.Action);
        ConnectionStatusSummary.Text=guide.Title;
        ConnectionObserverStatus.Text=guide.Action;
        SideAction.Text=guide.Action;
        SideSettingsButton.Visibility=guide.Tone==ConnectionTone.Error || guide.Action.Contains("设置") || guide.Action.Contains("检测模拟器")
            ? Visibility.Visible : Visibility.Collapsed;
        SideAction.Visibility=status=="live" && guide.Tone==ConnectionTone.Ready ? Visibility.Collapsed : Visibility.Visible;
        UpdateBabelMasthead(status,guide.Title);
        bool hasBattle=ShowingPreviousBattle || State.Text("battle_id").Length>0 || trendModel.BattleId.Length>0;
        LiveConnectionHelp.Visibility=hasBattle && (guide.Tone==ConnectionTone.Error || guide.Tone==ConnectionTone.Waiting && status!="paused")
            ? Visibility.Visible : Visibility.Collapsed;
        LiveConnectionAction.Text=guide.Action;
        UpdateWaitingTrend(guide,hasBattle);
    }

    private void UpdateWaitingTrend(ConnectionGuidance guide,bool hasBattle)
    {
        bool waiting = !hasBattle;
        WaitingTrend.Visibility = waiting ? Visibility.Visible : Visibility.Collapsed;
        CompactTrend.Visibility = waiting ? Visibility.Collapsed : Visibility.Visible;
        ArrangeTrend();
        PressIllustration.Visibility = Theme.IsPeople && !waiting ? Visibility.Visible : Visibility.Collapsed;
        CurrentMetric.Visibility = MetricCards.Visibility = waiting ? Visibility.Collapsed : Visibility.Visible;
        HeaderStage.Visibility = !waiting && !Theme.IsBabel ? Visibility.Visible : Visibility.Collapsed;
        // In the waiting state the connection message takes the place of the empty metrics.
        BabelMastheadSurface.Visibility = Theme.IsBabel && !waiting ? Visibility.Visible : Visibility.Collapsed;
        if(!waiting) return;
        WaitingTrendTitle.Text=guide.Title;
        WaitingTrendStatus.Text=guide.Action;
        bool switchable=!App.NativeHookCandidate && !UsingNativePc && !workerUnavailable && guide.Tone is ConnectionTone.Waiting or ConnectionTone.Error;
        WaitingTrendSettings.Content=switchable ? "设置 MuMu 模拟器" : "打开连接设置";
        if(switchable && State.Text("status")=="disconnected" && State.Get("diagnostic").Text("status") is "no_instance" or "adb_missing")
        {
            WaitingTrendTitle.Text="选择游戏平台";
            WaitingTrendStatus.Text="支持 MuMu 和 PC 版（官服、B 服）。";
        }
        ChooseOtherPlatform.Visibility=switchable ? Visibility.Visible : Visibility.Collapsed;
    }
    private static void InvalidateVisualTree(DependencyObject obj)
    {
        if(obj is UIElement ui) ui.InvalidateVisual();
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(obj);i++) InvalidateVisualTree(VisualTreeHelper.GetChild(obj,i));
    }
    private void InitializeSettings()
    {
        savedConnection=null;
        InvalidateConnectionDetection();
        workerConnectionTarget=null;
        adbPathDetected=serialDetected=false;
        var config=State.Get(App.NativeHookCandidate ? "effective_connection_config" : "connection_config");AutoDetect.IsChecked=config.Bool("auto_detect");
        AdbPath.Text=config.Text("adb_path");Serial.Text=config.Text("serial");EventsEnabled.IsChecked=State.Get("layout").Bool("event_observation");
        NativeGameRoot.Text=config.Text("native_game_root");
        NativeEventBackend.SelectedIndex=config.Text("native_pc_event_backend")=="native" ? 1 : 0;
        NativeEventFeed.Text=config.Text("native_pc_event_feed");
        if(!initialized) EventQueueMemory.Text=((int)State.Get("connection_config").Number("event_queue_memory_mib",1024)).ToString();
        ConnectionPlatform.SelectedIndex=config.Text("platform")=="native_pc" ? 1 : 0;
        UpdateConnectionForm();
        savedConnection=CurrentConnection;
        RefreshConnectionReminder();
    }
    private void UpdateEventQueueMemoryStatus()
    {
        if(queueMemoryError!=null)
        {
            EventQueueMemoryStatus.Text=queueMemoryError;
            return;
        }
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
    private string? queueMemoryError;
    private void QueueMemoryEdited(object sender,TextChangedEventArgs e)
    {
        if(EventQueueMemoryStatus==null || !initialized) return;
        queueMemoryError=EventQueueMemory.Text==State.Get("connection_config").Number("event_queue_memory_mib",1024).ToString()
            ? null : "内存上限还没保存。修改后请点「保存上限」。";
        UpdateEventQueueMemoryStatus();
    }
    private async void SaveEventQueueMemory(object sender,RoutedEventArgs e)
    {
        if(!int.TryParse(EventQueueMemory.Text,System.Globalization.NumberStyles.None,
            System.Globalization.CultureInfo.InvariantCulture,out int value)||value<512||value>2048)
        { EventQueueMemoryStatus.Text=queueMemoryError="请输入 512 到 2048 之间的整数，再点「保存上限」。";return; }
        if(!await SubmitCommand("event_queue_memory",new(){["value"]=value}))
            queueMemoryError="未能保存上限。请检查连接后重试。";
        else if(EventQueueMemory.Text==value.ToString()) queueMemoryError=null;
        UpdateEventQueueMemoryStatus();
    }
    private void ConnectionPlatformChanged(object sender,SelectionChangedEventArgs e)
    {
        ConnectionFormChanged();
        ClearLauncherChoices();
        ScheduleDirectoryCheck();
        ConnectionEdited();
        DetectLaunchersIfNeeded();
    }
    private void ConnectionAdbChanged(object sender,TextChangedEventArgs e)
    {
        ConnectionFormChanged();
    }
    private void NativeEventBackendChanged(object sender,SelectionChangedEventArgs e)
    {
        if(FridaEventNotes is not null && NativeEventFeedFields is not null)
        {
            UpdateConnectionForm();
            ConnectionEdited();
        }
    }
    private void InvalidateConnectionDetection()
    {
        connectionDetection.Invalidate();
        if(Instances!=null)
        {
            Instances.Items.Clear();
            Instances.Visibility=Visibility.Collapsed;
        }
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
        bool detailed=EventsEnabled.IsChecked==true;
        NativeEventNotes.Visibility=native && detailed ? Visibility.Visible : Visibility.Collapsed;
        PcTotalsNote.Visibility=native && !detailed ? Visibility.Visible : Visibility.Collapsed;
        FridaEventNotes.Visibility=useFrida ? Visibility.Visible : Visibility.Collapsed;
        NativeHookNotes.Visibility=useFrida ? Visibility.Collapsed : Visibility.Visible;
        NativeEventFeedFields.Visibility=!useFrida && (App.CooperativeEventPackage || NativeEventFeed.Text.Length > 0)
            ? Visibility.Visible : Visibility.Collapsed;
        DetectionNote.ToolTip=null;
        if (App.NativeHookCandidate)
        {
            DetectionNote.Text="应用后请按下方的启动提示操作。";
            return;
        }
        DetectionNote.Text=App.BridgeArguments.Any(x=>x is "--adb" or "--serial" or "--no-events"
            or "--frida-remote" or "--platform" or "--native-game-root" or "--native-pc-event-backend" or "--native-pc-event-feed")
            ? "这次启动使用了临时设置。应用后将改用这里的选项。"
            : "";
    }
    private void ChooseNativeGameRoot(object sender,RoutedEventArgs e)
    {
        var dialog=new Microsoft.Win32.OpenFolderDialog {Title="选择启动器或游戏目录"};
        if(checkedDirectory.IsValid) dialog.InitialDirectory=checkedDirectory.Root;
        if(dialog.ShowDialog(this)==true) SetGameFolder(dialog.FolderName);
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
        if(sender==Serial)
        {
            serialDetected=false;
            if(Instances.SelectedItem is ListBoxItem item && (string)item.Tag!=Serial.Text)
                Instances.SelectedItem=null;
        }
        ConnectionEdited();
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
        bool scrollLive = !wide || ContentRoot.ActualHeight < 640;
        bool narrowOverview = width < 920;
        NavigationColumn.Width = new GridLength(narrow ? 92 : Theme.IsLoneTrail ? 195 : 184);
        // Keep the printed seal and the speaker's profile inside even a very tall icon rail.
        CampaignSidebar.MaxHeight = NavigationColumn.Width.Value * 4.15;
        BrandBadge.Width = NavigationColumn.Width.Value;
        SkinLabel.Visibility = narrow || !Theme.IsLoneTrail ? Visibility.Collapsed : Visibility.Visible;
        Skin.FontSize = narrow ? 11 : 13;
        if (narrow) Skin.Padding = new Thickness(4, 6, 16, 6);
        else if (!Theme.IsLoneTrail) Skin.Padding = new Thickness(44, 7, 20, 7);
        else Skin.ClearValue(Control.PaddingProperty);
        ArrangeThemeArtwork(narrow);
        foreach (var (button, label) in new[] { (LiveNav, LiveNavLabel), (HistoryNav, HistoryNavLabel), (EnemyNav, EnemyNavLabel), (MultiplayerNav, MultiplayerNavLabel), (SettingsNav, SettingsNavLabel) })
        {
            button.HorizontalContentAlignment = narrow ? HorizontalAlignment.Center : HorizontalAlignment.Left;
            var group=(StackPanel)button.Content;
            group.Orientation=narrow ? Orientation.Vertical : Orientation.Horizontal;
            label.Text=button==LiveNav ? (narrow ? "实时" : "实时战况")
                : button==HistoryNav ? (narrow ? "战绩" : "历史战绩")
                : button==MultiplayerNav ? (narrow ? "队友" : "卫戍队友DPS")
                : button==EnemyNav ? "敌情" : "设置";
            label.FontSize=narrow ? 13 : 17;
            label.HorizontalAlignment=HorizontalAlignment.Center;
            label.Margin=narrow ? new Thickness(0,2,0,0) : new Thickness(11,0,0,0);
            if(narrow) button.Padding=new Thickness(2,3,2,3);
            else button.ClearValue(Control.PaddingProperty);
        }
        ArrangeOverview(narrowOverview, width < 710);
        ArrangeTrend();
        WaitingArtwork.Visibility = !Theme.IsLoneTrail && width >= 830 ? Visibility.Visible : Visibility.Collapsed;
        var alignment = WaitingArtwork.Visibility == Visibility.Visible
            ? HorizontalAlignment.Left : HorizontalAlignment.Center;
        WaitingContent.HorizontalAlignment = WaitingTrendTitle.HorizontalAlignment =
            WaitingTrendStatus.HorizontalAlignment = WaitingActions.HorizontalAlignment = alignment;
        WaitingTrendTitle.TextAlignment = WaitingTrendStatus.TextAlignment =
            alignment == HorizontalAlignment.Left ? TextAlignment.Left : TextAlignment.Center;
        WaitingContent.MaxWidth = alignment == HorizontalAlignment.Left
            ? Math.Clamp(width - NavigationColumn.Width.Value - 470, 268, 580) : 580;
        WaitingContent.Margin = alignment == HorizontalAlignment.Left ? new Thickness(18, 0, 0, 0) : new Thickness(0);

        EnemySummaryColumn.Width = wide ? new GridLength(21, GridUnitType.Star) : new GridLength(0);
        RankingColumn.Width = new GridLength(46, GridUnitType.Star);
        RankingColumn.MinWidth = width >= 1380 ? 495 : 0;
        DetailColumn.Width = wide ? new GridLength(33, GridUnitType.Star) : new GridLength(narrow ? 0 : 340);
        LivePage.VerticalScrollBarVisibility = scrollLive ? ScrollBarVisibility.Hidden : ScrollBarVisibility.Disabled;
        LiveBodyFirstRow.Height = wide && !scrollLive ? new GridLength(1, GridUnitType.Star) : GridLength.Auto;
        LiveBodyThirdRow.Height = wide ? new GridLength(0) : GridLength.Auto;
        LiveBodyLastRow.Height = narrow ? GridLength.Auto : new GridLength(0);
        Grid.SetColumnSpan(EnemySummary, wide ? 1 : 3);
        Grid.SetRow(EnemySummary, wide ? 0 : 2);
        EnemySummary.Margin = wide ? new Thickness(0, 0, 8, 0) : new Thickness(0, 8, 0, 0);
        Grid.SetRow(RankingFrame, 0);
        Grid.SetColumnSpan(RankingFrame, narrow ? 2 : 1);
        RankingFrame.Margin = narrow ? new Thickness(0) : new Thickness(0, 0, 8, 0);
        Grid.SetColumn(LiveDetail, narrow ? 1 : 2);
        Grid.SetColumnSpan(LiveDetail, narrow ? 2 : 1);
        Grid.SetRow(LiveDetail, narrow ? 3 : 0);
        LiveDetail.Margin = narrow ? new Thickness(0, 8, 0, 0) : new Thickness(0);
        RankingScroll.MaxHeight = scrollLive ? 460 : double.PositiveInfinity;
        RankingScroll.VerticalAlignment = scrollLive ? VerticalAlignment.Top : VerticalAlignment.Stretch;
        LiveDetailScroll.MaxHeight = scrollLive ? 463 : double.PositiveInfinity;
        foreach (var panel in Panels.Values)
        {
            panel.Width = double.NaN;
            panel.SetReferenceStyle(true);
        }
        FitLivePanels();
        ArrangeHistory();
        ArrangeEnemyPage();
        bool stackedSettings = width < 1000;
        SettingsRightColumn.Width = stackedSettings ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        Grid.SetColumn(ConnectionEventForm, stackedSettings ? 0 : 1);
        Grid.SetRow(ConnectionEventForm, stackedSettings ? 1 : 0);
        ConnectionForm.Margin = new Thickness(0, 0, stackedSettings ? 0 : 24, 0);
        ConnectionEventForm.Margin = new Thickness(0, stackedSettings ? 16 : 0, 0, 0);
    }
    private void ArrangeTrend()
    {
        // On a short or narrow screen keep the leaders in view. Connection guidance stays at the top.
        bool afterRanking = WaitingTrend.Visibility != Visibility.Visible &&
            (ContentRoot.ActualWidth < 1100 || ContentRoot.ActualHeight < 600);
        TrendShortcut.Visibility = RankingShortcut.Visibility = afterRanking ? Visibility.Visible : Visibility.Collapsed;
        LiveBodySecondRow.Height = afterRanking ? GridLength.Auto : new GridLength(0);
        Grid host = afterRanking ? LiveBody : OverviewContent;
        if (TrendSection.Parent == host) return;
        ((Grid)TrendSection.Parent).Children.Remove(TrendSection);
        Grid.SetColumnSpan(TrendSection, afterRanking ? 3 : 1);
        TrendSection.Margin = afterRanking ? new Thickness(0, 8, 0, 0) : new Thickness(4, 4, 4, 0);
        host.Children.Add(TrendSection);
    }

    private void JumpToSection(object sender, RoutedEventArgs e)
    {
        bool down = sender == TrendShortcut;
        var destination = down ? RankingShortcut : TrendShortcut;
        if (IsVisible) destination.Focus();
        double top = down ? TrendSection.TranslatePoint(new Point(), (UIElement)LivePage.Content).Y : 0;
        LivePage.ScrollToVerticalOffset(top);
    }

    // A nested WPF ScrollViewer consumes wheel input even when it is already at the edge.
    // Keep the native scroll step, forwarding only when a parent can actually move.
    internal static ScrollViewer? WheelParent(ScrollViewer page, DependencyObject? source, int delta)
    {
        bool nested = false;
        for (var node = source; node != null; node = node switch
             {
                 Visual visual => VisualTreeHelper.GetParent(visual),
                 FrameworkContentElement text => text.Parent,
                 _ => null
             })
        {
            if (node is ComboBox or Slider) return null;
            if (node is not ScrollViewer viewer) continue;
            if (delta > 0 ? viewer.VerticalOffset > 0 : viewer.VerticalOffset < viewer.ScrollableHeight)
                return nested ? viewer : null;
            if (viewer == page) break;
            nested = true;
        }
        return null;
    }

    private void ScrollLivePage(object sender, MouseWheelEventArgs e)
    {
        if (e.Delta == 0 || WheelParent(LivePage, e.OriginalSource as DependencyObject, e.Delta) is not { } parent) return;
        e.Handled = true;
        parent.RaiseEvent(new MouseWheelEventArgs(e.MouseDevice, e.Timestamp, e.Delta)
            { RoutedEvent = Mouse.MouseWheelEvent, Source = parent });
    }

    private void ArrangeOverview(bool narrowOverview, bool compact)
    {
        MetricCards.Columns = 4;
        foreach (Border item in MetricCards.Children)
            item.Padding = compact ? new Thickness(4, 4, 3, 4) : new Thickness(11, 6, 7, 6);
        foreach (var text in new[] {AverageDps, PeakDps, Clock, TotalDamage})
        {
            if (compact) text.FontSize = 17;
            else if (Theme.IsLoneTrail) text.ClearValue(TextBlock.FontSizeProperty);
            else text.FontSize = 23;
        }
        Grid.SetRow(MetricCards, narrowOverview ? 1 : 0);
        Grid.SetColumn(MetricCards, narrowOverview ? 0 : Theme.IsBabel ? 2 : 1);
        Grid.SetColumnSpan(MetricCards, narrowOverview && Theme.IsBabel ? 2 : 1);
        ArchiveMetricsColumn.Width = Theme.IsBabel && !narrowOverview
            ? new GridLength(3.2, GridUnitType.Star) : new GridLength(0);
        if (Theme.IsBabel)
        {
            OverviewTrendColumn.Width = new GridLength(1.05, GridUnitType.Star);
            OverviewStatsColumn.Width = new GridLength(compact ? 208 : narrowOverview ? 257 : 207);
            Grid.SetColumn(CurrentMetric, 1);
            BabelMastheadSurface.Height = compact ? 78 : 90;
            BabelMastheadHeading.Margin = new Thickness(compact ? 12 : 18, 0, 6, 0);
            BabelMastheadTitle.FontSize = compact ? 19 : 23;
            BabelMastheadTitle.LineHeight = BabelMastheadTitle.FontSize * 1.22;
            CurrentMetric.Margin = new Thickness(0, 0, 4, 0);
            CurrentDps.FontSize = compact ? 36 : 44;
            return;
        }
        OverviewTrendColumn.Width = new GridLength(1.69, GridUnitType.Star);
        OverviewStatsColumn.Width = narrowOverview ? new GridLength(0) : new GridLength(4.15, GridUnitType.Star);
        Grid.SetColumn(CurrentMetric, 0);
        CurrentMetric.Margin = new Thickness(4, 0, 4, narrowOverview ? 4 : 0);
        if (Theme.IsModern) CurrentDps.ClearValue(TextBlock.FontSizeProperty);
        else CurrentDps.FontSize = Theme.IsPeople ? 44 : 39;
    }
    private void FitLivePanels()
    {
        bool fill = LivePage.VerticalScrollBarVisibility == ScrollBarVisibility.Disabled;
        double limit = fill ? RankingScroll.ActualHeight : ContentRoot.ActualWidth >= 1100 ? RankingScroll.MaxHeight : 0;
        double panelHeight = limit / Math.Max(1, Panels.Count);
        foreach (var panel in Panels.Values) panel.FitRankingRows(panelHeight);
        double trendHeight = fill ? LiveDetailScroll.ActualHeight - LiveInspector.ActualHeight - OperatorTrend.Margin.Top : 0;
        OperatorTrend.FitOperatorChart(trendHeight);
    }
    private void ArrangeHistory()
    {
        bool stacked = ContentRoot.ActualWidth < 850;
        HistoryListColumn.Width = new GridLength(historyHidden || stacked ? 0 : 285);
        // Keep two records in reach while giving the space back to details when a search has no results.
        HistoryListRow.Height = !historyHidden && stacked ? GridLength.Auto : new GridLength(0);
        HistoryListBorder.MaxHeight = stacked ? 188 : double.PositiveInfinity;
        HistoryListBorder.Padding = new Thickness(stacked ? 9 : 14);
        Grid.SetRow(HistoryFilters, stacked ? 0 : 1);
        Grid.SetColumn(HistoryFilters, stacked ? 1 : 0);
        HistoryFilters.Margin = stacked ? new Thickness(6, 0, 0, 0) : new Thickness(0, 7, 0, 0);
        Grid.SetRow(HistoryListBorder, stacked ? 0 : 1);
        Grid.SetColumnSpan(HistoryListBorder, stacked ? 2 : 1);
        HistoryListBorder.Margin = stacked ? new Thickness(20, 0, 20, 8) : new Thickness(20, 0, 10, 12);
        HistoryDetailHost.Margin = new Thickness(historyHidden || stacked ? 20 : 0, 0, 20, 12);
    }
    private void ArrangeEnemyPage()
    {
        bool stacked = ContentRoot.ActualWidth < 920;
        EnemyMetrics.Columns = ContentRoot.ActualWidth < 730 ? 2 : 4;
        for (int i = 0; i < EnemyMetrics.Children.Count; i++)
            ((Border)EnemyMetrics.Children[i]).Margin = new Thickness(0, 0,
                (i + 1) % EnemyMetrics.Columns == 0 ? 0 : 8, i < EnemyMetrics.Columns && EnemyMetrics.Columns == 2 ? 8 : 0);
        EnemyPageScroll.VerticalScrollBarVisibility = stacked ? ScrollBarVisibility.Hidden : ScrollBarVisibility.Disabled;
        EnemyChartColumn.Width = stacked ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        EnemyRosterRow.Height = stacked ? new GridLength(418) : new GridLength(1, GridUnitType.Star);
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
        FileCorner.Visibility = Theme.IsBabel ? Visibility.Visible : Visibility.Collapsed;
        PageTitle.SetResourceReference(TextBlock.ForegroundProperty, loneTrail ? "HeroInk" : "SubpageHeadingInk");
        PageSubtitle.SetResourceReference(TextBlock.ForegroundProperty, Theme.IsPeople ? "SubpageHeadingInk" : "HeroMuted");
        Skin.Resources["Focus"] = Theme.Resource(Theme.IsPeople ? "SidebarInk" : "FocusOnDark");
        if (Theme.IsBabel) ChromeControls.Resources["Focus"] = Theme.Resource("FocusOnDark");
        else ChromeControls.Resources.Remove("Focus");
        DockPanel.SetDock(StatusBadge, loneTrail ? Dock.Right : Dock.Left);
        HeaderArtwork.Visibility = loneTrail ? Visibility.Visible : Visibility.Collapsed;
        CampaignSidebar.Visibility = loneTrail ? Visibility.Collapsed : Visibility.Visible;
        NavigationSurface.Margin = loneTrail ? new Thickness(7, 0, 0, 7) : new Thickness(0);
        SidebarNavigation.Margin = loneTrail ? new Thickness(3,8,3,0) : new Thickness(6,8,6,10);
        WaitingLine.Visibility = loneTrail ? Visibility.Visible : Visibility.Collapsed;
        BabelTitlebarSurface.Visibility =
            Theme.IsBabel ? Visibility.Visible : Visibility.Collapsed;
        bool offline = App.BridgeArguments.Contains("--offline");
        SystemTitle.Visibility = Theme.Key == Theme.LoneTrail || App.NativeHookCandidate ? Visibility.Visible : Visibility.Collapsed;
        ModeLabel.Visibility = offline || App.NativeHookCandidate ? Visibility.Visible : Visibility.Collapsed;
        ModeLabel.Text = offline ? "离线验收 · 合成数据 · 不访问游戏" : "PC ArkPie 事件采集";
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
            frame.SetResourceReference(StyleProperty, loneTrail ? "ResearchFrame" : "CampaignFrame");
        foreach (var button in new[] { LiveNav, EnemyNav, MultiplayerNav, HistoryNav, SettingsNav })
            button.SetResourceReference(StyleProperty, loneTrail ? "ResearchNav" : "CampaignNav");
        foreach (Border metric in MetricCards.Children)
            metric.SetResourceReference(StyleProperty, !loneTrail ? "CampaignMetric" : modern ? "LoneTrailMetric" : "ResearchMetric");
        foreach (var reading in new[] { AverageDps, PeakDps, Clock, TotalDamage })
            reading.SetResourceReference(StyleProperty, modern ? "LoneTrailReadout" : "ResearchReadout");
        CurrentMetric.SetResourceReference(StyleProperty, !loneTrail ? "CampaignCurrentMetric" : modern ? "LoneTrailCurrentMetric" : "ResearchCurrentMetric");
        CurrentDps.SetResourceReference(StyleProperty, modern ? "ReadoutHero" : "ResearchReadout");

        HistoryNavAsset.SetResourceReference(Image.SourceProperty, loneTrail ? "LoneTrailHistoryIcon" : "ShellHistoryNavIcon");
        CurrentMetricPulse.Visibility = loneTrail ? Visibility.Visible : Visibility.Collapsed;
        LiveOverviewFrame.Padding = loneTrail ? new Thickness(8, 4, 8, 4) : new Thickness(6, 3, 6, 5);
        LiveFrameTitle.Text = Theme.IsPeople ? "实时战况" : "团队战况";
        if (babel)
        {
            CurrentMetricLabel.SetResourceReference(TextBlock.ForegroundProperty, "BabelPaperMuted");
            CurrentDps.SetResourceReference(TextBlock.ForegroundProperty, "BabelPaperInk");
        }
        else
        {
            CurrentMetricLabel.ClearValue(TextBlock.ForegroundProperty);
            if (Theme.IsPeople) CurrentDps.SetResourceReference(TextBlock.ForegroundProperty, "Accent");
            else CurrentDps.ClearValue(TextBlock.ForegroundProperty);
        }
    }
    private void ArrangeThemeArtwork(bool narrow)
    {
        bool loneTrail = Theme.IsLoneTrail;
        ChromeDescription.Visibility = (App.NativeHookCandidate || ContentRoot.ActualWidth >= 740)
            && (ModeLabel.Visibility == Visibility.Visible || SystemTitle.Visibility == Visibility.Visible)
            ? Visibility.Visible : Visibility.Collapsed;
        SkinMotif.Visibility = loneTrail || narrow ? Visibility.Collapsed : Visibility.Visible;
        BrandMark.Visibility = !narrow ? Visibility.Visible : Visibility.Collapsed;
        CompactBrandMark.Visibility = narrow ? Visibility.Visible : Visibility.Collapsed;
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
            if(placement.ValueKind==JsonValueKind.Undefined && existing.Opacity==0) existing.SetOpacity(.9);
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
        if(page=="settings") DetectLaunchersIfNeeded();
        else launcherSearch?.Cancel();
        bool live=page=="live";
        SubpageHeader.Visibility = live ? Visibility.Collapsed : Visibility.Visible;
        RefreshConnectionReminder();
        PageTitle.Text=page switch{"history"=>"历史战绩","enemies"=>"敌情","multiplayer"=>"卫戍队友DPS","settings"=>"设置",_=>"实时战况"};
        PageSubtitle.Text=page switch{"history"=>"本地战绩 · 搜索与导出","enemies"=>"已入场敌人 · 属性与血量走势","multiplayer"=>"本小局队友输出 · 分玩家查看干员","settings"=>"连接游戏、调整显示和更新",_=>"团队输出与干员详情"};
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
            if (!Theme.IsLoneTrail)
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
    private static void ShowOverviewMetric(TextBlock text,JsonElement exact,JsonElement observed,
        string partialHint="仅汇总已核实数据 · 统计失败占比未知")
    {
        bool partial=exact.ValueKind!=JsonValueKind.Number && observed.ValueKind==JsonValueKind.Number;
        text.Text=OverviewNumber(partial ? observed : exact)+(partial ? "*" : "");
        text.ToolTip=partial ? partialHint : null;
    }

    private static string OverviewNumber(JsonElement value) =>
        value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out double number) && double.IsFinite(number)
            ? Math.Round(number, MidpointRounding.AwayFromZero).ToString("N0", System.Globalization.CultureInfo.InvariantCulture) : "—";
    private async void AddPanel(object sender,RoutedEventArgs e)=>await Command("panel_add");
    private async void OpenConnectionSettings(object sender,RoutedEventArgs e)
    {
        if(sender==WaitingTrendSettings && ChooseOtherPlatform.Visibility==Visibility.Visible && !submittingConnection)
            ConnectionPlatform.SelectedIndex=0;
        await OpenConnectionForm();
    }
    private async void SwitchFromWaiting(object sender,RoutedEventArgs e)
    {
        if(!submittingConnection) ConnectionPlatform.SelectedIndex=1;
        await OpenConnectionForm();
    }
    private async Task OpenConnectionForm()
    {
        await Navigate("settings");
        SettingsPage.ScrollToTop();
        ConnectionPlatform.Focus();
    }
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
                ConnectionDiagnostics.Text=progress+"\n"+ErrorText.Text;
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
        if(!HistoryCacheOnly)
        {
            string notice=State.Text("history_notice");
            HistoryNotice.Text=notice.Length==0 ? "" : notice.Contains("prune_failed")
                ? "旧战绩清理失败。请检查战绩文件夹是否可以写入。"
                : "部分战绩无法读取。请点「刷新」重试，仍有问题可将鼠标移到这里查看详情。";
            HistoryNotice.ToolTip=notice.Length==0 ? null : notice;
        }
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
            historyBattle=id;HistoryInspector.Reset();HistoryPanel.ClearSelection();HistoryExportFeedback.Text="";
        }
        bool available=view.ValueKind==JsonValueKind.Object;
        HistoryPanel.Visibility=HistoryInspector.Visibility=available ? Visibility.Visible : Visibility.Collapsed;
        RefreshHistoryAvailability();
        if(item is null)
        {
            HistorySummary.Text=HistoryCacheOnly ? "连接中断，暂时无法加载战绩。请在设置中点「重新连接」。"
                : State.Text("history_notice").Length>0 ? "暂时没有能打开的战绩。" : EmptyHistoryText;
            return;
        }
        var heading=string.Join(" · ",new[]{ "历史",item.Stage,item.Summary,item.Date }.Where(value=>value.Length>0));
        var hint=available ? "置顶小窗（HUD）继续显示当前战斗。"
            : HistoryCacheOnly ? "这场战绩的详情尚未载入，连接恢复后可查看。" : "正在载入这场战绩的详情。";
        HistorySummary.Text=string.Join("\n",new[]{ heading,item.StageDescription,hint }.Where(value=>value.Length>0));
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
            HistoryFilterFeedback.Visibility=query.Length>0 || Outcome.SelectedIndex>0 || Practice.SelectedIndex>0
                ? Visibility.Visible : Visibility.Collapsed;
            UpdateHistoryFilterHint();
        }
        finally{historyUpdating=false;}
    }
    private void SelectHistoryListItem()
    {
        historyUpdating=true;
        try
        {
            HistoryList.SelectedItem=HistoryList.Items.Cast<HistoryItem>().FirstOrDefault(item=>item.Id==HistorySelectionId);
            UpdateHistoryFilterHint();
        }
        finally{historyUpdating=false;}
    }
    private void UpdateHistoryFilterHint()
    {
        if(HistoryFilterFeedback.Visibility!=Visibility.Visible) return;
        string found=HistoryList.Items.Count==0 ? "没有符合条件的战绩。" : $"找到 {HistoryList.Items.Count} 场战绩。";
        HistoryFilterHint.Text=found+(HistoryList.SelectedItem==null && HistorySelectionId.Length>0
            ? "详情和导出仍是之前选中的那一场。" : "");
    }
    private void ClearHistoryFilter(object sender,RoutedEventArgs e)
    {
        Search.Clear();
        Outcome.SelectedIndex=Practice.SelectedIndex=0;
    }
    private void FilterHistory(object sender,RoutedEventArgs e)=>ApplyHistoryFilter();
    private async void SelectHistory(object sender,SelectionChangedEventArgs e)
    {
        if(historyUpdating || HistoryList.SelectedItem is not HistoryItem item) return;
        UpdateHistoryFilterHint();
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
        historyHidden = !historyHidden;
        HistoryListBorder.Visibility = historyHidden ? Visibility.Collapsed : Visibility.Visible;
        HistoryListToggle.Content = historyHidden ? "展开列表" : "收起列表";
        ArrangeHistory();
    }
    private async void Detect(object sender,RoutedEventArgs e)
    {
        if(SelectedConnectionPlatform=="native_pc") return;
        if(bridge is not {CanSend:true} source || workerUnavailable ||
           recoveryTask is {IsCompleted:false} || closingRequested || updateShutdownPreparing)
        {
            DetectionNote.Text="暂时无法检测。请等连接恢复后再试。";
            return;
        }
        string requestedAdb=ConfiguredAdbPath;
        DetectButton.IsEnabled=false;commands++;
        var request=connectionDetection.Begin(SelectedConnectionPlatform,requestedAdb);
        DetectionNote.Text="正在查找已打开的 MuMu 模拟器…";
        DetectionNote.ToolTip=null;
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
            if(bridge==source && !closingRequested && connectionDetection.IsCurrent(request,SelectedConnectionPlatform,ConfiguredAdbPath))
            {
                DetectionNote.Text="检测失败。请确认 MuMu 已启动并开启 ADB 调试，再点「检测模拟器」。";
                DetectionNote.ToolTip=ex.Message;
            }
        }
        finally{DetectButton.IsEnabled=true;commands--;}
    }
    private void ShowDetection(JsonElement diag)
    {
        FillDetectedValue(AdbPath,ref adbPathDetected,diag.Text("adb_path"));
        FillDetectedValue(Serial,ref serialDetected,diag.Text("selected_serial"));
        DetectionNote.ToolTip=string.Join(" · ",new[]{diag.Text("message"),diag.Text("error")}.Where(text=>text.Length>0));
        DetectionNote.Text=diag.Text("status") switch
        {
            "needs_selection" => "可在 MuMu 的 ADB 调试设置中核对端口号，例如 16384。",
            "ready_unique" => "已找到模拟器。请确认选择，再点「应用设置并重连」。",
            "adb_missing" => "找不到 MuMu 的连接工具。请确认已安装 MuMu 12，或展开「手动连接」检查 ADB 路径。",
            "no_instance" => "还没找到模拟器。请打开 MuMu 12 和游戏，开启 ADB 调试后再检测。",
            _ => "无法连接。请打开 MuMu 12，检查 ADB 调试和 Root 权限后再检测。",
        };
        Instances.Items.Clear();
        foreach(var instance in diag.Get("instances").Items())
        {
            string serial=instance.Text("primary_serial");
            Instances.Items.Add(new ListBoxItem
            {
                Content=string.Join(" · ",new[]{instance.Text("model"),serial,
                    !instance.Bool("accessible") ? "无法连接" : !instance.Bool("certified") ? "不支持此模拟器" : ""}
                    .Where(text=>text.Length>0)),
                ToolTip=instance.Text("problem") is {Length:>0} problem ? problem : null,
                Tag=serial,
                IsEnabled=instance.Bool("accessible")&&instance.Bool("certified"),
            });
        }
        Instances.Visibility=Instances.Items.Count>0 ? Visibility.Visible : Visibility.Collapsed;
        ConnectionEdited();
    }
    private void ChooseInstance(object sender,SelectionChangedEventArgs e)
    {
        if(Instances.SelectedItem is ListBoxItem item)
        {
            Serial.Text=(string)item.Tag;
            serialDetected=false;
            AutoDetect.IsChecked=false;
            DetectionNote.Text="已选择 "+ConfiguredSerial+"。请点「应用设置并重连」。";
            ConnectionEdited();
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
    private async void ApplySettings(object sender,RoutedEventArgs e)=>await ApplyConnectionAsync();
    private async Task ApplyConnectionAsync()
    {
        if(closingRequested || quitting || updateShutdownPreparing || submittingConnection) return;
        if(SelectedConnectionPlatform=="mumu" && Instances.Items.Cast<ListBoxItem>().Count(item=>item.IsEnabled)>1 &&
            Instances.SelectedItem==null && ConfiguredSerial.Length==0)
        {
            ShowConnectionIssue("请在列表里选择正在玩游戏的模拟器，再点「应用设置并重连」。",Instances);
            return;
        }
        if(SelectedConnectionPlatform=="mumu" && AutoDetect.IsChecked!=true && ConfiguredSerial.Length==0)
        {
            ManualConnection.IsExpanded=true;
            ShowConnectionIssue("请勾选「自动检测模拟器」，或填入端口地址。",Serial);
            return;
        }
        if(SelectedConnectionPlatform=="native_pc" && string.IsNullOrWhiteSpace(NativeGameRoot.Text))
        {
            if(launcherSearch is {IsCancellationRequested:false})
            {
                ApplyFeedback.Text="请先确认安装路径，再点「应用设置并重连」。";
                return;
            }
            if(LauncherChoices.Visibility==Visibility.Visible)
            {
                ShowConnectionIssue("请选择一个启动器，或点「选择文件夹」。",LauncherChoices);
                return;
            }
        }
        submittingConnection=true;
        ConnectionFields.IsEnabled=ApplyConnectionButton.IsEnabled=UndoConnectionButton.IsEnabled=false;
        ApplyFeedback.Text="正在检查连接设置…";
        try
        {
            if(SelectedConnectionPlatform=="native_pc")
            {
                directorySearch?.Cancel();
                string input=NativeGameRoot.Text;
                var result=await Task.Run(()=>NativeGameDirectory.Check(input));
                if(closingRequested || quitting || updateShutdownPreparing) return;
                ShowDirectoryCheck(result);
                if(!result.IsValid)
                {
                    ConnectionFields.IsEnabled=true;
                    if(result.Choices!=null) ShowConnectionIssue("请选择一个游戏目录后再应用。",GameDirectoryChoices);
                    else ShowConnectionIssue("未应用，请检查安装路径。",NativeGameRoot);
                    return;
                }
            }
            if(bridge is not {CanSend:true} || workerUnavailable) await ReconnectObserver();
            if(workerUnavailable || closingRequested || quitting || updateShutdownPreparing)
            {
                ApplyFeedback.Text="还没应用。连接恢复后，请再点「应用设置并重连」。";
                return;
            }
            ApplyFeedback.Text="正在应用设置并重新连接…";
            bool applied=await SendConnectionSettings();
            if(applied)
            {
                savedConnection=CurrentConnection;
                ClearLauncherChoices();
                ApplyFeedback.Text="已应用设置。请按下方「当前状态」的提示操作。";
                RefreshConnectionReminder();
                ConnectionObserverStatus.BringIntoView();
            }
            else ApplyFeedback.Text="未能确认设置已保存。请检查连接和文件夹写入权限，再点「应用设置并重连」。";
        }
        finally
        {
            submittingConnection=false;
            ConnectionFields.IsEnabled=ApplyConnectionButton.IsEnabled=UndoConnectionButton.IsEnabled=true;
            RefreshConnectionReminder();
        }
    }
    private Task<bool> SendConnectionSettings()
    {
        var config=new{event_queue_memory_mib=(int)State.Get("connection_config").Number("event_queue_memory_mib",1024),adb_path=ConfiguredAdbPath,serial=ConfiguredSerial,auto_detect=AutoDetect.IsChecked==true,
            platform=SelectedConnectionPlatform,
            native_pc_event_backend=SelectedNativeEventBackend,
            native_pc_event_feed=string.IsNullOrWhiteSpace(NativeEventFeed.Text) ? null : NativeEventFeed.Text.Trim(),
            native_game_root=string.IsNullOrWhiteSpace(NativeGameRoot.Text) ? null : NativeGameRoot.Text.Trim()};
        return SubmitCommand("connection_apply",new(){["config"]=config,["events"]=EventsEnabled.IsChecked==true});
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
        HistoryExportFeedback.Text="正在保存…";
        HistoryExportFeedback.ToolTip=null;
        await ExportHistory(frozen,format,dialog.FileName,png);
        if(HistoryExportFeedback.Text=="正在保存…") HistoryExportFeedback.Text="未能确认文件已保存。请检查连接和保存位置。";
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
        launcherSearch?.Cancel();
        directorySearch?.Cancel();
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
        string? deliveryError = null;
        if (experience != null)
        {
            try { deliveryError = await experience.Finish(App.StateDirectory, DesktopLog.RunId, code == 0 && bridge != null, forUpdate); }
            catch (Exception) { deliveryError = "local"; }
        }
        WriteQuitLog($"event=desktop_shutdown code={code}" + (deliveryError == null ? "" : $" delivery_error={deliveryError}"));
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
