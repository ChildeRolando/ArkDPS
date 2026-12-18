"""Strict v5 schema counterfactuals; actual producer behavior has separate tests."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions
from event_probe import atomic_hp_settlement_capability
from test_atomic_component_integration import reports, root_fact
from test_native_pc_repeated_battle_start import c4_producer as producer, envelope, Observer


def upgraded(report):
    events = deepcopy(report['events'])
    body = next(event['proof']['atomic_hp_commit'] for event in events if event['kind'] == 'atomic_hp_commit')
    body['version'] = 5
    root = next(frame for frame in body['frames'] if frame['parent_frame_id'] == 0)
    fact = next(fact for fact in body['components'] if fact['frame_id'] == root['frame_id'])
    raw = str(40 * 2**32)
    fact['version'] = 2
    fact['nominal'] = dict(method='formula_matched_result', amount=40, cancel_reason=0,
        match=dict(formula_bits=raw, entry_bits=raw, return_bits=raw,
                   source_instance_uid=fact['source_instance_uid'], target_uid=root['target_uid'],
                   damage_type=root['damage_type']))
    fact['mitigation'] = None
    return events, body, fact, root['event_sequence']


def test_v5_validates_independent_nominal_without_manufacturing_a_pair(reports):
    report = reports['native_pc']['formula_gap']
    original = deepcopy(report)
    events, _, _, sequence = upgraded(report)
    before = deepcopy(events)
    hp, decisions = atomic_settlement_resolutions(events, 8, 5)
    assert hp[sequence] == 30 and decisions[sequence].nominal == 40
    assert decisions[sequence].mitigation is None
    assert report == original and events == before
    assert atomic_hp_settlement_capability(dict(partial_damage_version=8, atomic_hp_settlement_version=5)) == 5


@pytest.mark.parametrize('key,value', [
    ('formula_bits', '171798691841'), ('entry_bits', '171798691839'),
    ('return_bits', '171798691839'), ('formula_bits', True),
    ('formula_bits', 171798691840), ('formula_bits', '0171798691840'),
    ('formula_bits', '-1'), ('formula_bits', '9223372036854775808'),
    ('formula_bits', 'NaN'), ('source_instance_uid', True),
    ('source_instance_uid', 999), ('target_uid', '999'),
    ('target_uid', 501), ('damage_type', True), ('damage_type', 2),
])
def test_v5_rejects_each_corrupt_exact_match_before_reduction(reports, key, value):
    events, _, fact, _ = upgraded(reports['native_pc']['formula_gap'])
    fact['nominal']['match'][key] = value
    with pytest.raises(ValueError, match='formula match'):
        atomic_settlement_resolutions(events, 8, 5)


@pytest.mark.parametrize('mode', ['missing_match', 'extra_match', 'extra_nominal', 'wrong_amount',
                                 'cancel', 'version1_method', 'v4_version2', 'v4_new_method',
                                 'pair_amplifying', 'pair_after_mismatch'])
def test_v5_cannot_relax_old_contract_or_accept_inconsistent_fields(reports, mode):
    events, body, fact, _ = upgraded(reports['native_pc']['formula_gap'])
    cap = 5
    if mode == 'missing_match':
        fact['nominal'].pop('match')
    elif mode == 'extra_match':
        fact['nominal']['match']['trusted'] = True
    elif mode == 'extra_nominal':
        fact['nominal']['trusted'] = True
    elif mode == 'wrong_amount':
        fact['nominal']['amount'] = 41
    elif mode == 'cancel':
        fact['nominal']['cancel_reason'] = 4
    elif mode == 'version1_method':
        fact['version'] = 1
    elif mode == 'v4_version2':
        cap = body['version'] = 4
    elif mode == 'v4_new_method':
        cap = body['version'] = 4
        fact['version'] = 1
    elif mode == 'pair_amplifying':
        fact['mitigation'] = dict(before=20, after=40)
    elif mode == 'pair_after_mismatch':
        fact['mitigation'] = dict(before=80, after=39)
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(events, 8, cap)


def test_v4_formula_matched_return_still_requires_the_old_pair(reports):
    report = deepcopy(reports['native_pc']['formula_gap'])
    fact = root_fact(report)
    fact['mitigation'] = None
    with pytest.raises(ValueError, match='lacks independent formula match'):
        atomic_settlement_resolutions(report['events'], 8, 4)


def test_v5_independent_nominal_still_respects_effective_amount_budget(reports):
    events, _, fact, _ = upgraded(reports['native_pc']['formula_gap'])
    fact['nominal']['amount'] = 20
    for key in ('formula_bits', 'entry_bits', 'return_bits'):
        fact['nominal']['match'][key] = str(20 * 2**32)
    with pytest.raises(ValueError, match='contradicts known effective damage'):
        atomic_settlement_resolutions(events, 8, 5)


def test_v5_uses_an_independently_valid_pair_when_available(reports):
    events, _, fact, sequence = upgraded(reports['native_pc']['formula_gap'])
    fact['mitigation'] = dict(before=80, after=40)
    _, decisions = atomic_settlement_resolutions(events, 8, 5)
    assert decisions[sequence].nominal == 40 and decisions[sequence].mitigation == (80, 40)


def test_v5_still_reads_an_unchanged_v1_component_inside_its_own_envelope(reports):
    events = deepcopy(reports['native_pc']['formula_gap']['events'])
    body = next(event['proof']['atomic_hp_commit'] for event in events if event['kind'] == 'atomic_hp_commit')
    body['version'] = 5
    _, decisions = atomic_settlement_resolutions(events, 8, 5)
    root = next(frame for frame in body['frames'] if frame['parent_frame_id'] == 0)
    assert decisions[root['event_sequence']].nominal == 40
    assert decisions[root['event_sequence']].mitigation == (80, 40)


def test_v5_native_publication_keeps_bounded_pages_and_ack_order():
    # Only the input capability changes; run every existing publication/store
    # assertion, including page limits and rejection of premature ACKs.
    script = r"""
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const filename=path.resolve('tests/native_pc_publication_journal_fixture.js');
const source=fs.readFileSync(filename,'utf8'),marker='atomic_hp_settlement_version:1';
if(source.split(marker).length!==2)throw Error('capability input point changed');
const run=vm.runInThisContext('(function(require,__dirname){'+source.replace(marker,
 'atomic_hp_settlement_version:5')+'\n})',{filename});
