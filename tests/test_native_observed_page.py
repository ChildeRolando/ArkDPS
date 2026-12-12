"""Test production Windows read boundaries in an isolated child process."""
from pathlib import Path
import os
import shutil
import subprocess

import pytest

from native_pc.native_event_runtime.build import compile_observed_page

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.name != 'nt', reason='Windows page protection')
def test_live_bytes_and_mapping_changes(tmp_path):
    cpp = shutil.which('g++')
    if not cpp or not shutil.which('clang'):
        pytest.skip('requires native Windows toolchain')
    native = ROOT / 'native_pc/native_event_runtime'
    obj = tmp_path / 'read.o'
    binary = tmp_path / 'read.exe'
    compile_observed_page(native / 'observed_page.c', obj, cpp)
    subprocess.run([cpp, '-std=c++17', '-static', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-DARKDPS_OBSERVED_PAGE_READ=1', '-I', str(native),
                    str(ROOT / 'tests/native_observed_page_owned.cpp'), str(obj),
                    '-o', str(binary)], check=True, timeout=60)
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
    assert 'guarded reads preserve live values and fail closed' in result.stdout
