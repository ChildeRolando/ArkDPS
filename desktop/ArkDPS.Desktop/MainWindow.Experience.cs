using System;
using System.IO;
using System.Linq;
using System.Windows;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    private ExperienceStore? experienceStore;
    private ExperienceDeployment? experienceDeployment;
    private ExperienceSession? experience;

    internal static bool ExperienceEligible(string[] arguments, PortableLaunchKind? launch) =>
        launch != PortableLaunchKind.Probe &&
        !arguments.Any(s => s is "--verify" or "--offline" or "--verify-update" or "--verify-internal" or
            "--internal-capture" or "--fixture" or "--state-dir" or "--debug-mode");

    private void StartExperience()
    {
        if (!ExperienceEligible(App.LaunchArguments, App.UpdateLaunch?.Kind) ||
            App.CooperativeEventPackage || App.NativeHookCandidate || App.VerifyInternalCapture ||
            App.Verification != null || App.UpdateVerification != null) return;
        try
        {
            // Source and dev packages can exercise local preview only. The first-run
            // prompt must never block the update host's readiness handshake.
            var deployment = App.UpdateHost != null && App.InstalledVersion != null && App.DevelopmentLabel == null
                ? ExperienceDeployment.FromBuild() : new ExperienceDeployment(null, "");
            var store = new ExperienceStore(deployment.ProfileFolder(), deployment.Origin == null, TimeProvider.System);
            experienceDeployment = deployment;
            experienceStore = store;
            ExperienceCard.Visibility = Visibility.Visible;
            var state = store.LoadForStartup();
            if (!state.Decided && !store.LocalOnly && App.UpdateLaunch?.ReadyPipe == null)
            {
                var invitation = new ExperienceWindow(store, state, deployment) { Owner = this };
                invitation.ShowDialog();
                state = invitation.FinishInvitation();
            }
            ShowExperienceStatus(state);
            if (!state.Enabled && state.Erasures.Count == 0) return;
            experience = new(store, new ExperienceDelivery(store, deployment.Origin));
            if (state.Enabled)
            {
                bool prior = File.Exists(Path.Combine(App.StateDirectory, UpgradeHistory.FileName)) ||
                    File.Exists(Path.Combine(App.StateDirectory, "connection.json")) ||
                    File.Exists(Path.Combine(App.StateDirectory, "layout.json")) ||
                    Directory.Exists(Path.Combine(App.StateDirectory, "history"));
                string launch = App.UpdateHost?.RecoveringSelection == true ? "recovered" :
                    App.UpdateLaunch?.Kind switch
                    {
                        PortableLaunchKind.Activate => "activated",
                        PortableLaunchKind.Recover => "recovered",
                        _ => "selected"
                    };
                experience.Begin(state, App.InstalledVersion ?? default,
                    prior || launch != "selected" ? "existing" : "new", launch);
            }
        }
        catch (Exception)
        {
            ExperienceStatus.Text = "本次未启用体验计划。请检查本机设置。";
        }
    }

    private void ShowExperienceStatus(ExperienceProfile state)
    {
        string status = experienceStore!.LocalOnly
            ? (state.Enabled ? "本机预览已开启，不会上传。" : "本机预览已关闭。此版本不发送数据。")
            : (state.Enabled ? $"已加入 · {state.Pending.Count} 份待发送" : "未加入，不发送体验报告。");
        if (state.Erasures.Count != 0) status += " 旧数据删除请求将在退出时重试。";
        ExperienceStatus.Text = status;
    }

    private void ExperienceClick(object sender, RoutedEventArgs e)
    {
        if (experienceStore is not { } store || experienceDeployment is not { } deployment) return;
        try
        {
            var settings = new ExperienceWindow(store, store.Read(), deployment) { Owner = this };
            settings.ShowDialog();
            if (settings.Decision is { } next)
            {
                experience?.Discard();
                experience = next.Erasures.Count == 0 ? null : new(store, new ExperienceDelivery(store, deployment.Origin));
                ShowExperienceStatus(next);
                if (next.Enabled) ExperienceStatus.Text += " 将从下次启动开始汇总。";
            }
            else ShowExperienceStatus(store.Read());
        }
        catch (Exception) { ExperienceStatus.Text = "无法读取体验计划设置，本次不发送报告。"; experience?.Discard(); experience = null; }
    }
}
