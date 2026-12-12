param(
    [Parameter(Mandatory)][ValidateSet('inspect','create','start','stop','delete')][string]$Operation,
    [Parameter(Mandatory)][ValidatePattern('^ARK40-[0-9a-f-]{36}-(probe|capture)$')][string]$Name,
    [Parameter(Mandatory)][string]$Marker,
    [Parameter(Mandatory)][string]$Root,
    [Parameter(Mandatory)][string]$XmlPath
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

function Assert-Valid($Map, [string]$Stage, [string[]]$AllowedIgnoredPaths) {
    if ($null -eq $Map -or $Map.ValueMapType -ne 4) { throw "$Stage did not return a PLA validation map" }

    $rejected = $false
    for ($i = 0; $i -lt $Map.Count; $i++) {
        $item = $Map.Item($i)
        # IValueMapItem::Value is VARIANT VT_UI4 for plaValidation. Do not coerce strings.
        $value = $item.Value
        $key = $item.Key
        $allowed = $value -is [uint32] -and $value -eq 0x00300100 -and
            $key -is [string] -and $AllowedIgnoredPaths -ccontains $key
        $decision = 'rejected'
        if ($allowed) {
            $decision = 'allowed ignored property'
        } else {
            $rejected = $true
        }
        $code = if ($value -is [uint32]) { '0x{0:X8}' -f $value } else { 'invalid HRESULT value' }
        [Console]::Error.WriteLine(('{0}: {1} {2} {3} ({4})' -f $Stage, $key, $code, $item.Description, $decision))
    }
    if ($rejected) { throw "$Stage reported unexpected PLA validation results" }
}

function Register-TraceCollector($Set, [string]$Registered, [string]$XmlText) {
    # Only the three MS-PLA 2.2.2.11 ignore rules that apply to this saved Service collector.
    # Evaluate their premises against the same sealed XML string sent to SetXml.
    $allowed = @()
    $xml = [xml]$XmlText
    if ($Registered.StartsWith('Service\', [StringComparison]::Ordinal) -and
        $xml.SelectNodes('/DataCollectorSet/*[contains(local-name(), "DataCollector")]').Count -eq 1 -and
        $xml.SelectSingleNode('/DataCollectorSet/TraceDataCollector')) {
        # Windows Commit also reports these two set-level keys relative to the DCS root.
        if (!$xml.SelectSingleNode('/DataCollectorSet/Task[node()] | /DataCollectorSet/TaskArguments[node()]')) {
            $allowed += '/DataCollectorSet/TaskArguments', 'TaskArguments'
        }
        if ($xml.SelectSingleNode('/DataCollectorSet[SubdirectoryFormat="0" and not(SubdirectoryFormatPattern/node())]')) {
            $allowed += '/DataCollectorSet/SubdirectoryFormatPattern', 'SubdirectoryFormatPattern'
        }
        if ($xml.SelectSingleNode('/DataCollectorSet[SegmentMaxSize="16"]/TraceDataCollector[StreamMode="1" and LogCircular="1" and LogAppend="0" and LogOverwrite="0"]')) {
            # These exact set-rooted and collector-relative paths all identify the sole trace collector.
            $allowed += '/DataCollectorSet/TraceDataCollector[1]/LogAppend', '/DataCollectorSet/TraceDataCollector/LogAppend',
                'TraceDataCollector[1]/LogAppend', '/TraceDataCollector[1]/LogAppend', '/TraceDataCollector/LogAppend'
        }
    }

    Assert-Valid ($Set.SetXml($XmlText)) 'SetXml' $allowed
    Assert-Valid ($Set.Commit($Registered, $null, 1)) 'Commit' $allowed # plaCreateNew
}

try {
    $set = New-Object -ComObject Pla.DataCollectorSet
    $registered = "Service\$Name"
    if ($Operation -eq 'create') {
        Register-TraceCollector $set $registered ([IO.File]::ReadAllText($XmlPath))
        exit 0
    }

    try {
        $null = $set.Query($registered, $null)
    } catch {
        if ($Operation -eq 'inspect' -and $_.Exception.GetBaseException().HResult -eq -2144337918) {
            # 0x80300002 on a fresh object for this exact Service name.
            '{"state":"absent"}'
            exit 0
        }
        throw
    }

    $owned = $set.Description -ceq $Marker -and $set.RootPath -ieq $Root
    if ($Operation -eq 'inspect') {
        if ($owned) {
            @{state='owned'; status=[int]$set.Status; xml=[string]$set.Xml} | ConvertTo-Json -Compress
        } else {
            '{"state":"foreign"}'
        }
        exit 0
    }

    if (!$owned -or $set.DataCollectors.Count -ne 1 -or
        $set.DataCollectors.Item(0).SessionName -ine $Name) { throw 'PLA ownership changed' }

    switch ($Operation) {
        'start' {
            if ($set.Status -ne 0) { throw 'DCS is not stopped before start' }
            $null = $set.Start($true)
        }
        'stop' {
            if ($set.Status -ne 1) { throw 'DCS is not running before stop' }
            $null = $set.Stop($true)
        }
        'delete' {
            if ($set.Status -ne 0) { throw 'DCS is not stopped before delete' }
            $null = $set.Delete()
        }
    }
} catch {
    $base = $_.Exception.GetBaseException()
    [Console]::Error.WriteLine(('{0}: HRESULT=0x{1:X8} {2}' -f $Operation, $base.HResult, $base.Message))
    exit 1
}
