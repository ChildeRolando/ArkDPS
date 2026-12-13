using System;
using System.IO;
using System.Linq;
using System.Threading;
using ArkDPS.Desktop;

internal static class NativeGameDirectoryTests
{
    internal static void Run()
    {
        int passed = 0;
        void Check(bool condition, string label)
        {
            if (!condition) throw new InvalidOperationException(label);
            passed++;
        }

        var temporary = Directory.CreateTempSubdirectory("arkdps-folder-tests-");
        try
        {
            string launcher = temporary.CreateSubdirectory("鹰角启动器").FullName;
            string games = Path.Combine(launcher, "games");
            string game = Path.Combine(games, "Arknights");
            string exe = Path.Combine(game, "Arknights.exe");
            Check(NativeGameDirectory.Check("  ") is { IsValid: false, Root: "" } empty &&
                  empty.Message.Contains("选择文件夹") && empty.Message.Contains("启动器"), "empty hint points to the folder picker");
            Check(!NativeGameDirectory.Check("Arknights.exe").IsValid, "partial path is not a folder");
            Check(!NativeGameDirectory.Check(game).IsValid, "missing folder");
            Check(NativeGameDirectory.Check(launcher + ".lnk").Message.Contains("快捷方式"), "shortcut hint");
            var bili = NativeGameDirectory.Check(temporary.CreateSubdirectory("B 站启动器").FullName);
            Check(!bili.IsValid && bili.Choices is null && bili.Message.Contains("Arknights.exe") &&
                  bili.Message.Contains("安装位置"), "launcher without game gives a next step");

            Directory.CreateDirectory(game);
            File.WriteAllText(exe, "");
            Check(!NativeGameDirectory.Check(game).IsValid, "exe alone is incomplete");
            Check(!NativeGameDirectory.Check(launcher).IsValid, "incomplete game never accepted");
            AddData(game);
            Check(NativeGameDirectory.Check(game + "\\") is { IsValid: true } validFolder && validFolder.Root == game,
                "game folder accepted with trailing slash");
            var pasted = NativeGameDirectory.Check($"  \"{game}\\ARKNIGHTS.EXE\"  ");
            Check(pasted.IsValid && pasted.Root == game, "quoted game executable becomes its containing folder");
            var launcherExe=Path.Combine(launcher,"Launcher.exe");
            File.WriteAllText(launcherExe,"");
            foreach (string input in new[] { launcher, launcherExe, games, game, exe, Path.Combine(game, "Arknights_Data") })
            {
                var result = NativeGameDirectory.Check(input);
                Check(result.IsValid && result.Root == game, "automatic game discovery: " + input);
            }
            string other = Directory.CreateDirectory(Path.Combine(launcher, "Arknights")).FullName;
            File.WriteAllText(Path.Combine(other, "Arknights.exe"), "");
            AddData(other);
            var choices=NativeGameDirectory.Check(launcher);
            Check(!choices.IsValid && choices.Choices is { Count: 2 } && choices.Choices.Contains(game) &&
                  choices.Choices.Contains(other), "two clients require an explicit choice");
            Check(NativeGameDirectory.Check(exe).Root==game, "explicit game bypasses sibling ambiguity");
            string biliRoot=Path.Combine(temporary.FullName,"B 站启动器");
            string nested=Path.Combine(biliRoot,"游戏库","PC","明日方舟","客户端");
            Directory.CreateDirectory(nested);
            File.WriteAllText(Path.Combine(nested,"Arknights.exe"),"");
            AddData(nested);
            for(var folder=new DirectoryInfo(nested);folder.FullName!=temporary.FullName;folder=folder.Parent!)
            {
                var resolved=NativeGameDirectory.Check(folder.FullName);
                Check(resolved.IsValid && resolved.Root==nested,"arbitrary ancestor: "+folder.FullName);
            }
            Check(!NativeGameDirectory.Check(Path.GetPathRoot(launcher)).IsValid,"drive root is not searched");
            try
            {
                NativeGameDirectory.Check(launcher,new CancellationToken(true));
                throw new InvalidOperationException("cancelled discovery should not return a candidate");
            }
            catch(OperationCanceledException) { passed++; }
            CheckLauncherDiscovery(temporary, Check);
            Console.WriteLine($"PASS_NATIVE_GAME_DIRECTORY {passed} assertions (headless)");
        }
        finally { temporary.Delete(recursive: true); }
    }

