using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;

namespace ArkDPS.Desktop;

internal readonly record struct HudDataStatus(string Code, string Label, bool Retained, bool Unavailable)
{
    internal string Notice => Retained || Unavailable || Code is "stale" or "disconnected" or "reconnecting" or "locating" or "frozen" or "preparing" or "sampling_rejected"
        ? string.IsNullOrWhiteSpace(Label)
            ? Retained ? "上次数据 · 等待进入战斗" : "统计暂不可用 · 只显示上次数据"
            : Label
        : "";
}

/// <summary>A warning only; healthy HUDs keep their existing layout.</summary>
internal sealed class HudStatusNotice : Border
{
    private readonly TextBlock message = new()
    {
        FontSize = 12, FontWeight = FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap,
        IsHitTestVisible = false, Focusable = false,
    };

    internal HudStatusNotice()
    {
        Visibility = Visibility.Collapsed;
        IsHitTestVisible = false;
        Focusable = false;
        Padding = new Thickness(8, 4, 8, 4);
        BorderThickness = new Thickness(3, 0, 0, 0);
        SetResourceReference(BackgroundProperty, "ConsoleCard");
        SetResourceReference(BorderBrushProperty, "Warn");
        message.SetResourceReference(TextBlock.ForegroundProperty, "ConsoleInk");
        var alert = new System.Windows.Shapes.Path
        {
            Data = System.Windows.Media.Geometry.Parse("M7,1 L14,14 H0 Z M7,5 V9 M7,10.5 V12"),
            StrokeThickness = 1.4, StrokeLineJoin = System.Windows.Media.PenLineJoin.Round,
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0)
        };
        alert.SetResourceReference(System.Windows.Shapes.Shape.StrokeProperty, "Warn");
        var line = new DockPanel();
        line.Children.Add(alert);
        line.Children.Add(message);
        Child = line;
        AutomationProperties.SetAutomationId(this, "HudDataStatus");
    }

    internal string Message => message.Text;

    internal bool Update(HudDataStatus status)
    {
        string text = status.Notice;
        if (message.Text == text) return false;
        message.Text = text;
        Visibility = message.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        AutomationProperties.SetName(this, message.Text);
        return true;
    }
}
