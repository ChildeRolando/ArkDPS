# ARK-40. Run only from the verified guest-local copy via the Sandbox CLI's System context.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][guid]$RunId,
    [Parameter(Mandatory = $true)][string]$OutputRoot
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Read-Echo([IO.Stream]$Stream, [byte[]]$Payload) {
    [byte[]]$bytes = [byte[]]::new($Payload.Length)
    $offset = 0
    while ($offset -lt $bytes.Length) {
        $read = $Stream.Read($bytes, $offset, $bytes.Length - $offset)
        if ($read -le 0) { throw 'TCP echo closed before the full payload arrived' }
        $offset += $read
    }
    if ([Convert]::ToBase64String($bytes) -cne [Convert]::ToBase64String($Payload)) {
        throw 'TCP echo payload mismatch'
    }
}

function Test-TcpEcho([Net.IPAddress]$Address, [byte[]]$Payload) {
    $listener = [Net.Sockets.TcpListener]::new($Address, 0)
    $client = [Net.Sockets.TcpClient]::new($Address.AddressFamily)
    $server = $null
    try {
        $listener.Start()
        $task = $client.ConnectAsync($Address, $listener.LocalEndpoint.Port)
        if (-not $task.Wait(2000)) { throw 'TCP loopback deadline' }
        if (-not $listener.Pending()) { throw 'TCP loopback accept not ready' }
        $server = $listener.AcceptTcpClient()
        $clientStream = $client.GetStream()
        $serverStream = $server.GetStream()
        foreach ($stream in @($clientStream, $serverStream)) {
            $stream.ReadTimeout = 2000
            $stream.WriteTimeout = 2000
        }
        $clientStream.Write($Payload, 0, $Payload.Length)
        Read-Echo $serverStream $Payload
        $serverStream.Write($Payload, 0, $Payload.Length)
        Read-Echo $clientStream $Payload
    } finally {
        if ($server) { $server.Dispose() }
        $client.Dispose()
        $listener.Stop()
    }
}

function Test-UdpEcho([Net.IPAddress]$Address, [byte[]]$Payload) {
    $server = [Net.Sockets.UdpClient]::new([Net.IPEndPoint]::new($Address, 0))
    $client = $null
    try {
        $client = [Net.Sockets.UdpClient]::new([Net.IPEndPoint]::new($Address, 0))
        $server.Client.ReceiveTimeout = 2000
        $client.Client.ReceiveTimeout = 2000
        [Net.IPEndPoint]$sender = [Net.IPEndPoint]::new($Address, 0)
        [Net.IPEndPoint]$responder = [Net.IPEndPoint]::new($Address, 0)
        $null = $client.Send($Payload, $Payload.Length, [Net.IPEndPoint]$server.Client.LocalEndPoint)
        $received = $server.Receive([ref]$sender)
        if (-not $sender.Equals($client.Client.LocalEndPoint) -or
                [Convert]::ToBase64String($received) -cne [Convert]::ToBase64String($Payload)) {
            throw 'UDP loopback sender or payload mismatch'
        }
        $null = $server.Send($received, $received.Length, $sender)
        $echo = $client.Receive([ref]$responder)
        if (-not $responder.Equals($server.Client.LocalEndPoint) -or
                [Convert]::ToBase64String($echo) -cne [Convert]::ToBase64String($Payload)) {
            throw 'UDP loopback echo mismatch'
        }
    } finally {
        $server.Dispose()
        if ($client) { $client.Dispose() }
    }
}

