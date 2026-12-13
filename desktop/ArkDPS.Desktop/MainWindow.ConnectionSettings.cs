using System;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Threading;

namespace ArkDPS.Desktop;

public partial class MainWindow
{
    // Only values saved by connection_apply belong here. Automatic detection can
    // populate the text boxes without changing a user's stored preference.
    private sealed record ConnectionDraft(string Platform,string Root,string Backend,string Feed,
        bool AutoDetect,string AdbPath,string Serial,bool Events);

    private ConnectionDraft? savedConnection;
    private bool submittingConnection;
    private ConnectionDraft CurrentConnection=>new(SelectedConnectionPlatform,NativeGameRoot.Text.Trim(),
        SelectedNativeEventBackend,NativeEventFeed.Text.Trim(),AutoDetect.IsChecked==true,
        ConfiguredAdbPath,ConfiguredSerial,EventsEnabled.IsChecked==true);
    private bool HasConnectionChanges=>savedConnection!=null && CurrentConnection!=savedConnection;

    private void ConnectionOptionEdited(object sender,RoutedEventArgs e)
    {
        if(sender==EventsEnabled && NativeEventFeed!=null) UpdateConnectionForm();
        ConnectionEdited();
    }

    private void ConnectionEdited()
    {
        if(savedConnection==null || submittingConnection || fillingDetectedConnection) return;
        ApplyFeedback.Text=HasConnectionChanges
            ? "改动还没生效。请点「应用设置并重连」。"
            : "更改连接或统计内容后，请点「应用设置并重连」。";
        RefreshConnectionReminder();
    }

    private void RefreshConnectionReminder()
    {
        bool pending=HasConnectionChanges;
        PreviousSettingsHint.Visibility=pending ? Visibility.Visible : Visibility.Collapsed;
        ConnectionObserverStatus.Visibility=pending ? Visibility.Collapsed : Visibility.Visible;
        UndoConnectionButton.Visibility=pending ? Visibility.Visible : Visibility.Collapsed;
        PendingApplyJump.Visibility=route=="settings" && pending ? Visibility.Visible : Visibility.Collapsed;
        SubpageReconnectButton.Visibility=route=="settings" && !pending ? Visibility.Visible : Visibility.Collapsed;
        PendingConnectionReminder.Visibility=route!="settings" && pending ? Visibility.Visible : Visibility.Collapsed;
    }

    private void ShowApplyActions(object sender,RoutedEventArgs e)
    {
        SettingsApplyActions.BringIntoView();
        ApplyConnectionButton.Focus();
    }

    private void UndoConnectionChanges(object sender,RoutedEventArgs e)
    {
        if(savedConnection==null || submittingConnection) return;
        // The memory limit is saved separately and may have its own pending edit.
        InitializeSettings();
        UpdateConnectionFromWorker(State.Get("diagnostic"));
        ApplyFeedback.Text="已撤销本次连接改动。";
        ConnectionPlatform.Focus();
    }

    private void ShowConnectionIssue(string message,FrameworkElement field)
    {
        ApplyFeedback.Text=message;
        field.BringIntoView();
        field.Focus();
    }

    private CancellationTokenSource? directorySearch;
    private NativeGameDirectory checkedDirectory;
    private bool fillingGameDirectory;

    private void GameDirectoryEdited(object sender,TextChangedEventArgs e)
    {
        if(fillingGameDirectory) return;
        ScheduleDirectoryCheck();
        ConnectionEdited();
    }

    private async void ScheduleDirectoryCheck()
    {
        if(GameDirectoryChoices==null) return;
        directorySearch?.Cancel();
        checkedDirectory=default;
        GameDirectoryChoices.ItemsSource=null;
        GameDirectoryChoices.Visibility=Visibility.Collapsed;
        GameDirectoryFeedback.Text="";
        if(submittingConnection || SelectedConnectionPlatform!="native_pc" ||
           string.IsNullOrWhiteSpace(NativeGameRoot.Text)) return;

        using var search=new CancellationTokenSource();
        directorySearch=search;
        try
        {
            // A stale result must never replace a later edit or a different platform.
            await Task.Delay(350,search.Token);
            GameDirectoryFeedback.SetResourceReference(TextBlock.ForegroundProperty,"Muted");
            GameDirectoryFeedback.Text="正在查找 Arknights.exe…";
            string input=NativeGameRoot.Text;
            var result=await Task.Run(()=>NativeGameDirectory.Check(input,search.Token),search.Token);
            if(!search.IsCancellationRequested && !closingRequested && !quitting) ShowDirectoryCheck(result);
        }
        catch(OperationCanceledException) when(search.IsCancellationRequested) { }
        finally { if(directorySearch==search) directorySearch=null; }
    }

    private void ShowDirectoryCheck(NativeGameDirectory result)
    {
        checkedDirectory=result;
        GameDirectoryFeedback.SetResourceReference(TextBlock.ForegroundProperty,
            result.IsValid || result.Choices!=null ? "Ink" : "Danger");
        GameDirectoryFeedback.Text=result.Message;
        GameDirectoryChoices.ItemsSource=result.Choices;
        GameDirectoryChoices.Visibility=result.Choices==null ? Visibility.Collapsed : Visibility.Visible;
        // A partially typed path can itself be a valid parent directory.
        if(submittingConnection || !NativeGameRoot.IsKeyboardFocused) FillRecognizedDirectory();
    }

    private void GameDirectoryEditFinished(object sender,System.Windows.Input.KeyboardFocusChangedEventArgs e)
        => FillRecognizedDirectory();

    private void GameDirectoryResized(object sender,SizeChangedEventArgs e)
    {
        if(e.WidthChanged && checkedDirectory.IsValid && !NativeGameRoot.IsKeyboardFocused)
            NativeGameRoot.ScrollToHorizontalOffset(double.MaxValue);
    }

    private void FillRecognizedDirectory()
    {
        var result=checkedDirectory;
        if(!result.IsValid || result.Root==NativeGameRoot.Text) return;
        try
        {
            fillingGameDirectory=true;
            NativeGameRoot.Text=result.Root;
            NativeGameRoot.CaretIndex=result.Root.Length;
            NativeGameRoot.ScrollToHorizontalOffset(double.MaxValue);
        }
        finally { fillingGameDirectory=false; }
        ConnectionEdited();
    }

    private void ChooseGameInstallation(object sender,SelectionChangedEventArgs e)
    {
        if(GameDirectoryChoices.SelectedItem is not string root) return;
        // Keep all choices available for arrow-key navigation until Apply rechecks the path.
        checkedDirectory=new(true,root,"已选择游戏目录，可在下方改选。",checkedDirectory.Choices);
        GameDirectoryFeedback.Text=checkedDirectory.Message;
        FillRecognizedDirectory();
    }

    private void SetGameFolder(string root)
    {
        if(NativeGameRoot.Text==root) ScheduleDirectoryCheck();
        else NativeGameRoot.Text=root;
        NativeGameRoot.CaretIndex=root.Length;
        NativeGameRoot.ScrollToHorizontalOffset(double.MaxValue);
    }
}
