using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

internal static class UpdatePackage
{
    internal const int Protocol = 1;
    private const int MaximumFiles = 10000;
    private const long MaximumExpandedSize = 750L * 1024 * 1024;
    private const long MaximumManifestSize = 4L * 1024 * 1024;
    private const string Manifest = "metadata/release.json";
    private const string Worker = "collector/desktop_bridge.py";
    private const string Executable = "ArkDPS.Desktop.exe";
    private const string PrivateRuntime = "collector/dotnet/";
    private static readonly Regex WindowsFramework = new(@"\Anet[0-9]+\.[0-9]+-windows(?:[0-9]+(?:\.[0-9]+){0,3})?\z");
    private static readonly Regex RuntimeVersion = new(@"\A[0-9]+\.[0-9]+\.[0-9]+\z");
    private static readonly string[] RequiredFiles =
        [Executable, "README.txt", Worker, "python/python.exe", "licenses/LICENSE"];
    private static readonly HashSet<string> Devices = new(StringComparer.OrdinalIgnoreCase)
    {
        "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$",
        "COM0", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT0", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
        "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³",
    };

    internal static string BundleDirectory(string portableRoot, ReleaseUpdate update)
    {
        if (!update.CanDownload)
            throw new InvalidDataException("GitHub 未提供更新包的有效大小和 SHA-256。");
        string versions = VersionsDirectory(portableRoot);
        string bundle = Path.Combine(versions, $"{update.Version}-{update.Sha256![..16].ToLowerInvariant()}");
        RequirePlainDirectoryIfPresent(bundle);
        return bundle;
    }

    internal static bool IsSha256Prefix(string prefix) => prefix.Length == 16 && prefix.All(Uri.IsHexDigit);

    internal static string ReceiptContents(ReleaseUpdate release, string manifestHash) =>
        release.Sha256!.ToLowerInvariant() + "\n" + manifestHash + "\n";

    internal static void VerifyStaged(ReleaseUpdate release, string bundle, CancellationToken token = default,
        string? sourceFingerprint = null)
    {
        if (sourceFingerprint != null)
            VerifyStagedSource(bundle, sourceFingerprint);
        VerifyReceipt(release, bundle, VerifyDirectory(bundle, release.Version, token));
    }

    internal static void VerifyStagedSource(string bundle, string? sourceFingerprint)
    {
        string source = bundle + ".source";
        RequirePlainFileIfPresent(source);
        if (sourceFingerprint == null || !ReleaseUpdate.IsSha256(sourceFingerprint) || !File.Exists(source) ||
            new FileInfo(source).Length != sourceFingerprint.Length || File.ReadAllText(source) != sourceFingerprint)
            throw new InvalidDataException("本地候选属于不同的发行资产。");
    }

    internal static void VerifyStagedLaunch(ReleaseUpdate release, string bundle) =>
        VerifyReceipt(release, bundle, VerifyDirectory(bundle, release.Version, default, verifyPayload: false));

    internal static async Task<ReleaseNotesResult> ReadVerifiedReleaseNotes(ReleaseUpdate update, string bundle,
        CancellationToken token)
    {
        try
        {
            byte[] manifest = ReadManifest(bundle);
            VerifyReceipt(update, bundle, Convert.ToHexStringLower(SHA256.HashData(manifest)));
            using var document = JsonDocument.Parse(manifest);
            string expected = document.RootElement.Get("files").Text(ReleaseNotes.PackagePath);
            return await ReadReleaseNotes(update, bundle, expected, token).ConfigureAwait(false);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidDataException)
        {
            token.ThrowIfCancellationRequested();
        }
        return new(null, null, "无法读取或核实包内更新说明，区间内可能缺少内容。");
    }

