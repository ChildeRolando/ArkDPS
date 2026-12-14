using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace ArkDPS.Desktop;

internal static class Screenshot
{
    public static byte[] Capture(FrameworkElement element, double dpi=96)
        => Encode(Render(element,dpi));
    private static RenderTargetBitmap Render(FrameworkElement element, double dpi)
    {
        element.UpdateLayout();
        double scale=dpi/96;
        int width=Math.Max(1,(int)Math.Ceiling(element.ActualWidth*scale)),height=Math.Max(1,(int)Math.Ceiling(element.ActualHeight*scale));
        var target=new RenderTargetBitmap(width,height,dpi,dpi,PixelFormats.Pbgra32);target.Render(element);
        return target;
    }
    private static byte[] Encode(BitmapSource bitmap)
    {
        var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));
        using var stream=new MemoryStream();encoder.Save(stream);return stream.ToArray();
    }
    public static void Window(Window window,string path,double dpi=96)=>File.WriteAllBytes(path,Capture((FrameworkElement)window.Content,dpi));
    internal static byte[] CaptureRegion(FrameworkElement root, FrameworkElement region)
    {
        var bitmap = Render(root, 96);
        var origin = region.TranslatePoint(new Point(), root);
        var bounds = new Rect(origin, region.RenderSize);
        bounds.Intersect(new Rect(0, 0, bitmap.PixelWidth, bitmap.PixelHeight));
        int x = (int)Math.Floor(bounds.Left), y = (int)Math.Floor(bounds.Top);
        var pixels = new Int32Rect(x, y, (int)Math.Ceiling(bounds.Right)-x, (int)Math.Ceiling(bounds.Bottom)-y);
        return Encode(new CroppedBitmap(bitmap, pixels));
    }
    private static string OverkillText(JsonElement detail)
    {
        var value=detail.Get("overkill_damage");
        if(value.ValueKind==JsonValueKind.Number) return "过量 "+Json.UiText(value.GetRawText());
        var observed=detail.Get("observed_overkill_damage");
        if(observed.ValueKind==JsonValueKind.Number) return "已观察过量 "+Json.UiText(observed.GetRawText());
        if(detail.Get("overkill_base_damage").ValueKind!=JsonValueKind.Undefined)
            return "过量 — · "+detail.Text("overkill_unknown_reason");
        var reason=detail.Text("event_reason");
        if(detail.Bool("event_coverage_complete"))
        {
            var overkillReason=detail.Text("overkill_unknown_reason");
            return "过量 — · "+(overkillReason.Length>0 ? overkillReason : "证据不足");
        }
        return "过量 — · "+(reason.Length>0 ? reason : "事件未完整覆盖");
    }
    public static byte[] Statistics(JsonElement selected,string theme)
    {
        var document=StatisticsDocument(selected,theme);
        document.Measure(new Size(900,double.PositiveInfinity));document.Arrange(new Rect(document.DesiredSize));document.UpdateLayout();return Capture(document);
    }
    internal static StackPanel StatisticsDocument(JsonElement selected,string theme)
    {
        var view=selected.Get("view");var document=new StackPanel{Width=900,Background=Theme.Resource("Card")};
        string category=view.Get("config").Text("category");
        bool damage=category is not ("healing" or "shield");
        bool people = theme == Theme.People;
        bool babel = theme == Theme.Babel;
        ImageSource? emblem = theme switch
        {
            Theme.People => new DrawingImage((Drawing)Application.Current.FindResource("ReunionFlag")),
            Theme.Babel => new BitmapImage(new Uri("pack://application:,,,/Assets/LoneTrail/arkdps-icon.png")),
            _ => null,
        };
        document.SetResourceReference(System.Windows.Documents.TextElement.FontFamilyProperty,"InterfaceFont");
        var header = new DockPanel
        {
            Background = Theme.Resource(babel ? "BabelPaper" : people ? "Inset" : "Console"),
            LastChildFill = true
        };
        if (emblem is not null)
        {
            var artwork = new Image
            {
                Source = emblem,
                Width = 86, Height = 66, Stretch = Stretch.Uniform, Margin = new Thickness(24, 8, 0, 8)
            };
            DockPanel.SetDock(artwork, Dock.Left);
            header.Children.Add(artwork);
        }
        var heading = new StackPanel();
        if (babel)
        {
            var brand = Inspector.Text("BABEL / ArkDPS", 12, true, "BabelPaperAccent", new Thickness(24, 16, 24, 0));
            brand.SetResourceReference(TextBlock.FontFamilyProperty, "DataFont");
            heading.Children.Add(brand);
        }
        string headline = babel ? view.Text("title") : "ArkDPS / "+view.Text("title");
        var title = Inspector.Text(headline, babel ? 32 : 26, true, babel ? "BabelPaperInk" : people ? "Ink" : "ConsoleInk",
            new Thickness(24, babel ? 4 : 22, 24, babel ? 5 : 12));
        if (emblem is not null) title.SetResourceReference(TextBlock.FontFamilyProperty, "HeadingFont");
        heading.Children.Add(title);
        heading.Children.Add(Inspector.Text(string.Join(" · ",selected.Get("labels").Items().Select(x=>x.Text())),12,false,
            babel ? "BabelPaperMuted" : people ? "Muted" : "ConsoleMuted",new Thickness(24,0,24,18)));
        header.Children.Add(heading);
        document.Children.Add(new Border
        {
            Child = header,
            BorderThickness = new Thickness(0, 0, 0, babel ? 1 : people ? 3 : 0),
            BorderBrush = Theme.Resource(babel ? "BabelPaperRule" : "Accent")
        });
        var entries=view.Get("entries").Items().ToArray();
        bool settled=view.Get("details_by_owner").EnumerateObject().Any(owner=>owner.Value.Get("settled_damage").ValueKind==JsonValueKind.Object);
        bool stripes=entries.Any(entry=>entry.Get("segments").Items().Any(segment=>segment.Number("overkill_ratio")>0));
        string damageNote=settled ? "有效伤害按实际扣血与扣盾统计 · 过量按结算证据统计"
            : "有效伤害 = 总伤害 − 过量伤害 · 过量来自事件派生";
        string metricNote=category switch
        {
            "healing" => "治疗量与 HPS 按所选口径显示 · 未知为 —",
            "shield" => "护盾仅统计实际吸收 · 未知为 —",
            _ => damageNote+(stripes ? " · 斜纹 = 过量伤害" : "")+" · 护盾仅实际吸收 · 未知为 —",
        };
        document.Children.Add(Inspector.Text(metricNote,12,false,"Muted",new Thickness(24,18,24,4)));
        string rateLabel=view.Text("rate_label");
        string rateDescription=rateLabel.Length==0 ? "" : " / "+rateLabel+(category=="healing" ? " HPS" : "速率");
        document.Children.Add(Inspector.Text(view.Text("metric_label")+rateDescription+" · 原始值排序",12,false,"Muted",new Thickness(24,0,24,14)));
        int rankNumber = 0;
        foreach(var entry in entries)
        {
            var item = new RowItem { Entry = entry };
            item.SetRank(++rankNumber);
            string surface = people && item.Rank % 2 == 0 ? "ConsoleCard" : "Console";
            var row = new Grid { MinHeight = 72, Background = Theme.Resource(surface) };
            row.ColumnDefinitions.Add(new() { Width = new GridLength(babel ? 90 : 66) });
            row.ColumnDefinitions.Add(new() { Width = new GridLength(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new() { Width = new GridLength(280) });
            var portrait = new Grid { Width=40, Height=40, Margin=new Thickness(10,8,10,16),
                Background=Theme.Resource("ConsoleCard") };
            if (item.Portrait is { } bitmap)
                portrait.Children.Add(new Image { Source=bitmap, Opacity=item.PortraitOpacity });
            else
            {
                var initial = Inspector.Text(item.Initial, 16, true, "ConsoleInk");
                initial.HorizontalAlignment = HorizontalAlignment.Center;
                initial.VerticalAlignment = VerticalAlignment.Center;
                portrait.Children.Add(initial);
            }
            if (babel)
            {
                var identity = new StackPanel { Orientation = Orientation.Horizontal };
                var rank = Inspector.Text(item.Rank.ToString(System.Globalization.CultureInfo.InvariantCulture),
                    13, false, "ConsoleMuted");
                System.Windows.Automation.AutomationProperties.SetAutomationId(rank,"ExportRank");
                rank.SetResourceReference(TextBlock.FontFamilyProperty, "DataFont");
                rank.Width = 28;
                rank.TextAlignment = TextAlignment.Center;
                rank.VerticalAlignment = VerticalAlignment.Center;
                identity.Children.Add(rank);
                identity.Children.Add(portrait);
                row.Children.Add(identity);
            }
            else row.Children.Add(portrait);
            var text=new StackPanel{Margin=new Thickness(0,9,12,16)};text.Children.Add(Inspector.Text(item.Name,16,true,"ConsoleInk"));text.Children.Add(Inspector.Text(item.Presence,11,false,"ConsoleMuted"));Grid.SetColumn(text,1);row.Children.Add(text);
            if(item.CoverageDescription is { Length:>0 } coverage)
                text.Children.Add(Inspector.Text(coverage,11,false,"ConsoleMuted"));
            var values=new StackPanel{Margin=new Thickness(0,8,12,16),HorizontalAlignment=HorizontalAlignment.Right};
            var exact=Inspector.Text(Json.UiText(entry.Text("exact_value")),18,true,"ConsoleInk");exact.SetResourceReference(TextBlock.FontFamilyProperty,"DisplayFont");exact.TextWrapping=TextWrapping.NoWrap;exact.TextAlignment=TextAlignment.Right;
            var secondary=Inspector.Text(item.Share+(item.Rate.Length>0 ? "   "+item.Rate : ""),12,false,"ConsoleMuted");secondary.TextAlignment=TextAlignment.Right;
            values.Children.Add(exact);values.Children.Add(secondary);
            if(damage)
            {
                var overkill=Inspector.Text(OverkillText(view.Get("details_by_owner").Get(entry.Text("owner_id"))),11,false,"ConsoleMuted");overkill.TextAlignment=TextAlignment.Right;
                values.Children.Add(overkill);
            }
            Grid.SetColumn(values,2);row.Children.Add(values);
            var bar=new ContributionBar{Data=entry,MetricCategory=view.Get("config").Text("category"),Height=8,VerticalAlignment=VerticalAlignment.Bottom,Margin=new Thickness(0,0,12,9)};Grid.SetColumn(bar,1);Grid.SetColumnSpan(bar,2);row.Children.Add(bar);
            document.Children.Add(new Border
            {
                Child = row,
                Margin = new Thickness(24, 0, 24, 0),
                BorderBrush = Theme.Resource(babel ? "ConsoleLine" : "ReferenceRankLeader"),
                BorderThickness = babel ? new Thickness(0, 0, 0, 1)
                    : new Thickness(people && item.Rank == 1 ? 3 : 0, 0, 0, 0)
            });
        }
        if(!view.Get("entries").Items().Any())document.Children.Add(Inspector.Text(view.Text("empty_text"),16,false,"Muted",new Thickness(24,20,24,20)));
        string damageLegend = theme switch
        {
            Theme.People => "物理红 / 法术橙 / 元素金 / 真实紫",
            Theme.Babel => "物理红 / 法术蓝 / 元素紫 / 真实浅灰",
            _ => "物理红 / 法术蓝 / 元素紫 / 真实白",
        };
        if(damage)
            document.Children.Add(Inspector.Text("分型："+damageLegend+"；精确构成见原始 JSON。",11,false,"Muted",new Thickness(24,16,24,4)));
        document.Children.Add(Inspector.Text(SharePresentation.From(view).Description,12,false,"Muted",new Thickness(24,0,24,5)));
        document.Children.Add(Inspector.Text("事件："+selected.Text("event_status")+" · "+selected.Text("event_error"),11,false,"Muted",new Thickness(24,0,24,4)));
        document.Children.Add(Inspector.Text("冻结战绩 "+selected.Text("battle_id")+" · "+theme+" · 完整排行（非可见区域截图）",10,false,"Muted",new Thickness(24,0,24,22)));
        return document;
    }
}
