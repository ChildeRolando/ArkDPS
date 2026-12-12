using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using ArkDPS.Desktop;

internal static class GameAssetPackageTests
{
    // A fresh test process models the restart boundary; no application or input is launched.
    internal static void Run(string path)
    {
        using var request = JsonDocument.Parse(File.ReadAllBytes(path));
        var value = request.RootElement;
        string destination = value.GetProperty("destination").GetString()!;
        string staged = destination + ".delta";
        if (!ReleaseVersion.TryParse(value.GetProperty("version").GetString(), out var version))
            throw new InvalidOperationException("Invalid fixture version");
        UpdatePackage.Extract(value.GetProperty("layered").GetString()!, staged, CancellationToken.None);
        bool reused = UpdatePackage.TryRestoreSharedLayer(staged,
            value.GetProperty("donor").GetString(), version, CancellationToken.None);
        if (reused != value.GetProperty("reuse").GetBoolean())
            throw new InvalidOperationException("The updater reused assets without matching target hashes");
        if (reused) Directory.Move(staged, destination);
        else UpdatePackage.Extract(value.GetProperty("full").GetString()!, destination, CancellationToken.None);
        UpdatePackage.VerifyDirectory(destination, version);
        string collector = Path.Combine(destination, "collector");
        if (GameAssetPortraits.Pin(collector) != "assets/game-assets.json")
            throw new InvalidOperationException("WPF did not pin the selected canonical snapshot");
        var hello = value.GetProperty("hello");
        using var release = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(destination, "metadata/release.json")));
        if (hello.GetProperty("version").GetString() !=
            release.RootElement.GetProperty("game_assets").GetProperty("version").GetString())
            throw new InvalidOperationException("Python and WPF fixture versions differ");
        GameAssetPortraits.Bind(hello);
        if (GameAssetPortraits.Get(value.GetProperty("id").GetString()!, false) is not BitmapSource image ||
            image.PixelWidth != 1 || image.PixelHeight != 1)
            throw new InvalidOperationException("WPF failed to resolve the target portrait cell");
        var bitmap = new FormatConvertedBitmap(image, PixelFormats.Bgra32, null, 0);
        byte[] pixel = new byte[4];
        bitmap.CopyPixels(pixel, 4, 0);
        if (!pixel.SequenceEqual(value.GetProperty("pixel").EnumerateArray().Select(item => item.GetByte())))
            throw new InvalidOperationException("WPF mixed an old atlas with the target coordinates");
        System.Reflection.Assembly.SetEntryAssembly(null);
        Application.ResourceAssembly = typeof(App).Assembly;
        var application = new App();
        application.InitializeComponent(); // Resources only; never Run/Show/OnStartup.
        Theme.Apply("lone-trail");
        var history = value.GetProperty("history");
        var document = Screenshot.StatisticsDocument(history, "lone-trail");
        string text = string.Join("|", Descendants(document).OfType<TextBlock>().Select(item => item.Text));
        if (!text.Contains(value.GetProperty("name").GetString()!) ||
            !text.Contains(value.GetProperty("stage").GetString()!))
            throw new InvalidOperationException("PNG projection did not use the selected names and stage");
        File.WriteAllBytes(destination + ".png", Screenshot.Statistics(history, "lone-trail"));
        if (Application.Current.Windows.Count != 0)
            throw new InvalidOperationException("Package acceptance opened a window");
        Console.WriteLine($"package assets PASS: reused={reused}, version={hello.GetProperty("version").GetString()}");
    }

    private static System.Collections.Generic.IEnumerable<DependencyObject> Descendants(DependencyObject root)
    {
        yield return root;
        foreach (var child in LogicalTreeHelper.GetChildren(root).OfType<DependencyObject>())
            foreach (var item in Descendants(child)) yield return item;
    }
}
