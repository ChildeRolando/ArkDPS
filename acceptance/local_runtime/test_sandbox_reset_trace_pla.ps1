param(
    [Parameter(Mandatory)][string]$ProbeXml,
    [Parameter(Mandatory)][string]$CaptureXml,
    [string]$HelperPath
)

$ErrorActionPreference = 'Stop'
if (!$HelperPath) { $HelperPath = Join-Path $PSScriptRoot 'sandbox_reset_trace_pla.ps1' }
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($HelperPath, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw "Invalid helper syntax: $errors" }

# Load only the two functions under test. The native entry point is never executed.
foreach ($name in 'Assert-Valid', 'Register-TraceCollector') {
    $function = $ast.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq $name
    }, $false)
    if ($null -eq $function) { throw "Missing helper function $name" }
    . ([scriptblock]::Create($function.Extent.Text))
}

class MockValueMap {
    [int]$ValueMapType = 4
    [int]$Count
    [object[]]$Items

    MockValueMap([object[]]$items) {
        $this.Items = $items
        $this.Count = $items.Count
    }

    [object] Item([int]$index) {
        if ($index -lt 0 -or $index -ge $this.Count) { throw 'Invalid zero-based collection index' }
        return $this.Items[$index]
    }
}

class MockDataCollectorSet {
    [MockValueMap]$SetXmlResult
    [MockValueMap]$CommitResult
    [int]$CommitCalls
    [string]$Xml
    [string]$Name
    [int]$Mode

    [MockValueMap] SetXml([string]$xmlText) {
        $this.Xml = $xmlText
        return $this.SetXmlResult
    }

    [MockValueMap] Commit([string]$registered, [object]$server, [int]$mode) {
        if ($null -ne $server) { throw 'Unexpected remote server' }
        $this.CommitCalls++
        $this.Name = $registered
        $this.Mode = $mode
        return $this.CommitResult
    }
}

function New-ValidationItem([string]$Key, $Value) {
    [pscustomobject]@{ Key = $Key; Value = $Value; Description = 'Localized diagnostic is not used for classification' }
}

function Test-Registration(
    [string]$Case,
    [string]$XmlText,
    [MockValueMap]$SetXmlMap,
    [MockValueMap]$CommitMap,
    [string]$ExpectedRejection,
    [string]$Registered = 'Service\ARK40-mock'
) {
    $set = [MockDataCollectorSet]::new()
    $set.SetXmlResult = $SetXmlMap
    $set.CommitResult = $CommitMap
    $failure = ''
    try {
        Register-TraceCollector $set $Registered $XmlText
    } catch {
        $failure = $_.Exception.Message
    }
    $expectedCommits = if ($ExpectedRejection -eq 'SetXml') { 0 } else { 1 }
    if (($ExpectedRejection -and !$failure.StartsWith("$ExpectedRejection ")) -or
        (!$ExpectedRejection -and $failure) -or $set.CommitCalls -ne $expectedCommits -or
        $set.Xml -cne $XmlText -or ($set.CommitCalls -eq 1 -and ($set.Mode -ne 1 -or $set.Name -cne $Registered))) {
        throw "Failed $Case (error='$failure', Commit calls=$($set.CommitCalls), mode=$($set.Mode))"
    }
    "PASS $Case"
}

$empty = [MockValueMap]::new(@())
$ignored = [uint32]0x00300100
$conflict = [uint32]2150629633 # 0x80300101
$appendPath = '/DataCollectorSet/TraceDataCollector[1]/LogAppend'
$taskArgsPath = '/DataCollectorSet/TaskArguments'
$patternPath = '/DataCollectorSet/SubdirectoryFormatPattern'
$append = New-ValidationItem $appendPath $ignored

# Replay the untouched create receipt before testing synthetic XPath forms.
$receiptPath = Join-Path $PSScriptRoot 'fixtures/pla-native-1fde596-create.json'
$receipt = [IO.File]::ReadAllText($receiptPath) | ConvertFrom-Json
$nativeStderr = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($receipt.stderr_b64))
$nativeItems = @(
    foreach ($match in [regex]::Matches($nativeStderr,
        '(?m)^Commit: (?<key>[^ \r\n]+) 0x(?<value>[0-9A-F]{8}) (?<description>[^\r\n]*\r\n) \((?:rejected|allowed ignored property)\)\r?$')) {
        [pscustomobject]@{
            Key = $match.Groups['key'].Value
            Value = [uint32]::Parse($match.Groups['value'].Value, [Globalization.NumberStyles]::HexNumber)
            Description = $match.Groups['description'].Value
        }
    }
)
if ($receipt.operation -cne 'create' -or $receipt.exit -ne 1 -or $receipt.stderr -cne $nativeStderr -or
    ($nativeItems.Key -join '|') -cne 'TaskArguments|SubdirectoryFormatPattern|TraceDataCollector[1]/LogAppend') {
    throw 'Unexpected native PLA create receipt'
}
$probe = [IO.File]::ReadAllText((Resolve-Path -LiteralPath $ProbeXml).Path)
$nativeMap = [MockValueMap]::new($nativeItems)
Test-Registration 'native Commit receipt replay' $probe $empty $nativeMap ''

