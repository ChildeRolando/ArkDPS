param([switch]$ObserveSdk)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$files = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'host_direct_inputs.json') -Raw | ConvertFrom-Json
$distribution = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'distribution_config_inputs.json') -Raw | ConvertFrom-Json
foreach ($entry in $distribution.PSObject.Properties) {
    $files | Add-Member -NotePropertyName $entry.Name -NotePropertyValue $entry.Value.sha256
}
$runs = 'D:\ArkDPS-ARK40\CN-2.8.01\runs'
for ($item = Get-Item -LiteralPath $runs -Force; $null -ne $item; $item = $item.Parent) {
    if ($item -isnot [IO.DirectoryInfo] -or $item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Expected a plain run directory: $($item.FullName)"
    }
}
$id = [guid]::NewGuid().ToString('D')
$root = Join-Path $runs "host-direct-normal-$id"
$null = New-Item -Path $root -ItemType Directory -ErrorAction Stop
foreach ($name in @('host_direct_observation.ps1', 'host_direct_native.cs', 'invoke_host_direct.ps1')) {
    [IO.File]::Copy((Join-Path $PSScriptRoot $name), (Join-Path $root $name), $false)
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
try { $sid = $identity.User.Value } finally { $identity.Dispose() }
$allowedChildren = [ordered]@{}
foreach ($name in @('PlatformProcess.exe', 'QtWebEngineProcess.exe', 'CefView/CefViewWing.exe')) {
    $allowedChildren[$name] = $files.PSObject.Properties[$name].Value
}
$plan = [ordered]@{
    run_id = $id
    variant = 'normal-window'
    user_sid = $sid
    observer_sha256 = (Get-FileHash -LiteralPath (Join-Path $root 'host_direct_observation.ps1')).Hash.ToLowerInvariant()
    native_sha256 = (Get-FileHash -LiteralPath (Join-Path $root 'host_direct_native.cs')).Hash.ToLowerInvariant()
    files = $files
    allowed_child_images = $allowedChildren
}
if ($ObserveSdk) { $plan['observe_sdk'] = $true }
$planPath = Join-Path $root 'plan.json'
[IO.File]::WriteAllText($planPath, ($plan | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
$hash = (Get-FileHash -LiteralPath $planPath).Hash.ToLowerInvariant()
$entry = Join-Path $root 'invoke_host_direct.ps1'
$command = "& '$entry' -PlanSha256 '$hash'"
[ordered]@{ run_id = $id; run_root = $root; plan_sha256 = $hash
    preflight_command = "$command -PreflightOnly"; execute_command = $command } | ConvertTo-Json
