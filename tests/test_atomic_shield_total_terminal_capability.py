"""Capability six keeps exact opening, counter, final ACK and history bindings."""
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
import subprocess

import pytest

from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_capture import read_event_batch
from event_probe import StreamGap, atomic_hp_settlement_capability, terminal_tail_ingest_mark, verified_native_battle_start
from terminal_counters import terminal_counter_resolution
from multiplayer_battle import MultiplayerBattleStatistics
import test_terminal_counters as counters
from test_terminal_counters import producers
from test_native_pc_repeated_battle_start import (c4_producer as producer, envelope, Observer,
    test_two_actual_ordinary_transitions_share_one_observer_and_roundtrip_history as run_ordinary_roundtrip)
from test_atomic_hp_main_integration import producer as main_producer, ordinary
from test_multiplayer_native_context import consume


def use_capability(monkeypatch, capability, operation=None, mixed=5):
    owned, evidence = counters.owned_battle, {}

    def build(*, atomic_hp_version):
        result = owned(atomic_hp_version=capability)
        _, runtime, observer, _, _, closed = result
        request = observer._pipe.request

        def altered(name, **arguments):
            if closed[0] and 'anchor' not in evidence:
                evidence['anchor'] = deepcopy(runtime.sessions._last_event_mark)
            response = request(name, **arguments)
            if closed[0] and name == operation:
                response['atomic_hp_settlement_version'] = mixed
            return response

        observer._pipe.request = altered
        return result

    monkeypatch.setattr(counters, 'owned_battle', build)
    return evidence


@pytest.mark.parametrize('value,expected', [(6, 6), (6., None), (True, None), ('6', None), (7, 7), (7., None), (8, 8), (8., None), (9, None), (None, None)])
def test_capability_requires_its_exact_integer_declaration(value, expected):
    assert atomic_hp_settlement_capability(dict(partial_damage_version=8, atomic_hp_settlement_version=value)) == expected
    assert atomic_hp_settlement_capability(dict(partial_damage_version=7, atomic_hp_settlement_version=value)) is None


@pytest.mark.parametrize('capability', [6, 7, 8])
def test_owned_fresh_counter_revises_final_stats_and_roundtrips_exact_json(producers, tmp_path, monkeypatch, capability):
    use_capability(monkeypatch, capability)
    archive, final, runtime, observations, calls, old_sample = counters.finish_with_counter(producers)
    assert old_sample['rows'][0]['damage'] == 0 and runtime.sessions.latest_sample == old_sample
    assert runtime.sessions.adapter.statistics.sources['a']['values'] == dict(damage=55, healing=7)
    assert archive['statistics']['rows']['a']['damage'] == 55
    assert archive['statistics']['atomic_hp_settlement_version'] == capability
    assert archive['statistics']['hp_settlement_basis'] == (
        'atomic_hp_v8_ledger_only' if capability == 8 else f'atomic_hp_v{capability}_or_legacy_fallback')
    assert archive['metadata']['final_counter_status'] == 'verified_at_final_watermark'
    assert archive['metadata']['terminal_counter_source'] == 'BattleController.Destroy.leave'
    assert archive['metadata']['native_counter_watermark']['sequence'] == 3
    assert archive['metadata']['terminal_ack_status'] == 'confirmed' and archive['event_status'] == 'finished'
    assert [call for call in calls if call[0] == 'ack'] == [('ack', 3)]
    assert final.events['terminal_raw_mark']['atomic_hp_settlement_version'] == capability
    assert final.events['drain']['atomic_hp_settlement_version'] == capability
    saved = BattleRecord.from_archive(archive)
    history = BattleHistory(tmp_path)
    assert history.save(saved).written
    restored, = BattleHistory(tmp_path).get(saved.battle_id).records
    assert restored.to_dict() == saved.to_dict()
    replay = BattleSessions(final.feed)
    for observation in observations:
        replay.consume(observation_from_json(json.loads(json.dumps(asdict(observation), default=sorted))))
    replayed, = replay.pop_archives()
    assert replayed['statistics'] == archive['statistics']
    assert replayed['metadata']['final_counter_status'] == 'verified_at_final_watermark'
    assert replayed['metadata']['terminal_ack_status'] == 'pending'


