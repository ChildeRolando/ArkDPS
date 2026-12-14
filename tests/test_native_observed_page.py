"""Test production Windows read boundaries in an isolated child process."""
from pathlib import Path
import os
import shutil
import subprocess

import pytest

from native_pc.native_event_runtime.build import JSON_FILES, compile_observed_page, dependency

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native_pc/native_event_runtime'
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows page protection')


def run_owned(tmp_path, fixture, *extra):
    cpp = shutil.which('g++')
    if not cpp or not shutil.which('clang'):
        pytest.skip('requires native Windows toolchain')
    obj = tmp_path / 'read.o'
    binary = tmp_path / 'read.exe'
    compile_observed_page(NATIVE / 'observed_page.c', obj, cpp)
    subprocess.run([cpp, '-std=c++17', '-static', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-DARKDPS_OBSERVED_PAGE_READ=1', '-I', NATIVE,
                    ROOT / 'tests' / fixture, *extra, obj,
                    '-o', str(binary)], check=True, timeout=60)
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
    return result.stdout


def test_block_sampling_is_disjoint_and_visits_every_position(tmp_path):
    output = run_owned(tmp_path, 'native_async_callback_timing_owned.cpp', '-pthread')
    assert 'nonblocking consistent snapshots passed' in output


def test_live_bytes_and_mapping_changes(tmp_path):
    output = run_owned(tmp_path, 'native_observed_page_owned.cpp')
    assert 'guarded reads preserve live values and fail closed' in output


def test_nested_capture_preserves_guard_page(tmp_path):
    headers = [Path(os.environ['ARKDPS_NATIVE_JSON_HEADER'])] if 'ARKDPS_NATIVE_JSON_HEADER' in os.environ else [
        ROOT / 'runtime/native-pc/native-event-runtime/dependencies/json.hpp',
        ROOT / 'runtime/native-hook-cache/json.hpp',
        ROOT / 'runtime/async-build/stage/json.hpp',
        ROOT / 'runtime/atomic-ledger-formula-nominal/native/dependencies/json.hpp']
    header = next((p for p in headers if p.is_file()), None)
    if header is None:
        pytest.skip('requires cached json.hpp, set ARKDPS_NATIVE_JSON_HEADER')
    assert header.name == 'json.hpp'
    dependency(header.parent, next(item for item in JSON_FILES if item[0] == header.name), offline=True)
    output = run_owned(tmp_path, 'native_observed_page_nested_owned.cpp',
                       '-isystem', header.parent, NATIVE / 'native_capture.cpp')
    assert output.splitlines() == [
        'same-mode unreadable=4 segments=0 guard=1',
        'changed-mode unreadable=4 segments=0 guard=1',
        'hp-mode unreadable=4 segments=0 guard=1',
        'checkpoint-mode unreadable=4 segments=0 guard=1',
    ]
