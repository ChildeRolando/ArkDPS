"""MuMu ordinary-stage cumulative samples may cross game frames with a proof.

The guarded snapshot itself stays on one frame. An event callback during the
surrounding mark bracket is admitted only by its exact frame relative to that
snapshot: earlier callbacks are baseline, later callbacks stay queued for a
later cumulative sample, and a same-frame callback remains ambiguous.
"""
from copy import deepcopy

import pytest

from battle_lifecycle import (BattleRuntime, _event_barrier, _ordinary_event_window_ready,
                              _read_ordinary_event_window, _verify_ordinary_event_window)
from event_capture import CaptureRetry
from event_probe import BarrierBusy, MUMU_CONTRACT, StreamGap
from roster import CharacterEntry, RosterSnapshot
from test_android_autochess_acquisition import AndroidAutoChessBattle


CID = 'char_367_swllow'


class OrdinaryAndroidBattle(AndroidAutoChessBattle):
    stage = 'Activities/ACT3D0/level_act3d0_08'

    def __init__(self):
        super().__init__()
        self.cid = CID
        self.damage = 0
        self.window = None
        self.snapshot_seen = False
        self.epoch = 1
        self.observer.read_event_window = self.read_event_window

    def mark(self):
        if self.snapshot_seen and self.window is not None:
            window, self.window = self.window, None
            self.snapshot_seen = False
            self.frame, self.when = window['after_frame'], window['after_when']
            if window.get('event') is not None:
                self.events.append(window['event'])
                self.epoch += 1
        payload = super().mark()
        payload.pop('native_autochess_context', None)
        payload.update(epoch=self.epoch, damage_settlement_scope=1)
        return payload

    def read(self):
        result = super().read()
        total = self.damage
        result.update(rows=[dict(id=self.cid, name=self.cid, damage=total, healing=0,
                                 physical=total, arts=0, true=0, elemental=0, raw_output=total)],
                      global_total=total, sum_damage=total)
        return result

    def read_roster(self):
        entry = CharacterEntry(self.cid, 101, False, False, None, None, 1)
        return RosterSnapshot(self.frame, (entry,), frozenset({101}), True, 1)

    def read_snapshot_pair(self):
        if self.window is not None and self.window.get('snapshot_frame') is not None:
            window = self.window
            self.frame, self.when = window['snapshot_frame'], window['snapshot_when']
            if window.get('during_event') is not None:
                self.events.append(window['during_event'])
                self.epoch += 1
        result, roster = self.read(), self.read_roster()
        if roster.frame != result['frame']:
            raise AssertionError('fixture snapshot and roster must share one frame')
        self.snapshot_seen = True
        return result, roster

    def read_event_window(self, after, through):
        return dict(self.mark(), events=deepcopy(
            [event for event in self.events if after < event['sequence'] <= through]))

    def cross(self, *, after_frame, after_when, event=None, snapshot_frame=None,
              snapshot_when=None, during_event=None):
        self.window = dict(after_frame=after_frame, after_when=after_when, event=event,
                           snapshot_frame=snapshot_frame, snapshot_when=snapshot_when,
                           during_event=during_event)

    @staticmethod
    def event(sequence, frame, when, amount, *, kind='damage'):
        return dict(sequence=sequence, frame=frame, game_time=when, source=CID, kind=kind,
                    amount=amount, target='enemy_1', target_uid=str(sequence),
                    target_instance=f'target-{sequence}', damage_type=1, shield_absorbed=0)

    def new_observer(self):
        return self.observer


def mid_battle_fixture():
    battle = OrdinaryAndroidBattle()
    battle.damage = 100
    battle.events = [OrdinaryAndroidBattle.event(1, 400, 400 / 30, 100)]
    battle.frame, battle.when = 425, 425 / 30
    return battle


