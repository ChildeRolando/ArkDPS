"""Allocation rollback in self-owned native configuration state."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_native_configuration_allocations_preserve_retryable_state(tmp_path):
    compiler = shutil.which('g++')
    header = Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER', str(ROOT / 'runtime/async-build/stage/json.hpp')))
    if compiler is None or not header.is_file():
        pytest.skip('requires compiler and verified cached JSON header; no download')
    assert sha256(header.read_bytes()).hexdigest() == '9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    native = ROOT / 'native_pc/native_event_runtime'
    binary = tmp_path / 'configuration-allocation.exe'
    command = [compiler, '-std=c++17', '-static', '-pthread', '-O2', '-Wall', '-Wextra', '-Werror',
               '-I', str(native), '-I', str(header.parent),
               str(ROOT / 'tests/native_capture_config_allocation_test.cpp'),
               str(native / 'native_capture.cpp'), '-o', str(binary)]
    built = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert built.returncode == 0, built.stdout + built.stderr
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'PASS native configuration allocation rollback' in result.stdout
