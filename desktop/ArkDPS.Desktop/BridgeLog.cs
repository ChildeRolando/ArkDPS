using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

// Reply validation and redirected stderr share an ordered writer. Neither
// caller waits for disk, including while the other one is logging a burst.
internal sealed class BridgeLog : IAsyncDisposable
{
    private readonly object gate = new();
    private readonly Queue<(string Text, long Missing)> pending = new();
    private readonly int maxRecords, maxChars;
    private readonly Task writer;
    private int records, characters;
    private long skipped;
    private bool closing;

    internal BridgeLog(TextWriter stream, int maxRecords = 2048, int maxChars = 1024 * 1024)
    {
        this.maxRecords = maxRecords;
        this.maxChars = maxChars;
        writer = Task.Factory.StartNew(() => Run(stream), CancellationToken.None,
            TaskCreationOptions.LongRunning, TaskScheduler.Default);
    }

    internal void WriteLine(string text)
    {
        lock (gate)
        {
            if (closing) return;
            // Include the in-flight line in both limits. Keep the gap in order.
            if (records >= maxRecords || text.Length > maxChars - characters)
            {
                skipped++;
                return;
            }
            pending.Enqueue((text, skipped));
            skipped = 0;
            characters += text.Length;
            records++;
            Monitor.Pulse(gate);
        }
    }

    private void Run(TextWriter stream)
    {
        long missing = 0;
        try
        {
            while (true)
            {
                (string Text, long Missing) item;
                lock (gate)
                {
                    while (pending.Count == 0 && !closing) Monitor.Wait(gate);
                    if (!pending.TryDequeue(out item))
                    {
                        missing += skipped;
                        break;
                    }
                }
                missing += item.Missing;
                try
                {
                    if (missing > 0)
                    {
                        stream.WriteLine($"[bridge_log] omitted={missing}");
                        missing = 0;
                    }
                    stream.WriteLine(item.Text);
                }
                catch (IOException) { missing++; }
                finally
                {
                    lock (gate)
                    {
                        characters -= item.Text.Length;
                        records--;
                    }
                }
            }
            if (missing > 0) stream.WriteLine($"[bridge_log] omitted={missing}");
        }
        catch (IOException) { }
        finally
        {
            try { stream.Dispose(); }
            catch (IOException) { }
        }
    }

    public async ValueTask DisposeAsync()
    {
        lock (gate)
        {
            closing = true;
            Monitor.Pulse(gate);
        }
        try { await writer.WaitAsync(TimeSpan.FromSeconds(4)).ConfigureAwait(false); }
        catch (TimeoutException)
        {
            // The writer retains its stream. A stuck diagnostic volume must
            // not prevent the parent from completing worker cleanup.
            System.Diagnostics.Trace.TraceWarning("采集进程日志未能及时写完。");
        }
    }
}