function Get-NetworkBoundary {
    $adapters = @(Get-NetAdapter -IncludeHidden | Select-Object Name, ifIndex, Status)
    $interfaces = @()
    $routes = @()
    $families = [ordered]@{}
    foreach ($family in @('IPv4', 'IPv6')) {
        $familyInterfaces = @(Get-NetIPInterface -AddressFamily $family -PolicyStore ActiveStore -IncludeAllCompartments |
            Select-Object InterfaceAlias, InterfaceIndex, AddressFamily, ConnectionState, CompartmentId)
        $familyRoutes = @(Get-NetRoute -AddressFamily $family -PolicyStore ActiveStore -IncludeAllCompartments |
            Select-Object InterfaceIndex, AddressFamily, DestinationPrefix, NextHop, RouteMetric, CompartmentId)
        $families[$family] = [ordered]@{ interfaces = $familyInterfaces.Count; routes = $familyRoutes.Count }
        $interfaces += $familyInterfaces
        $routes += $familyRoutes
    }
    $loopIndexes = @()
    foreach ($adapter in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($adapter.NetworkInterfaceType -ne [Net.NetworkInformation.NetworkInterfaceType]::Loopback) { continue }
        $properties = $adapter.GetIPProperties()
        if ($adapter.Supports([Net.NetworkInformation.NetworkInterfaceComponent]::IPv4)) {
            $loopIndexes += $properties.GetIPv4Properties().Index
        }
        if ($adapter.Supports([Net.NetworkInformation.NetworkInterfaceComponent]::IPv6)) {
            $loopIndexes += $properties.GetIPv6Properties().Index
        }
    }
    # Keep raw observations and count unexpected paths, irrespective of external reachability.
    $up = @($adapters | Where-Object { $_.Status -eq 'Up' -and $_.ifIndex -notin $loopIndexes })
    $connected = @($interfaces | Where-Object {
        $_.ConnectionState -eq 'Connected' -and $_.InterfaceIndex -notin $loopIndexes
    })
    $defaultRoutes = @($routes | Where-Object { $_.DestinationPrefix -in @('0.0.0.0/0', '::/0') })
    $nonLoopRoutes = @($routes | Where-Object { $_.InterfaceIndex -notin $loopIndexes })
    $familyEvidence = $families.IPv4.interfaces -gt 0 -and $families.IPv6.interfaces -gt 0 -and
        $families.IPv4.routes -gt 0 -and $families.IPv6.routes -gt 0
    return [ordered]@{
        adapters = $adapters
        interfaces = $interfaces
        routes = $routes
        families = $families
        loopback_indices = @($loopIndexes | Sort-Object -Unique)
        up_non_loopback_adapter_count = $up.Count
        connected_non_loopback_interface_count = $connected.Count
        default_route_count = $defaultRoutes.Count
        non_loopback_route_count = $nonLoopRoutes.Count
        external_requests_sent = $false
        no_external_path_observed = ($familyEvidence -and $loopIndexes.Count -gt 0 -and $up.Count -eq 0 -and
            $connected.Count -eq 0 -and $defaultRoutes.Count -eq 0 -and $nonLoopRoutes.Count -eq 0)
    }
}

function Invoke-JobFixture([string]$Case, [string]$Directory) {
    $marker = Join-Path $PSScriptRoot "$Case.marker"
    $stdout = Join-Path $Directory "$Case.stdout.json"
    $stderr = Join-Path $Directory "$Case.stderr.txt"
    $options = @{
        FilePath = Join-Path $PSScriptRoot 'bootstrap_lifecycle_fixture.exe'
        WorkingDirectory = $PSScriptRoot
        ArgumentList = @($Case, $marker)
        RedirectStandardOutput = $stdout
        RedirectStandardError = $stderr
        WindowStyle = 'Hidden'
        PassThru = $true
    }
    $process = Start-Process @options
    try {
        if (-not $process.WaitForExit(18000)) {
            $process.Kill()
            $null = $process.WaitForExit(2000)
            throw "Owned Job fixture deadline for $Case"
        }
        if ($process.ExitCode -ne 0) { throw "Owned Job fixture exit $($process.ExitCode) for $Case" }
    } finally {
        $process.Dispose()
    }
    $result = Get-Content -LiteralPath $stdout -Raw | ConvertFrom-Json
    if ($result.boundary -ne 'file-marker' -or -not $result.ordered -or $result.qpc_drained -ge $result.qpc_release -or
            $result.active_after_drain -ne 0 -or $result.active_at_release -ne 0 -or (Test-Path -LiteralPath $marker)) {
        throw "Incomplete process/marker ordering for $Case"
    }
    foreach ($member in @($result.root, $result.descendant)) {
        if ($member.pid -le 0 -or [long]$member.born_filetime -le 0 -or
                [long]$member.exit_filetime -lt [long]$member.born_filetime) {
            throw "Invalid owned process lifetime for $Case"
        }
    }
    if ($Case -eq 'guard-exit' -and $result.guard.exit_code -ne 70) { throw 'Missing forced guard exit' }
    return $result
}

