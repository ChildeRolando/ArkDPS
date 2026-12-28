using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;

namespace ArkDPS.Desktop;

/// <summary>Finds the game folder only. The worker still verifies the actual game build.</summary>
internal readonly record struct NativeGameDirectory(
    bool IsValid, string Root, string Message, IReadOnlyList<string>? Choices = null)
{
    private const string GameExe = "Arknights.exe";
    private const string SelectGame = "请点击「选择文件夹」，选择启动器或游戏目录。";
    private const string Incomplete = "游戏文件不完整或无法读取，请在启动器中检查游戏文件。";

    internal static NativeGameDirectory Check(string? input,CancellationToken stop=default)
    {
        stop.ThrowIfCancellationRequested();
        var path=(input ?? "").Trim();
        if(path.Length>=2 && path[0]=='"' && path[^1]=='"') path=path[1..^1].Trim();
        if(path.Length==0) return new(false,path,SelectGame);
        if(!Path.IsPathFullyQualified(path))
            return new(false,path,"请输入完整路径，或点击「选择文件夹」。");
        if(path.EndsWith(".lnk",StringComparison.OrdinalIgnoreCase))
            return new(false,path,"无法使用快捷方式。"+SelectGame);
        try
        {
            path=Path.TrimEndingDirectorySeparator(Path.GetFullPath(path));
            if(Path.GetFileName(path).Equals(GameExe,StringComparison.OrdinalIgnoreCase))
            {
                // An explicit executable must never redirect to a different installation.
                if(!File.Exists(path) || Path.GetDirectoryName(path) is not string parent)
                    return new(false,path,"找不到 Arknights.exe，请重新选择游戏文件夹。");
                return Validate(parent);
            }
            if(Path.GetFileName(path).Equals("Launcher.exe",StringComparison.OrdinalIgnoreCase) &&
               File.Exists(path) && Path.GetDirectoryName(path) is string launcher)
                path=launcher;
            if(!Directory.Exists(path))
                return new(false,path,"找不到该文件夹或无法访问，请重新选择。");
            if(File.Exists(Path.Combine(path,GameExe))) return Validate(path);
            if(Path.GetFileName(path).Equals("Arknights_Data",StringComparison.OrdinalIgnoreCase) &&
               Path.GetDirectoryName(path) is string game && File.Exists(Path.Combine(game,GameExe)))
                return Validate(game);

            return FindBelow(path,stop);
        }
        catch(Exception ex) when(ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
            return new(false,path,"无法读取该路径，请重新选择游戏文件夹。");
        }
    }

    private static NativeGameDirectory FindBelow(string root,CancellationToken stop)
    {
        // Search only the selected tree. Never traverse a drive, junction loop,
        // or a whole client's data files. Don't infer uniqueness on a partial scan.
        const int folderLimit=4096;
        const string narrow="目录范围过大，请选择启动器或游戏所在的文件夹。";
        if(Path.GetPathRoot(root)==root) return new(false,root,narrow);
        var options=new EnumerationOptions { AttributesToSkip=FileAttributes.ReparsePoint,IgnoreInaccessible=true };
        var pending=new Queue<string>();
        var matches=new List<string>();
        string? incomplete=null;
        int visited=0;
        pending.Enqueue(root);
        while(pending.TryDequeue(out var folder))
        {
            stop.ThrowIfCancellationRequested();
            visited++;
            if(File.Exists(Path.Combine(folder,GameExe)))
            {
                if(Validate(folder).IsValid) matches.Add(folder);
                else incomplete??=folder;
                continue;
            }
            foreach(string child in Directory.EnumerateDirectories(folder,"*",options))
            {
                stop.ThrowIfCancellationRequested();
                if(visited+pending.Count>=folderLimit) return new(false,root,narrow);
                pending.Enqueue(child);
            }
        }
        if(matches.Count==0)
            return incomplete!=null ? new(false,incomplete,Incomplete)
                : new(false,root,"未找到 Arknights.exe。请在启动器中查看游戏安装位置，再选择对应的文件夹。");
        if(matches.Count==1) return Validate(matches[0]);
        matches.Sort(StringComparer.OrdinalIgnoreCase);
        return new(false,root,"找到多个客户端，请选择要连接的游戏目录。",matches);
    }

    private static NativeGameDirectory Validate(string folder) =>
        File.Exists(Path.Combine(folder,"GameAssembly.dll")) &&
        File.Exists(Path.Combine(folder,"Arknights_Data","il2cpp_data","Metadata","global-metadata.dat"))
            ? new(true,folder,"已识别 Arknights.exe。")
            : new(false,folder,Incomplete);
}