run(require,path.dirname(filename));
"""
    result = subprocess.run(['node', '-e', script], cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, encoding='utf-8', timeout=30, check=True)
    evidence = json.loads(result.stdout)
    assert evidence['checks'] >= 35 and evidence['live_reads'] == evidence['live_calls'] == 0


@pytest.mark.parametrize('mismatch', [False, True])
def test_v5_ordinary_second_zero_keeps_exact_capability_binding(producer, mismatch):
    from event_capture import read_event_batch
    from event_probe import StreamGap, verified_native_battle_start

    report = deepcopy(producer['valid']['second'])
    for key in ('mark', 'batch', 'terminal_mark'):
        report[key]['atomic_hp_settlement_version'] = 5
    for event in report['events']:
        if event['kind'] == 'atomic_hp_commit':
            event['proof']['atomic_hp_commit']['version'] = 5
    sample, batch, mark, _, _ = envelope(report, 2)
    observer = Observer()
    observer._committed_sequence = 2
    observer.configure(batch, report['events'])
    acquired = read_event_batch(observer, mark['sequence'], baseline=True)
    if mismatch:
        mark['atomic_hp_settlement_version'] = 4
        with pytest.raises(StreamGap):
            verified_native_battle_start(sample, acquired, mark)
    else:
        point, records = verified_native_battle_start(sample, acquired, mark)
        assert point['version'] == 2 and point['sequence'] == 2
        assert [event['sequence'] for event in records] == [3, 4]
        assert observer._committed_sequence == 2