$expectedLocal = 'C:\ArkDpsWsb-Local-' + $RunId.ToString()
if ($PSScriptRoot -ne $expectedLocal -or $OutputRoot -ne 'C:\ArkDpsWsb\Output') {
    throw 'Expected the fixed guest-local and output paths'
}
$receipt = [ordered]@{
    schema = 1
    run_id = $RunId.ToString()
    status = 'failed'
    bootstrap_observation = 'not_executed'
    runtime_ready = $false
    game_started = $false
    inputs = [ordered]@{}
    identity = $null
    local_state = $null
    network = $null
    loopback = @()
    job = [ordered]@{}
}
$failure = $null
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try {
        $receipt.identity = [ordered]@{
            system = $identity.IsSystem
            sid = $identity.User.Value
            session_id = [Diagnostics.Process]::GetCurrentProcess().SessionId
            os_build = [Environment]::OSVersion.Version.ToString()
            is_64_bit = [Environment]::Is64BitProcess
        }
        if (-not $identity.IsSystem) { throw 'Fixture requires guest System' }
    } finally {
        $identity.Dispose()
    }
    if ((Get-Item -LiteralPath $PSScriptRoot).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Guest-local staging must be independent'
    }
    foreach ($name in @('sandbox_fixture_guest.ps1', 'bootstrap_lifecycle_fixture.exe')) {
        $receipt.inputs[$name] = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $PSScriptRoot $name)).Hash.ToLowerInvariant()
    }
    $localMarker = Join-Path $PSScriptRoot 'local-state.txt'
    [IO.File]::WriteAllText($localMarker, $RunId.ToString())
    if ([IO.File]::ReadAllText($localMarker) -ne $RunId.ToString() -or
            (Test-Path -LiteralPath (Join-Path $OutputRoot 'local-state.txt'))) { throw 'Local state marker mismatch' }
    Remove-Item -LiteralPath $localMarker
    $receipt.local_state = [ordered]@{
        staging = $PSScriptRoot
        marker_removed = -not (Test-Path -LiteralPath $localMarker)
        local_marker_separate_from_output = $true
        profile_scope = 'guest System'
    }
    $receipt.network = Get-NetworkBoundary
    if (-not $receipt.network.no_external_path_observed) { throw 'Network inventory contains an unexpected path' }
    [byte[]]$payload = [Text.Encoding]::ASCII.GetBytes($RunId.ToString())
    foreach ($ip in @('127.0.0.1', '::1')) {
        $address = [Net.IPAddress]::Parse($ip)
        Test-TcpEcho $address $payload
        $receipt.loopback += [ordered]@{ address = $ip; protocol = 'tcp'; passed = $true }
        Test-UdpEcho $address $payload
        $receipt.loopback += [ordered]@{ address = $ip; protocol = 'udp'; passed = $true }
    }
    foreach ($case in @('normal', 'guard-exit')) {
        $receipt.job[$case] = Invoke-JobFixture $case $OutputRoot
    }
    $receipt.status = 'passed'
} catch {
    $failure = $_
    $receipt['error'] = $_.Exception.Message
    $_ | Out-String | Set-Content -LiteralPath (Join-Path $OutputRoot 'guest-error.txt') -Encoding UTF8
} finally {
    $temporary = Join-Path $OutputRoot 'guest-receipt.tmp'
    $receipt | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $temporary -Encoding UTF8
    Move-Item -LiteralPath $temporary -Destination (Join-Path $OutputRoot 'guest-receipt.json')
}
if ($failure) { throw $failure }
