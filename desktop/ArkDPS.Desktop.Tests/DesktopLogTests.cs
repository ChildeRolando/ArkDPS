using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using ArkDPS.Desktop;

internal static class DesktopLogTests
{
    internal static void Run()
    {
        string directory = Directory.CreateTempSubdirectory("arkdps-log-tests-").FullName;
        try
        {
            File.WriteAllText(Path.Combine(directory, "layout.json"),
                """{"event_observation":false,"debug_mode":true,"theme":"people"}""");
            string connection = Path.Combine(directory, "connection.json");
            File.WriteAllText(connection,
                """{"platform":"native_pc","native_game_root":"C:/private-profile/game","serial":"127.0.0.1:5555"}""");
            string hash = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(connection)));
            File.WriteAllText(Path.Combine(directory, "log-environment.json"), JsonSerializer.Serialize(new
            {
                connection_sha256 = hash,
                environment = new { game_client_version = "3.8.01", emulator_version = "test", raw = "private-raw" }
            }));
            const string logName = "wpf-update.log";
            string path = Path.Combine(directory, logName);
            File.WriteAllText(path, "legacy contents");
            DesktopLog.Append(directory, logName, "event=failed");
            DesktopLog.Append(directory, logName, "event=recovered");
            string[] lines = File.ReadAllLines(path);
            Check(lines.Length == 3 && lines[1] == "event=failed" && lines[2] == "event=recovered",
                "the active log has one header followed by both entries");
            Check(File.ReadAllText(Directory.GetFiles(directory, "*.legacy-*").Single()) == "legacy contents",
                "previous log contents are preserved");
            using var document = JsonDocument.Parse(lines[0]);
            var header = document.RootElement.Get("data");
            Check(document.RootElement.Text("kind") == "log_header" && header.Bool("debug_mode") &&
                  header.Get("settings").Text("platform") == "native_pc" &&
                  !header.Get("settings").Bool("event_observation"), "saved settings and debug mode are reflected");
            Check(header.Get("environment").Text("game_client_version") == "3.8.01" &&
                  header.Get("environment").Text("provenance") == "last_observed", "matching observation is labeled");
            Check(!lines[0].Contains("private", StringComparison.Ordinal) &&
                  !lines[0].Contains("127.0.0.1:5555", StringComparison.Ordinal),
                "paths, endpoint and unrecognized metadata are excluded");
            File.WriteAllText(connection, """{"platform":"mumu"}""");
            using var changed = JsonDocument.Parse(DesktopLog.Header(directory, "worker"));
            Check(changed.RootElement.Get("data").Get("environment").Text("provenance") == "unobserved",
                "changing connection invalidates the prior observation");
            const string snapshot = "[bridge] utc op=snapshot id=1 phase=write event=sent";
            Check(!DesktopLog.KeepWorkerLine(snapshot, false) && DesktopLog.KeepWorkerLine(snapshot, true),
                "fast snapshot logs are gated by the debug mode");
            Check(DesktopLog.KeepWorkerLine(snapshot.Replace("sent", "slow"), false) &&
                  DesktopLog.KeepWorkerLine(snapshot.Replace("snapshot", "hello"), false) &&
                  DesktopLog.KeepWorkerLine("[environment] {}", false),
                "slow, handshake and observation records survive default filtering");
            Console.WriteLine("PASS_DESKTOP_LOG_CONTEXT 8 assertions (headless)");
            CheckBridgeLog();
        }
        finally { Directory.Delete(directory, recursive: true); }
    }

    private sealed class HeldFile : StringWriter
    {
        internal readonly ManualResetEventSlim Started = new(), Release = new();
        internal bool Closed;

        public override void WriteLine(string? value)
        {
            if (value == "header")
            {
                Started.Set();
                if (!Release.Wait(TimeSpan.FromSeconds(5))) throw new TimeoutException("producer waited for disk");
            }
            if (value == "broken") throw new IOException("injected write failure");
            base.WriteLine(value);
        }

        protected override void Dispose(bool disposing)
        {
            Closed = true;
            base.Dispose(disposing);
        }
    }

    private sealed class HeaderFile(int faults) : MemoryStream
    {
        private int remaining = faults;
        public override void Write(byte[] buffer, int offset, int count)
        {
            if (remaining-- > 0)
            {
                base.Write(buffer, offset, Math.Min(9, count));
                throw new IOException("partial header");
            }
            base.Write(buffer, offset, count);
        }
    }

    private static void CheckBridgeLog()
    {
        foreach (var limits in new[] { (2, 100), (100, 11) })
        {
            var file = new HeldFile();
            var logger = new BridgeLog(file, "header", limits.Item1, limits.Item2);
            try
            {
                Check(file.Started.Wait(TimeSpan.FromSeconds(3)), "writer reached disk");
                var producers = Task.Run(() =>
                {
                    logger.WriteLine("reply");
                    logger.WriteLine("beyond");
                });
                Check(producers.Wait(TimeSpan.FromSeconds(2)), "validation never waits on a held file");
            }
            finally
            {
                file.Release.Set();
                logger.DisposeAsync().AsTask().GetAwaiter().GetResult();
            }
            logger.WriteLine("late stderr");
            Check(file.Closed && file.ToString().Split(Environment.NewLine, StringSplitOptions.RemoveEmptyEntries)
                .SequenceEqual(new[] { "header", "reply", "[bridge_log] omitted=1" }),
                "writer closes after accepted lines and a visible tail gap");
        }

        var recovery = new HeldFile();
        var pending = new BridgeLog(recovery, "start", maxChars: 32);
        pending.WriteLine(new string('x', 33));
        pending.WriteLine("broken");
        pending.WriteLine("ok");
        pending.DisposeAsync().AsTask().GetAwaiter().GetResult();
        Check(recovery.Closed && recovery.ToString().Split(Environment.NewLine, StringSplitOptions.RemoveEmptyEntries)
              .SequenceEqual(new[] { "start", "[bridge_log] omitted=1", "[bridge_log] omitted=1", "ok" }),
              "oversized and failed lines are counted in order");
        foreach (int faults in new[] { 0, 1, 2 })
        {
            var file = new HeaderFile(faults);
            int notices = 0;
            string header = "{\"kind\":\"log_header\",\"data\":{\"label\":\"测试\"}}";
            var logger = new BridgeLog(new StreamWriter(file, new UTF8Encoding(false)) { AutoFlush = true },
                header, headerFailed: () => notices++);
            logger.WriteLine("record");
            logger.DisposeAsync().AsTask().GetAwaiter().GetResult();
            string text = Encoding.UTF8.GetString(file.ToArray());
            Check(!file.CanWrite && (faults == 2 ? notices == 1 && text == "" :
                notices == 0 && text == header + Environment.NewLine + "record" + Environment.NewLine),
                "recovered header is complete or the log fails closed with one notice");
        }
        Console.WriteLine("PASS_BRIDGE_LOG 10 assertions (headless)");
    }

    private static void Check(bool result, string label)
    {
        if (!result) throw new InvalidOperationException(label);
    }
}
