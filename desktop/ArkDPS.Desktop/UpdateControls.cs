using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    private ReleaseUpdate? availableUpdate;
    private StagedUpdate? stagedUpdate;
    private ReleaseUpdate? offeredUpdate;
    private readonly List<ReleaseUpdate> retiredUpdates = [];
    private IReadOnlyList<PublicRelease> publicUpdateReleases = [];
    private bool chooseReplacement;
    private ReleaseUpdates? activeUpdateService;
    private ReleaseVersion installedUpdateVersion;
    private CancellationTokenSource? updateDownloadCancellation;
    private bool manualUpdateCheck;
    private Task? loggedFailedCheck;
    private bool startingUpdate;

    internal void InitializeReleaseUpdates(ReleaseVersion version, bool offline)
    {
        ReleaseSettings.Visibility = Visibility.Visible;
        InstalledVersion.Text = App.DevelopmentLabel is { Length: > 0 } label
            ? $"当前版本 v{version} · 内测包 dev.{label}"
            : $"当前版本 v{version}";
        // A development build never updates from the public release feed.
        CheckUpdateButton.IsEnabled = !offline && App.DevelopmentLabel is null;
        if (App.UpdateLaunch?.Message is { } message) UpdateStatus.Text = message;
    }

    private async void CheckUpdateClick(object sender, RoutedEventArgs e)
    {
        if (App.InstalledVersion is ReleaseVersion version)
            await CheckForUpdates(ReleaseUpdates.Public, version, manual: true);
    }

    private async Task CheckForUpdates(ReleaseUpdates updates, ReleaseVersion version, bool manual, bool revalidate = false)
    {
        if (startingUpdate || manualUpdateCheck) return;
        if (updates.CurrentLimit is { } limited)
        {
            if (manual) UpdateCheckStatus.Text = limited.Hint;
            return;
        }
        long started = Stopwatch.GetTimestamp();
        if (manual)
        {
            manualUpdateCheck = true;
            CheckUpdateButton.IsEnabled = false;
            SwitchUpdateButton.IsEnabled = false;
            UpdateCheckStatus.Text = "正在检查更新…";
        }
        Task<ReleaseDiscovery>? check = null;
        try
        {
            check = revalidate ? updates.Revalidate(version) : updates.Check(version, automatic: !manual);
            var discovery = await check;
            experience?.UpdateCheck(check, true, discovery.Releases.Count != 0);
            if (quitting || closingRequested || startingUpdate) return;
            publicUpdateReleases = discovery.PublicReleases;
            if (availableUpdate is { } current && !discovery.Contains(current))
                RetireUpdate(current, $"v{current.Version} 的发行或资产已变化，原更新已失效。");

            var latest = discovery.Latest(retiredUpdates);
            if (availableUpdate == null && latest != null && !chooseReplacement)
                SelectUpdate(updates, version, latest, manual);
            else
            {
                OfferUpdate(latest);
                RenderUpdateNotes();
            }

            UpdateCheckStatus.Text = manual && latest == null && !chooseReplacement
                ? "已是当前渠道的最新版本" : "";
        }
        catch (Exception error) when (PortableUpdateHost.IsUpdateError(error))
        {
            if (check != null) experience?.UpdateCheck(check, false, false);
            if (check == null || !ReferenceEquals(loggedFailedCheck, check))
            {
                loggedFailedCheck = check;
                App.UpdateHost?.LogFailure("check", version, error, (long)Stopwatch.GetElapsedTime(started).TotalMilliseconds);
            }
            if (manual && !quitting) UpdateCheckStatus.Text = error is UpdateRateLimitException limitedRequest
                ? limitedRequest.Hint : "暂时无法检查更新";
        }
        finally
        {
            if (manual)
            {
                manualUpdateCheck = false;
                if (!quitting && !closingRequested && !startingUpdate)
                {
                    CheckUpdateButton.IsEnabled = true;
                    SwitchUpdateButton.IsEnabled = updateDownloadCancellation == null;
                }
            }
        }
    }

    private void OfferUpdate(ReleaseUpdate? latest)
    {
        offeredUpdate = latest != null && activeUpdateService?.IsWithdrawn(latest.Version) != true &&
            (availableUpdate == null || !latest.SameCandidate(availableUpdate))
            ? latest : null;
        SwitchUpdateButton.Content = offeredUpdate is { } offer ? $"选择 v{offer.Version}" : "";
        SwitchUpdateButton.Visibility = offeredUpdate != null ? Visibility.Visible : Visibility.Collapsed;
        SwitchUpdateButton.IsEnabled = updateDownloadCancellation == null && !startingUpdate && !manualUpdateCheck;
    }

    private void SwitchUpdateClick(object sender, RoutedEventArgs e)
    {
        if (startingUpdate || manualUpdateCheck || updateDownloadCancellation != null || offeredUpdate is not { } offer ||
            App.InstalledVersion is not { } installed) return;
        var updates = activeUpdateService ?? ReleaseUpdates.Public;
        if (updates.IsWithdrawn(offer.Version))
        {
            OfferUpdate(null);
            _ = CheckForUpdates(updates, installed, manual: true);
            return;
        }
        SelectUpdate(updates, installed, offer, manual: true);
    }

    private void SelectUpdate(ReleaseUpdates updates, ReleaseVersion installed, ReleaseUpdate target, bool manual)
    {
        availableUpdate = target;
        activeUpdateService = updates;
        installedUpdateVersion = installed;
        stagedUpdate = null;
        chooseReplacement = false;
        OfferUpdate(null);
        ResetUpdateNotes();
        string label = $"发现 v{target.Version} · 查看更新说明";
        UpdateDownload.Content = label;
        UpdateDownload.ToolTip = label;
        UpdateDownload.Visibility = Visibility.Visible;
        UpdateNotesButton.Visibility = Visibility.Visible;
        UpdateReleasePage.Visibility = Visibility.Visible;
        UpdateAction.Visibility = Visibility.Collapsed;
        UpdateStatus.Text = $"发现新版本 v{target.Version}";
        if (App.Verification == null && App.UpdateHost is { } host && target.CanDownload)
        {
            if (manual || !host.IsSuppressed(target))
                _ = DownloadUpdateAsync(updates, host, target);
            else
                AllowUpdateRetry($"上次更新 v{target.Version} 未完成，当前版本可以继续使用。");
        }
    }

    private void RetireUpdate(ReleaseUpdate target, string reason)
    {
        if (!ReferenceEquals(target, availableUpdate)) return;
        retiredUpdates.Add(target);
        chooseReplacement = true;
        availableUpdate = null;
        stagedUpdate = null;
        updateDownloadCancellation?.Cancel();
        UpdateStatus.Text = reason;
        UpdateAction.Visibility = Visibility.Collapsed;
        UpdateDownload.Visibility = Visibility.Collapsed;
        UpdateNotesButton.Visibility = Visibility.Collapsed;
        UpdateReleasePage.Visibility = Visibility.Collapsed;
        ResetUpdateNotes(reason);
    }

    private async Task DownloadUpdateAsync(ReleaseUpdates updates, PortableUpdateHost host, ReleaseUpdate target)
    {
        if (updateDownloadCancellation != null || stagedUpdate != null || !ReferenceEquals(target, availableUpdate)) return;
        long started = Stopwatch.GetTimestamp();
        void LogPreparation(Exception error) =>
            host.LogFailure("stage", target.Version, error, (long)Stopwatch.GetElapsedTime(started).TotalMilliseconds);
        bool refreshCandidate = false;
        using var cancellation = new CancellationTokenSource();
        updateDownloadCancellation = cancellation;
        SwitchUpdateButton.IsEnabled = false;
        UpdateProgressBar.Visibility = Visibility.Visible;
        UpdateProgressBar.Value = 0;
        UpdateAction.Visibility = Visibility.Visible;
        UpdateAction.Content = "取消下载";
        UpdateAction.IsEnabled = true;
        UpdateStatus.Text = $"正在下载 v{target.Version}…";
        var progress = new Progress<UpdateProgress>(value =>
        {
            if (updateDownloadCancellation != cancellation || closingRequested || !ReferenceEquals(target, availableUpdate)) return;
            UpdateProgressBar.Value = value.Total > 0 ? 100.0 * value.Received / value.Total : 0;
            UpdateStatus.Text = value.Received == value.Total
                ? $"正在校验 v{target.Version}…"
                : string.Format(CultureInfo.CurrentCulture, "正在下载 v{0} · {1:0.0} / {2:0.0} MB",
                    target.Version, value.Received / 1_000_000.0, value.Total / 1_000_000.0);
            UpdateAction.Content = value.Received == value.Total ? "取消准备更新" : "取消下载";
        });
        try
        {
            var staged = await updates.StageAsync(target, host.Root, progress, cancellation.Token);
            cancellation.Token.ThrowIfCancellationRequested();
            if (closingRequested || quitting || !ReferenceEquals(target, availableUpdate)) return;
            stagedUpdate = staged;
            experience?.Stage(staged.Preparation);
            UsePackageNotes(staged.Notes);
            UpdateStatus.Text = $"v{target.Version} 已就绪";
            UpdateAction.Content = "重启并更新";
            UpdateAction.IsEnabled = true;
            UpdateDownload.Content = "更新已就绪 · 查看更新说明";
            UpdateDownload.Visibility = Visibility.Visible;
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested)
        {
            experience?.Stage("stage_cancelled");
            if (ReferenceEquals(target, availableUpdate) && !closingRequested && !quitting)
                AllowUpdateRetry("已取消本次下载");
        }
        catch (UpdateAssetConflictException error)
        {
            experience?.Stage("stage_failed");
            LogPreparation(error);
            if (App.UpdateVerification != null) throw;
            if (ReferenceEquals(target, availableUpdate))
            {
                RetireUpdate(target, $"v{target.Version} 的更新包与发行记录冲突，原更新已失效。");
                refreshCandidate = true;
            }
        }
        catch (UpdateRequiresManualDownloadException error)
        {
            experience?.Stage("stage_manual");
            LogPreparation(error);
            if (!ReferenceEquals(target, availableUpdate)) return;
            UpdateStatus.Text = $"v{target.Version} 需要从发布页手动更新。";
            UpdateAction.Visibility = Visibility.Collapsed;
            if (App.UpdateVerification != null) throw;
        }
        catch (Exception error) when (PortableUpdateHost.IsUpdateError(error))
        {
            experience?.Stage("stage_failed");
            LogPreparation(error);
            if (!ReferenceEquals(target, availableUpdate)) return;
            if (error is UpdateRateLimitException rate)
            {
                AllowUpdateRetry(rate.Hint);
                if (App.UpdateVerification != null) throw;
                return;
            }
            refreshCandidate = error is System.Net.Http.HttpRequestException
                { StatusCode: System.Net.HttpStatusCode.NotFound or System.Net.HttpStatusCode.Gone };
            AllowUpdateRetry(error is System.IO.IOException && (error.HResult & 0xffff) is 39 or 112
                ? "磁盘空间不足。请释放空间后重试。"
                : $"无法准备 v{target.Version}。可以重试或查看发布页。");
            if (App.UpdateVerification != null) throw;
        }
        finally
        {
            updateDownloadCancellation = null;
            UpdateProgressBar.Visibility = Visibility.Collapsed;
            if (!closingRequested && !quitting)
            {
                SwitchUpdateButton.IsEnabled = !startingUpdate && !manualUpdateCheck;
                if (refreshCandidate) _ = CheckForUpdates(updates, installedUpdateVersion, manual: true, revalidate: true);
            }
        }
    }

    private void AllowUpdateRetry(string message)
    {
        UpdateStatus.Text = message;
        UpdateAction.Content = "重试更新";
        UpdateAction.IsEnabled = true;
        UpdateAction.Visibility = Visibility.Visible;
    }

    private async void UpdateActionClick(object sender, RoutedEventArgs e)
    {
        if (updateDownloadCancellation is { } cancellation)
        {
            UpdateAction.IsEnabled = false;
            cancellation.Cancel();
        }
        else if (stagedUpdate != null)
            await ApplyStagedUpdateAsync(confirm: true);
        else if (App.UpdateHost is { } host && availableUpdate is { CanDownload: true } target)
        {
            var updates = activeUpdateService ?? ReleaseUpdates.Public;
            if (updates.CurrentLimit is { } rate) AllowUpdateRetry(rate.Hint);
            else await DownloadUpdateAsync(updates, host, target);
        }
    }

    private async Task ApplyStagedUpdateAsync(bool confirm)
    {
        if (startingUpdate || stagedUpdate is not { } update || App.UpdateHost is not { } host) return;
        if (confirm && MessageBox.Show(this,
            $"重启 ArkDPS 并更新到 v{update.Release.Version}？\n\n重启期间会暂停采集，进行中的战斗可能记录不完整。",
            "重启并更新", MessageBoxButton.OKCancel, MessageBoxImage.Question, MessageBoxResult.Cancel) != MessageBoxResult.OK)
            return;
        if (stagedUpdate is not { } confirmed || !ReferenceEquals(confirmed.Release, update.Release)) return;
        update = confirmed;
        startingUpdate = true;
        SwitchUpdateButton.IsEnabled = false;
        UpdateAction.IsEnabled = false;
        CheckUpdateButton.IsEnabled = false;
        UpdateStatus.Text = "正在保存设置并准备重启…";
        try
        {
            if (confirm && activeUpdateService is { } updates)
            {
                try
                {
                    var discovery = await updates.Revalidate(installedUpdateVersion);
                    if (!discovery.Contains(update.Release))
                    {
                        publicUpdateReleases = discovery.PublicReleases;
                        RetireUpdate(update.Release, $"v{update.Release.Version} 的发行或资产已变化，原更新已失效。");
                        OfferUpdate(discovery.Latest(retiredUpdates));
                        return;
                    }
                }
                catch (Exception error) when (PortableUpdateHost.IsUpdateError(error)) { host.Log(error); }
            }
            if (!quitting && !closingRequested)
            {
                var notes = UpdateNotesBinding.Create(installedUpdateVersion, update, publicUpdateReleases);
                await QuitForUpdate(() => host.StartHandoffAsync(update, App.LaunchArguments, notes));
            }
        }
        catch (Exception error) when (PortableUpdateHost.IsUpdateError(error) || error is BridgeCommandException)
        {
            host.Log(error);
            UpdateStatus.Text = $"暂时无法重启更新。{error.Message}";
            if (App.UpdateVerification != null) throw;
        }
        finally
        {
            if (!closingRequested && !quitting)
            {
                startingUpdate = false;
                UpdateAction.IsEnabled = true;
                CheckUpdateButton.IsEnabled = !manualUpdateCheck;
                SwitchUpdateButton.IsEnabled = true;
            }
        }
    }

    private void OpenReleaseDownload(object sender, RoutedEventArgs e)
    {
        if (availableUpdate is not { } update) return;
        string page = ReleaseUpdates.DownloadPage(update.Version);
        try
        {
            Process.Start(new ProcessStartInfo(page) { UseShellExecute = true });
        }
        catch (System.ComponentModel.Win32Exception)
        {
            MessageBox.Show(this, "无法打开浏览器。\n" + page, "查看发布页");
        }
    }
}
