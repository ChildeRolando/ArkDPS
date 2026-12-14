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
            profile.Enabled ? "你已加入体验改善计划" : "是否加入体验改善计划？";
        Purpose.Text = local
            ? "当前版本未接入接收服务。可在本机试用报告汇总，试用选择不会授权以后的联网版本。"
            : "用以下汇总数据改善连接、战斗统计和更新体验。自愿参加，拒绝不影响任何功能。未满 14 周岁请勿加入。";
        Disclosure.Text = local ? "只使用已有记录，不增加战斗采样。" :
            $"接收方及联系方式　{deployment.Contact}。退出软件时向 {deployment.Origin!.Host} 加密发送，每天最多成功发送一批体验报告。";
        Basis.Text = "随机标识用于去重、分析留存和版本变化，可随时更换。不增加战斗采样，不发送游戏账号、阵容、战斗数值明细、设备序列号、文件路径或原始日志。";
        ControlInfo.Text = local ? "只保留最近一份汇总。关闭预览即清除本机报告和标识。" :
            $"只发送近 {ExperienceContract.PendingDays} 天的报告，服务端按报告日期保存 {ExperienceContract.RetentionDays} 天。可在设置中查看报告、退出或更换标识。退出或更换标识会清空本机报告，并在退出软件时申请删除旧数据。离线时保留删除请求以便重试。";
        if (profile.Enabled) ControlInfo.Text += " 主动发送的一次性反馈单独管理。";
        var groups = profile.Enabled ? profile.Groups : ExperienceContract.Groups;
        void Item(string group, string title, string text)
        {
            if (groups.Contains(group)) DataList.Items.Add(new DataItem(title, text));
        }
        DataList.Items.Add(new DataItem("基本信息", "随机标识、报告编号、启动日期、软件版本、首次使用分类和报告状态"));
        Item("connection", "连接体验", "平台、游戏版本档位、连接方式、耗时区间和采集运行结果");
        Item("quality", "统计质量", "战绩保存、暂停、事件覆盖缺口、护盾未知和归属冲突次数");
        Item("performance", "流畅度", "已有帧率分布、统计停更与恢复次数、处理器和内存档位");
        Item("updates", "软件更新", "检查、下载准备、增量转全包和启动结果");
        Item("features", "显示偏好", "皮肤、数值单位、侧栏、HUD 和卫戍设置");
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
                $"含你的随机标识。待发送 {profile.Pending.Count} 份，可逐份查看。";
            localReports = profile.Pending.AsEnumerable().Reverse().Prepend(profile.Latest!)
                .DistinctBy(r => r.ReportId).ToArray();
            foreach (var report in localReports)
            {
                string status = profile.Pending.Any(r => r.ReportId == report.ReportId) ? "待发送" : "最近一次";
                ReportPicker.Items.Add($"{status} · {report.Day:yyyy-MM-dd} · {report.Version} · #{ReportPicker.Items.Count + 1}");
            }
            ReportPicker.Visibility = localReports.Length > 1 ? Visibility.Visible : Visibility.Collapsed;
            ReportPicker.SelectedIndex = 0;
            return;
        }
        Preview.Header = "查看报告样例";
        PreviewLabel.Text = "以下为模拟内容，展示拟分享的字段。";
        var demo = new ExperienceReport(new string('1', 32), store.Today, "1.0.0-rc.61", "new",
            groups) { Outcome = "complete" };
        demo.Add("connection_attempt"); demo.Add("connected"); demo.Label("first_result", "connected");
        demo.Add("history_saved", 2); demo.Add("pc_fps_high", 180); demo.Add("check_ok");
        demo.Label("theme", "babel");
        ShowReport(demo, new string('0', 64));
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
