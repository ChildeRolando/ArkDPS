"""An equal grand total, or two copies of a bad handoff, cannot prove C8 ownership."""
from copy import deepcopy
import json
from pathlib import Path
from runpy import run_path

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json, replay_product
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import INTERVAL_CID, ROOT_CID, terminal_history_roundtrip


api = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))


@pytest.fixture(scope='module')
def evidence(tmp_path_factory):
    case = node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
console.log(JSON.stringify(run({actor:'named'})));
""")
    directory = tmp_path_factory.mktemp('handoff')
    terminal_history_roundtrip(case, directory, capability=8)
    saved = json.loads(next(directory.glob('*.json')).read_bytes())
    capture = [json.loads(line) for path in sorted((directory / 'captures').glob('*.jsonl'))
               for line in path.read_bytes().splitlines()]
    observations = [r for r in capture if r['kind'] == 'lifecycle_observation']
    end = observations[-1]['data']
    through = end['events']['sequence']
    session = BattleSessions(end['feed'])
    for observation in observations:
        data = observation['data']
        batch = data['events']['drain']
        # The owned test pipe supplies the actual events and quality flags.
        # Add the producer's C8 diagnostics at their own publication cursor.
        coverage = case['batch']['ledger_coverage'] if batch['through'] else dict(
            version=1, hits=0, gaps={}, orphan_targets=0, orphan_hp=0, output_observer=True)
        batch.update(atomic_hp_pending_frames=0, transactions_open=0, ledger_coverage=coverage)
        session.consume(observation_from_json(data))
    session.terminal_acknowledged(True)
    archive, = session.pop_archives()
    assert json.loads(json.dumps(archive['statistics'])) == saved['statistics']
    records = [
        dict(kind='log_header', data=dict(source='desktop_capture', debug_mode=True,
             desktop_run_id='1' * 32, build=dict(head='a' * 40))),
        dict(kind='lifecycle_header', data=dict(feed=end['feed'])),
        *observations,
        dict(kind='native_hook_request_timing', data=dict(op='ack', ack_version=1, ack_cursor=1,
             ack_same_cursor=True, ack_requested=through, ack_previous=0, outcome='success',
             ack_reply_matches=True, ack_returned=through)),
        dict(kind='terminal_ack_decision', data=dict(version=1, feed=end['feed'], generation=end['generation'],
             observation=end['sequence'], through=through, confirmed=True)),
        dict(kind='archive_ready', data=archive),
        dict(kind='lifecycle_summary', data=session.live()),
    ]
    return json.loads(json.dumps(records, default=sorted)), saved


def audit(tmp_path, records, saved):
    history = tmp_path / 'history.json'
    history.write_text(json.dumps(saved, sort_keys=True), encoding='utf8')
    parts = [tmp_path / f'wpf-case-part-{n:06}.jsonl' for n in (1, 2)]
    for path, rows in zip(parts, [records[:4], [records[0], *records[4:]]]):
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf8')
    before = [p.read_bytes() for p in [history, *parts]]
    result = api['audit_capture'](reversed(parts), history)
    assert before == [p.read_bytes() for p in [history, *parts]]
    assert result['delivery']['status'] == 'observed_prefix_confirmed'
    assert result['observed_debits']['verified'] == result['totals']['hp'] == 25
    assert not result['history']['assigned_minus_original']
    assert api['totals_reconciled'](result)
    return result


def exchange(archive, *, whole=False):
    rows = archive['statistics']['rows']
    if whole:
        rows[ROOT_CID], rows[INTERVAL_CID] = rows[INTERVAL_CID], rows[ROOT_CID]
        return
    left, right = rows[ROOT_CID], rows[INTERVAL_CID]
    for name in ('settled_damage', 'partial_damage'):
        left[name], right[name] = right[name], left[name]


def test_consumer_handoff_and_history_all_agree(evidence, tmp_path):
    records, saved = evidence
    assert replay_product(map(json.dumps, records))['archives'] == 1
    result = audit(tmp_path, records, saved)
    proof = result['history']['archive_replay']
    assert proof['verified'] and not proof['changed_owners'] and proof['replayed_owners'] == 2
    assert api['reconciled'](result)
    assert not api['reconciled'](dict(result, history=dict(result['history'], unassigned={'hits': 1})))


@pytest.mark.parametrize('defect', ['owner', 'lane', 'context', 'skill', 'status', 'time'])
def test_unchanged_totals_cannot_hide_a_different_history(evidence, tmp_path, defect):
    records, saved = deepcopy(evidence)
    if defect in ('owner', 'lane'):
        exchange(saved, whole=defect == 'owner')
    elif defect == 'context':
        saved['statistics']['ambiguous_sources'] = [INTERVAL_CID]
    elif defect == 'skill':
        row = saved['statistics']['rows'][INTERVAL_CID]
        row['observed_skill_damage_effective'] = 25.
        row['observed_non_skill_damage_effective'] = 0.
    elif defect == 'status':
        saved['reason'] = 'other'
    else:
        saved['last_sample']['game_time'] += 1.
    result = audit(tmp_path, records, saved)
    proof = result['history']['archive_replay']
    assert not api['reconciled'](result) and not proof['verified']
    if defect in ('owner', 'lane'):
        assert proof['changed_owners'] == sorted([ROOT_CID, INTERVAL_CID])
    elif defect == 'skill':
        assert proof['changed_owners'] == [INTERVAL_CID]
    assert proof['changed_fields'] == [{'status':'reason', 'time':'last_sample'}.get(defect, 'statistics')]


@pytest.mark.parametrize('defect', ['both', 'handoff', 'missing', 'extra', 'header', 'summary', 'debug'])
def test_missing_or_conflicting_handoff_does_not_erase_observed_writes(evidence, tmp_path, defect):
    records, saved = deepcopy(evidence)
    handoff = next(r for r in records if r['kind'] == 'archive_ready')
    if defect in ('both', 'handoff'):
        exchange(handoff['data'])
        if defect == 'both':
            exchange(saved)
    elif defect == 'missing':
        records.remove(handoff)
    elif defect == 'extra':
        records.insert(-1, deepcopy(handoff))
    elif defect == 'header':
        del records[1]
    elif defect == 'summary':
        records.pop()
    else:
        records[0]['data']['debug_mode'] = False
    result = audit(tmp_path, records, saved)
    assert not api['reconciled'](result)
    assert result['history']['archive_replay']['issue']


def test_verified_archive_cannot_be_reused_for_another_battle(evidence):
    records, saved = evidence
    check = api['HistoryReplay']()
    for i, record in enumerate(records, 1):
        check.ingest(record, 'capture', i)
    assert not check.compare(saved)['verified']
    check.finish(1)
    assert check.compare(saved)['verified']
    assert not check.compare(dict(saved, battle_id='different:1'))['verified']
