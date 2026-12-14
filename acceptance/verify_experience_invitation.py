"""Exercise the unmodified first-start path on a disposable GitHub Windows runner."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from windows_manifest import require_admin_test_host


# The portable entry may transfer control to a child (including when expanding
# an 8.3 path). Scope both UI Automation and cleanup to this fresh extraction.
SCOPE = r'''
using namespace System.Windows.Automation
$ErrorActionPreference = 'Stop'
function Get-InvitationClient {
    Get-Process -Name 'ArkDPS.Desktop' -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $env:ARKDPS_INVITATION_EXE }
}
'''

DECLINE = SCOPE + r'''
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$back = [PropertyCondition]::new([AutomationElement]::AutomationIdProperty, 'Back')
$save = [PropertyCondition]::new([AutomationElement]::AutomationIdProperty, 'SavePlan')
$watch = [Diagnostics.Stopwatch]::StartNew()
$seen = @{}
while ($watch.Elapsed.TotalSeconds -lt 35) {
    foreach ($client in Get-InvitationClient) {
      $owner = [PropertyCondition]::new([AutomationElement]::ProcessIdProperty, $client.Id)
      foreach ($window in [AutomationElement]::RootElement.FindAll([TreeScope]::Children, $owner)) {
        try {
            $seen["$($client.Id) $($window.Current.Name)"] = $true
            $no = $window.FindFirst([TreeScope]::Descendants, $back)
            if ($null -eq $no -or $no.Current.Name -ne '不同意') { continue }
            $yes = $window.FindFirst([TreeScope]::Descendants, $save)
            if ($null -eq $yes -or $yes.Current.Name -ne '同意加入') { continue }
            if (!$no.Current.IsEnabled -or !$yes.Current.IsEnabled) { continue }
        } catch {
            # A startup HWND can disappear while UI Automation enumerates it.
            continue
        }
        $no.GetCurrentPattern([InvokePattern]::Pattern).Invoke()
        exit 0
      }
    }
    Start-Sleep -Milliseconds 150
}
throw "First-launch invitation with both consent options was not found. Windows: $($seen.Keys -join ', ')"
'''

CLEANUP = SCOPE + r'''
foreach ($client in Get-InvitationClient) {
    taskkill.exe /PID $client.Id /T /F
    if (!$client.WaitForExit(10000)) { throw 'Test instance did not stop' }
}
'''


def launch(bundle, first):
    # The automatic GitHub update check uses the system HTTP proxy. Keep it
    # local. Never grant consent or run exit-time delivery during this test.
    exe = (bundle / 'ArkDPS.Desktop.exe').resolve(strict=True)
    env = dict(os.environ, HTTPS_PROXY='http://127.0.0.1:1', NO_PROXY='', ARKDPS_INVITATION_EXE=str(exe))
    shell = ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command']
    runtime = bundle / 'collector/runtime'
    previous = set(runtime.glob('wpf-collector-*.log'))
    app = subprocess.Popen([exe], cwd=bundle, env=env)
    try:
        if first:
            subprocess.run([*shell, DECLINE], env=env, check=True, timeout=50)
        # MainWindow.Start creates a bridge only after the modal invitation
        # returns. On restart, no button is invoked. A second dialog blocks here.
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if app.poll() not in (None, 0):
                raise RuntimeError(f'Portable client exited early ({app.returncode})')
            for log in set(runtime.glob('wpf-collector-*.log')) - previous:
                if b'event=started pid=' in log.read_bytes():
                    return
            time.sleep(0.1)
        raise TimeoutError('Startup did not get past the experience invitation')
    finally:
        subprocess.run([*shell, CLEANUP], env=env, check=True, timeout=20)
        app.wait(timeout=10)


def declined_profile(folder):
    profile, = folder.glob('v*/*/plan.json')
    state = json.loads(profile.read_text('utf-8'))
    if (profile.parent.name == 'preview' or not state['revision'] or
            any(state[field] is not None for field in ('secret', 'joined', 'latest', 'sent')) or
            any(state[field] != [] for field in ('groups', 'pending', 'running', 'feedback', 'erasures'))):
        raise RuntimeError('Expected a declined official profile without any identifier or reports')
    return state


def main(archive):
    if (sys.platform != 'win32' or os.getenv('GITHUB_ACTIONS') != 'true' or
            os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted' or
            os.getenv('GITHUB_REPOSITORY') != 'ChildeRolando/ArkDPS' or
            os.getenv('GITHUB_REF') != 'refs/heads/main'):
        raise RuntimeError('Requires the isolated GitHub-hosted Windows main branch runner')
    require_admin_test_host()
    folder = Path(os.environ['LOCALAPPDATA']) / 'ArkDPS/Experience'
    if any(folder.rglob('plan.json')):
        raise RuntimeError('Requires a clean experience profile')
    with tempfile.TemporaryDirectory(dir=ROOT / 'runtime') as temp:
        with zipfile.ZipFile(archive) as package:
            package.extractall(temp)
        bundle = Path(temp) / 'ArkDPS'
        manifest = json.loads((bundle / 'metadata/release.json').read_text('utf-8'))
        launch(bundle, first=True)
        before = declined_profile(folder)
        launch(bundle, first=False)
        if declined_profile(folder) != before:
            raise RuntimeError('Declined profile changed on restart')
    result = dict(status='PASS_DECLINE_AND_RESTART', head=manifest['head'], version=manifest['version'],
                  archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    receipt = ROOT / 'runtime/package-validation/experience-invitation.json'
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(result, indent=2), 'utf-8')
    print(result['status'])


if __name__ == '__main__':
    main(Path(sys.argv[1]))
