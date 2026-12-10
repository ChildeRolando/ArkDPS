"""Run the Windows owner functions without launching a game or using elevation."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from acceptance.local_runtime.prepare_sdk_route import windows_powershell_env


pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell 5.1 owner')
SOURCE = Path(__file__).resolve().parents[1] / 'acceptance/local_runtime/host_direct_observation.ps1'


def owner_script(tmp_path, body):
    script = tmp_path / 'owner-test.ps1'
    script.write_text('''
param([string]$Source, [string]$RunRoot, [string]$Python)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'owner parse error' }
foreach ($name in @('Get-ObservationExitCode','Convert-PidIssues','Write-Receipt','Get-Failure','Assert-FileHash','Assert-PlainPath','Get-AllowedChildImages')) {
    $fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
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
$text=[IO.File]::ReadAllText($Source)
$begin=$text.IndexOf('$sdkController = Start-Process')
$end=$text.IndexOf('$armedFile =', $begin)
. ([scriptblock]::Create($text.Substring($begin, $end-$begin)))
try {
    Start-Sleep -Milliseconds 500
    if (!$sdkController.WaitForExit(5000)) { throw 'controller timeout' }
    $code=$sdkController.ExitCode
    $receipt=[ordered]@{root_only_stop='exit_confirmed'; first_error=@(); sdk_route_controller_exit=$code}
    @{controller_exit=$code; host_exit=(Get-ObservationExitCode $receipt)} | ConvertTo-Json -Compress
} finally { $sdkController.Dispose() }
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
    root=@{pid=5160; birth_filetime=123}; unresolved_descendants=@{}; unregistered_descendants=@{}}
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
        unregistered_descendants=(Convert-PidIssues $unregistered)}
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
