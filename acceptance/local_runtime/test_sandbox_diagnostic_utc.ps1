# Exercise the diagnostic entry point with synthetic records and no access to live channels.
param([Parameter(Mandatory = $true)][string]$OutputDirectory)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$diagnostic = Join-Path $PSScriptRoot 'sandbox_start_diagnostics.ps1'
$lower = '2026-12-03T15:01:53.0000000Z'
$upper = '2026-12-03T15:04:04.0000000Z'
$testProvider = 'Microsoft-Windows-Hyper-V-Compute'
$testProviderGuid = '{17103E3F-3C6E-4677-BB17-3B267EB5BE57}'
$testTemplate = '<template><data name="SystemId"/></template>'
$scenario = ''

function New-TestEvent([string]$SystemTime, [string]$Provider = $testProvider, [int]$RecordId = 9) {
    $time = if ($SystemTime) { "<TimeCreated SystemTime='$SystemTime'/>" } else { '<TimeCreated/>' }
    $raw = "<Event><System><Provider Name='$Provider' Guid='$testProviderGuid'/><EventID>2001</EventID><Version>2</Version>$time</System><EventData><Data Name='SystemId'>test-compute</Data></EventData></Event>"
    $event = [pscustomobject]@{ Id = 2001; RecordId = $RecordId; Level = 2; ProviderName = $Provider; Raw = $raw }
    $event | Add-Member -MemberType ScriptMethod -Name ToXml -Value { $this.Raw }
    $event | Add-Member -MemberType ScriptMethod -Name FormatDescription -Value { 'test' }
    $event
}

function Get-WinEvent {
    [CmdletBinding()]
    param($ListLog, $ListProvider, $LogName, $FilterXPath, $MaxEvents)

    if ($ListLog) { return [pscustomobject]@{ IsEnabled = $true } }
    if ($ListProvider) {
        return [pscustomobject]@{
            Id = $testProviderGuid
            Events = @([pscustomobject]@{ Id = 2001; Version = 2; Template = $testTemplate; Description = 'test template' })
        }
    }
    if ($MaxEvents -ne 201) { throw 'Unexpected event count limit' }
    switch ($scenario) {
        'eight-hours-early' { New-TestEvent '2026-12-03T07:02:00Z' 'Unrelated' }
        'missing-system-time' { New-TestEvent '' 'Unrelated' }
        'outside-before-truncation' {
            for ($i = 1; $i -le 200; $i++) { New-TestEvent $lower $testProvider $i }
            New-TestEvent '2026-12-03T15:04:04.0000001Z' 'Unrelated' 201
        }
        'empty' {
            $exception = [InvalidOperationException]::new('synthetic empty window')
            $PSCmdlet.ThrowTerminatingError([Management.Automation.ErrorRecord]::new(
                $exception, 'NoMatchingEventsFound', 'ObjectNotFound', $LogName))
        }
        'inclusive-utc' {
            New-TestEvent $lower
            New-TestEvent '2026-12-03T23:04:04+08:00'
        }
    }
}

function Get-CimInstance { param($ClassName, $Filter, $OperationTimeoutSec) }
function Get-AppxPackage { param($Name) }
function Get-Service { param($Name) }

$cases = [ordered]@{
    'eight-hours-early' = 'query_time_invalid'
    'missing-system-time' = 'query_time_invalid'
    'outside-before-truncation' = 'query_time_invalid'
    'empty' = 'no_events_in_filter'
    'inclusive-utc' = 'read'
}
foreach ($case in $cases.Keys) {
    $scenario = $case
    $path = Join-Path $OutputDirectory "$case.json"
    & $diagnostic -Receipt $path
    $reportText = Get-Content -LiteralPath $path -Raw
    $report = $reportText | ConvertFrom-Json
    foreach ($channel in $report.channels) {
        $predicate = "TimeCreated[@SystemTime >= '$lower' and @SystemTime <= '$upper']"
        if ($channel.name -in @('Application', 'System')) {
            $predicate = "(Level=1 or Level=2 or Level=3) and $predicate"
        }
        if ($channel.query_xpath -cne "*[System[$predicate]]" -or $channel.query_status -ne $cases[$case]) {
            throw "Unexpected UTC query or result for $case"
        }
        if ($case -ne 'inclusive-utc' -and $channel.events.Count -ne 0) {
            throw "Rows from an unverified time interval were published for $case"
        }
        if ($case -eq 'outside-before-truncation' -and $channel.scanned -ne 201) {
            throw 'The test did not place the invalid record beyond the retention limit'
        }
    }
    if ($case -eq 'inclusive-utc') {
        $events = $report.channels[0].events
        $actualUtc = [DateTimeOffset]$events[1].utc
        if ($events.Count -ne 2 -or $actualUtc.UtcDateTime -ne ([DateTimeOffset]$upper).UtcDateTime -or
            $reportText -notmatch '"raw_system_time":\s*"2026-12-03T23:04:04\+08:00"' -or
            $events[1].raw_xml -notmatch '<EventData>' -or $report.provider_templates[0].templates[0].Template -ne $testTemplate) {
            throw 'UTC conversion, raw XML or provider template evidence is incorrect'
        }
    }
    Write-Output "$case passed"
}
