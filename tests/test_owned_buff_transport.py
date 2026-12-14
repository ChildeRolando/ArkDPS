"""PC Buff queue encoding must agree with production callback and replay policy."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from native_ledger_quickjs import native_ledger_stage

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native_pc/native_event_runtime'


def test_owned_buff_transport(tmp_path, tmp_path_factory):
    compiler = shutil.which('g++')
    node = shutil.which('node')
    if os.name != 'nt' or not (compiler and node):
        pytest.skip('requires Windows, g++ and Node')
    stage = native_ledger_stage(tmp_path_factory.getbasetemp())
    binary = tmp_path / 'buff-transport.exe'
    subprocess.run([compiler, '-std=c++17', '-O2', '-static', '-pthread', '-Wl,--stack,16777216',
                    '-DNOMINMAX', '-I', NATIVE, '-isystem', stage, '-isystem', stage / 'quickjs-headers',
                    'tests/owned_buff_transport.cpp', NATIVE / 'native_capture.cpp',
                    *(stage / f'object-{i}.o' for i in range(5)), '-lpsapi', '-o', binary],
                   check=True, timeout=120, cwd=ROOT)
    subprocess.run([node, 'tests/capture_demand_world.js', ROOT, tmp_path, '--buff-copy'],
                   check=True, timeout=60, cwd=ROOT)
    command = [binary, tmp_path / 'world.json', tmp_path / 'heap.bin']
    current = json.loads(subprocess.check_output(command, timeout=20, cwd=ROOT))
    compat = json.loads(subprocess.check_output([*command, 'compat'], timeout=20, cwd=ROOT))
    assert current['compact'] is True and compat['compact'] is False
    assert current['edges'] == compat['edges'] == 12
    assert current['ordered'] > compat['ordered'] >= 2
    assert current['full'] == compat['full'] == 21
    assert current['ordinary'] <= 1800 < compat['ordinary']
    assert current['publication_fields'] == compat['publication_fields']
    assert current['publication'] < compat['publication']
    subprocess.run([node, 'tests/capture_demand_world.js', ROOT, tmp_path, '--buff-copy', '--source-reference'],
                   check=True, timeout=60, cwd=ROOT)
    source = json.loads(subprocess.check_output(command, timeout=20, cwd=ROOT))
    assert source['ordered'] == current['ordered'] and source['edges'] == current['edges']
