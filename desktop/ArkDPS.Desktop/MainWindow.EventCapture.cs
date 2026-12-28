using System.Collections.Generic;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    private bool eventCaptureCommandPending;
    private bool eventCaptureRequestedPause;
    private string eventCaptureRequestError = "";
    private double eventCaptureErrorRevision;
    private BridgeClient? eventCaptureErrorSource;
    private const string PauseCaptureHelp = "游戏卡顿时，可以暂停记录每次攻击和治疗。\n总伤害、总治疗和帧率会继续更新。暂停期间的明细无法补回。";
    private const string ResumeCaptureHelp = "点「继续采集」，从现在起记录每次攻击和治疗。\n暂停期间的明细无法补回。";

    private void SetEventCaptureRequestError(string error)
    {
        eventCaptureRequestError = error;
        eventCaptureErrorRevision = State.Get("event_capture_control").Number("revision");
        eventCaptureErrorSource = bridge;
        UpdateEventCaptureControl();
    }

    private void UpdateEventCaptureControl()
    {
        var control = State.Get("event_capture_control");
        if (eventCaptureRequestError.Length > 0 && (eventCaptureErrorSource != bridge ||
            control.Number("revision") > eventCaptureErrorRevision))
            eventCaptureRequestError = "";

        bool pausedKnown = control.Get("paused").ValueKind is JsonValueKind.True or JsonValueKind.False;
        bool requestedKnown = control.Get("requested_paused").ValueKind is JsonValueKind.True or JsonValueKind.False;
        bool paused = control.Bool("paused");
        bool supported = control.Bool("supported");
        string phase = control.Text("state");
        string reason = control.Text("error");
        if (reason.Length == 0) reason = control.Text("reason");
        bool pending = phase is "pausing" or "resuming" || eventCaptureCommandPending ||
            supported && pausedKnown && requestedKnown && (phase is "running" or "paused") &&
            control.Bool("requested_paused") != paused;
        bool requestingPause = eventCaptureCommandPending ? eventCaptureRequestedPause
            : phase == "pausing" || phase != "resuming" && control.Bool("requested_paused");
        bool confirmed = pausedKnown && (phase == "running" && !paused || phase == "paused" && paused || phase == "error");
        bool connected = !workerUnavailable && !(responseStale && !applying);
        bool enabled = supported && confirmed && !pending && connected &&
            !closingRequested && !quitting && !updateShutdownPreparing && recoveryTask is not { IsCompleted:false };
        string action = paused ? "继续采集" : "暂停采集";
        string status;
        string detail;
        string diagnostic = "";
        bool failed = false;
        bool showActionHelp = false;

        if (!connected)
        {
            status = "连接中断，请重新连接。";
            detail = "点「恢复主面板」，在「设置」里重新连接后再试。";
        }
        else if (!supported || phase == "unavailable")
        {
            enabled = false;
            status = "暂时不能暂停或继续采集。";
            detail = "请等游戏连接后再试。如果仍不能操作，点「恢复主面板」，到「设置」查看连接状态。";
            diagnostic = reason;
        }
        else if (pending)
        {
            action = requestingPause ? "正在暂停…" : "正在继续…";
            status = requestingPause ? "正在确认暂停，请稍候。" : "正在确认恢复，请稍候。";
            detail = "累计统计和帧率会继续更新。";
        }
        else if (!confirmed)
        {
            enabled = false;
            status = "正在检查采集状态，请稍候。";
            detail = "如果长时间没有变化，点「恢复主面板」，在「设置」里重新连接。";
            diagnostic = reason;
        }
        else if (phase == "error" || eventCaptureRequestError.Length > 0)
        {
            failed = true;
            action = paused ? "重试继续" : "重试暂停";
            status = paused ? "操作失败，目前已暂停。" : "操作失败，仍在记录。";
            detail = $"请点「{action}」。如果仍然失败，点「恢复主面板」，在「设置」里重新连接。";
            diagnostic = eventCaptureRequestError.Length > 0 ? eventCaptureRequestError : reason;
        }
        else
        {
            status = paused ? "逐次记录已暂停，累计统计和帧率仍在更新。" : "正在记录每次攻击和治疗。";
            detail = paused ? ResumeCaptureHelp : PauseCaptureHelp;
            showActionHelp = true;
        }

        SideEventCaptureButton.Content = action;
        SideEventCaptureButton.IsEnabled = enabled;
        string help = showActionHelp ? detail : status + "\n" + detail;
        SideEventCaptureButton.ToolTip = diagnostic.Length == 0 ? help : help + "\n\n诊断信息\n" + diagnostic;
        AutomationProperties.SetName(SideEventCaptureButton, pending
            ? requestingPause ? "正在暂停采集" : "正在继续采集"
            : (failed ? "重试" : "") + (paused ? "继续采集" : "暂停采集"));
        AutomationProperties.SetItemStatus(SideEventCaptureButton, status);
        AutomationProperties.SetHelpText(SideEventCaptureButton, help);
        SideEventCaptureButton.SetResourceReference(Control.ForegroundProperty, failed ? "Danger" : "Ink");
    }

    private async void ToggleEventCapture(object sender, RoutedEventArgs e) => await RequestEventCaptureToggle();

    private async Task RequestEventCaptureToggle()
    {
        if (!SideEventCaptureButton.IsEnabled || eventCaptureCommandPending) return;
        if (bridge is not { CanSend:true })
        {
            SetEventCaptureRequestError("采集连接不可用，恢复连接后再试。");
            return;
        }
        eventCaptureRequestedPause = !State.Get("event_capture_control").Bool("paused");
        eventCaptureRequestError = "";
        eventCaptureCommandPending = true;
        UpdateEventCaptureControl();
        try { await Command("event_pause", new Dictionary<string, object?> { ["paused"] = eventCaptureRequestedPause }); }
        finally
        {
            eventCaptureCommandPending = false;
            UpdateEventCaptureControl();
        }
    }
}
