using System.Text.Json;
using static ArkDPS.Desktop.ConnectionTone;

namespace ArkDPS.Desktop;

internal enum ConnectionTone { Ready, Waiting, Error, Neutral }

// Keep raw reasons in the diagnostics. Titles are also read in the narrow sidebar and HUD.
internal readonly record struct ConnectionGuidance(string Title, string Action, ConnectionTone Tone)
{
    private const string PcChoice = "PC 用户请在「连接设置」选择「明日方舟 PC 版」。";
    private const string Reconnect = "打开「设置」，点「重新连接」。";
    private const string EnableDetails = "在「连接设置」勾选「记录每次伤害和治疗」，再点「应用设置并重连」。";

    internal static ConnectionGuidance Describe(JsonElement state, string status, bool retained = false,
        bool workerUnavailable = false, string? recoveryLabel = null, bool responseStale = false)
    {
        var guidance = Resolve(state, status, workerUnavailable, recoveryLabel, responseStale);
        return retained ? guidance with { Title = "上次数据 · " + guidance.Title } : guidance;
    }

    private static ConnectionGuidance Resolve(JsonElement state, string status, bool unavailable,
        string? recoveryLabel, bool responseStale)
    {
        // Local transport failures take priority over the last successful worker snapshot.
        if (status == "reconnecting")
            return new("正在重新连接", "请稍等。原有数字暂时不会更新。", Waiting);
        if (unavailable)
            return new(recoveryLabel is "自动重连次数已用完" or "自动重连失败" ? recoveryLabel : "重连失败", Reconnect, Error);
        // The worker may have reported an old capture before it stopped responding.
        if (status == "stale" && (responseStale || state.Text("status") != "stale"))
            return new(recoveryLabel?.StartsWith("统计", System.StringComparison.Ordinal) == true
                ? "统计更新失败" : "统计响应慢 · 数据未更新", "请稍等。若数字一直不变，" + Reconnect, Error);

        var config = state.Get("effective_connection_config");
        if (config.ValueKind != JsonValueKind.Object) config = state.Get("connection_config");
        bool pc = config.Text("platform") == "native_pc";
        var diagnostic = state.Get("diagnostic");
        var bootstrap = state.Get("native_pc_bootstrap");
        if (status == "disconnected" || state.Text("error").Length > 0)
            return pc ? PcProblem(diagnostic, bootstrap) : EmulatorProblem(diagnostic);

        string observer = state.Text("observer_status");
        if (!pc && observer == "waiting_observer")
        {
            string hint = state.Text("observer_wait_hint");
            if (hint.Length == 0) hint = "请稍等，ArkDPS 会自动重试。";
            if (status == "stale") return new("数据已过期", "现在看到的是上次数据。" + hint, Error);
            if (status == "sampling_rejected") return new("还不能确定是谁的数据", "本次数据未计入排行。" + hint, Waiting);
            return new("等待恢复详细统计", hint, Waiting);
        }
        // During preparation the retained battle's coverage describes the previous
        // round. Only the current observer can establish readiness or failure here.
        string coverage = status == "preparing" && state.Text("battle_id").Length > 0
            ? "" : state.Text("event_status");
        var rejection = state.Get("sampling_rejection");
        if (status == "sampling_rejected" || status == "stale" && rejection.Text("code") == "mapping_unavailable")
        {
            bool defense = rejection.Text("scope_code") == "native_pc_autochess_scope_unverified";
            string title = defense ? "卫戍 · 暂时无法区分玩家" : "还不能确定是谁的数据";
            string action = !defense ? "本次数据未计入排行。若一直没有更新，" + Reconnect : observer switch
            {
                "snapshot_only" or "disabled" => "只看总量时无法区分队友。" + EnableDetails,
                "failed" or "stopped" => "详细统计中断。战斗结束后，保持 ArkDPS 开启，重启游戏再试。",
                "incompatible" => "当前游戏版本无法记录每次伤害。请检查 ArkDPS 更新。",
                _ => "请等小局开始。确认玩家前，无法分开统计队友伤害。",
            };
            return new(status == "stale" ? "数据已过期 · " + title : title, action,
                status == "stale" || observer is "failed" or "stopped" or "incompatible" ? Error : Waiting);
        }
        if (status == "stale")
            return new("数据已过期", "现在看到的是上次数据。若战斗仍在继续，" + Reconnect, Error);
        if (status == "locating")
            return pc ? new("正在连接 PC 版", "请稍等，留意下一条启动提示。", Waiting)
                      : new("正在查找 MuMu", "请打开 MuMu 和游戏。" + PcChoice, Waiting);

        bool disabled = observer == "disabled" || ((pc || observer.Length == 0) &&
            state.Get("layout").Get("event_observation").ValueKind == JsonValueKind.False);
        var readiness = pc ? NativePcReadiness.From(state) : default;
        if (readiness.IsError) return PcProblem(diagnostic, bootstrap);
        // A verified restart instruction survives a failed attempt to attach.
        // A generic reconnect would simply try the same running game again.
        if (!disabled && observer != "snapshot_only")
        {
            if (readiness.Phase == "restart_required")
                return new("请重启游戏，保持 ArkDPS 开启", "退出《明日方舟》，再用启动器重新打开游戏。", Waiting);
            if (readiness.Phase == "armed")
                return new("监听已就绪，请启动游戏", "保持 ArkDPS 开启，从启动器打开游戏，进入大厅。", Waiting);
        }
        if (!disabled && (observer is "failed" or "stopped" or "incompatible" || coverage is "failed" or "incompatible"))
        {
            if (observer == "incompatible" || coverage == "incompatible")
                return new("当前版本无法记录每次伤害", "可先看伤害和治疗总量。请在设置中检查 ArkDPS 更新。", Error);
            return new("无法记录每次伤害", pc && config.Text("native_pc_event_backend") == "native" && config.Text("native_pc_event_feed").Length == 0
                ? "可先看总量。战斗结束后，保持 ArkDPS 开启，重启游戏再试。"
                : "可先看总量。要恢复详细统计，" + Reconnect, Error);
        }

        var control = state.Get("event_capture_control");
        if (!disabled && control.Bool("supported") && control.Text("state") is "pausing" or "resuming")
            return new(control.Text("state") == "pausing" ? "正在暂停详细统计" : "正在恢复详细统计", "请稍等，暂时不用再点。", Waiting);
        if (!disabled && control.Bool("supported") && control.Text("state") == "error" &&
            control.Get("paused").ValueKind is JsonValueKind.True or JsonValueKind.False)
            return control.Bool("paused")
                ? new("详细统计仍在暂停", "恢复失败。请在侧边栏点「重试继续」。", Error)
                : new("详细统计仍在进行", "暂停失败。请在侧边栏点「重试暂停」。", Error);
        if (!disabled && (control.Bool("supported") ? control.Bool("paused") : observer == "paused" || coverage == "paused"))
            return new("详细统计已暂停", "仍统计伤害和治疗总量。要恢复每次记录，在侧边栏点「继续采集」。", Waiting);

        // The runtime alone can establish a new-process watch. A PC selection, elapsed
        // time, or successful connection to the game cannot substitute for that proof.
        if (readiness.Active && !disabled && observer != "snapshot_only")
        {
            switch (readiness.Phase)
            {
                case "loading":
                case "authenticating":
                    return new("正在连接游戏", "保持游戏和 ArkDPS 开启，请稍等。", Waiting);
                case "preparing":
                    return new("正在准备，请先别启动游戏", "等这里提示可以启动游戏，再用启动器打开游戏。", Waiting);
            }
        }
        if (observer == "waiting_game_init")
            return new("等待游戏加载", "请登录游戏，进入大厅后稍等。", Waiting);
        if (!disabled && observer != "snapshot_only" && (readiness.Phase == "connected" || observer == "attaching"))
            return new("正在准备详细统计", "请在游戏大厅稍等，显示「已连接」后再进入战斗。", Waiting);

        bool ready = observer is "ready" or "recording" || observer.Length == 0 && coverage == "recording";
        switch (status)
        {
            case "frozen":
                return new("数据已停止更新", "保留上次数据。若战斗仍在继续，" + Reconnect, Waiting);
            case "finalizing":
                return new("正在确认战斗结果", "请稍等，结算后可在「历史战绩」查看。", Waiting);
            case "ended":
                return new("战斗结束 · 等待下一局", "现在显示上一局的数据，下一局开始后会自动切换。", ready ? Ready : Neutral);
            case "preparing":
                return new(state.Text("battle_id").Length > 0 ? "战斗准备中 · 上一局数据" : "战斗准备中",
                    "请稍等，新一局的数据会自动显示。", ready ? Ready : Waiting);
            case "paused":
                return new("战斗进度暂未变化", "如果暂停了游戏，继续战斗后再看统计。", Waiting);
        }
        if (state.Text("native_counter_scope") == "autochess_character_counters")
            return new("卫戍 · 只能按角色统计", "暂时无法区分玩家。同一角色的数字可能来自多名玩家。", Waiting);
        if (disabled)
            return new(status == "waiting" ? "只看总量 · 等待进入战斗" : "只统计伤害和治疗总量",
                "如需详细统计，请" + EnableDetails, Neutral);
        if (observer == "snapshot_only")
            return new("暂时只能看总量", "无法记录每次伤害和治疗。要恢复详细统计，" + Reconnect, Waiting);
        if (coverage == "gap" || observer == "gap")
            return new("部分战斗记录缺失", "本局明细可能不全。若数字一直不变，" + Reconnect, Waiting);
        if (status == "waiting")
        {
            if (ready) return new("已连接 · 等待进入战斗", "请在游戏里进入战斗，开始后会自动统计。", Ready);
            if (state.Text("connection_text").StartsWith("离线模式", System.StringComparison.Ordinal))
                return new("离线模式", "当前无法获取游戏数据。请正常启动 ArkDPS。", Neutral);
            return pc ? new("等待连接 PC 版", "请留意启动提示。若一直没有变化，请检查「连接设置」里的游戏目录。", Waiting)
                      : new("等待连接 MuMu", "请打开 MuMu 和游戏。" + PcChoice, Waiting);
        }
        if (status == "live" && coverage == "recording")
            return new("正在统计每次伤害", "战斗中会自动更新。点干员查看详情。", Ready);
        if (status is "live" or "degraded")
            return new("正在统计总量", "部分明细暂不可用。若一直看不到每次伤害，" + Reconnect, Waiting);
        return new("等待统计数据", "若战斗已经开始，" + Reconnect, Waiting);
    }

    private static ConnectionGuidance PcProblem(JsonElement diagnostic, JsonElement bootstrap)
    {
        string code = diagnostic.Text("code");
        if (code.Length == 0 || code == "native_unavailable" || diagnostic.Get("details").Text("reason") == "process_not_unique")
            code = bootstrap.Text("code");
        if (bootstrap.Text("status") == "cleanup_pending" || code is "cleanup_pending" or "observer_cleanup_pending")
            return new("正在断开旧连接", "请稍等。若一直没有变化，退出旧版 ArkDPS 并重启游戏。", Waiting);
        return code switch
        {
            "native_root_required" => new("还没选择游戏目录", "在「连接设置」选择启动器或游戏文件夹，再点「应用设置并重连」。", Error),
            "native_permission_denied" => new("没有读取游戏的权限", "先退出 ArkDPS，再右键点 ArkDPS，选「以管理员身份运行」。", Error),
            "native_unsupported_build" => new("游戏版本未通过检查", "先确认游戏目录选对了，再检查 ArkDPS 更新。若已是最新版，请等待适配。", Error),
            "native_build_changed" => new("游戏文件有变化", "请等游戏更新完成，再点「重新连接」。", Waiting),
            "loader_failed" when bootstrap.Text("status") is "failed" or "process_failed" =>
                new(NativePcReadiness.NativeLoaderFailed, "请查看「详细诊断」。游戏结束后，保持 ArkDPS 开启并重启游戏。", Error),
            "endpoint_in_use" => new("连接被其他程序占用", "请从任务栏右下角退出多开的 ArkDPS，等这里提示可以启动游戏。", Error),
            "ambiguous_process" => new("同时开了多个游戏", "只保留一个要统计的《明日方舟》窗口，再点「重新连接」。", Error),
            _ when diagnostic.Get("details").Text("reason") == "process_not_unique" && bootstrap.ValueKind != JsonValueKind.Object =>
                new("等待 PC 版游戏", "请打开所选目录里的游戏。如果已打开多个，只保留一个。ArkDPS 会自动重试。", Waiting),
            _ when diagnostic.Get("details").Text("reason") == "process_not_unique" =>
                new("无法确定要连接的游戏", "请确认游戏目录选对了，只运行一份对应的 PC 游戏，再点「重新连接」。", Error),
            _ => new("PC 版连接失败", "请检查「连接设置」里的游戏目录，再点「重新连接」。仍失败可展开「详细诊断」。", Error),
        };
    }

    private static ConnectionGuidance EmulatorProblem(JsonElement diagnostic)
    {
        if (diagnostic.Text("code") == "android_observer_startup_terminated")
            return new("逐击启动时游戏已退出", "已停止自动重试。重启游戏后，可取消勾选「记录每次伤害和治疗」并应用设置，使用累计快照，或点「重新连接」手动重试。", Error);
        if (diagnostic.Text("code") == "android_loaded_build_mismatch")
            return new("游戏版本有变化", "请在 MuMu 中重启游戏，再点「重新连接」。", Error);
        if (diagnostic.Text("version_status") == "incompatible" || diagnostic.Text("code") == "android_build_unsupported")
            return new("暂不支持这个游戏版本", "请检查 ArkDPS 更新。若已是最新版，请等待适配。", Error);
        if (diagnostic.Text("version_status") == "not_installed")
            return new("没有找到已安装的游戏", "请在 MuMu 里打开《明日方舟》，确认选对了模拟器。", Error);
        if (diagnostic.Text("code") == "android_build_unreadable")
            return new("暂时无法检查游戏版本", "请进入游戏大厅，确认 MuMu 已开启 Root，再点「重新连接」。", Error);
        return diagnostic.Text("status") switch
        {
            "needs_selection" => new("找到多个模拟器", "点「检测模拟器」，选正在玩游戏的那一个，再点「应用设置并重连」。", Waiting),
            "adb_missing" => new("找不到 MuMu 的连接工具", "请先安装或打开 MuMu 12，再点「检测模拟器」。" + PcChoice, Error),
            "adb_inaccessible" or "no_certified_instance" =>
                new("无法连接 MuMu", "请确认 MuMu 12 已启动并开启 ADB，再点「检测模拟器」。" + PcChoice, Error),
            "no_instance" => new("还没找到 MuMu", "请打开 MuMu 和游戏，确认模拟器已开启 ADB 和 Root。" + PcChoice, Waiting),
            _ => new("模拟器连接失败", "请确认 MuMu 已开启 ADB 和 Root，进入游戏大厅后点「重新连接」。", Error),
        };
    }
}
