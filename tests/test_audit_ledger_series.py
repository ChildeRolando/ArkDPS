"""Series auditing must never use the previous battle to fill an opening."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path

import pytest

from event_capture import read_event_batch
from test_atomic_hp_interval_integration import terminal_history_roundtrip
from test_ledger_unapplied import reports
from test_native_pc_repeated_battle_start import Observer, envelope, producer


ROOT = Path(__file__).resolve().parents[1]
tool = run_path(str(ROOT / 'tools/audit_ledger_coverage.py'))
EventReceipts = run_path(str(ROOT / 'tools/audit_event_receipts.py'))['EventReceipts']


@pytest.fixture
def openings(producer):
    observer = Observer()
    rows = []
    for generation, name in enumerate(('first', 'second'), 1):
        source = producer['valid'][name]
        sample, batch, mark, _, _ = envelope(source, generation)
        observer.configure(batch, source['events'])
        drained = read_event_batch(observer, mark['sequence'], baseline=True)
        drained.update(after=mark['sequence'], through=mark['sequence'])
        observer.commit_events(mark['sequence'])
        rows.append(dict(feed='repeated', generation=generation, kind='sample', sequence=generation * 2 - 1,
                         sample=sample, events=dict(after=mark, sequence=mark['sequence'], drain=drained)))
    return rows


def previous(rows, *, ack=True, decision=True):
    series = tool['BattleSeries']()
    receipts = EventReceipts()
    expected = deepcopy(rows)
    audit, first = series.select(rows[0], receipts)
    assert audit.cursor == 0 and rows == expected
    assert not rows[0]['events']['drain']['events']
    assert [e['sequence'] for e in first['events']['drain']['events']] == [1, 2]
    receipts.ingest('lifecycle_observation', rows[0], 2)
    # Only the opening and receipt controller are under test here. The test
    # producer is an older HP capability, so do not submit it as C8 money.
    audit.cursor = 2
    audit.identity = {k: first['events']['drain'][k] for k in tool['IDENTITY']}
    if ack:
        receipts.ingest('native_hook_request_timing', dict(op='ack', ack_version=1, ack_cursor=1,
                        ack_same_cursor=True, ack_requested=2, ack_previous=0, outcome='success',
                        ack_reply_matches=True, ack_returned=2), 3)
    receipts.ingest('lifecycle_observation', dict(feed='repeated', generation=1, sequence=2, kind='end',
                    events=dict(sequence=2, terminal_tail_version=1, read_after=2, after=dict(sequence=2))), 4)
    if decision:
        receipts.ingest('terminal_ack_decision', dict(version=1, feed='repeated', generation=1,
                        observation=2, through=2, confirmed=True), 5)
    return series, receipts


def test_verified_prefix_starts_a_separate_ledger_at_the_last_confirmed_watermark(openings):
    series, receipts = previous(openings)
    expected = deepcopy(openings)
    second, restored = series.select(openings[1], receipts)
    assert second is not series.scopes[1] and second.cursor == 2 and not second.sources
    assert openings == expected and not openings[1]['events']['drain']['events']
    assert [e['sequence'] for e in restored['events']['drain']['events']] == [3, 4]
    receipts.ingest('lifecycle_observation', openings[1], 6)
    assert receipts.seen == 4 and not receipts.issues
    assert receipts.via == {'native_battle_start_events': 4}
    assert series.opening_events == {1: 2, 2: 2}


def test_opening_rejects_a_contradictory_before_mark_without_advancing_the_series(openings):
    series, receipts = tool['BattleSeries'](), EventReceipts()
    row = openings[0]
    window = row['events']
    window['before'] = dict(window['after'], native_process_created_filetime=1)
    with pytest.raises(ValueError, match='before mark'):
        series.select(row, receipts)
    assert not series.scopes and series.process is None
    window['before'] = deepcopy(window['after'])
    assert series.select(row, receipts)[0] is series.scopes[1]


@pytest.mark.parametrize('field', ['session', 'sample_build', 'guard_build', 'birth', 'after_birth',
                                   'mark', 'before', 'drain_birth', 'scope', 'missing_sample', 'platform', 'repeat_flag'])
def test_middle_sample_must_belong_to_the_opening_even_when_the_drain_is_unchanged(openings, field):
    series, receipts = tool['BattleSeries'](), EventReceipts()
    audit, first = series.select(openings[0], receipts)
    audit.identity = {k: first['events']['drain'][k] for k in tool['IDENTITY']}
    row = deepcopy(openings[0])
    row['sequence'] += 1
    window = row['events']
    drain = window['drain']
    for key in list(drain):
        if key.startswith('native_battle_start_'):
            del drain[key]
    sample = row['sample']
    guard = sample['native_window_guard']
    assert series.select(row, receipts) == (audit, row)
    assert series.select(dict(row, kind='end', sample=None), receipts)[0] is audit
    if field == 'session':
        sample['session'] = 'other:1'
    elif field == 'sample_build':
        sample['battle_metadata']['source_build'] = 'other'
    elif field == 'guard_build':
        guard['source_build'] = 'other'
    elif field == 'birth':
        guard['process_instance_before'][1] += 1
        guard['process_instance_after'][1] += 1
    elif field == 'after_birth':
        guard['process_instance_after'][1] = True
    elif field == 'mark':
        window['after']['native_session'] = 'other'
    elif field == 'before':
        window['before'] = dict(window['after'], native_stage_id='different')
    elif field == 'drain_birth':
        drain['native_process_created_filetime'] = True
    elif field == 'scope':
        window['after']['damage_settlement_scope'] = True
    elif field == 'missing_sample':
        row['sample'] = None
    elif field == 'platform':
        sample['battle_metadata']['platform'] = 'android'
    else:
        drain['native_battle_start_events_complete'] = True
    with pytest.raises(ValueError):
        series.select(row, receipts)


def test_single_ledger_restores_a_verified_nonempty_ordinary_opening(openings, reports, tmp_path):
    row = openings[0]
    mark, drain = row['events']['after'], row['events']['drain']
    # Move one genuine C8 hit + commit into the ordinary guarded opening.
    report = reports['limited']
    for original, event in zip(drain['native_battle_start_events'], report['events'], strict=True):
        stamp = original['frame'], original['game_time']
        original.clear()
        original.update(deepcopy(event))
        original['frame'], original['game_time'] = stamp
        original.pop('native_autochess_scope', None)
    for target in (mark, drain):
        target.update(partial_damage_version=8, atomic_hp_settlement_version=8)
    drain.update(sequence=mark['sequence'], ledger_coverage=report['batch']['ledger_coverage'],
                 hp_context=report['batch']['hp_context'])
    header = dict(kind='log_header', data=dict(source='desktop_capture', desktop_run_id='a'*32,
                                             build=dict(head='b'*40)))
    path = tmp_path / 'wpf-test-part-000001.jsonl'
    def write():
        data = [header, dict(kind='lifecycle_observation', data=row)]
        path.write_text(''.join(json.dumps(r) + '\n' for r in data), encoding='utf-8')
    write()
    before = path.read_bytes()
    result = tool['audit_capture']([path])
    assert result['totals']['hits'] == 1 and result['totals']['hp'] == 16
    assert result['delivery']['by_source']['native_battle_start_events'] == 2
    assert path.read_bytes() == before
    drain['native_battle_start_read_after'] = 1
    write()
    with pytest.raises(ValueError, match='native battle-start'):
        tool['audit_capture']([path])


@pytest.mark.parametrize('fault', ['ack', 'terminal', 'after', 'retained', 'generation', 'changed_session',
                                   'duplicate', 'reused_scope', 'wrong_prior_generation', 'clock', 'process'])
def test_series_requires_the_real_opening_and_a_closed_predecessor(openings, fault):
    series, receipts = previous(openings, ack=fault != 'ack', decision=fault != 'terminal')
    row = openings[1]
    if fault == 'after':
        row['events']['drain']['after'] = 3
    elif fault == 'retained':
        row['events']['drain']['native_battle_start_events'].pop()
    elif fault == 'generation':
        row['generation'] = True
    elif fault == 'changed_session':
        row['sample']['session'] = 'repeated:1'
    elif fault == 'duplicate':
        row = openings[0]
    elif fault == 'reused_scope':
        series.scopes[1].identity['damage_settlement_scope'] = row['events']['drain']['damage_settlement_scope']
    elif fault == 'wrong_prior_generation':
        series.scopes[1].identity['native_generation'] = 9
    elif fault == 'clock':
        row['events']['after']['initial_boundary']['frame'] = 1
    elif fault == 'process':
        series.process = (1234, 777)
    with pytest.raises(ValueError):
        series.select(row, receipts)
    assert list(series.scopes) == [1]


@pytest.mark.parametrize('fault', ('cursor', 'through', 'committed', 'extra', 'mixed', 'incomplete', 'gap'))
def test_delivery_checks_the_raw_retained_range_independently(openings, fault):
    row = openings[0]
    drain = row['events']['drain']
    if fault == 'cursor':
        drain['native_battle_start_read_after'] = 1
    elif fault == 'through':
        drain['native_battle_start_read_through'] = 3
    elif fault == 'committed':
        drain['native_battle_start_committed_sequence'] = 1
    elif fault == 'extra':
        drain['events'] = drain['native_battle_start_events']
    elif fault == 'mixed':
        drain['autochess_round_start_events'] = []
    elif fault == 'incomplete':
        drain['native_battle_start_events_complete'] = False
    elif fault == 'gap':
        drain['native_battle_start_events'][0]['sequence'] = 2
    receipts = EventReceipts()
    receipts.ingest('lifecycle_observation', row, 2)
    assert not receipts.seen and receipts.issues['incomplete_native_battle_prefix'] == 1


def test_archive_matching_requires_the_same_feed_scope_and_confirmed_terminal(reports, tmp_path):
    report = reports['mixed']
    terminal_history_roundtrip(report, tmp_path, capability=8)
    path, = tmp_path.glob('*.json')
    saved = path.read_bytes()
    record = json.loads(saved)
    feed, generation = record['battle_id'].rsplit(':', 1)
    assert int(generation) == record['generation'] == 1
    watermark = record['metadata']['event_source_final_watermark']
    end = len(report['events'])
    audit = tool['LedgerAudit']()
    rank = record['statistics']['enemy_rank_catalog']
    audit.observe_catalog(dict(enemy_rank_catalog=rank))
    with pytest.raises(ValueError, match='catalog changed'):
        audit.observe_catalog({})
    batch = dict(report['batch'], after=0, through=end, sequence=end,
                 **{key: watermark[key] for key in tool['IDENTITY']})
    audit.add(batch)
    series, receipts = tool['BattleSeries'](), EventReceipts()
    series.scopes[1] = audit
    series.after[1] = series.opening_events[1] = 0
    receipts.ingest('lifecycle_observation', dict(feed=feed, generation=1, sequence=1, kind='end',
                    events=dict(sequence=end, drain=batch, terminal_tail_version=1, read_after=0,
                                after=dict(sequence=end))), 1)
    decision = dict(version=1, feed=feed, generation=1, observation=1, through=end, confirmed=False)
    receipts.ingest('terminal_ack_decision', decision, 2)
    receipts.ingest('native_hook_request_timing', dict(op='ack', ack_version=1, ack_cursor=1,
                    ack_same_cursor=True, ack_requested=end, ack_previous=0, outcome='success',
                    ack_reply_matches=True, ack_returned=end), 3)
    with pytest.raises(ValueError, match='terminal receipt'):
        series.report(receipts, tmp_path)
    receipts.ingest('terminal_ack_decision', dict(decision, confirmed=True), 4)
    battle, = series.report(receipts, tmp_path)['battles']
    assert tool['totals_reconciled'](battle) and not battle['zero_resource']
    assert not tool['reconciled'](battle)  # Receipts alone cannot prove the archive routing.
    assert battle['history']['sha256'] == sha256(saved).hexdigest()
    assert not tool['totals_reconciled'](dict(battle, history=dict(battle['history'], unassigned={'hits': 1})))
    with pytest.raises(ValueError, match='missing series history'):
        series.report(receipts, tmp_path / 'empty')
    path.write_text(json.dumps(dict(record, battle_id='different:1')), encoding='utf-8')
    with pytest.raises(ValueError, match='unrelated or duplicate'):
        series.report(receipts, tmp_path)
    record['statistics'].pop('enemy_rank_catalog')
    path.write_text(json.dumps(record), encoding='utf-8')
    with pytest.raises(ValueError, match='history rank catalog'):
        series.report(receipts, tmp_path)
    path.write_bytes(saved)
    (tmp_path / 'copy.json').write_bytes(saved)
    with pytest.raises(ValueError, match='unrelated or duplicate'):
        series.report(receipts, tmp_path)
