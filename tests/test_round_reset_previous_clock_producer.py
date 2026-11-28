from pathlib import Path
import subprocess


def test_reset_retains_exact_entry_clock_across_only_guarded_zero_reentry():
    root=Path(__file__).resolve().parents[1]
    run=subprocess.run(['node','tests/event_probe_round_reset_previous_clock_fixture.js'],cwd=root,capture_output=True,text=True,timeout=45)
    assert run.returncode==0,run.stdout+run.stderr
    assert 'PASS_ROUND_RESET_PREVIOUS_CLOCK' in run.stdout
