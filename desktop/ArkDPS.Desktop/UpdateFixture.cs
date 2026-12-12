using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace ArkDPS.Desktop;

/// <summary>Offline input for the two-bundle Windows release acceptance.</summary>
internal sealed record UpdateFixture(string Archive, ReleaseVersion Version, string Receipt, string Scenario)
{
    internal string? LayeredArchive { get; private init; }

    internal static UpdateFixture Load(string path, string stateDirectory, PortableUpdateHost host)
    {
        using var input = JsonDocument.Parse(File.ReadAllBytes(path));
        var request = input.RootElement;
        string archive = request.Text("archive");
        string receipt = request.Text("receipt");
        string scenario = request.Text("scenario");
        string? layered = request.TryGetProperty("layered_archive", out var layeredElement) &&
            layeredElement.ValueKind == JsonValueKind.String ? layeredElement.GetString() : null;
        if (!Path.IsPathFullyQualified(archive) || !File.Exists(archive) ||
            !Path.IsPathFullyQualified(receipt) ||
            !ReleaseVersion.TryParse(request.Text("version"), out var version) ||
            scenario is not ("success" or "failure" or "relaunch" or "tampered" or "interrupted" or "old_exit_failure"
                or "recovery_reinstall") ||
            layered is not null && (!Path.IsPathFullyQualified(layered) || !File.Exists(layered)))
            throw new InvalidDataException("Offline update fixture is invalid.");
        if (!Path.IsPathFullyQualified(stateDirectory) || !Path.IsPathFullyQualified(host.Root))
            throw new InvalidDataException("Offline update fixture requires absolute paths.");
        return new(archive, version, receipt, scenario) { LayeredArchive = layered };
    }

    internal ReleaseHandler CreateReleaseHandler() => new(this);

    internal static void InterruptIfRequested(string[] arguments, int candidateId)
    {
        int fixtureArgument = Array.IndexOf(arguments, "--verify-update");
        if (fixtureArgument < 0 || fixtureArgument + 1 >= arguments.Length ||
            !Array.Exists(arguments, argument => argument == "--offline"))
            return;
        using var request = JsonDocument.Parse(File.ReadAllBytes(arguments[fixtureArgument + 1]));
        if (request.RootElement.Text("scenario") != "interrupted") return;
        Write(request.RootElement.Text("receipt") + ".interrupted", new
        {
            helper_pid = Environment.ProcessId,
            candidate_pid = candidateId,
        });
        Environment.Exit(91);
    }

    internal void WriteResult(string outcome, ReleaseVersion version, int protocol, bool recoveryNotesVerified = false)
    {
        Write(Receipt, new
        {
            outcome, version = version.ToString(), protocol, state_directory = App.StateDirectory,
            pid = Environment.ProcessId, executable = Environment.ProcessPath,
            upgrade_history = new UpgradeHistory(App.StateDirectory).Read(),
            recovery_notes_read_only_verified = recoveryNotesVerified,
        });
    }

    internal void WriteFailure(Exception error) =>
        Write(Receipt, new { outcome = "fixture_error", error = error.ToString(), pid = Environment.ProcessId });

    internal void WriteNotesWindow(string suffix, UpdateNotesWindow window)
    {
        if (!window.IsVisible || !window.HasRendered || window.PresentedSnapshot is not { } snapshot ||
            !window.NotesReader.IsVisible || window.NotesReader.Document == null)
            throw new InvalidOperationException("Release notes window did not render its snapshot.");
        string text = new System.Windows.Documents.TextRange(window.NotesReader.Document.ContentStart,
            window.NotesReader.Document.ContentEnd).Text;
        var blocks = VerifyNotesParagraphs(window.NotesReader.Document, snapshot);
        Screenshot.Window(window, Path.ChangeExtension(Receipt, suffix + ".png"));
        Write(Path.ChangeExtension(Receipt, suffix + ".json"), new
        {
            snapshot, title = window.RangeTitle.Text, status = window.NotesStatus.Text,
            rendered_text = text, rendered_blocks = blocks,
            content_rendered = window.HasRendered, reader_visible = window.NotesReader.IsVisible,
        });
    }

