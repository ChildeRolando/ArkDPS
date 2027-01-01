"""Measure production-generated HP plans using the actual native scope pipeline."""
from pathlib import Path
from hashlib import sha256
import json
import os
import shutil
import subprocess
import pytest
ROOT=Path(__file__).resolve().parents[1]
JSON_SHA='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'

def test_actual_hp_warm_plan_wire_budget(tmp_path):
    compiler,node=shutil.which('g++'),shutil.which('node')
    if compiler is None or node is None:
        pytest.skip('owned HP plan measurement requires g++ and Node')
    candidates=[Path(os.environ['ARKDPS_NATIVE_JSON_HEADER'])] if 'ARKDPS_NATIVE_JSON_HEADER' in os.environ else [
        ROOT/'runtime/native-pc/native-event-runtime/dependencies/json.hpp',
        ROOT/'runtime/async-build/dependencies/json.hpp',ROOT/'runtime/async-build/stage/json.hpp']
    header=next((p for p in candidates if p.is_file()),None)
    if header is None:
        pytest.skip('requires verified cached json.hpp; set ARKDPS_NATIVE_JSON_HEADER (no download)')
    assert header.name=='json.hpp' and sha256(header.read_bytes()).hexdigest()==JSON_SHA
    cold,plan=tmp_path/'cold.json',tmp_path/'actual-hp.json'
    for command in ([node,'tests/native_pc_cold_plan_fixture.js',str(cold)],
                    [node,'tests/native_hp_wire_budget_export.js',str(plan),str(cold)]):
        result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=30)
        assert result.returncode==0,result.stdout+result.stderr
    source=ROOT/'native_pc/native_event_runtime'
    binary=tmp_path/'hp-wire-budget.exe'
    build=subprocess.run([compiler,'-std=c++17','-static','-O2','-pthread','-Wall','-Wextra','-Werror',
        '-I',str(source),'-I',str(header.parent),str(ROOT/'tests/native_hp_wire_budget_owned.cpp'),
        str(source/'native_capture.cpp'),'-o',str(binary)],capture_output=True,text=True,timeout=60)
    assert build.returncode==0,build.stdout+build.stderr
    verify_retirement_scope(binary,plan,node)
    view_result=subprocess.run([str(binary),str(plan),'--view-initialize'],capture_output=True,text=True,timeout=15)
    assert view_result.returncode==0,(view_result.stdout,view_result.stderr)
    view_receipt=json.loads(view_result.stdout)['view_initialize']
    assert sum(row['repeats'] for row in view_receipt.values()) <= 2000
    assert all(row['allocations']==0 for row in view_receipt.values())
    result=subprocess.run([str(binary),str(plan),'--spill-pressure'],capture_output=True,text=True,timeout=15)
    assert result.returncode==0,(result.returncode,result.stdout,result.stderr)
    receipt=json.loads(result.stdout)
    # Three immutable Character/Unit/Entity parent links now belong to the
    # verified metadata closure; dynamic identity/scope guards stay captured.
    assert receipt['fixture_only'] is True and receipt['publication_guards']==785
    plain,heal,nested=(receipt['branches'][key] for key in ('unchanged','heal','nested_maxhp_dirty_hostclaim'))
    # rc.60 rechecks the ID length and adjacent UTF-16 text together. The
    # former two-read close took 12 reads per entry with the same 161 bytes.
    for branch in (plain, heal, nested):
        entry = branch['entry']
        assert (entry['read_count'], entry['read_bytes'], entry['owned_bytes']) == (11, 161, 115)
        assert (entry['fields'], entry['segments']) == (6, 9)
    assert plain['leave']['read_count']==3 and plain['leave']['read_bytes']==72
    assert receipt['negative_checks'] == ['uid_change_disables_nochange', 'clock_changed_guard', 'scope_changed_guard']
    assert plain['leave']['fields']==3
    assert plain['leave']['scope_revision']==0
    assert heal['first_max_hp']==200 and heal['leave']['scope_revision']==1
    assert nested['fresh_max_hp']==240 and nested['leave']['publication_revision']==1
    assert nested['leave']['compact_bytes']>heal['leave']['compact_bytes']>plain['leave']['compact_bytes']
    small,large=receipt['spill_pressure']
    assert small['failure_code']==4 and small['accepted_edges']<30000
    assert large['failure_code']==0 and large['accepted_edges']==30000
    assert large['peak_serialized_bytes']==15000*(heal['entry']['compact_bytes']+heal['leave']['compact_bytes'])+2*(nested['leave']['compact_bytes']-heal['leave']['compact_bytes'])
    assert large['hot_cpp_allocations']==0
    print(json.dumps(receipt,sort_keys=True))


