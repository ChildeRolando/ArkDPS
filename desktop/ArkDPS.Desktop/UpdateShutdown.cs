using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    private bool updateShutdownPreparing;

    private async Task SaveUpdatePlacement(BridgeClient source, TimeSpan timeout)
    {
        commands++;
        bool finished = false;
        try
        {
            var progress = new Progress<System.Text.Json.JsonElement>(state =>
            {
                if (!finished && !updateShutdownPreparing && bridge == source && !closingRequested && !workerUnavailable)
                    try { ApplyState(state); } catch (Exception ex) { ReportSnapshotFailure(ex); }
            });
            await source.RequestAsync("placement", PlacementFields(), timeout, savingProgress: progress);
        }
        finally { finished = true; commands--; }
    }

    private async Task QuitForUpdate(Func<Task> startHelper)
    {
        if (closingRequested || quitting || updateShutdownPreparing)
            throw new InvalidOperationException("ArkDPS 正在准备退出。");
        if (!initialized || workerUnavailable || recoveryTask is { IsCompleted: false } ||
            bridge is not { CanSend: true } source)
            throw new IOException("采集进程尚未就绪。恢复连接后可以重试更新。");

        bool pollWasEnabled = poll.IsEnabled;
        bool saveWasEnabled = save.IsEnabled;
        bool wasEnabled = IsEnabled;
        updateShutdownPreparing = true;
        IsEnabled = false;
        poll.Stop();
        save.Stop();
        try
        {
            var waitingSince = Stopwatch.GetTimestamp();
            var timeout = TimeSpan.FromSeconds(5);
            while (commands > 0 || polling)
            {
                if (Stopwatch.GetElapsedTime(waitingSince) >= timeout)
                    throw new TimeoutException("现有操作尚未完成，请稍后重试更新。");
                await Task.Delay(50);
            }

            if (workerUnavailable || recoveryTask is { IsCompleted: false } || bridge != source || !source.CanSend)
                throw new IOException("采集进程尚未就绪。恢复连接后可以重试更新。");

            // An update must not launch its helper without durable placement.
            // Let a slow write finish on the original channel after we give up.
            var placement = SaveUpdatePlacement(source, timeout);
            try { await placement.WaitAsync(timeout); }
            catch (TimeoutException)
            {
                _ = placement.ContinueWith(task => { _ = task.Exception; },
                    TaskContinuationOptions.OnlyOnFaulted);
                throw new TimeoutException("配置仍在保存，请稍后重试更新。");
            }
            await startHelper();
            await Quit(code: App.UpdateVerification?.Scenario == "old_exit_failure" ? 1 : 0, forUpdate: true);
        }
        catch (BridgeTransportException ex)
        {
            ReportTransportFailure(source, ex);
            throw;
        }
        finally
        {
            updateShutdownPreparing = false;
            if (!closingRequested)
            {
                IsEnabled = wasEnabled;
                if (pollWasEnabled && !workerUnavailable) poll.Start();
                if (saveWasEnabled) ScheduleSave();
            }
        }
    }
}
