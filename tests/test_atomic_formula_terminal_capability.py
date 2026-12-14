"""Capability five keeps the owned fresh-counter, final ACK and history chain."""
from copy import deepcopy
from dataclasses import asdict
import json

import pytest

from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_probe import StreamGap, terminal_tail_ingest_mark
import test_terminal_counters as counters
from test_terminal_counters import producers


def use_capability(monkeypatch, capability, mismatch_operation=None):
    owned = counters.owned_battle
    evidence = {}

    def build(*, atomic_hp_version):
        result = owned(atomic_hp_version=capability)
        _, runtime, observer, _, _, closed = result
        request = observer._pipe.request

        def altered(operation, **arguments):
            if closed[0] and 'anchor' not in evidence:
                evidence['anchor'] = deepcopy(runtime.sessions._last_event_mark)
            response = request(operation, **arguments)
            if closed[0] and operation == mismatch_operation:
                response['atomic_hp_settlement_version'] = 4 if capability == 5 else 5
            return response

        observer._pipe.request = altered
        return result

    monkeypatch.setattr(counters, 'owned_battle', build)
    return evidence


def test_v5_owned_fresh_counter_revises_final_stats_and_roundtrips_exactly(producers, tmp_path, monkeypatch):
    use_capability(monkeypatch, 5)
    archive, final, runtime, observations, calls, old_sample = counters.finish_with_counter(producers)
    assert old_sample['rows'][0]['damage'] == 0
    assert runtime.sessions.latest_sample == old_sample
    assert archive['statistics']['rows']['a']['damage'] == 55
    assert runtime.sessions.adapter.statistics.sources['a']['values'] == dict(damage=55, healing=7)
    assert archive['statistics']['atomic_hp_settlement_version'] == 5
    assert archive['statistics']['hp_settlement_basis'] == 'atomic_hp_v5_or_legacy_fallback'
    assert archive['metadata']['final_counter_status'] == 'verified_at_final_watermark'
    assert archive['metadata']['native_counter_watermark']['sequence'] == 3
    assert archive['metadata']['terminal_counter_source'] == 'BattleController.Destroy.leave'
    assert archive['metadata']['terminal_ack_status'] == 'confirmed'
    assert archive['event_status'] == 'finished'
    assert [call for call in calls if call[0] == 'ack'] == [('ack', 3)]
    assert final.events['terminal_raw_mark']['atomic_hp_settlement_version'] == 5
    assert final.events['drain']['atomic_hp_settlement_version'] == 5
    for field in ('terminal_raw_mark', 'drain'):
        assert final.events[field]['terminal_boundary']['terminal_counter_snapshot']['rows'] == [counters.row()]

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
    assert replayed['metadata']['terminal_counter_source'] == 'BattleController.Destroy.leave'
    assert replayed['metadata']['terminal_ack_status'] == 'pending'


@pytest.mark.parametrize('capability', [4, 5])
@pytest.mark.parametrize('operation', ['mark', 'terminal_read'])
def test_mixed_v4_v5_terminal_envelopes_cannot_revise_or_ack(producers, monkeypatch, capability, operation):
    use_capability(monkeypatch, capability, operation)
    archive, _, runtime, _, calls, _ = counters.finish_with_counter(producers)
    assert archive['metadata']['final_counter_status'] == 'unknown'
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage'] == 0
    assert [call for call in calls if call[0] == 'ack'] == []
    assert archive['metadata'].get('terminal_ack_status') != 'confirmed'
    assert archive['event_status'] != 'finished'


@pytest.mark.parametrize('field,value', [('native_generation', 8), ('native_stage_id', 'foreign-stage'),
                                       ('sequence', 2)])
def test_v5_stale_or_foreign_counter_preserves_valid_tail_without_revising_totals(
        producers, monkeypatch, field, value):
    use_capability(monkeypatch, 5)
    archive, _, runtime, _, calls, _ = counters.finish_with_counter(
        producers, lambda packet: packet.update({field: value}))
    assert archive['statistics']['atomic_hp_settlement_version'] == 5
    assert archive['metadata']['final_counter_status'] == 'unknown'
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage'] == 0
    assert archive['event_status'] == 'finished'
    assert archive['metadata']['terminal_ack_status'] == 'confirmed'
    assert [call for call in calls if call[0] == 'ack'] == [('ack', 3)]
    assert 'terminal_counter_error' in archive['metadata']


@pytest.mark.parametrize('source', ['anchor', 'raw', 'drained'])
def test_v5_final_declaration_requires_the_same_accepted_capability(producers, monkeypatch, source):
    evidence = use_capability(monkeypatch, 5)
    _, final, runtime, _, _, sample = counters.finish_with_counter(producers)
    anchor = deepcopy(evidence['anchor'])
    raw, drained = deepcopy(final.events['terminal_raw_mark']), deepcopy(final.events['drain'])
    fence = deepcopy(final.events['after'])
    assert terminal_tail_ingest_mark(sample, anchor, fence, raw, drained)['atomic_hp_settlement_version'] == 5
    {'anchor': anchor, 'raw': raw, 'drained': drained}[source]['atomic_hp_settlement_version'] = 4
    with pytest.raises(StreamGap, match='changed its atomic HP capability'):
        terminal_tail_ingest_mark(sample, anchor, fence, raw, drained)