    internal static string[] VerifyNotesParagraphs(System.Windows.Documents.FlowDocument document,
        ReleaseNotesSnapshot snapshot)
    {
        string text = new System.Windows.Documents.TextRange(document.ContentStart, document.ContentEnd).Text;
        static string Normalize(string value) => value.Replace("\r\n", "\n", StringComparison.Ordinal);
        var blocks = document.Blocks.Select(block =>
            new System.Windows.Documents.TextRange(block.ContentStart, block.ContentEnd).Text).ToArray();
        var expected = snapshot.Gaps.ToList();
        foreach (var note in snapshot.Versions)
        {
            string heading = $"v{note.Version}" + (note.Withdrawn ? "（已撤回）" : "");
            if (note.Published is { } published) heading += $"  ·  {published:yyyy-MM-dd}";
            expected.Add(heading);
            expected.Add(note.Body ?? "正文暂不可用");
        }
        if (!blocks.Select(Normalize).SequenceEqual(expected.Select(Normalize)) ||
            Normalize(text) != Normalize(string.Concat(blocks.Select(block => block + "\n"))))
            throw new InvalidOperationException("Release notes paragraphs differ from their version groups.");
        return blocks;
    }

    private static void Write<T>(string receipt, T result)
    {
        string temporary = receipt + "." + Guid.NewGuid().ToString("N") + ".tmp";
        File.WriteAllBytes(temporary, JsonSerializer.SerializeToUtf8Bytes(result));
        File.Move(temporary, receipt, overwrite: true);
    }

    internal sealed class ReleaseHandler(UpdateFixture fixture) : HttpMessageHandler
    {
        private const int AssetId = 987654321;
        private const int LayeredAssetId = 987654322;
        private readonly List<AssetTransfer> downloads = [];

        internal void WriteDownloads() => Write(Path.ChangeExtension(fixture.Receipt, ".downloads.json"),
            downloads.Select(transfer => new { asset_id = transfer.Id, bytes = transfer.Bytes }));

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            if (request.RequestUri is not { Host: "api.github.com" } uri)
                return new HttpResponseMessage(HttpStatusCode.NotFound);
            if (uri.AbsolutePath == $"/repos/ChildeRolando/ArkDPS/releases/assets/{AssetId}")
                return OpenAsset(AssetId, fixture.Archive);
            if (uri.AbsolutePath == $"/repos/ChildeRolando/ArkDPS/releases/assets/{LayeredAssetId}" &&
                fixture.LayeredArchive is { } layeredArchive)
                return OpenAsset(LayeredAssetId, layeredArchive);
            if (uri.AbsolutePath != "/repos/ChildeRolando/ArkDPS/releases")
                return new HttpResponseMessage(HttpStatusCode.NotFound);

            await using var stream = File.OpenRead(fixture.Archive);
            string digest = fixture.Scenario == "tampered" ? new string('0', 64)
                : Convert.ToHexString(await SHA256.HashDataAsync(stream, token)).ToLowerInvariant();
            var full = new
            {
                id = AssetId, size = stream.Length, name = $"ArkDPS-{fixture.Version}-win-x64.zip",
                state = "uploaded", digest = "sha256:" + digest,
            };
            string? layeredPath = fixture.LayeredArchive;
            object[] assets = layeredPath is null ? [full]
                :
            [
                full,
                await LayeredAsset(layeredPath, fixture.Scenario == "tampered", token),
            ];
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent(JsonSerializer.Serialize(new[]
                {
                    new
                    {
                        id = 1001, tag_name = "v" + fixture.Version, draft = false, prerelease = fixture.Version.Candidate != 0,
                        assets,
                    },
                })),
            };
        }

        private HttpResponseMessage OpenAsset(int id, string path)
        {
            var transfer = new AssetTransfer(id);
            downloads.Add(transfer);
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StreamContent(new CountedArchive(path, transfer)),
            };
        }

        private sealed record AssetTransfer(int Id)
        {
            public long Bytes { get; set; }
        }

        private sealed class CountedArchive(string path, AssetTransfer transfer)
            : FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.Asynchronous)
        {
            public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken token = default)
            {
                int count = await base.ReadAsync(buffer, token).ConfigureAwait(false);
                transfer.Bytes += count;
                return count;
            }
        }

        private static async Task<object> LayeredAsset(string path, bool tampered, CancellationToken token)
        {
            await using var stream = File.OpenRead(path);
            string digest = tampered ? new string('0', 64)
                : Convert.ToHexString(await SHA256.HashDataAsync(stream, token)).ToLowerInvariant();
            return new
            {
                id = LayeredAssetId, size = stream.Length, name = Path.GetFileName(path),
                state = "uploaded", digest = "sha256:" + digest,
            };
        }
    }
}

