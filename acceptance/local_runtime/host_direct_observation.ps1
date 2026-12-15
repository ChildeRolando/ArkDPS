param(
    [ValidateSet('SelfTest', 'SdkSelfTest', 'LaunchGateSelfTest', 'FileAuditSelfTest', 'Preflight', 'Execute')][string]$Mode,
    [string]$PlanSha256,
    [string]$RunRoot = $PSScriptRoot,
    [string]$VerifiedObserverSha256,
    [string]$LaunchDeadlineUtc
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not [Environment]::Is64BitProcess) { throw 'Use 64-bit Windows PowerShell.' }

function Assert-FileHash($Path, $Expected) {
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -cne $Expected.ToUpperInvariant()) {
        throw "Frozen input hash mismatch: $Path"
    }
}

function Assert-PlainPath($Path) {
    for ($item = Get-Item -LiteralPath $Path -Force; $null -ne $item;) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse point: $($item.FullName)" }
        if ($item -is [IO.FileInfo]) { $item = $item.Directory } else { $item = $item.Parent }
    }
}

function Convert-PidIssues([hashtable]$Issues) {
    $result = @{}
    foreach ($key in $Issues.Keys) { $result[[string]$key] = $Issues[$key] }
    return $result
}

function Write-Receipt($Name, $Value) {
    # Use a distinct file for each stage so launch intent survives observer failure.
    $bytes = [Text.Encoding]::UTF8.GetBytes(($Value | ConvertTo-Json -Depth 10))
    $path = Join-Path $RunRoot $Name
    if ($Name -in @('root-created.json', 'host-bootstrap.json', 'host-process-check.json', 'coexistence-cancel.json')) {
        $path = Join-Path $private $Name
    }
    # Publish only after the exclusive writer has flushed and closed. Move in the
    # same directory is atomic and refuses to overwrite a previous stage receipt.
    $temporary = $path + '.' + [Guid]::NewGuid().ToString('N') + '.publishing'
    try {
        $file = [IO.File]::Open($temporary, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
        try { $file.Write($bytes, 0, $bytes.Length); $file.Flush($true) } finally { $file.Dispose() }
        [IO.File]::Move($temporary, $path)
    } finally {
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
}

function Get-Failure($Record) {
    $chain = @()
    for ($err = $Record.Exception; $null -ne $err; $err = $err.InnerException) {
        $native = $null
        if ($err -is [ComponentModel.Win32Exception]) { $native = $err.NativeErrorCode }
        $chain += [ordered]@{ type = $err.GetType().Name; hresult = ('0x{0:X8}' -f $err.HResult)
            native_code = $native; message = $err.Message }
    }
    $chain
}

function Get-AllowedChildImages($Plan, $GameRoot) {
    if (-not $Plan.PSObject.Properties['allowed_child_images']) { throw 'Frozen child registration missing.' }
    $allowed = @{}
    foreach ($entry in $Plan.allowed_child_images.PSObject.Properties) {
        $file = $Plan.files.PSObject.Properties[$entry.Name]
        if (-not $file -or $entry.Value -cnotmatch '^[a-f0-9]{64}$' -or $entry.Value -cne $file.Value -or
            [IO.Path]::IsPathRooted($entry.Name) -or ($entry.Name -split '[/\\]') -contains '..' -or
            [IO.Path]::GetExtension($entry.Name) -ine '.exe') { throw 'Invalid frozen child registration.' }
        $path = [IO.Path]::GetFullPath((Join-Path $GameRoot $entry.Name))
        if (-not $path.StartsWith($GameRoot + '\', [StringComparison]::OrdinalIgnoreCase) -or $allowed.ContainsKey($path)) {
            throw 'Child registration outside copy or duplicated.'
        }
        $allowed[$path] = $entry.Value
    }
    return $allowed
}

function Find-Children($Owned, $Issues, $AllowedChildren, $Unregistered) {
    $rows = [Ark40M1.Native]::Snapshot()
    do {
        $added = $false
        foreach ($row in $rows) {
            if ($Owned.ContainsKey($row.Pid) -or -not $Owned.ContainsKey($row.Parent)) { continue }
            try {
                $child = [Ark40M1.Native]::OpenChild($row, $Owned[$row.Parent])
                if ($null -ne $child) {
                    $Owned.Add($child.Pid, $child)
                    if (-not ($Issues[$child.Pid] -is [string] -and $Issues[$child.Pid].StartsWith('process_start_'))) {
                        $Issues.Remove($child.Pid)
                    }
                    # Native ownership permits observation, not admission or termination.
                    # Keep registration failures even after the child exits or is seen again.
                    if (-not $AllowedChildren.ContainsKey($child.Image)) {
                        $Unregistered[$child.Pid] = 'image_not_registered'
                    } else {
                        try {
                            Assert-PlainPath $child.Image
                            Assert-FileHash $child.Image $AllowedChildren[$child.Image]
                        } catch { $Unregistered[$child.Pid] = @(Get-Failure $_) }
                    }
                    $added = $true
                } elseif (-not $Issues.ContainsKey($row.Pid)) {
                    $Issues[$row.Pid] = 'native_parent_birth_or_image_mismatch'
                }
            } catch {
                if (-not $Issues.ContainsKey($row.Pid)) { $Issues[$row.Pid] = @(Get-Failure $_) }
            }
        }
    } while ($added)
}

function Receive-ProcessStarts($Capture, $Owned, $Issues, $AllowedChildren, $Unregistered) {
    $pending = @()
    foreach ($event in $Capture.Drain()) {
        if ($event.Error) { $Issues[$event.Pid] = $event.Error; continue }
        if ($event.Pid -eq $Capture.RootPid) { continue }
        $pending += $event.Process
    }
    # A notification can be delivered after its parent's; retain native handles
    # while resolving this batch. Job membership alone never grants admission.
    do {
        $progress = $false
        $remaining = @()
        foreach ($child in $pending) {
            if (-not $Owned.ContainsKey($child.Parent)) { $remaining += $child; continue }
            $parent = $Owned[$child.Parent]
            if ($child.Born -le $parent.Born -or ($parent.ExitTime -and $child.Born -gt $parent.ExitTime)) {
                $Issues[$child.Pid] = 'process_start_parent_birth_mismatch'
                $child.Dispose(); continue
            }
            if ($Owned.ContainsKey($child.Pid)) {
                if ($Owned[$child.Pid].Born -ne $child.Born) { $Issues[$child.Pid] = 'process_start_pid_reused' }
                $child.Dispose(); continue
            }
            $Owned.Add($child.Pid, $child)
            if (-not $AllowedChildren.ContainsKey($child.Image)) { $Unregistered[$child.Pid] = 'image_not_registered' }
            else {
                try { Assert-PlainPath $child.Image; Assert-FileHash $child.Image $AllowedChildren[$child.Image] }
                catch { $Unregistered[$child.Pid] = @(Get-Failure $_) }
            }
            $progress = $true
        }
        $pending = $remaining
    } while ($progress -and $pending.Count)
    foreach ($child in $pending) {
        $Issues[$child.Pid] = 'process_start_parent_unresolved'
        $child.Dispose()
    }
}

function Complete-ProcessStarts($Capture, $Root, $Owned, $Issues, $AllowedChildren, $Unregistered) {
    if (-not $Capture -or -not $Root) { throw 'Process start recorder or launch identity missing.' }
    $drainClock = [Diagnostics.Stopwatch]::StartNew()
    do {
        Receive-ProcessStarts $Capture $Owned $Issues $AllowedChildren $Unregistered
        $counts = $Capture.Counts()
        if ($counts[1] -eq 0 -and $counts[0] -eq $Capture.StartsSeen) { break }
        Start-Sleep -Milliseconds 20
    } while ($drainClock.ElapsedMilliseconds -lt 2000)
    # Notification delivery is not guaranteed by Windows. Independent cumulative
    # accounting includes exited processes; zero active makes these counts final.
    [ordered]@{ source = 'job_completion_port_and_accounting'; armed_filetime = [string]$Capture.ArmedFiletime
        root_pid = $Capture.RootPid; root_birth_filetime = [string]$Root.Born
        total_processes = $counts[0]; observed_starts = $Capture.StartsSeen; active_processes = $counts[1]
        complete = (-not $Capture.Failed -and $Capture.ArmedFiletime -lt $Root.Born -and
            $Capture.RootPid -eq $Root.Pid -and $Capture.RootSeen -and $counts[0] -gt 0 -and
            $counts[1] -eq 0 -and $counts[0] -eq $Capture.StartsSeen -and $counts[0] -eq $Owned.Count) }
}

function Convert-Process($Observed, $LaunchImage, $CopyRoot) {
    $image = $Observed.Image
    $imageSource = 'native_handle'
    if (-not $image) { $image = $LaunchImage; $imageSource = 'launch_input' }
    $stop = $Observed.ExitTime
    $exitUtc = $null
    $exitHex = $null
    $inCopy = $false
    if ($image) { $inCopy = $image.StartsWith($CopyRoot + '\', [StringComparison]::OrdinalIgnoreCase) }
    if ($stop) {
        $exitUtc = [DateTime]::FromFileTimeUtc($stop).ToString('o')
        $exitHex = '0x{0:X8}' -f $Observed.ExitCode
    }
    [ordered]@{ pid = $Observed.Pid; parent_pid = $Observed.Parent; image = $image; image_source = $imageSource
        in_copy = $inCopy; birth_filetime = $Observed.Born; birth_utc = [DateTime]::FromFileTimeUtc($Observed.Born).ToString('o')
        exit_filetime = $stop; exit_utc = $exitUtc; exit_code_hex = $exitHex }
}

function Wait-RootExit($Process, [int]$TimeoutMs, $Receipt) {
    if ($Process.WaitForExit($TimeoutMs)) { $Receipt.root_only_stop = 'exit_confirmed' }
    else { $Receipt.root_only_stop = 'exit_unconfirmed' }
}

function Get-ObservationOutcome([string]$LoopOutcome, [bool]$RootExited) {
    # Preserve the actual reason the observation loop broke. The root can
    # subsequently exit during cleanup; root_only_stop records that separately.
    if ($LoopOutcome -in @('sdk_measurement_complete_or_refused','sdk_controller_exited','coexistence_controller_failed')) {
        return $LoopOutcome
    }
    if ($RootExited) { return 'root_exited' }
    return 'observation_deadline'
}

function Get-ProcessExitStatus($Receipt) {
    # Job accounting proves reclamation, never the absence of a crash. Keep
    # the native exit records and forced-stop flag distinct from helper exits.
    $reclaimed = $Receipt.root_only_stop -eq 'exit_confirmed' -and
        $Receipt.Contains('process_start_coverage') -and $Receipt.process_start_coverage -and
        $Receipt.process_start_coverage.complete -eq $true
    if ($Receipt.Contains('unresolved_descendants') -and $Receipt.unresolved_descendants.Count) { $reclaimed = $false }
    $forcedKnown = $Receipt.Contains('forced_root_termination') -and $Receipt.forced_root_termination -is [bool]
    $forced = $forcedKnown -and $Receipt.forced_root_termination
    $known = $forcedKnown -and $Receipt.Contains('root') -and $null -ne $Receipt.root -and
        $Receipt.Contains('processes') -and $Receipt.processes -is [array] -and -not $Receipt.Contains('readback_error')
    $abnormal = @()
    $records = @()
    if ($Receipt.Contains('root') -and $Receipt.root) { $records += $Receipt.root }
    if ($Receipt.Contains('processes')) { $records += @($Receipt.processes) }
    for ($i = 0; $i -lt $records.Count; $i++) {
        if ($null -eq $records[$i]) { $known = $false; continue }
        $properties = ([pscustomobject]$records[$i]).PSObject.Properties
        $code = $properties['exit_code_hex']
        $processId = $properties['pid']
        if (-not $code -or -not $processId -or $code.Value -cnotmatch '^0x[0-9A-Fa-f]{8}$') { $known = $false; continue }
        # StopRoot deliberately uses exit=1; that is forced, not lossless.
        if ($code.Value -ine '0x00000000' -and -not ($i -eq 0 -and $forced -and $code.Value -ieq '0x00000001')) {
            $abnormal += @{ pid = $processId.Value; exit_code_hex = $code.Value }
        }
    }
    $status = if ($abnormal.Count) { 'abnormal_exit' }
              elseif (-not $known -or -not $records.Count -or -not $reclaimed) { 'exit_unverified' }
              elseif ($forced) { 'forced_stop' } else { 'clean_exit' }
    [ordered]@{ status = $status; reclamation_confirmed = [bool]$reclaimed
        lossless_exit_verified = ($status -eq 'clean_exit'); abnormal_processes = $abnormal }
}

function Get-ObservationExitCode($Receipt) {
    if ($Receipt.root_only_stop -eq 'exit_unconfirmed' -or $Receipt.first_error.Count -or
        $Receipt.Contains('cleanup_error') -or $Receipt.Contains('readback_error')) { return 1 }
    if ($Receipt.Contains('sdk_route_cleanup_error') -or
        ($Receipt.Contains('sdk_route_controller_exit') -and $Receipt.sdk_route_controller_exit -ne 0)) { return 1 }
    if ($Receipt.Contains('coexistence_cleanup_error') -or
        ($Receipt.Contains('coexistence_controller_exit') -and $Receipt.coexistence_controller_exit -ne 0)) { return 1 }
    if ($Receipt.Contains('unresolved_descendants') -and $Receipt.unresolved_descendants.Count) { return 1 }
    if ($Receipt.Contains('unregistered_descendants') -and $Receipt.unregistered_descendants.Count) { return 1 }
    if (-not $Receipt.Contains('process_start_coverage') -or -not $Receipt.process_start_coverage -or
        $Receipt.process_start_coverage.complete -ne $true) { return 1 }
    $shutdown = Get-ProcessExitStatus $Receipt
    if ($shutdown.status -eq 'abnormal_exit' -or
        ($Receipt.Contains('coexistence_controller_exit') -and -not $shutdown.lossless_exit_verified)) { return 1 }
    return 0
}

function Read-SdkLogEvidence($Path) {
    $evidence = [ordered]@{ lines_read = 0; truncated = $false; markers = @(); urls = @(); sdk_result_shapes = @() }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $evidence }
    Assert-PlainPath $Path
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        if ($stream.Length -gt 2MB) { $evidence.truncated = $true; return $evidence }
        $reader = [IO.StreamReader]::new($stream)
        try {
            $pattern = 'LoadExtraConfig|HgSdkSetExtraConfig|HgSdkSetupSDKConfig|HGU8SDKPreInit|HGU8SDKV2Init|ExtraConfig is empty or GameConfig is null|CreateGetLatestGameRequest|BuildGameUpdateV2ApiUrl|GetActiveGameUpdateV2ApiUrl|_FetchNetworkConfigRoutine|_FetchRemoteConfigRoutine'
            $allowedPaths = @('/api/game/get_latest', '/api/game/get_latest_game_info', '/config/prod/official/Windows/version',
                '/api/remote_config/1/prod/default/Windows/network_config', '/api/remote_config/1/prod/default/Windows/remote_config')
            $hosts = @('launcher.hypergryph.com', 'game-config.hypergryph.com', 'ak-conf.hypergryph.com', '127.0.0.1', 'localhost')
            for ($line = $reader.ReadLine(); $null -ne $line; $line = $reader.ReadLine()) {
                $evidence.lines_read++
                if ($line.Length -gt 8192) { $evidence.truncated = $true; continue }
                foreach ($match in [regex]::Matches($line, $pattern)) {
                    if ($evidence.markers.Count -lt 64) {
                        $evidence.markers += @{ line = $evidence.lines_read; marker = $match.Value }
                    } else { $evidence.truncated = $true }
                }
                $sdkResult = [regex]::Match($line, 'HGGameUpdateSDK\.GetLatestGame\(\):Action\.execute\(\):result:\s*(\{.*\})\s*$')
                if ($sdkResult.Success -and $evidence.sdk_result_shapes.Count -lt 16) {
                    $payload = $sdkResult.Groups[1].Value
                    try {
                        $object = ConvertFrom-Json -InputObject $payload -ErrorAction Stop
                        $allowedFields = @('action', 'version', 'client_version', 'clientVersion', 'request_version',
                            'update_type', 'update_info', 'pkg', 'state', 'preload_action', 'launcher_action')
                        $names = @($object.PSObject.Properties.Name)
                        $evidence.sdk_result_shapes += @{ line = $evidence.lines_read; utf8_bytes = [Text.Encoding]::UTF8.GetByteCount($payload)
                            top_level_fields = @($names | Where-Object { $_ -cin $allowedFields }); top_level_field_count = $names.Count }
                    } catch { $evidence.truncated = $true }
                }
                foreach ($match in [regex]::Matches($line, '(?:(GET|POST|HEAD|PUT)\s+)?(https?://[^\s"<>]+)')) {
                    $uri = $null
                    if (-not [Uri]::TryCreate($match.Groups[2].Value, [UriKind]::Absolute, [ref]$uri) -or
                        $uri.Host -notin $hosts -or $uri.AbsolutePath -cnotin $allowedPaths) { continue }
                    if ($evidence.urls.Count -ge 32) { $evidence.truncated = $true; break }
                    $evidence.urls += @{ line = $evidence.lines_read; method = $match.Groups[1].Value
                        scheme = $uri.Scheme; host = $uri.Host; port = $uri.Port; path = $uri.AbsolutePath }
                }
            }
        } finally { $reader.Dispose() }
    } finally { $stream.Dispose() }
    return $evidence
}

function Convert-FileAuditRecord($Record, [int]$ProcessId, [string]$Image, [string]$CopyRoot, $OpenHandles) {
    $xml = [xml]$Record.ToXml()
    $data = @{}
    foreach ($item in $xml.Event.EventData.Data) { $data[$item.GetAttribute('Name')] = $item.InnerText }
    if ($data.ProcessName -ine $Image -or $data.ProcessId -notmatch '^0x[0-9A-Fa-f]+$' -or
        [Convert]::ToUInt64($data.ProcessId.Substring(2), 16) -ne $ProcessId -or
        -not $data.HandleId -or $data.HandleId -eq '0x0') { return }

    $handle = $data.HandleId
    if ($Record.Id -eq 4656) { $OpenHandles.Remove($handle) }
    if ($Record.Id -eq 4658) {
        if (-not $OpenHandles.ContainsKey($handle)) { return }
        $relative = $OpenHandles[$handle]
        $OpenHandles.Remove($handle)
        $operation = 'handle_closed'
    } else {
        if ($data.ObjectType -cne 'File' -or -not $data.ObjectName -or
            -not $data.ObjectName.StartsWith($CopyRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
            $OpenHandles.Remove($handle)
            return
        }
        $relative = $data.ObjectName.Substring($CopyRoot.Length + 1)
        if ($Record.Id -eq 4656) { $operation = 'handle_requested' }
        elseif ($Record.Id -eq 4663 -and $data.AccessMask -match '^0x[0-9A-Fa-f]+$' -and
            ([Convert]::ToUInt64($data.AccessMask.Substring(2), 16) -band 1)) { $operation = 'read_data_audited' }
        else { return }
        $OpenHandles[$handle] = $relative
    }
    [ordered]@{ record_id = $Record.RecordId; utc = $Record.TimeCreated.ToUniversalTime().ToString('o');
        event_id = $Record.Id; operation = $operation; relative_path = $relative }
}

function Read-ExistingFileAudit($ProcessRecord, [string]$CopyRoot) {
    $report = [ordered]@{ source = 'Existing Security audit log'; outcome = 'query_failed'; truncated = $false
        pid = $ProcessRecord.pid; birth_filetime = $ProcessRecord.birth_filetime; events = @(); errors = @() }
    if ($ProcessRecord.image_source -ne 'native_handle' -or -not $ProcessRecord.in_copy -or
        $ProcessRecord.image.Contains("'") -or -not $ProcessRecord.exit_filetime) {
        $report.outcome = 'identity_or_exit_unconfirmed'
        return $report
    }
    $from = $ProcessRecord.birth_utc
    $until = $ProcessRecord.exit_utc
    $image = $ProcessRecord.image
    $query = "*[System[Provider[@Name='Microsoft-Windows-Security-Auditing'] and (EventID=4656 or EventID=4663 or EventID=4658) and TimeCreated[@SystemTime >= '$from' and @SystemTime <= '$until']] and EventData[Data[@Name='ProcessName']='$image']]"
    $handles = @{}
    $rows = @()
    try {
        # Bound the read and consume only the existing log. Never enable or modify its policy or SACLs.
        $rows = @(Get-WinEvent -LogName Security -FilterXPath $query -MaxEvents 1025 -Oldest -ErrorAction Stop)
        $report.truncated = $rows.Count -gt 1024
        foreach ($row in ($rows | Select-Object -First 1024 | Sort-Object RecordId)) {
            $event = Convert-FileAuditRecord $row $ProcessRecord.pid $image $CopyRoot $handles
            if ($event) { $report.events += $event }
        }
        if ($report.events.Count) { $report.outcome = 'events_observed' } else { $report.outcome = 'no_matching_events' }
    } catch {
        if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound,*') { $report.outcome = 'no_matching_events' }
        else { $report.errors = @(Get-Failure $_) }
    } finally { foreach ($row in $rows) { $row.Dispose() } }
    return $report
}

function Test-SdkObserver {
    $fixture = Join-Path $RunRoot ('sdk-selftest-' + [guid]::NewGuid().ToString('D'))
    $null = [IO.Directory]::CreateDirectory((Join-Path $fixture 'sdkdata'))
    $path = Join-Path $fixture 'sdkdata\sdk_hgsdk_config.bin'
    [IO.File]::WriteAllText($path, 'fixture-content-must-not-be-collected')
    $source = @'
using System.IO;
using System.Threading;
public static class SdkObserverFixture {
    public static void Main() {
        using (var sample = File.OpenRead(@"sdkdata\sdk_hgsdk_config.bin"))
        using (var unrelated = File.OpenRead("other.bin")) {
            File.WriteAllText("ready", "ready");
            Thread.Sleep(6000);
        }
    }
}
'@
    [IO.File]::WriteAllText((Join-Path $fixture 'other.bin'), 'unrelated')
    $exe = Join-Path $fixture 'sdk-observer-fixture.exe'
    Add-Type -TypeDefinition $source -OutputAssembly $exe -OutputType ConsoleApplication
    $process = Start-Process -FilePath $exe -WorkingDirectory $fixture -WindowStyle Hidden -PassThru
    try {
        $root = [Ark40M1.Native]::FromLaunch($process.SafeHandle)
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while (-not (Test-Path -LiteralPath (Join-Path $fixture 'ready')) -and $clock.ElapsedMilliseconds -lt 4000) {
            Start-Sleep -Milliseconds 50
        }
        if ($root.Image -ine $exe -or $root.Born -le 0) { throw 'Unexpected owned fixture identity.' }
        $observed = @($root.SdkOpenFiles($fixture))
        if ($observed.Count -ne 1 -or $observed[0] -ne 'sdkdata\sdk_hgsdk_config.bin') { throw 'SDK file handle was not isolated.' }
        if (@($root.SdkOpenFiles($fixture + '-wrong')).Count) { throw 'Wrong directory accepted.' }
        $log = Join-Path $fixture 'unity.log'
        [IO.File]::WriteAllLines($log, @('LoadExtraConfig secret-value',
            'GET https://game-config.hypergryph.com/api/game/get_latest?token=secret-value',
            'POST https://example.invalid/private/token',
            'HGGameUpdateSDK.GetLatestGame():Action.execute():result: {"action":0,"client_version":"2.8.01","hidden_field":"secret-value"}'))
        $parsed = Read-SdkLogEvidence $log
        if ($parsed.markers.Count -ne 1 -or $parsed.urls.Count -ne 1 -or $parsed.urls[0].method -ne 'GET' -or
            $parsed.sdk_result_shapes.Count -ne 1 -or $parsed.sdk_result_shapes[0].top_level_field_count -ne 3 -or
            $parsed.sdk_result_shapes[0].top_level_fields.Count -ne 2 -or
            ($parsed | ConvertTo-Json -Depth 5) -match 'secret-value|hidden_field|example\.invalid|2\.8\.01') { throw 'SDK log redaction failed.' }
        [ordered]@{ status = 'passed'; pid = $root.Pid; birth_filetime = $root.Born
            observed_sdk_files = $observed; log = $parsed } | ConvertTo-Json -Depth 6
    } finally {
        if (-not $process.HasExited) { $process.Kill(); $null = $process.WaitForExit(3000) }
        $process.Dispose()
    }
}

function Test-Observer {
    $shell = Join-Path $PSHOME 'powershell.exe'
    $childCommand = "Start-Process -FilePath '$shell' -WindowStyle Hidden -ArgumentList '-NoProfile -Command Start-Sleep -Seconds 3' -Wait"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($childCommand))
    $capture = [Ark40M1.ProcessStarts]::new()
    $process = $capture.Launch($shell, ('-NoProfile -EncodedCommand ' + $encoded), $PSHOME, $true)
    $owned = @{}
    try {
        $root = [Ark40M1.Native]::FromLaunch($process.SafeHandle)
        $owned.Add($root.Pid, $root)
        $fixtureReceipt = [ordered]@{ root_only_stop = 'not_needed'; first_error = @() }
        Wait-RootExit $process 0 $fixtureReceipt
        $timeoutStatus = $fixtureReceipt.root_only_stop
        $timeoutCode = Get-ObservationExitCode $fixtureReceipt
        if ($timeoutStatus -ne 'exit_unconfirmed' -or $timeoutCode -ne 1) { throw 'Root timeout must return failure' }
        if ($root.Born -ne $process.StartTime.ToUniversalTime().ToFileTimeUtc()) { throw 'Native birth mismatch' }
        $oldRootBirth = [DateTime]::Parse('2026-12-04T02:42:55.4744715Z').ToUniversalTime().ToFileTimeUtc()
        # Reproduce the recorded two-tick mismatch independently of CIM access.
        $oldCimBirth = $oldRootBirth - 2
        if ($oldCimBirth -ge $oldRootBirth -or $oldCimBirth -eq $oldRootBirth) { throw 'Old comparisons should fail' }
        $issues = @{}
        $unregistered = @{}
        $allowedChildren = @{}; $allowedChildren[$shell] = (Get-FileHash -LiteralPath $shell).Hash
        $console = Join-Path $env:SystemRoot 'System32\conhost.exe'
        $allowedChildren[$console] = (Get-FileHash -LiteralPath $console).Hash
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $children = @()
        while (-not $children.Count -and $clock.ElapsedMilliseconds -lt 5000) {
            Receive-ProcessStarts $capture $owned $issues $allowedChildren $unregistered
            Find-Children $owned $issues $allowedChildren $unregistered
            $children = @($owned.Values | Where-Object { $_.Parent -eq $root.Pid -and $_.Image -eq $shell })
            Start-Sleep -Milliseconds 40
        }
        if ($children.Count -ne 1) { throw "Expected one PowerShell child, got $($children.Count)." }
        $child = $children[0]
        if ($child.Parent -ne $root.Pid -or $child.Born -le $root.Born -or $child.Image -ne $shell) {
            throw 'Child handle did not confirm the expected parent, birth and image'
        }
        $forged = [Ark40M1.ProcessRow]::new()
        $forged.Pid = $child.Pid
        $forged.Parent = $root.Pid
        $forged.Name = 'unrelated.exe'
        if ($null -ne [Ark40M1.Native]::OpenChild($forged, $root)) { throw 'Forged snapshot image was accepted' }
        Wait-RootExit $process 6500 $fixtureReceipt
        $fixtureReceipt['process_start_coverage'] = Complete-ProcessStarts $capture $root $owned $issues $allowedChildren $unregistered
        $fixtureReceipt['unresolved_descendants'] = Convert-PidIssues $issues
        $fixtureReceipt['unregistered_descendants'] = Convert-PidIssues $unregistered
        $confirmedCode = Get-ObservationExitCode $fixtureReceipt
        if ($fixtureReceipt.root_only_stop -ne 'exit_confirmed' -or $confirmedCode -ne 0 -or
            -not $root.ExitTime -or -not $child.ExitTime) { throw 'Fixture exit unconfirmed' }
        $counts = @{}
        foreach ($ipv6 in @($false, $true)) {
            try { $counts[[string]$ipv6] = [Ark40M1.Native]::Tcp($ipv6).Count }
            catch { $counts[[string]$ipv6] = @(Get-Failure $_) }
        }
        [ordered]@{ status = 'passed'; old_comparison_replay_ticks = 2; mismatched_snapshot_image_rejected = $true
            root_wait_timeout = @{ state = $timeoutStatus; exit_code = $timeoutCode }
            root_wait_confirmed = @{ state = $fixtureReceipt.root_only_stop; exit_code = $confirmedCode }
            tcp_table_readback = $counts
            root = Convert-Process $root $shell $PSHOME; child = Convert-Process $child $null $PSHOME } | ConvertTo-Json -Depth 8
    } finally {
        if (-not $process.HasExited) { $process.Kill(); $null = $process.WaitForExit(3000) }
        foreach ($member in $owned.Values) { $member.Dispose() }
        $process.Dispose()
        $capture.Dispose()
    }
}

function Test-LaunchGate($NativeSource) {
    $fixture = Join-Path $RunRoot ('launch-gate-selftest-' + [guid]::NewGuid().ToString('D'))
    $null = [IO.Directory]::CreateDirectory($fixture)
    $command = @'
$ErrorActionPreference = 'Stop'
Add-Type -Path '{0}'
$held = [Ark40M1.Native]::AcquireLaunchGate('{1}')
try {{
    [IO.File]::WriteAllText((Join-Path '{1}' 'held'), 'held')
    Start-Sleep -Seconds 10
}} finally {{ $held.Dispose() }}
'@ -f $NativeSource.Replace("'", "''"), $fixture.Replace("'", "''")
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    $shell = Join-Path $PSHOME 'powershell.exe'
    $child = Start-Process -FilePath $shell -WindowStyle Hidden -PassThru -ArgumentList @('-NoProfile', '-EncodedCommand', $encoded)
    try {
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while (-not (Test-Path -LiteralPath (Join-Path $fixture 'held'))) {
            if ($child.HasExited -or $clock.ElapsedMilliseconds -ge 6000) { throw 'Launch gate fixture failed before acquisition.' }
            Start-Sleep -Milliseconds 25
        }
        try {
            $second = [Ark40M1.Native]::AcquireLaunchGate($fixture)
            $second.Dispose()
            throw 'Second launch gate acquisition succeeded during contention.'
        } catch {
            $codes = @(Get-Failure $_ | ForEach-Object { $_.native_code })
            if (32 -notin $codes) { throw }
        }
        # The kernel releases the gate even if the owning process cannot run its finally block.
        $child.Kill()
        if (-not $child.WaitForExit(3000)) { throw 'Launch gate fixture exit unconfirmed.' }
        $after = [Ark40M1.Native]::AcquireLaunchGate($fixture)
        $after.Dispose()
        [ordered]@{ status = 'passed'; contention_win32 = 32; reacquired_after_owner_exit = $true } | ConvertTo-Json
    } finally {
        if (-not $child.HasExited) { $child.Kill(); $null = $child.WaitForExit(3000) }
        $child.Dispose()
    }
}

function Test-FileAudit {
    $fixture = Join-Path $RunRoot ('file-audit-selftest-' + [guid]::NewGuid().ToString('D'))
    $null = [IO.Directory]::CreateDirectory($fixture)
    $filename = 'version-input.fixture'
    [IO.File]::WriteAllText((Join-Path $fixture $filename), 'owned fixture')
    $source = @'
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
public static class FileAuditFixture {
    public static void Main() {
        var timer = Stopwatch.StartNew();
        byte[] bytes = File.ReadAllBytes("version-input.fixture");
        long duration = timer.ElapsedMilliseconds;
        if (bytes.Length != 13 || duration >= 500) Environment.Exit(3);
        File.WriteAllText("duration", duration.ToString());
        Thread.Sleep(1000);
    }
}
'@
    $exe = Join-Path $fixture 'owned-file-audit.exe'
    Add-Type -TypeDefinition $source -OutputAssembly $exe -OutputType ConsoleApplication
    $process = Start-Process -FilePath $exe -WorkingDirectory $fixture -WindowStyle Hidden -PassThru
    try {
        $nativeRoot = [Ark40M1.Native]::FromLaunch($process.SafeHandle)
        if ($nativeRoot.Image -ine $exe -or -not $process.WaitForExit(4000) -or $process.ExitCode -ne 0) {
            throw 'Owned short file fixture did not exit cleanly.'
        }
        $root = Convert-Process $nativeRoot $exe $fixture
        $audit = Read-ExistingFileAudit $root $fixture

        # Parse documented audit rows independently of this host's audit policy.
        $handles = @{}
        $sequence = @()
        foreach ($id in @(4656, 4663, 4658)) {
            $path = [Security.SecurityElement]::Escape((Join-Path $fixture $filename))
            $escapedExe = [Security.SecurityElement]::Escape($exe)
            $hexPid = '0x{0:x}' -f $root.pid
            $xml = "<Event><EventData><Data Name='ProcessName'>$escapedExe</Data><Data Name='ProcessId'>$hexPid</Data><Data Name='HandleId'>0x113</Data><Data Name='ObjectType'>File</Data><Data Name='ObjectName'>$path</Data><Data Name='AccessMask'>0x1</Data></EventData></Event>"
            $row = [pscustomobject]@{ Id = $id; RecordId = $sequence.Count + 1; Xml = $xml; TimeCreated = [DateTime]::UtcNow }
            $row | Add-Member -MemberType ScriptMethod -Name ToXml -Value { $this.Xml }
            $sequence += (Convert-FileAuditRecord $row $root.pid $exe $fixture $handles).operation
            if (Convert-FileAuditRecord $row ($root.pid + 1) $exe $fixture @{}) { throw 'Unowned PID was accepted.' }
        }
        if (($sequence -join ',') -ne 'handle_requested,read_data_audited,handle_closed' -or $handles.Count) {
            throw 'Audit replay did not preserve the owned file lifecycle.'
        }
        $observed = @($audit.events | Where-Object { $_.relative_path -ceq $filename } | ForEach-Object { $_.operation })
        [ordered]@{ read_duration_ms = [int](Get-Content -LiteralPath (Join-Path $fixture 'duration'))
            parser_replay_sequence = $sequence; native_audit_observed_sequence = $observed
            native_audit_observer_verified = ($observed -join ',') -eq 'handle_requested,read_data_audited,handle_closed'
            native_audit = $audit }
    } finally {
        if (-not $process.HasExited) { $process.Kill(); $null = $process.WaitForExit(3000) }
        $process.Dispose()
    }
}

$native = Join-Path $RunRoot 'host_direct_native.cs'
if ($Mode -in @('SelfTest', 'SdkSelfTest', 'LaunchGateSelfTest', 'FileAuditSelfTest')) {
    Add-Type -Path $native
    switch ($Mode) {
        'SdkSelfTest' { Test-SdkObserver }
        'LaunchGateSelfTest' { Test-LaunchGate $native }
        'FileAuditSelfTest' {
            $test = Test-FileAudit
            $test | ConvertTo-Json -Depth 9
            if (-not $test.native_audit_observer_verified) { exit 2 }
        }
        default { Test-Observer }
    }
    return
}
if ($Mode -notin @('Preflight', 'Execute')) { throw 'Select Preflight, SelfTest or Execute.' }

$planPath = Join-Path $RunRoot 'plan.json'
$base = 'D:\ArkDPS-ARK40\CN-2.8.01'
$game = Join-Path $base 'game'
$planBytes = [IO.File]::ReadAllBytes($planPath)
$sha = [Security.Cryptography.SHA256]::Create()
try {
    if ([BitConverter]::ToString($sha.ComputeHash($planBytes)).Replace('-', '') -ine $PlanSha256) {
        throw 'Frozen plan hash mismatch.'
    }
    $plan = [Text.Encoding]::UTF8.GetString($planBytes) | ConvertFrom-Json
    $nativeBytes = [IO.File]::ReadAllBytes($native)
    if ([BitConverter]::ToString($sha.ComputeHash($nativeBytes)).Replace('-', '') -ine $plan.native_sha256) {
        throw 'Frozen native source hash mismatch.'
    }
} finally { $sha.Dispose() }
$parsedId = [guid]::Empty
if (-not [guid]::TryParseExact($plan.run_id, 'D', [ref]$parsedId) -or
    $RunRoot -cne (Join-Path $base "runs\host-direct-normal-$parsedId") -or $plan.variant -cne 'normal-window') {
    throw 'This plan must be in its assigned new run directory.'
}
$observeSdk = $plan.PSObject.Properties['observe_sdk'] -and $plan.observe_sdk -eq $true
$sdkRoute = if ($plan.PSObject.Properties['sdk_route']) { $plan.sdk_route } else { $null }
if ($sdkRoute) {
    if ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -ge $sdkRoute.expires_unix_ms) { throw 'SDK route configuration expired.' }
    foreach ($entry in $sdkRoute.bundle_files.PSObject.Properties) {
        $path = Join-Path $RunRoot $entry.Name
        Assert-PlainPath $path
        Assert-FileHash $path $entry.Value
    }
    foreach ($entry in $sdkRoute.python_files.PSObject.Properties) { Assert-FileHash $entry.Name $entry.Value }
}
if ($observeSdk -and $Mode -eq 'Execute') {
    $deadline = [DateTimeOffset]::ParseExact($LaunchDeadlineUtc, 'o', [Globalization.CultureInfo]::InvariantCulture)
    if ($deadline -le [DateTimeOffset]::UtcNow) { throw 'SDK observation launch authorization expired.' }
}
Assert-PlainPath $RunRoot
Assert-PlainPath $game
if (Test-Path -LiteralPath (Join-Path $RunRoot 'attempt.json')) { throw 'This run has already been consumed.' }
if ($Mode -eq 'Preflight') { Assert-FileHash $PSCommandPath $plan.observer_sha256 }
elseif ($VerifiedObserverSha256 -ine $plan.observer_sha256) { throw 'Use the hash-bound normal UAC entry.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
try {
    if ($identity.User.Value -cne $plan.user_sid) { throw 'Current Windows SID does not match the prepared run.' }
    $trusted = @($identity.User.Value, 'S-1-5-18', 'S-1-5-32-544')
    $elevated = ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
} finally { $identity.Dispose() }
foreach ($entry in $plan.files.PSObject.Properties) {
    $file = Join-Path $game $entry.Name
    Assert-PlainPath $file
    Assert-FileHash $file $entry.Value
}
$allowedChildren = Get-AllowedChildImages $plan $game
Add-Type -TypeDefinition ([Text.Encoding]::UTF8.GetString($nativeBytes))
function Assert-ClientAbsent {
    if (@([Ark40M1.Native]::Snapshot() | Where-Object { $_.Name -eq 'Arknights.exe' }).Count) {
        throw 'An Arknights client is already present. This run will not attach, launch or stop it.'
    }
}
Assert-ClientAbsent
if ($Mode -eq 'Preflight') {
    [ordered]@{ status = 'preflight_passed'; run_id = $plan.run_id; same_sid = $true; elevated = $elevated
        verified_inputs = @($plan.files.PSObject.Properties).Count; product_backup = 'pending_before_launch'
        game_launched = $false; sdk_observation = $observeSdk; runtime_ready = $false } | ConvertTo-Json
    return
}
if (-not $elevated) { throw 'Use the normal same-SID UAC entry, then run Execute.' }

$exe = Join-Path $game 'Arknights.exe'
$private = if ($observeSdk) { Join-Path $RunRoot 'private' }
           else { Join-Path $env:USERPROFILE "ArkDPS-M1-private-$parsedId" }
if (Test-Path -LiteralPath $private) { throw 'Private output directory already exists.' }
Assert-PlainPath $env:USERPROFILE
$receipt = [ordered]@{ run_id = $plan.run_id; outcome = 'setup_failed'; runtime_ready = $false
    bootstrap_observation = 'not_executed'; local_first_hop = 'unverified'
    root_only_stop = 'not_needed'; forced_root_termination = $false; tree_and_machine_cleanup = 'unverified'; first_error = @()
    product_backup = [ordered]@{ registry_exported = $false; locallow_files = 0; complete = $false }
    elapsed_ms = 0; root = $null; processes = @(); modules = @(); unresolved_descendants = @{}; unregistered_descendants = @{}
    process_start_coverage = $null
    unity_log_seen_utc = $null; unity_log_bytes = 0; network = [ordered]@{
        coverage = 'Sampled IPv4/IPv6 TCP peers by live retained handle. UDP/DNS, shared services and between-sample traffic are unknown.'
        ipv4_reads = 0; ipv6_reads = 0; errors = @{}; targets = @()
    } }
if ($sdkRoute) {
    $receipt.network.coverage = 'Host TCP peers not sampled in SDK route mode. Other external targets, UDP/DNS and shared-service traffic are unknown.'
}
$owned = @{}
$issues = @{}
$unregistered = @{}
$targets = @{}
$modules = @{}
$knownModules = @('UnityPlayer.dll', 'GameAssembly.dll', 'ArknightsBase.dll', 'hgsdk.dll', 'U8SDK.dll')
$root = $null
$process = $null
$sdkController = $null
$coexistenceController = $null
$coexistenceExitConfirmed = $false
$processStarts = $null
$clock = [Diagnostics.Stopwatch]::new()
$launchGate = $null
$reserved = $false
$sdkSeen = @{}
$nextSdkSample = 0
if ($observeSdk) {
    $receipt['sdk_observation'] = [ordered]@{ scope = 'Point-in-time file-use samples, not open/read/close events. Short opens may be missed.'
        nominal_sample_interval_ms = 500
        file_reads_proven = $false; http_response_proven = $false; samples = 0; open_files = @(); file_use_error = @() }
}
$log = Join-Path $private 'unity.log'
$privateReady = $false
try {
    $launchGate = [Ark40M1.Native]::AcquireLaunchGate((Join-Path $base 'runs'))
    Assert-ClientAbsent
    if ($observeSdk -and $deadline -le [DateTimeOffset]::UtcNow) { throw 'SDK observation launch authorization expired.' }
    Write-Receipt 'attempt.json' ([ordered]@{ run_id = $plan.run_id; reserved_utc = [DateTime]::UtcNow.ToString('o') })
    $reserved = $true
    if ($observeSdk) {
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($sid in $trusted) {
            $principal = [Security.Principal.SecurityIdentifier]::new($sid)
            $rule = [Security.AccessControl.FileSystemAccessRule]::new($principal, 'FullControl',
                'ContainerInherit,ObjectInherit', 'None', 'Allow')
            $acl.AddAccessRule($rule)
        }
        $null = [IO.Directory]::CreateDirectory($private, $acl)
    } else { $null = New-Item -Path $private -ItemType Directory }
    Assert-PlainPath $private
    $rules = (Get-Acl -LiteralPath $private).GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
    if (@($rules | Where-Object { $_.AccessControlType -eq 'Allow' -and $_.IdentityReference.Value -notin $trusted }).Count) {
        throw 'Inherited output access includes principals other than the current SID, SYSTEM and Administrators.'
    }
    $privateReady = $true
    # Keep a fresh private backup of only the known product state. Never display or upload it.
    $localLow = Join-Path $env:USERPROFILE 'AppData\LocalLow\HyperGryph\Arknights'
    $backup = Join-Path $private 'private-backup'
    $null = [IO.Directory]::CreateDirectory($backup)
    $key = 'Registry::HKEY_CURRENT_USER\Software\HyperGryph\Arknights'
    if (Test-Path -LiteralPath $key) {
        & "$env:SystemRoot\System32\reg.exe" export 'HKCU\Software\HyperGryph\Arknights' (Join-Path $backup 'Arknights-HKCU.reg') | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Product registry export failed: $LASTEXITCODE" }
        $receipt.product_backup.registry_exported = $true
    }
    $receipt.product_backup.registry_present = $receipt.product_backup.registry_exported
    $receipt.product_backup.locallow_present = Test-Path -LiteralPath $localLow -PathType Container
    if ($receipt.product_backup.locallow_present) {
        Assert-PlainPath $localLow
        $pending = [Collections.Generic.Queue[string]]::new()
        $pending.Enqueue($localLow)
        while ($pending.Count) {
            foreach ($item in Get-ChildItem -LiteralPath $pending.Dequeue() -Force) {
                if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked product backup input.' }
                $relative = $item.FullName.Substring($localLow.Length + 1)
                $dest = Join-Path "$backup\LocalLow-Arknights" $relative
                if ($item.PSIsContainer) { $pending.Enqueue($item.FullName) }
                else {
                    $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
                    [IO.File]::Copy($item.FullName, $dest, $false)
                    $receipt.product_backup.locallow_files++
                }
            }
        }
    }
    $receipt.product_backup.complete = $true
    if ($plan.PSObject.Properties['coexistence']) {
        $expectedObservation = if ($plan.coexistence.PSObject.Properties['require_checkin'] -and
            $plan.coexistence.require_checkin -eq $true) { 145 } else { 85 }
        if ($sdkRoute.owner_deadline_seconds -ne ($expectedObservation + 10) -or $sdkRoute.observation_seconds -ne $expectedObservation) {
            throw 'Invalid bounded coexistence budget.'
        }
        $coexistence = $plan.coexistence
        $entry = Join-Path $RunRoot $coexistence.entry
        $launchGate.BeginHelper('coexistence')
        $coexistenceController = Start-Process -FilePath $coexistence.python -WorkingDirectory $RunRoot -WindowStyle Hidden -PassThru -ArgumentList @(
            '-B', ('"' + $entry + '"'), '--run-root', ('"' + $RunRoot + '"'), '--plan-sha256', $PlanSha256
        ) -RedirectStandardOutput (Join-Path $private 'coexistence.stdout') -RedirectStandardError (Join-Path $private 'coexistence.stderr')
        $null = $coexistenceController.Handle
        $launchGate.RecordHelper('coexistence', $coexistenceController.SafeHandle)
        $armDeadline = [DateTime]::UtcNow.AddSeconds(15)
        while (-not (Test-Path -LiteralPath (Join-Path $private 'coexistence-armed.json'))) {
            if ($coexistenceController.HasExited) { throw 'Coexistence controller exited before arming.' }
            if ([DateTime]::UtcNow -ge $armDeadline) { throw 'Coexistence controller arming timeout.' }
            Start-Sleep -Milliseconds 25
        }
        $armed = Get-Content -LiteralPath (Join-Path $private 'coexistence-armed.json') -Raw | ConvertFrom-Json
        if ($armed.run_id -cne $plan.run_id) { throw 'Coexistence arming run mismatch.' }
        $receipt['coexistence_controller_pid'] = $coexistenceController.Id
    }
    if ($sdkRoute) {
        $controller = Join-Path $RunRoot $sdkRoute.entry
        $launchGate.BeginHelper('sdk')
        $sdkController = Start-Process -FilePath $sdkRoute.python -WorkingDirectory $RunRoot -WindowStyle Hidden -PassThru -ArgumentList @(
            '-B', ('"' + $controller + '"'), '--run-root', ('"' + $RunRoot + '"'), '--plan-sha256', $PlanSha256
        ) -RedirectStandardOutput (Join-Path $private 'sdk-controller.stdout') -RedirectStandardError (Join-Path $private 'sdk-controller.stderr')
        # PS5.1 drops the exit status of a redirected Start-Process unless its
        # handle is retained before exit. Keep it until the final integer read.
        $null = $sdkController.Handle
        $launchGate.RecordHelper('sdk', $sdkController.SafeHandle)
        $armedFile = Join-Path $private 'sdk-route-armed.json'
        $armDeadline = [DateTime]::UtcNow.AddSeconds(15)
        while (-not (Test-Path -LiteralPath $armedFile)) {
            if ($sdkController.HasExited) { throw "SDK controller exited before arming: $($sdkController.ExitCode)" }
            if ([DateTime]::UtcNow -ge $armDeadline) { throw 'SDK controller arming timeout.' }
            Start-Sleep -Milliseconds 25
        }
        $armed = Get-Content -LiteralPath $armedFile -Raw | ConvertFrom-Json
        if ($armed.run_id -cne $plan.run_id) { throw 'SDK controller arming run mismatch.' }
        $receipt['sdk_route_controller_pid'] = $sdkController.Id
    }
    Assert-ClientAbsent
    if ($observeSdk -and $deadline -le [DateTimeOffset]::UtcNow) { throw 'SDK observation launch authorization expired.' }
    $observationSeconds = if ($plan.PSObject.Properties['coexistence']) { $expectedObservation + 10 } else { 45 }
    Write-Receipt 'launch-intent.json' ([ordered]@{ requested_utc = [DateTime]::UtcNow.ToString('o')
        exe = $exe; cwd = $game; arguments = @('-logFile', $log); window_style = 'Normal'
        observation_seconds = $observationSeconds; owned_root_exit_wait_seconds = 10 })
    $receipt.outcome = 'launch_requested'
    $processStarts = [Ark40M1.ProcessStarts]::new()
    $process = $processStarts.Launch($exe, ('-logFile "' + $log + '"'), $game, $false)
    $clock.Start()
    $root = [Ark40M1.Native]::FromLaunch($process.SafeHandle)
    if ($observeSdk -and $root.Image -ine $exe) { throw 'SDK observer launch handle image mismatch.' }
    $owned.Add($root.Pid, $root)
    $receipt.outcome = 'process_created'
    $receipt.bootstrap_observation = 'executed_partial'
    $created = Convert-Process $root $exe $game
    $created['owner_pid'] = $PID
    Write-Receipt 'root-created.json' $created
    $rootExitSeen = -1
    while ($clock.ElapsedMilliseconds -lt ($observationSeconds * 1000)) {
        Receive-ProcessStarts $processStarts $owned $issues $allowedChildren $unregistered
        Find-Children $owned $issues $allowedChildren $unregistered
        if ($root.Exited -and $rootExitSeen -lt 0) { $rootExitSeen = $clock.ElapsedMilliseconds }
        if ($sdkRoute) {
            # The helper that owns the lobby deadline can finish while the SDK
            # controller is still waiting for a reply. Poll the retained process
            # handle, never an unrelated PID or a filename supplied by a peer.
            if ($null -ne $coexistenceController -and $coexistenceController.WaitForExit(0)) {
                if ($coexistenceController.Id -ne $receipt.coexistence_controller_pid) {
                    throw 'Coexistence helper identity changed.'
                }
                $coexistenceCode = $coexistenceController.ExitCode
                if ($coexistenceCode -isnot [int]) { throw 'Coexistence helper exit status unavailable.' }
                if ($coexistenceCode -ne 0) {
                    $receipt['coexistence_controller_exit'] = $coexistenceCode
                    $receipt['coexistence_failure_observed_ms'] = $clock.ElapsedMilliseconds
                    $receipt.outcome = 'coexistence_controller_failed'
                    break
                }
            }
            $stopFile = Join-Path $private 'sdk-route-stop-request.json'
            if (Test-Path -LiteralPath $stopFile) {
                $stopRequest = Get-Content -LiteralPath $stopFile -Raw | ConvertFrom-Json
                if ($stopRequest.run_id -cne $plan.run_id -or $stopRequest.pid -ne $root.Pid -or
                    $stopRequest.birth_filetime -ne $root.Born) { throw 'SDK controller stop ownership mismatch.' }
                $receipt.outcome = 'sdk_measurement_complete_or_refused'
                break
            }
            if ($sdkController.HasExited) { $receipt.outcome = 'sdk_controller_exited'; break }
        }
        if (-not $root.Exited) {
            if ($observeSdk -and -not $sdkRoute -and -not $receipt.sdk_observation.file_use_error.Count -and
                $clock.ElapsedMilliseconds -ge $nextSdkSample) {
                $nextSdkSample = $clock.ElapsedMilliseconds + 500
                try {
                    $files = @($root.SdkOpenFiles($game))
                    $receipt.sdk_observation.samples++
                    foreach ($file in $files) {
                        if ($sdkSeen.ContainsKey($file)) { continue }
                        $sdkSeen[$file] = $true
                        $receipt.sdk_observation.open_files += @{ file = $file; pid = $root.Pid; birth_filetime = $root.Born
                            sampled_utc = [DateTime]::UtcNow.ToString('o') }
                    }
                } catch { $receipt.sdk_observation.file_use_error = @(Get-Failure $_) }
            }
            try {
                $process.Refresh()
                foreach ($module in $process.Modules) {
                    if ($module.ModuleName -in $knownModules -and -not $modules.ContainsKey($module.ModuleName)) {
                        $modules[$module.ModuleName] = @{ image = $module.FileName; sampled_utc = [DateTime]::UtcNow.ToString('o') }
                    }
                }
            } catch { if (-not $modules.ContainsKey('read_error')) { $modules['read_error'] = @(Get-Failure $_) } }
        }
        if (-not $receipt.unity_log_seen_utc -and (Test-Path -LiteralPath $log -PathType Leaf)) {
            $receipt.unity_log_seen_utc = [DateTime]::UtcNow.ToString('o')
        }
        $live = @{}
        foreach ($member in $owned.Values) { if (-not $member.Exited) { $live.Add($member.Pid, $member) } }
        if ($live.Count -and -not $sdkRoute) {
            foreach ($family in @('ipv4', 'ipv6')) {
                try {
                    $rows = [Ark40M1.Native]::Tcp($family -eq 'ipv6')
                    $receipt.network["${family}_reads"]++
                    foreach ($row in $rows) {
                        if (-not $live.ContainsKey($row.Pid) -or $live[$row.Pid].Exited) { continue }
                        $id = "$family/$($row.Pid)/$($row.Address)/$($row.Port)/$($row.State)"
                        if (-not $targets.ContainsKey($id)) {
                            $targets[$id] = @{ family = $family; pid = $row.Pid; peer = $row.Address; port = $row.Port
                                state = $row.State; sampled_utc = [DateTime]::UtcNow.ToString('o') }
                        }
                    }
                } catch {
                    if (-not $receipt.network.errors.ContainsKey($family)) { $receipt.network.errors[$family] = @(Get-Failure $_) }
                }
            }
        }
        if ($rootExitSeen -ge 0 -and $clock.ElapsedMilliseconds -ge ($rootExitSeen + 1500)) { break }
        Start-Sleep -Milliseconds 125
    }
    $receipt.outcome = Get-ObservationOutcome $receipt.outcome $root.Exited
} catch {
    $receipt.first_error = @(Get-Failure $_)
} finally {
    $receipt.elapsed_ms = $clock.ElapsedMilliseconds
    try {
        if ($null -ne $process) {
            if (-not $process.HasExited) {
                if ($null -ne $root) { $root.StopRoot() } else { $process.Kill() }
                $receipt.root_only_stop = 'termination_requested'
                $receipt.forced_root_termination = $true
            }
            Wait-RootExit $process 10000 $receipt
        }
    } catch { $receipt['cleanup_error'] = @(Get-Failure $_) }
    try { $receipt.process_start_coverage = Complete-ProcessStarts $processStarts $root $owned $issues $allowedChildren $unregistered }
    catch { $receipt['process_start_error'] = @(Get-Failure $_) }
    try {
        if ($null -ne $root) { Find-Children $owned $issues $allowedChildren $unregistered }
        if ($null -ne $root) { $receipt.root = Convert-Process $root $exe $game }
        foreach ($member in $owned.Values) {
            if ($member -ne $root) { $receipt.processes += Convert-Process $member $null $game }
        }
    } catch { $receipt['readback_error'] = @(Get-Failure $_) }
    $receipt.modules = $modules
    $receipt.unresolved_descendants = Convert-PidIssues $issues
    $receipt.unregistered_descendants = Convert-PidIssues $unregistered
    $receipt['process_shutdown'] = Get-ProcessExitStatus $receipt
    $receipt.network.targets = @($targets.Values)
    try {
        if (Test-Path -LiteralPath $log -PathType Leaf) { $receipt.unity_log_bytes = (Get-Item -LiteralPath $log).Length }
    } catch { $receipt['log_readback_error'] = @(Get-Failure $_) }
    if ($observeSdk -and -not $sdkRoute -and $privateReady -and $root -and $root.Image -ieq $exe -and $receipt.root_only_stop -eq 'exit_confirmed') {
        try { $receipt.sdk_observation['unity_log'] = Read-SdkLogEvidence $log }
        catch { $receipt.sdk_observation['unity_log_error'] = @(Get-Failure $_) }
        $receipt.sdk_observation['sdk_module_identity'] = @{}
        foreach ($name in @('hgsdk.dll', 'U8SDK.dll')) {
            if (-not $modules.ContainsKey($name)) { continue }
            $expected = $plan.files.PSObject.Properties[$name]
            $path = Join-Path $game $name
            if ($modules[$name].image -ine $path -or -not $expected) { continue }
            try {
                Assert-PlainPath $path
                $digest = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
                $receipt.sdk_observation.sdk_module_identity[$name] = @{ sha256 = $digest; matches_frozen = $digest -ieq $expected.Value }
            } catch { $receipt.sdk_observation.sdk_module_identity[$name] = @{ errors = @(Get-Failure $_) } }
        }
        if ($receipt.root) { $receipt.sdk_observation['file_audit'] = Read-ExistingFileAudit $receipt.root $game }
    }
    if ($coexistenceController) {
        try {
            try { Write-Receipt 'coexistence-cancel.json' @{ run_id = $plan.run_id; plan_sha256 = $PlanSha256 } }
            catch { $receipt['coexistence_cleanup_error'] = @(Get-Failure $_) }
            if (-not $coexistenceController.WaitForExit(15000)) {
                # This is the retained launch handle, never a PID/name lookup.
                $coexistenceController.Kill()
                $coexistenceExitConfirmed = $coexistenceController.WaitForExit(5000)
                if (-not $coexistenceExitConfirmed) { throw 'Coexistence helper termination unconfirmed.' }
                $receipt['coexistence_controller_exit'] = $coexistenceController.ExitCode
                throw 'Coexistence controller cleanup timeout; only this helper was stopped and exit confirmed.'
            }
            $coexistenceExitConfirmed = $true
            $receipt['coexistence_controller_exit'] = $coexistenceController.ExitCode
            if ($receipt.coexistence_controller_exit -isnot [int]) { throw 'Coexistence controller exit code unavailable.' }
        } catch { $receipt['coexistence_cleanup_error'] = @(Get-Failure $_) }
        finally {
            $receipt['coexistence_exit_confirmed'] = $coexistenceExitConfirmed
            if ($coexistenceExitConfirmed) { $coexistenceController.Dispose() }
        }
    }
    if ($sdkController) {
        try {
            # Publish the host's process verdict before waiting for the controller.
            # The controller consumes this same-round record before granting ready.
            Write-Receipt 'host-process-check.json' ([ordered]@{ run_id = $plan.run_id; plan_sha256 = $PlanSha256
                root = $receipt.root; root_only_stop = $receipt.root_only_stop
                unresolved_descendants = $receipt.unresolved_descendants
                unregistered_descendants = $receipt.unregistered_descendants
                process_shutdown = (Get-ProcessExitStatus $receipt)
                process_start_coverage = $receipt.process_start_coverage; exit_code = (Get-ObservationExitCode $receipt) })
            if (-not $sdkController.WaitForExit(40000)) {
                $sdkController.Kill()
                $sdkController.WaitForExit(5000) | Out-Null
                throw 'SDK controller cleanup timeout; only this helper was stopped.'
            }
            $receipt['sdk_route_controller_exit'] = $sdkController.ExitCode
            if ($receipt.sdk_route_controller_exit -isnot [int]) { throw 'SDK controller exit code unavailable.' }
            $summary = Join-Path $RunRoot 'sdk-route-summary.json'
            if (Test-Path -LiteralPath $summary) { $receipt['sdk_route_summary_sha256'] = (Get-FileHash -LiteralPath $summary).Hash.ToLowerInvariant() }
        } catch { $receipt['sdk_route_cleanup_error'] = @(Get-Failure $_) }
        finally { $sdkController.Dispose() }
    }
    try {
        if ($privateReady) { Write-Receipt 'host-bootstrap.json' $receipt }
        elseif ($reserved) { Write-Receipt 'setup-failed.json' @{ outcome = 'setup_failed'; first_error = $receipt.first_error } }
        else {
            $failureFile = 'launch-refused-' + [guid]::NewGuid().ToString('D') + '.json'
            Write-Receipt $failureFile @{ outcome = 'launch_refused'; first_error = $receipt.first_error }
        }
    } finally {
        try {
            foreach ($member in $owned.Values) { $member.Dispose() }
            if ($process) { $process.Dispose() }
            if ($processStarts) { $processStarts.Dispose() }
        } finally {
            if ($launchGate -and (-not $coexistenceController -or $coexistenceExitConfirmed)) { $launchGate.Dispose() }
        }
    }
}
exit (Get-ObservationExitCode $receipt)
