"""A heap collection must never park QuickJS' next threshold above its limit."""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_gc_policy_keeps_the_collector_reachable():
    compiler = shutil.which('g++')
    if compiler is None:
        pytest.skip('owned GC policy test requires g++')
    binary = Path(__file__).parents[0] / '.native-gc-policy-test.exe'
    command = [compiler, '-std=c++17', '-O2', '-static', '-pthread', '-Wall', '-Wextra', '-Werror',
               '-I', str(ROOT / 'native_pc/native_event_runtime'),
               str(ROOT / 'tests/native_gc_policy_test.cpp'), '-o', str(binary)]
    try:
        build = subprocess.run(command, capture_output=True, text=True, timeout=120)
        assert build.returncode == 0, build.stdout + build.stderr
        run = subprocess.run([str(binary), str(ROOT / 'native_pc/native_event_runtime/engine.cpp')],
                             capture_output=True, text=True, timeout=40)
    finally:
        binary.unlink(missing_ok=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert 'PASS gc policy:' in run.stdout