public partial class MainWindow
{
    private async Task VerifyPortableUpdateAsync(UpdateFixture fixture)
    {
        if (App.InstalledVersion is not { } installed || App.UpdateHost is not { } host || bridge == null)
            throw new InvalidOperationException("Offline update fixture was not started from an update-enabled bundle.");
        string? outcome = App.UpdateLaunch?.Kind switch
        {
            PortableLaunchKind.Activate => "updated",
            PortableLaunchKind.Recover when fixture.Scenario == "recovery_reinstall" => null,
            PortableLaunchKind.Recover when fixture.Scenario == "relaunch" => "selected",
            PortableLaunchKind.Recover => "rolled_back",
            _ when fixture.Scenario == "relaunch" => "selected",
            _ => null,
        };
        int protocol = (int)bridge.Hello.Number("version");
        if (outcome != null)
        {
            await VerifyInstalledNotesAsync(fixture, outcome);
            fixture.WriteResult(outcome, installed, protocol, recoveryNotesVerified: !upgradeNotesCanAcknowledge);
            await Quit();
            return;
        }
        if (fixture.Scenario == "recovery_reinstall")
        {
            if (App.UpdateLaunch?.Kind != PortableLaunchKind.Recover || upgradeNotesCanAcknowledge)
                throw new InvalidOperationException("Reinstallation must start inside a read-only recovery session.");
            await VerifyInstalledNotesAsync(fixture, "rolled_back");
        }

        var handler = fixture.CreateReleaseHandler();
        using var http = new HttpClient(handler);
        var updates = new ReleaseUpdates(http, allowTestRelease: true);
        installedUpdateVersion = installed;
        var discovery = await updates.Check(installed);
        activeUpdateService = updates;
        publicUpdateReleases = discovery.PublicReleases;
        availableUpdate = discovery.Latest([]);
        if (availableUpdate is not { CanDownload: true } target || target.Version != fixture.Version)
            throw new InvalidOperationException("Offline update fixture did not resolve the requested release.");
        try
        {
            try { await DownloadUpdateAsync(updates, host, target); }
            finally { handler.WriteDownloads(); }
        }
        catch (UpdateAssetConflictException) when (fixture.Scenario == "tampered" && bridge.CanSend)
        {
            fixture.WriteResult("rejected", installed, protocol);
            await Quit();
            return;
        }
        if (stagedUpdate == null || !bridge.CanSend)
            throw new InvalidOperationException("Offline update staging failed or interrupted the current worker.");
        // Use the same routed click and rendering path as the discovery notification.
        UpdateDownload.RaiseEvent(new System.Windows.RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
        var deadline = DateTime.UtcNow.AddSeconds(10);
        while (DateTime.UtcNow < deadline &&
            (updateNotesWindow is not { HasRendered: true, PresentedSnapshot: not null } || notesRequest != null))
            await Task.Delay(50);
        if (updateNotesWindow is not { IsVisible: true } preview || notesRequest != null)
            throw new InvalidOperationException("Discovery entry did not open completed update notes.");
        fixture.WriteNotesWindow(".preview", preview);
        preview.Close();
        await ApplyStagedUpdateAsync(confirm: false);
    }

    private async Task VerifyInstalledNotesAsync(UpdateFixture fixture, string outcome)
    {
        if (upgradeHistory is not { } history || successfulRelease is not { } running)
            throw new InvalidOperationException("Ready portable bundle did not initialize offline upgrade history.");
        if (!upgradeNotesCanAcknowledge)
        {
            byte[] before = File.ReadAllBytes(Path.Combine(App.StateDirectory, UpgradeHistory.FileName));
            ShowInstalledNotes(unreadOnly: false);
            await Task.Delay(150);
            if (installedNotesWindow is not { IsVisible: true } recovered ||
                !recovered.HasPresentedNotice ||
                recovered.NoticeGroups.Items.Count != UpgradeHistory.Visible(history.Read(), running, false).Length ||
                UpgradeHistory.Visible(history.Read(), running, false).Any(n => n.Release.Version.CompareTo(running.Version) > 0))
                throw new InvalidOperationException("Recovery did not retain offline settings access.");
            Screenshot.Window(recovered, Path.ChangeExtension(fixture.Receipt, ".recovery-notes.png"));
            recovered.Close();
            if (!before.SequenceEqual(File.ReadAllBytes(Path.Combine(App.StateDirectory, UpgradeHistory.FileName))))
                throw new InvalidOperationException("Closing offline notes in recovery changed the successful identity or read flags.");
            return;
        }
        var saved = history.Read();
        if (running.Version != fixture.Version)
        {
            if (UpgradeHistory.Visible(saved, running, unreadOnly: false).Any(n => n.Release.Version.CompareTo(running.Version) > 0))
                throw new InvalidOperationException("Restart recovery exposed a higher-version notice.");
            return;
        }
        var current = UpgradeHistory.Visible(saved, running, unreadOnly: false).FirstOrDefault();
        if (current == null || current.Release != running || current.Snapshot.Target != fixture.Version)
            throw new InvalidOperationException("Offline history is not bound to the actual running target.");
        ShowInstalledNotes(unreadOnly: true);
        await Task.Delay(150);
        if (installedNotesWindow is not { IsVisible: true } window)
            throw new InvalidOperationException("Unread update did not restore a visible explanation window.");
        static string NormalizeLines(string text) => text.Replace("\r\n", "\n", StringComparison.Ordinal);
        string Text() => new System.Windows.Documents.TextRange(window.NotesReader.Document.ContentStart,
            window.NotesReader.Document.ContentEnd).Text;
        string rendered = Text();
        foreach (var note in current.Snapshot.Versions)
            if (note.Body != null && !NormalizeLines(rendered).Contains(NormalizeLines(note.Body), StringComparison.Ordinal))
                throw new InvalidOperationException("Offline window omitted saved release body.");
        Screenshot.Window(window, Path.ChangeExtension(fixture.Receipt, ".notes.png"));
        fixture.WriteNotesWindow(".offline-notes", window);
        if (outcome == "updated")
        {
            // Leave the reader unclosed; owner teardown must preserve it for the next same-version run.
            if (current.Read) throw new InvalidOperationException("Notice was acknowledged before the reader closed.");
            return;
        }
        window.Close();
        if (!history.Read().Notices.Single(n => n.Id == current.Id).Read)
            throw new InvalidOperationException("Closing the displayed group did not acknowledge it.");
        ShowInstalledNotes(unreadOnly: false);
        await Task.Delay(100);
        if (installedNotesWindow is not { IsVisible: true } reopened ||
            new System.Windows.Documents.TextRange(reopened.NotesReader.Document.ContentStart,
                reopened.NotesReader.Document.ContentEnd).Text != rendered)
            throw new InvalidOperationException("Settings did not reopen identical saved offline content.");
        reopened.Close();
    }
}
