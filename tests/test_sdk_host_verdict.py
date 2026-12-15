"""Run the Windows owner functions without launching a game or using elevation."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from acceptance.local_runtime.prepare_sdk_route import windows_powershell_env


pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell 5.1 owner')
SOURCE = Path(os.environ.get('SDK_HOST_VERDICT_SOURCE',
    str(Path(__file__).resolve().parents[1] / 'acceptance/local_runtime/host_direct_observation.ps1')))


def owner_script(tmp_path, body):
    script = tmp_path / 'owner-test.ps1'
    script.write_text('''
param([string]$Source, [string]$RunRoot, [string]$Python)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'owner parse error' }
foreach ($name in @('Get-ObservationOutcome','Get-ProcessExitStatus','Get-ObservationExitCode','Convert-PidIssues','Write-Receipt','Get-Failure','Assert-FileHash','Assert-PlainPath','Get-AllowedChildImages','Find-Children','Receive-ProcessStarts','Complete-ProcessStarts')) {
    $fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
    if ($fn) { . ([scriptblock]::Create($fn.Extent.Text)) }
}
$private=Join-Path $RunRoot 'private'
[IO.Directory]::CreateDirectory($private) | Out-Null
''' + body, encoding='utf-8-sig')
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run([str(shell), '-NoProfile', '-File', str(script), str(SOURCE), str(tmp_path), sys.executable],
                            capture_output=True, text=True, timeout=20, env=windows_powershell_env())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize('exit_code', [0, 7])
def test_owner_retains_redirected_controller_exit_code(tmp_path, exit_code):
    # Execute the actual controller startup block, then let it finish before waiting.
    # This reproduces PS5.1's lost handle with redirected stdout/stderr.
    (tmp_path / 'controller.py').write_text(f'import time; time.sleep(.1); raise SystemExit({exit_code})')
    result = owner_script(tmp_path, '''
$sdkRoute=@{python=$Python}; $controller=Join-Path $RunRoot 'controller.py'; $PlanSha256='test'
Add-Type -Path (Join-Path (Split-Path $Source) 'host_direct_native.cs')
$launchGate=[Ark40M1.Native]::AcquireLaunchGate($RunRoot)
$launchGate.BeginHelper('sdk')
$text=[IO.File]::ReadAllText($Source)
$begin=$text.IndexOf('$sdkController = Start-Process')
$end=$text.IndexOf('$armedFile =', $begin)
. ([scriptblock]::Create($text.Substring($begin, $end-$begin)))
try {
    Start-Sleep -Milliseconds 500
    if (!$sdkController.WaitForExit(5000)) { throw 'controller timeout' }
    $code=$sdkController.ExitCode
    $receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); sdk_route_controller_exit=$code
        process_start_coverage=@{complete=$true}}
    @{controller_exit=$code; host_exit=(Get-ObservationExitCode $receipt)} | ConvertTo-Json -Compress
} finally { $sdkController.Dispose(); $launchGate.Dispose() }
''')
    assert result == {'controller_exit': exit_code, 'host_exit': int(exit_code != 0)}


def test_owner_rejects_unresolved_descendant_and_preserves_reason(tmp_path):
    result = owner_script(tmp_path, '''
$issues=@{}; $issues[[uint32]36548]='native_parent_birth_or_image_mismatch'
$receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); sdk_route_controller_exit=0
    unresolved_descendants=(Convert-PidIssues $issues)}
Write-Receipt 'host-bootstrap.json' $receipt
@{host_exit=(Get-ObservationExitCode $receipt); receipt=$receipt} | ConvertTo-Json -Depth 8 -Compress
''')
    assert result['host_exit'] == 1
    assert result['receipt']['unresolved_descendants'] == {'36548': 'native_parent_birth_or_image_mismatch'}
    assert json.loads((tmp_path / 'private/host-bootstrap.json').read_text(encoding='utf-8-sig')) == result['receipt']


@pytest.mark.parametrize('exit_code', [0, 1])
def test_coexistence_failure_cannot_inherit_sdk_success(tmp_path, exit_code):
    result = owner_script(tmp_path, '''
$receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); sdk_route_controller_exit=0
    coexistence_controller_exit=''' + str(exit_code) + '''
    root=@{pid=1; exit_code_hex='0x00000000'}; processes=@(); forced_root_termination=$false
    process_start_coverage=@{complete=$true}}
@{host_exit=(Get-ObservationExitCode $receipt)} | ConvertTo-Json -Compress
''')
    assert result['host_exit'] == int(exit_code != 0)


@pytest.mark.parametrize('coexistence', [False, True])
def test_sdk_access_violation_cannot_inherit_zero_controller_exits(tmp_path, coexistence):
    result = owner_script(tmp_path, '''
$receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); sdk_route_controller_exit=0
    forced_root_termination=$true; root=@{pid=55412; exit_code_hex='0x00000001'}
    processes=@(@{pid=12484; exit_code_hex='0xC0000005'})
    process_start_coverage=@{complete=$true}}
''' + ("$receipt['coexistence_controller_exit']=0\n" if coexistence else '') + '''
@{host_exit=(Get-ObservationExitCode $receipt)} | ConvertTo-Json -Compress
''')
    assert result['host_exit'] == 1


@pytest.mark.parametrize('fault', [None, 'sdk_crash', 'grandchild_crash', 'root_crash', 'forced',
                                 'missing_code', 'missing_forced', 'missing_children', 'null_children',
                                 'missing_root', 'empty_root', 'readback_error', 'unresolved', 'active'])
def test_reclaimed_processes_do_not_prove_lossless_coexistence_exit(tmp_path, fault):
    receipt = {'root_only_stop': 'exit_confirmed', 'first_error': [],
               'sdk_route_controller_exit': 0, 'coexistence_controller_exit': 0,
               'forced_root_termination': False,
               'root': {'pid': 1, 'exit_code_hex': '0x00000000'},
               'processes': [{'pid': 2, 'exit_code_hex': '0x00000000'}],
               'process_start_coverage': {'complete': True}}
    if fault == 'sdk_crash': receipt['processes'][0]['exit_code_hex'] = '0xC0000005'
    if fault == 'grandchild_crash': receipt['processes'].append({'pid': 3, 'exit_code_hex': '0xC0000005'})
    if fault == 'root_crash': receipt['root']['exit_code_hex'] = '0xC0000005'
    if fault == 'forced':
        receipt['forced_root_termination'] = True
        receipt['root']['exit_code_hex'] = '0x00000001'
    if fault == 'missing_code': del receipt['processes'][0]['exit_code_hex']
    if fault == 'missing_forced': del receipt['forced_root_termination']
    if fault == 'missing_children': del receipt['processes']
    if fault == 'null_children': receipt['processes'] = None
    if fault == 'missing_root': del receipt['root']
    if fault == 'empty_root': receipt['root'] = {}
    if fault == 'readback_error': receipt['readback_error'] = ['failed to read process exits']
    if fault == 'unresolved': receipt['unresolved_descendants'] = {'3': 'process_start_parent_unresolved'}
    if fault == 'active': receipt['process_start_coverage']['complete'] = False
    (tmp_path / 'exit-input.json').write_text(json.dumps(receipt), encoding='utf-8')
    result = owner_script(tmp_path, '''
$inputReceipt=Get-Content (Join-Path $RunRoot 'exit-input.json') -Raw | ConvertFrom-Json
$receipt=[ordered]@{}
foreach ($p in $inputReceipt.PSObject.Properties) {$receipt[$p.Name]=$p.Value}
if ($receipt.Contains('unresolved_descendants')) {
    # Restore the original owner's map type after ConvertFrom-Json.
    $issues=@{}
    foreach ($p in $receipt.unresolved_descendants.PSObject.Properties) {$issues[$p.Name]=$p.Value}
    $receipt.unresolved_descendants=$issues
}
@{host_exit=(Get-ObservationExitCode $receipt); shutdown=(Get-ProcessExitStatus $receipt)} |
    ConvertTo-Json -Depth 8 -Compress
''')
    assert result['host_exit'] == int(fault is not None), result
    assert result['shutdown']['lossless_exit_verified'] is (fault is None), result
    assert result['shutdown']['reclamation_confirmed'] is (fault not in ('active', 'unresolved')), result
    if fault in ('sdk_crash', 'grandchild_crash', 'root_crash'):
        assert result['shutdown']['status'] == 'abnormal_exit', result


def test_original_ark39_exit_records_fail_even_with_successful_helpers(tmp_path):
    evidence = json.loads((SOURCE.parent / 'evidence/ark39-m1-coexistence-20261212.json').read_text(encoding='utf-8'))
    for run in evidence['runs']:
        # Public projection of the two original native-handle receipts, not a
        # new game run. Keep the original host exit=0 alongside the new verdict.
        process_exit = run['process_exit']
        receipt = {'root_only_stop': 'exit_confirmed', 'first_error': [],
                   'sdk_route_controller_exit': 0, 'coexistence_controller_exit': 0,
                   'forced_root_termination': process_exit['forced_root_termination'],
                   'root': process_exit['root'], 'processes': process_exit['children'],
                   'process_start_coverage': {'complete': True}}
        (tmp_path / 'exit-input.json').write_text(json.dumps(receipt), encoding='utf-8')
        result = owner_script(tmp_path, '''
$inputReceipt=Get-Content (Join-Path $RunRoot 'exit-input.json') -Raw | ConvertFrom-Json
$receipt=[ordered]@{}
foreach ($p in $inputReceipt.PSObject.Properties) {$receipt[$p.Name]=$p.Value}
@{host_exit=(Get-ObservationExitCode $receipt); shutdown=(Get-ProcessExitStatus $receipt)} |
    ConvertTo-Json -Depth 8 -Compress
''')
        assert process_exit['original_host_exit_code'] == 0
        assert result['host_exit'] == process_exit['replayed_host_exit_code'] == 1, result
        assert result['shutdown'] == process_exit['assessment'], result
    assert evidence['coexistence_go'] is False
    assert evidence['go_configurations'] == []


@pytest.mark.parametrize('timeout,confirmed,publish_failure', [
    (False, True, False), (True, True, False), (True, False, False), (True, True, True)])
def test_launch_refusal_reclaims_coexistence_helper_before_releasing_gate(tmp_path, timeout, confirmed, publish_failure):
    # Run the production finally block with no root-created.json. The handle stub
    # rejects disposal while alive and models a helper ignoring cancellation.
    result = owner_script(tmp_path, '''
$plan=@{run_id='owned-run'}; $PlanSha256=('a'*64)
$receipt=[ordered]@{root_only_stop='not_started'; first_error=@('client already exists')
    process_start_coverage=@{complete=$false}}
$coexistenceExitConfirmed=$false
$script:timeout=''' + ('$true' if timeout else '$false') + '''
$script:confirmed=''' + ('$true' if confirmed else '$false') + '''
''' + ("function Write-Receipt($Name,$Value) {throw 'cancel publication failed'}\n" if publish_failure else '') + '''
$coexistenceController=[pscustomobject]@{alive=$true; disposed=$false; killed=$false; ExitCode=1; waits=@()}
$coexistenceController | Add-Member ScriptMethod WaitForExit {
    param($ms)
    $this.waits += $ms
    if ($this.killed -and !$script:confirmed) {return $false}
    if ($this.alive -and ($script:timeout -or !(Test-Path (Join-Path $private 'coexistence-cancel.json')))) {return $false}
    $this.alive=$false
    return $true
}
$coexistenceController | Add-Member ScriptMethod Kill {$this.killed=$true; if ($script:confirmed) {$this.alive=$false}}
$coexistenceController | Add-Member ScriptMethod Dispose {
    if ($this.alive) {throw 'live helper handle disposed'}
    $this.disposed=$true
}
$text=[IO.File]::ReadAllText($Source)
$begin=$text.IndexOf('    if ($coexistenceController) {')
$end=$text.IndexOf('    if ($sdkController) {', $begin)
. ([scriptblock]::Create($text.Substring($begin,$end-$begin)))
$owned=@{}; $process=$null; $processStarts=$null
$launchGate=[pscustomobject]@{released=$false}
$launchGate | Add-Member ScriptMethod Dispose {
    if ($coexistenceController.alive -or !$coexistenceExitConfirmed) {throw 'gate released before confirmed helper exit'}
    $this.released=$true
}
$gateTry=@($ast.FindAll({param($n) $n -is [Management.Automation.Language.TryStatementAst] -and
    $n.Finally -and $n.Finally.Extent.Text.Contains('if ($launchGate')},$true))[-1]
. ([scriptblock]::Create($gateTry.Extent.Text))
@{alive=$coexistenceController.alive; disposed=$coexistenceController.disposed
    killed=$coexistenceController.killed; waits=$coexistenceController.waits
    confirmed=$coexistenceExitConfirmed; gate_released=$launchGate.released; receipt=$receipt} | ConvertTo-Json -Depth 8 -Compress
''')
    assert result['alive'] is (not confirmed) and result['disposed'] is confirmed, result
    assert result['confirmed'] is confirmed and result['gate_released'] is confirmed, result
    assert result['killed'] is timeout, result
    assert result['waits'] == ([15000, 5000] if timeout else [15000]), result
    assert ('coexistence_cleanup_error' in result['receipt']) is timeout, result
    if confirmed:
        assert result['receipt']['coexistence_controller_exit'] == 1
    assert result['receipt']['coexistence_exit_confirmed'] is confirmed
    if publish_failure:
        assert not (tmp_path / 'private/coexistence-cancel.json').exists()
    else:
        assert json.loads((tmp_path / 'private/coexistence-cancel.json').read_text(encoding='utf-8-sig')) == {
            'run_id': 'owned-run', 'plan_sha256': 'a' * 64}


def test_real_owned_helper_exits_on_cancel_without_a_game_root(tmp_path):
    repo = str(Path(__file__).resolve().parents[1])
    (tmp_path / 'controller.py').write_text('''
import sys, time
from pathlib import Path
sys.path.insert(0, ''' + repr(repo) + ''')
from acceptance.local_runtime.coexistence import check_cancelled
private = Path(sys.argv[1])
(private / 'waiting').write_text('armed')
while True:
    try:
        check_cancelled(private, 'owned-run', 'a' * 64)
    except RuntimeError as error:
        print(str(error), flush=True)
        raise SystemExit(1)
    time.sleep(.01)
''', encoding='utf-8')
    result = owner_script(tmp_path, '''
$plan=@{run_id='owned-run'}; $PlanSha256=('a'*64); $receipt=[ordered]@{}
$coexistenceExitConfirmed=$false
$coexistenceController=Start-Process $Python -WindowStyle Hidden -PassThru -ArgumentList @(
    '-B', ('"'+(Join-Path $RunRoot 'controller.py')+'"'), ('"'+$private+'"')) `
    -RedirectStandardOutput (Join-Path $private 'stdout') -RedirectStandardError (Join-Path $private 'stderr')
$null=$coexistenceController.Handle
try {
    $until=[DateTime]::UtcNow.AddSeconds(5)
    while (!(Test-Path (Join-Path $private 'waiting'))) {
        if ($coexistenceController.HasExited -or [DateTime]::UtcNow -gt $until) {throw 'helper did not arm'}
        Start-Sleep -Milliseconds 10
    }
    $text=[IO.File]::ReadAllText($Source)
    $begin=$text.IndexOf('    if ($coexistenceController) {')
    $end=$text.IndexOf('    if ($sdkController) {', $begin)
    . ([scriptblock]::Create($text.Substring($begin,$end-$begin)))
    @{confirmed=$coexistenceExitConfirmed; receipt=$receipt
        root_exists=(Test-Path (Join-Path $private 'root-created.json'))
        output=([IO.File]::ReadAllText((Join-Path $private 'stdout')).Trim())} | ConvertTo-Json -Depth 5 -Compress
} finally {
    # The production block disposes only after confirming exit.
    if (!$coexistenceExitConfirmed) {
        $coexistenceController.Kill(); $null=$coexistenceController.WaitForExit(3000); $coexistenceController.Dispose()
    }
}
''')
    assert result['confirmed'] is True and result['root_exists'] is False
    assert result['output'] == 'coexistence_cancelled'
    assert result['receipt'] == {'coexistence_controller_exit': 1, 'coexistence_exit_confirmed': True}


def test_live_helper_blocks_next_launch_after_owner_process_actually_exits(tmp_path):
    # Use the real startup block, OS lock and helper. Only termination confirmation
    # is fault-injected; the old owner must actually exit before reacquisition.
    (tmp_path / 'helper.py').write_text('import time; time.sleep(60)')
    (tmp_path / 'exiting-owner.ps1').write_text(r'''
param($Source,$RunRoot,$Python)
$ErrorActionPreference='Stop'; Set-StrictMode -Version Latest
Add-Type -Path (Join-Path (Split-Path $Source) 'host_direct_native.cs')
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
foreach ($name in @('Get-Failure','Write-Receipt','Get-ObservationExitCode')) {
    $fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
$private=Join-Path $RunRoot 'private'; $plan=@{run_id='owned-run'}; $PlanSha256=('a'*64)
$receipt=[ordered]@{root_only_stop='not_started'; first_error=@('launch refused'); process_start_coverage=@{complete=$false}}
$coexistence=@{python=$Python}; $entry=Join-Path $RunRoot 'helper.py'
$coexistenceExitConfirmed=$false; $owned=@{}; $process=$null; $processStarts=$null
$launchGate=[Ark40M1.Native]::AcquireLaunchGate($RunRoot)
$text=[IO.File]::ReadAllText($Source)
$begin=$text.IndexOf("        `$launchGate.BeginHelper('coexistence')")
if ($begin -lt 0) {$begin=$text.IndexOf('        $coexistenceController = Start-Process')}
$end=$text.IndexOf('        $armDeadline =', $begin)
. ([scriptblock]::Create($text.Substring($begin,$end-$begin)))
$realHelper=$coexistenceController
$observed=[Ark40M1.Native]::FromLaunch($realHelper.SafeHandle)
# Model the reported WaitForExit(false) branch without killing the real helper.
$coexistenceController=[pscustomobject]@{ExitCode=1}
$coexistenceController | Add-Member ScriptMethod WaitForExit {param($ms) return $false}
$coexistenceController | Add-Member ScriptMethod Kill {}
$coexistenceController | Add-Member ScriptMethod Dispose {throw 'unconfirmed helper disposed'}
$begin=$text.IndexOf('    if ($coexistenceController) {')
$end=$text.IndexOf('    if ($sdkController) {', $begin)
. ([scriptblock]::Create($text.Substring($begin,$end-$begin)))
@{pid=$observed.Pid; born=[string]$observed.Born; confirmed=$coexistenceExitConfirmed} |
    ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $private 'helper-probe.json') -Encoding UTF8
$gateTry=@($ast.FindAll({param($n) $n -is [Management.Automation.Language.TryStatementAst] -and
    $n.Finally -and $n.Finally.Extent.Text.Contains('if ($launchGate')},$true))[-1]
. ([scriptblock]::Create($gateTry.Extent.Text))
exit (Get-ObservationExitCode $receipt)
''', encoding='utf-8-sig')
    result = owner_script(tmp_path, r'''
Add-Type -Path (Join-Path (Split-Path $Source) 'host_direct_native.cs')
$shell=(Get-Command powershell.exe).Source
$owner=Start-Process $shell -WindowStyle Hidden -PassThru -ArgumentList @('-NoProfile','-File',
    ('"'+(Join-Path $RunRoot 'exiting-owner.ps1')+'"'), ('"'+$Source+'"'), ('"'+$RunRoot+'"'), ('"'+$Python+'"')) `
    -RedirectStandardOutput (Join-Path $private 'owner.stdout') -RedirectStandardError (Join-Path $private 'owner.stderr')
$null=$owner.Handle; $helper=$null; $gate=$null
try {
    if (!$owner.WaitForExit(10000)) {throw 'fixture owner did not exit'}
    $probe=Get-Content (Join-Path $private 'helper-probe.json') -Raw | ConvertFrom-Json
    $helper=Get-Process -Id $probe.pid; $null=$helper.Handle
    $observed=[Ark40M1.Native]::FromLaunch($helper.SafeHandle)
    if ([string]$observed.Born -ne $probe.born) {throw 'fixture helper birth changed'}
    $rejected=$false; $reason=''
    try {$gate=[Ark40M1.Native]::AcquireLaunchGate($RunRoot)} catch {$rejected=$true; $reason=$_.Exception.Message}
    if ($gate) {$gate.Dispose(); $gate=$null}
    $alive=(!$helper.HasExited)
    $helper.Kill(); if (!$helper.WaitForExit(3000)) {throw 'fixture helper cleanup failed'}
    $gate=[Ark40M1.Native]::AcquireLaunchGate($RunRoot)
    @{owner_exit=$owner.ExitCode; confirmed=$probe.confirmed; helper_alive=$alive
        rejected=$rejected; reason=$reason; reacquired_after_helper_exit=($null -ne $gate)} | ConvertTo-Json -Compress
} finally {
    if ($gate) {$gate.Dispose()}
    if ($helper) {if (!$helper.HasExited) {$helper.Kill(); $null=$helper.WaitForExit(3000)}; $helper.Dispose()}
    if (!$owner.HasExited) {$owner.Kill(); $null=$owner.WaitForExit(3000)}; $owner.Dispose()
}
''')
    assert result['owner_exit'] == 1 and result['confirmed'] is False
    assert result['helper_alive'] is True and result['rejected'] is True, result
    assert 'Prior M1 helper is still active' in result['reason'], result
    assert result['reacquired_after_helper_exit'] is True


@pytest.mark.parametrize('journal', ['pending', 'truncated', 'reused_pid', 'empty'])
def test_launch_gate_journal_fails_closed_for_uncertain_launch_but_allows_reused_pid(tmp_path, journal):
    (tmp_path / 'journal-case').write_text(journal)
    result = owner_script(tmp_path, r'''
Add-Type -Path (Join-Path (Split-Path $Source) 'host_direct_native.cs')
$mode=Get-Content (Join-Path $RunRoot 'journal-case')
$text=''
if ($mode -eq 'pending') {$text="M1-HELPERS-1`ncoexistence pending`n"}
if ($mode -eq 'truncated') {$text="M1-HELPERS-1`ncoexistence 123"}
if ($mode -eq 'reused_pid') {
    $me=Get-Process -Id $PID
    $observed=[Ark40M1.Native]::FromLaunch($me.SafeHandle)
    $text="M1-HELPERS-1`ncoexistence $PID $($observed.Born-1)`n"
}
[IO.File]::WriteAllText((Join-Path $RunRoot '.m1-host-direct.lock'),$text)
$gate=$null; $accepted=$false
try {$gate=[Ark40M1.Native]::AcquireLaunchGate($RunRoot); $accepted=$true} catch {}
finally {if ($gate) {$gate.Dispose()}}
@{accepted=$accepted} | ConvertTo-Json -Compress
''')
    assert result['accepted'] is (journal in ('reused_pid', 'empty'))


def test_unconfirmed_native_child_fails_without_being_stopped_by_owner(tmp_path):
    (tmp_path / 'parent.py').write_text('''
import subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])
print(child.pid, flush=True)
time.sleep(20)
''')
    result = owner_script(tmp_path, '''
Add-Type -Path ([IO.Path]::ChangeExtension($Source, '.native.cs').Replace('host_direct_observation.native.cs', 'host_direct_native.cs'))
$process=Start-Process $Python -WindowStyle Hidden -PassThru -ArgumentList @('-u', ('"'+(Join-Path $RunRoot 'parent.py')+'"')) `
    -RedirectStandardOutput (Join-Path $private 'parent.stdout') -RedirectStandardError (Join-Path $private 'parent.stderr')
$root=$null; $fixtureChild=$null
try {
    $root=[Ark40M1.Native]::FromLaunch($process.SafeHandle)
    $owned=@{}; $owned.Add($root.Pid,$root)
    $until=[DateTime]::UtcNow.AddSeconds(5)
    do {
        $childId=Get-Content (Join-Path $private 'parent.stdout') -ErrorAction SilentlyContinue
        $script:fixtureRows=@([Ark40M1.Native]::Snapshot() | Where-Object {$_.Parent -eq $root.Pid -and $_.Pid -eq $childId})
        if ([DateTime]::UtcNow -gt $until) { throw 'fixture child not observed' }
        Start-Sleep -Milliseconds 20
    } while (!$script:fixtureRows.Count)
    if ($script:fixtureRows.Count -ne 1) { throw 'unexpected fixture child count' }
    # Retain a separate fixture cleanup handle before making the observation untrusted.
    $fixtureChild=Get-Process -Id $script:fixtureRows[0].Pid
    $null=$fixtureChild.Handle
    $script:fixtureRows[0].Name='wrong-image.exe'
    $fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Find-Children'},$true)
    . ([scriptblock]::Create($fn.Extent.Text.Replace('[Ark40M1.Native]::Snapshot()', '$script:fixtureRows')))
    $issues=@{}
    Find-Children $owned $issues @{} @{}
    $root.StopRoot(); $null=$process.WaitForExit(3000)
    $receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); sdk_route_controller_exit=0
        unresolved_descendants=(Convert-PidIssues $issues)}
    @{host_exit=(Get-ObservationExitCode $receipt); reason=@($issues.Values)[0]
        owned_count=$owned.Count; unconfirmed_child_alive=(!$fixtureChild.HasExited)} | ConvertTo-Json -Compress
} finally {
    if ($fixtureChild) { if (!$fixtureChild.HasExited) {$fixtureChild.Kill(); $null=$fixtureChild.WaitForExit(3000)}; $fixtureChild.Dispose() }
    if (!$process.HasExited) {$process.Kill(); $null=$process.WaitForExit(3000)}
    if ($root) {$root.Dispose()}; $process.Dispose()
}
''')
    assert result == {'host_exit': 1, 'reason': 'native_parent_birth_or_image_mismatch',
                      'owned_count': 1, 'unconfirmed_child_alive': True}, result


@pytest.mark.parametrize('unknown_child', [False, True])
def test_host_process_record_controls_sdk_verdict(tmp_path, unknown_child):
    result = owner_script(tmp_path, '''
$plan=@{run_id='owned-run'}; $PlanSha256=('a'*64)
$receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@()
    root=@{pid=5160; birth_filetime=123}; unresolved_descendants=@{}; unregistered_descendants=@{}
    process_start_coverage=@{source='job_completion_port_and_accounting'; complete=$true; root_pid=5160; armed_filetime='122'
        root_birth_filetime='123'; total_processes=1; observed_starts=1; active_processes=0}}
''' + ("$receipt.unresolved_descendants=@{'36548'='native_parent_birth_or_image_mismatch'}\n" if unknown_child else '') + '''
$text=[IO.File]::ReadAllText($Source)
$begin=$text.IndexOf("Write-Receipt 'host-process-check.json'")
$end=$text.IndexOf('if (-not $sdkController.WaitForExit', $begin)
. ([scriptblock]::Create($text.Substring($begin, $end-$begin)))
[IO.File]::ReadAllText((Join-Path $private 'host-process-check.json'))
''')
    from acceptance.local_runtime.sdk_route_client import host_process_verified
    assert host_process_verified({'host_process_check': result, 'run_id': 'owned-run',
        'plan_sha256': 'a' * 64, 'root': {'pid': 5160, 'created': '123'}}) is (not unknown_child)
    assert result['exit_code'] == int(unknown_child)


@pytest.mark.parametrize('registration', ['missing', 'valid', 'wrong_hash', 'wrong_path'])
def test_native_verified_child_requires_frozen_registration(tmp_path, registration):
    (tmp_path / 'parent.py').write_text('''
import subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])
print(child.pid, flush=True)
time.sleep(20)
''')
    result = owner_script(tmp_path, '''
Add-Type -Path (Join-Path (Split-Path $Source) 'host_direct_native.cs')
$process=Start-Process $Python -WindowStyle Hidden -PassThru -ArgumentList @('-u', ('"'+(Join-Path $RunRoot 'parent.py')+'"')) `
    -RedirectStandardOutput (Join-Path $private 'parent.stdout') -RedirectStandardError (Join-Path $private 'parent.stderr')
$root=$null; $fixtureChild=$null; $owned=@{}
try {
    $root=[Ark40M1.Native]::FromLaunch($process.SafeHandle)
    $owned.Add($root.Pid,$root)
    $until=[DateTime]::UtcNow.AddSeconds(5)
    do {
        $childId=Get-Content (Join-Path $private 'parent.stdout') -ErrorAction SilentlyContinue
        $rows=@([Ark40M1.Native]::Snapshot() | Where-Object {$_.Parent -eq $root.Pid -and $_.Pid -eq $childId})
        if ([DateTime]::UtcNow -gt $until) { throw 'fixture child not observed' }
        Start-Sleep -Milliseconds 20
    } while (!$rows.Count)
    $fixtureChild=Get-Process -Id $rows[0].Pid
    $null=$fixtureChild.Handle
    $allowed=@{}; $issues=@{}; $unregistered=@{}
''' + {
        'missing': '',
        'valid': '$allowed[$Python]=(Get-FileHash -LiteralPath $Python).Hash\n',
        'wrong_hash': "$allowed[$Python]=('0'*64)\n",
        'wrong_path': "$allowed[(Join-Path $RunRoot (Split-Path $Python -Leaf))]=(Get-FileHash -LiteralPath $Python).Hash\n",
    }[registration] + '''
    $fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Find-Children'},$true)
    # Scope this fixture to the real child's snapshot row, excluding console helpers.
    $script:fixtureRows=$rows
    . ([scriptblock]::Create($fn.Extent.Text.Replace('[Ark40M1.Native]::Snapshot()', '$script:fixtureRows')))
    Find-Children $owned $issues $allowed $unregistered
    $child=$owned[$fixtureChild.Id]
    if (!$child -or $child.Parent -ne $root.Pid -or $child.Born -lt $root.Born -or $child.Image -ine $Python) {
        throw 'child native identity not retained'
    }
    # Repeated observation must not erase the registration failure.
    Find-Children $owned $issues $allowed $unregistered
    $stopRefused=$false
    try {$child.StopRoot()} catch {$stopRefused=$true}
    $root.StopRoot(); $null=$process.WaitForExit(3000)
    $plan=@{run_id='owned-run'}; $PlanSha256=('a'*64)
    $receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); sdk_route_controller_exit=0
        root=@{pid=$root.Pid; birth_filetime=$root.Born}
        unresolved_descendants=(Convert-PidIssues $issues)
        unregistered_descendants=(Convert-PidIssues $unregistered)
        process_start_coverage=@{source='job_completion_port_and_accounting'; complete=$true; root_pid=$root.Pid
            armed_filetime=[string]($root.Born-1); root_birth_filetime=[string]$root.Born
            total_processes=$owned.Count; observed_starts=$owned.Count; active_processes=0}}
    $text=[IO.File]::ReadAllText($Source)
    $begin=$text.IndexOf("Write-Receipt 'host-process-check.json'")
    $end=$text.IndexOf('if (-not $sdkController.WaitForExit', $begin)
    . ([scriptblock]::Create($text.Substring($begin, $end-$begin)))
    @{host_exit=(Get-ObservationExitCode $receipt); owned_count=$owned.Count
        child_alive=(!$fixtureChild.HasExited); child_stop_refused=$stopRefused
        child_pid=$child.Pid; root_pid=$root.Pid; root_birth=[string]$root.Born
        unregistered=(Convert-PidIssues $unregistered)
        process_check=(Get-Content (Join-Path $private 'host-process-check.json') -Raw | ConvertFrom-Json)} | ConvertTo-Json -Depth 10 -Compress
} finally {
    if ($fixtureChild) {if (!$fixtureChild.HasExited) {$fixtureChild.Kill(); $null=$fixtureChild.WaitForExit(3000)}; $fixtureChild.Dispose()}
    if (!$process.HasExited) {$process.Kill(); $null=$process.WaitForExit(3000)}
    foreach ($member in $owned.Values) {$member.Dispose()}; $process.Dispose()
}
''')
    accepted = registration == 'valid'
    assert result['owned_count'] >= 2 and result['child_alive'] and result['child_stop_refused'], result
    assert result['host_exit'] == int(not accepted), result
    assert bool(result['unregistered']) is (not accepted), result
    from acceptance.local_runtime.sdk_route_client import host_process_verified
    assert host_process_verified({'host_process_check': result['process_check'], 'run_id': 'owned-run',
        'plan_sha256': 'a' * 64, 'root': {'pid': result['root_pid'], 'created': result['root_birth']}}) is accepted


@pytest.mark.parametrize('fault', [None, 'missing', 'unpinned', 'digest', 'traversal', 'absolute', 'dll', 'duplicate'])
def test_child_registration_is_bound_to_frozen_copy_inputs(tmp_path, fault):
    filename = {'traversal': '../child.exe', 'absolute': 'C:/child.exe', 'dll': 'child.dll'}.get(fault, 'child.exe')
    plan = {'files': {filename: 'a' * 64}, 'allowed_child_images': {filename: 'a' * 64}}
    if fault == 'missing': plan.pop('allowed_child_images')
    if fault == 'unpinned': plan['files'] = {}
    if fault == 'digest': plan['allowed_child_images'][filename] = 'b' * 64
    if fault == 'duplicate':
        plan['files']['./child.exe'] = 'a' * 64
        plan['allowed_child_images']['./child.exe'] = 'a' * 64
    (tmp_path / 'fixture-plan.json').write_text(json.dumps(plan))
    result = owner_script(tmp_path, '''
$plan=Get-Content (Join-Path $RunRoot 'fixture-plan.json') -Raw | ConvertFrom-Json
try {
    $allowed=Get-AllowedChildImages $plan $RunRoot
    @{accepted=$true; count=$allowed.Count; digest=$allowed[(Join-Path $RunRoot 'child.exe')]} | ConvertTo-Json -Compress
} catch { @{accepted=$false; error=$_.Exception.Message} | ConvertTo-Json -Compress }
''')
    assert result['accepted'] is (fault is None), result
    if fault is None:
        assert result['count'] == 1 and result['digest'] == 'a' * 64


@pytest.mark.parametrize('case', ['short_unregistered', 'short_registered', 'registered', 'unregistered',
                                  'missing_event', 'active_child', 'grandchild'])
def test_process_start_accounting_covers_between_snapshot_children(tmp_path, case):
    # The parent waits for a gate so the first snapshot has no child. The short
    # child finishes before the next snapshot, just like review R4's reproducer.
    (tmp_path / 'parent.py').write_text('''
import ctypes, json, os, pathlib, subprocess, sys, time
base = pathlib.Path(__file__).parent
(base / 'ready').touch()
while not (base / 'go').exists(): time.sleep(.005)
mode = (base / 'case').read_text()
code = 'import time; time.sleep(20)' if mode == 'active_child' else 'pass'
if mode in ('registered', 'unregistered'): code = 'import time; time.sleep(.2)'
if mode == 'grandchild':
    code = 'import subprocess,sys; subprocess.run([sys.executable,"-c","pass"])'
before = time.monotonic()
command = [os.environ['ComSpec'], '/d', '/c', 'exit', '0'] if mode.startswith('short_') or mode == 'missing_event' else [sys.executable, '-c', code]
child = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
(base / 'child-pid').write_text(str(child.pid))
if mode != 'active_child': child.wait()
times = [ctypes.c_ulonglong() for _ in range(4)]
query_times = ctypes.WinDLL('kernel32', use_last_error=True).GetProcessTimes
query_times.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
if not query_times(int(child._handle), *(ctypes.byref(t) for t in times)): raise ctypes.WinError(ctypes.get_last_error())
(base / 'child-result.json').write_text(json.dumps({'pid': child.pid,
    'exit': child.poll(), 'elapsed_ms': (time.monotonic()-before)*1000,
    'birth_filetime': str(times[0].value), 'exit_filetime': str(times[1].value),
    'lifetime_ms': (times[1].value-times[0].value)/10000 if times[1].value else None}))
while not (base / 'finish').exists(): time.sleep(.005)
''')
    (tmp_path / 'case').write_text(case)
    result = owner_script(tmp_path, '''
Add-Type -Path (Join-Path (Split-Path $Source) 'host_direct_native.cs')
$text=[IO.File]::ReadAllText($Source)
$mode=[IO.File]::ReadAllText((Join-Path $RunRoot 'case'))
$capture=$null; $process=$null; $fixtureChild=$null; $owned=@{}; $issues=@{}; $unregistered=@{}; $allowed=@{}
$allowed[$Python]=(Get-FileHash -LiteralPath $Python).Hash
if ($mode -in @('short_unregistered','unregistered','grandchild')) { $allowed=@{} }
if ($mode -in @('short_registered','missing_event')) {
    $allowed[$env:ComSpec]=(Get-FileHash -LiteralPath $env:ComSpec).Hash
}
$console=Join-Path $env:SystemRoot 'System32/conhost.exe'
$allowed[$console]=(Get-FileHash -LiteralPath $console).Hash
try {
    if ($text.Contains('$processStarts.Launch')) {
        $capture=[Ark40M1.ProcessStarts]::new()
        $process=$capture.Launch($Python, ('"'+(Join-Path $RunRoot 'parent.py')+'"'), $RunRoot, $true)
    } else {
        $process=Start-Process $Python -WindowStyle Hidden -PassThru -ArgumentList ('"'+(Join-Path $RunRoot 'parent.py')+'"')
    }
    $root=[Ark40M1.Native]::FromLaunch($process.SafeHandle); $owned.Add($root.Pid,$root)
    $until=[DateTime]::UtcNow.AddSeconds(5)
    while (!(Test-Path (Join-Path $RunRoot 'ready'))) {
        if ([DateTime]::UtcNow -gt $until) {throw 'fixture parent timeout'}
        Start-Sleep -Milliseconds 10
    }
    Find-Children $owned $issues $allowed $unregistered
    $initial=@($owned.Values | Where-Object {$_.Image -ieq $Python -and $_.Pid -ne $root.Pid})
    if ($capture) { Receive-ProcessStarts $capture $owned $issues $allowed $unregistered }
    [IO.File]::WriteAllText((Join-Path $RunRoot 'go'),'go')
    while (!(Test-Path (Join-Path $RunRoot 'child-result.json'))) {
        if ([DateTime]::UtcNow -gt $until) {throw 'fixture child timeout'}
        if ($capture -and $mode -in @('registered','unregistered','grandchild','active_child')) {
            Receive-ProcessStarts $capture $owned $issues $allowed $unregistered
        }
        Start-Sleep -Milliseconds 1
    }
    $childResult=Get-Content (Join-Path $RunRoot 'child-result.json') -Raw | ConvertFrom-Json
    if ($mode -eq 'active_child') { $fixtureChild=Get-Process -Id $childResult.pid; $null=$fixtureChild.Handle }
    $finalSnapshot=@([Ark40M1.Native]::Snapshot() | Where-Object {$_.Pid -eq $childResult.pid})
    if ($capture -and $mode -eq 'missing_event') {
        # Lose a real queued start deliberately. Cumulative accounting must expose
        # the gap even though both snapshots are empty.
        foreach ($event in $capture.Drain()) {if ($event.Process) {$event.Process.Dispose()}}
    }
    [IO.File]::WriteAllText((Join-Path $RunRoot 'finish'),'finish')
    if (!$process.WaitForExit(3000)) {throw 'fixture parent did not exit'}
    $coverage=$null
    if ($capture) { $coverage=Complete-ProcessStarts $capture $root $owned $issues $allowed $unregistered }
    Find-Children $owned $issues $allowed $unregistered
    $plan=@{run_id='owned-run'}; $PlanSha256=('a'*64)
    $receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); sdk_route_controller_exit=0
        root=@{pid=$root.Pid; birth_filetime=$root.Born}
        unresolved_descendants=(Convert-PidIssues $issues); unregistered_descendants=(Convert-PidIssues $unregistered)
        process_start_coverage=$coverage}
    $begin=$text.IndexOf("Write-Receipt 'host-process-check.json'")
    $end=$text.IndexOf('if (-not $sdkController.WaitForExit', $begin)
    . ([scriptblock]::Create($text.Substring($begin, $end-$begin)))
    @{host_exit=(Get-ObservationExitCode $receipt); initial_children=$initial.Count
        final_snapshot_children=$finalSnapshot.Count; child=$childResult; root_pid=$root.Pid; root_birth=[string]$root.Born
        process_check=(Get-Content (Join-Path $private 'host-process-check.json') -Raw | ConvertFrom-Json)} |
        ConvertTo-Json -Depth 10 -Compress
} finally {
    if ($fixtureChild) {if (!$fixtureChild.HasExited) {$fixtureChild.Kill(); $null=$fixtureChild.WaitForExit(3000)}; $fixtureChild.Dispose()}
    if ($process) {if (!$process.HasExited) {$process.Kill(); $null=$process.WaitForExit(3000)}; $process.Dispose()}
    foreach ($member in $owned.Values) {$member.Dispose()}
    if ($capture) {$capture.Dispose()}
}
''')
    (tmp_path / 'observed-result.json').write_text(json.dumps(result, indent=2))
    assert result['initial_children'] == 0, result
    if case.startswith('short_'):
        assert result['final_snapshot_children'] == 0 and result['child']['exit'] == 0, result
        assert 0 <= result['child']['lifetime_ms'] < 125, result
    from acceptance.local_runtime.sdk_route_client import host_process_verified
    # Even a registered short process fails when its native birth/image/parent
    # cannot be recovered; an empty snapshot can never grant ready.
    accepted = case == 'registered'
    assert result['host_exit'] == int(not accepted), result
    assert host_process_verified({'host_process_check': result['process_check'], 'run_id': 'owned-run',
        'plan_sha256': 'a' * 64, 'root': {'pid': result['root_pid'], 'created': result['root_birth']}}) is accepted, result


@pytest.mark.parametrize('observed_starts', [2, 3])
def test_start_notification_count_is_independent_of_verified_process_count(tmp_path, observed_starts):
    # Controlled counter values isolate notification loss from the existing real
    # native fixture which discards a notification after StartsSeen was updated.
    result = owner_script(tmp_path, '''
$root=[pscustomobject]@{Pid=5160; Born=123}
$owned=@{5160=$root; 5161=$null; 5162=$null}
$capture=[pscustomobject]@{RootPid=5160; ArmedFiletime=122; Failed=$false; RootSeen=$true; StartsSeen=''' + str(observed_starts) + '''}
$capture | Add-Member ScriptMethod Drain {return @()}
$capture | Add-Member ScriptMethod Counts {return [uint32[]]@(3,0)}
$coverage=Complete-ProcessStarts $capture $root $owned @{} @{} @{}
$receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); process_start_coverage=$coverage}
@{verified_count=$owned.Count; coverage=$coverage; host_exit=(Get-ObservationExitCode $receipt)} |
    ConvertTo-Json -Depth 5 -Compress
''')
    coverage = result['coverage']
    assert result['verified_count'] == coverage['total_processes'] == 3
    assert coverage['observed_starts'] == observed_starts and coverage['active_processes'] == 0
    assert coverage['complete'] is (observed_starts == 3), result
    assert result['host_exit'] == int(observed_starts != 3), result
    (tmp_path / 'count-result.json').write_text(json.dumps(result, indent=2))


@pytest.mark.parametrize('exit_code', [0, 1, 13])
def test_owner_polls_paired_controller_before_sdk_stop(tmp_path, exit_code):
    """The SDK controller can still be waiting when the lobby controller fails."""
    (tmp_path / 'controller.py').write_text(
        'import time\nfrom pathlib import Path\n'
        'until = time.monotonic() + 8\n'
        'while not Path("finish").exists() and time.monotonic() < until:\n'
        '    time.sleep(.01)\n'
        f'raise SystemExit({exit_code} if Path("finish").exists() else 99)\n')
    result = owner_script(tmp_path, r'''
$poll=@($ast.FindAll({param($n)
    $n -is [Management.Automation.Language.IfStatementAst] -and
    $n.Extent.Text.StartsWith('if ($sdkRoute) {') -and $n.Extent.Text.Contains('sdk-route-stop-request.json')
}, $true))
if ($poll.Count -ne 1) {throw 'unexpected observation loop'}
$onePoll=[scriptblock]::Create('do {' + [Environment]::NewLine + $poll[0].Extent.Text +
    [Environment]::NewLine + '$continued = $true } while ($false)')
$sdkRoute=$true
$sdkController=[pscustomobject]@{HasExited=$false}
$coexistenceController=Start-Process -FilePath $Python -WindowStyle Hidden -PassThru -WorkingDirectory $RunRoot `
    -ArgumentList @('-B','-I','controller.py') -RedirectStandardOutput (Join-Path $RunRoot 'out.log') `
    -RedirectStandardError (Join-Path $RunRoot 'err.log')
try {
    $null=$coexistenceController.Handle
    $clock=[Diagnostics.Stopwatch]::StartNew()
    $receipt=[ordered]@{coexistence_controller_pid=$coexistenceController.Id;outcome='process_created'}
    $continued=$false
    . $onePoll
    if (!$continued -or $coexistenceController.HasExited) {throw 'premature stop with active peer'}
    [IO.File]::WriteAllText((Join-Path $RunRoot 'finish'),'')
    if (!$coexistenceController.WaitForExit(5000)) {throw 'fixture timeout'}
    $continued=$false
    . $onePoll
    $final=Get-ObservationOutcome $receipt.outcome $true
    @{exit=$coexistenceController.ExitCode;continued=$continued;result=$final
      witness=$receipt['coexistence_controller_exit']
      timed=$receipt.Contains('coexistence_failure_observed_ms')} | ConvertTo-Json -Compress
} finally { $coexistenceController.Dispose() }
''')
    assert result['exit'] == exit_code
    assert result['continued'] is (exit_code == 0)
    assert result['witness'] == (exit_code or None)
    assert result['timed'] is (exit_code != 0)
    assert result['result'] == ('coexistence_controller_failed' if exit_code else 'root_exited')
