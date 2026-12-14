# Run on the Windows receiver host as an administrator after verifying the
# embedded Python distribution. Only this dedicated service is touched.
param([Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$BundleHash)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$serviceName = 'ArkDPSExperience'
$root = Join-Path $env:ProgramFiles 'ArkDPS-Experience'
$data = Join-Path $env:ProgramData 'ArkDPS-Experience'
$python = Join-Path $root 'py31411\python.exe'
$shortHash = $BundleHash.Substring(0,12)
$archive = Join-Path $root ("receiver-$shortHash.zip")
$release = Join-Path $root ("release-$shortHash")
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash -ne $BundleHash) { throw 'Bundle checksum mismatch' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Verified runtime not installed' }
if (Test-Path -LiteralPath $release) { throw 'The release directory must be new' }
$old = Get-CimInstance Win32_Service -Filter "Name='ArkDPSExperience'"
if ($old) {
    if (-not $old.PathName.StartsWith('"' + $python + '" -I -B "' + $root + '\release-') -or
        $old.StartName -ne 'NT AUTHORITY\LocalService') { throw 'Service ownership mismatch' }
    if (-not (Test-Path -LiteralPath (Join-Path $data 'plan.sqlite'))) { throw 'Private store not found' }
} elseif ((Test-Path -LiteralPath $data) -or
        (Get-NetTCPConnection -LocalPort 9086 -State Listen -ErrorAction SilentlyContinue)) {
    throw 'Private state or port is already in use'
}
Expand-Archive -LiteralPath $archive -DestinationPath $release
$entry = Join-Path $release 'bootstrap.py'
& $python -I -B $entry check
if ($LASTEXITCODE -ne 0) { throw 'Bundle smoke check failed' }
$bin = '"' + $python + '" -I -B "' + $entry + '" service "' + $data + '"'
function Set-ReceiverBinary([string]$Path) {
    $change = Invoke-CimMethod -InputObject (Get-CimInstance Win32_Service -Filter "Name='ArkDPSExperience'") -MethodName Change -Arguments @{PathName=$Path}
    if ($change.ReturnValue -ne 0) { throw 'Could not set release path' }
}
function Test-Receiver {
    $svc = Get-CimInstance Win32_Service -Filter "Name='ArkDPSExperience'"
    if ($svc.StartName -ne 'NT AUTHORITY\LocalService' -or $svc.State -ne 'Running') { throw 'Unexpected service state or identity' }
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 9086 -ErrorAction Stop)
    if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1' -or
        $listeners[0].OwningProcess -ne $svc.ProcessId) { throw 'Unexpected listener' }
    $code = & curl.exe --noproxy '*' --silent --max-time 5 --request POST --header 'Content-Type: application/json' --data '{}' --output NUL --write-out '%{http_code}' 'http://127.0.0.1:9086/v1/reports'
    if ($LASTEXITCODE -ne 0 -or $code -ne '400') { throw 'Receiver validation did not respond' }
    if (-not (Test-Path -LiteralPath (Join-Path $data 'plan.sqlite'))) { throw 'Private store was not initialized' }
    $worker = Get-Process -Id $svc.ProcessId
    Write-Output ("Loopback verified. Working set bytes " + $worker.WorkingSet64)
}
if (-not $old) {
    $create = Invoke-CimMethod -ClassName Win32_Service -MethodName Create -Arguments @{
        Name = $serviceName
        DisplayName = 'ArkDPS Experience Receiver'
        PathName = $bin
        ServiceType = [byte]16
        ErrorControl = [byte]1
        StartName = 'NT AUTHORITY\LocalService'
        StartMode = 'Manual'
        DesktopInteract = $false
    }
    if ($create.ReturnValue -ne 0) { throw ("Service registration failed " + $create.ReturnValue) }
    & sc.exe sidtype $serviceName unrestricted | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not enable the service identity' }
    $null = New-Item -ItemType Directory -Path $data
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true,$false)
    foreach ($sid in @('S-1-5-18','S-1-5-32-544')) {
        $principal = [System.Security.Principal.SecurityIdentifier]::new($sid)
        $acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($principal,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
    }
    $owner = [System.Security.Principal.NTAccount]::new("NT SERVICE\$serviceName")
    $acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($owner,'Modify','ContainerInherit,ObjectInherit','None','Allow'))
    Set-Acl -LiteralPath $data -AclObject $acl
}
if (-not (Get-Acl -LiteralPath $data).AreAccessRulesProtected) { throw 'Private store permissions are not isolated' }
try {
    if ($old) {
        Stop-Service -Name $serviceName -ErrorAction Stop
        Set-ReceiverBinary $bin
    }
    Start-Service -Name $serviceName
    Test-Receiver
    Set-Service -Name $serviceName -StartupType Automatic
    & sc.exe failure $serviceName reset= 86400 actions= restart/10000/restart/30000/restart/60000 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not set recovery policy' }
    Write-Output ("ARKDPS-RECEIVER-READY " + $shortHash)
} catch {
    if ($old) {
        Stop-Service -Name $serviceName -ErrorAction SilentlyContinue
        Set-ReceiverBinary $old.PathName
        Start-Service -Name $serviceName
        Test-Receiver
    }
    throw
}
