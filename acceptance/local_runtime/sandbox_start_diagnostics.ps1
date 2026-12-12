# Query existing host evidence for one failed Sandbox start. No channel or service changes.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Receipt,
    [guid]$RunId = '2ee5de8a-90e3-46b8-9b70-e25efe7bd249',
    [DateTimeOffset]$Start = '2026-12-03T23:02:53+08:00',
    [DateTimeOffset]$End = '2026-12-03T23:03:04+08:00',
    [guid[]]$RelatedId = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($End -lt $Start -or ($End - $Start).TotalMinutes -gt 5) { throw 'Expected a single bounded start interval' }
if (Test-Path -LiteralPath $Receipt) { throw 'Choose a new diagnostic receipt path' }
$from = $Start.AddMinutes(-1).UtcDateTime
$to = $End.AddMinutes(1).UtcDateTime
$ids = @($RunId) + $RelatedId
$idPattern = ($ids | ForEach-Object { [regex]::Escape($_.ToString()) }) -join '|'
$subject = 'sandbox|vmcompute|host compute|hyper-v|\bhcs\b|\bhns\b|\bwsb\.exe\b'

function Find-HostComponent([string]$Name, [scriptblock]$Query) {
    try {
        $results = @(& $Query)
        return [ordered]@{ name = $Name; status = 'read'; results = $results }
    } catch {
        return [ordered]@{ name = $Name; status = 'unreadable'; error_id = $_.FullyQualifiedErrorId; error = $_.Exception.Message }
    }
}

function Get-EventTemplates($Channels) {
    $events = @($Channels | ForEach-Object { $_.events } | Where-Object { $null -ne $_ })
    foreach ($group in ($events | Group-Object { $_['provider'] })) {
        try {
            $providerMetadata = Get-WinEvent -ListProvider $group.Name -ErrorAction Stop
            $templates = @($providerMetadata.Events | Where-Object {
                $definition = $_
                $group.Group | Where-Object { $_.event_id -eq $definition.Id -and $_.event_version -eq $definition.Version }
            } | Select-Object Id, Version, Template, Description)
            [ordered]@{
                provider = $group.Name
                provider_guid = [string]$providerMetadata.Id
                status = 'read'
                templates = $templates
            }
        } catch {
            [ordered]@{
                provider = $group.Name
                status = 'unreadable'
                error_id = $_.FullyQualifiedErrorId
                error = $_.Exception.Message
            }
        }
    }
}

