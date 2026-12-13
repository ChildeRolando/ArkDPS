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
            Console.WriteLine($"PASS_NATIVE_GAME_DIRECTORY {passed} assertions (headless)");
        }
        finally { temporary.Delete(recursive: true); }
    }

    private static void AddData(string folder)
    {
        string data = Path.Combine(folder, "Arknights_Data", "il2cpp_data", "Metadata");
        Directory.CreateDirectory(data);
        File.WriteAllText(Path.Combine(folder, "GameAssembly.dll"), "");
        File.WriteAllText(Path.Combine(data, "global-metadata.dat"), "");
    }
}
