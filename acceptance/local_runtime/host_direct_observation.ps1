param(
    [ValidateSet('SelfTest', 'SdkSelfTest', 'Preflight', 'Execute')][string]$Mode,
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

function Write-Receipt($Name, $Value) {
    # Use a distinct file for each stage so launch intent survives observer failure.
    $bytes = [Text.Encoding]::UTF8.GetBytes(($Value | ConvertTo-Json -Depth 10))
    $path = Join-Path $RunRoot $Name
    if ($Name -in @('root-created.json', 'host-bootstrap.json')) {
        $path = Join-Path $private $Name
    }
    $file = [IO.File]::Open($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try { $file.Write($bytes, 0, $bytes.Length); $file.Flush($true) } finally { $file.Dispose() }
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

function Find-Children($Owned, $Issues) {
    $rows = [Ark40M1.Native]::Snapshot()
    do {
        $added = $false
        foreach ($row in $rows) {
            if ($Owned.ContainsKey($row.Pid) -or -not $Owned.ContainsKey($row.Parent)) { continue }
            try {
                $child = [Ark40M1.Native]::OpenChild($row, $Owned[$row.Parent])
                if ($null -ne $child) {
                    $Owned.Add($child.Pid, $child)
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

function Get-ObservationExitCode($Receipt) {
    if ($Receipt.root_only_stop -eq 'exit_unconfirmed' -or $Receipt.first_error.Count -or
        $Receipt.Contains('cleanup_error') -or $Receipt.Contains('readback_error')) { return 1 }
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
    $process = Start-Process -FilePath $shell -WindowStyle Hidden -PassThru -ArgumentList @('-NoProfile', '-EncodedCommand', $encoded)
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
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $children = @()
        while (-not $children.Count -and $clock.ElapsedMilliseconds -lt 5000) {
            Find-Children $owned $issues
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
    }
}

$native = Join-Path $RunRoot 'host_direct_native.cs'
if ($Mode -in @('SelfTest', 'SdkSelfTest')) {
    Add-Type -Path $native
    if ($Mode -eq 'SdkSelfTest') { Test-SdkObserver } else { Test-Observer }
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
    elapsed_ms = 0; root = $null; processes = @(); modules = @(); unresolved_descendants = @{}
    unity_log_seen_utc = $null; unity_log_bytes = 0; network = [ordered]@{
        coverage = 'Sampled IPv4/IPv6 TCP peers by live retained handle. UDP/DNS, shared services and between-sample traffic are unknown.'
        ipv4_reads = 0; ipv6_reads = 0; errors = @{}; targets = @()
    } }
$owned = @{}
$issues = @{}
$targets = @{}
$modules = @{}
$knownModules = @('UnityPlayer.dll', 'GameAssembly.dll', 'ArknightsBase.dll', 'hgsdk.dll', 'U8SDK.dll')
$root = $null
$process = $null
$clock = [Diagnostics.Stopwatch]::new()
$sdkSeen = @{}
$nextSdkSample = 0
if ($observeSdk) {
    $receipt['sdk_observation'] = [ordered]@{ scope = 'Allowlisted file-use samples of the owned root and sanitized Unity log'
        file_reads_proven = $false; http_response_proven = $false; samples = 0; open_files = @(); file_use_error = @() }
}
Write-Receipt 'attempt.json' ([ordered]@{ run_id = $plan.run_id; reserved_utc = [DateTime]::UtcNow.ToString('o') })
$log = Join-Path $private 'unity.log'
$privateReady = $false
try {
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
    Assert-ClientAbsent
    if ($observeSdk -and $deadline -le [DateTimeOffset]::UtcNow) { throw 'SDK observation launch authorization expired.' }
    Write-Receipt 'launch-intent.json' ([ordered]@{ requested_utc = [DateTime]::UtcNow.ToString('o')
        exe = $exe; cwd = $game; arguments = @('-logFile', $log); window_style = 'Normal'
        observation_seconds = 45; owned_root_exit_wait_seconds = 10 })
    $receipt.outcome = 'launch_requested'
    $process = Start-Process -FilePath $exe -WorkingDirectory $game -ArgumentList @('-logFile', ('"' + $log + '"')) -WindowStyle Normal -PassThru
    $clock.Start()
    $root = [Ark40M1.Native]::FromLaunch($process.SafeHandle)
    if ($observeSdk -and $root.Image -ine $exe) { throw 'SDK observer launch handle image mismatch.' }
    $owned.Add($root.Pid, $root)
    $receipt.outcome = 'process_created'
    $receipt.bootstrap_observation = 'executed_partial'
    Write-Receipt 'root-created.json' (Convert-Process $root $exe $game)
    $rootExitSeen = -1
    while ($clock.ElapsedMilliseconds -lt 45000) {
        Find-Children $owned $issues
        if ($root.Exited -and $rootExitSeen -lt 0) { $rootExitSeen = $clock.ElapsedMilliseconds }
        if (-not $root.Exited) {
            if ($observeSdk -and -not $receipt.sdk_observation.file_use_error.Count -and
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
        if ($live.Count) {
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
    if ($root.Exited) { $receipt.outcome = 'root_exited' } else { $receipt.outcome = 'observation_deadline' }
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
    try {
        if ($null -ne $root) { $receipt.root = Convert-Process $root $exe $game }
        foreach ($member in $owned.Values) {
            if ($member -ne $root) { $receipt.processes += Convert-Process $member $null $game }
        }
    } catch { $receipt['readback_error'] = @(Get-Failure $_) }
    $receipt.modules = $modules
    $receipt.unresolved_descendants = $issues
    $receipt.network.targets = @($targets.Values)
    try {
        if (Test-Path -LiteralPath $log -PathType Leaf) { $receipt.unity_log_bytes = (Get-Item -LiteralPath $log).Length }
    } catch { $receipt['log_readback_error'] = @(Get-Failure $_) }
    if ($observeSdk -and $privateReady -and $root -and $root.Image -ieq $exe -and $receipt.root_only_stop -eq 'exit_confirmed') {
        try { $receipt.sdk_observation['unity_log'] = Read-SdkLogEvidence $log }
        catch { $receipt.sdk_observation['unity_log_error'] = @(Get-Failure $_) }
    }
    try {
        if ($privateReady) { Write-Receipt 'host-bootstrap.json' $receipt }
        else { Write-Receipt 'setup-failed.json' @{ outcome = 'setup_failed'; first_error = $receipt.first_error } }
    } finally {
        foreach ($member in $owned.Values) { $member.Dispose() }
        if ($process) { $process.Dispose() }
    }
}
exit (Get-ObservationExitCode $receipt)
