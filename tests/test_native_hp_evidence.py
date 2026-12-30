"""Independent, signed execution proofs. No game, deployment or role tables."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import sys

import pytest

TOOLS = Path(__file__).resolve().parents[1]/'tools'
spec = importlib.util.spec_from_file_location('compare_native_hp', TOOLS/'compare_native_hp.py')
audit = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(TOOLS))
try:
    spec.loader.exec_module(audit)
finally:
    sys.path.pop(0)

Q = audit.native.Q


@pytest.fixture(scope='module')
def unbound():
    from test_atomic_accumulator import node
    return node("""
const {run}=require('./tests/ledger_resource_identity_fixture');
console.log(JSON.stringify(run('trap_arbitrary',{move:27}).events));
""")


@pytest.mark.parametrize('change, amount, owner', [
    ({}, 'observed', 'instance'),
    ({'actor': 12}, 'observed', 'conflict'),
    ({'hp': 74}, 'different', 'instance'),
    ({'frame_id': 2}, 'missing', 'unknown'),
    ({'frame_id': None}, 'missing', 'unknown'),
    ({'frame': 31}, 'unlinked', 'unknown'),
    ({'uid': 802}, 'unlinked', 'unknown'),
])
def test_unregistered_execution_compares_writes_without_creating_an_original(unbound, change, amount, owner):
    events = deepcopy(unbound)
    rows = call(uid=change.get('uid', 801), hp=change.get('hp', 73))
    rows[0].update(frame=change.get('frame', 30), frame_id=change.get('frame_id', 1))
    actor = change.get('actor', 11)
    for row in rows:
        for side in (row['enter'], row['exit']):
            if row['role'] == 'apply':
                side[8] = actor
            else:
                side['values'][8] = actor
                side['source'] = ['ok', actor, 2, 0]
    result = audit.compare(events, rows)
    assert result['hits'] == 0 and result['counts'] == {} and result['exceptions'] == []
    assert result['unregistered_positive'] == 1
    entry, = result['unregistered']
    assert entry['hp_status'] == amount and entry['source_status'] == owner
    assert entry.get('source_key') == ('trap_arbitrary' if owner == 'instance' else None)
    assert events == unbound


@pytest.mark.parametrize('opening, expected', [('empty', 'explicit_null'), ('stale', 'conflict')])
def test_unregistered_empty_is_different_from_a_broken_reference(opening, expected):
    from test_atomic_accumulator import node
    events = node("""
