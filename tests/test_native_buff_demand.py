"""PC Buff copy uses both clocks, but consumes writeback only with Execute."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native_pc/native_event_runtime'


def test_owned_buff_demand(tmp_path):
    headers = [Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER', str(ROOT / 'runtime/async-build/stage/json.hpp'))),
               ROOT / 'runtime/atomic-ledger-formula-nominal/native/dependencies/json.hpp']
    header = next((p for p in headers if p.is_file()), None)
    compiler = shutil.which('g++')
    node = shutil.which('node')
    if os.name != 'nt' or not (compiler and node and header):
        pytest.skip('requires Windows, g++, cached JSON header and Node')
    assert sha256(header.read_bytes()).hexdigest() == '9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    subprocess.run([node, 'tests/capture_demand_world.js', ROOT, tmp_path, '--buff-copy'],
                   check=True, timeout=60, cwd=ROOT)
    binary = tmp_path / 'buff-demand.exe'
    subprocess.run([compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
                    '-Wl,--stack,16777216', '-static', '-I', NATIVE, '-I', header.parent,
                    'tests/native_buff_demand.cpp', NATIVE / 'native_capture.cpp', '-o', binary],
                   check=True, timeout=120, cwd=ROOT)
    def exercise():
        return json.loads(subprocess.check_output(
            [binary, tmp_path / 'world.json', tmp_path / 'heap.bin', '256'], cwd=ROOT, timeout=20))
    data = exercise()
    assert data['conditional'] is True
    assert data['compact_descriptors'] is True
    # No stack-ABI reads here. Keep the two independent clock observations.
    assert data['ordinary']['leave_reads'] == 2
    assert data['ordinary']['entry_reads'] == 14
    # Both phases, full and clock-only, once clean and once per failing read.
    assert data['read_equivalence_cases'] == (14 + 1) + (32 + 1) + 2 * (2 + 1)
    assert data['modifier_equivalence_cases'] > 1000
    # Apply and Unit, entry and leave, changed length and changed text.
    # Unit entry has only optional string evidence, the other three require scope.
    assert data['utf16_guard_cases'] == 2 * 2 * 2
    assert data['ordered_cases'] > 600
    assert data['ordinary_equivalence_cases'] > 200
    assert data['foreign_nested_reads'] == 2
    assert data['total_bytes'] <= 1800 * data['pairs']
    subprocess.run([node, 'tests/capture_demand_world.js', ROOT, tmp_path, '--buff-copy', '--source-reference'],
                   check=True, timeout=60, cwd=ROOT)
    source = exercise()
    assert data['source_guard_cases'] == 0
    assert source['source_guard_cases'] == 2 * 2 * 3
    # This fixture has one parent with complete nonempty identity strings.
    assert source['entry_saved_reads'] == 37
    assert 'entry_saved_reads' not in data
    assert source['modifier_equivalence_cases'] > data['modifier_equivalence_cases']
    assert source['ordered_cases'] > data['ordered_cases']
    # Two clock witnesses per edge, one additional type read at entry.
    assert data['attack_equivalence_cases'] == source['attack_equivalence_cases'] == 7
    assert source['skill_equivalence_cases'] == 0
    subprocess.run([node, 'tests/capture_demand_world.js', ROOT, tmp_path, '--buff-copy',
                    '--source-reference', '--skill-edges'], check=True, timeout=60, cwd=ROOT)
    skills = exercise()
    assert skills['skill_equivalence_cases'] > 500
    assert skills['ordered_cases'] > source['ordered_cases']
    assert skills['ordinary_equivalence_cases'] == source['ordinary_equivalence_cases']