function Get-ChannelEvidence([string]$Name) {
    $row = [ordered]@{ name = $Name; enabled = $null; query_status = 'unreadable'; scanned = 0; events = @() }
    try {
        $log = Get-WinEvent -ListLog $Name -ErrorAction Stop
        $row.enabled = $log.IsEnabled
    } catch {
        $row['metadata_error_id'] = $_.FullyQualifiedErrorId
        $row['metadata_error'] = $_.Exception.Message
    }
    $fromText = $from.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
    $toText = $to.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
    $predicate = "TimeCreated[@SystemTime >= '$fromText' and @SystemTime <= '$toText']"
    $shared = $Name -in @('System', 'Application')
    if ($shared) { $predicate = "(Level=1 or Level=2 or Level=3) and $predicate" }
    $query = "*[System[$predicate]]"
    $row['query_xpath'] = $query
    try {
        $events = @(Get-WinEvent -LogName $Name -FilterXPath $query -MaxEvents 201 -ErrorAction Stop)
        $row.query_status = 'read'
    } catch {
        if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound,*') {
            $row.query_status = 'no_events_in_filter'
        } else {
            $row['query_error_id'] = $_.FullyQualifiedErrorId
            $row['query_error'] = $_.Exception.Message
        }
        return $row
    }
    $row.scanned = $events.Count
    $row['truncated'] = $events.Count -gt 200
    # Validate the actual UTC range before relevance filtering or truncation.
    foreach ($event in $events) {
        try {
            [xml]$timeXml = $event.ToXml()
            $timeNode = $timeXml.SelectSingleNode("//*[local-name()='System']/*[local-name()='TimeCreated']")
            if (-not $timeNode -or -not $timeNode.HasAttribute('SystemTime')) { throw 'Missing raw SystemTime' }
            $systemTime = $timeNode.GetAttribute('SystemTime')
            if ($systemTime -notmatch '(Z|[+-]\d{2}:\d{2})$') { throw 'Raw SystemTime has no UTC offset' }
            $eventTime = [Xml.XmlConvert]::ToDateTimeOffset($systemTime).UtcDateTime
            if ($eventTime -lt $from -or $eventTime -gt $to) { throw 'Event outside requested UTC interval' }
        } catch {
            $row.query_status = 'query_time_invalid'
            $row['query_time_error'] = $_.Exception.Message
            return $row
        }
    }
    foreach ($event in ($events | Select-Object -First 200)) {
        $raw = $event.ToXml()
        [xml]$xml = $raw
        $timeNode = $xml.SelectSingleNode("//*[local-name()='System']/*[local-name()='TimeCreated']")
        $rawSystemTime = $timeNode.GetAttribute('SystemTime')
        $eventUtc = [Xml.XmlConvert]::ToDateTimeOffset($rawSystemTime).UtcDateTime
        $matchedId = [regex]::IsMatch($raw, $idPattern, 'IgnoreCase')
        $matchedHresult = $raw -match '80370106|2151088390|HCS_E_UNEXPECTED_EXIT'
        if ($shared -and -not ($matchedId -or $matchedHresult -or
                    $event.ProviderName -match $subject -or $raw -match $subject)) {
            continue
        }
        $correlation = $xml.SelectSingleNode("//*[local-name()='System']/*[local-name()='Correlation']")
        $providerNode = $xml.SelectSingleNode("//*[local-name()='System']/*[local-name()='Provider']")
        $versionNode = $xml.SelectSingleNode("//*[local-name()='System']/*[local-name()='Version']")
        $providerGuid = if ($providerNode) { $providerNode.GetAttribute('Guid') }
        $eventVersion = if ($versionNode) { [int]$versionNode.InnerText }
        $fields = [ordered]@{}
        foreach ($field in $xml.SelectNodes("//*[local-name()='EventData']/*[local-name()='Data'] | //*[local-name()='UserData']//*[not(*)]")) {
            $key = if ($field.HasAttribute('Name')) { $field.GetAttribute('Name') } else { $field.LocalName }
            if ($key -match '^(ActivityId|RelatedActivityId|ComputeId|ComputeSystemId|VmId|VirtualMachineId|ContainerId|RuntimeId|SystemId)$' -and
                    $field.InnerText.Length -le 120) {
                if (-not $fields.Contains($key)) { $fields[$key] = @() }
                $fields[$key] += $field.InnerText
            }
        }
        # Only retain bounded rendered text for events selected by Sandbox/HCS subject or IDs.
        $message = $null
        try { $message = $event.FormatDescription() } catch { $message = $null }
        if ($message) { $message = $message.Substring(0, [Math]::Min($message.Length, 1200)) }
        $activityId = if ($correlation) { $correlation.GetAttribute('ActivityID') }
        $relatedActivityId = if ($correlation) { $correlation.GetAttribute('RelatedActivityID') }
        $row.events += [ordered]@{
            utc = $eventUtc.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
            raw_system_time = $rawSystemTime
            raw_xml = $raw
            provider = $event.ProviderName
            provider_guid = $providerGuid
            event_id = $event.Id
            event_version = $eventVersion
            record_id = $event.RecordId
            level = $event.Level
            activity_id = $activityId
            related_activity_id = $relatedActivityId
            internal_ids = $fields
            requested_or_related_id_match = $matchedId
            hresult_match = $matchedHresult
            message = $message
        }
    }
    return $row
}

$components = @(
    (Find-HostComponent 'sandbox_package' {
        Get-AppxPackage -Name '*WindowsSandbox*' | Select-Object Name, Version, Status, PackageFamilyName
    }),
    (Find-HostComponent 'sandbox_feature' {
        Get-CimInstance Win32_OptionalFeature -Filter "Name='Containers-DisposableClientVM'" -OperationTimeoutSec 10 |
            Select-Object Name, InstallState
    }),
    (Find-HostComponent 'hypervisor' {
        Get-CimInstance Win32_ComputerSystem -OperationTimeoutSec 10 | Select-Object HypervisorPresent
    }),
    (Find-HostComponent 'component_version' {
        Get-Item -LiteralPath "$env:SystemRoot\System32\vmcompute.exe" |
            Select-Object Name, @{Name = 'FileVersion'; Expression = { $_.VersionInfo.FileVersion }}
    })
)
foreach ($service in @('vmcompute', 'hns', 'hvhost', 'vmms')) {
    $components += Find-HostComponent "service_$service" {
        Get-Service -Name $service | Select-Object Name, @{Name = 'Status'; Expression = { $_.Status.ToString() }}
    }
}
$channels = @(
    'Application', 'System', 'Microsoft-Windows-Hyper-V-Compute-Admin',
    'Microsoft-Windows-Hyper-V-Compute-Operational', 'Microsoft-Windows-Hyper-V-Worker-Admin',
    'Microsoft-Windows-Hyper-V-Worker-Operational', 'Microsoft-Windows-Hyper-V-Hypervisor-Admin'
)
$channelEvidence = @($channels | ForEach-Object { Get-ChannelEvidence $_ })
$data = [ordered]@{
    run_id = $RunId.ToString()
    related_ids = @($RelatedId | ForEach-Object { $_.ToString() })
    reported_start = $Start.ToString('o')
    reported_end = $End.ToString('o')
    query_from_utc = $from.ToString('o')
    query_to_utc = $to.ToString('o')
    collected_utc = [DateTime]::UtcNow.ToString('o')
    components = $components
    channels = $channelEvidence
    provider_templates = @(Get-EventTemplates $channelEvidence)
}
$data | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $Receipt -Encoding UTF8