const {run}=require('./tests/ledger_resource_identity_fixture');
console.log(JSON.stringify(run('other_fixture',{actor:'ACTOR',move:27,type:71}).events));
""".replace('ACTOR', opening))
    notes = call(uid=801)
    notes[0]['frame'] = 30
    entry, = audit.compare(events, notes)['unregistered']
    assert entry['hp_status'] == 'observed' and entry['observed_hp'] == 27
    assert entry['source_status'] == expected and 'source_key' not in entry


def call(uid=9, hp=73, es=0, *, thread=1, start=1):
    raw = [str(120 * Q), '0', 0, 2, 999, 0, 0, 0, 0, uid, 0]
    result = raw[:]
    result[1] = str((hp - 100) * Q)
    common = dict(kind='native_settlement_study', thread=thread, version=1, same_refs=[True]*3)
    parent = dict(common, role='apply', receiver=True, frame=31, frame_id=start, id=start, parent=None,
                  enter=raw, exit=result, end=start+5, completed=1)
    child = dict(common, apply=start, parent=start, same_request=True, same_apply_refs=[True]*3)
    actor = dict(target=['ok', uid, 2, 0], source=['empty'], original=['empty'])
    execute = dict(child, role='execute', id=start+1, end=start+2, completed=1,
                   enter=dict(actor, receiver=True, values=raw, balances=[str(100*Q), str(es*Q)]),
                   exit=dict(actor, receiver=True, values=result, balances=[str(hp*Q), str(es*Q)]))
    log = dict(child, role='log', id=start+3, end=start+4, enter=dict(actor, values=result),
               exit=dict(actor, values=result))
    return [deepcopy(x) for x in (parent, execute, log)]


def test_amount_and_attribution_are_independent_and_never_duplicated():
    receipt = audit.execution_proofs(call()[::-1])[1]
    assert receipt['signed_bits'] == -27 * Q
    assert receipt['source_state'] == 'empty'
    assert audit.resolve(27, receipt) == ('agree', 27)
    assert audit.resolve(None, receipt) == ('native', 27)
    assert audit.resolve(28, receipt) == ('conflict', None)
    assert audit.resolve(27, None) == ('ledger', 27)
    assert audit.resolve(None, None) == ('unknown', None)
    assert audit.resolve(0, None) == ('ledger', 0)
    assert audit.resolve(None, audit.execution_proofs(call(hp=100))[1]) == ('unknown', None)
    assert not audit.execution_proofs(call(hp=120))
    assert not audit.execution_proofs(call(es=1))


@pytest.mark.parametrize('fault', ['foreign_request', 'shifted_target', 'changed_target', 'incomplete', 'false_success',
                                  'missing_log', 'log_changed', 'es', 'other_resource', 'missing_es', 'nonzero_input',
                                  'foreign_interval', 'no_execute', 'changed_receiver', 'wrong_sign', 'double_execute'])
def test_evidence_cannot_use_outer_delta_or_a_similar_log(fault):
    rows = call()
    parent, execute, log = rows
    if fault == 'foreign_request':
        execute['same_request'] = False
    elif fault == 'shifted_target':
        execute['same_apply_refs'][1] = False
    elif fault == 'changed_target':
        log['same_refs'][1] = False
    elif fault == 'incomplete':
        execute['completed'] = 0
    elif fault == 'false_success':
        parent['completed'] = True
    elif fault == 'missing_log':
        rows.remove(log)
    elif fault == 'log_changed':
        log['enter']['values'][1] = '-1'
    elif fault == 'es':
        execute['exit']['balances'] = [str(74*Q), str(-Q)]
    elif fault == 'other_resource':
        for v in (parent['enter'], parent['exit'], execute['enter']['values'], execute['exit']['values'],
                  log['enter']['values'], log['exit']['values']):
            v[2] = 3
    elif fault == 'missing_es':
        execute['enter']['balances'] = None
    elif fault == 'nonzero_input':
        execute['enter']['values'][1] = str(-27 * Q)
    elif fault == 'foreign_interval':
        execute['exit']['balances'][0] = str(74 * Q)
    elif fault == 'no_execute':
        rows.remove(execute)
    elif fault == 'changed_receiver':
        execute['exit']['receiver'] = False
    elif fault == 'wrong_sign':
        parent['exit'][1] = str(27 * Q)
    elif fault == 'double_execute':
        rows.append(dict(execute, id=6, end=7))
        parent['end'] = 8
    assert not audit.execution_proofs(rows)


@pytest.mark.parametrize('cross_thread', [False, True])
@pytest.mark.parametrize('uid', [9, 42])
def test_nested_overlap_is_about_resources_not_invocation_order(uid, cross_thread):
    a = call()
    a[1]['end'], a[2]['id'], a[2]['end'], a[0]['end'] = 9, 10, 11, 12
    b = call(uid, start=3, thread=2 if cross_thread else 1)
    if not cross_thread:
        b[0]['parent'] = 2
    assert set(audit.execution_proofs(a + b)) == ({1, 3} if uid != 9 else set())


@pytest.mark.parametrize('fault', ['uid', 'cached_uid', 'object', 'missing'])
def test_unstable_nested_target_cannot_exclude_interference(fault):
    a = call()
    a[1]['end'], a[2]['id'], a[2]['end'], a[0]['end'] = 9, 10, 11, 12
    b = call(uid=42, start=3)
    b[0]['parent'] = 2
    if fault == 'uid':
        b[1]['exit']['target'] = ['ok', 9, 2, 0]
    elif fault == 'cached_uid':
        b[0]['exit'][9] = 9
    elif fault == 'object':
        b[0]['same_refs'][1] = False
    else:
        b[1]['exit'] = None
    assert not audit.execution_proofs(a + b)


def test_an_outer_apply_is_not_an_overlapping_execution():
    a = call()
    a[1]['id'], a[1]['end'], a[2]['id'], a[2]['end'], a[0]['end'] = 8, 9, 10, 11, 12
    b = call(start=2)
    b[0]['parent'] = 1
    assert set(audit.execution_proofs(a + b)) == {1, 2}
