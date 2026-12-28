using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows;
using System.Windows.Automation;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    private Process? stackCapture;
    private bool stackStopRequested;
    private string StackCaptureDirectory => Path.Combine(App.StateDirectory, "performance");
    private const string StackCaptureHelp = "仅在排查卡顿时使用。最多记录 45 秒，文件可能占用数 GB。";

    private void SetStackCaptureStatus(string text)
    {
        StackCaptureStatus.Text = SideStackCaptureStatus.Text = text;
        StackCaptureStatus.ToolTip = SideStackCaptureStatus.ToolTip = text;
        SideStackCaptureStatus.Visibility = Visibility.Visible;
    }

    private void ShowStackCaptureError(string message, string diagnostic)
    {
        SetStackCaptureStatus(message);
        StackCaptureStatus.ToolTip = SideStackCaptureStatus.ToolTip = message + "\n\n诊断信息\n" + diagnostic;
    }

    private void SetStackCaptureAction(bool capturing, bool enabled)
    {
        string action = capturing ? "结束并保存性能诊断" : "开始性能诊断";
        SideStackCaptureButton.Content = capturing ? "结束诊断" : "诊断";
        SideStackCaptureButton.ToolTip = capturing ? "提前结束诊断并保存文件。" : StackCaptureHelp;
        AutomationProperties.SetName(SideStackCaptureButton, action);
        SideStackCaptureButton.IsEnabled = enabled;
    }

    private void RequestStackCaptureStop()
    {
        if (stackCapture == null || stackStopRequested) return;
        stackStopRequested = true;
        SetStackCaptureAction(capturing: true, enabled: false);
        SetStackCaptureStatus("正在保存诊断文件…");
        try { stackCapture.StandardInput.Close(); }
        catch (IOException) { } // The helper may already be finishing its timed recording.
    }

    private async void ToggleStackCapture(object sender, RoutedEventArgs e)
    {
        if (stackCapture != null)
        {
            RequestStackCaptureStop();
            return;
        }
        if (closingRequested || quitting || updateShutdownPreparing) return;
        if (MessageBox.Show(this,
                StackCaptureHelp + "\n\nWindows 将记录电脑的运行情况。点「结束诊断」可提前保存。\n要开始记录吗？",
                "开始性能诊断？", MessageBoxButton.OKCancel, MessageBoxImage.Warning, MessageBoxResult.Cancel)
            != MessageBoxResult.OK) return;
        if (closingRequested || quitting || updateShutdownPreparing) return;
        SetStackCaptureAction(capturing: false, enabled: false);
        SetStackCaptureStatus("正在准备性能诊断…");
        string file = Path.Combine(StackCaptureDirectory, $"ArkDPS-{DateTime.Now:yyyyMMdd-HHmmss}-{Guid.NewGuid():N}.etl");
        var start = new ProcessStartInfo(App.Python)
        {
            WorkingDirectory = App.Root, CreateNoWindow = true, UseShellExecute = false,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardErrorEncoding = Encoding.UTF8, StandardOutputEncoding = Encoding.UTF8
        };
        foreach (string arg in new[] { "-I", "-B", "-X", "utf8", Path.Combine(App.Root, "stack_capture.py"), file })
            start.ArgumentList.Add(arg);
        try
        {
            using var process = Process.Start(start) ?? throw new IOException("无法启动采样。");
            stackCapture = process;
            stackStopRequested = false;
            var errors = process.StandardError.ReadToEndAsync();
            bool ready = await process.StandardOutput.ReadLineAsync() == "ready";
            if (ready && !stackStopRequested)
            {
                SetStackCaptureStatus("正在诊断，45 秒后自动保存。");
                SetStackCaptureAction(capturing: true, enabled: true);
            }
            if (ready && await process.StandardOutput.ReadLineAsync() == "saving")
            {
                SetStackCaptureAction(capturing: true, enabled: false);
                SetStackCaptureStatus("正在保存诊断文件…");
            }
            await process.WaitForExitAsync();
            string detail = (await errors).Trim();
            if (!ready || process.ExitCode != 0 || !File.Exists(file))
                throw new IOException(detail.Length > 0 ? detail : "采样进程未完成保存。");
            SetStackCaptureStatus("已保存。可在「设置」中打开诊断文件夹。");
            StackCaptureStatus.ToolTip = SideStackCaptureStatus.ToolTip = file;
        }
        catch (Exception ex)
        {
            ShowStackCaptureError(ex.Message.Contains("Windows 未授予系统性能采样权限")
                ? "权限不足。请以管理员身份重新打开 ArkDPS。"
                : "诊断失败。请检查磁盘剩余空间后重试。", ex.Message);
        }
        finally
        {
            stackCapture = null;
            stackStopRequested = false;
            SetStackCaptureAction(capturing: false, enabled: !closingRequested && !quitting);
        }
    }

    private void OpenStackCaptureDirectory(object sender, RoutedEventArgs e)
    {
        try
        {
            Directory.CreateDirectory(StackCaptureDirectory);
            Process.Start(new ProcessStartInfo(StackCaptureDirectory) { UseShellExecute = true })?.Dispose();
        }
        catch (Exception ex) { ShowStackCaptureError("无法打开诊断文件夹。请检查文件夹权限后重试。", ex.Message); }
    }
}
