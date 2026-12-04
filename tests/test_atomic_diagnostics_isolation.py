"""Exercise independent diagnosis gates through actual plans and business callbacks."""
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def test_diagnostics_off_skips_capture_and_trace_but_keeps_verified_business():
    result = subprocess.run(['node', 'tests/atomic_diagnostics_fixture.js'], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stderr
    reports = json.loads(result.stdout)
    assert reports['enabled']['events'] == reports['disabled']['events']
    assert len(reports['disabled']['fields']) < len(reports['enabled']['fields'])