def test_mid_battle_first_baseline_accepts_crossed_frame_and_defers_later_event():
    battle = mid_battle_fixture()
    battle.cross(after_frame=428, after_when=428 / 30,
                 event=OrdinaryAndroidBattle.event(2, 428, 428 / 30, 30))
    observation = battle.poll()
    assert observation.kind == 'sample'
    events = observation.events
    assert events['before']['frame'] == 425 and events['after']['frame'] == 428
    assert events['before']['sequence'] == 1 and events['after']['sequence'] == 2
    assert events['sequence'] == 1
    assert events['ordinary_event_window'] == {
        'version': 1, 'events': [[2, 428, 428 / 30]]}
    assert events['drain']['events'] == [OrdinaryAndroidBattle.event(1, 400, 400 / 30, 100)]
    assert battle.commits == [1]
    sample = battle.runtime.display_sample()
    assert sample['event_status'] == 'recording'
    assert sample['event_watermark'] == {'sequence': 1, 'frame': 425, 'game_time': 425 / 30}
    assert sample['statistics']['rows'][CID]['damage'] == 100
    assert sample.get('native_counter_scope') is None

    # The later callback was not deleted: its cumulative counter arrives with
    # the next guarded snapshot and it is ingested exactly once from the queue.
    battle.damage = 130
    battle.frame, battle.when = 430, 430 / 30
    battle.cross(after_frame=433, after_when=433 / 30)
    second = battle.poll()
    assert second.kind == 'sample'
    assert second.events['ordinary_event_window'] == {'version': 1, 'events': []}
    assert second.events['sequence'] == 2
    assert second.events['drain']['events'] == [OrdinaryAndroidBattle.event(2, 428, 428 / 30, 30)]
    assert battle.commits == [1, 2]
    sample = battle.runtime.display_sample()
    assert sample['statistics']['rows'][CID]['damage'] == 130
    assert sample['event_watermark'] == {'sequence': 2, 'frame': 430, 'game_time': 430 / 30}


def test_same_frame_callback_is_ambiguous_and_never_admitted():
    battle = mid_battle_fixture()
    before = dict(frame=425, game_time=425 / 30, sequence=1, epoch=1, active=0,
                  damage_settlement_scope=1)
    after = dict(frame=428, game_time=428 / 30, sequence=2, epoch=2, active=0,
                 damage_settlement_scope=1)
    sample = dict(battle.read(), battle_metadata=battle.metadata())
    battle.events.append(OrdinaryAndroidBattle.event(2, 425, 425 / 30, 30))
    with pytest.raises(BarrierBusy, match='snapshot frame'):
        _read_ordinary_event_window(battle, before, sample, after)


def test_bracket_event_before_snapshot_frame_advances_baseline():
    battle = OrdinaryAndroidBattle()
    battle.damage = 160
    battle.frame, battle.when = 425, 425 / 30
    battle.events = [OrdinaryAndroidBattle.event(1, 400, 400 / 30, 100)]
    battle.cross(snapshot_frame=428, snapshot_when=428 / 30,
                 during_event=OrdinaryAndroidBattle.event(2, 426, 426 / 30, 60),
                 after_frame=430, after_when=430 / 30)
    observation = battle.poll()
    assert observation.kind == 'sample'
    events = observation.events
    assert events['before']['frame'] == 425 and events['before']['sequence'] == 1
    assert observation.sample['frame'] == 428 and observation.sample['game_time'] == 428 / 30
    assert events['after']['frame'] == 430 and events['after']['sequence'] == 2
    # The callback ran in frame 426, earlier than the guarded snapshot frame
    # 428, so it belongs to the new baseline and is never replayed as damage.
    assert events['ordinary_event_window'] == {'version': 1, 'events': [[2, 426, 426 / 30]]}
    assert events['sequence'] == 2
    assert battle.commits == [2]
    sample = battle.runtime.display_sample()
    assert sample['statistics']['rows'][CID]['damage'] == 160
    assert sample['event_watermark'] == {'sequence': 2, 'frame': 428, 'game_time': 428 / 30}


def test_altering_recorded_window_proof_is_rejected():
    battle = mid_battle_fixture()
    battle.cross(after_frame=428, after_when=428 / 30,
                 event=OrdinaryAndroidBattle.event(2, 428, 428 / 30, 30))
    observation = battle.poll()
    proof = deepcopy(observation.events['ordinary_event_window'])
    proof['events'][0][1] = 425  # snapshot frame callback contradicts the guard
    with pytest.raises(StreamGap, match='snapshot-frame'):
        _event_barrier(observation.events['before'], observation.sample,
                       observation.events['after'], contract=MUMU_CONTRACT,
                       evidence_window=proof)
    proof = deepcopy(observation.events['ordinary_event_window'])
    proof['events'].clear()
    with pytest.raises(StreamGap, match='length'):
        _event_barrier(observation.events['before'], observation.sample,
                       observation.events['after'], contract=MUMU_CONTRACT,
                       evidence_window=proof)


def test_verified_window_cannot_rewind_an_established_watermark():
    battle = mid_battle_fixture()
    battle.cross(after_frame=428, after_when=428 / 30,
                 event=OrdinaryAndroidBattle.event(2, 428, 428 / 30, 30))
    observation = battle.poll()
    with pytest.raises(StreamGap, match='regressed'):
        _verify_ordinary_event_window(
            observation.events['before'], observation.sample, observation.events['after'],
            observation.events['ordinary_event_window'], minimum_sequence=2)