@pytest.mark.parametrize('capability,mixed', [(6, 4), (6, 5), (4, 6), (5, 6), (7, 5), (7, 6), (5, 7), (6, 7), (8, 7), (7, 8)])
@pytest.mark.parametrize('operation', ['mark', 'terminal_read'])
def test_capability_changes_at_the_final_envelope_cannot_revise_or_ack(producers, monkeypatch, capability, mixed, operation):
    use_capability(monkeypatch, capability, operation, mixed)
    archive, _, runtime, _, calls, _ = counters.finish_with_counter(producers)
    assert archive['metadata']['final_counter_status'] == 'unknown'
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage'] == 0
    assert not [call for call in calls if call[0] == 'ack']
    assert archive['event_status'] != 'finished'


@pytest.mark.parametrize('source', ['anchor', 'raw', 'drained'])
@pytest.mark.parametrize('mixed', [4, 5])
def test_final_declaration_keeps_one_capability_across_every_retained_envelope(producers, monkeypatch, source, mixed):
    evidence = use_capability(monkeypatch, 6)
    _, final, _, _, _, sample = counters.finish_with_counter(producers)
    anchor, raw, drained = deepcopy(evidence['anchor']), deepcopy(final.events['terminal_raw_mark']), deepcopy(final.events['drain'])
    fence = deepcopy(final.events['after'])
    assert terminal_tail_ingest_mark(sample, anchor, fence, raw, drained)['atomic_hp_settlement_version'] == 6
    {'anchor': anchor, 'raw': raw, 'drained': drained}[source]['atomic_hp_settlement_version'] = mixed
    with pytest.raises(StreamGap, match='changed its atomic HP capability'):
        terminal_tail_ingest_mark(sample, anchor, fence, raw, drained)


@pytest.mark.parametrize('left,right', [(4, 5), (4, 6), (5, 4), (5, 6), (6, 4), (6, 5)])
def test_counter_reader_cannot_accept_mixed_capabilities_even_before_lifecycle_binding(left, right):
    sample, fence, raw, drained = counters.bound()
    raw['atomic_hp_settlement_version'], drained['atomic_hp_settlement_version'] = left, right
    with pytest.raises(ValueError, match='capability changed'):
        terminal_counter_resolution(sample, fence, raw, drained)


@pytest.mark.parametrize('field,value', [('native_generation', 8), ('native_stage_id', 'foreign-stage'), ('sequence', 2)])
def test_v6_wrong_source_or_stale_counter_preserves_only_the_valid_event_tail(producers, monkeypatch, field, value):
    use_capability(monkeypatch, 6)
    archive, _, runtime, _, calls, _ = counters.finish_with_counter(producers, lambda packet: packet.update({field: value}))
    assert archive['statistics']['atomic_hp_settlement_version'] == 6
    assert archive['metadata']['final_counter_status'] == 'unknown'
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage'] == 0
    assert archive['event_status'] == 'finished' and archive['metadata']['terminal_ack_status'] == 'confirmed'
    assert [call for call in calls if call[0] == 'ack'] == [('ack', 3)]


