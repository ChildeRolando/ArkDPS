# One fixed official fixture method; no game selection, watch mode or loader implementation.
param(
    [Parameter(Mandatory = $true)][string]$ControlRoot,
    [Parameter(Mandatory = $true)][ValidateSet('remote-thread', 'window-hook')][string]$Method
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
try {
    if (([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole(
            [Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'This control requires an ordinary, non-elevated token.'
    }
} finally { $identity.Dispose() }
$ControlRoot = [IO.Path]::GetFullPath($ControlRoot)
$manifest = Get-Content -LiteralPath (Join-Path $ControlRoot 'control-manifest.json') -Raw | ConvertFrom-Json
if ($manifest.source_commit -cne 'a2ae65f37282c9ba2d64b759ce918ecaa82be87d' -or
    $manifest.release_archive_sha256 -cne '34c498f95481f03084ee27bdf170284d571e7f05b564ae51b03f07ba6d490838') {
    throw 'This control is restricted to the fixed official source and release.'
}
$runRoot = Join-Path $ControlRoot $Method
function Assert-ControlFiles {
    foreach ($entry in $manifest.files.PSObject.Properties) {
        $path = [IO.Path]::GetFullPath((Join-Path $runRoot $entry.Name))
        if (-not $path.StartsWith($runRoot + [IO.Path]::DirectorySeparatorChar,
                [StringComparison]::OrdinalIgnoreCase) -or
            (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ine $entry.Value) {
            throw 'Frozen control file mismatch.'
        }
    }
}
Assert-ControlFiles
# Reserve once, before either official method can create a fixture.
$reservation = [IO.File]::Open((Join-Path $runRoot 'attempt.json'), 'CreateNew', 'Write', 'None')
try {
    $bytes = [Text.Encoding]::UTF8.GetBytes('{"method":"' + $Method + '"}')
    $reservation.Write($bytes, 0, $bytes.Length)
} finally { $reservation.Dispose() }
$reportPath = Join-Path $runRoot 'official-report.json'
$loader = $null
$hostProcess = $null
$hostVerified = $false
$observation = [ordered]@{ method = $Method; elevated = $false; error = $null; forced_cleanup = $false
    observer_sha256 = (Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash.ToLowerInvariant() }
$deadline = [DateTime]::UtcNow.AddSeconds(30)
try {
    $loader = Start-Process -FilePath (Join-Path $runRoot 'ArkFrameworkLoader.exe') -WorkingDirectory $runRoot `
        -WindowStyle Hidden -PassThru -ArgumentList @('--self-test', '--method', $Method,
            '--timeout-seconds', '25', '--report', ('"' + $reportPath + '"')) `
        -RedirectStandardOutput (Join-Path $runRoot 'loader.stdout') `
        -RedirectStandardError (Join-Path $runRoot 'loader.stderr')
    $null = $loader.Handle
    $loaderBirth = $loader.StartTime.ToUniversalTime().ToFileTimeUtc()
    $observation['loader'] = [ordered]@{ pid = $loader.Id; birth_filetime = $loaderBirth
        image = $loader.MainModule.FileName; arguments = @('--self-test', '--method', $Method,
            '--timeout-seconds', '25', '--report', $reportPath) }
    while ([DateTime]::UtcNow -lt $deadline) {
        if (-not $hostProcess) {
            $children = @(Get-CimInstance Win32_Process -Filter (
                "ParentProcessId = $($loader.Id) AND Name = 'ArkFrameworkHost.exe'"))
            if ($children.Count -gt 1) { throw 'Unexpected multiple fixture children.' }
            if ($children.Count -eq 1) {
                $hostProcess = [Diagnostics.Process]::GetProcessById($children[0].ProcessId)
                $null = $hostProcess.Handle
                $birth = $hostProcess.StartTime.ToUniversalTime().ToFileTimeUtc()
                $image = $hostProcess.MainModule.FileName
                if ($birth -le $loaderBirth -or
                    $image -ine (Join-Path $runRoot 'ArkFrameworkHost.exe')) {
                    throw 'Fixture native birth or image mismatch.'
                }
                $hostVerified = $true
                $observation['host'] = [ordered]@{ pid = $hostProcess.Id; parent_pid = $loader.Id
                    birth_filetime = $birth; birth_utc = $hostProcess.StartTime.ToUniversalTime().ToString('o')
                    image = $image; command_line = $children[0].CommandLine }
            }
        }
        # A failed loader can exit before its child is discovered. Keep observing
        # through the bound; a missing snapshot does not certify fixture exit.
        if ($loader.HasExited -and $hostProcess -and $hostProcess.HasExited) { break }
        Start-Sleep -Milliseconds 25
    }
    if (-not $hostVerified) { throw 'Could not retain and verify the official fixture child.' }
    if (-not $loader.HasExited -or -not $hostProcess.HasExited) { throw '30-second control deadline.' }
    $loader.WaitForExit()
    $hostProcess.WaitForExit()
    $observation.loader['exit_code'] = $loader.ExitCode
    $observation.host['exit_code'] = $hostProcess.ExitCode
    $observation.host['exit_utc'] = $hostProcess.ExitTime.ToUniversalTime().ToString('o')
    $observation.host['exit_filetime'] = $hostProcess.ExitTime.ToUniversalTime().ToFileTimeUtc()
    $report = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json
    if ($report.pid -ne $hostProcess.Id -or
        $report.creation_time -ne $observation.host.birth_filetime -or $report.watch) {
        throw 'Official report identifies a different process birth.'
    }
    $observation['official_success'] = $report.success
    $observation['official_stage'] = $report.stage
    $observation['fixture_exit_confirmed'] = $true
} catch { $observation.error = $_.Exception.Message }
finally {
    # Give the unmodified fixture its original auto-close period even after loader failure.
    foreach ($process in @($hostProcess, $loader)) {
        if ($process -and -not $process.HasExited) {
            $remaining = [Math]::Max(0, [int]($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            if (-not $process.WaitForExit($remaining)) {
                if ($process -eq $loader -or $hostVerified) {
                    $observation.forced_cleanup = $true
                    $process.Kill()
                    if (-not $process.WaitForExit(2000)) { $observation.error = 'Owned fixture cleanup unresolved.' }
                }
            }
        }
        if ($process) { $process.Dispose() }
    }
    try { Assert-ControlFiles } catch { $observation.error = $_.Exception.Message }
    [IO.File]::WriteAllText((Join-Path $runRoot 'observation.json'),
        ($observation | ConvertTo-Json -Depth 10), [Text.UTF8Encoding]::new($false))
}
$observation | ConvertTo-Json -Depth 10
if ($observation.error -or $observation.forced_cleanup -or -not $observation.official_success -or
    $observation.loader.exit_code -ne 0 -or $observation.host.exit_code -ne 0) { exit 1 }
