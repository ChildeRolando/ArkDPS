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
            FeedbackButton.Visibility = SideFeedbackButton.Visibility = Visibility.Visible;
            var state = store.LoadForStartup();
            if (!state.Decided && !store.LocalOnly && App.UpdateLaunch?.ReadyPipe == null)
            {
                var invitation = new ExperienceWindow(store, state, deployment) { Owner = this };
                invitation.ShowDialog();
                state = invitation.FinishInvitation();
            }
            if (!state.Enabled && !state.NeedsDelivery(store.Today))
            {
                ShowExperienceStatus(state);
                return;
            }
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
                // Begin can move interrupted sessions into the queue.
                if (state.Running.Count != 0) state = store.Read();
            }
            ShowExperienceStatus(state);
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
            : (state.Enabled ? "已加入 · " + ExperienceWindow.ReportStatus(state, experienceStore.Today) : "未加入，不发送体验报告。");
        if (state.Erasures.Count != 0) status += " 旧数据删除请求将在退出时重试。";
        if (state.Feedback.Count > 0)
            status += experienceStore.LocalOnly ? $" 本机模拟反馈 {state.Feedback.Count} 份。" :
                $" 独立反馈 {state.Feedback.Count} 份，{state.Feedback.Count(x => x.Due(experienceStore.Today))} 份待发送。";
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
                experience = !next.NeedsDelivery(store.Today) ? null : new(store, new ExperienceDelivery(store, deployment.Origin));
                ShowExperienceStatus(next);
                if (next.Enabled) ExperienceStatus.Text += " 将从下次启动开始汇总。";
            }
            else ShowExperienceStatus(store.Read());
        }
        catch (Exception) { ExperienceStatus.Text = "无法读取体验计划设置，本次不发送报告。"; experience?.Discard(); experience = null; }
    }

    private void FeedbackClick(object sender, RoutedEventArgs e)
    {
        if (closingRequested || quitting || experienceStore is not { } store ||
            experienceDeployment is not { } deployment) return;
        try
        {
            // Snapshot only the already presented buckets at the user's click.
            var observation = FeedbackObservation.Freeze(State, workerUnavailable, responseStale,
                MainGameFpsStatus.Text, store.Today, App.InstalledVersion ?? default);
            var click = DateTimeOffset.UtcNow;
            string root = App.StateDirectory, run = DesktopLog.RunId;
            bool debug = DebugModeSetting.IsChecked == true;
            var dialog = new FeedbackWindow(store, deployment, observation,
                stop => FeedbackDiagnostics.ReadPreview(root, run, click, stop, observation.Platform, debug))
                { Owner = this };
            dialog.ShowDialog();
            var next = store.Read();
            if (next.NeedsDelivery(store.Today) && !store.LocalOnly)
                experience ??= new(store, new ExperienceDelivery(store, deployment.Origin));
            ShowExperienceStatus(next);
        }
        catch (Exception) { ExperienceStatus.Text = "反馈记录暂时不可用，请检查本机存储。"; }
    }
}
