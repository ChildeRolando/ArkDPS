"""Demand contracts exercise actual producer/reducer source on synthetic owned memory."""
import json
from pathlib import Path
import shutil
import subprocess
import pytest
ROOT = Path(__file__).resolve().parents[1]
@pytest.mark.parametrize('fixture,marker', [
    ('formula_demand_semantics_fixture.js', 'formula_demand'),
    ('formula_demand_consumer_contract_fixture.js', 'PASS_FORMULA_CONSUMER_CONTRACT'),
    ('damage_demand_semantics.js', 'damage_demand_owned_semantics'),
    ('damage_demand_owned_trace.js', 'missingParentRejected'),
    ('damage_demand_branches.js', 'strict_damage_demand_branches'),
    ('damage_demand_unit_parent.js', 'unit_entry_parent_replay'),
    ('native_pc_source_reference_packet_fixture.js', 'PASS_SOURCE_REFERENCE_PACKET'),
])
def test_capture_demand_source_contracts(fixture, marker):
    if not shutil.which('node'):
        pytest.skip('Node.js is required for owned source fixtures')
    result = subprocess.run(['node', str(ROOT / 'tests' / fixture)], cwd=ROOT,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert marker in result.stdout


@pytest.mark.parametrize('source_reference', [False, True])
def test_owned_modifier_source_contract(tmp_path, source_reference):
    if not shutil.which('node'):
        pytest.skip('Node.js is required for owned source fixtures')
    args = ['node', 'tests/capture_demand_world.js', ROOT, tmp_path, '--buff-copy']
    if source_reference:
        args.append('--source-reference')
    subprocess.run(args, cwd=ROOT, check=True, timeout=60)
    world = json.loads((tmp_path / 'world.json').read_bytes())
    heap = (tmp_path / 'heap.bin').read_bytes()

    def read(at, size=8):
        offset = at - world['heap']['base']
        assert 0 <= offset <= len(heap) - size
        return int.from_bytes(heap[offset:offset + size], 'little')

    mod = int(world['labels']['modifier'], 0)
    source = int(world['labels']['source'], 0)
    assert read(mod) == source
    if source_reference:
        assert read(mod + 8, 4) == read(source + 0x18, 4) == 301
        assert read(source + 0x10) != 0
    plans = {h['name']: h['plan'] for h in world['hooks']}
    assert {name: plan['parent_checkpoint_edges'] for name, plan in plans.items()
            if 'parent_checkpoint_edges' in plan} == ({'Unit.OnTakeDamage': 'leave'} if source_reference else {})
    for hook in ('Entity.ApplyModifier', 'Entity.OnAfterOutputDamage', 'Unit.OnTakeDamage'):
        plan = plans[hook]
        for phase in ('entry', 'leave'):
            rows = [f for f in plan['fields'] if f['phase'] == phase and
                    f['role'] in ('total.source_reference', 'total.source_getter')]
            if not source_reference:
                assert not rows
                continue
            reference, getter = rows
            assert reference['kind'] == 'projection_tree' and reference['root_index'] == 1
            assert reference['root'] == ('arg' if phase == 'entry' else 'entry_ref')
            root = plan['projections'][reference['projection_root']]
            child = plan['projections'][root['child_begin']]
            assert root['child_count'] == 1 and root['bytes'] == 16
            assert child['pointer_offsets'] == [0] and child['bytes'] == 32 and child['allow_null']
            assert getter['root'] == 'global_slot' and getter['pointer_offsets'] == [0xb8]
            statics = read(int(plan['globals'][getter['root_index']], 0) + 0xb8)
            assert read(statics + getter['offset']) == 0
