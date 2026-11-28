"""A positively read NULL singleton is distinct from missing root evidence."""
from pathlib import Path
import subprocess


def test_absent_controller_requires_closed_owned_null_witnesses():
    root = Path(__file__).resolve().parents[1]
    run = subprocess.run(['node', 'tests/native_pc_absent_controller_fixture.js'], cwd=root,
                         capture_output=True, text=True, timeout=45)
    assert run.returncode == 0, run.stdout + run.stderr
    assert 'PASS_ABSENT_CONTROLLER' in run.stdout
