using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace ArkDPS.Desktop;

internal partial class FeedbackWindow : Window
{
    private static readonly Dictionary<string, string> Issues = new()
    {
        ["lag"] = "游戏卡顿", ["stalled"] = "统计停止更新",
        ["numbers"] = "统计数字异常", ["history"] = "战绩没有保存",
        ["disconnect"] = "连接断开或游戏闪退", ["other"] = "其他问题"
    };

    private readonly ExperienceStore store;
    private readonly FeedbackObservation snapshot;
    private readonly Func<CancellationToken, FeedbackPreview>? read;
    private readonly CancellationTokenSource lifetime = new();
    private FeedbackPreview? available;
    private DiagnosticEvent[] trace = [];
    private string? selected;
    private string[] shown = [];
    private bool loading, completed;

    internal FeedbackWindow(ExperienceStore store, ExperienceDeployment deployment, FeedbackObservation snapshot,
        Func<CancellationToken, FeedbackPreview>? read = null, FeedbackPreview? preview = null)
    {
        InitializeComponent();
        MaxHeight = Math.Max(MinHeight, SystemParameters.WorkArea.Height);
        this.store = store;
        this.snapshot = snapshot;
        this.read = read;
        available = preview;
        UseIncident.Checked += (_, _) => UpdateChoices();
        UseIncident.Unchecked += (_, _) => UpdateChoices();
        Closed += (_, _) => { lifetime.Cancel(); lifetime.Dispose(); };
        PreviewTitle.Text = "本次将提供的信息";
        Summary.Text = snapshot.Summary();
        Description.MaxLength = FeedbackDiagnostics.NoteLimit;
        foreach (var (code, title) in Issues)
        {
            var choice = new RadioButton
            {
                Content = new TextBlock { Text = title, TextWrapping = TextWrapping.Wrap },
                VerticalContentAlignment = VerticalAlignment.Center, Foreground = Foreground,
                GroupName = "FeedbackIssue", Margin = new Thickness(0, 6, 6, 6), FontSize = 14
            };
            choice.Checked += (_, _) =>
            {
                selected = code;
                UseIncident.IsChecked = false;
                PreviewTitle.Text = $"{title} · 点击反馈时的状态";
                ReadOnce();
                UpdateChoices();
            };
            Options.Children.Add(choice);
        }
        SendOnce.Content = store.LocalOnly ? "仅预览问题" : "仅发问题";
        WithTrace.Content = store.LocalOnly ? "含日志预览" : "附诊断发送";
        Forget.Content = store.LocalOnly ? "清除这些预览" : "清除并申请删除这些反馈";
        Disclosure.Text = store.LocalOnly
            ? "反馈和诊断记录仅保存在本机，不会上传，也不会让您加入体验改善计划。"
            : "本次反馈独立于体验改善计划。问题、描述、上方状态和一次性编号仅用于排查故障。\n" +
              "「仅发问题」不附带日志。只有选择「附诊断发送」，才会附上预览中的脱敏记录。\n" +
              $"退出软件时加密发送，最多重试 {ExperienceContract.PendingDays} 天。反馈保留 {ExperienceContract.FeedbackDays} 天，可在这里申请删除。\n{deployment.Contact}";
        Refresh(store.Read());
    }

    private async void ReadOnce()
    {
        if (loading || available != null || read == null) return;
        loading = true;
        var lifetimeToken = lifetime.Token;
        using var budget = CancellationTokenSource.CreateLinkedTokenSource(lifetimeToken);
        budget.CancelAfter(TimeSpan.FromMilliseconds(200));
        try { available = await Task.Run(() => read(budget.Token), budget.Token); }
        catch (Exception) { available = new([], []); }
        loading = false;
        if (!lifetimeToken.IsCancellationRequested && !completed) UpdateChoices();
    }

    private void NoteChanged(object sender, TextChangedEventArgs args)
    {
        if (NoteHint != null && store != null) UpdateChoices();
    }

