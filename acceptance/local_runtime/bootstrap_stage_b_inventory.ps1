# ARK-40 Stage B read-only host facts. Emit no profile paths, SID, or registry values.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Receipt
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
$sid = $identity.User.Value
$hive = 'Volatile Environment'
$currentProfile = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($hive)
$sidProfile = [Microsoft.Win32.Registry]::Users.OpenSubKey("$sid\$hive")
try {
    $profile = if ($currentProfile) { $currentProfile.GetValue('USERPROFILE') }
    $sidValue = if ($sidProfile) { $sidProfile.GetValue('USERPROFILE') }
    $profileMatchesTokenHive = if ($profile -and $sidValue) { $profile -eq $sidValue }
} finally {
    if ($currentProfile) { $currentProfile.Dispose() }
    if ($sidProfile) { $sidProfile.Dispose() }
}

$services = [ordered]@{}
foreach ($name in @('Dnscache', 'WinHttpAutoProxySvc', 'BITS', 'RpcSs', 'DcomLaunch', 'BFE',
                     'ACE-GAME', 'ACE-BASE', 'ACE-CORE', 'vmcompute', 'vmms')) {
    $service = Get-Service -Name $name -ErrorAction SilentlyContinue
    $services[$name] = [ordered]@{
        state = if ($service) { $service.Status.ToString() } else { 'not_visible' }
        type = if ($service) { $service.ServiceType.ToString() }
    }
}

$providers = [ordered]@{}
foreach ($name in @('Microsoft-Windows-DNS-Client', 'Microsoft-Windows-WinHttp',
                     'Microsoft-Windows-Kernel-Process')) {
    $provider = Get-WinEvent -ListProvider $name -ErrorAction SilentlyContinue
    $providers[$name] = $null -ne $provider
}
$dnsLog = Get-WinEvent -ListLog 'Microsoft-Windows-DNS-Client/Operational' -ErrorAction SilentlyContinue
$localLow = $null
$shellFolders = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey(
    'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders')
try {
    if ($shellFolders) {
        $localLow = $shellFolders.GetValue('{A520A1A4-1780-4FF6-BD18-167343C5AF16}')
    }
} finally {
    if ($shellFolders) { $shellFolders.Dispose() }
}
$client = 'D:\ArkDPS-ARK40\CN-2.8.01\game'
$productRegistry = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\HyperGryph\Arknights')
try {
    $result = [ordered]@{
        bootstrap_observation = 'not_executed'
        runtime_ready = $false
        collected_utc = [DateTime]::UtcNow.ToString('o')
        session_id = [Diagnostics.Process]::GetCurrentProcess().SessionId
        current_token_in_administrators = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        hkcu_profile_matches_token_sid_hive = $profileMatchesTokenHive
        unity_product_key_present = $null -ne $productRegistry
        unity_locallow_directory_present = if ($localLow) {
            Test-Path -LiteralPath (Join-Path $localLow 'HyperGryph\Arknights') -PathType Container
        }
        unity_default_locallow_candidate_present = if ($profile) {
            Test-Path -LiteralPath (Join-Path $profile 'AppData\LocalLow\HyperGryph\Arknights') -PathType Container
        }
        services = $services
        providers_registered = $providers
        dns_operational_log_enabled = if ($dnsLog) { $dnsLog.IsEnabled }
        bundled_sdk_images_present = @('PlatformProcess.exe', 'QtWebEngineProcess.exe', 'CefView\CefViewWing.exe' |
            Where-Object { Test-Path -LiteralPath (Join-Path $client $_) -PathType Leaf })
        sandbox_binary_present = Test-Path -LiteralPath "$env:SystemRoot\System32\WindowsSandbox.exe" -PathType Leaf
        sandbox_feature_verified = $false
        dns_queries_sent = $false
        etw_session_started = $false
    }
    $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $Receipt -Encoding UTF8
} finally {
    if ($productRegistry) { $productRegistry.Dispose() }
    $identity.Dispose()
}
