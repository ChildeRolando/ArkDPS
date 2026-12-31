"""Verify the lobby, counter window and victory archive of one MuMu update smoke."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from acceptance.verify_live_events import (captured_records, check_native_f32_counters,
                                           check_native_owner_counter_supplements,
                                           native_counter_observations)
from battle_history import BattleHistory, BattleRecord
from deployment_lifecycle import lifecycle_proof
from event_probe import unique_message_fields


def require(condition, message):
    if not condition:
        raise ValueError(message)


def exact_record(records, kind):
    entries = [(index, record['data']) for index, record in enumerate(records) if record['kind'] == kind]
    require(len(entries) == 1, f'expected one {kind} journal record')
    return entries[0]


def verify(directory, *, history_dir, expect_head, game_version, stage=None):
    directory = Path(directory)
    evidence = {name: (directory / name).read_bytes() for name in ('READY.json', 'summary.json', 'capture.jsonl')}
    ready, summary = (json.loads(evidence[name], object_pairs_hook=unique_message_fields) for name in ('READY.json', 'summary.json'))
    records = [json.loads(line, object_pairs_hook=unique_message_fields) for line in evidence['capture.jsonl'].splitlines()]
    require(expect_head and all(report.get('head') == expect_head for report in (ready, summary)),
            'capture candidate differs from expected HEAD')
    require(game_version and all(report.get('game_version') == game_version for report in (ready, summary)),
            'capture game version differs from expected Android version')
    require(summary.get('error') is None and ready.get('event_error') is None
            and ready.get('status') == 'observer_ready' and ready.get('event_status') == 'ready'
            and all(report.get('require_events') is True for report in (ready, summary)),
            'capture did not complete with an enabled event observer')

    metadata_index, metadata = exact_record(records, 'metadata')
    connected_index, connected = exact_record(records, 'connected')
    init_index, initialized = exact_record(records, 'observer_game_init_ready')
    observer_index, observer = exact_record(records, 'observer_ready')
    diagnostics = connected['diagnostics']
    require(metadata.get('head') == expect_head and diagnostics.get('platform') == 'mumu'
            and diagnostics.get('version_status') == 'compatible' and diagnostics.get('connection_ok') is True
            and diagnostics.get('version_actual') == game_version,
            'journal did not connect the expected compatible MuMu build')
    require(metadata_index < connected_index < init_index < observer_index
            and type(summary.get('pid')) is int and summary['pid'] > 0
            and all(item.get('pid') == summary['pid'] for item in (ready, connected, initialized))
            and isinstance(summary.get('process_instance'), list) and len(summary['process_instance']) == 2
            and all(item.get('process_instance') == summary['process_instance'] for item in (ready, connected))
            and observer.get('remote') and observer['remote'] == ready.get('frida_remote') == summary.get('frida_remote'),
            'observer readiness does not belong to the captured game process')

    publications = [record['data'] for record in records if record['kind'] == 'published']
    require(len(publications) >= 2 and len(publications) == summary.get('samples'), 'missing published samples')
    first, last = publications[0], publications[-1]
    first_publication = next(index for index, record in enumerate(records) if record['kind'] == 'published')
    lobby = [record['data'].get('lifecycle') for record in records[observer_index + 1:first_publication]
             if record['kind'] == 'lifecycle_observation' and record['data'].get('kind') == 'waiting']
    require(any(scene and scene.get('target') == 'home' and scene.get('battle') is None
                and scene.get('transiting') is False for scene in lobby),
            'ready event observer was not followed by a stable lobby observation before battle')

    battle_id = last.get('battle_id')
    require(isinstance(battle_id, str) and battle_id and all(
        sample.get('battle_id') == sample.get('session') == battle_id
        and sample.get('event_status') in ('recording', 'finished') for sample in publications),
        'publications do not belong to one reliable battle')
    if ('native_android_worker_version' in observer or any(
            sample.get('statistics', {}).get('hp_settlement_basis') == 'atomic_hp_v8_ledger_only'
            for sample in publications)):
        from acceptance.verify_mumu_c8 import verify_c8
        digests = {name: sha256(raw).hexdigest() for name, raw in evidence.items()}
        checked = verify_c8(directory, history_dir, records, publications, summary, stage, digests['capture.jsonl'])
        return dict(checked, input_sha256=digests, reference_build=diagnostics.get('version_expected'))

    require(first['frame'] < last['frame'] and first['game_time'] < last['game_time']
            and first['event_status'] == 'recording' and last['event_status'] == 'finished'
            and last.get('statistics_complete') is True and last == summary.get('last_sample')
            and last['statistics']['ended'] is True and last['statistics']['totals_complete'] is True,
            'published battle did not advance through complete final counters')

    start = first['event_watermark']['sequence']
    end = last['event_watermark']['sequence']
    by_sequence = captured_records(records)
    # A nonzero opening baseline is legitimate. The victory must still cover
    # every later delivered event, even if the saved counters agree with it.
    require(all(type(seq) is int and 0 < seq <= end for seq in by_sequence),
            'invalid raw sequence or event beyond the final watermark')
    require(0 <= start < end and end - start <= len(by_sequence), 'missing raw events for published coverage')
    events = [by_sequence[sequence] for sequence in range(start + 1, end + 1) if sequence in by_sequence]
    require(len(events) == end - start and events[-1]['frame'] <= last['frame']
            and events[-1]['game_time'] <= last['game_time'],
            'published event sequence is incomplete or beyond the final clock')

    owners = {}
    rows = last['statistics']['rows']
    for owner, row in rows.items():
        for source in row['sources']:
            require(source not in owners, 'published rows contain duplicate source ownership')
            owners[source] = owner
    births = []
    for event in events:
        if event['kind'] == 'character_born':
            require(type(event.get('amount')) in (int, float) and event['amount'] == 0
                    and event['source'] in owners and event.get('proof') == {'method': 'Character.Born'}
                    and lifecycle_proof(event.get('actor_lifecycle'), kind='character_born',
                        actor=event.get('source_character_uid'), instance=event.get('source_instance_uid'),
                        frame=event['frame'], game_time=event['game_time']) == 'born',
                    f'invalid character birth at event {event["sequence"]}')
            births.append(event['sequence'])

    counter = check_native_f32_counters(events, publications, source_domain='owned', reader_profile='android')
    owner_counters = check_native_owner_counter_supplements(events, publications, owners)
    damage_sources = set()
    for event, field, amount in native_counter_observations(events):
        if field == 'healing' or amount <= 0:
            continue
        source = event['source']
        require(source in owners, 'unattributed owned damage witness')
        seed = counter['seeds'][source]
        owner_row = rows[owners[source]]
        if (event['sequence'] > seed['sequence']
                and counter['final_typed_values'][source][field] > seed['values'][field]
                and owner_row.get('event_coverage_complete') is True and owner_row['damage'] > 0):
            damage_sources.add(source)
    require(damage_sources, 'no positive attributed damage after a native counter baseline')

    _, archived = exact_record(records, 'archive_ready')
    _, saved = exact_record(records, 'history_saved')
    _, lifecycle = exact_record(records, 'lifecycle_summary')
    _, closed = exact_record(records, 'coverage_closed')
    require(all(item.get('battle_id') == battle_id for item in (archived, saved, lifecycle))
            and saved.get('written') is True and saved.get('diagnostics') == []
            and lifecycle.get('state') == 'ended' and lifecycle.get('event_status') == 'finished',
            'capture did not save and finish the published battle')
    history_path = BattleHistory(history_dir).path_for(battle_id)
    archive_bytes = history_path.read_bytes()
    archive = json.loads(archive_bytes)
    BattleRecord.from_dict(archive)
    terminal = archive['metadata']
    require(archive['battle_id'] == battle_id and archive['generation'] == archived['generation']
            and archive['event_status'] == 'finished'
            and archive['event_error'] is None and archive['duration'] == last['game_time']
            and archive['last_sample']['rows'] == last['native_rows']
            and archive['last_sample']['frame'] == last['frame']
            and archive['statistics'] == archived['statistics'] == lifecycle['statistics']
            == closed == last['statistics'] == summary['final_statistics'],
            'saved archive does not match the final native and published counters')
    require(terminal == archived['metadata'] == lifecycle['metadata']
            and terminal.get('platform') == 'android' and terminal.get('source_build') == f'android:{game_version}'
            and terminal.get('outcome') == 'victory' and terminal.get('stage_id')
            and all(sample['battle_metadata'].get('stage_id') == terminal['stage_id'] for sample in publications)
            and (stage is None or terminal['stage_id'] == stage),
            'saved archive is not a victory for the recorded Android stage')

    return dict(status='passed', scope='MuMu lobby and one published battle window', head=expect_head,
                game_version=game_version, reference_build=diagnostics.get('version_expected'),
                battle_id=battle_id, stage_id=terminal['stage_id'], outcome=terminal['outcome'], lobby_observer=True,
                samples=len(publications), frames=[first['frame'], last['frame']],
                game_seconds=[first['game_time'], last['game_time']], sequence_watermarks=[start, end],
                events=len(events), event_counts=dict(Counter(event['kind'] for event in events)),
                character_birth_sequences=births, positive_attributed_damage_sources=sorted(damage_sources),
                native_counter_checks=counter['exact_typed_checks'], native_counter_updates=counter['applied_event_count'],
                native_counter_sources=counter['modeled_native_sources'], native_from_zero_verified=False,
                owner_counter_checks=owner_counters['checks'],
                elemental_nominal_supplements=owner_counters['final_nominal_supplements'],
                archive=history_path.name, archive_sha256=sha256(archive_bytes).hexdigest(),
                input_sha256={name: sha256(raw).hexdigest() for name, raw in evidence.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--history-dir', type=Path, required=True)
    parser.add_argument('--expect-head', required=True)
    parser.add_argument('--game-version', required=True)
    parser.add_argument('--stage', help='expected native stage ID, when supplied by the smoke job')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.directory, history_dir=args.history_dir, expect_head=args.expect_head,
                        game_version=args.game_version, stage=args.stage)
        payload = json.dumps(result, ensure_ascii=True, indent=2) + '\n'
        if args.output is not None:
            with args.output.open('x', encoding='utf-8') as sink:
                sink.write(payload)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f'MuMu update verification failed: {exc}\n')
    print(payload, end='')


if __name__ == '__main__':
    main()