    private void UpdateChoices()
    {
        bool valid = FeedbackDiagnostics.ValidNote(Description.Text.Trim());
        NoteHint.Text = valid
            ? (store.LocalOnly ? "" : "描述会随反馈发送。") +
              $"请勿填写姓名、账号或联系方式等个人信息。{Description.Text.Length} / {Description.MaxLength}"
            : "请删去联系方式、长串数字、链接、路径或特殊符号。";
        if (completed) return;
        bool canChoose = snapshot.Platform == "mumu" && selected is ("disconnect" or "other") &&
            available is { Last.Length: > 0 };
        UseIncident.Visibility = canChoose ? Visibility.Visible : Visibility.Collapsed;
        bool lastOnly = canChoose && UseIncident.IsChecked == true;
        bool earlierRun = available?.FromOtherRun == true;
        IncidentChoice.Text = "只选最近一次 MuMu 异常摘要" + (earlierRun ? "（其他运行）" : "（本次运行）");
        trace = selected != null && available != null ?
            FeedbackDiagnostics.Relevant(lastOnly ? available.Last : available.Current, selected, snapshot.Platform) : [];
        SendOnce.IsEnabled = selected != null && valid && Options.IsEnabled;
        WithTrace.IsEnabled = SendOnce.IsEnabled && trace.Length != 0;
        WithTrace.Visibility = selected != null && !loading && trace.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        PreviewTrace.Visibility = trace.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        PreviewTrace.Header = $"预览脱敏诊断 · {trace.Length} 条";
        bool old = trace.Any(x => x.Event == "mumu_recency");
        TraceLines.Text = string.Join("\n", trace.Select(x => x.Describe(!old)));
        TraceHint.Text = selected == null ? "选择问题后可预览最近两分钟的相关诊断。" :
            loading ? "正在查找相关记录，您也可以选择不附带诊断。" :
            lastOnly ? "选择附诊断时只附上方摘要。顶部状态取自点击反馈时，可能与异常发生时不同。" :
            canChoose ? (trace.Length == 0 ? "当前没有相关诊断。" : "当前预览为本次运行最近两分钟的记录。") +
                "勾选后改用本机 24 小时内的最近一次摘要，可能来自重启前或调试期间。不会附加原始日志。" :
            trace.Length == 0 ? "未找到可用的相关记录，仍可反馈问题。" :
            "仅含本次运行中点击前两分钟的相关事件。时间按 5 秒分档，帧率按 15 秒分段。";
    }

    private void Refresh(ExperienceProfile state)
    {
        shown = state.Feedback.Select(x => x.Key).ToArray();
        History.Header = $"本机反馈记录与删除（{shown.Length}）";
        History.Visibility = shown.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        Receipts.Text = string.Join("\n\n", state.Feedback.AsEnumerable().Reverse().Select(item =>
        {
            var mode = store.LocalOnly ? "预览" : item.Sent ? "已发送" : item.Due(store.Today) ? "待发送" : "未确认，已停止重试";
            var note = item.Note == "" ? "" : "\n" + item.Note;
            var logs = item.Trace.Length == 0 ? "" : $"\n附 {item.Trace.Length} 条脱敏诊断";
            return $"{Issues[item.Issue]} · {mode} · {item.Reference}\n{item.Observation.Summary()}{note}{logs}";
        }));
        Options.IsEnabled = !completed && state.Feedback.Count(x => x.Day == store.Today) < 3;
        if (!Options.IsEnabled && !completed) Notice.Text = "今天已保存三份反馈。";
        UpdateChoices();
    }

    private void SendClick(object sender, RoutedEventArgs args)
    {
        bool attach = sender == WithTrace;
        if (completed || selected == null || !SendOnce.IsEnabled || (attach && !WithTrace.IsEnabled)) return;
        try
        {
            var ticket = FeedbackReceipt.Create(snapshot, selected) with
            {
                Note = Description.Text.Trim(), Trace = attach ? trace.ToArray() : []
            };
            var state = store.AddFeedback(ticket);
            completed = true;
            Refresh(state);
            Notice.Text = store.LocalOnly ? "已保存本机预览。" :
                $"已保存 · {ticket.Reference}。正常退出时尝试发送，可在记录中申请删除。";
            Options.IsEnabled = Description.IsEnabled = SendOnce.IsEnabled = WithTrace.IsEnabled = false;
            UseIncident.IsEnabled = false;
            SendOnce.Visibility = WithTrace.Visibility = Visibility.Collapsed;
            if (!attach) PreviewTrace.Visibility = Visibility.Collapsed;
            TraceHint.Text = attach ? $"已附 {ticket.Trace.Length} 条脱敏诊断。" : "未附日志。";
            Cancel.Content = "完成";
        }
        catch (Exception) { Notice.Text = "未能保存，请检查本机存储、日期和今日提交次数。"; }
    }

    private void ForgetClick(object sender, RoutedEventArgs args)
    {
        if (shown.Length == 0) return;
        try
        {
            Refresh(store.ClearFeedback(shown));
            Notice.Text = store.LocalOnly ? "本机预览已清除。" : "本机记录已清除，正常退出时会申请删除。";
        }
        catch (Exception) { Notice.Text = "未能清除，请检查本机存储后重试。"; }
    }
}
