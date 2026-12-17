using System;
using System.Diagnostics;
using System.Reflection;
using System.Threading.Tasks;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Interop;
using ArkDPS.Desktop;

internal static class RefreshBudgetTests
{
    private const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    private static int passed;
    private static void Check(string name, bool value)
    {
        if (!value) throw new InvalidOperationException(name);
        passed++;
    }

    private static JsonObject Snapshot(string status = "live", int amount = 111) => new()
    {
        ["protocol"] = 1, ["battle_id"] = "injected-refresh-battle", ["game_time"] = 12,
        ["status"] = status,
        ["status_text"] = status == "stale" ? "数据已过期 · 等待下一次可靠采样" : "正在统计",
        ["error"] = "", ["warnings"] = new JsonArray(), ["history"] = new JsonArray(),
        ["observer_status"] = "ready", ["event_status"] = "recording",
        ["effective_connection_config"] = new JsonObject { ["platform"] = "mumu" },
        ["layout"] = new JsonObject { ["theme"] = Theme.Key, ["number_units"] = "western", ["event_observation"] = true },
        ["panels"] = new JsonArray(new JsonObject
        {
            ["config"] = new JsonObject { ["panel_id"] = "injected-refresh-panel", ["category"] = "damage", ["ranking"] = "total", ["rate_basis"] = "recent_5s" },
            ["title"] = "已观察伤害", ["source"] = new JsonObject { ["owner-a"] = new JsonObject { ["damage"] = amount } },
            ["entries"] = new JsonArray(new JsonObject { ["owner_id"] = "owner-a", ["name"] = "fixture actor", ["value"] = amount, ["display_value"] = amount.ToString() }),
        }),
        ["enemy"] = new JsonObject { ["status"] = "ready", ["rows"] = new JsonArray(), ["series"] = new JsonArray() },
    };

