"""Verify a complete ordinary Android C8 run after the common lobby checks."""
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from runpy import run_path

from battle_history import BattleHistory
from event_probe import unique_message_fields


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _terminal_content(sample, publication):
    """Keep all game facts, excluding only polling time and display revision."""
    timing = {'read_ms', 'observed_at', 'captured_monotonic'}
    raw = {k: v for k, v in sample.items() if k not in timing}
    visible = {k: v for k, v in publication.items() if k not in timing and k != 'snapshot_revision'}
    visible['statistics'] = {k: v for k, v in publication['statistics'].items() if k != 'snapshot_revision'}
    return raw, visible


def _verified_publications(records, battle, stage):
    """Match each visible sample to the independent read, before the later end record."""
    current = terminal = None
    native = {}
    for record in records:
        kind, data = record['kind'], record['data']
        require(kind != 'drain', 'unexpected second event stream')
        if kind == 'lifecycle_observation':
            current = data
        if kind != 'published':
            continue
        require(current and current.get('kind') in ('sample', 'terminal'), 'unpaired Android publication')
        sample, clock = current['sample'], data['event_watermark']
        require(type(sample) is dict and type(clock) is dict and type(data.get('statistics')) is dict
                and sample['session'] == battle and sample['rows'] == data['native_rows']
                and all(data.get(k) == sample.get(k) for k in ('native_session', 'frame', 'game_time'))
                and data['battle_metadata'].get('stage_id') == sample['battle_metadata'].get('stage_id') == stage
                and data['statistics']['hp_settlement_basis'] == 'atomic_hp_v8_ledger_only'
                and type(clock.get('sequence')) is int,
                'publication differs from the guarded Android sample')
        # A finalizing display may refresh while waiting for Destroy. A poll
        # without a new drain cannot certify any change, including attribution.
        frozen = _terminal_content(sample, data) if current['kind'] == 'terminal' else None
        if current.get('events') is None:
            require(terminal is not None and frozen == terminal, 'unbound Android publication without events')
        else:
            require(clock['sequence'] == current['events']['sequence'], 'wrong Android publication sequence')
            terminal = frozen
        current = None
        seen = set()
        for row in sample['rows']:
            source, value = row['id'], row['damage']
            require(source not in seen and type(value) in (int, float) and isfinite(value) and value >= 0,
                    'invalid native Android damage sample')
            seen.add(source)
            native.setdefault(source, [value, value])[1] = value
    return {source for source, (start, end) in native.items() if end > start}


def verify_c8(directory, history_dir, records, publications, summary, stage, input_digest):
    """Keep C8 evidence distinct from the historical v7 Float32 witness."""
    first, last = publications[0], publications[-1]
    battle, head = last['battle_id'], summary['head']
    require(first['frame'] < last['frame'] and first['game_time'] < last['game_time']
            and first['event_status'] == 'recording' and last == summary['last_sample']
            and last.get('statistics_complete') is True, 'incomplete Android C8 publications')
    path = BattleHistory(history_dir).path_for(battle)
    # The same replay verifies each publication, reducer owner, handoff and stored history.
    # Never count a real C8 commit as the old native modifier witness.
    tools = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))
    report = tools['audit_capture']([directory / 'capture.jsonl'], history=path, expected_head=head, mumu_cli=True)
    delivery, history = report['delivery'], report['history']
    require(report['sources']['capture.jsonl'] == input_digest
            and delivery['status'] == 'observed_prefix_confirmed' and not delivery['terminal_review']
            and len(delivery['generations']) == 1 and delivery['generations'][0].get('terminal_owner_confirmed')
            and delivery['confirmed_through'] == report['through'] >= last['event_watermark']['sequence']
            and history['final_ack'] and tools['reconciled'](report),
            'unconfirmed or unreconciled Android C8 capture')
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == history['sha256'], 'history changed during Android verification')
    archive = json.loads(raw, object_pairs_hook=unique_message_fields)
    records_by_kind = {}
    for kind in ('archive_ready', 'history_saved', 'lifecycle_summary', 'coverage_closed'):
        matches = [(i, r['data']) for i, r in enumerate(records) if r['kind'] == kind]
        require(len(matches) == 1, f'expected one {kind} record')
        records_by_kind[kind] = matches[0]
    positions = [position for position, _ in records_by_kind.values()]
    require(positions == sorted(positions), 'invalid Android history handoff order')
    (_, handed), (_, saved), (_, lifecycle), (_, closed) = records_by_kind.values()
    terminal, stats = archive['metadata'], archive['statistics']
    require(all(item.get('battle_id') == battle for item in (archive, handed, saved, lifecycle))
            and saved.get('written') is True and saved.get('diagnostics') == []
            and lifecycle['state'] == 'ended' and lifecycle['event_status'] == archive['event_status'] == 'finished'
            and archive.get('event_error') is None and archive['last_sample']['rows'] == last['native_rows']
            and archive['last_sample']['frame'] == last['frame'] and archive['duration'] >= last['game_time']
            and stats == handed['statistics'] == lifecycle['statistics'] == closed == summary['final_statistics']
            and stats['ended'] is True and stats['totals_complete'] is True,
            'incomplete Android C8 history or final counters')
    require(terminal == handed['metadata'] == lifecycle['metadata']
            and terminal.get('platform') == 'android' and terminal.get('source_build') == 'android:' + summary['game_version']
            and terminal.get('outcome') == 'victory' and terminal.get('stage_id')
            and (stage is None or terminal['stage_id'] == stage),
            'missing victory for the recorded Android C8 stage')
    growing = _verified_publications(records, battle, terminal['stage_id'])
    paid = sorted(owner for owner, amounts in history['assigned_by_owner'].items()
                  if amounts.get('hp', 0) > 0 and stats['rows'][owner].get('event_coverage_complete') is True
                  and growing.intersection(stats['rows'][owner]['sources']))
    require(paid, 'no positive Android HP ledger owner with independent native counter growth')
    return dict(status='passed', scope='MuMu C8 ordinary battle, confirmed journal and saved victory',
                head=head, game_version=summary['game_version'], lobby_observer=True,
                battle_id=battle, stage_id=terminal['stage_id'], outcome='victory', samples=len(publications),
                frames=[first['frame'], last['frame']], game_seconds=[first['game_time'], last['game_time']],
                sequence_watermarks=[first['event_watermark']['sequence'], last['event_watermark']['sequence']],
                terminal_through=report['through'], positive_hp_owners=paid, ledger_totals=report['totals'],
                native_from_zero_verified=False, native_f32_replayed=False, writer_sha256=report['writer_sha256'],
                archive=path.name, archive_sha256=history['sha256'])
