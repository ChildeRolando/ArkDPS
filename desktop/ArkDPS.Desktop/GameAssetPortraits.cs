using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace ArkDPS.Desktop;

internal static class GameAssetPortraits
{
    private static readonly Dictionary<string,FileStream> files = new(StringComparer.Ordinal);
    private static readonly Dictionary<string,Cell> portraits = new(StringComparer.Ordinal);
    private static readonly Dictionary<(string Id, bool Gray),ImageSource?> cache = new();
    private static string? manifests;
    private static bool bound;

    // Hold Windows shared-read handles for the desktop lifetime. A replacement
    // worker sees the same startup candidates, including the empty selection.
    internal static string Pin(string root)
    {
        if (manifests is not null) return manifests;
        var candidates = new List<string>();
        foreach (string path in new[] { "assets/game-assets.json", "assets/game-assets.previous.json" })
        {
            var opened = new Dictionary<string,FileStream>(StringComparer.Ordinal);
            try
            {
                var manifest = Open(root, path);
                opened.Add(path, manifest);
                using var doc = JsonDocument.Parse(manifest);
                foreach (var member in doc.RootElement.GetProperty("files").EnumerateObject())
                    if (!files.ContainsKey(member.Name))
                        opened.Add(member.Name, Open(root, member.Name));
                foreach (var member in opened)
                    files.Add(member.Key, member.Value);
                candidates.Add(path);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException
                or InvalidOperationException or KeyNotFoundException or ArgumentException or NotSupportedException)
            {
                foreach (var stream in opened.Values) stream.Dispose();
            }
        }
        return manifests = string.Join(";", candidates);
    }

    private static FileStream Open(string root, string path)
    {
        if (path.Contains(':') || path.Contains('\\') || Array.Exists(path.Split('/'), part => part is "" or "." or ".."))
            throw new IOException("Invalid game asset path.");
        return File.Open(Path.Combine(root, path), FileMode.Open, FileAccess.Read, FileShare.Read);
    }

    // Python selects and validates the complete snapshot. WPF consumes exactly
    // its atlas descriptors and builds a renderer cache for this process only.
    internal static void Bind(JsonElement snapshot)
    {
        if (bound) return;
        foreach (var descriptor in snapshot.Get("atlases").Items())
        {
            var index = files[descriptor.Text("manifest")];
            index.Position = 0;
            using var doc = JsonDocument.Parse(index);
            var metadata = doc.RootElement;
            var normal = files[descriptor.Text("normal")];
            var muted = files[descriptor.Text("muted")];
            var atlas = new Atlas(new(() => Load(normal)), new(() => Load(muted)));
            int cell = metadata.GetProperty("cell_size").GetInt32();
            int columns = metadata.GetProperty("columns").GetInt32();
            foreach (var member in metadata.GetProperty("portraits").EnumerateObject())
            {
                int position = member.Value.GetProperty("index").GetInt32();
                portraits.Add(member.Name, new Cell(atlas, new Int32Rect(
                    position % columns * cell, position / columns * cell, cell, cell)));
            }
        }
        bound = true;
    }

    internal static ImageSource? Get(string id, bool gray)
    {
        if (!portraits.TryGetValue(id, out var cell)) return null;
        if (!cache.TryGetValue((id, gray), out var image))
        {
            if ((gray ? cell.Atlas.Muted : cell.Atlas.Normal).Value is { } bitmap)
            {
                image = new CroppedBitmap(bitmap, cell.Bounds);
                image.Freeze();
            }
            cache.Add((id, gray), image);
        }
        return image;
    }

    private static BitmapImage? Load(FileStream stream)
    {
        try
        {
            stream.Position = 0;
            var bitmap = new BitmapImage();
            bitmap.BeginInit();
            bitmap.CacheOption = BitmapCacheOption.OnLoad;
            bitmap.StreamSource = stream;
            bitmap.EndInit();
            bitmap.Freeze();
            return bitmap;
        }
        catch (Exception ex) when (ex is IOException or NotSupportedException or FileFormatException)
        {
            return null;
        }
    }

    private sealed record Atlas(Lazy<BitmapImage?> Normal, Lazy<BitmapImage?> Muted);
    private sealed record Cell(Atlas Atlas, Int32Rect Bounds);
}
