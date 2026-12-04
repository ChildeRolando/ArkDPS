"""Windows receipt publication races: real kernel sharing locks, no game launch."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import pytest

from acceptance.local_runtime import sdk_route_client as client

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows file sharing semantics')


def exclusive_writer(path):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x40000000, 0, None, 3, 0x80, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    return lambda: close(handle)


def test_real_exclusive_writer_release_is_retried_without_losing_record(tmp_path, monkeypatch):
    path = tmp_path / 'root-created.json'
    path.write_text('{"pid":5160,"birth_filetime":123}', encoding='utf-8')
    release = exclusive_writer(path)
    errors = []
    read = client.read_native_record

    def observed_read(candidate):
        try:
            return read(candidate)
        except OSError as error:
            errors.append(getattr(error, 'winerror', None))
            raise

    monkeypatch.setattr(client, 'read_native_record', observed_read)
    timer = threading.Timer(.1, release)
    timer.start()
    try:
        result = client.wait_native_record(path, time.monotonic() + 2)
    finally:
        timer.join()
    assert result == {'pid':5160, 'birth_filetime':123}
    assert errors and set(errors) == {32}


def test_real_persistent_exclusive_writer_times_out_with_native_cause(tmp_path):
    path = tmp_path / 'root-created.json'
    path.write_text('{"pid":5160}', encoding='utf-8')
    release = exclusive_writer(path)
    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError, match='winerror=32') as failure:
            client.wait_native_record(path, started + .1)
        assert failure.value.__cause__.winerror == 32
        assert time.monotonic() - started < 1
    finally:
        release()


@pytest.mark.parametrize('winerror', [5, 33])
def test_non_sharing_access_error_is_immediate_not_relabelled_timeout(tmp_path, monkeypatch, winerror):
    error = ctypes.WinError(winerror)
    def denied(_):
        raise error
    monkeypatch.setattr(client, 'read_native_record', denied)
    monkeypatch.setattr(client.time, 'sleep', lambda _: pytest.fail('persistent denial was retried'))
    with pytest.raises(OSError) as failure:
        client.wait_native_record(tmp_path/'record', time.monotonic() + 1)
    assert failure.value is error


def test_windows_owner_atomically_publishes_closed_receipt_without_overwrite(tmp_path):
    # Extract only the production function. Never execute the owner/game entry point.
    source = Path(client.__file__).with_name('host_direct_observation.ps1')
    script = tmp_path/'publish.ps1'
    script.write_text("""
