"""Exercise the guarded PC token exclusion and its legacy and hostile controls."""
from pathlib import Path
import subprocess


def test_friendly_token_retirement_requires_the_guarded_same_hit():
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        ["node", str(root / "tests" / "event_probe_retired_token_fixture.js")],
        cwd=root, check=True, timeout=30,
    )
