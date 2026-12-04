param(
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$PlanSha256,
    [string]$RunRoot,
    [switch]$PreflightOnly
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $RunRoot) { $RunRoot = $PSScriptRoot }
if (Test-Path -LiteralPath (Join-Path $RunRoot 'attempt.json')) { throw 'This run has already been consumed.' }
$observer = Join-Path $RunRoot 'host_direct_observation.ps1'
$plan = Join-Path $RunRoot 'plan.json'
$bytes = [IO.File]::ReadAllBytes($plan)
$sha = [Security.Cryptography.SHA256]::Create()
try { $actual = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') } finally { $sha.Dispose() }
if ($actual -ine $PlanSha256) { throw 'Frozen plan hash mismatch.' }
$frozen = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
$observerSha = $frozen.observer_sha256
$observeSdk = $frozen.PSObject.Properties['observe_sdk'] -and $frozen.observe_sdk -eq $true
if ((Get-FileHash -LiteralPath $observer).Hash -ine $observerSha) { throw 'Frozen observer hash mismatch.' }
& $observer -Mode Preflight -RunRoot $RunRoot -PlanSha256 $PlanSha256
if ($PreflightOnly) { return }

$shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$private = if ($observeSdk) { Join-Path $RunRoot 'private' }
           else { Join-Path $env:USERPROFILE "ArkDPS-M1-private-$($frozen.run_id)" }
if (Test-Path -LiteralPath $private) { throw 'Private output directory is already present.' }
$entry = @'
$ErrorActionPreference = 'Stop'
$root = '{0}'
$file = Join-Path $root 'host_direct_observation.ps1'
$bytes = [IO.File]::ReadAllBytes($file)
$sha = [Security.Cryptography.SHA256]::Create()
try {{ $actual = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }} finally {{ $sha.Dispose() }}
if ($actual -ine '{1}') {{ throw 'Elevated observer input changed.' }}
& ([scriptblock]::Create([Text.Encoding]::UTF8.GetString($bytes))) -Mode Execute -RunRoot $root -PlanSha256 '{2}' -VerifiedObserverSha256 $actual -LaunchDeadlineUtc '{3}'
exit $LASTEXITCODE
'@ -f $RunRoot, $observerSha, $PlanSha256, $(if ($observeSdk) { [DateTime]::UtcNow.AddMinutes(2).ToString('o') } else { '' })
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($entry))
$started = [DateTime]::UtcNow.ToString('o')
try {
    $helper = Start-Process -FilePath $shell -Verb RunAs -WindowStyle Hidden -PassThru -ArgumentList @('-NoProfile', '-EncodedCommand', $encoded)
} catch {
    $errors = @()
    for ($err = $_.Exception; $null -ne $err; $err = $err.InnerException) {
        $code = $null
        if ($err -is [ComponentModel.Win32Exception]) { $code = $err.NativeErrorCode }
        $errors += @{ type = $err.GetType().Name; hresult = ('0x{0:X8}' -f $err.HResult)
            native_code = $code; message = $err.Message }
    }
    $attempt = [ordered]@{ started_utc = $started; outcome = 'normal_runas_no_handle_returned'; errors = $errors }
    $path = Join-Path $RunRoot ('runas-error-' + [guid]::NewGuid().ToString('D') + '.json')
    $attempt | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $path -Encoding UTF8
    $attempt | ConvertTo-Json -Depth 5
    exit 1
}
try {
    $helper.WaitForExit()
    $present = Test-Path -LiteralPath (Join-Path $private 'host-bootstrap.json')
    [ordered]@{ helper_pid = $helper.Id; helper_exit = $helper.ExitCode; receipt_present = $present } | ConvertTo-Json
    if (-not $present) { exit 1 }
    exit $helper.ExitCode
} finally { $helper.Dispose() }