    internal static void Run()
    {
        if (Application.Current is null) { var app = new App(); app.InitializeComponent(); }
        var window = new MainWindow();
        var type = typeof(MainWindow);
        type.GetField("initialized", Private)!.SetValue(window, true); // Skip placement/startup; controls only.
        var poll = type.GetMethod("Poll", Private)!;
        var lastResponse = type.GetField("lastResponse", Private)!;
        var stale = type.GetMethod("MarkDataStale", Private)!;
        var unavailable = type.GetMethod("ShowWorkerUnavailable", Private)!;
        var responseStale = type.GetField("responseStale", Private)!;
        var workerUnavailable = type.GetField("workerUnavailable", Private)!;
        try
        {
            foreach (string skin in new[] { Theme.LoneTrail, Theme.LoneTrailModern, Theme.People, Theme.Babel })
            {
                Theme.Apply(skin);
                workerUnavailable.SetValue(window, false);
                var overview = Snapshot();
                var analysis = new JsonObject
                {
                    ["battle_id"] = "injected-refresh-battle", ["game_time"] = 12, ["segment"] = 0,
                    ["observed_team_average_dps"] = 102.5, ["partial_peak_dps"] = 150,
                    ["observed_team_total_damage"] = 1230,
                };
                overview["live_analysis"] = analysis;
                window.ApplyState(JsonSerializer.SerializeToElement(overview));
                Check(skin + " verified subset fills all three overview readings",
                    window.AverageDps.Text == "103*" && window.PeakDps.Text == "150*" &&
                    window.TotalDamage.Text == "1,230*" && window.PeakDps.ToolTip != null);
                analysis["team_average_dps"] = 110;
                analysis["observed_peak_dps"] = 140;
                analysis["team_total_damage"] = 1320;
                window.ApplyState(JsonSerializer.SerializeToElement(overview));
                Check(skin + " full readings replace partial values and clear the warning",
                    window.AverageDps.Text == "110" && window.PeakDps.Text == "140" &&
                    window.TotalDamage.Text == "1,320" && window.PeakDps.ToolTip == null);
                window.ApplyState(JsonSerializer.SerializeToElement(Snapshot()));
                Check(skin + " unknown readings do not reuse a previous total or peak",
                    window.AverageDps.Text == "—" && window.PeakDps.Text == "—" && window.TotalDamage.Text == "—");
                var panel = window.Panels["injected-refresh-panel"];
                stale.Invoke(window, new object[] { "stale", "数据已过期 · 等待 worker 响应" });
                Check(skin + " delayed reply is stale without retiring its worker",
                    (bool)responseStale.GetValue(window)! && !(bool)workerUnavailable.GetValue(window)!);
                Check(skin + " delayed reply retains the exact accepted row",
                    panel.Rows.Items.Count == 1 && ((RowItem)panel.Rows.Items[0]).Entry.Number("value") == 111);
                Check(skin + " delayed reply does not initiate worker recovery",
                    type.GetField("recoveryTask", Private)!.GetValue(window) is null && window.Status.Text == "统计响应慢 · 数据未更新");

                window.ApplyState(JsonSerializer.SerializeToElement(Snapshot("stale")));
                Check(skin + " responsive IPC does not certify an old capture as fresh",
                    !(bool)responseStale.GetValue(window)! && window.State.Text("status") == "stale" && window.Status.Text.Contains("数据已过期"));
                // A delayed reply and an old capture can occur consecutively, in either order.
                lastResponse.SetValue(window, Stopwatch.GetTimestamp() - 3 * Stopwatch.Frequency);
                ((Task)poll.Invoke(window, null)!).GetAwaiter().GetResult();
                Check(skin + " a missed response after an old capture takes priority over the capture warning",
                    (bool)responseStale.GetValue(window)! && window.Status.Text == "统计响应慢 · 数据未更新" &&
                    window.ConnectionStatusSummary.Text == window.Status.Text &&
                    ((RowItem)panel.Rows.Items[0]).Entry.Number("value") == 111);
                stale.Invoke(window, new object[] { "stale", "统计刷新失败 · 保留最后有效记录" });
                Check(skin + " a refresh failure also supersedes the old capture warning", window.Status.Text == "统计更新失败");
                window.ApplyState(JsonSerializer.SerializeToElement(Snapshot("stale")));
                Check(skin + " a new response restores the capture warning until a fresh sample arrives",
                    !(bool)responseStale.GetValue(window)! && window.Status.Text == "数据已过期");
                window.ApplyState(JsonSerializer.SerializeToElement(Snapshot(amount: 222)));
                Check(skin + " next accepted fresh reply recovers in the same panel",
                    !window.Status.Text.Contains("数据已过期") && panel.Rows.Items.Count == 1 &&
                    ((RowItem)panel.Rows.Items[0]).Entry.Number("value") == 222 && ReferenceEquals(panel, window.Panels["injected-refresh-panel"]));

                unavailable.Invoke(window, new object[] { "injected broken stdio", "自动重连次数已用完" });
                Check(skin + " reported transport loss enters a distinct unavailable state",
                    (bool)workerUnavailable.GetValue(window)! && window.Status.Text.Contains("自动重连次数已用完") &&
                    ((RowItem)panel.Rows.Items[0]).Entry.Number("value") == 222);
                Check(skin + " connection recovery is visible without hovering, with raw errors only in diagnostics",
                    window.SideAction.Visibility == Visibility.Visible && window.SideAction.Text.Contains("重新连接") &&
                    window.SideAction.Text == window.ConnectionObserverStatus.Text &&
                    !window.SideAction.Text.Contains("injected broken stdio") &&
                    window.ConnectionDiagnostics.Text.Contains("injected broken stdio"));
            }
            workerUnavailable.SetValue(window, false);
            var rejected = Snapshot("sampling_rejected");
            rejected["sampling_rejection"] = new JsonObject { ["code"] = "mapping_unavailable", ["reason"] = "injected scope detail" };
            rejected["status_text"] = "当前样本未通过归属校验";
            window.ApplyState(JsonSerializer.SerializeToElement(rejected));
            Check("an unverified sample keeps its diagnostic evidence behind a plain-language explanation",
                window.ConnectionStatusSummary.Text == "还不能确定是谁的数据" &&
                window.ConnectionObserverStatus.Text.Contains("未计入排行") &&
                window.ConnectionDiagnostics.Text.Contains("injected scope detail"));
            var partial = Snapshot();
            partial["enemy"] = new JsonObject
            {
                ["status"] = "ready", ["scope"] = "native_pc_enemy_events", ["ready"] = true,
                ["observed_subset_only"] = true, ["enemy_state_complete"] = false,
                ["rows"] = new JsonArray(), ["series"] = new JsonArray(),
                ["totals"] = new JsonObject { ["entered_total_hp"] = 100, ["total_hp_complete"] = false },
                ["last_point"] = new JsonObject { ["our_damage_known"] = false, ["our_damage_complete"] = false },
            };
            window.ApplyState(JsonSerializer.SerializeToElement(partial));
            Check("partial committed enemy facts are identified without assigning missing damage a zero",
                window.EnemyStatusText.Text == "部分敌情 · 已观测" && window.EnemyTotalHp.Text == "≥ 100" &&
                window.EnemyOurDamage.Text == "—");
            partial["enemy"] = new JsonObject
            {
                ["status"] = "ready", ["hp_scope"] = "local_account_unverified", ["rows_scope"] = "battlefield",
                ["damage_scope"] = "local_account", ["enemy_state_complete"] = true,
                ["rows"] = new JsonArray(), ["series"] = new JsonArray(), ["totals"] = new JsonObject(),
                ["last_point"] = new JsonObject { ["our_effective_damage"] = 20,
                    ["our_damage_known"] = true, ["our_damage_complete"] = true },
            };
            window.ApplyState(JsonSerializer.SerializeToElement(partial));
            Check("defense shows local damage and leaves unverified enemy HP scope blank",
                window.EnemyTotalHp.Text == "—" && window.EnemyOurDamage.Text == "20" &&
                window.EnemyOurDamageLabel.Text == "本家对敌扣血" && window.EnemyStatusHint.Text.Contains("敌人列表为全场"));
            Check("refresh checks create no HWND, worker or tray",
                new WindowInteropHelper(window).Handle == IntPtr.Zero && type.GetField("bridge", Private)!.GetValue(window) is null &&
                type.GetField("tray", Private)!.GetValue(window) is null);
        }
        finally
        {
            type.GetField("quitting", Private)!.SetValue(window, true);
            window.Close();
        }
        Console.WriteLine($"PASS_REFRESH_BUDGET {passed} assertions (injected controls; no Show/input/target access)");
    }
}