foreach ($path in $ProbeXml, $CaptureXml) {
    $xmlText = [IO.File]::ReadAllText((Resolve-Path -LiteralPath $path).Path)
    $allBenign = [MockValueMap]::new(@($append, (New-ValidationItem $taskArgsPath $ignored),
            (New-ValidationItem $patternPath $ignored)))
    Test-Registration "three benign warnings in both stages ($path)" $xmlText $allBenign $allBenign ''
}

foreach ($key in @(
    '/DataCollectorSet/Duration', '/DataCollectorSet/RootPath', '/DataCollectorSet/TraceDataCollector[1]/FileName',
    '/DataCollectorSet/TraceDataCollector[1]/SessionName', '/DataCollectorSet/TraceDataCollector[1]/StreamMode',
    '/DataCollectorSet/TraceDataCollector[1]/TraceDataProvider[1]/Guid',
    '/DataCollectorSet/TraceDataCollector[1]/TraceDataProvider[2]/KeywordsAny/Value',
    '/DataCollectorSet/SegmentMaxSize', '/DataCollectorSet/TraceDataCollector[1]/LogCircular',
    '/DataCollectorSet/TraceDataCollector[2]/LogAppend', '/Other/DataCollectorSet/TraceDataCollector[1]/LogAppend',
    '/DataCollectorSet/TraceDataCollector[1]/LogAppendExtra', '/DataCollectorSet/taskArguments'
)) {
    $bad = New-ValidationItem $key $ignored
    Test-Registration "deny ignored $key" $probe $empty ([MockValueMap]::new(@($append, $bad))) 'Commit'
}

foreach ($value in @($conflict, [uint32]0x00300101, [uint32]0, '3145984')) {
    $bad = New-ValidationItem $appendPath $value
    Test-Registration "known path, invalid HRESULT $value" $probe ([MockValueMap]::new(@($bad))) $empty 'SetXml'
}
$unexpected = New-ValidationItem '/DataCollectorSet/Unexpected' $ignored
$conflicting = New-ValidationItem $appendPath $conflict
Test-Registration 'mixed benign, unknown and conflict' $probe $empty (
    [MockValueMap]::new(@($append, $unexpected, $conflicting))) 'Commit'

Test-Registration 'append on' ($probe.Replace('<LogAppend>0</LogAppend>', '<LogAppend>1</LogAppend>')) (
    [MockValueMap]::new(@($append))) $empty 'SetXml'
Test-Registration 'non-file stream' ($probe.Replace('<StreamMode>1</StreamMode>', '<StreamMode>2</StreamMode>')) (
    [MockValueMap]::new(@($append))) $empty 'SetXml'
Test-Registration 'task present' ($probe.Replace('</DataCollectorSet>', '<Task>example</Task></DataCollectorSet>')) (
    [MockValueMap]::new(@((New-ValidationItem $taskArgsPath $ignored)))) $empty 'SetXml'
Test-Registration 'pattern active' ($probe.Replace('<SubdirectoryFormat>0</SubdirectoryFormat>',
        '<SubdirectoryFormat>1</SubdirectoryFormat>')) (
    [MockValueMap]::new(@((New-ValidationItem $patternPath $ignored)))) $empty 'SetXml'
Test-Registration 'native TaskArguments rejected when a task is present' (
    $probe.Replace('</DataCollectorSet>', '<Task>example</Task></DataCollectorSet>')) $empty $nativeMap 'Commit'
Test-Registration 'native SubdirectoryFormatPattern rejected when pattern is active' (
    $probe.Replace('<SubdirectoryFormat>0</SubdirectoryFormat>', '<SubdirectoryFormat>1</SubdirectoryFormat>')) $empty $nativeMap 'Commit'
foreach ($bad in (New-ValidationItem '/Other/TaskArguments' $ignored),
    (New-ValidationItem 'SubdirectoryFormatPatternExtra' $ignored), (New-ValidationItem 'TaskArguments' $conflict),
    (New-ValidationItem 'Duration' $ignored)) {
    Test-Registration "native Commit mixed with $($bad.Key) $($bad.Value)" $probe $empty (
        [MockValueMap]::new($nativeItems + $bad)) 'Commit'
}
Test-Registration 'direct Session namespace' $probe ([MockValueMap]::new(@($append))) $empty 'SetXml' 'Session\ARK40-mock'

foreach ($key in '/DataCollectorSet/TraceDataCollector/LogAppend', 'TraceDataCollector[1]/LogAppend',
    '/TraceDataCollector[1]/LogAppend', '/TraceDataCollector/LogAppend') {
    Test-Registration "exact sole-collector XPath $key" $probe $empty (
        [MockValueMap]::new(@((New-ValidationItem $key $ignored)))) ''
}

Test-Registration 'missing map' $probe $null $empty 'SetXml'
$wrongMap = [MockValueMap]::new(@($append))
$wrongMap.ValueMapType = 2
Test-Registration 'non-validation map' $probe $wrongMap $empty 'SetXml'
