using System;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    private UpdateNotesWindow? updateNotesWindow;
    private CancellationTokenSource? notesRequest;
    private ReleaseNotesResult? visibleNotes;
    private bool notesReplaced;

    private void ShowUpdateClick(object sender, RoutedEventArgs e)
    {
        if (availableUpdate == null) return;
        if (updateNotesWindow == null)
        {
            var window = new UpdateNotesWindow { Owner = this };
            window.RetryRequested += () => _ = ReadUpdateNotesAsync(retry: true);
            window.Closed += (_, _) =>
            {
                CancelNotesRequest();
                updateNotesWindow = null;
            };
            updateNotesWindow = window;
            RenderUpdateNotes();
            window.Show();
        }
        else
            updateNotesWindow.Activate();
        _ = ReadUpdateNotesAsync();
    }

    private void CancelNotesRequest()
    {
        var previous = notesRequest;
        notesRequest = null;
        previous?.Cancel();
    }

    private void ResetUpdateNotes(string? retiredReason = null)
    {
        CancelNotesRequest();
        visibleNotes = null;
        notesReplaced = false;
        if (updateNotesWindow == null) return;
        if (retiredReason != null)
            updateNotesWindow.Present("更新说明", null, retiredReason, canRetry: false);
        else
            _ = ReadUpdateNotesAsync();
    }

    private void UsePackageNotes(ReleaseNotesResult? notes)
    {
        CancelNotesRequest();
        string? previewSha = visibleNotes?.Sha256 ?? availableUpdate?.Notes?.Sha256;
        notesReplaced = previewSha != null && !string.Equals(previewSha, notes?.Sha256, StringComparison.Ordinal);
        visibleNotes = notes;
        activeUpdateService?.ObserveWithdrawals(notes);
        RenderUpdateNotes();
    }

    private async Task ReadUpdateNotesAsync(bool retry = false)
    {
        if (updateNotesWindow == null || availableUpdate is not { } target || notesRequest != null ||
            activeUpdateService is not { } updates || visibleNotes != null && !retry)
            return;

        using var request = new CancellationTokenSource();
        notesRequest = request;
        var staged = stagedUpdate;
        RenderUpdateNotes();
        try
        {
            if (retry && staged == null)
            {
                await CheckForUpdates(updates, installedUpdateVersion, manual: true);
                if (!ReferenceEquals(request, notesRequest) || !ReferenceEquals(target, availableUpdate)) return;
            }
            var notes = staged != null
                ? await Task.Run(() => UpdatePackage.ReadVerifiedReleaseNotes(target, staged.Directory, request.Token), request.Token)
                : await updates.ReadNotesAsync(target, request.Token);
            if (!ReferenceEquals(request, notesRequest) || !ReferenceEquals(target, availableUpdate) ||
                !ReferenceEquals(staged, stagedUpdate) || quitting || closingRequested)
                return;

            updates.ObserveWithdrawals(notes);
            if (staged == null)
                visibleNotes = notes;
            else
            {
                stagedUpdate = staged with
                {
                    Notes = notes,
                    NotesBinding = staged.NotesBinding is { } binding ? binding with { Sha256 = notes.Sha256 } : null,
                };
                visibleNotes = notes;
            }
        }
        catch (OperationCanceledException) when (request.IsCancellationRequested) { }
        finally
        {
            if (ReferenceEquals(request, notesRequest))
            {
                notesRequest = null;
                RenderUpdateNotes();
            }
        }
    }

    private void RenderUpdateNotes()
    {
        if (offeredUpdate is { } offer && activeUpdateService?.IsWithdrawn(offer.Version) == true)
            OfferUpdate(null);
        if (updateNotesWindow == null || availableUpdate is not { } target) return;
        var snapshot = visibleNotes?.View(installedUpdateVersion, target, publicUpdateReleases);
        bool partial = snapshot is { Gaps.Count: > 0 };
        bool loading = snapshot == null || notesRequest != null;
        string status = loading ? "正在读取更新说明…" : "";
        if (!loading)
        {
            if (notesReplaced)
                status = visibleNotes?.Notes == null
                    ? "预览与更新包内说明不一致，包内说明暂不可用。"
                    : "预览与更新包内说明不一致，已刷新为包内校验后的内容。";
            if (partial)
                status += (status.Length == 0 ? "" : " ") + "部分版本的更新说明暂不可用。";
        }
        updateNotesWindow.Present($"v{installedUpdateVersion} → v{target.Version} 的更新内容",
            snapshot, status, canRetry: partial && !loading);
    }
}