    // Both staged previews and ready installed bundles use the same bounded, optional body reader.
    internal static async Task<ReleaseNotesResult> ReadReleaseNotes(ReleaseUpdate update, string bundle,
        string expected, CancellationToken token)
    {
        try
        {
            if (!ReleaseUpdate.IsSha256(expected))
                return new(null, null, "已校验的更新包未包含更新说明，区间内可能缺少内容。");
            string path = PackagePath(bundle, ReleaseNotes.PackagePath);
            RequirePlainDirectoryIfPresent(Path.GetDirectoryName(path)!);
            RequirePlainFileIfPresent(path);
            await using var stream = File.OpenRead(path);
            var bytes = await ReleaseNotes.ReadBounded(stream, ReleaseNotes.MaximumBytes, token).ConfigureAwait(false);
            if (string.Equals(Convert.ToHexStringLower(SHA256.HashData(bytes)), expected, StringComparison.OrdinalIgnoreCase))
                return ReleaseNotes.Parse(bytes, update, token);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidDataException)
        {
            token.ThrowIfCancellationRequested();
        }
        return new(null, null, "无法读取或核实包内更新说明，区间内可能缺少内容。");
    }

    private static void VerifyReceipt(ReleaseUpdate release, string bundle, string manifestHash)
    {
        string receipt = bundle + ".receipt";
        RequirePlainFileIfPresent(receipt);
        string expected = ReceiptContents(release, manifestHash);
        if (!File.Exists(receipt) || new FileInfo(receipt).Length != expected.Length || File.ReadAllText(receipt) != expected)
            throw new InvalidDataException("更新目录与发布包校验记录不一致。");
    }

    internal static void CreateVersionsDirectory(string portableRoot) =>
        Directory.CreateDirectory(VersionsDirectory(portableRoot));

    private static string VersionsDirectory(string portableRoot)
    {
        string root = Path.GetFullPath(portableRoot);
        RequirePlainDirectoryIfPresent(root);
        if (!Directory.Exists(root))
            throw new DirectoryNotFoundException("ArkDPS 便携包目录不存在。");
        string updater = Path.Combine(root, ".arkdps-update");
        RequirePlainDirectoryIfPresent(updater);
        string versions = Path.Combine(updater, "versions");
        RequirePlainDirectoryIfPresent(versions);
        return versions;
    }

    internal static void RequirePlainFileIfPresent(string path) => RequirePlainPathIfPresent(path, directory: false);

    private static void RequirePlainDirectoryIfPresent(string path) => RequirePlainPathIfPresent(path, directory: true);

    private static bool RequirePlainPathIfPresent(string path, bool directory)
    {
        FileAttributes attributes;
        try { attributes = File.GetAttributes(path); }
        catch (FileNotFoundException) { return false; }
        catch (DirectoryNotFoundException) { return false; }
        if (IsSpecial(attributes) || attributes.HasFlag(FileAttributes.Directory) != directory)
            throw new InvalidDataException("更新目录包含不安全的文件或目录。");
        return true;
    }

    private static bool IsSpecial(FileAttributes attributes) =>
        (attributes & (FileAttributes.ReparsePoint | FileAttributes.Device)) != 0;

    internal static void Extract(string archivePath, string destination, CancellationToken token)
    {
        using var archive = ZipFile.OpenRead(archivePath);
        if (archive.Entries.Count is 0 or > MaximumFiles)
            throw new InvalidDataException("更新包文件数量无效。");

        var fileNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var directories = new HashSet<string>(StringComparer.Ordinal);
        long expanded = 0;
        foreach (var entry in archive.Entries)
        {
            token.ThrowIfCancellationRequested();
            string path = ArchivePath(entry);
            expanded = CheckSize(path, entry.Length, expanded);
            if (!fileNames.Add(path))
                throw new InvalidDataException("更新包包含重复的文件路径。");
            AddParentDirectories(path, directories);
        }
        if (directories.Count != directories.Distinct(StringComparer.OrdinalIgnoreCase).Count() ||
            fileNames.Overlaps(directories))
            throw new InvalidDataException("更新包包含冲突的文件路径。");

        Directory.CreateDirectory(destination);
        byte[] buffer = new byte[128 * 1024];
        foreach (var entry in archive.Entries)
        {
            token.ThrowIfCancellationRequested();
            string target = Path.Combine(destination, entry.FullName["ArkDPS/".Length..]);
            Directory.CreateDirectory(Path.GetDirectoryName(target)!);
            using var input = entry.Open();
            using var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            long written = 0;
            while (true)
            {
                token.ThrowIfCancellationRequested();
                int read = input.Read(buffer);
                if (read == 0) break;
                written += read;
                if (written > entry.Length)
                    throw new InvalidDataException("更新包解压大小超过声明。");
                output.Write(buffer, 0, read);
            }
            if (written != entry.Length)
                throw new InvalidDataException("更新包解压大小与声明不一致。");
        }
    }

