using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using System.Windows;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    private UpgradeHistory? upgradeHistory;
    private SuccessfulRelease? successfulRelease;
    private UpdateNotesWindow? installedNotesWindow;
    private bool upgradeNotesCanAcknowledge;

    private async Task InitializeUpgradeHistoryAsync()
    {
        if (App.InstalledVersion is not { } version || App.UpdateHost is not { } host) return;
        try
        {
            var package = await UpgradeHistory.ReadPackage(AppContext.BaseDirectory, version);
            var history = new UpgradeHistory(App.StateDirectory);
            bool recoverSource = history.Read().LastSuccess == null;
            var context = await Task.Run(() => host.ReadUpgradeContext(AppContext.BaseDirectory, recoverSource));
            if (quitting || closingRequested) return;
            var kind = host.RecoveringSelection ? PortableLaunchKind.Recover : App.UpdateLaunch?.Kind ?? PortableLaunchKind.Selected;
            var state = history.Ready(package.Identity, package.Notes, kind,
                startupReady: true,
                context.Notes, context.Target, context.Previous);
            upgradeHistory = history;
            successfulRelease = package.Identity;
            upgradeNotesCanAcknowledge = kind is not (PortableLaunchKind.Recover or PortableLaunchKind.Probe);
            InstalledNotesButton.Visibility = Visibility.Visible;
            if (App.UpdateVerification == null && App.Verification == null &&
                upgradeNotesCanAcknowledge &&
                UpgradeHistory.Visible(state, package.Identity, unreadOnly: true).Length > 0)
                ShowInstalledNotes(unreadOnly: true);
        }
        catch (Exception error) when (PortableUpdateHost.IsUpdateError(error)) { host.Log(error); }
    }

    private void ShowInstalledNotesClick(object sender, RoutedEventArgs e) => ShowInstalledNotes(unreadOnly: false);

    private void ShowInstalledNotes(bool unreadOnly)
    {
        if (installedNotesWindow != null) { installedNotesWindow.Activate(); return; }
        if (upgradeHistory is not { } history || successfulRelease is not { } running) return;
        try
        {
            var state = history.Read();
            var notices = UpgradeHistory.Visible(state, running, unreadOnly);
            if (notices.Length == 0) return;
            var presented = new HashSet<string>();
            var window = new UpdateNotesWindow { Owner = this };
            window.NoticePresented += id => presented.Add(id);
            window.PresentNotices(notices, UpgradeHistory.CurrentNoticeId(state, running));
            window.Closed += (_, _) =>
            {
                installedNotesWindow = null;
                // App shutdown/owner teardown is not the reader's acknowledgement.
                if (quitting || closingRequested || !upgradeNotesCanAcknowledge) return;
                try { history.Acknowledge(presented); }
                catch (Exception error) when (PortableUpdateHost.IsUpdateError(error)) { App.UpdateHost?.Log(error); }
            };
            installedNotesWindow = window;
            window.Show();
        }
        catch (Exception error) when (PortableUpdateHost.IsUpdateError(error)) { App.UpdateHost?.Log(error); }
    }
}
