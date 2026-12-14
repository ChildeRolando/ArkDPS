#requires -Version 7.4
# On the operator workstation. No secrets or database file are copied to the repo.
[CmdletBinding()]
param(
    [ValidatePattern('^i-[a-z0-9]{8,32}$')][string]$InstanceId = $env:ARKDPS_EXPERIENCE_INSTANCE,
    [ValidatePattern('^[a-z]+-[a-z0-9-]+$')][string]$Region = 'cn-shenzhen',
    [string]$Output = (Join-Path $PSScriptRoot '..\..\runtime\experience-check\production.html'),
    [switch]$Cases,
    [ValidateRange(1,100000)][int]$Page = 1,
    [ValidatePattern('^[A-Fa-f0-9]{12}$')][string]$Reference
)
$ErrorActionPreference = 'Stop'
$localSetup = Join-Path $PSScriptRoot '..\..\runtime\experience-check\receiver.local.json'
if (-not $InstanceId -and (Test-Path -LiteralPath $localSetup -PathType Leaf)) {
    $InstanceId = [string](Get-Content -LiteralPath $localSetup -Raw -Encoding utf8 | ConvertFrom-Json).instance
}
if ($InstanceId -cnotmatch '^i-[a-z0-9]{8,32}$') { throw 'Set ARKDPS_EXPERIENCE_INSTANCE or use -InstanceId.' }
if ($Reference -and -not $Cases) { throw 'Use -Cases to explicitly request a feedback detail.' }
$command = @'
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Join-Path $env:ProgramFiles 'ArkDPS-Experience'
$data = Join-Path $env:ProgramData 'ArkDPS-Experience'
$python = Join-Path $root 'py31411\python.exe'
$service = Get-CimInstance Win32_Service -Filter "Name='ArkDPSExperience'"
if ($service.State -ne 'Running' -or $service.PathName -notmatch '\\(release-[a-f0-9]{12})\\bootstrap\.py" service ') {
    throw 'Dedicated service not ready'
}
$entry = Join-Path (Join-Path $root $Matches[1]) 'bootstrap.py'
if ($service.PathName -ne ('"' + $python + '" -I -B "' + $entry + '" service "' + $data + '"')) {
    throw 'Unexpected deployment'
}
'@

function Receive-ArkExperienceResult([string]$Command) {
    $result = aliyun ecs RunCommand --RegionId $Region --InstanceId.1 $InstanceId --Type RunPowerShellScript --Name ArkDPS-PrivateView --RepeatMode Once --KeepCommand false --Timeout 120 --ContentEncoding PlainText --CommandContent $Command
    if ($LASTEXITCODE -ne 0) { throw 'Cloud Assistant failed to start the read.' }
    $id = ($result | ConvertFrom-Json).InvokeId
    if (-not $id) { throw 'Missing Cloud Assistant receipt' }
    for ($n = 0; $n -lt 60; $n++) {
        Start-Sleep -Seconds 2
        $status = aliyun ecs DescribeInvocationResults --RegionId $Region --InvokeId $id --InstanceId $InstanceId --ContentEncoding PlainText
        if ($LASTEXITCODE -ne 0) { throw 'Cloud Assistant status unavailable.' }
        $row = ($status | ConvertFrom-Json).Invocation.InvocationResults.InvocationResult | Select-Object -First 1
        if (-not $row -or $row.InvocationStatus -in @('Scheduled','Pending','Running','Starting','Stopping','Waiting','Initializing','Delayed')) { continue }
        if ($row.InvocationStatus -ne 'Success' -or $row.ExitCode -ne 0 -or $row.Truncated -gt 0) {
            throw "Result unavailable or truncated. Check invocation $id on the host."
        }
        return $row.Output.Trim()
    }
    throw 'Timed out waiting for the private report.'
}

$renderer = Join-Path $PSScriptRoot '..\..\experience_service\admin.py'
if (-not $Cases) {
    $command += [Environment]::NewLine + '& $python -I -B $entry summary $data; if ($LASTEXITCODE -ne 0) {throw "Summary failed"}'
    $snapshot = Receive-ArkExperienceResult $command
    $snapshot | python -X utf8 -B $renderer --output $Output
    if ($LASTEXITCODE -ne 0) { throw 'Aggregate validation failed.' }
    return
}

# Only this workstation has the ephemeral private key. Even Cloud Assistant
# invocation history receives ciphertext instead of notes or diagnostics.
Add-Type -AssemblyName System.Security.Cryptography.Pkcs
$key = [Security.Cryptography.RSA]::Create(3072)
$request = [Security.Cryptography.X509Certificates.CertificateRequest]::new(
    'CN=ArkDPS one-time feedback viewer', $key, [Security.Cryptography.HashAlgorithmName]::SHA256,
    [Security.Cryptography.RSASignaturePadding]::Pkcs1)
$cert = $request.CreateSelfSigned([DateTimeOffset]::UtcNow.AddMinutes(-2), [DateTimeOffset]::UtcNow.AddMinutes(10))
try {
    $seal = @'
Add-Type -AssemblyName System.Security
$public = [Security.Cryptography.X509Certificates.X509Certificate2]::new([Convert]::FromBase64String('__CERT__'))
$details = & $python -I -B $entry cases $data __PAGE__ __REF__
if ($LASTEXITCODE -ne 0 -or $details -notmatch '^ARKDPS-CASES-1 ') {throw 'Case read failed'}
$info = [Security.Cryptography.Pkcs.ContentInfo]::new([Text.Encoding]::ASCII.GetBytes($details))
$aes256 = [Security.Cryptography.Pkcs.AlgorithmIdentifier]::new([Security.Cryptography.Oid]::new('2.16.840.1.101.3.4.1.42'))
$cms = [Security.Cryptography.Pkcs.EnvelopedCms]::new($info, $aes256)
$cms.Encrypt([Security.Cryptography.Pkcs.CmsRecipient]::new($public))
[Convert]::ToBase64String($cms.Encode())
'@
    $seal = $seal.Replace('__CERT__',[Convert]::ToBase64String($cert.RawData)).Replace('__PAGE__',"$Page").Replace('__REF__',"$Reference".ToUpperInvariant())
    $sealedResult = Receive-ArkExperienceResult ($command + [Environment]::NewLine + $seal)
    $cms = [Security.Cryptography.Pkcs.EnvelopedCms]::new()
    $cms.Decode([Convert]::FromBase64String($sealedResult))
    $cms.Decrypt($cms.RecipientInfos[0], $key)
    $plain = [Text.Encoding]::ASCII.GetString($cms.ContentInfo.Content)
    $plain | python -X utf8 -B $renderer --cases
    if ($LASTEXITCODE -ne 0) { throw 'Case validation failed.' }
} finally {
    $cert.Dispose()
    $key.Dispose()
    $plain = $null
    $cms = $null
}