param([string]$Source, [string]$RunRoot)
$ErrorActionPreference = 'Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'owner parse error' }
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Write-Receipt'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
$private=Join-Path $RunRoot 'private'
[IO.Directory]::CreateDirectory($private) | Out-Null
Write-Receipt 'root-created.json' @{pid=5160; payload=('x' * 1048576)}
$final=Join-Path $private 'root-created.json'
$first=[IO.File]::ReadAllText($final)
# Reopen exclusively: publication must have released its writer handle.
$handle=[IO.File]::Open($final,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::None)
$handle.Dispose()
$duplicate=$false
try { Write-Receipt 'root-created.json' @{pid=999} } catch { $duplicate=$true }
if (!$duplicate -or [IO.File]::ReadAllText($final) -ne $first) { throw 'receipt replaced' }
if (@(Get-ChildItem $private -Filter '*.publishing').Count) { throw 'staging file leaked' }
@{pid=($first | ConvertFrom-Json).pid; duplicate_rejected=$duplicate} | ConvertTo-Json -Compress
""", encoding='utf-8-sig')
    shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    from acceptance.local_runtime.prepare_sdk_route import windows_powershell_env
    completed = subprocess.run([str(shell),'-NoProfile','-File',str(script),str(source),str(tmp_path)],
        capture_output=True, text=True, timeout=15, env=windows_powershell_env())
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {'pid':5160,'duplicate_rejected':True}


def test_owner_final_name_is_hidden_until_writer_close(tmp_path):
    source = Path(client.__file__).with_name('host_direct_observation.ps1')
    script = tmp_path/'publication-barrier.ps1'
    # A barrier changes scheduling only, inside the production writer before its
    # flush/close. It exposes the formerly racy interval deterministically.
    script.write_text('''
param([string]$Source,[string]$RunRoot)
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Write-Receipt'},$true)
$body=$fn.Extent.Text.Replace('$file.Flush($true)', '[IO.File]::WriteAllText((Join-Path $RunRoot "writer-open"), "ready"); $until=[DateTime]::UtcNow.AddSeconds(5); while (!(Test-Path (Join-Path $RunRoot "release"))) { if ([DateTime]::UtcNow -gt $until) { throw "test barrier timeout" }; Start-Sleep -Milliseconds 10 }; $file.Flush($true)')
. ([scriptblock]::Create($body))
$private=Join-Path $RunRoot 'private'
[IO.Directory]::CreateDirectory($private) | Out-Null
Write-Receipt 'root-created.json' @{pid=5160}
''',encoding='utf-8-sig')
    shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    from acceptance.local_runtime.prepare_sdk_route import windows_powershell_env
    child = subprocess.Popen([str(shell),'-NoProfile','-File',str(script),str(source),str(tmp_path)],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=windows_powershell_env())
    try:
        deadline=time.monotonic()+5
        while not (tmp_path/'writer-open').exists() and time.monotonic()<deadline:
            time.sleep(.01)
        assert (tmp_path/'writer-open').exists()
        assert not (tmp_path/'private/root-created.json').exists()
    finally:
        (tmp_path/'release').write_text('release')
        stdout,stderr=child.communicate(timeout=10)
    assert child.returncode == 0, stderr
    assert json.loads((tmp_path/'private/root-created.json').read_text(encoding='utf-8-sig')) == {'pid':5160}


def test_unresolved_native_pid_keys_do_not_destroy_final_receipt(tmp_path):
    source=Path(client.__file__).with_name('host_direct_observation.ps1')
    script=tmp_path/'issues.ps1'
    script.write_text('''
param([string]$Source,[string]$RunRoot)
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
foreach($name in @('Convert-PidIssues','Write-Receipt')) {
    $fn=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
$issues=@{}; $issues[[uint32]36548]='native_parent_birth_or_image_mismatch'
$oldFailed=$false
try { $issues | ConvertTo-Json -ErrorAction Stop | Out-Null } catch { $oldFailed=$true }
if(!$oldFailed) { throw 'historical integer-key failure was not reproduced' }
$private=Join-Path $RunRoot 'private'; [IO.Directory]::CreateDirectory($private) | Out-Null
Write-Receipt 'host-bootstrap.json' @{unresolved_descendants=(Convert-PidIssues $issues)}
[IO.File]::ReadAllText((Join-Path $private 'host-bootstrap.json'))
''',encoding='utf-8-sig')
    from acceptance.local_runtime.prepare_sdk_route import windows_powershell_env
    shell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    result=subprocess.run([str(shell),'-NoProfile','-File',str(script),str(source),str(tmp_path)],
        capture_output=True,text=True,timeout=15,env=windows_powershell_env())
    assert result.returncode==0,result.stderr
    assert json.loads(result.stdout)=={'unresolved_descendants':{'36548':'native_parent_birth_or_image_mismatch'}}


def test_native_exit_preserves_last_sdk_evidence_and_first_failure():
    before={'ready':True,'failed':None,'events':[{'kind':'sdk_request'}],'entries':[{'coverage':'covered'}]}
    after=client.observed_root_exit(before)
    assert after['events']==before['events'] and after['entries']==before['entries']
    assert after['ready'] is False and after['failed']=='root_exited' and after['root_exited']
    assert before['ready'] is True
    assert client.observed_root_exit({**before,'failed':'unknown_sdk_target'})['failed']=='unknown_sdk_target'
