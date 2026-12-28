using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;

namespace ArkDPS.Desktop;

// Search for launcher installations, not game builds. The game might be installed elsewhere.
internal static class NativeLauncherDiscovery
{
    private const int NameDepth = 2;
    private const int LauncherDepth = 2;
    private static readonly EnumerationOptions Options = new()
    {
        AttributesToSkip = FileAttributes.ReparsePoint,
        IgnoreInaccessible = true
    };

    internal static IReadOnlyList<string> FindInstalled(CancellationToken stop)
    {
        var defaults = new[]
        {
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)
        };
        return Find(defaults, LocalDrives(stop), stop);
    }

    private static IEnumerable<string> LocalDrives(CancellationToken stop)
    {
        DriveInfo[] drives;
        try { drives = DriveInfo.GetDrives(); }
        catch (IOException) { yield break; }
        foreach (var drive in drives)
        {
            stop.ThrowIfCancellationRequested();
            if (drive.DriveType is DriveType.Fixed or DriveType.Removable && drive.IsReady)
                yield return drive.Name;
        }
    }

    internal static IReadOnlyList<string> Find(IEnumerable<string> defaultRoots,
        IEnumerable<string> driveRoots, CancellationToken stop = default)
    {
        stop.ThrowIfCancellationRequested();
        var found = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string root in defaultRoots.Concat(driveRoots).Where(Path.IsPathFullyQualified)
                     .Select(Path.TrimEndingDirectorySeparator).Distinct(StringComparer.OrdinalIgnoreCase))
            Scan(root, NameDepth, -1);
        return found.ToArray();

        void Scan(string folder, int nameLevels, int launcherLevels)
        {
            stop.ThrowIfCancellationRequested();
            if (nameLevels >= 0)
            {
                string name = Path.GetFileName(folder);
                if (name.Contains("Hypergryph", StringComparison.OrdinalIgnoreCase) ||
                    name.Contains("Arknights", StringComparison.OrdinalIgnoreCase))
                    launcherLevels = LauncherDepth;
            }
            if (launcherLevels >= 0 && File.Exists(Path.Combine(folder, "Launcher.exe")))
            {
                found.Add(folder);
                // The launcher also ships a second Launcher.exe in its versioned subfolder.
                return;
            }
            if (nameLevels <= 0 && launcherLevels <= 0) return;
            try
            {
                foreach (string child in Directory.EnumerateDirectories(folder, "*", Options))
                    Scan(child, nameLevels - 1, launcherLevels - 1);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                // A missing default folder or a disconnected drive need not abort the other roots.
            }
        }
    }
}
