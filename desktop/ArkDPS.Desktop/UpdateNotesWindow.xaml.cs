using System;
using System.Collections.Generic;
using System.Windows.Controls;
using System.Windows;
using System.Windows.Automation.Peers;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Threading;

namespace ArkDPS.Desktop;

internal partial class UpdateNotesWindow : Window
{
    internal event Action? RetryRequested;
    internal event Action<string>? NoticePresented;
    private IReadOnlyList<UpgradeNotice> notices = [];
    private bool rendered;
    internal bool HasRendered => rendered;
    internal ReleaseNotesSnapshot? PresentedSnapshot { get; private set; }
    internal bool HasPresentedNotice => rendered && NoticeGroups.SelectedIndex >= 0 && NoticeGroups.SelectedIndex < notices.Count;

    internal UpdateNotesWindow()
    {
        InitializeComponent();
        ContentRendered += (_, _) => { rendered = true; ReportPresentedNotice(); };
    }

    internal void PresentNotices(IReadOnlyList<UpgradeNotice> groups, string? currentNoticeId)
    {
        notices = groups;
        NoticeGroups.Items.Clear();
        foreach (var group in groups)
            NoticeGroups.Items.Add((group.Id == currentNoticeId ? "本次更新 · " : "此前未读 · ") + group.Title);
        NoticeGroups.Visibility = groups.Count > 1 ? Visibility.Visible : Visibility.Collapsed;
        NoticeGroups.SelectedIndex = 0;
    }

    private void NoticeGroupChanged(object sender, SelectionChangedEventArgs e)
    {
        if (NoticeGroups.SelectedIndex < 0 || NoticeGroups.SelectedIndex >= notices.Count) return;
        var notice = notices[NoticeGroups.SelectedIndex];
        Present(NoticeGroups.SelectedItem as string ?? notice.Title, notice.Snapshot,
            notice.Snapshot.Gaps.Count > 0 ? "部分版本的更新说明暂不可用。" : "", canRetry: false);
        string id = notice.Id;
        Dispatcher.BeginInvoke(() =>
        {
            if (IsVisible && NoticeGroups.SelectedIndex >= 0 && notices[NoticeGroups.SelectedIndex].Id == id)
                ReportPresentedNotice();
        }, DispatcherPriority.ContextIdle);
    }

    private void ReportPresentedNotice()
    {
        if (HasPresentedNotice)
            NoticePresented?.Invoke(notices[NoticeGroups.SelectedIndex].Id);
    }

    internal void Present(string title, ReleaseNotesSnapshot? snapshot, string status, bool canRetry)
    {
        PresentedSnapshot = snapshot;
        RangeTitle.Text = title;
        NotesStatus.Text = status;
        NotesStatus.Visibility = status.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        if (NotesStatus.Visibility == Visibility.Visible &&
            UIElementAutomationPeer.FromElement(NotesStatus) is { } peer)
            peer.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);

        RetryNotes.Visibility = canRetry ? Visibility.Visible : Visibility.Collapsed;
        NotesReader.Visibility = snapshot == null ? Visibility.Collapsed : Visibility.Visible;
        if (snapshot == null)
        {
            NotesReader.Document = null;
            return;
        }

        var document = new FlowDocument
        {
            FontSize = 14,
            LineHeight = 22,
            PagePadding = new Thickness(0, 0, 14, 0),
        };
        document.SetResourceReference(TextElement.ForegroundProperty, "Ink");
        foreach (var gap in snapshot.Gaps)
        {
            var paragraph = new Paragraph(new Run(gap)) { Margin = new Thickness(0, 0, 0, 6) };
            paragraph.SetResourceReference(TextElement.ForegroundProperty, "Muted");
            document.Blocks.Add(paragraph);
        }
        foreach (var note in snapshot.Versions)
        {
            string heading = $"v{note.Version}";
            if (note.Withdrawn) heading += "（已撤回）";
            if (note.Published is { } published) heading += $"  ·  {published:yyyy-MM-dd}";
            document.Blocks.Add(new Paragraph(new Run(heading))
            {
                FontSize = 17,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 14, 0, 4),
            });
            document.Blocks.Add(new Paragraph(new Run(note.Body ?? "正文暂不可用"))
            {
                Margin = new Thickness(0, 0, 0, 8),
            });
        }
        NotesReader.Document = document;
    }

    private void RetryClick(object sender, RoutedEventArgs e) => RetryRequested?.Invoke();

    private void CloseClick(object sender, RoutedEventArgs e) => Close();

    private void WindowPreviewKeyDown(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Escape) return;
        e.Handled = true;
        Close();
    }
}
