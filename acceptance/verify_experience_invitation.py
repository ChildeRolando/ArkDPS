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


# Windows PowerShell includes UI Automation. Scope all searches to the new
# process. Invoke only the explicit decline button, without desktop input.
DECLINE = r'''
using namespace System.Windows.Automation
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$owner = [PropertyCondition]::new([AutomationElement]::ProcessIdProperty, [int]$env:ARKDPS_WINDOW_PID)
$back = [PropertyCondition]::new([AutomationElement]::AutomationIdProperty, 'Back')
$save = [PropertyCondition]::new([AutomationElement]::AutomationIdProperty, 'SavePlan')
$watch = [Diagnostics.Stopwatch]::StartNew()
while ($watch.Elapsed.TotalSeconds -lt 35) {
    foreach ($window in [AutomationElement]::RootElement.FindAll([TreeScope]::Children, $owner)) {
        try {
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
    Start-Sleep -Milliseconds 150
}
throw 'First-launch invitation with both consent options was not found'
'''


def launch(bundle, first):
    # The automatic GitHub update check uses the system HTTP proxy. Keep it
    # local. Never grant consent or run exit-time delivery during this test.
    env = dict(os.environ, HTTPS_PROXY='http://127.0.0.1:1', NO_PROXY='')
    runtime = bundle / 'collector/runtime'
    previous = set(runtime.glob('wpf-collector-*.log'))
    app = subprocess.Popen([bundle / 'ArkDPS.Desktop.exe'], cwd=bundle, env=env)
    try:
        if first:
            subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', DECLINE],
                           env=dict(env, ARKDPS_WINDOW_PID=str(app.pid)), check=True, timeout=50)
        # MainWindow.Start creates a bridge only after the modal invitation
        # returns. On restart, no button is invoked. A second dialog blocks here.
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if app.poll() is not None:
                raise RuntimeError(f'Portable client exited early ({app.returncode})')
            for log in set(runtime.glob('wpf-collector-*.log')) - previous:
                if b'event=started pid=' in log.read_bytes():
                    return
            time.sleep(0.1)
        raise TimeoutError('Startup did not get past the experience invitation')
    finally:
        if app.poll() is None:
            subprocess.run(['taskkill.exe', '/PID', str(app.pid), '/T', '/F'], check=True, timeout=15)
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
    with tempfile.TemporaryDirectory() as temp:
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
