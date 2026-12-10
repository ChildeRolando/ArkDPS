"""Test Windows thread identity caching on the production capture lane manager."""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != 'win32', reason='requires Windows thread handles')
def test_native_lane_thread_identity(tmp_path):
    compiler = shutil.which('g++')
    if not compiler:
        pytest.skip('native thread fixture requires g++')
    source = Path(__file__).with_name('native_lane_thread_identity.cpp')
    headers = source.parents[1] / 'native_pc' / 'native_event_runtime'
    binary = tmp_path / 'lane-thread-identity.exe'
    subprocess.run(
        [compiler, '-std=c++17', '-O2', '-static', '-pthread', '-Wall', '-Wextra',
         '-Werror', '-I', str(headers), str(source), '-o', str(binary)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=30)
