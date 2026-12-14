using System;
using System.Diagnostics;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

// Only publication/layout boundaries call this class, never individual bars.
// One bounded background write may be in flight; a slow disk retains aggregates
// rather than creating an unbounded Task.Run queue on the UI thread.
internal sealed class PerformanceTimings(Action<string> sink, Func<long>? clock = null,
    Action<Action>? schedule = null)
{
    internal enum Phase { BridgeWrite, BridgeRead, BridgeValidate, ApplyState, Measure, Arrange }
    // Stable numeric codes in stale_status v1. These describe the assigned
    // status label. A label change is not proof of a rendered game frame.
    internal enum StaleState { Unknown = 0, Clear = 1, Snapshot = 2, ResponseTimeout = 3, UpdateError = 4 }
    private readonly object gate = new();
    private readonly long[] calls = new long[6], ticks = new long[6], maxima = new long[6];
    // Retain the existing ApplyState clock pairs, not the UI snapshot.
    // A delayed writer may stretch a window. Count overflow explicitly.
    private const int ApplyCapacity = 16;
    private readonly long[] applyTimes = new long[ApplyCapacity * 2];
    private const int ChangeCapacity = 16;
    private readonly long[] statusChanges = new long[ChangeCapacity * 2];
    private volatile StaleState staleState;
    private StaleState initialState;
    private long changeCount, lastChange;
    private readonly Func<long> now = clock ?? Stopwatch.GetTimestamp;
    private readonly Action<Action> enqueue = schedule ?? (action => { _ = Task.Run(action); });
    private volatile bool enabled;
    private bool writing;
    private long window, failures;
    internal bool Enabled { get => enabled; set { lock (gate) {
        if (enabled == value) return;
        enabled = value; window = changeCount = lastChange = 0;
        initialState = staleState = StaleState.Unknown;
        Array.Clear(calls); Array.Clear(ticks); Array.Clear(maxima);
    } } }
    // One UI writer. Repeated applications of the same label require no
    // clock, allocation, queue entry or lock. Capture neither text nor state.
    internal void StatusAssigned(StaleState next)
    {
        if (!enabled || next == staleState) return;
        lock (gate)
        {
            if (!enabled || next == staleState) return;
            lastChange = now();
            if (changeCount < ChangeCapacity)
            {
                int at = (int)changeCount * 2;
                statusChanges[at] = lastChange;
                statusChanges[at + 1] = (int)next;
            }
            changeCount++;
            staleState = next;
        }
    }
    internal long Begin() => enabled ? now() : 0;
    internal void End(Phase phase, long started)
    {
        if (started == 0 || !enabled) return;
        long finished = now(), elapsed = Math.Max(0, finished-started);
        lock (gate)
        {
            if (!enabled) return;
            int index = (int)phase;
            if (phase == Phase.ApplyState && calls[index] < ApplyCapacity)
            {
                int at = (int)calls[index] * 2;
                applyTimes[at] = started;
                applyTimes[at + 1] = finished;
            }
            calls[index]++; ticks[index] += elapsed; maxima[index] = Math.Max(maxima[index], elapsed);
            if (window == 0) window = changeCount == 0 ? started : Math.Min(started, statusChanges[0]);
            // Another phase can finish before a label change and acquire
            // this lock just after it. The next end will cover both.
            if (writing || finished < lastChange || finished-window < Stopwatch.Frequency) return;
            var rows = Enum.GetValues<Phase>().Select(item => new {
                phase = item.ToString(), calls = calls[(int)item], ticks = ticks[(int)item], max_ticks = maxima[(int)item]
            }).Where(row => row.calls > 0).ToArray();
            long span = finished-window, dropped = failures;
            long applies = calls[(int)Phase.ApplyState];
            int retained = (int)Math.Min(applies, ApplyCapacity);
            var intervals = applyTimes[..(2 * retained)];
            int changes = (int)Math.Min(changeCount, ChangeCapacity);
            var transitions = statusChanges[..(2 * changes)];
            long omittedChanges = changeCount - changes;
            var before = initialState;
            var after = staleState;
            initialState = after;
            changeCount = 0;
            Array.Clear(calls); Array.Clear(ticks); Array.Clear(maxima);
            window = finished; writing = true;
            enqueue(() => {
                try { sink(JsonSerializer.Serialize(new { schema = 1, source = "wpf", pid = Environment.ProcessId,
                    desktop_run_id = DesktopLog.RunId, utc = DateTimeOffset.UtcNow, qpc = finished,
                    qpc_frequency = Stopwatch.Frequency, window_ticks = span, emission_failures = dropped, phases = rows,
                    apply_state = new { version = 1, pairs_qpc = intervals, omitted = applies - retained },
                    stale_status = new { version = 1, before, after, changes_qpc = transitions, omitted = omittedChanges } })); }
                catch { lock (gate) failures++; }
                finally { lock (gate) writing = false; }
            });
        }
    }
    internal static readonly PerformanceTimings Shared = new(message => {
        if (App.StateDirectory.Length > 0)
            DesktopLog.Append(App.StateDirectory, "wpf-performance.jsonl", message);
    });
}
