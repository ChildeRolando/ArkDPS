import os
from pathlib import Path
import subprocess
import pytest


@pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell 5.1 host')
def test_owner_stop_reason(tmp_path):
    src = Path(__file__).resolve().parents[1] / 'acceptance/local_runtime/host_direct_observation.ps1'
    ps = tmp_path / 'check-reason.ps1'
    ps.write_text(
        """param([string]$src)
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$tree=[Management.Automation.Language.Parser]::ParseFile($src,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'parse'}
$fn=$tree.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-ObservationOutcome'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
foreach($stop in 'sdk_measurement_complete_or_refused','sdk_controller_exited'){
    foreach($ended in $true,$false){
        if((Get-ObservationOutcome $stop $ended) -ne $stop){throw 'lost stop reason'}
    }
}
if((Get-ObservationOutcome 'process_created' $true) -ne 'root_exited'){throw 'exit'}
if((Get-ObservationOutcome 'process_created' $false) -ne 'observation_deadline'){throw 'deadline'}
""",
        encoding='utf-8-sig',
    )
    subprocess.run(['powershell.exe', '-NoProfile', '-File', str(ps), str(src)], check=True, timeout=12)