    private static string ArchivePath(ZipArchiveEntry entry)
    {
        // The portable builder emits file entries only, under the single ArkDPS root.
        int unixType = (entry.ExternalAttributes >> 16) & 0xf000;
        var attributes = (FileAttributes)(entry.ExternalAttributes & 0xffff);
        if (unixType is not (0 or 0x8000) || IsSpecial(attributes) || attributes.HasFlag(FileAttributes.Directory) ||
            !entry.FullName.StartsWith("ArkDPS/", StringComparison.Ordinal))
            throw new InvalidDataException("更新包包含不安全的文件或目录。");
        string path = entry.FullName["ArkDPS/".Length..];
        CheckPortablePath(path);
        return path;
    }

    internal static bool TryRestoreSharedLayer(string extracted, string? installed, ReleaseVersion version,
        CancellationToken token)
    {
        byte[] manifestBytes = ReadManifest(extracted);
        using var document = JsonDocument.Parse(manifestBytes);
        JsonElement root = document.RootElement;
        JsonElement declared = root.Get("update_shared_paths");
        if (declared.ValueKind != JsonValueKind.Array || declared.GetArrayLength() == 0 ||
            root.Text("update_executable") != Executable)
            throw new InvalidDataException("更新包清单缺少共享层声明。");
        var appFiles = ReadManifestFiles(root, version, token, out _);
        var sharedFiles = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var path in declared.EnumerateArray())
        {
            token.ThrowIfCancellationRequested();
            if (path.ValueKind != JsonValueKind.String || path.GetString() is not { } relative ||
                !IsSharedPath(relative) || !appFiles.Remove(relative, out string? hash))
                throw new InvalidDataException("更新包清单包含无效的共享层路径。");
            sharedFiles.Add(relative, hash);
        }