    private static void CheckLauncherDiscovery(DirectoryInfo temporary, Action<bool, string> check)
    {
        static string Launcher(string folder)
        {
            Directory.CreateDirectory(folder);
            File.WriteAllText(Path.Combine(folder, "Launcher.exe"), "");
            return folder;
        }

        var first = temporary.CreateSubdirectory("first-drive");
        var second = temporary.CreateSubdirectory("second-drive");
        string programs = first.CreateSubdirectory("Program Files").FullName;
        string games = second.CreateSubdirectory("games").FullName;
        string official = Launcher(Path.Combine(first.FullName, "Hypergryph Launcher"));
        string bundled = Launcher(Path.Combine(official, "1.6.0"));
        string bili = Launcher(Path.Combine(games, "ArKnIgHtS bilibili"));
        string defaultInstall = Launcher(Path.Combine(programs, "Publisher", "Client HYPERGRYPH"));
        string nested = Launcher(Path.Combine(games, "My Arknights Library", "release", "CN"));
        string unrelated = Launcher(Path.Combine(games, "Another game"));
        string deepName = Launcher(Path.Combine(games, "archive", "Hypergryph"));
        string deepExe = Launcher(Path.Combine(games, "Arknights backup", "one", "two", "three"));
        string noLauncher = Directory.CreateDirectory(Path.Combine(games, "Hypergryph downloads")).FullName;
        File.WriteAllText(Path.Combine(noLauncher, "Launcher.exe.bak"), "");
        File.WriteAllText(Path.Combine(noLauncher, "Arknights.exe"), "");

        var drives = new[] { first.FullName, second.FullName };
        var fromDrives = NativeLauncherDiscovery.Find(Array.Empty<string>(), drives);
        check(fromDrives.Contains(official) && !fromDrives.Contains(bundled),
            "a top-level launcher hides its internal versioned launcher");
        check(fromDrives.Contains(bili) && !NativeGameDirectory.Check(bili).IsValid,
            "a second drive's mixed-case launcher is a candidate even before game installation");
        check(fromDrives.Contains(nested), "launcher lookup reaches two levels under a matching name");
        check(!fromDrives.Contains(noLauncher) && !fromDrives.Contains(unrelated),
            "both a matching folder and Launcher.exe are required");
        check(!fromDrives.Contains(defaultInstall) && !fromDrives.Contains(deepName) && !fromDrives.Contains(deepExe),
            "both folder-name discovery and launcher lookup are shallow");

        // The default install parent starts its own depth budget even when it is on a scanned drive.
        var candidates = NativeLauncherDiscovery.Find(
            new[] { Path.Combine(first.FullName, "missing"), programs, games, games + Path.DirectorySeparatorChar }, drives);
        check(candidates.Contains(defaultInstall), "missing roots do not prevent checking default install locations");
        check(candidates.Count(path => path.Equals(bili, StringComparison.OrdinalIgnoreCase)) == 1 &&
              candidates.Count(path => path.Equals(nested, StringComparison.OrdinalIgnoreCase)) == 1,
            "overlapping default and drive searches list each installation once");
        bool cancelled = false;
        try
        {
            NativeLauncherDiscovery.Find(new[] { programs }, drives, new CancellationToken(true));
        }
        catch (OperationCanceledException) { cancelled = true; }
        check(cancelled, "cancelling the launcher search stops discovery");
    }

    private static void AddData(string folder)
    {
        string data = Path.Combine(folder, "Arknights_Data", "il2cpp_data", "Metadata");
        Directory.CreateDirectory(data);
        File.WriteAllText(Path.Combine(folder, "GameAssembly.dll"), "");
        File.WriteAllText(Path.Combine(data, "global-metadata.dat"), "");
    }
}
