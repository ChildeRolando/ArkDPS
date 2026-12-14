"""Exercise the worker allocator with deterministic faults and the pinned QuickJS."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from native_ledger_quickjs import native_ledger_stage

ROOT = Path(__file__).resolve().parents[1]


def test_native_vm_allocator(tmp_path, tmp_path_factory):
    compiler = shutil.which('g++')
    if os.name != 'nt' or not compiler:
        pytest.skip('requires Windows and g++')
    stage = native_ledger_stage(tmp_path_factory.getbasetemp())
    binary = tmp_path / 'vm-allocator.exe'
    subprocess.run([compiler, '-std=c++17', '-O2', '-static', '-DNOMINMAX',
                    '-I', ROOT / 'native_pc/native_event_runtime',
                    '-isystem', stage / 'quickjs-headers', 'tests/native_vm_allocator.cpp',
                    *(stage / f'object-{i}.o' for i in range(5)), '-o', binary],
                   cwd=ROOT, check=True, timeout=90)
    subprocess.run([binary], cwd=ROOT, check=True, timeout=20)
