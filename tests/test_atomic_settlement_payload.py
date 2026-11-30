"""Shadow evidence cannot change accepted statistical events or amounts."""
from copy import deepcopy

import pytest

from event_capture import LiveEventCapture, source_attribution_batch
from event_probe import event_processing_payload
from multiplayer_battle import MultiplayerBattleStatistics
from test_retained_partial_scope_prefix import acquired


@pytest.mark.parametrize('certificate', [None, {'verified': True}, {'provisional': True, 'verified': False}])
def test_legacy_dev_fields_cannot_break_real_world_and_player_streams(monkeypatch, certificate):
    source, sample, roster, evidence = acquired(monkeypatch, 'native_pc')
    drain = evidence['drain']
    record, = drain['events']
    legacy_payload = event_processing_payload(record)
    for hit in [record, evidence['partial_scope_prefix']['pages'][0]['batch']['events'][0]]:
        hit['atomic_settlement'] = deepcopy(certificate)
        hit['proof'] = {'atomic_settlement': deepcopy(certificate)}
    original = deepcopy(evidence)
    assert event_processing_payload(record) == legacy_payload
    cap = LiveEventCapture(source.collector, source.observer)
    cap.adapter.update(sample, roster, **source_attribution_batch(
        drain, 1, evidence['sequence'], sample=sample, mark=evidence['after']))
    cap.ingest(sample, roster, evidence['sequence'], drain,
               mark=evidence['after'], partial_prefix=evidence)
    assert cap.adapter.event_stream.sequence == 2
    assert cap.adapter.statistics.result()['enemy_damage']['by_uid'][record['target_uid']]['amount'] == 75
    mp = MultiplayerBattleStatistics()
    mp.consume(sample, roster, evidence['sequence'], drain, mark=evidence['after'], partial_prefix=evidence)
    assert mp.result()['players'][2]['observed_damage'] == 75
    assert evidence == original