def verify_retirement_scope(binary, plan, node):
    from atomic_hp import atomic_settlement_resolutions

    native = subprocess.run([str(binary), str(plan), '--retirement-scope'],
                            capture_output=True, timeout=15)
    assert native.returncode == 0, native.stderr
    selections = json.loads(native.stdout)
    base, current = selections['baseline'], selections['tracking']
    for case in ('ordinary', 'only_finish', 'other_finish', 'other_writer', 'ignored', 'no_apply', 'returned',
                 'tree', 'rewrite', 'before_finish', 'wrapped_tree', 'retry_then_notify'):
        assert base[case] == current[case], case
    assert base['interleaved'][:-1] == current['interleaved'][:-1]
    assert base['interleaved'][-1]['scope_revision'] == 0
    assert current['interleaved'][-1]['scope_revision'] == 1
    for case in ('notify', 'wrapped', 'inside'):
        assert [edge['scope_revision'] for edge in base[case]] == [
            int(edge['name'] == 'Entity.OnAttributeDirty') for edge in base[case]]
        opening = 2 if case == 'wrapped' else 1
        assert base[case][:opening] == current[case][:opening]
        assert [edge['scope_revision'] for edge in current[case]] == (
            [0] * opening + [1] * (len(base[case]) - opening))
        for before, after in zip(base[case], current[case], strict=True):
            if before['scope_revision'] == after['scope_revision']:
                assert before == after
            else:
                assert after['read_count'] > before['read_count']
                assert after['fields'] - before['fields'] == 64
    replay = subprocess.run([node, 'tests/ledger_scope_selection_fixture.js'], cwd=ROOT,
                            input=native.stdout, capture_output=True, timeout=30)
    assert replay.returncode == 0, replay.stderr
    scenarios = json.loads(replay.stdout)

    def payments(row):
        hp, _ = atomic_settlement_resolutions(row['events'], 8, 8)
        return list(hp.values())

    for case in ('inside', 'notify', 'wrapped'):
        old = scenarios['baseline'][case]
        assert old['issue'] == {'reason': 'scope', 'hp': None, 'scope_state': 'no_revision'}
        assert old['gaps']['hp.retirement_return'] == 1 and payments(old) == [None]
        observed = scenarios['tracking'][case]
        assert observed['gaps'] == {} and payments(observed) == [25]
    enhanced = selections['execution']
    for case in ('ordinary', 'only_finish', 'other_finish', 'other_writer', 'ignored', 'no_apply',
                 'returned', 'notify', 'wrapped', 'inside', 'interleaved', 'before_finish'):
        assert enhanced[case] == current[case], case
    cost = {}
    for name, edges in enhanced.items():
        assert len(edges) == len(current[name])
        delta = {field:sum(new[field]-old[field] for new, old in zip(edges, current[name], strict=True))
                 for field in ('compact_bytes','read_count','fields')}
        extra = sum(x['scope_revision']-y['scope_revision'] for x,y in zip(edges,current[name],strict=True))
        assert delta['fields'] == 64*extra and extra >= 0
        assert all(v > 0 if extra else v == 0 for v in delta.values())
        cost[name] = dict(delta, extra_scope_edges=extra)
    print(json.dumps(dict(retirement_scope_delta=cost),sort_keys=True))
    for case, count in [('tree', 7), ('rewrite', 3), ('multi_notification', 17)]:
        edges = enhanced[case]
        assert [e['scope_revision'] for e in edges] == [0] + [1] * count
        row = scenarios['paid'][case]
        assert payments(row['prior']) == [None]
        assert len(row['missing']) == count and all(payments(q) == [None] for q in row['missing'])
        assert payments(row['full']) == [164.49947527609766]
        claim = row['full']['events'][-1]['proof']['atomic_hp_commit']
        assert claim['targets'][0]['verified'] is False
        component, = claim['components']
        assert component['execution'] and component['nominal']['amount'] == 268
    for row in scenarios['refused']:
        assert payments(row) == [None]
    for group in ('baseline', 'tracking'):
        for case in ('tree', 'returned'):
            row = scenarios[group][case]
            assert row['gaps']['hp.post_finish_hp_setter'] == 1 and payments(row) == [None]
        tree = scenarios[group]['tree']
        body = tree['events'][-1]['proof']['atomic_hp_commit']
        window, = body['write_windows']
        assert [edge[-1] for edge in window['edges']] == [0, None, None, None, None, 0, None]
        assert tree['issue']['scope_state'] == 'no_revision'
    assert len(scenarios['removed']) == 4
    for row in scenarios['removed']:
        assert row['issue']['scope_state'] == 'no_revision' and payments(row) == [None]
    unknown, changed = scenarios['mutated']
    assert unknown['issue'] == {'reason': 'scope', 'hp': None, 'scope_state': 'unverified'}
    assert unknown['gaps']['hp.retirement_return'] == 1 and payments(unknown) == [None]
    assert not changed['events'] and changed['ack']['acknowledged'] == 0
    assert changed['ack']['error'] == 'atomic HP root crossed its clock or scope'
