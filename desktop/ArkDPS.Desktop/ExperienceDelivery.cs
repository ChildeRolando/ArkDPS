using System;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

// Only trusted build-time metadata selects a destination. No URL from a copied
// portable profile, a worker, a server response or a command-line argument.
internal sealed record ExperienceDeployment(Uri? Origin, string Contact)
{
    internal static ExperienceDeployment FromBuild()
    {
        var meta = typeof(ExperienceDeployment).Assembly.GetCustomAttributes<AssemblyMetadataAttribute>().ToArray();
        string Value(string key) => meta.FirstOrDefault(x => x.Key == key)?.Value ?? "";
        return Parse(Value("ExperienceOrigin"), Value("ExperienceContact"));
    }

    internal static ExperienceDeployment Parse(string url, string contact)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || uri.Scheme != "https" ||
            uri.UserInfo.Length != 0 || uri.AbsolutePath is not ("/" or "/arkdps/experience/") ||
            uri.Query.Length != 0 || uri.Fragment.Length != 0 ||
            uri.HostNameType != UriHostNameType.Dns || uri.IsLoopback || !uri.IsDefaultPort ||
            string.IsNullOrWhiteSpace(contact) || contact.Length > 140 || contact.Any(char.IsControl))
            return new(null, "");
        return new(uri, contact);
    }

    internal string ProfileFolder()
    {
        var root = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if (!Path.IsPathFullyQualified(root)) throw new IOException();
        string scope = Origin == null ? "preview" :
            Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(Origin + "|" + Contact)))[..24];
        return Path.Combine(root, "ArkDPS", "Experience", "v" + ExperienceContract.Schema, scope);
    }
}

internal sealed class ExperienceDelivery(ExperienceStore store, Uri? origin, HttpMessageHandler? testHandler = null)
{
    // Return only a non-204 status for local diagnostics. Never retain a response body.
    internal async Task<HttpStatusCode?> Flush(CancellationToken token)
    {
        if (origin == null || store.LocalOnly) return null;
        static bool Due(ExperienceProfile state, DateOnly today) => state.NeedsDelivery(today) ||
            (state.Enabled && state.Pending.Count != 0 && state.Sent != today);
        if (!Due(store.Read(), store.Today)) return null;
        using var lease = store.TryStartDelivery();
        if (lease == null) return null;
        var state = store.Read();
        if (!Due(state, store.Today)) return null;
        HttpStatusCode? failure = null;
        using var client = new HttpClient(testHandler ?? new SocketsHttpHandler
        {
            AllowAutoRedirect = false, UseCookies = false, UseProxy = false, Credentials = null,
            ConnectTimeout = TimeSpan.FromSeconds(1), ActivityHeadersPropagator = null,
            MaxResponseHeadersLength = 8
        }, disposeHandler: testHandler == null);
        async Task<bool> Send(string path, byte[] body)
        {
            token.ThrowIfCancellationRequested();
            using var request = new HttpRequestMessage(HttpMethod.Post, new Uri(origin, path.TrimStart('/')))
            {
                Content = new ByteArrayContent(body)
            };
            request.Content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
            using var result = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token)
                .ConfigureAwait(false);
            if (result.StatusCode == HttpStatusCode.NoContent) return true;
            failure = result.StatusCode;
            return false;
        }

        // Revocations take priority, even after the user has switched off all groups.
        foreach (var erase in state.Erasures.Take(3))
        {
            byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(new { schema = ExperienceContract.Schema, secret = erase.Secret });
            if (!await Send("/v1/forget", bytes).ConfigureAwait(false)) return failure;
            store.Erased(erase);
        }
        state = store.Read();
        if (state.Erasures.Count != 0) return null;
        foreach (var receipt in state.Feedback.Where(x => x.Due(store.Today)).Take(3))
        {
            var current = store.Read();
            if (current.Erasures.Count != 0 || !current.Feedback.Any(x => x.Key == receipt.Key && x.Due(store.Today))) return null;
            if (!await Send("/v1/feedback", receipt.Encode()).ConfigureAwait(false)) break;
            store.FeedbackSent(receipt.Key);
        }
        state = store.Read();
        if (state.Secret == null || state.Erasures.Count != 0 || state.Pending.Count == 0 || state.Sent == store.Today)
            return failure;
        var reports = state.Pending.ToList();
        // Do not transmit the saved JSON. Rebuild it through the allowlist.
        byte[] payload;
        while (true)
        {
            try { payload = ExperienceContract.Encode(state.Secret, state.Groups, reports); break; }
            catch (InvalidDataException) when (reports.Count > 1) { reports.RemoveAt(reports.Count - 1); }
        }
        if (store.Read().Revision != state.Revision) return failure;
        if (await Send("/v1/reports", payload).ConfigureAwait(false))
            store.Delivered(state.Revision, reports.Select(r => r.ReportId).ToHashSet());
        return failure;
    }
}

internal sealed class ExperienceSession(ExperienceStore store, ExperienceDelivery delivery)
{
    private ExperienceRun? run;
    private Task? check;
    internal void Begin(ExperienceProfile state, ReleaseVersion version, string entry, string launch) =>
        run = store.Begin(state.Revision, version, entry, launch);

    // Reuse the outcomes of existing desktop update operations. A manual check
    // joining the startup task contributes one result, not two.
    internal void UpdateCheck(Task request, bool ok, bool found)
    {
        if (run?.Report.Has("updates") != true) return;
        if (ReferenceEquals(check, request)) return;
        check = request;
        run.Report.Add(ok ? "check_ok" : "check_failed");
        if (ok && found) run.Report.Add("update_found");
    }

    internal void Stage(string result) => run?.Report.Add(result);

    internal void Discard()
    {
        run?.Dispose();
        run = null;
    }

    internal async Task<string?> Finish(string directory, string desktopRun, bool workerExited, bool forUpdate)
    {
        var current = run;
        run = null;
        // Reserve time for a cold HTTPS connection only on the normal delivery path.
        bool canSend = workerExited && !forUpdate && !store.LocalOnly;
        var limit = TimeSpan.FromMilliseconds(forUpdate ? 200 : canSend ? 1500 : 500);
        using var deadline = new CancellationTokenSource(limit);
        var token = deadline.Token;
        var work = Task.Run(async () =>
        {
            using (current)
            {
                try
                {
                    if (current != null && store.Read().Revision == current.Revision)
                    {
                        if (workerExited)
                        {
                            using var budget = CancellationTokenSource.CreateLinkedTokenSource(token);
                            budget.CancelAfter(TimeSpan.FromMilliseconds(135));
                            try
                            {
                                new ExperienceReducer(current.Report, directory, desktopRun, current.Started,
                                    budget.Token).Collect();
                            }
                            catch (OperationCanceledException) { current.Report.Outcome = "partial"; }
                        }
                        else current.Report.Add("worker_unconfirmed");
                        token.ThrowIfCancellationRequested();
                        store.Complete(current);
                    }
                    if (canSend && await delivery.Flush(token).ConfigureAwait(false) is { } status)
                        return $"http_{(int)status}";
                    return null;
                }
                // Only fixed codes may reach the shutdown log, never exception text or payloads.
                catch (OperationCanceledException) { return "timeout"; }
                catch (HttpRequestException) { return "network"; }
                catch (Exception) { return "local"; }
            }
        });
        if (await Task.WhenAny(work, Task.Delay(limit)) == work) return await work;
        deadline.Cancel();
        return "timeout";
    }
}
