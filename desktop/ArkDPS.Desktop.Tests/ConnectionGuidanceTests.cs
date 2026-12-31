using System;
using System.Text.Json;
using ArkDPS.Desktop;
using static ArkDPS.Desktop.ConnectionTone;

internal static class ConnectionGuidanceTests
{
    internal static void Run()
    {
        int passed = 0;
        void Check(string name, ConnectionGuidance result, ConnectionTone tone, string title, string action)
        {
            if (result.Tone != tone || !result.Title.Contains(title) || !result.Action.Contains(action) ||
                (result.Title + result.Action).Contains("internal_detail"))
                throw new InvalidOperationException(name + ": " + result);
            passed++;
        }

        static ConnectionGuidance Show(string status, string observer = "", string coverage = "",
            bool pc = false, object? diagnostic = null, object? bootstrap = null, object? control = null,
            bool enabled = true, bool retained = false, bool unavailable = false, string? local = null,
            string? scope = null, object? rejection = null, string? battleId = null, string? waitHint = null)
        {
            var state = JsonSerializer.SerializeToElement(new
            {
                status, observer_status = observer, observer_wait_hint = waitHint, event_status = coverage, diagnostic, battle_id = battleId,
                error = status == "disconnected" ? "internal_detail" : "",
                status_text = "internal_detail", event_text = "internal_detail",
                effective_connection_config = new { platform = pc ? "native_pc" : "mumu", native_pc_event_backend = "native" },
                connection_config = new { platform = pc ? "mumu" : "native_pc" },
                layout = new { event_observation = enabled }, native_pc_bootstrap = bootstrap,
                event_capture_control = control, native_counter_scope = scope, sampling_rejection = rejection
            });
            return ConnectionGuidance.Describe(state, local ?? status, retained, unavailable);
        }

        Check("first launch offers a PC path", Show("waiting"), Waiting, "MuMu", "明日方舟 PC 版");
        Check("emulator not running offers a PC path", Show("disconnected", diagnostic: new { status = "no_instance" }),
            Waiting, "MuMu", "明日方舟 PC 版");
        Check("missing ADB still offers the other platform", Show("disconnected", diagnostic: new { status = "adb_missing" }),
            Error, "连接工具", "明日方舟 PC 版");
        Check("multiple instances", Show("disconnected", diagnostic: new { status = "needs_selection" }),
            Waiting, "多个模拟器", "应用设置并重连");
        var startupExit = Show("disconnected", diagnostic: new { code = "android_observer_startup_terminated" });
        Check("only manual retry after startup exit", startupExit, Error, "游戏已退出", "停止自动重试");
        Check("offer counters after startup exit", startupExit, Error, "逐击", "累计快照");
        Check("manual reconnection remains available", startupExit, Error, "逐击", "重新连接");
        Check("unsupported build", Show("disconnected", diagnostic: new { code = "android_build_unsupported" }),
            Error, "暂不支持", "更新");
        Check("stale loaded game takes precedence over incompatibility", Show("disconnected",
            diagnostic: new { code = "android_loaded_build_mismatch", version_status = "incompatible" }),
            Error, "版本有变化", "重启游戏");
        Check("PC root expected", Show("disconnected", pc: true, diagnostic: new { code = "native_root_required" }),
            Error, "游戏目录", "选择启动器或游戏文件夹");
        Check("PC access denied", Show("disconnected", pc: true, diagnostic: new { code = "native_permission_denied" }),
            Error, "权限", "以管理员身份运行");
        Check("unknown error never exposes raw text", Show("disconnected", pc: true), Error, "连接失败", "详细诊断");

        static object Watch(long? armed, string? code = null) => new
        {
            provider = "arkdps-native-hooks", frida_required = false, thread_alive = true, cancelled = false,
            status = "waiting_for_process", armed_filetime = armed, code, error = "internal_detail"
        };
        Check("unproven watch never invites launch", Show("waiting", "attaching", pc: true, bootstrap: Watch(null)),
            Waiting, "请先别启动游戏", "等这里提示");
        Check("armed ArkPie watch gives next step", Show("waiting", "attaching", pc: true, bootstrap: Watch(123)),
            Waiting, "请启动游戏", "启动器");
        Check("existing process requires restart", Show("waiting", "attaching", pc: true, bootstrap: Watch(123, "restart_required")),
            Waiting, "请重启游戏", "重新打开");
        Check("verified restart remains actionable after attach fails", Show("waiting", "failed", pc: true,
            bootstrap: Watch(123, "restart_required")), Waiting, "请重启游戏", "重新打开");
        Check("multiple clients", Show("waiting", "failed", pc: true, bootstrap: Watch(123, "ambiguous_process")),
            Error, "多个游戏", "只保留一个");
        Check("no matching game without a listener", Show("disconnected", "snapshot_only", pc: true, enabled: false,
            diagnostic: new { details=new {reason="process_not_unique"} }), Waiting, "等待 PC 版游戏", "自动重试");
        Check("watch error is actionable", Show("waiting", "attaching", pc: true, bootstrap: Watch(123, "endpoint_in_use")),
            Error, "占用", "退出");
        Check("cleanup still owns the previous connection", Show("waiting", "attaching", pc: true,
            bootstrap: Watch(123, "observer_cleanup_pending")), Waiting, "断开旧连接", "稍等");
        Check("loading is distinct from ready", Show("waiting", "waiting_game_init"), Waiting, "等待游戏加载", "登录");
        Check("ready lobby", Show("waiting", "ready", pc: true), Ready, "已连接", "进入战斗");
        foreach (string phase in new[] { "waiting", "preparing", "degraded", "paused", "live", "frozen" })
        {
            var result = Show(phase, "waiting_observer", phase == "waiting" ? "" : "failed");
            Check("MuMu reconnect during " + phase, result, Waiting, "等待恢复详细统计", "自动重试");
            string message = result.Title + result.Action;
            if (message.Contains("总量") || message.Contains("重启") || message.Contains("重新连接"))
                throw new InvalidOperationException("MuMu wait should not claim continued totals or request manual recovery");
        }
        Check("MuMu wait explains the conflict", Show("waiting", "waiting_observer",
            waitHint: "另一个 ArkDPS 正在采集。ArkDPS 会自动重试。"), Waiting, "等待恢复", "另一个 ArkDPS");
        Check("MuMu wait preserves stale warning", Show("stale", "waiting_observer"), Error, "已过期", "上次数据");
        Check("MuMu wait preserves sampling warning", Show("sampling_rejected", "waiting_observer"),
            Waiting, "还不能确定", "未计入排行");
        Check("MuMu wait preserves local transport errors", Show("waiting", "waiting_observer", local: "stale"),
            Error, "响应慢", "稍等");
        Check("MuMu observer recovers", Show("waiting", "ready"), Ready, "已连接", "进入战斗");
        Check("ordinary MuMu failure can still reconnect", Show("waiting", "failed"), Error, "无法记录", "重新连接");
        Check("disabled details", Show("waiting", "snapshot_only", pc: true, enabled: false),
            Neutral, "只看总量", "记录每次伤害和治疗");
        Check("no false success for unavailable PC details", Show("live", "snapshot_only", pc: true),
            Waiting, "暂时只能看总量", "重新连接");
        Check("live data", Show("live", "ready", "recording"), Ready, "每次伤害", "干员");
        Check("a failed last battle does not override the ready observer during preparation",
            Show("preparing", "ready", "failed", battleId: "previous"), Ready, "战斗准备中 · 上一局数据", "新一局");
        Check("a previous recording is not proof that the observer is currently ready",
            Show("preparing", coverage: "recording", battleId: "previous"), Waiting, "战斗准备中", "新一局");
        Check("an actual observer failure during preparation is actionable",
            Show("preparing", "failed", "recording", pc: true, battleId: "previous"), Error, "无法记录", "重启游戏");
        Check("a current battle failure still outranks the ready observer",
            Show("live", "ready", "failed", battleId: "current"), Error, "无法记录", "重新连接");
        Check("PC coverage gap", Show("live", "ready", "gap", pc: true), Waiting, "记录缺失", "重新连接");
        Check("observer failure wins over earlier recording", Show("live", "failed", "recording", pc: true),
            Error, "无法记录", "重启游戏");
        Check("incomplete emulator events", Show("degraded", "ready", "unavailable"), Waiting, "总量", "明细");
        Check("request is not yet effective", Show("live", "ready", "recording",
            control: new { supported = true, state = "pausing", paused = false }), Waiting, "正在暂停", "请稍等");
        Check("manual pause is distinct from a failure", Show("live", "paused", "paused", pc: true,
            control: new { supported = true, state = "paused", paused = true }), Waiting, "已暂停", "继续采集");
        Check("resume failure retains the previous pause", Show("live", "paused", "paused", pc: true,
            control: new { supported = true, state = "error", paused = true }), Error, "暂停", "重试继续");
        Check("pause failure never claims recording stopped", Show("live", "ready", "recording",
            control: new { supported = true, state = "error", paused = false }), Error, "仍在进行", "重试暂停");
        Check("game pause is distinct from manual pause", Show("paused", "ready"), Waiting, "战斗进度", "继续战斗");
        Check("unknown player", Show("live", "ready", pc: true, scope: "autochess_character_counters"),
            Waiting, "只能按角色统计", "无法区分玩家");
        Check("scope rejection", Show("sampling_rejected", pc: true,
            rejection: new { scope_code = "native_pc_autochess_scope_unverified" }), Waiting, "卫戍", "小局");
        Check("waiting cannot restore disabled player details", Show("sampling_rejected", "snapshot_only", pc: true,
            rejection: new { scope_code = "native_pc_autochess_scope_unverified" }), Waiting, "无法区分玩家", "记录每次伤害和治疗");
        Check("waiting cannot repair a failed player source", Show("sampling_rejected", "failed", pc: true,
            rejection: new { scope_code = "native_pc_autochess_scope_unverified" }), Error, "无法区分玩家", "重启游戏");
        Check("cached data identified", Show("waiting", "ready", retained: true), Ready, "上次数据", "进入战斗");
        Check("transport delay takes priority", Show("live", "ready", "recording", local: "stale"),
            Error, "响应慢", "稍等");
        Check("old sample", Show("stale", "ready"), Error, "数据已过期", "上次数据");
        Check("recovery in progress wins over unavailable flag", Show("live", unavailable: true, local: "reconnecting"),
            Waiting, "正在重新连接", "请稍等");
        Check("manual reconnect", Show("live", unavailable: true, local: "disconnected"), Error, "重连失败", "重新连接");
        Check("unknown state does not imply success", Show("internal_detail"), Waiting, "等待统计数据", "重新连接");

        Console.WriteLine($"PASS_CONNECTION_GUIDANCE {passed} assertions (injected worker states only)");
    }
}
