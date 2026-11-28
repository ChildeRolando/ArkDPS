"""Actual JS scope/binding reducers over held bytes; no live process or GUI."""
from pathlib import Path
import os
import subprocess
import pytest


@pytest.mark.parametrize('mode', ['raw', 'batch', 'check', 'primitives'])
def test_native_inactive_permission_needs_closed_owned_record_and_exact_lease_clock(mode):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    flags = ('ARKDPS_SOURCE_GRAPH_BATCH', 'ARKDPS_SOURCE_GRAPH_CHECK', 'ARKDPS_SOURCE_GRAPH_PRIMITIVES')
    for flag in flags:
        env.pop(flag, None)
    if mode != 'raw':
        env[flags[('batch', 'check', 'primitives').index(mode)]] = '1'
    result = subprocess.run(['node', 'tests/native_pc_inactive_event_permission_fixture.js'],
                            cwd=root, env=env, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'PASS_WARM_INACTIVE_PERMISSION' in result.stdout
    assert 'PASS_COLD_INACTIVE_PERMISSION' in result.stdout
