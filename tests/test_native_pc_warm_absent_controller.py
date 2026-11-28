from pathlib import Path
import os
import subprocess
import pytest


@pytest.mark.parametrize('mode', ['raw', 'batch', 'check', 'primitives'])
def test_warm_absence_uses_only_declared_closed_owned_nulls(mode):
    root = Path(__file__).resolve().parents[1]
    env=os.environ.copy()
    for key in ('ARKDPS_SOURCE_GRAPH_BATCH','ARKDPS_SOURCE_GRAPH_CHECK','ARKDPS_SOURCE_GRAPH_PRIMITIVES'):
        env.pop(key,None)
    if mode!='raw':
        env[{'batch':'ARKDPS_SOURCE_GRAPH_BATCH','check':'ARKDPS_SOURCE_GRAPH_CHECK','primitives':'ARKDPS_SOURCE_GRAPH_PRIMITIVES'}[mode]]='1'
    run=subprocess.run(['node','tests/native_pc_warm_absent_controller_fixture.js'],cwd=root,env=env,capture_output=True,text=True,timeout=45)
    assert run.returncode==0,run.stdout+run.stderr
    assert 'PASS_WARM_ABSENT_CONTROLLER' in run.stdout