@pytest.mark.parametrize('mixed', [None, 4, 5])
def test_ordinary_second_zero_preserves_exact_capability_six_binding(producer, mixed):
    report = deepcopy(producer['valid']['second'])
    for name in ('mark', 'batch', 'terminal_mark'):
        report[name]['atomic_hp_settlement_version'] = 6
    for event in report['events']:
        if event['kind'] == 'atomic_hp_commit':
            event['proof']['atomic_hp_commit']['version'] = 6
    sample, batch, mark, _, _ = envelope(report, 2)
    observer = Observer()
    observer._committed_sequence = 2
    observer.configure(batch, report['events'])
    acquired = read_event_batch(observer, mark['sequence'], baseline=True)
    if mixed is not None:
        mark['atomic_hp_settlement_version'] = mixed
        with pytest.raises(StreamGap):
            verified_native_battle_start(sample, acquired, mark)
    else:
        point, records = verified_native_battle_start(sample, acquired, mark)
        assert point['version'] == 2 and point['sequence'] == 2
        assert [event['sequence'] for event in records] == [3, 4]
    assert observer._committed_sequence == 2


def test_v6_two_origins_keep_canonical_hp_evidence_through_history_and_replay(producer, tmp_path):
    upgraded = deepcopy(producer)
    for report in (upgraded['valid']['first'], upgraded['valid']['second']):
        for name in ('mark', 'batch', 'terminal_mark'):
            report[name]['atomic_hp_settlement_version'] = 6
        for event in report['events']:
            if event['kind'] == 'atomic_hp_commit':
                event['proof']['atomic_hp_commit']['version'] = 6
    run_ordinary_roundtrip(upgraded, tmp_path)
    persisted = BattleHistory(tmp_path).list_recent()
    assert len(persisted.records) == 2 and not persisted.diagnostics
    for record in persisted.records:
        assert record.statistics['atomic_hp_settlement_version'] == 6
        assert record.statistics['hp_settlement_basis'] == 'atomic_hp_v6_or_legacy_fallback'
        lane = record.statistics['rows']['char_owned_source']['settled_damage']
        assert lane['hp_evidence']['canonical_hits'] == 1


@pytest.mark.parametrize('mark_cap,drain_cap', [(6, 6), (6, 5), (5, 6), (6, 4), (4, 6), (6, 6.), (6, True)])
def test_an_existing_ordinary_capture_cannot_change_to_v6_without_hits(main_producer, mark_cap, drain_cap):
    report = main_producer['native_pc']['gravel']['adopted']
    _, observer, capture, _ = ordinary(report, 'native_pc')
    observer.sequence, observer.records = 0, []
    mark = observer.mark
    observer.mark = lambda: dict(mark(), atomic_hp_settlement_version=mark_cap)
    observer.quality['atomic_hp_settlement_version'] = drain_cap
    with pytest.raises(StreamGap, match='atomic HP'):
        capture.sample()
    assert observer.ack_calls == [0]


@pytest.mark.parametrize('before,after', [(old, 6) for old in range(1, 6)] + [(6, old) for old in range(1, 6)])
def test_multiplayer_capture_rejects_any_unanimous_capability_switch_to_or_from_six(before, after):
    meter = MultiplayerBattleStatistics()
    declaration = dict(partial_damage_version=8, atomic_hp_settlement_version=before)
    consume(meter, 0, quality=declaration)
    result = consume(meter, 1, quality=dict(declaration, atomic_hp_settlement_version=after))
    assert meter._closed and meter._sequence == 0
    assert 'atomic HP capability changed within a capture' in result['reasons']


def test_v6_publication_keeps_bounded_pages_and_rejects_premature_ack():
    script = r"""
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const filename=path.resolve('tests/native_pc_publication_journal_fixture.js');
const source=fs.readFileSync(filename,'utf8'),marker='atomic_hp_settlement_version:1';
if(source.split(marker).length!==2)throw Error('publication input point changed');
vm.runInThisContext('(function(require,__dirname){'+source.replace(marker,
 'atomic_hp_settlement_version:6')+'\n})',{filename})(require,path.dirname(filename));
"""
    result = subprocess.run(['node', '-e', script], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, encoding='utf-8', check=True, timeout=30)
    evidence = json.loads(result.stdout)
    assert evidence['checks'] >= 35 and evidence['live_reads'] == evidence['live_calls'] == 0
