param(
    [Parameter(Mandatory)][ValidateSet('inspect','create','start','stop','delete')][string]$Operation,
    [Parameter(Mandatory)][ValidatePattern('^ARK40-[0-9a-f-]{36}-(probe|capture)$')][string]$Name,
    [Parameter(Mandatory)][string]$Marker,
    [Parameter(Mandatory)][string]$Root,
    [Parameter(Mandatory)][string]$XmlPath
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

function Assert-Valid($Map) {
    if ($null -eq $Map) { throw 'Missing PLA validation map' }
    if ($Map.Count -ne 0) {
        foreach ($item in $Map) {
            [Console]::Error.WriteLine(('{0}: {1} {2}' -f $item.Key, $item.Value, $item.Description))
        }
        throw 'PLA reported validation errors or warnings'
    }
}

try {
    $set = New-Object -ComObject Pla.DataCollectorSet
    $registered = "Service\$Name"
    if ($Operation -eq 'create') {
        Assert-Valid ($set.SetXml([IO.File]::ReadAllText($XmlPath)))
        Assert-Valid ($set.Commit($registered, $null, 1)) # plaCreateNew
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
