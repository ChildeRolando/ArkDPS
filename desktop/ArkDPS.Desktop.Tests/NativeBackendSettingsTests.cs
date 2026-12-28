using System;
using System.Reflection;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using ArkDPS.Desktop;

internal static class NativeBackendSettingsTests
{
    internal static void Run()
    {
        var window = new MainWindow();
        typeof(MainWindow).GetField("initialized", BindingFlags.Instance | BindingFlags.NonPublic)!
            .SetValue(window, true);
        int passed = 0;
        void Check(string name, bool condition)
        {
            if (!condition) throw new InvalidOperationException(name);
            passed++;
        }
        try
        {
            window.ConnectionPlatform.SelectedIndex = 1;
            Check("standard package retains selectable platform and PC backend",
                window.ConnectionPlatform.IsEnabled && window.NativeEventBackend.IsEnabled);
            Check("Frida remains the default PC selection", window.NativeEventBackend.SelectedIndex == 0);
            window.NativeEventBackend.SelectedIndex = 1;
            var native = (ComboBoxItem)window.NativeEventBackend.SelectedItem;
            Check("both PC backend pages and dropdown choices share the game-error instruction",
                native.Content?.ToString() == "ArkPie"
                && window.NativeEventBackendHint.Text == "遇到“检测到环境存在异常”报错时，选择 ArkPie。"
                && ReferenceEquals(window.NativeEventBackendHint.Parent, window.NativeEventNotes)
                && window.NativeEventBackend.ToolTip?.ToString() == window.NativeEventBackendHint.Text
                && window.NativeEventBackend.Items.Cast<ComboBoxItem>()
                    .All(item => item.ToolTip?.ToString() == window.NativeEventBackendHint.Text));
            Check("native choice shows startup guidance and hides unused file source",
                window.NativeHookNotes.Visibility == Visibility.Visible
                && window.FridaEventNotes.Visibility == Visibility.Collapsed
                && window.NativeEventFeedFields.Visibility == Visibility.Collapsed);
            window.NativeEventFeed.Text = @"C:\existing-feed.jsonl";
            window.NativeEventBackend.SelectedIndex = 0;
            window.NativeEventBackend.SelectedIndex = 1;
            Check("an existing cooperative source can still be edited",
                window.NativeEventFeedFields.Visibility == Visibility.Visible);
            window.NativeEventBackend.SelectedIndex = 0;
            Check("switching to Frida restores its own guidance",
                window.FridaEventNotes.Visibility == Visibility.Visible
                && window.NativeHookNotes.Visibility == Visibility.Collapsed
                && window.NativeEventFeedFields.Visibility == Visibility.Collapsed);
            Check("release UI has no candidate title", !window.Title.Contains("测试"));
            Check("the toggle names what it records", window.EventsEnabled.Content?.ToString() == "记录每次伤害和治疗");
            Check("current state uses prominent typography", window.ConnectionStatusSummary.FontSize >= 15
                && ((StackPanel)window.ConnectionStatusSummary.Parent).Children.OfType<TextBlock>()
                    .Any(text => text.Text == "当前状态" && text.FontSize >= 18));
            Check("technical details require deliberate expansion", window.ConnectionDiagnostics.Parent is Expander { IsExpanded: false });
            window.NativeEventFeed.Text = "";
            window.Navigate("settings").GetAwaiter().GetResult();
            var settingsGrid = (Grid)window.SettingsPage.Content;
            Check("settings exposes vertical scrolling while keeping horizontal layout within the viewport",
                window.SettingsPage.VerticalScrollBarVisibility == ScrollBarVisibility.Auto &&
                window.SettingsPage.HorizontalScrollBarVisibility == ScrollBarVisibility.Disabled);
            var applyBar = window.SettingsApplyActions;
            var statusCard = settingsGrid.Children.OfType<Border>().Single(card => Grid.GetRow(card) == 1);
            var displayCard = settingsGrid.Children.OfType<Border>().Single(card => Grid.GetRow(card) == 3);
            var diagnosticsCard = settingsGrid.Children.OfType<Border>().Single(card => Grid.GetRow(card) == 4);
            Check("both input groups, feedback and apply share the first card",
                Grid.GetRow(window.ConnectionCard) == 0 &&
                window.ConnectionCard.IsAncestorOf(window.ConnectionForm) &&
                window.ConnectionCard.IsAncestorOf(window.ConnectionEventForm) &&
                window.ConnectionCard.IsAncestorOf(applyBar) &&
                applyBar.IsAncestorOf(window.ApplyFeedback) && applyBar.IsAncestorOf(window.ApplyConnectionButton) &&
                window.ApplyConnectionButton.Content?.ToString() == "应用设置并重连");
            Check("current status and updates have separate rows after the form",
                statusCard.IsAncestorOf(window.ConnectionStatusSummary) &&
                Grid.GetRow(window.ReleaseSettingsCard) == 2 && window.ReleaseSettingsCard.Parent == settingsGrid);
            var arrange = typeof(MainWindow).GetMethod("ArrangePanels", BindingFlags.Instance | BindingFlags.NonPublic)!;
            Rect Bounds(FrameworkElement element) => element.TransformToAncestor(settingsGrid)
                .TransformBounds(new Rect(element.RenderSize));
            void Measure(double width, double height)
            {
                window.ReleaseSettingsCard.GetBindingExpression(UIElement.VisibilityProperty)!.UpdateTarget();
                window.ContentRoot.Measure(new Size(width, height));
                window.ContentRoot.Arrange(new Rect(0, 0, width, height));
                arrange.Invoke(window, null);
                // A real window receives another measure pass after the breakpoint
                // changes columns and WPF allocates the vertical scrollbar.
                window.ContentRoot.Measure(new Size(width, height));
                window.ContentRoot.Arrange(new Rect(0, 0, width, height));
                window.ContentRoot.UpdateLayout();
            }
            void CheckLayout(double width, string context)
            {
                var card = Bounds(window.ConnectionCard);
                var connection = Bounds(window.ConnectionForm);
                var observer = Bounds(window.ConnectionEventForm);
                var apply = Bounds(applyBar);
                var button = Bounds(window.ApplyConnectionButton);
                var status = Bounds(statusCard);
                var display = Bounds(displayCard);
                Check(context + " connection and statistics never overlap", !connection.IntersectsWith(observer));
                Check(context + " the first card fits both inputs and their shared action",
                    card.Contains(connection) && card.Contains(observer) && card.Contains(apply) &&
                    apply.Contains(button) && button.Width > 0 && button.Height >= 36);
                Check(context + " apply immediately follows both inputs",
                    apply.Top >= Math.Max(connection.Bottom, observer.Bottom) &&
                    apply.Top - Math.Max(connection.Bottom, observer.Bottom) <= 48);
                Check(context + " current status follows apply and diagnostics follow display",
                    status.Top >= card.Bottom && display.Top >= status.Bottom &&
                    Bounds(diagnosticsCard).Top >= display.Bottom);
                if (width < 1000)
                {
                    Check(context + " narrow inputs stack at full width",
                        observer.Top >= connection.Bottom && Math.Abs(connection.Width - observer.Width) <= 1);
                    var group = window.ConnectionEventForm;
                    Check(context + " narrow statistics use their natural height",
                        Math.Abs(group.ActualHeight - (group.DesiredSize.Height - group.Margin.Top - group.Margin.Bottom)) <= 1);
                }
                else
                {
                    Check(context + " desktop inputs align side by side",
                        observer.Left >= connection.Right && Math.Abs(connection.Top - observer.Top) <= 1);
                    Check(context + " wide input group bottoms align", Math.Abs(connection.Bottom - observer.Bottom) <= 1);
                }
                Check(context + " settings stay within the scroll viewport",
                    settingsGrid.ActualWidth <= window.SettingsPage.ViewportWidth + 1 &&
                    window.SettingsPage.ScrollableWidth <= 1);
            }
            void CheckUpdates(double width, double height, string context)
            {
                window.ReleaseSettings.Visibility = Visibility.Visible;
                Measure(width, height);
                CheckLayout(width, context);
                var updates = Bounds(window.ReleaseSettingsCard);
                var status = Bounds(statusCard);
                var display = Bounds(displayCard);
                Check(context + " version and updates sit between status and display",
                    updates.Height > 0 && updates.Top >= status.Bottom && display.Top >= updates.Bottom);
                window.ReleaseSettings.Visibility = Visibility.Collapsed;
                Measure(width, height);
                CheckLayout(width, context + " without updates");
                Check(context + " hiding updates removes the entire row without moving status",
                    window.ReleaseSettingsCard.Visibility == Visibility.Collapsed &&
                    settingsGrid.RowDefinitions[2].ActualHeight <= 1 &&
                    Math.Abs(Bounds(statusCard).Top - status.Top) <= 1 &&
                    Math.Abs(Bounds(displayCard).Top - updates.Top) <= 1);
            }
            string originalTheme = Theme.Key;
            try
            {
                foreach (string theme in new[] { "lone-trail", "lone-trail-modern", "people", "babel" })
                {
                    Theme.Apply(theme);
                    foreach (var (width, height) in new[] { (560, 540), (560, 900), (900, 900), (999, 900), (1000, 900), (1672, 900) })
                    {
                        foreach (var (platform, backend) in new[] { (0, 0), (1, 0), (1, 1) })
                        {
                            window.ConnectionPlatform.SelectedIndex = platform;
                            window.NativeEventBackend.SelectedIndex = backend;
                            string context = $"{theme} {width}x{height} {platform} {backend}";
                            CheckUpdates(width, height, context);
                            if (platform == 0)
                            {
                                window.ManualConnection.IsExpanded = true;
                                CheckUpdates(width, height, context + " manual");
                                window.ManualConnection.IsExpanded = false;
                                continue;
                            }
                            var notes = backend == 0 ? window.FridaEventNotes : window.NativeHookNotes;
                            var legend = notes.Children.OfType<Expander>().Single();
                            legend.IsExpanded = true;
                            CheckUpdates(width, height, context + " expanded");
                            var meaning = (Grid)legend.Content;
                            var titles = meaning.Children.OfType<TextBlock>().Where(text => Grid.GetColumn(text) == 0).ToArray();
                            var descriptions = meaning.Children.OfType<TextBlock>().Where(text => Grid.GetColumn(text) == 1).ToArray();
                            Check(context + " legend provides separate semantic status rows",
                                titles.Length == 7 && descriptions.Length == 7 &&
                                titles.Select(Grid.GetRow).Order().SequenceEqual(Enumerable.Range(0, 7)) &&
                                descriptions.Select(Grid.GetRow).Order().SequenceEqual(Enumerable.Range(0, 7)) &&
                                titles.Concat(descriptions).All(text => text.ActualHeight > 0 && !string.IsNullOrWhiteSpace(text.Text)));
                            Check(context + " expanded state legend remains before the shared action",
                                Bounds(applyBar).Top >= Bounds(window.ConnectionEventForm).Bottom);
                            legend.IsExpanded = false;
                        }
                    }
                }
            }
            finally { Theme.Apply(originalTheme); }
        }
        finally
        {
            typeof(MainWindow).GetField("quitting", BindingFlags.Instance | BindingFlags.NonPublic)!
                .SetValue(window, true);
            window.Close();
            ((IDisposable)typeof(MainWindow).GetField("recoveryCancellation", BindingFlags.Instance | BindingFlags.NonPublic)!
                .GetValue(window)!).Dispose();
        }
        Console.WriteLine($"PASS_NATIVE_BACKEND_SETTINGS {passed} assertions (injected controls; no windows/input/targets)");
    }
}
