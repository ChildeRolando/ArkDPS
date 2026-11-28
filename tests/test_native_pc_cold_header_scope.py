"""Minimal header evidence survives missing players without trusting combat."""
from pathlib import Path
import subprocess


def test_cold_scope_header_is_independent_of_optional_memberships():
    root = Path(__file__).resolve().parents[1]
    run = subprocess.run(['node', 'tests/native_pc_cold_header_scope_fixture.js'], cwd=root,
                         capture_output=True, text=True, timeout=45)
    assert run.returncode == 0, run.stdout + run.stderr
    assert 'PASS_COLD_HEADER_INDEPENDENT_SCOPE' in run.stdout