        // Validate the downloaded layer before attempting a fallback for the local donation.
        long expanded = VerifyBundleFiles(extracted, appFiles, manifestBytes.LongLength, token);
        if (installed == null) return false;
        try
        {
            var donorDirectories = CheckBundleRoot(installed);
            foreach (var (relative, hash) in sharedFiles)
            {
                token.ThrowIfCancellationRequested();
                string origin = PackagePath(installed, relative);
                RequirePlainParents(origin, donorDirectories);
                RequirePlainFileIfPresent(origin);
                using var stream = File.OpenRead(origin);
                expanded = CheckSize(relative, stream.Length, expanded);
                RequireHash(stream, hash);
                string target = PackagePath(extracted, relative);
                Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                File.Copy(origin, target);
            }
        }
        catch (Exception error) when (error is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            token.ThrowIfCancellationRequested();
            return false;
        }
        return true;
    }

    // Match the packager's shared roots. Third-party Python modules in python/
    // are runtime files; collector worker and probe code stay in the update ZIP.
    private static bool IsSharedPath(string relative) =>
        relative.StartsWith("python/", StringComparison.Ordinal) ||
        relative.StartsWith(PrivateRuntime, StringComparison.Ordinal) ||
        relative.StartsWith("collector/assets/", StringComparison.Ordinal) ||
        relative.StartsWith("collector/vendor/frida/", StringComparison.Ordinal) ||
        relative.StartsWith("collector/frida-server/", StringComparison.Ordinal) ||
        relative == "licenses/frida-server-COPYING.txt";

    private static void CheckPortablePath(string path)
    {
        string[] segments = path.Split('/');
        if (path.Length > 500 || segments.Length > 24 ||
            segments.Any(segment => segment.Length is 0 or > 255 || segment.EndsWith('.') || segment.EndsWith(' ') ||
                segment.Any(character => character < 32 || "\\:\"<>|?*".Contains(character)) ||
                Devices.Contains(segment.Split('.')[0].TrimEnd(' '))))
            throw new InvalidDataException("更新包包含无效的 Windows 文件路径。");
        if (path is Executable or "README.txt" or Manifest) return;
        if (segments.Length < 2 || segments[0] is not ("collector" or "python" or "licenses") ||
            segments[0] == "collector" && segments[1].Equals("runtime", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("更新包包含不属于便携载荷的路径。");
    }

    private static long CheckSize(string path, long size, long total)
    {
        if (size < 0 || size > MaximumExpandedSize - total || (path == Manifest && size > MaximumManifestSize))
            throw new InvalidDataException("更新包解压大小超过上限。");
        return total + size;
    }

    internal static string VerifyDirectory(string bundle, ReleaseVersion version, CancellationToken token = default) =>
        VerifyDirectory(bundle, version, token, verifyPayload: true);

    // Installed roots also contain mutable runtime and updater directories. Verify the declared payload only.
    internal static void VerifyInstalledPayload(string bundle, ReleaseVersion version)
    {
        byte[] manifest = ReadManifest(bundle);
        using var document = JsonDocument.Parse(manifest);
        var files = ReadManifestFiles(document.RootElement, version, default, out _);
        var directories = CheckBundleRoot(bundle);
        long expanded = manifest.Length;
        foreach (var (relative, hash) in files)
        {
            string path = PackagePath(bundle, relative);
            RequirePlainParents(path, directories);
            RequirePlainFileIfPresent(path);
            using var stream = File.OpenRead(path);
            expanded = CheckSize(relative, stream.Length, expanded);
            RequireHash(stream, hash);
        }
    }

    private static string VerifyDirectory(string bundle, ReleaseVersion version, CancellationToken token, bool verifyPayload)
    {
        byte[] manifestBytes = ReadManifest(bundle);
        using var document = JsonDocument.Parse(manifestBytes);
        var expectedFiles = ReadManifestFiles(document.RootElement, version, token, out var bootstrapFiles);
        if (verifyPayload)
        {
            VerifyBundleFiles(bundle, expectedFiles, manifestBytes.LongLength, token);
        }
        else
        {
            RequireRuntimeFile(bundle, Worker);
            RequireRuntimeFile(bundle, "python/python.exe");
            string executable = Path.Combine(bundle, Executable);
            RequirePlainFileIfPresent(executable);
            using var stream = File.OpenRead(executable);
            CheckSize(Executable, stream.Length, manifestBytes.LongLength);
            RequireHash(stream, expectedFiles[Executable]);
            if (bootstrapFiles != null)
                VerifyPrivateRuntimeLaunch(bundle, expectedFiles, bootstrapFiles);
        }
        return Convert.ToHexStringLower(SHA256.HashData(manifestBytes));
    }

    private static byte[] ReadManifest(string bundle)
    {
        RequirePlainDirectoryIfPresent(bundle);
        string manifestPath = Path.Combine(bundle, Manifest);
        RequirePlainDirectoryIfPresent(Path.GetDirectoryName(manifestPath)!);
        RequirePlainFileIfPresent(manifestPath);
        CheckSize(Manifest, new FileInfo(manifestPath).Length, 0);
        return File.ReadAllBytes(manifestPath);
    }

    private static Dictionary<string, string> ReadManifestFiles(JsonElement root, ReleaseVersion version,
        CancellationToken token, out string[]? bootstrapFiles)
    {
        if (ReadInteger(root, "update_protocol") != Protocol)
            throw new UpdateRequiresManualDownloadException("此版本需要从发行页手动下载。");
        if (ReadInteger(root, "format") != 2 || ReadInteger(root, "protocol") <= 0 ||
            !WindowsFramework.IsMatch(root.Text("target_framework")) ||
            root.Get("frida").ValueKind != JsonValueKind.String || string.IsNullOrWhiteSpace(root.Text("frida")) ||
            root.Text("version") != version.ToString() || root.Get("files").ValueKind != JsonValueKind.Object)
            throw new InvalidDataException("更新包清单与当前便携包格式或目标版本不一致。");

        var expectedFiles = new Dictionary<string, string>(StringComparer.Ordinal);
        var fileNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { Manifest };
        foreach (var file in root.Get("files").EnumerateObject())
        {
            token.ThrowIfCancellationRequested();
            CheckPortablePath(file.Name);
            if (expectedFiles.Count >= MaximumFiles - 1 || !fileNames.Add(file.Name) ||
                file.Value.ValueKind != JsonValueKind.String || !ReleaseUpdate.IsSha256(file.Value.GetString()!))
                throw new InvalidDataException("更新包清单包含重复路径或无效的文件摘要。");
            expectedFiles.Add(file.Name, file.Value.GetString()!);
        }
        if (RequiredFiles.Any(file => !expectedFiles.ContainsKey(file)) ||
            !string.Equals(expectedFiles[Worker], root.Text("collector_sha256"), StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("更新包缺少必需文件或采集器摘要不一致。");

        bootstrapFiles = PrivateRuntimeBootstrapFiles(root);
        if (bootstrapFiles != null && bootstrapFiles.Any(file => !expectedFiles.ContainsKey(file)))
            throw new InvalidDataException("更新包缺少内置 .NET 运行时的启动文件。");
        return expectedFiles;
    }

    private static string[]? PrivateRuntimeBootstrapFiles(JsonElement root)
    {
        JsonElement runtime = root.Get("dotnet_runtime_version");
        if (runtime.ValueKind == JsonValueKind.Undefined) return null;
        if (runtime.ValueKind != JsonValueKind.String || runtime.GetString() is not { } version ||
            !RuntimeVersion.IsMatch(version))
            throw new InvalidDataException("更新包的内置 .NET 运行时版本无效。");

        string core = PrivateRuntime + $"shared/Microsoft.NETCore.App/{version}/";
        string wpf = PrivateRuntime + $"shared/Microsoft.WindowsDesktop.App/{version}/";
        return
        [
            PrivateRuntime + $"host/fxr/{version}/hostfxr.dll",
            core + "hostpolicy.dll",
            core + "coreclr.dll",
            core + "System.Private.CoreLib.dll",
            core + "Microsoft.NETCore.App.deps.json",
            core + "Microsoft.NETCore.App.runtimeconfig.json",
            wpf + "PresentationFramework.dll",
            wpf + "Microsoft.WindowsDesktop.App.deps.json",
            wpf + "Microsoft.WindowsDesktop.App.runtimeconfig.json",
        ];
    }

    private static void VerifyPrivateRuntimeLaunch(string bundle, Dictionary<string, string> expectedFiles,
        string[] bootstrapFiles)
    {
        var bootstrap = bootstrapFiles.ToHashSet(StringComparer.Ordinal);
        var directories = CheckBundleRoot(bundle);
        foreach (var (relative, hash) in expectedFiles)
        {
            if (!relative.StartsWith(PrivateRuntime, StringComparison.Ordinal)) continue;
            string path = PackagePath(bundle, relative);
            RequirePlainParents(path, directories);
            if (!RequirePlainPathIfPresent(path, directory: false))
                throw new FileNotFoundException("更新包缺少内置 .NET 运行时文件。", path);
            if (bootstrap.Contains(relative))
            {
                using var stream = File.OpenRead(path);
                CheckSize(relative, stream.Length, 0);
                RequireHash(stream, hash);
            }
        }
    }

    private static string PackagePath(string bundle, string relative) =>
        Path.Combine(bundle, relative.Replace('/', Path.DirectorySeparatorChar));

    private static HashSet<string> CheckBundleRoot(string bundle)
    {
        RequirePlainDirectoryIfPresent(bundle);
        return new HashSet<string>(StringComparer.OrdinalIgnoreCase) { bundle };
    }

    private static void RequirePlainParents(string path, HashSet<string> checkedDirectories)
    {
        for (string? parent = Path.GetDirectoryName(path);
             parent != null && checkedDirectories.Add(parent); parent = Path.GetDirectoryName(parent))
            RequirePlainDirectoryIfPresent(parent);
    }

    private static long VerifyBundleFiles(string bundle, Dictionary<string, string> expectedFiles, long expanded,
        CancellationToken token)
    {
        var expectedDirectories = new HashSet<string>(StringComparer.Ordinal) { "metadata" };
        foreach (string relative in expectedFiles.Keys)
            AddParentDirectories(relative, expectedDirectories);
        VerifyFiles(bundle, bundle, expectedFiles, expectedDirectories, ref expanded, token);
        if (expectedFiles.Count != 0 || expectedDirectories.Count != 0)
            throw new InvalidDataException("更新包缺少清单中列出的文件。");
        return expanded;
    }

    private static int ReadInteger(JsonElement root, string property) =>
        root.Get(property) is { ValueKind: JsonValueKind.Number } value && value.TryGetInt32(out int number) ? number : 0;

    private static void RequireRuntimeFile(string bundle, string relative)
    {
        string path = Path.Combine(bundle, relative);
        RequirePlainDirectoryIfPresent(Path.GetDirectoryName(path)!);
        RequirePlainFileIfPresent(path);
        if (!File.Exists(path))
            throw new FileNotFoundException("更新包缺少运行文件。", path);
    }

    private static void AddParentDirectories(string path, HashSet<string> directories)
    {
        int slash = path.LastIndexOf('/');
        while (slash >= 0)
        {
            directories.Add(path[..slash]);
            slash = path.LastIndexOf('/', slash - 1);
        }
    }

    private static void VerifyFiles(string bundle, string directory, Dictionary<string, string> expectedFiles,
        HashSet<string> expectedDirectories, ref long expanded, CancellationToken token)
    {
        foreach (var item in Directory.EnumerateFileSystemEntries(directory))
        {
            token.ThrowIfCancellationRequested();
            string relative = Path.GetRelativePath(bundle, item).Replace(Path.DirectorySeparatorChar, '/');
            FileAttributes attributes = File.GetAttributes(item);
            if (IsSpecial(attributes))
                throw new InvalidDataException("更新包包含文件链接或不安全的目录。");
            if (attributes.HasFlag(FileAttributes.Directory))
            {
                if (!expectedDirectories.Remove(relative))
                    throw new InvalidDataException("更新包包含清单外的目录。");
                VerifyFiles(bundle, item, expectedFiles, expectedDirectories, ref expanded, token);
            }
            else if (relative != Manifest)
            {
                if (!expectedFiles.Remove(relative, out string? expected))
                    throw new InvalidDataException("更新包包含清单外的文件。");
                using var stream = File.OpenRead(item);
                expanded = CheckSize(relative, stream.Length, expanded);
                RequireHash(stream, expected);
            }
        }
    }

    private static void RequireHash(Stream stream, string expected)
    {
        string actual = Convert.ToHexString(SHA256.HashData(stream));
        if (!string.Equals(actual, expected, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("更新包文件 SHA-256 校验失败。");
    }
}
