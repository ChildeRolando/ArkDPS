"""Feed the same C8 hits through ordinary reads and the Destroy tail.

The arithmetic APK uses deliberately non-account IDs. Keep one negative case,
then supply the existing synthetic four-player table for projection only.
An offline responder repeats a mark at the same clock and can return an empty
baseline or an empty terminal revision. It never synthesizes payment events.
"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from battle_history import BattleRecord
from event_observer import FridaEventObserver, ObserverStatus
from test_android_autochess_acquisition import AndroidAutoChessBattle
from test_mumu_async_worker_recorded import recorded
from test_multiplayer_native_context import PLAYERS


def replay(name, trial, *, terminal, valid_players=True, change_endpoint=False, phase=4):
    run = recorded(name)
    row = run['trials'][trial]
    wire = [msg['result'] for msg in row['wire'] if not msg['result'].get('retry')]
    original_events = deepcopy(wire[14]['events'])
    if valid_players:
        for msg in wire:
            for envelope in (msg, msg.get('terminal_boundary') or {}):
                context = envelope.get('native_autochess_context')
                if context:
                    assert [p['uid'] for p in context['players']] in (
                        ['account-1', 'account-2', 'account-3', 'account-4'], [p['uid'] for p in PLAYERS])
                    context['players'] = deepcopy(PLAYERS)
    if change_endpoint:
        wire[17]['terminal_boundary']['native_autochess_context']['players'][0]['uid'] = '920000001'
    assert wire[14]['events'] == wire[17]['events'] == original_events
    battle = AndroidAutoChessBattle()
    battle.core = SimpleNamespace(mc=battle.process)
    battle._check_process_identity = lambda: None
    battle.process.process_instance = tuple(run['process_instance'])
    battle.process.pid = run['pid']
    battle.roots = dict(zip(battle.roots, (int(p, 16) for p in row['guard']['roots'])))
    battle.frame, battle.when = row['guard']['frame'], int(row['guard']['fixed']) / (1 << 32)
    owner = battle.observer = FridaEventObserver(battle, 'offline')
    owner._hello = row['hello']
    owner._configuration = dict(pid=run['pid'], writer=row['hello']['native_writer_sha256'])
    owner.set_event_queue_memory_mib(512)
    owner._admit_worker()
    owner.status = ObserverStatus.READY
    owner.session = SimpleNamespace(is_detached=False)
    owner.script = SimpleNamespace(is_destroyed=False)
    ending = False
    end_wire = iter(row['wire'][16:])

    def read(op, *, timeout=None, **args):
        if ending:
            entry = next(end_wire)
            assert (entry['op'], entry['arguments']) == (op, args)
            if op == 'ack':
                battle.commits.append(args['sequence'])
            return deepcopy(entry['result'])
        if op == 'mark':
            return deepcopy(wire[clock])
        if op == 'read':
            batch = deepcopy(wire[page])
            assert args['through'] == batch['through']
            assert args['publication_token'] == batch['native_publication']['token']
            if args.get('baseline') or args['after'] == args['through']:
                assert args['after'] == args['through'] in (3, 7)
                batch.update(events=[], hp_context=[], after=args['through'])
            else:
                assert args['after'] == batch['after']
            return batch
        if op == 'ack':
            assert args['sequence'] == wire[ack]['acknowledged']
            battle.commits.append(args['sequence'])
            return deepcopy(wire[ack])
        raise AssertionError(op)

    owner._post_request = read
    sessions = battle.runtime.sessions
    stages = [(2, 3, 4), (5, 6, 7), (8, 9, 10)]
    if not terminal:
        stages.append((12, 14, 19))
    for clock, page, ack in stages:
        observation = battle.poll()
        if not valid_players:
            assert observation.kind == 'preparing' and observation.sample['autochess_scope_unverified']
            assert not battle.commits and sessions.multiplayer is None
            return
        assert sessions.event_status == 'recording', sessions.event_error
        assert sessions.adapter.event_stream.baseline_sequence == 3
    if terminal:
        if phase != 4:
            # The last physical sample has moved to settlement. The original
            # queued hits, including those in Destroy, keep their combat scopes.
            for msg in wire[8:]:
                for envelope in (msg, msg.get('terminal_boundary') or {}):
                    context = envelope.get('native_autochess_context')
                    if context:
                        context.update(phase=phase, scope_key=context['scope_key'].rsplit(':', 1)[0] + ':1')
        battle.state = 3
        assert battle.poll().kind == 'terminal'
        assert sessions.capture.terminal_pending and battle.commits == [3, 5, 7]
        assert sessions.multiplayer.result()['players'][3]['observed_damage'] == 80
        battle.active = False
        ending = True
        assert battle.poll().kind == 'end'
        archive, = sessions.pop_archives()
        if change_endpoint:
            assert archive['event_status'] == 'gap'
            assert sessions.adapter.event_stream.sequence == 7 and battle.commits == [3, 5, 7]
            assert sessions.multiplayer.result()['players'][3]['observed_damage'] == 80
            return
        assert next(end_wire, None) is None and archive['event_status'] == 'finished'
        assert archive['metadata']['terminal_ack_status'] == 'confirmed'
        assert archive['metadata']['final_counter_status'] == 'unknown'
        saved = BattleRecord.from_archive(archive).to_dict()
        assert saved['last_sample']['multiplayer']['players'][3]['observed_damage'] == 240
    assert owner._committed_sequence == sessions.adapter.event_stream.sequence == 16
    assert battle.commits == [3, 5, 7, 16]
    result = sessions.multiplayer.result()
    assert result['collection_mode'] == 'local' and result['observed_player_sides'] == [4]
    assert result['settlement_quality_diagnostic']['unknown'] is True
    assert all(p['statistics'] is None for p in result['players'][:3])
    local = result['players'][3]
    assert local['observed_damage'] == 240 and local['damage'] is None and not local['coverage_complete']
    assert local['statistics']['hp_settlement_basis'] == 'atomic_hp_v8_ledger_only'
    actor, = [row for row in local['actor_ledgers'] if row['ledger']['observed_hits']]
    ledger = actor['ledger']
    assert actor['actor_uid'] == 104
    assert (ledger['observed_hits'], ledger['known_hp_damage'], ledger['known_shield_damage']) == (6, 220, 20)
    return ledger


@pytest.mark.parametrize('name,trial', [('12', 0), ('12', 3), ('15', 0), ('15', 3)])
def test_same_observed_hits_reach_the_player_ledger_once_at_either_cut(name, trial):
    assert replay(name, trial, terminal=True) == replay(name, trial, terminal=False)


def test_unbound_fixture_accounts_cannot_create_a_player_ledger():
    replay('15', 0, terminal=False, valid_players=False)


def test_changed_terminal_player_identity_cannot_advance_the_prefix():
    replay('12', 0, terminal=True, change_endpoint=True)


@pytest.mark.parametrize('name,trial', [('12', 0), ('12', 3), ('15', 0), ('15', 3)])
@pytest.mark.parametrize('phase', [7, 8])
def test_completion_phase_cannot_replace_combat_during_deferred_close(name, trial, phase):
    assert replay(name, trial, terminal=True, phase=phase) == replay(name, trial, terminal=False)
