using System;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace ArkDPS.Desktop;

internal partial class ExperienceWindow : Window
{
    private readonly ExperienceStore store;
    private readonly ExperienceProfile profile;
    private sealed record DataItem(string Title, string Description);
    private ExperienceReport[] localReports = [];
    internal ExperienceProfile? Decision { get; private set; }
    internal ExperienceWindow(ExperienceStore store, ExperienceProfile profile, ExperienceDeployment deployment)
    {
        InitializeComponent();
        MaxHeight = Math.Max(MinHeight, SystemParameters.WorkArea.Height);
        this.store = store;
        this.profile = profile;
        bool local = store.LocalOnly;
        Heading.Text = local ? "本机预览 · 不会上传" :
            profile.Enabled ? "您已加入体验改善计划" : "您愿意帮助改进 ArkDPS 吗？";
        Purpose.Text = local
            ? "您可以在本机预览体验报告。开启预览不会授权任何版本上传数据。"
            : "我们希望通过以下汇总信息，找出连接失败、统计中断和更新出错的原因。\n" +
              (profile.Enabled ? "您可随时退出，不影响任何功能。" : "加入完全自愿，您可以随时退出。不加入也能使用全部功能。");
        Disclosure.Text = "我们承诺，绝不会通过本计划获取或使用您的个人隐私信息。\n" +
            "报告不含姓名、联系方式、游戏账号或 UID，也不会用于识别您的身份。";
        Basis.Text = "只汇总已有记录，不额外采样。报告不含阵容、战斗明细、设备序列号、路径或原始日志。\n" +
            "本机生成的随机标识仅用于去重、统计回访和版本变化，可随时更换。";
        ControlInfo.Text = local ? "本机只保留最近一份报告。关闭预览后，报告和随机标识会一并清除。" :
            $"退出软件时加密发送近 {ExperienceContract.PendingDays} 天的报告，每天最多成功发送一批。报告保留 {ExperienceContract.RetentionDays} 天。\n" +
            "您可在设置中查看报告、退出计划或更换标识。退出计划或更换标识时会清空本机报告，并在退出软件时申请删除旧报告。离线时稍后重试。" +
            (profile.Enabled ? "一次性反馈请在反馈窗口单独管理。" : "") +
            $"\n{deployment.Contact}";
        var groups = profile.Enabled ? profile.Groups : ExperienceContract.Groups;
        void Item(string group, string title, string text)
        {
            if (groups.Contains(group)) DataList.Items.Add(new DataItem(title, text));
        }
        DataList.Items.Add(new DataItem("基本信息", "随机标识、报告编号、启动日期、版本、是否首次使用和报告状态"));
        Item("connection", "连接体验", "平台、游戏版本、连接方式、首连结果与耗时范围、连接尝试及采集结果");
        Item("quality", "统计质量", "是否收到统计、战绩保存、统计暂停、记录缺失、护盾未知和归属冲突次数");
        Item("performance", "流畅度", "帧率分布、中断与恢复次数、CPU 核心数和内存容量范围");
        Item("updates", "软件更新", "更新检查、下载和启动结果，是否切换为完整包下载");
        Item("features", "显示偏好", "皮肤、数值单位、侧栏、悬浮窗和卫戍协议设置");
        if (profile.Enabled)
        {
            Management.Visibility = Visibility.Visible;
            Leave.Content = local ? "关闭预览并清除" : "退出并申请删除";
            SavePlan.Visibility = Visibility.Collapsed;
        }
        Back.Content = profile.Enabled || local ? "关闭" : "不同意";
        SavePlan.Content = local ? "开启本机预览" : "同意加入";
        if (profile.Latest != null)
        {
            Preview.Header = "查看本机报告";
            PreviewLabel.Text = store.LocalOnly ? "最近一次汇总，未发送。" :
                ReportStatus(profile, store.Today) + "报告含您的随机标识。";
            localReports = profile.Pending.AsEnumerable().Reverse().Prepend(profile.Latest!)
                .DistinctBy(r => r.ReportId).ToArray();
            foreach (var report in localReports)
            {
                string status = store.LocalOnly ? "本机预览" :
                    profile.Pending.Any(r => r.ReportId == report.ReportId) ? "待发送" : "已发送";
                ReportPicker.Items.Add($"{status} · {report.Day:yyyy-MM-dd} · {report.Version} · #{ReportPicker.Items.Count + 1}");
            }
            ReportPicker.Visibility = localReports.Length > 1 ? Visibility.Visible : Visibility.Collapsed;
            ReportPicker.SelectedIndex = 0;
            return;
        }
        Preview.Header = "查看报告样例";
        PreviewLabel.Text = "以下是模拟数据，供您了解报告内容。";
        var demo = new ExperienceReport(new string('1', 32), store.Today, "1.0.0-rc.61", "new",
            groups) { Outcome = "complete" };
        demo.Add("connection_attempt"); demo.Add("connected"); demo.Label("first_result", "connected");
        demo.Add("history_saved", 2); demo.Add("pc_fps_high", 180); demo.Add("check_ok");
        demo.Label("theme", "babel");
        ShowReport(demo, new string('0', 64));
    }

    internal static string ReportStatus(ExperienceProfile state, DateOnly today)
    {
        bool sentToday = state.Sent == today;
        string last = sentToday ? "今天已成功发送一批。" :
            state.Sent is { } day ? $"上次成功发送于 {day:yyyy-MM-dd}。" : "";
        if (state.Pending.Count == 0)
            return last.Length == 0 ? "正常退出软件时自动发送报告。" : last;
        string next = sentToday ? "明天起正常退出软件时再发送。" : "下次正常退出软件时尝试发送。";
        return last + $"{state.Pending.Count} 份待发送，" + next;
    }

    private void ReportSelected(object sender, SelectionChangedEventArgs e)
    {
        int index = ReportPicker.SelectedIndex;
        if (index >= 0 && index < localReports.Length)
            ShowReport(localReports[index], profile.Secret!);
    }

    private void ShowReport(ExperienceReport report, string secret)
    {
        var bytes = ExperienceContract.Encode(secret, report.Groups, [report]);
        using var doc = JsonDocument.Parse(bytes);
        Payload.Text = JsonSerializer.Serialize(doc.RootElement, new JsonSerializerOptions { WriteIndented = true });
    }

    private void Apply(string[] groups, bool reset = false)
    {
        try
        {
            Decision = store.Configure(profile.Revision, groups, reset);
            Close();
        }
        catch (Exception)
        {
            Notice.Text = "设置未保存。请检查本机写入权限，或重新打开此窗口再试。";
        }
    }

    private void SaveClick(object sender, RoutedEventArgs e)
    {
        if (!profile.Enabled) Apply(ExperienceContract.Groups);
    }

    // The invitation is shown once. Cancel, Escape and the title-bar close
    // button all have the same effect, without creating an identifier.
    internal ExperienceProfile FinishInvitation() => Decision ??
        (!profile.Decided ? store.Configure(profile.Revision, []) : store.Read());

    private void ResetClick(object sender, RoutedEventArgs e)
    {
        if (MessageBox.Show(this, "旧标识和报告将被清除。确认更换随机标识？",
            "更换标识", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes)
            Apply(profile.Groups, reset: true);
    }
    private void LeaveClick(object sender, RoutedEventArgs e) => Apply([]);
}
