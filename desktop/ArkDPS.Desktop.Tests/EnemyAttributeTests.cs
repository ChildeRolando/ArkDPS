using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using ArkDPS.Desktop;

internal static class EnemyAttributeTests
{
    private static int assertions;
    private static void Check(bool value,string message)
    {
        if(!value) throw new InvalidOperationException(message);
        assertions++;
    }
    private static JsonElement Row(string extra) => JsonSerializer.Deserialize<JsonElement>(
        "{\"name\":\"测试敌人\",\"eid\":\"enemy_test\",\"lifecycle\":\"current\","+extra+"}");
    private static IEnumerable<T> Descendants<T>(DependencyObject parent) where T:DependencyObject
    {
        if(parent is T item) yield return item;
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(parent);i++)
            foreach(var child in Descendants<T>(VisualTreeHelper.GetChild(parent,i))) yield return child;
    }
    internal static void Run()
    {
        var small=new EnemyItem(Row("\"hp\":50,\"max_hp\":100,\"hp_known\":true,\"hp_ratio\":0.5,\"atk\":100,\"attack_speed\":100"),"1","");
        var large=new EnemyItem(Row("\"hp\":50000,\"max_hp\":100000,\"hp_known\":true,\"hp_ratio\":0.5,\"attack_speed\":140"),"2","");
        Check(small.HpPercent==50 && large.HpPercent==50,"HP fills must normalize to each enemy, never the strongest enemy");
        Check(small.HpText=="50 / 100" && large.HpText=="50000 / 100000","each health reading must include its own maximum");
        Check(large.AttrsText.Contains("ASPD 140"),"attack speed has an explicit ASPD label");
        int changes=0;
        small.PropertyChanged+=(_,_)=>changes++;
        small.Update(Row("\"hp\":25,\"max_hp\":100,\"hp_known\":true,\"hp_ratio\":0.25,\"atk\":150,\"attack_speed\":80"),"1","");
        Check(changes==1 && small.HpPercent==25 && small.AttrsText.Contains("攻击 150") && small.AttrsText.Contains("ASPD 80"),"same-identity attribute refresh updates the bound row");
        var unknown=new EnemyItem(Row("\"hp\":1234,\"hp_known\":false"),"3","");
        Check(!unknown.HpPercentKnown && unknown.HpPercent==0 && unknown.HpText.Contains("/ —"),"unknown maximum must remain unknown, not 100 percent");
        var unavailable=new EnemyItem(Row("\"hp\":25,\"max_hp\":100,\"hp_known\":true,\"hp_ratio\":0.25,\"max_hp_current_unknown\":true"),"6","");
        Check(!unavailable.HpPercentKnown && unavailable.HpText=="25 / —","explicitly unavailable current MaxHP must suppress a retained denominator");
        var lower=new EnemyItem(Row("\"hp\":900,\"max_hp\":1000,\"max_hp_lower_bound\":1200,\"hp_known\":true,\"hp_ratio\":0.9"),"4","");
        Check(!lower.HpPercentKnown && lower.HpText.Contains("≥ 1200"),"a lower bound must not produce an exact fill");
        var empty=new EnemyItem(Row("\"hp\":0,\"max_hp\":100,\"hp_known\":true,\"hp_ratio\":0"),"5","");
        Check(empty.HpPercentKnown && empty.HpPercent==0 && empty.HealthLabel.Contains("剩余 0%"),"certified zero must remain distinct from unknown HP");
        var source=new MainWindow(); // Resource/template only: no Show, worker, input or game.
        var template=(ListBox)source.FindName("EnemyList");
        string? output=Environment.GetEnvironmentVariable("ARKDPS_ENEMY_ATTRIBUTE_RENDER");
        foreach(string theme in new[]{"lone-trail","lone-trail-modern","people","babel"})
        foreach(int width in new[]{360,720})
        {
            Theme.Apply(theme);
            var list=new StackPanel { Width=width,Background=Theme.Resource("Card") };
            // Instantiate the shipped row template directly, without native
            // window/theme initialization or a ListBox's virtualized viewport.
            foreach(var model in new[]{small,large,unknown,lower,empty})
            {
                var row=(FrameworkElement)template.ItemTemplate.LoadContent();
                row.DataContext=model;
                list.Children.Add(row);
            }
            list.Measure(new Size(width,900));
            list.Arrange(new Rect(0,0,width,900));
            list.UpdateLayout();
            var bars=Descendants<ProgressBar>(list).ToArray();
            Check(bars.Length==5,theme+" all five rows must have health tracks; found "+bars.Length);
            Check(bars.All(bar=>bar.ActualWidth>100 && Math.Abs(bar.ActualWidth-bars[0].ActualWidth)<0.5),theme+" health track maxima must be equally wide");
            Check(bars.All(bar=>AutomationProperties.GetName(bar).Contains("/")),theme+" accessible HP must include the maximum");
            Check(bars.All(bar=>bar.Maximum==100 && bar.Minimum==0),theme+" every track uses its own fixed 0–100 percent range");
            if(!string.IsNullOrWhiteSpace(output))
            {
                Directory.CreateDirectory(output);
                var bitmap=new RenderTargetBitmap(width,900,96,96,PixelFormats.Pbgra32);
                bitmap.Render(list);
                var encoder=new PngBitmapEncoder();
                encoder.Frames.Add(BitmapFrame.Create(bitmap));
                using var file=File.Create(Path.Combine(output,$"enemy-health-{theme}-{width}.png"));
                encoder.Save(file);
            }
            var summary=new LiveTargetSummary();
            summary.Update("attribute-test",JsonSerializer.SerializeToElement(new { rows=new[] {
                new { instance_uid="1",eid="enemy_small",lifecycle="current",hp=25,max_hp=100,hp_known=true,hp_ratio=.25,attack_speed=80 },
                new { instance_uid="2",eid="enemy_large",lifecycle="current",hp=50000,max_hp=100000,hp_known=true,hp_ratio=.5,attack_speed=140 },
                new { instance_uid="3",eid="enemy_full",lifecycle="current",hp=20,max_hp=20,hp_known=true,hp_ratio=1.0,attack_speed=100 },
            }}),"playing");
            summary.Measure(new Size(width,600));
            summary.Arrange(new Rect(0,0,width,600));
            summary.UpdateLayout();
            var summaryBars=Descendants<ProgressBar>(summary).ToArray();
            Check(summaryBars.Length==3 && summaryBars.All(bar=>Math.Abs(bar.ActualWidth-summaryBars[0].ActualWidth)<.5),theme+" live-card HP tracks must have equal maxima");
            Check(summaryBars.Select(bar=>bar.Value).Order().SequenceEqual(new[]{25d,50d,100d}),theme+" live-card fill uses each instance's HP fraction");
            Check(Descendants<TextBlock>(summary).Count(label=>label.Text=="ASPD")==3,theme+" all live cards expose ASPD");
            if(!string.IsNullOrWhiteSpace(output))
            {
                var bitmap=new RenderTargetBitmap(width,600,96,96,PixelFormats.Pbgra32);
                bitmap.Render(summary);
                var encoder=new PngBitmapEncoder();
                encoder.Frames.Add(BitmapFrame.Create(bitmap));
                using var file=File.Create(Path.Combine(output,$"enemy-live-{theme}-{width}.png"));
                encoder.Save(file);
            }
            var pin=Descendants<System.Windows.Controls.Primitives.ToggleButton>(summary)
                .Single(button=>AutomationProperties.GetAutomationId(button)=="LockLiveEnemy");
            pin.IsChecked=true;
            using var failedMax=JsonDocument.Parse("""
                {"rows":[{"instance_uid":"2","eid":"enemy_large","lifecycle":"current",
                 "hp":40000,"hp_known":false,"max_hp_current_unknown":true}]}
                """);
            summary.Update("attribute-test",failedMax.RootElement,"playing");
            Check(Descendants<TextBlock>(summary).Any(label=>label.Text=="40000 / —"),theme+" pinned cards must not resurrect a failed current MaxHP read");
        }
        source.Close();
        Console.WriteLine($"PASS_ENEMY_ATTRIBUTES {assertions} assertions (synthetic attributes, equal-width HP, offscreen four themes; no input/game)");
    }
}
