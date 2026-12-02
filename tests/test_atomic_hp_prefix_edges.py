"""Root-complete ACK boundaries, retained starts and existing replay receipts."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_hp_resolutions
from event_capture import LiveEventCapture, read_event_batch, source_attribution_batch
from event_probe import verified_partial_scope_prefix
from event_stream import StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_hp_interval_protocol import _prefix as interval_prefix
from test_atomic_hp_main_integration import producer, ordinary, quality
from test_atomic_hp_protocol import prefix
from test_atomic_hp_replay_protocol import replay_with_replaced_literal
from test_multiplayer_native_context import consume, context, member, stamp
from test_native_battle_start_prefix import fixture, Observer
from test_retained_partial_scope_prefix import acquired


@pytest.mark.parametrize('platform',['native_pc','mumu'])
def test_partial_accepted_raw_replays_do_not_need_the_root_again_or_change_hp(producer,platform):
    _,observer,capture,records=ordinary(producer[platform]['gravel']['adopted'],platform)
    capture.sample()
    hp=sum(m.hp for m in capture.adapter.statistics.settled.values())
    for old in (records[-1],next(e for e in records if e['kind']=='damage_settlement')):
        observer.records=[deepcopy(old)]
        capture.sample()
        assert sum(m.hp for m in capture.adapter.statistics.settled.values())==hp
    forged=deepcopy(records[-1]);forged['sequence']+=1
    observer.records=[forged];observer.sequence=forged['sequence']
    with pytest.raises(StreamGap):capture.sample()
    assert sum(m.hp for m in capture.adapter.statistics.settled.values())==hp
    assert observer.ack_calls[-1]==records[-1]['sequence']


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('accepted', [False, True])
def test_ordinary_v8_rejects_changed_control_receipt_before_reduction_or_ack(producer, platform, accepted):
    _, observer, capture, records = ordinary(producer[platform]['gravel']['adopted'], platform)
    changed = replay_with_replaced_literal(records[-1])
    if accepted:
        capture.sample()
        observer.records = [changed]
        reason = 'accepted raw replay changed'
    else:
        observer.records = [*records, changed]
        reason = 'conflicting replay'
    before = {key: (meter.hp, meter.hits) for key, meter in capture.adapter.statistics.settled.items()}
    acks = list(observer.ack_calls)
    with pytest.raises(StreamGap, match=reason):
        capture.sample()
    assert {key: (meter.hp, meter.hits) for key, meter in capture.adapter.statistics.settled.items()} == before
    assert observer.ack_calls == acks


@pytest.mark.parametrize('accepted', [False, True])
def test_player_v8_rejects_changed_hit_marker_before_reduction(producer, accepted):
    report = producer['native_pc']['gravel']['adopted']
    records = deepcopy(report['events'])
    identities = {e['source']: e['source_character_uid'] for e in records if e['kind'] == 'damage_settlement'}
    members = [member(3, uid=uid, cid=cid) for cid, uid in identities.items()]
    native = lambda when: dict(context(when, members=members), collection_mode='all')
    meter = MultiplayerBattleStatistics()
    declared = quality(report)
    consume(meter, 0, native=native(0), quality=declared)
    for record in records:
        record['native_autochess_scope'] = stamp(when=1, collection_mode='all')
    index = next(i for i, record in enumerate(records) if record['kind'] == 'damage_settlement')
    changed = replay_with_replaced_literal(records[index])
    if accepted:
        consume(meter, 1, records, native=native(1), quality=declared)
        replay = [changed]
        reason = 'accepted raw replay changed'
    else:
        replay = [*records[:index + 1], changed, *records[index + 1:]]
        reason = 'conflicting replay'
    before = [tuple((key, actor.hp, actor.hits) for key, actor in player.statistics.settled.items())
              for player in meter._players.values()]
    cursor = meter._sequence
    consume(meter, 1, replay, sequence=records[-1]['sequence'], native=native(1), quality=declared)
    assert 'atomic HP: ' + reason in meter.result()['reasons']
    assert [tuple((key, actor.hp, actor.hits) for key, actor in player.statistics.settled.items())
            for player in meter._players.values()] == before
    assert meter._sequence == cursor


@pytest.mark.parametrize('platform',['native_pc','mumu'])
def test_shadow_diagnostics_cannot_replace_a_missing_canonical_root(producer,platform):
    report=producer[platform]['gravel']['adopted']
    _,observer,capture,records=ordinary(report,platform)
    records.pop();observer.records=records;observer.sequence=records[-1]['sequence']
    observer.quality['hp_context']=deepcopy(report['batch']['hp_context'])
    assert observer.quality['hp_context']
    with pytest.raises(StreamGap):capture.sample()
    assert observer.ack_calls==[0] and not capture.adapter.statistics.settled


@pytest.mark.parametrize('platform',['native_pc','mumu'])
def test_a_future_commit_beyond_the_requested_watermark_cannot_supply_hp(producer,platform):
    report=producer[platform]['gravel']['adopted']
    _,observer,capture,records=ordinary(report,platform)
    observer.sequence=records[-2]['sequence']
    observer.read_through=lambda through:dict(observer.quality,**observer.binding(),events=deepcopy(records))
    with pytest.raises(StreamGap):capture.sample()
    assert observer.ack_calls==[0] and not capture.adapter.statistics.settled


@pytest.mark.parametrize('fault,reason', [
    ('missing_between_hit_and_commit', 'event sequence gap'),
    ('missing_after_commit', 'event sequence does not reach the bounded watermark'),
    ('reversed_clock', 'event batch clock is out of order'),
    ('outside_snapshot_clock', 'event record does not match the bounded watermark'),
])
def test_mumu_preflights_the_complete_v8_prefix_before_any_hp_entry(producer, fault, reason):
    report = producer['mumu']['gravel']['adopted']
    _, observer, capture, records = ordinary(report, 'mumu')
    commit = records[-1]
    assert commit['kind'] == 'atomic_hp_commit'
    if fault == 'missing_between_hit_and_commit':
        commit['sequence'] += 1
        observer.sequence = commit['sequence']
    elif fault == 'missing_after_commit':
        observer.sequence += 1
    else:
        # An unmarked control record can disrupt its surrounding prefix without
        # changing a valid hit/commit pair's references or clocks.
        frame, when = commit['frame'], commit['game_time']
        if fault == 'reversed_clock':
            frame, when = frame - 1, when - .01
        else:
            frame, when = frame + 1, when + .01
        observer.sequence += 1
        records.append(dict(sequence=observer.sequence, frame=frame, game_time=when,
                            source=None, kind='enemy_heal', amount=0))

    with pytest.raises(StreamGap, match=reason):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert observer.ack_calls == [0]


@pytest.mark.parametrize('bad_start',[False,True])
def test_retained_ordinary_zero_origin_validates_hp_receipts_before_starting(bad_start):
    sample,batch,mark,records,roster=fixture()
    hit=records[-1];hit['proof']={'atomic_hp_pending':{'version':1,'root_frame_id':1,'frame_id':1}}
    commit=deepcopy(prefix()[-1]);commit['sequence']=4
    body=commit['proof']['atomic_hp_commit']
    body['targets']=[dict(target_instance=hit['target_instance'],target_uid=hit['target_uid'],verified=True,
        hp_before=60000,hp_after=59920,total_hp_debit=80,total_hp_heal=0,total_maxhp_rebase=0,
        attributed_hp_debit=80,event_bound_hp_debit=80,unattributed_hp_debit=0,unbound_hp_debit=0)]
    body['frames']=[dict(frame_id=1,parent_frame_id=0,target_index=0,event_sequence=3,source='char_a',
        source_character_uid=301,target_uid='44',damage_type=1,hp_loss=80)]
    if bad_start:body['targets'][0]['hp_after']=59900
    records.append(commit)
    for envelope in (batch,mark):envelope.update(sequence=4,partial_damage_version=8,atomic_hp_settlement_version=1)
    batch=read_event_batch(Observer(batch,records),4,baseline=True)
    original=deepcopy(batch)
    capture=LiveEventCapture(None)
    capture.adapter.update(sample,roster,**source_attribution_batch(batch,4,4,sample=sample,mark=mark))
    if bad_start:
        with pytest.raises(StreamGap):capture.ingest(sample,roster,4,batch,mark=mark)
        assert not capture.adapter.statistics.settled and capture.baseline_sequence is None
    else:
        result=capture.ingest(sample,roster,4,batch,mark=mark)
        assert result['rows']['char_a']['settled_damage']['known_hp_damage']==80
        assert result['rows']['char_a']['settled_damage']['observed_hits']==1
        assert result['coverage_start']==0 and capture.adapter.event_stream.sequence==4
    assert batch==original


def test_player_preflight_rejects_future_commit_before_applying_any_player_hp(producer):
    report=producer['native_pc']['gravel']['adopted'];records=deepcopy(report['events'])
    identities={e['source']:e['source_character_uid'] for e in records if e['kind']=='damage_settlement'}
    native=lambda t:dict(context(t,members=[member(3,uid=uid,cid=cid) for cid,uid in identities.items()]),collection_mode='all')
    meter=MultiplayerBattleStatistics();q=quality(report)
    consume(meter,0,native=native(0),quality=q)
    for e in records:e['native_autochess_scope']=stamp(when=1,collection_mode='all')
    consume(meter,1,records,sequence=records[-2]['sequence'],native=native(1),quality=q)
    assert sum(m.hp for player in meter._players.values() for m in player.statistics.settled.values())==0
    assert meter._sequence==0


@pytest.mark.parametrize('entry_sequence', [0, 1], ids=['before-retained', 'at-retained'])
def test_retained_partial_prefix_bounds_interval_entry_for_world_and_players(monkeypatch, entry_sequence):
    source, sample, roster, evidence = acquired(monkeypatch)
    drain, mark = evidence['drain'], evidence['after']
    page, = evidence['partial_scope_prefix']['pages']
    first_hit, = drain['events']
    events, body, interval = interval_prefix()
    # The earlier hit is outside this scope's retained suffix.
    events.pop(0)
    body['frames'].pop(1)
    target = body['targets'][1]
    target.update(hp_before=8, total_hp_debit=8, attributed_hp_debit=8, event_bound_hp_debit=8)
    interval['entry_sequence'] = entry_sequence
    actor = dict(source=first_hit['source'], source_character_uid=first_hit['source_character_uid'])
    for event in events:
        event.update(frame=first_hit['frame'], game_time=first_hit['game_time'],
                     native_autochess_scope=deepcopy(first_hit['native_autochess_scope']))
        if event['kind'] == 'damage_settlement':
            event.update(actor)
    for frame in body['frames']:
        frame.update(actor)

    through = events[-1]['sequence']
    for envelope in (evidence['before'], mark, drain, page['batch']):
        envelope.update(partial_damage_version=8, atomic_hp_settlement_version=2)
    evidence['before']['sequence'] = mark['sequence'] = evidence['sequence'] = page['through'] = through
    drain['events'], page['batch']['events'] = events, deepcopy(events)
    retained = verified_partial_scope_prefix(sample, evidence, previous_sequence=1)
    assert retained['after'] == 1

    capture = LiveEventCapture(source.collector, source.observer)
    capture.adapter.update(sample, roster, **source_attribution_batch(drain, 1, through, sample=sample, mark=mark))
    meter = MultiplayerBattleStatistics()
    meter.consume(sample, roster, through, drain, mark=mark, partial_prefix=evidence)
    if entry_sequence == 0:
        with pytest.raises(StreamGap, match='interval entry precedes the fresh prefix'):
            capture.ingest(sample, roster, through, drain, mark=mark, partial_prefix=evidence)
        assert capture.baseline_sequence is None and not capture.adapter.statistics.settled
        assert meter._sequence is None and all(not player.statistics.settled for player in meter._players.values())
        assert 'atomic HP: interval entry precedes the fresh prefix' in meter.result()['reasons']
    else:
        result = capture.ingest(sample, roster, through, drain, mark=mark, partial_prefix=evidence)
        assert {uid: row['amount'] for uid, row in result['enemy_damage']['by_uid'].items()} == {'501': 8, '502': 5}
        assert capture.adapter.event_stream.sequence == meter._sequence == through
        player_ledgers = [actor['ledger'] for player in meter.result()['players'] for actor in player['actor_ledgers']]
        assert sum(lane['known_hp_damage'] for lane in player_ledgers) == 13
        assert sum(lane['observed_hits'] for lane in player_ledgers) == 2
    assert source.commits == [0, 1]


def test_healing_and_zero_unpublished_frames_are_not_added_as_damage(producer):
    healed=producer['allocation']['foreign_heal']
    # Root-close resolution requires a real producer commit; removing it must
    # fail the whole prefix rather than yield a partial HP allocation.
    with pytest.raises(ValueError,match='root commit'):
        atomic_hp_resolutions(healed['events'][:-1],8,3)
    assert atomic_hp_resolutions(healed['events'],8,3)=={1:5}
    target=healed['events'][-1]['proof']['atomic_hp_commit']['targets'][0]
    assert target['hp_before']==100 and target['hp_after']==102
    assert target['total_hp_heal']==7 and target['total_hp_debit']==5
    assert atomic_hp_resolutions(producer['allocation']['unpublished_zero']['events'],8,3)=={1:5}
    assert set(atomic_hp_resolutions(producer['allocation']['foreign']['events'],8,3).values())=={None}


def test_positive_owned_hp_without_any_hit_degrades_quality_instead_of_certifying_zero(producer):
    report=producer['allocation']['root_unpublished']
    assert report['events']==[] and report['quality']['unbound_hp_frames']==2
    assert report['batch']['enemy_damage_unknown'] is True
    assert report['batch']['damage_settlement_unlocalized_unknown'] is True
    assert report['batch']['error'] is None


def test_crossed_or_unclosed_root_fails_source_instead_of_emitting_a_successful_control(producer):
    assert producer['badstack']['mark']['error']=='atomic HP root did not close its stack'
    assert producer['cross']['mark']['error']=='atomic HP root crossed its clock or scope'
    for name in ('badstack','cross'):
        assert not any(e['kind']=='atomic_hp_commit' for e in producer[name]['early']['events'])
