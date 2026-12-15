"""Offline synthetic tests for the pinned two-round damage audit."""
import copy
import json
import hashlib
import struct
import unittest

import pytest

from acceptance.local_runtime import sk5_data_audit as audit
from acceptance import prepare_ark41 as preparation
from damage_settlement import DamageSettlement
from event_probe import assemble_probe_source, native_pc_event_source
from native_pc.probe_native_pc import PC_2801_BUILD_ID, PC_2801_FILES


LOADED = "录像回放已装载：scenario.json，2 个操作，seed=20261203，普通关卡"


def probe_fixture(pin, directory=None, monkeypatch=None):
    """Two distinct tiny, inert packages with the same version label."""
    files = {
        'event_probe_native_pc.js': (b'// ArkDPS event probe adapter v1; loaded with event_probe_runtime.js.\r\n'
                                     + b'// ' + pin['head'].encode()),
        'event_probe_runtime.js': b'// runtime\r\n',
        'event_probe_store.js': b'// store\n',
        'event_probe_autochess.js': b'// context\r',
    }
    if directory is not None:
        package = directory / 'coexistence/candidate/ArkDPS'
        (package / 'collector').mkdir(parents=True)
        (package / 'metadata').mkdir()
        for name, raw in files.items():
            (package / 'collector' / name).write_bytes(raw)
        manifest = json.dumps(dict(head=pin['head'], files={
            'collector/' + name: audit.digest(raw) for name, raw in files.items()})).encode()
        (package / 'metadata/release.json').write_bytes(manifest)
        layout = preparation._ARCHIVED_LAYOUTS[pin['head']]
        monkeypatch.setitem(preparation._ARCHIVED_LAYOUTS, pin['head'], (audit.digest(manifest), *layout[1:]))
    assembled = assemble_probe_source('native_pc', read_file=lambda path: files[path.name])
    submitted = native_pc_event_source(assembled.source, PC_2801_BUILD_ID)
    return dict(assembled.audit(), provider='arkdps-native-hooks', protocol=1, frida_required=False,
                experimental=False, live_acceptance='not_verified_for_this_run',
                submitted_sha256=audit.digest(submitted.encode()),
                dll_sha256=pin['members_sha256'][audit.PRODUCTION_DLL])


def connection_fixture(root):
    build = dict(known_build=True, amd64=True, source_build=PC_2801_BUILD_ID,
                 files=[dict(file=k, sha256=v, sha256_matches=True) for k, v in PC_2801_FILES.items()])
    return dict(status='ready_unique', platform='native_pc', connection_ok=True, error='', code=None,
                process_pid=root['pid'], process_created_filetime=root['birth_filetime'],
                version_actual=PC_2801_BUILD_ID, version_expected=PC_2801_BUILD_ID, version_status='compatible',
                native_game_root='D:/Game/', details=dict(build=build, fixed_module_bytes_match=True))


def first_read(index, sequence):
    """A synthetic guarded physical read; only battle one has a producer origin."""
    from test_native_battle_start_prefix import fixture as prefix_fixture

    sample, _, mark, _, _ = prefix_fixture()
    guard = sample['native_window_guard']
    guard.update(battle_serial=index, process_instance_before=[2, audit.EPOCH + 10_000_000],
                 process_instance_after=[2, audit.EPOCH + 10_000_000])
    roots = [int(value, 16) for value in mark['native_identity'].values()]
    identity = hashlib.sha256(struct.pack('<6Q', *roots, index)).hexdigest()
    native = f'2:{audit.EPOCH + 10_000_000}:{identity}'
    sample.update(native_session=native, battle_identity=[identity], frame=1, game_time=1/32)
    sample['battle_metadata']['stage_id'] = audit.LEVEL
    for stamp in (guard['before'], guard['after']):
        stamp.update(frame=1, native_fixed_time=str(1 << 27), stage_id=audit.LEVEL)
    mark.update(native_session=native, native_process_pid=2, native_generation=index,
                native_stage_id=audit.LEVEL, sequence=sequence, frame=1, game_time=1/32,
                native_frame=1, native_fixed_time=str(1 << 27))
    mark['initial_boundary'].update(native_process_pid=2, native_generation=index,
                                    native_stage_id=audit.LEVEL)
    if index != 1:
        mark.pop('initial_boundary')
    return sample, mark


def record(index, doubles=False, *, epoch=0):
    """Build one deterministic session with a possible second hit after the first poll."""
    name = f"case:{index}"
    native = first_read(index, 0)[0]['native_session']
    uid, instance = 10 + index, 20 + index
    actor = dict(source=audit.ACTOR, source_character_uid=uid, source_instance_uid=instance)
    events = [dict(kind="enemy_enter", target="foe", target_instance=str(i), hp_after=3700,
                   frame=frame) for i, frame in enumerate([123, 424, 455])]
    birth = dict(version=1, state="born", frame=488, data_uid=uid, instance_uid=instance,
                 game_time=488/32, fixed=str(488 << 27))
    events.append(dict(kind="character_born", frame=488, actor_lifecycle=birth, **actor))
    count = 1 + int(doubles)
    for i in range(count):
        frame, hp = 769 + 35*i, 3700 - 153*i
        callback = dict(version=1, method="Unit.OnTakeDamage", returned=True, source=audit.ACTOR,
                        source_character_uid=uid, target_uid="0", hp_before=hp, frame=frame, game_time=frame/32)
        proof = dict(settlement_wire_version=2, method="Entity.ApplyModifier", type=1, target=0,
                     evidence_method="Unit.OnTakeDamage+Entity.ApplyModifier", target_callback_checkpoint=callback,
                     native_modifier_observation=dict(version=1, method="Entity.ApplyModifier", amount=153))
        events.append(dict(kind="damage_settlement", frame=frame, settlement_complete=True, proof=proof,
                           target="foe", target_uid="0", target_instance="address", hp_before=hp,
                           hp_after=hp-153, real_delta=-153, amount=153, nominal_amount=153, shield_absorbed=0,
                           damage_type=1, target_type=0, cancel_reason=0, killed=False,
                           mitigation_before=653, mitigation_after=153, **actor))
    timeline = dict(damage_hits=[dict(actor=audit.ACTOR, frame=769, value=153, actor_uid=instance,
                                     target="foe", target_uid=0)])
    second = epoch + index * 10
    base = dict(ok=True, battle=1, phase="replay", stage_input="wk_armor_5", stage=audit.LEVEL, result=LOADED)
    replay = dict(active="1", file="scenario.json", total="2")
    damage = dict(started="1", partial="0", overrun="0", battle=str(index), actual="153", events="1")
    hit = dict(round=index, session=name, battle_id=name, native_session=native, started_ns=second*10**9,
               frame=770, start_status=dict(base, frame=1, mtime_ns=(second+1)*10**9,
                                            replay=dict(replay, operations="0", next="0", frame="0")),
               hit_status=dict(base, frame=772, mtime_ns=(second+3)*10**9, damage=dict(damage, ended="0"),
                               replay=dict(replay, operations="1", next="1", frame="771")))
    frame = 772 if count == 1 else 805
    end = dict(ok=True, phase="ended", result="已离开本地战斗，返回 home", playing="0",
               battle=1, stage=audit.LEVEL, state="3", paused="0", stage_input="", stage_cleared=True,
               replay={"active": "0", "file": ""}, frame=frame, mtime_ns=(second+5)*10**9, home_sync_s=second+6,
               damage=dict(damage, actual=str(153*count), events=str(count), ended="1"))
    leave = dict(round=index, session=name, battle_id=name, hit_frame=770, issued_ns=(second+4)*10**9, status=end)
    return hit, leave, timeline, events


def bind_physical_read(observation):
    """Record independent lifecycle, roster and sampling request evidence."""
    sample = observation['sample']
    observation['lifecycle'] = dict(battle=sample['battle_identity'][:], state=sample['state'],
                                    metadata=copy.deepcopy(sample['battle_metadata']), ready=True, transiting=False)
    uid = 10 + observation['generation']
    actor = dict(cid=audit.ACTOR, unique_id=uid, is_token=False, is_predefined=False,
                 host_key=None, host_uid=None, player_side=0)
    eagle = dict(cid='token_10057_svash2_eagle3', unique_id=uid + 100, is_token=True,
                 is_predefined=False, host_key=audit.ACTOR, host_uid=uid, player_side=0)
    observation['roster'] = dict(frame=sample['frame'], entries=[actor, eagle], local_player_side=0,
                                 present_known=True, present_unique_ids=[uid] if sample['frame'] >= 488 else [])
    events = observation['events']
    if events is None:
        return
    for side in ('before', 'after', 'drain'):
        events[side].update(skill_ready=True, enemy_entry_unknown=False, source_character_uid_ready=True,
                            mitigation_diagnostics=dict(no_event_ready=True, factory_ready=True),
                            engagement_unknown_sources=[],
                            damage_settlement_unlocalized_unknown=False, unknown_sources=[],
                            damage_settlement_failure_samples_version=1, damage_settlement_failure_samples=[],
                            damage_settlement_source_issues=[],
                            damage_settlement_first_issue=None)
    for side, serial in (('before', 2 * observation['sequence'] - 1), ('after', 2 * observation['sequence'])):
        mark = events[side]
        mark['native_sample_request'] = str(serial)
        mark['native_publication'] = dict(
            version=1, kind='sampling_checkpoint', closed_ticket='10', token=f'10:{serial}',
            activity_begin='10', activity_end='10', sequence=mark['sequence'], epoch=mark['epoch'],
            sampling_serial=str(serial), sample_request=str(serial))
    events['drain']['native_publication'] = events['after']['native_publication'].copy()


def set_settlement(stats, count):
    """Build the v7 copies from the scheduled hits, independent of journal mutations."""
    meter = DamageSettlement()
    for frame in (769, 804)[:count]:
        meter.hit(frame/32, 153, 0, 'physical', True, False, 153, 653, 153, overkill=0)
    now = stats['game_time']
    end = now if stats['ended'] else None
    settled = meter.result(0, now, now, stream_complete=True, live=not stats['ended'], include_overkill=True)
    # Journal and in-memory readbacks both contain JSON arrays for time windows.
    settled = json.loads(json.dumps(settled))
    stats.update(overkill_damage=0.0, overkill_coverage_complete=True,
                 overkill_coverage_start=0, overkill_coverage_end=end)
    before, after = (653.0*count, 153.0*count) if count else (None, None)
    rate = (1 - 153/653) * 100 if count else None
    stats['rows'][audit.ACTOR].update(
        settled_damage=settled, partial_damage=dict(settled, observed_shield_absorbed=None,
                                                     shield_observation_window=None),
        mitigation_before=before, mitigation_after=after, mitigation_rate=rate,
        observed_mitigation_before=before, observed_mitigation_after=after, observed_mitigation_rate=rate,
        mitigation_matched_hits=count, mitigation_unknown_reason=settled['mitigation_reason'],
        overkill_damage=0.0, overkill_damage_by_type={}, overkill_type_complete=True,
        overkill_coverage_complete=True, overkill_coverage_start=0, overkill_coverage_end=end,
        overkill_unknown_reason=None, recent_overkill_damage=None,
        shield_absorbed=0, shield_unknown=False, shield_coverage_start=0, event_coverage_end=end,
        engagement_damage=settled['engagement_damage'], active_damage=settled['active_damage'],
        skill_split_complete=bool(count), skill_split_effective_complete=bool(count),
        skill_damage=0.0 if count else None, skill_damage_effective=0.0 if count else None,
        observed_skill_damage=0.0 if count else None, observed_skill_damage_effective=0.0 if count else None,
        non_skill_damage=after, non_skill_damage_effective=after,
        observed_non_skill_damage=after, observed_non_skill_damage_effective=after)


def fixture(mutate=None, *, empty_read=False, connected_wall=None, epoch=0, native_first=False,
            bootstrap_wall=None, init_ready=None, second_wall=None, refresh_round=None, pin=None):
    """Use memory only. A complete source records both battles and two production readbacks."""
    root = dict(pid=2, birth_filetime=audit.EPOCH + 10_000_000, image='D:/game/Arknights.exe')
    control = dict(rounds=[], sandbox_leaves=[])
    archives = {}
    raw = bytearray()
    samples = lifecycle = sequence = 0
    identity = [root["pid"], root["birth_filetime"]]

    def emit(kind, wall, data):
        if mutate:
            mutate(kind, data)
        start = len(raw)
        # Supply exact decimal clock literals before collecting any byte offsets.
        raw.extend(f'{{"kind": "{kind}", "wall": {wall}, "data": {json.dumps(data)}}}\n'.encode())
        return start, len(raw)

    if pin is None:
        pin = preparation.NEXT_BATTLE_CANDIDATE if native_first else preparation.RC58_CANDIDATE
    if native_first:
        control.update(framework_load_order='after-arkpie')
    env = dict(platform='native_pc', version_status='compatible', game_client_version=PC_2801_BUILD_ID,
               game_client_expected=PC_2801_BUILD_ID)
    config = dict(head=pin['head'], stage='SK-5', platform='native_pc', native_pc_event_backend='native',
                  event_observation=True, require_events=True, started_at=epoch+2, native_game_root=r'D:\game',
                  baseline_poll_seconds=0.2, steady_poll_seconds=0.1, capture_seconds_after_baseline=300,
                  frida_remote=None, adb=None, serial=None,
                  log_header=dict(source='foreground_capture', environment=env))
    control['arkpie_ready'] = dict(copy.deepcopy(config), status='observer_ready', event_status='ready',
                                  event_error=None, pid=identity[0], process_instance=identity, game_version=PC_2801_BUILD_ID)
    emit("metadata", epoch+2, dict(config, log_header=dict(source='foreground_capture', environment={})))
    ready_wall = epoch+3 if connected_wall is None else connected_wall
    emit("connected", ready_wall, dict(pid=root['pid'], process_instance=identity,
                                       diagnostics=connection_fixture(root), environment=copy.deepcopy(env)))
    expected_probe = probe_fixture(pin)
    if init_ready is not None:
        emit('observer_game_init_ready', ready_wall, init_ready)
    emit('observer_ready', epoch+4 if native_first else ready_wall, dict(
        probe_source=expected_probe.copy(), enemy_entry_ready=True, source_character_uid_ready=True,
        mitigation_ready=True, mitigation_factory_ready=True, mitigation_no_event_ready=True,
        mitigation_diagnostics=dict(no_event_ready=True, factory_ready=True),
        skill_ready=True, skill_cast_state_ready=True, enemy_phase_ready=True,
        enemy_state_ready=True, enemy_max_hp_ready=True))
    if bootstrap_wall is not None:
        ready_wall = bootstrap_wall
    elif native_first:
        ready_wall = epoch+5
    emit('native_pc_bootstrap', ready_wall, dict(
        provider='arkdps-native-hooks', frida_required=False, status='ready', error=None, code=None,
        armed_filetime=identity[1]-1, watch_generation=1, material_generation=1,
        cancelled=False, ready_generation=1, active_observers=1, material_ready=True,
        expected_resident=True, thread_alive=True, pending_loader=False, recovery='automatic',
        lease=dict(pid=identity[0], created=identity[1], source_build=PC_2801_BUILD_ID),
        preparation=dict(prepared=True, claimed=True, closed=False, process_instance=identity.copy(),
                         source_build=PC_2801_BUILD_ID, source_sha256=expected_probe['submitted_sha256'],
                         dll_sha256=expected_probe['dll_sha256'], cleanup_errors={})))
    emit("lifecycle_header", ready_wall, dict(feed="case"))
    for n in (1, 2):
        hit, leave, timeline, events = record(n, doubles=(n == 2), epoch=epoch)
        if n == 1:
            first_timeline = timeline
        native, name = hit["native_session"], hit["battle_id"]
        if n == 2 and second_wall is not None:
            emit("native_hook_request_timing", second_wall, {})
        hit["boundary"] = dict(sessions=list(archives), battles=list(archives), offset=len(raw))
        control["rounds"].append(hit)
        control["sandbox_leaves"].append(leave)
        second = epoch + n * 10
        reads = [(1, [], 1)] + ([(116, [], 1.5)] if empty_read else [])
        final_frame = leave["status"]["frame"]
        reads += [(770, events[:5], 2), (final_frame, events[5:], 5)]
        if n == refresh_round:
            # A fresh physical read at the same terminal clock, without another drain.
            reads.append((final_frame, [], 6))
        total = 0
        for revision, (frame, batch, delay) in enumerate(reads, 1):
            lifecycle += 1
            samples += 1
            after = sequence
            for item in batch:
                sequence += 1
                item["sequence"] = sequence
                item["game_time"] = item["frame"] / 32
            sample, sample_mark = first_read(n, sequence)
            sample['battle_metadata']['source_build'] = PC_2801_BUILD_ID
            sample['native_window_guard']['source_build'] = sample_mark['source_build'] = PC_2801_BUILD_ID
            sample.update(frame=frame, game_time=frame/32)
            sample_mark.update(frame=frame, game_time=frame/32,
                               native_frame=frame, native_fixed_time=str(frame << 27))
            for stamp in (sample['native_window_guard']['before'], sample['native_window_guard']['after']):
                stamp.update(frame=frame, native_fixed_time=str(frame << 27))
            dr = dict(native_session=native, native_process_pid=2, native_generation=n,
                      native_stage_id=audit.LEVEL, retry=False, error=None, damage_unknown=False,
                      hp_context_dropped=0, damage_settlement_failure_samples_version=1,
                      damage_settlement_failure_samples=[],
                      damage_settlement_source_issues=[], damage_settlement_first_issue=None,
                      damage_settlement_unlocalized_unknown=False, unknown_sources=[], enemy_entry_ready=True,
                      enemy_entry_unknown=False, character_lifecycle_ready=True, source_character_uid_ready=True,
                      after=after, events=batch, frame=frame, through=sequence, sequence=sequence)
            wall = second + delay
            total += 153 * sum(e['kind'] == 'damage_settlement' for e in batch)
            sample['rows'][0].update(id=audit.ACTOR, damage=total, physical=total, arts=0, true=0, elemental=0)
            sample.update(session=name, observed_at=wall, global_total=total, sum_damage=total,
                          paused=False, read_ms=0.0, event_capability={'status': 'ready', 'error': None})
            observation = dict(feed="case", sequence=lifecycle, kind="sample", generation=n,
                               sample=sample, events=dict(drain=dr, sequence=sequence,
                                   before=copy.deepcopy(sample_mark), after=sample_mark))
            dr.update(copy.deepcopy(sample_mark))
            if revision == 1:
                if n == 1:
                    dr.update(native_battle_start_events=[], native_battle_start_events_complete=True,
                              native_battle_start_read_after=0, native_battle_start_read_through=0,
                              native_battle_start_committed_sequence=0)
            if n == refresh_round and frame == final_frame:
                observation['kind'] = 'terminal'
                sample['state'] = 3
                if delay == 6:
                    observation['events'] = None
            bind_physical_read(observation)
            # Keep the display copy independent of changes to the recorded physical read.
            final = copy.deepcopy(sample)
            emit("lifecycle_observation", wall, observation)
            mark = dict(sequence=sequence, frame=frame, game_time=frame/32, native_process_pid=2, native_generation=n,
                        native_session=native)
            count = total // 153
            row = dict(name="actor", damage=total, recent_damage=None, damage_by_type=dict(physical=total),
                       observed_damage=total, effective_damage=total,
                       counter_snapshot_complete=True, event_coverage_complete=True,
                       lifecycle_presence_complete=True, presence_complete=True)
            stats = dict(session=name, adapter_session=name, snapshot_revision=revision, game_time=frame/32,
                         ended=False, totals_complete=True, coverage_start=0, rows={audit.ACTOR: row})
            set_settlement(stats, count)
            final.update(native_rows=final['rows'],
                         rows=[dict(id=audit.ACTOR, name="actor", damage=total, physical=total, arts=None,
                                    true=None, elemental=None, dps=total / (frame/32), recent_dps=None,
                                    share=1.0 if total else 0)],
                         battle_id=name, statistics=copy.deepcopy(stats),
                         state=2, lifecycle_state="finalizing" if observation["kind"] == "terminal" else "playing",
                         event_watermark=mark, event_status="recording", event_error=None,
                         snapshot_revision=revision, statistics_complete=True)
            begin, end = emit("published", wall, final)
            if frame == 770:
                hit.update(publication=dict(offset=begin, end=end, wall=wall, observed_at=wall),
                           event_watermark=copy.deepcopy(mark), game_time=final['game_time'],
                           event_status=final['event_status'])
        stats = copy.deepcopy(stats)
        stats.update(ended=True, coverage_start=0, unknown_sources=[], unmapped_tokens=[], missing_fields=[],
                     mapping_conflicts=[], ambiguous_sources=[])
        set_settlement(stats, count)
        stats["rows"][audit.ACTOR]["lifecycle_terminal_complete"] = True
        metadata = dict(event_source_prefix_complete=True, stage_id=audit.LEVEL,
                        final_counter_status="verified_at_final_watermark", terminal_ack_status="confirmed",
                        terminal_pending=False, event_source_final_watermark=mark,
                        native_counter_watermark=dict(mark))
        arc = dict(metadata=metadata, statistics=stats, last_sample=copy.deepcopy(sample),
                   battle_id=name, generation=n, event_status="finished", event_error=None, reason="battle_absent")
        emit("archive_ready", second+7, arc)
        archives[name] = copy.deepcopy(arc)
        emit("history_saved", second+8, dict(battle_id=name, written=True, diagnostics=[]))
    emit("lifecycle_summary", epoch+29, dict(battle_id=name, state="ended", connection="disconnected",
        reason="capture_stopped", metadata=copy.deepcopy(metadata), statistics=copy.deepcopy(stats),
        event_status="finished", event_error=None))
    emit("coverage_closed", epoch+29, stats)
    emit("stopped", epoch+30, {})
    summary = dict(config, last_sample=final, final_statistics=stats, ended_at=epoch+30, samples=samples,
                   retries=0, process_instance=identity, game_version=PC_2801_BUILD_ID)
    return [bytes(raw), control, root, summary, archives, first_timeline, expected_probe, (epoch+32)*10**9]


@pytest.mark.parametrize('metadata,summary,valid', [
    ({'started_at': 2}, {'started_at': 2}, True),
    ({'started_at': 2}, {'started_at': 2.0}, True),
    ({'started_at': 2.0}, {'started_at': 2}, True),
    ({'started_at': 1.9999999}, {'started_at': 1.9999999}, True),
    ({'started_at': 2.0000001}, {'started_at': 2.0000001}, False),
    ({'started_at': 4}, {'started_at': 4}, False),
    ({'started_at': 2}, {'started_at': 2.0000001}, False),
    ({'started_at': 2.0000001}, {'started_at': 2}, False),
    ({}, {'started_at': 2}, False),
    ({'started_at': 2}, {}, False),
    ({}, {}, False),
    ({'started_at': None}, {'started_at': None}, False),
    ({'started_at': True}, {'started_at': True}, False),
    ({'started_at': 1}, {'started_at': True}, False),
    ({'started_at': True}, {'started_at': 1}, False),
    ({'started_at': '2'}, {'started_at': '2'}, False),
    ({'started_at': '2'}, {'started_at': 2}, False),
    ({'started_at': 2}, {'started_at': '2'}, False),
    ({'started_at': 2}, {'started_at': float('nan')}, False),
    ({'started_at': 2}, {'started_at': float('inf')}, False),
    ({'started_at': 2}, {'started_at': -float('inf')}, False),
    ({'started_at': float('nan')}, {'started_at': float('nan')}, False),
    ({'started_at': float('inf')}, {'started_at': float('inf')}, False),
    ({'started_at': -float('inf')}, {'started_at': -float('inf')}, False),
])
def test_journal_metadata_and_summary_require_one_numeric_capture_start(metadata, summary, valid):
    def alter(kind, data):
        if kind == 'metadata':
            data.pop('started_at')
            data.update(metadata)

    args = fixture(alter)
    args[3].pop('started_at')
    args[3].update(summary)
    args[1]['arkpie_ready']['started_at'] = summary.get('started_at')
    if valid:
        rows = audit.check_stream(*args)
        assert [row['damage'] for row in rows] == [153, 306]
        assert all(row['terminal_ack'] and row['archive_readback'] for row in rows)
    else:
        with pytest.raises(audit.Refused, match='capture_start_mismatch|invalid_number'):
            audit.check_stream(*args)


def test_metadata_cannot_follow_an_earlier_connection():
    args = fixture()
    first, second, tail = args[0].split(b'\n', 2)
    metadata, connected = json.loads(first), json.loads(second)
    metadata['wall'], connected['wall'] = connected['wall'], metadata['wall']
    metadata['data']['started_at'] = args[3]['started_at'] = 3
    args[0] = b'\n'.join((json.dumps(connected).encode(), json.dumps(metadata).encode(), tail))
    with pytest.raises(audit.Refused, match='journal_metadata_order'):
        audit.check_stream(*args)


@pytest.mark.parametrize('epoch,command_ns,wall,valid', [
    (0, 10_000_000_000, '10', True),
    (0, 10_000_000_000, '10.0000001', False),
    (1797285503, 1797285513833151100, '1797285513.8331511', True),
    (1797285503, 1797285513833151100, '1797285513.8331512', False),
    (1797285503, 1797285513833151100, '1797285513.8331513', False),
    (1797285332, 1797285342868435300, '1797285342.8684354', False),
])
def test_first_replay_boundary_must_include_an_on_time_connection(epoch, command_ns, wall, valid):
    args = fixture(connected_wall=wall, epoch=epoch)
    args[1]['rounds'][0]['started_ns'] = command_ns
    if valid:
        assert len(audit.check_stream(*args)) == 2
    else:
        with pytest.raises(audit.Refused, match='capture_after_command'):
            audit.check_stream(*args)


def test_first_replay_boundary_cannot_exclude_connection():
    args = fixture()
    args[1]['rounds'][0]['boundary']['offset'] = args[0].index(b'\n') + 1
    with pytest.raises(audit.Refused, match='connection_outside_boundary'):
        audit.check_stream(*args)


def second_replay_fixture(case, *, native_first=False):
    wall = {'equal': '1797285513.8331511', 'late_100ns': '1797285513.8331512',
            'late_200ns': '1797285513.8331513'}.get(case)
    args = fixture(native_first=native_first, epoch=1797285493, second_wall=wall)
    raw, controller = args[:2]
    first, second = controller['rounds']
    boundary = second['boundary']
    start = boundary['offset']
    if wall:
        second['started_ns'] = 1797285513833151100
    elif case == 'zero':
        boundary['offset'] = 0
    elif case == 'before_publication':
        boundary['offset'] = raw.index(b'\n', first['boundary']['offset']) + 1
    elif case == 'before_hit':
        boundary['offset'] = first['publication']['offset']
    elif case in ('sessions', 'battles'):
        boundary[case] = []
    elif case == 'foreign_scope':
        boundary.update(sessions=['foreign'], battles=['foreign'])
    elif case == 'inside_line':
        boundary['offset'] -= 1
    elif case == 'float_offset':
        boundary['offset'] = float(start)
    elif case == 'float_command':
        second['started_ns'] = float(second['started_ns'])
    elif case in ('includes_read', 'includes_equal_read', 'early_read'):
        end = raw.index(b'\n', start) + 1
        # Leave the later publication and its offsets unchanged. Even a first
        # read stamped exactly at command time cannot be in the frozen prefix.
        if case != 'includes_read':
            row = raw[start:end].replace(b'"wall": 1797285514', b'"wall": 1797285513')
            args[0] = raw[:start] + row + raw[end:]
        if case == 'early_read':
            second['started_ns'] += 100
        else:
            boundary['offset'] = end
    else:
        assert case == 'original'
    return args


@pytest.mark.parametrize('case,reason', [
    ('original', None), ('equal', None),
    ('zero', 'controller_boundary'), ('before_publication', 'controller_boundary'),
    ('before_hit', 'controller_boundary'), ('inside_line', 'controller_boundary'),
    ('sessions', 'controller_boundary'), ('battles', 'controller_boundary'),
    ('foreign_scope', 'controller_boundary'),
    ('float_offset', 'controller_boundary'), ('float_command', 'controller_boundary'),
    ('late_100ns', 'capture_after_command'), ('late_200ns', 'capture_after_command'),
    ('includes_read', 'stale_first_read'), ('includes_equal_read', 'stale_first_read'),
    ('early_read', 'stale_first_read'),
])
def test_second_replay_boundary(case, reason):
    args = second_replay_fixture(case)
    if reason is None:
        assert len(audit.check_stream(*args)) == 2
    else:
        with pytest.raises(audit.Refused, match=reason):
            audit.check_stream(*args)


OBSERVATION_CASES = [
    ('sample_early', 'stale_first_read'), ('both_early', 'stale_first_read'),
    ('equal', 'stale_publication'), ('after', None), ('rounded_after', None),
    ('rounded_conflict', 'sample_publication_mismatch'), ('missing_time', 'invalid_sample_time'),
    ('foreign_feed', 'observation_feed'), ('foreign_session', 'sample_session'),
    ('wrong_generation_session', 'sample_session'),
]


def observation_fixture(generation, case, *, native_first=False):
    """Change the first physical sample independently of its log time and publication."""
    command_ns = {'rounded_conflict': 1797285379182116600, 'rounded_after': 1797285551192122400}.get(
        case, 1797285379182116800)
    epoch = command_ns // 10**9 - generation * 10
    # Equal-width numeric slots keep all byte offsets intact. JSON floats would
    # collapse .1821167 and .1821168 before the audit even sees the journal.
    times = {
        'sample_early': ('1797285378.1821168',),
        'both_early': ('1797285379.1821167', '1797285379.1821167'),
        'equal': ('1797285379.1821168', '1797285379.1821168'),
        'after': ('1797285379.1821169', '1797285379.1821169'),
        'rounded_after': ('1797285551.1921225', '1797285551.1921225'),
        'rounded_conflict': ('1797285379.1821168', '1797285379.1821167'),
    }

    def alter(kind, data):
        if kind == 'lifecycle_observation' and data['generation'] == generation:
            sample = data['sample']
            if sample['frame'] != 1:
                return
            if case == 'foreign_feed':
                data['feed'] = 'else'
            elif case == 'foreign_session':
                sample['session'] = f'else:{generation}'
            elif case == 'wrong_generation_session':
                sample['session'] = f'case:{3-generation}'
            elif case == 'missing_time':
                del sample['observed_at']
            elif case in times:
                sample['observed_at'] = 111111111111111111
        if (kind == 'published' and data['session'] == f'case:{generation}' and data['frame'] == 1
                and len(times.get(case, ())) == 2):
            data['observed_at'] = 222222222222222222

    args = fixture(alter, epoch=epoch, native_first=native_first)
    hit = args[1]['rounds'][generation-1]
    hit['started_ns'] = command_ns
    if case in times:
        for slot, value in zip((b'111111111111111111', b'222222222222222222'), times[case]):
            assert args[0].count(slot) == 1 and len(value) == len(slot)
            args[0] = args[0].replace(slot, value.encode())
    return args


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case,reason', OBSERVATION_CASES)
def test_observation_binding(generation, case, reason):
    args = observation_fixture(generation, case)
    if reason:
        with pytest.raises(audit.Refused, match=reason):
            audit.check_stream(*args)
    else:
        assert len(audit.check_stream(*args)) == 2


@pytest.mark.parametrize('case,reason', [
    ('missing_header', 'observation_feed'), ('empty_header', 'observation_feed'),
    ('repeat_header', 'observation_feed'), ('handoff', 'observation_feed'),
    ('wrong_header', 'observation_feed'), ('wrong_battle', 'sample_session'),
    ('waiting', None), ('waiting_feed', 'observation_feed'),
    ('later_feed', 'observation_feed'), ('no_feed', 'observation_feed'),
    ('float_generation', 'drain_generation'), ('stale', 'stale_publication'),
    ('future', 'invalid_sample_time'), ('missing_publication', 'sample_publication_mismatch'),
    ('terminal', None), ('terminal_feed', 'observation_feed'), ('reversed', 'stale_publication'),
    ('terminal_missing', 'invalid_sample_read'), ('string_time', 'invalid_sample_time'),
    ('bool_time', 'invalid_sample_time'), ('publication_time', 'stale_publication'),
    ('terminal_time', 'sample_publication_mismatch'), ('terminal_session', 'sample_session'),
])
def test_observation_binding_through_terminal(case, reason):
    refresh = case.startswith('terminal')

    def alter(kind, data):
        if kind == 'lifecycle_header' and case == 'empty_header':
            data['feed'] = ''
        if kind == 'lifecycle_header' and case in ('wrong_header', 'wrong_battle'):
            data['feed'] = 'else'
        if kind == 'lifecycle_observation' and case == 'wrong_battle':
            data['feed'] = 'else'
            data['sample']['session'] = f'else:{data["generation"]}'
        if kind == 'published' and case == 'publication_time' and data['frame'] == 1:
            del data['observed_at']
        if kind == 'published' and case == 'reversed' and data['frame'] == 772:
            data['observed_at'] = 11
        if kind != 'lifecycle_observation' or data['sequence'] != (4 if refresh else 3):
            return
        if case in ('terminal_feed', 'later_feed'):
            data['feed'] = 'other'
        if case == 'no_feed':
            del data['feed']
        if case == 'float_generation':
            data['generation'] = 1.0
        if case == 'terminal_session':
            data['sample']['session'] = 'case:2'
        if case == 'terminal_missing':
            data['sample'] = None
        clocks = {'terminal_time': 15.9, 'stale': 9, 'future': 16, 'reversed': 11,
                  'string_time': '15', 'bool_time': True}
        if case in clocks:
            data['sample']['observed_at'] = clocks[case]

    args = fixture(alter, refresh_round=1 if refresh else None)
    if case == 'missing_header':
        args[0] = args[0].replace(b'lifecycle_header', b'concealed_header')
    if case in ('repeat_header', 'handoff'):
        end = args[1]['rounds'][0]['boundary']['offset']
        marker = 'event_capture_segment' if case == 'handoff' else 'lifecycle_header'
        extra = dict(kind=marker, wall=5, data=dict(feed='case'))
        args[0] = args[0][:end] + json.dumps(extra).encode() + b'\n' + args[0][end:]
    if case == 'missing_publication':
        args[0] = args[0].replace(b'"published"', b'"concealed"', 1)
    if case in ('waiting', 'waiting_feed'):
        lines = args[0].splitlines(keepends=True)
        idle = dict(kind='waiting', feed='case' if case == 'waiting' else 'else', sequence=7, generation=2)
        lines.insert(-3, json.dumps(dict(kind='lifecycle_observation', data=idle, wall=29)).encode() + b'\n')
        args[0] = b''.join(lines)
    if reason:
        with pytest.raises(audit.Refused, match=reason):
            audit.check_stream(*args)
    else:
        assert len(audit.check_stream(*args)) == 2


READ_IDENTITY_CASES = [
    (1, 'missing_guard', 'invalid_first_read'),
    (2, 'missing_guard', 'invalid_sample_read'), (2, 'birth', 'invalid_sample_read'),
    (2, 'paired_pid', 'invalid_sample_read'), (2, 'serial', 'invalid_sample_read'),
    (2, 'before', 'invalid_sample_read'), (2, 'after', 'invalid_sample_read'),
    (2, 'drain', 'invalid_sample_read'), (2, 'mark_generation', 'invalid_sample_read'),
    (2, 'paired_platform', 'invalid_sample_read'), (2, 'guard_frame', 'invalid_sample_read'),
    (2, 'paired_battle_type', 'invalid_sample_read'),
    (5, 'birth', 'invalid_sample_read'), (5, 'missing_guard', 'invalid_sample_read'),
    (1, 'pub_guard', 'publication_identity'), (2, 'pub_battle', 'publication_identity'),
    (2, 'pub_pid', 'publication_identity'), (2, 'pub_birth', 'publication_identity'),
    (2, 'pub_stage_id', 'publication_identity'), (2, 'pub_platform', 'publication_identity'),
    (2, 'pub_source_build', 'publication_identity'), (2, 'pub_metadata', 'publication_identity'),
    (2, 'pub_missing_battle', 'publication_identity'), (2, 'pub_guard_type', 'publication_identity'),
    (5, 'pub_battle', 'publication_identity'), (6, 'pub_guard', 'publication_identity'),
    (1, 'pub_missing_read_ms', 'publication_identity'), (1, 'pub_time_type', 'sample_publication_mismatch'),
    (2, 'pub_paused_type', 'publication_identity'),
    (2, 'pub_heal', 'publication_identity'), (5, 'pub_capability', 'publication_identity'),
    (6, 'pub_presence', 'publication_identity'),
]


def read_identity_fixture(generation, delay, case, *, native_first=False):
    def alter(kind, data):
        if kind == 'lifecycle_observation' and not case.startswith('pub_'):
            point = data['sample']
        elif kind == 'published' and case.startswith(('pub_', 'paired_')):
            point = data
        else:
            return
        if point['observed_at'] != generation * 10 + delay:
            return
        guard = point['native_window_guard']
        if case in ('missing_guard', 'pub_guard'):
            del point['native_window_guard']
        elif case in ('birth', 'paired_pid'):
            index = 1 if case == 'birth' else 0
            for side in ('before', 'after'):
                guard['process_instance_' + side][index] += 1
        elif case == 'guard_frame':
            guard['before']['frame'] += 1
        elif case == 'serial':
            guard['battle_serial'] += 1
        elif case in ('before', 'after', 'drain'):
            data['events'][case]['native_identity']['level'] = '0x90000'
        elif case == 'mark_generation':
            data['events']['before']['native_generation'] = 3 - generation
        elif case == 'paired_platform':
            del point['battle_metadata']['platform']
        elif case == 'paired_battle_type':
            # Iterating a one-key object would yield the expected digest as well.
            point['battle_identity'] = {point['battle_identity'][0]: True}
        elif case == 'pub_battle':
            point['battle_identity'] = first_read(3 - generation, 0)[0]['battle_identity']
        elif case == 'pub_missing_battle':
            del point['battle_identity']
        elif case == 'pub_pid':
            guard['process_instance_before'][0] += 1
        elif case == 'pub_birth':
            guard['process_instance_after'][1] += 1
        elif case == 'pub_guard_type':
            guard['version'] = True
        elif case == 'pub_metadata':
            del point['battle_metadata']
        elif case == 'pub_missing_read_ms':
            del point['read_ms']
        elif case == 'pub_time_type':
            point['observed_at'] = float(point['observed_at'])
        elif case == 'pub_paused_type':
            point['paused'] = 0
        elif case == 'pub_heal':
            point['global_heal'] += 1
        elif case == 'pub_capability':
            del point['event_capability']['error']
        elif case == 'pub_presence':
            point['presence_duration_supported'] = False
        elif case in ('pub_stage_id', 'pub_platform', 'pub_source_build'):
            point['battle_metadata'][case.removeprefix('pub_')] = 'foreign'
        else:
            raise AssertionError(case)

    return fixture(alter, native_first=native_first, refresh_round=generation)


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,case,reason', READ_IDENTITY_CASES)
def test_read_identity(generation, delay, case, reason):
    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*read_identity_fixture(generation, delay, case))


READ_PAIR_CASES = [
    # First read, first hit, terminal with events, then refresh without another drain.
    (1, 'missing_lifecycle'), (1, 'missing_before'), (1, 'boolean_frame'),
    (2, 'battle'), (2, 'state'), (2, 'state_type'), (2, 'metadata'), (2, 'roster_frame'),
    (2, 'missing_lifecycle'), (2, 'missing_roster'), (2, 'not_ready'), (2, 'transiting'),
    (2, 'before_request'), (2, 'after_epoch'), (2, 'drain_sequence'), (2, 'drain_request'),
    (2, 'missing_drain'), (2, 'old_token'), (2, 'old_publication'), (2, 'missing_epoch'),
    (2, 'selected_sequence'), (2, 'selected_epoch'), (2, 'drain_epoch_type'),
    (5, 'battle'), (5, 'missing_roster'), (5, 'missing_after'), (5, 'old_publication'),
    (6, 'roster_frame'), (6, 'frame_type'), (6, 'missing_lifecycle'), (6, 'metadata'),
]


def read_pair_fixture(generation, delay, case, *, native_first=False):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['sample']['observed_at'] != 10 * generation + delay:
            return
        life, roster, events = data['lifecycle'], data['roster'], data['events']
        if case in ('missing_lifecycle', 'missing_roster'):
            del data[case.removeprefix('missing_')]
        elif case == 'battle':
            life['battle'] = first_read(3 - generation, 0)[0]['battle_identity']
        elif case in ('state', 'state_type'):
            life['state'] = 3 if case == 'state' else float(life['state'])
        elif case == 'metadata':
            life['metadata']['stage_id'] = 'Obt/Weekly/level_weekly_armor_4'
        elif case == 'not_ready':
            life['ready'] = False
        elif case == 'transiting':
            life['transiting'] = True
        elif case == 'roster_frame':
            roster['frame'] -= 1
        elif case in ('frame_type', 'boolean_frame'):
            roster['frame'] = True if case == 'boolean_frame' else float(roster['frame'])
        elif case == 'missing_epoch':
            del events['drain']['epoch']
        elif case == 'drain_epoch_type':
            events['drain']['epoch'] = float(events['drain']['epoch'])
        elif case.startswith('missing_'):
            del events[case.removeprefix('missing_')]['native_publication']
        elif case == 'before_request':
            events['before']['native_publication']['sample_request'] = '0'
        elif case == 'after_epoch':
            events['after']['native_publication']['epoch'] -= 1
        elif case == 'drain_sequence':
            events['drain']['native_publication']['sequence'] -= 1
        elif case == 'drain_request':
            events['drain']['native_publication']['sample_request'] = '999'
        elif case in ('selected_sequence', 'selected_epoch'):
            # Matching copies still have to describe the outer watermarks.
            for side in ('after', 'drain'):
                events[side]['native_publication'][case.removeprefix('selected_')] -= 1
        elif case == 'old_token':
            events['drain']['native_publication']['token'] = events['before']['native_publication']['token']
        elif case == 'old_publication':
            events['drain']['native_publication'] = events['before']['native_publication'].copy()
        else:
            raise AssertionError(case)

    return fixture(alter, native_first=native_first, refresh_round=generation)


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,case', READ_PAIR_CASES)
def test_physical_read_pair(generation, delay, case):
    reason = 'invalid_first_read' if delay == 1 else 'invalid_sample_read'
    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*read_pair_fixture(generation, delay, case))


def non_sampling_publication(mark):
    publication = mark['native_publication']
    for key in ('kind', 'sample_request', 'sampling_serial'):
        del publication[key]
    publication['activity_begin'] = str(int(publication['activity_end']) - 1)


def set_ticket(publication, ticket):
    serial = publication['token'].split(':')[1]
    publication.update(closed_ticket=str(ticket), token=f'{ticket}:{serial}',
                       activity_begin=str(ticket), activity_end=str(ticket))


@pytest.mark.parametrize('side', ['before', 'after'])
def test_physical_read_pair_accepts_non_sampling_publication(side):
    def alter(kind, data):
        if kind == 'lifecycle_observation' and data['events']:
            # A new non-sampling publication closes a new ticket.
            for name in ('before', 'after'):
                mark = data['events'][name]
                set_ticket(mark['native_publication'], int(mark['native_sample_request']))
            non_sampling_publication(data['events'][side])
            data['events']['drain']['native_publication'] = data['events']['after']['native_publication'].copy()

    assert [row['damage'] for row in audit.check_stream(*fixture(alter, refresh_round=2))] == [153, 306]


# Paths are relative to one physical observation. Alter only the recorded
# evidence, never the published totals, timeline, or archive.
ACTOR = ('roster', 'entries', 0)
EAGLE = ('roster', 'entries', 1)
BIRTH = ('events', 'drain', 'events', 3)
HIT = ('events', 'drain', 'events', 4)
DROP = object()
OWNER_CASES = [
    (1, ('roster', 'entries'), [], 'invalid_first_read'),
    (1, ('roster', 'present_unique_ids'), [11], 'invalid_first_read'),
    (2, ('roster', 'entries'), DROP, 'invalid_sample_read'),
    (2, ('roster', 'entries'), [], 'invalid_sample_read'),
    (2, ACTOR + ('cid',), 'char_1045_svash3', 'invalid_sample_read'),
    (2, ACTOR + ('unique_id',), 9, 'invalid_sample_read'),
    (2, ACTOR + ('is_token',), True, 'invalid_sample_read'),
    (2, ACTOR + ('host_uid',), 1, 'invalid_sample_read'),
    (2, ACTOR + ('host_key',), DROP, 'invalid_sample_read'),
    (2, ACTOR + ('player_side',), False, 'invalid_sample_read'),
    (2, EAGLE + ('host_uid',), 9, 'invalid_sample_read'),
    (2, EAGLE + ('host_key',), None, 'invalid_sample_read'),
    (2, EAGLE + ('unique_id',), 0, 'invalid_sample_read'),
    (2, EAGLE + ('is_token',), False, 'invalid_sample_read'),
    (2, ('roster', 'present_known'), False, 'invalid_sample_read'),
    (2, BIRTH + ('actor_lifecycle', 'data_uid'), 9, 'deployment_identity'),
    (2, BIRTH + ('actor_lifecycle', 'instance_uid'), 9, 'deployment_identity'),
    (2, BIRTH + ('actor_lifecycle', 'frame'), 487, 'deployment_identity'),
    (2, BIRTH + ('actor_lifecycle', 'fixed'), '0', 'deployment_identity'),
    (2, BIRTH + ('source_character_uid',), DROP, 'deployment_identity'),
    (2, HIT + ('source',), 'token_10057_svash2_eagle3', 'damage_identity'),
    (2, HIT + ('source_character_uid',), 9, 'damage_identity'),
    (2, HIT + ('source_instance_uid',), 9, 'damage_identity'),
    (2, HIT + ('source_instance_uid',), DROP, 'damage_identity'),
    (5, ACTOR + ('cid',), 'char_1045_svash3', 'invalid_sample_read'),
    (5, ('roster', 'present_unique_ids'), [], 'invalid_sample_read'),
    (6, ('roster', 'entries'), DROP, 'invalid_sample_read'),
    (6, EAGLE + ('unique_id',), 99, 'invalid_sample_read'),
    (6, ('roster', 'present_unique_ids'), [99], 'invalid_sample_read'),
]


def owner_fixture(generation, delay, path, value, *, native_first=False):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['sample']['observed_at'] != 10 * generation + delay:
            return
        for key in path[:-1]:
            data = data[key]
        if value is DROP:
            del data[path[-1]]
        else:
            data[path[-1]] = value

    return fixture(alter, native_first=native_first, refresh_round=generation)


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,path,value,reason', OWNER_CASES)
def test_physical_owner(generation, delay, path, value, reason):
    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*owner_fixture(generation, delay, path, value))


@pytest.mark.parametrize('case,reason', [
    ('changed_roster', 'invalid_sample_read'), ('changed_events', 'deployment_identity'),
    ('duplicate_uid', 'invalid_first_read'), ('wrong_instance', 'deployment_identity'),
])
def test_physical_owner_conflicts_despite_matching_copies(case, reason):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['generation'] != 2:
            return
        roster = data['roster']
        actor, eagle = roster['entries']
        if case == 'duplicate_uid':
            eagle['unique_id'] = actor['unique_id']
        if case == 'changed_roster' and data['sample']['observed_at'] == 22:
            actor['unique_id'] = eagle['host_uid'] = 9
            roster['present_unique_ids'] = [9]
        for item in data['events']['drain']['events']:
            if item['kind'] == 'enemy_enter':
                continue
            if case == 'changed_events':
                item['source_character_uid'] = 9
                if item['kind'] == 'character_born':
                    item['actor_lifecycle']['data_uid'] = 9
            if case == 'wrong_instance':
                item['source_instance_uid'] = actor['unique_id']

    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*fixture(alter))


CALLBACK = ('proof', 'target_callback_checkpoint')
SETTLEMENT_CASES = [
    (('shield_absorbed',), 1), (('shield_absorbed',), 153), (('shield_absorbed',), None),
    (('shield_absorbed',), False), (('shield_absorbed',), DROP),
    (('nominal_amount',), 103), (('nominal_amount',), 0), (('nominal_amount',), DROP),
    (('damage_type',), 2), (('damage_type',), 99), (('damage_type',), True),
    (('target_type',), 1), (('cancel_reason',), 1), (('killed',), True),
    (('mitigation_before',), 600), (('mitigation_after',), 103),
    (('proof',), DROP), (('proof', 'settlement_wire_version'), 1),
    (('proof', 'type'), 2), (('proof', 'target'), False),
    (('proof', 'native_modifier_observation', 'amount'), 103),
    (('proof', 'native_modifier_observation', 'method'), 'other'),
    (CALLBACK, None), (CALLBACK + ('source',), 'other'), (CALLBACK + ('source_character_uid',), 9),
    (CALLBACK + ('target_uid',), '1'), (CALLBACK + ('frame',), 768), (CALLBACK + ('game_time',), 25),
    (CALLBACK + ('hp_before',), 3699), (CALLBACK + ('returned',), 1),
]


def settlement_fixture(generation, delay, path, value, *, native_first=False):
    # The queued second hit occupies a separate terminal batch.
    event = HIT if delay == 2 else ('events', 'drain', 'events', 0)
    return owner_fixture(generation, delay, event + path, value, native_first=native_first)


@pytest.mark.parametrize('generation,delay', [(1, 2), (2, 2), (2, 5)])
@pytest.mark.parametrize('path,value', SETTLEMENT_CASES)
def test_hit_settlement(generation, delay, path, value):
    reason = 'published_damage' if path == ('mitigation_before',) else 'damage_not_reconciled'
    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*settlement_fixture(generation, delay, path, value))


CHECKPOINT_CASES = [
    (generation, delay, side, fault)
    for generation, delay, side in ((1, 2, 'after'), (1, 2, 'before'), (2, 1, 'before'), (2, 5, 'after'))
    for fault in ('same_serial', 'old_serial', 'same_token', 'old_token', 'older_ticket', 'reused_number',
                  'older_activity', 'older_epoch')
]


def checkpoint_fixture(generation, delay, side, fault, *, native_first=False):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['sample']['observed_at'] != 10 * generation + delay:
            return
        events = data['events']
        pub = events[side]['native_publication']
        current = int(pub['sampling_serial'])
        if fault in ('same_serial', 'old_serial'):
            pub['sampling_serial'] = str(current - (1 if fault == 'same_serial' else 2))
        elif fault in ('same_token', 'old_token'):
            pub['token'] = f"10:{current - (1 if fault == 'same_token' else 2)}"
        elif fault == 'older_ticket':
            set_ticket(pub, 9)
        elif fault == 'reused_number':
            set_ticket(pub, 11)
            pub['token'] = f'11:{current - 1}'
        elif fault == 'older_activity':
            pub.update(activity_begin='9', activity_end='9')
        elif fault == 'older_epoch':
            for name in ('before', 'after', 'drain'):
                mark = events[name]
                mark['epoch'] -= 1
                mark['native_publication']['epoch'] = mark['epoch']
        else:
            raise AssertionError(fault)
        events['drain']['native_publication'] = events['after']['native_publication'].copy()

    return fixture(alter, native_first=native_first, refresh_round=generation)


@pytest.mark.parametrize('generation,delay,side,fault', CHECKPOINT_CASES)
def test_checkpoint_order(generation, delay, side, fault):
    reason = 'invalid_first_read' if delay == 1 else 'invalid_sample_read'
    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*checkpoint_fixture(generation, delay, side, fault))


@pytest.mark.parametrize('fault', [None, 'stale_serial', 'changed_certificate', 'orphan_serial'])
def test_checkpoint_order_across_non_sampling_publication(fault):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or not data['events']:
            return
        ev = data['events']
        for side in ('before', 'after'):
            mark = ev[side]
            pub = mark['native_publication']
            serial = int(pub['sampling_serial'])
            set_ticket(pub, 10 * serial)
            pub.update(token=f'{10 * serial}:{3 * serial}', sampling_serial=str(5 * serial))
        if data['sequence'] == 2:
            non_sampling_publication(ev['before'])
            if fault == 'orphan_serial':
                ev['before']['native_publication']['sampling_serial'] = '15'
            if fault == 'stale_serial':
                ev['after']['native_publication']['sampling_serial'] = '10'
            else:
                # Two distinct requests can select the very same closed leave.
                ev['after']['native_publication'] = ev['before']['native_publication'].copy()
                if fault == 'changed_certificate':
                    ev['after']['native_publication']['terminal_verified'] = True
        ev['drain']['native_publication'] = ev['after']['native_publication'].copy()

    args = fixture(alter, refresh_round=1)
    if fault:
        with pytest.raises(audit.Refused, match='invalid_sample_read'):
            audit.check_stream(*args)
    else:
        assert [row['damage'] for row in audit.check_stream(*args)] == [153, 306]


REQUEST_CASES = [
    (1, 'before', 'missing'), (1, 'after', 'retry'),
    (2, 'before', 'retry'), (2, 'after', 'retry'), (2, 'before', 'checkpoint'),
    (2, 'after', 'checkpoint'), (2, 'after', 'old_publication'), (2, 'after', 'same'),
    (2, 'after', 'reversed'), (2, 'before', 'previous'), (2, 'after', 'missing'),
    (2, 'after', '0'), (2, 'before', '01'), (2, 'after', True), (2, 'before', 3),
    (2, 'after', '18446744073709551616'), (2, 'before', '-1'),
    (5, 'after', 'retry'), (5, 'before', 'missing'), (5, 'after', 'old_publication'),
]


def request_fixture(generation, delay, side, case, *, native_first=False):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['sample']['observed_at'] != 10 * generation + delay:
            return
        events = data['events']
        before, after, mark = events['before'], events['after'], events[side]
        if case == 'retry':
            mark['retry'] = True
        elif case == 'missing':
            del mark['native_sample_request']
        elif case == 'old_publication':
            after['native_publication'] = before['native_publication'].copy()
        elif case == 'checkpoint':
            mark['native_publication']['sample_request'] = '99'
        elif case in ('same', 'reversed', 'previous'):
            request = int(before['native_sample_request']) - int(case != 'same')
            mark['native_sample_request'] = mark['native_publication']['sample_request'] = str(request)
        else:
            # A non-checkpoint publication still needs a valid outer request.
            non_sampling_publication(mark)
            mark['native_sample_request'] = case
        events['drain']['native_publication'] = after['native_publication'].copy()

    return fixture(alter, native_first=native_first, refresh_round=generation)


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,side,case', REQUEST_CASES)
def test_physical_request(generation, delay, side, case):
    reason = 'invalid_first_read' if delay == 1 else 'invalid_sample_read'
    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*request_fixture(generation, delay, side, case))


def test_physical_request_cannot_reuse_first_battle_pair():
    def alter(kind, data):
        if kind == 'lifecycle_observation' and data['sample']['observed_at'] == 21:
            for side, request in [('before', '1'), ('after', '2')]:
                mark = data['events'][side]
                mark['native_sample_request'] = mark['native_publication']['sample_request'] = request
            data['events']['drain']['native_publication'] = data['events']['after']['native_publication'].copy()

    with pytest.raises(audit.Refused, match='invalid_first_read'):
        audit.check_stream(*fixture(alter))


def test_physical_request_allows_gaps_and_distinct_roster_and_instance_ids():
    def alter(kind, data):
        if kind != 'lifecycle_observation':
            return
        data['roster']['entries'].reverse()
        if data['events']:
            for side in ('before', 'after'):
                mark = data['events'][side]
                request = str(int(mark['native_sample_request']) * 100)
                mark['retry'] = False
                mark['native_sample_request'] = mark['native_publication']['sample_request'] = request
            data['events']['drain']['native_publication'] = data['events']['after']['native_publication'].copy()

    assert [r['damage'] for r in audit.check_stream(*fixture(alter, refresh_round=1))] == [153, 306]


REFRESH_CASES = [
    ('valid', None), ('pid', 'invalid_sample_read'), ('birth', 'invalid_sample_read'),
    ('missing_guard', 'invalid_sample_read'), ('wrong_serial', 'invalid_sample_read'),
    ('sample_time', 'invalid_sample_read'), ('shifted_guard_clock', 'invalid_sample_read'),
    ('shifted_guard_frame', 'invalid_sample_read'), ('invalid_batch', 'invalid_sample_read'),
    ('sample_damage', 'sample_publication_mismatch'), ('all_damage', 'sample_publication_mismatch'),
    ('sum_only', 'sample_publication_mismatch'), ('wrong_type', 'sample_publication_mismatch'),
    ('missing_rows', 'sample_publication_mismatch'), ('publication_time', 'sample_publication_mismatch'),
    ('publication_damage', 'sample_publication_mismatch'), ('watermark_time', 'sample_publication_mismatch'),
    ('archive_damage', 'invalid_terminal_archive'), ('archive_previous', 'invalid_terminal_archive'),
    ('rounded_archive_time', 'invalid_terminal_archive'),
]


def terminal_refresh_fixture(generation, case, *, native_first=False):
    def alter(kind, data):
        if kind == 'lifecycle_observation' and data['kind'] == 'terminal' and data['events'] is None:
            # Keep the publication and archive independent of the physical corruption.
            sample = data['sample'] = copy.deepcopy(data['sample'])
            guard = sample['native_window_guard']
            if case in ('pid', 'birth'):
                for side in ('before', 'after'):
                    guard['process_instance_' + side][int(case == 'birth')] += 1
            elif case == 'missing_guard':
                del sample['native_window_guard']
            elif case == 'wrong_serial':
                guard['battle_serial'] += 1
            elif case == 'invalid_batch':
                data['events'] = {}
            elif case == 'shifted_guard_frame':
                sample['frame'] += 1
                for side in ('before', 'after'):
                    guard[side]['frame'] += 1
            elif case in ('sample_time', 'shifted_guard_clock'):
                sample['game_time'] -= 1
                if case == 'shifted_guard_clock':
                    for side in ('before', 'after'):
                        guard[side]['native_fixed_time'] = str(int(guard[side]['native_fixed_time']) - (1 << 32))
            elif case in ('sample_damage', 'all_damage'):
                sample['rows'][0]['damage'] += 153
                if case == 'all_damage':
                    sample['global_total'] += 153
                    sample['sum_damage'] += 153
            elif case == 'sum_only':
                sample['sum_damage'] += 153
            elif case == 'wrong_type':
                sample['rows'][0]['damage'] = float(sample['rows'][0]['damage'])
            elif case == 'missing_rows':
                del sample['rows']
        if kind == 'published' and data['observed_at'] == 10 * generation + 6:
            if case == 'publication_time':
                data['game_time'] -= 1
            elif case == 'publication_damage':
                data['native_rows'][0]['damage'] += 153
            elif case == 'watermark_time':
                data['event_watermark']['game_time'] -= 1
        if kind == 'archive_ready' and data['generation'] == generation:
            if case == 'archive_damage':
                data['last_sample']['rows'][0]['damage'] += 153
            elif case == 'archive_previous':
                data['last_sample']['observed_at'] -= 1
            elif case == 'rounded_archive_time':
                data['last_sample']['observed_at'] = 1111111111111111111

    args = fixture(alter, native_first=native_first, refresh_round=generation)
    if case == 'rounded_archive_time':
        # The archive time differs from the refresh even though both round to the same float.
        value = f'{10 * generation + 6}.0000000000000001'.encode()
        assert args[0].count(b'1111111111111111111') == 1
        args[0] = args[0].replace(b'1111111111111111111', value)
        args[4][f'case:{generation}']['last_sample']['observed_at'] = float(value)
    return args


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case,reason', REFRESH_CASES)
def test_terminal_refresh_binding(generation, case, reason):
    args = terminal_refresh_fixture(generation, case)
    if reason:
        with pytest.raises(audit.Refused, match=reason):
            audit.check_stream(*args)
    else:
        rows = audit.check_stream(*args)
        assert [(r['sequence_first'], r['sequence_last'], r['damage']) for r in rows] == [(1, 5, 153), (6, 11, 306)]
        assert rows[generation - 1]['samples'] == 4
        assert all(r['terminal_ack'] and r['archive_readback'] for r in rows)


HIT_CASES = ['valid', 'wrong_clock', 'missing_clock', 'unhealthy', 'finished', 'missing_status',
             'wrong_watermark', 'receipt_and_watermark', 'float_sequence', 'publication_clock', 'copied_wrong_clock',
             'copied_wrong_watermark', 'all_clocks_wrong']


def first_hit_fixture(generation, case, *, native_first=False):
    def alter(kind, data):
        if kind == 'published' and data['session'] == f'case:{generation}' and data['frame'] == 770:
            # The controller will copy these values verbatim. The physical mark stays intact.
            if case in ('publication_clock', 'copied_wrong_clock', 'all_clocks_wrong'):
                data['game_time'] -= 10
            if case in ('copied_wrong_watermark', 'all_clocks_wrong'):
                data['event_watermark']['game_time'] -= 10

    args = fixture(alter, native_first=native_first)
    hit = args[1]['rounds'][generation - 1]
    if case == 'publication_clock':
        hit['game_time'] = hit['event_watermark']['game_time']
    if case in ('wrong_clock', 'receipt_and_watermark'):
        hit['game_time'] -= 10
    if case in ('wrong_watermark', 'receipt_and_watermark'):
        hit['event_watermark']['game_time'] -= 10
    if case == 'missing_clock':
        del hit['game_time']
    if case in ('unhealthy', 'finished'):
        hit['event_status'] = case
    if case == 'missing_status':
        del hit['event_status']
    if case == 'float_sequence':
        hit['event_watermark']['sequence'] = float(hit['event_watermark']['sequence'])
    return args


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case', HIT_CASES)
def test_first_hit_binding(generation, case):
    args = first_hit_fixture(generation, case)
    if case == 'valid':
        assert len(audit.check_stream(*args)) == 2
    else:
        with pytest.raises(audit.Refused, match='first_hit_proof'):
            audit.check_stream(*args)


# Round two has a second settlement at delay 5 and a same-clock refresh at 6.
PROJECTION_CASES = [
    (1, 'unknown', None), (1, 'no_actor', None), (1, 'zero', None),
    (1, 'invented_total', 'premature_damage'), (1, 'missing_total', 'premature_damage'),
    (2, 'unknown', 'published_damage'),
    (1, 'global_total', 'premature_damage'), (1, 'sum_damage', 'premature_damage'),
    (1, 'native', 'premature_damage'), (1, 'invented_zero', 'premature_damage'),
    (1, 'display', 'premature_damage'), (2, 'identity', 'published_damage'),
    (2, 'missing', 'published_damage'), (5, 'duplicate', 'published_damage'),
    (5, 'no_rows', 'published_damage'), (6, 'malformed', 'published_damage'),
    *((delay, 'display', 'published_damage') for delay in (2, 5, 6)),
    *((delay, field, 'published_damage') for delay in (2, 6)
      for field in ('dps', 'recent_dps', 'share', 'physical')),
    *((delay, 'clock', 'publication_clock') for delay in (1, 2, 5, 6)),
    (6, 'archive_clock', 'archive_clock'),
    *((5, case, 'publication_clock') for case in ('no_clock', 'boolean_clock', 'string_clock')),
    *((delay, case, reason) for delay, reason in (
        (1, 'publication_clock'), (2, 'first_hit_proof'), (5, 'invalid_terminal_boundary'))
      for case in ('top_clock', 'mark_clock', 'all_clocks')),
]


def projection_fixture(delay, case, *, native_first=False):
    def alter(kind, data):
        if kind == 'archive_ready' and data['generation'] == 2 and case == 'archive_clock':
            # Archive, disk and summary can agree on the wrong clock.
            data['statistics']['game_time'] -= 10
        if kind == 'lifecycle_observation' and data['sample']['observed_at'] == 20 + delay:
            sample = data['sample'] = copy.deepcopy(data['sample'])
            if case in ('global_total', 'sum_damage'):
                sample[case] = 9
            elif case == 'native':
                sample['rows'][0]['damage'] = 9
            elif case in ('unknown', 'no_actor', 'invented_zero', 'invented_total', 'missing_total'):
                sample.update(global_total=None, sum_damage=None, rows=[])
        if kind != 'published' or data['observed_at'] != 20 + delay:
            return
        stats = data['statistics']
        if case in ('unknown', 'no_actor', 'invented_zero', 'invented_total', 'missing_total'):
            data['native_rows'] = []
            if case == 'missing_total':
                del data['global_total']
            elif case != 'invented_total':
                data['global_total'] = None
            stats['rows'][audit.ACTOR]['damage'] = None
            if case == 'no_actor':
                stats['rows'].clear()
            if case != 'invented_zero':
                data['rows'] = []
        elif case == 'native':
            data['native_rows'][0]['damage'] = 9
        elif case == 'display':
            data['rows'][0]['damage'] += 153
        elif case in ('dps', 'recent_dps', 'share', 'physical'):
            data['rows'][0][case] = -1
        elif case == 'identity':
            data['rows'][0]['id'] = 'other'
        elif case == 'missing':
            data['rows'].clear()
        elif case == 'duplicate':
            data['rows'] *= 2
        elif case == 'no_rows':
            del data['rows']
        elif case == 'malformed':
            data['rows'] = [None]
        elif case == 'no_clock':
            del stats['game_time']
        elif case == 'boolean_clock':
            stats['game_time'] = True
        elif case == 'string_clock':
            stats['game_time'] = str(stats['game_time'])
        else:
            for label, point in [('clock', stats), ('top_clock', data), ('mark_clock', data['event_watermark'])]:
                if case in (label, 'all_clocks'):
                    point['game_time'] -= 10

    return fixture(alter, native_first=native_first, refresh_round=2)


@pytest.mark.parametrize('delay,case,reason', PROJECTION_CASES)
def test_publication_projection(delay, case, reason):
    args = projection_fixture(delay, case)
    if reason:
        with pytest.raises(audit.Refused, match=reason):
            audit.check_stream(*args)
    else:
        assert [row['damage'] for row in audit.check_stream(*args)] == [153, 306]


LEAVE_CASES = [
    ('stage', 'Obt/Weekly/level_weekly_armor_4'), ('state', '2'), ('paused', '1'),
    ('stage_cleared', False), ('stage_cleared', 1), ('stage_input', 'wk_armor_5'),
    ('file', 'scenario.json'), ('battle', True), ('battle', 2),
    *((key, None) for key in ('battle', 'stage', 'state', 'paused', 'stage_input', 'stage_cleared', 'file')),
]


def leave_fixture(generation, field, value, *, native_first=False):
    args = fixture(native_first=native_first)
    status = args[1]['sandbox_leaves'][generation - 1]['status']
    target = status['replay'] if field == 'file' else status
    if value is None:
        del target[field]
    else:
        target[field] = value
    return args


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('field,value', LEAVE_CASES)
def test_retained_leave_snapshot(generation, field, value):
    with pytest.raises(audit.Refused, match='exit_snapshot'):
        audit.check_stream(*leave_fixture(generation, field, value))


def test_retained_leave_snapshot_rules_only_apply_to_a_retained_battle():
    hit, leave, _, _ = record(1)
    leave['status'].update(battle=0, stage='', state=None, paused=None)
    audit.check_snapshot(hit, leave)
    leave['status']['damage']['ended'] = '0'
    with pytest.raises(audit.Refused, match='exit_snapshot'):
        audit.check_snapshot(hit, leave)


# Each mutation names the delay within a battle, the published field and its replacement.
LIFECYCLE_CHANGES = {
    'early_finished': (1, 'event_status', 'finished'),
    'hit_state': (2, 'state', 3),
    'hit_ended': (2, 'ended', True),
    'hit_finalizing': (2, 'lifecycle_state', 'finalizing'),
    'missing_ended': (2, 'ended', None),
    'numeric_ended': (2, 'ended', 0),
    'float_state': (2, 'state', 2.0),
    'missing_state': (2, 'state', None),
    'missing_lifecycle': (2, 'lifecycle_state', None),
    'missing_event_status': (1, 'event_status', None),
    'terminal_playing': (5, 'lifecycle_state', 'playing'),
    'refresh_state': (6, 'state', 3),
    'refresh_finished': (6, 'event_status', 'finished'),
    'refresh_ended': (6, 'ended', True),
}
LIFECYCLE_CASES = [*LIFECYCLE_CHANGES, 'physical_state', 'hit_closed', 'resumed_recording',
                   'resumed_playing', 'pending', 'finished']


def lifecycle_fixture(generation, case, *, native_first=False):
    def alter(kind, data):
        if kind == 'lifecycle_observation' and data['generation'] == generation:
            if case == 'physical_state' and data['kind'] == 'sample':
                data['sample']['state'] = 3
            if case == 'resumed_playing' and data['sample']['observed_at'] == generation * 10 + 5:
                data['kind'] = 'sample'
                data['sample']['state'] = data['lifecycle']['state'] = 2
            if case == 'resumed_playing' and data['sample']['observed_at'] == generation * 10 + 2:
                data['kind'] = 'terminal'
                data['sample']['state'] = data['lifecycle']['state'] = 3
        if kind != 'published' or data['session'] != f'case:{generation}':
            return
        delay = data['observed_at'] - generation * 10
        if case in LIFECYCLE_CHANGES:
            when, field, value = LIFECYCLE_CHANGES[case]
            if delay == when:
                target = data['statistics'] if field == 'ended' else data
                if value is None:
                    del target[field]
                else:
                    target[field] = value
        elif ((case == 'hit_closed' and delay == 2) or (case == 'resumed_recording' and delay == 5)
              or (case == 'finished' and delay >= 5)):
            data['statistics']['ended'] = True
            set_settlement(data['statistics'], data['sum_damage'] // 153)
            data.update(state=3, event_status='finished', lifecycle_state='finalizing')

    return fixture(alter, native_first=native_first, refresh_round=generation)


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case', LIFECYCLE_CASES)
def test_publication_lifecycle(generation, case):
    args = lifecycle_fixture(generation, case)
    if case in ('pending', 'finished'):
        assert [row['damage'] for row in audit.check_stream(*args)] == [153, 306]
    else:
        with pytest.raises(audit.Refused, match='publication_lifecycle'):
            audit.check_stream(*args)


PROGRESS_CASES = [
    ('start_status', 'operations', '1'), ('start_status', 'operations', None),
    ('start_status', 'total', '1'), ('start_status', 'next', '1'),
    ('start_status', 'frame', '487'), ('start_status', 'status_frame', -1),
    ('hit_status', 'operations', '0'), ('hit_status', 'operations', 1),
    ('hit_status', 'total', '0'), ('hit_status', 'total', None),
    ('hit_status', 'next', '2'), ('hit_status', 'frame', '486'),
    ('hit_status', 'frame', '2243'), ('hit_status', 'frame', '773'),
]


def progress_fixture(generation, status, field, value, *, native_first=False):
    args = fixture(native_first=native_first)
    snapshot = args[1]['rounds'][generation - 1][status]
    if field == 'status_frame':
        snapshot['frame'] = value
    elif value is None:
        del snapshot['replay'][field]
    else:
        snapshot['replay'][field] = value
    return args


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('status,field,value', PROGRESS_CASES)
def test_replay_progress(generation, status, field, value):
    with pytest.raises(audit.Refused, match='replay_progress'):
        audit.check_stream(*progress_fixture(generation, status, field, value))


DAMAGE_CASES = [
    ('damage', 459), ('observed_damage', 459), ('effective_damage', 459),
    ('counter_snapshot_complete', False), ('event_coverage_complete', False),
    ('lifecycle_presence_complete', False), ('presence_complete', False),
    ('settled_damage.known_hp_damage', 459), ('settled_damage.known_shield_damage', 1),
    ('settled_damage.observed_damage', 459), ('settled_damage.effective_damage', 459),
    ('settled_damage.observed_hits', 3), ('settled_damage.nominal_hits', True),
    ('settled_damage.unverified_hits', 1), ('settled_damage.complete', False),
    ('settled_damage.observed_damage_complete', False), ('settled_damage', None),
    ('settled_damage.effective_damage_by_type', {'arts': 153}),
    ('settled_damage.mitigation_matched_hits', 0), ('settled_damage.observed_mitigation_after', 999),
    ('settled_damage.overkill_damage', 1), ('settled_damage.overkill_coverage_complete', False),
    ('partial_damage.known_shield_damage', 1), ('partial_damage.effective_damage_by_type', {'arts': 153}),
    ('partial_damage', None), ('damage_by_type', {'physical': 153, 'arts': 1}),
]


ROW_CASES = [
    ('mitigation_before', 1), ('mitigation_after', 103), ('mitigation_rate', 0),
    ('observed_mitigation_before', 1), ('observed_mitigation_after', 103),
    ('observed_mitigation_rate', None), ('mitigation_matched_hits', True),
    ('mitigation_after', DROP), ('mitigation_unknown_reason', 'unknown'),
    ('overkill_damage', 1), ('overkill_damage_by_type', {'physical': 1}),
    ('overkill_type_complete', False), ('overkill_coverage_complete', False),
    ('overkill_unknown_reason', 'unknown'), ('overkill_coverage_start', 1),
    ('overkill_coverage_end', 0), ('recent_overkill_damage', 1),
    ('shield_absorbed', 1), ('shield_absorbed', False), ('shield_unknown', True),
    ('shield_coverage_start', 1), ('event_coverage_end', 0),
    ('partial_damage.observed_shield_absorbed', 1), ('partial_damage.shield_observation_window', [0, 1]),
    ('settled_damage.observed_mitigation_rate', 0), ('settled_damage.overkill_base_damage', 1),
    ('settled_damage.observed_overkill_damage', 1), ('settled_damage.overkill_damage_by_type', {'arts': 1}),
    ('non_skill_damage', 103), ('skill_damage_effective', 1), ('observed_non_skill_damage', 103),
    ('active_damage', 999), ('engagement_damage', 999),
]


def publication_fixture(delay, field, value, *, generation=2, native_first=False):
    def alter(kind, data):
        if (kind == 'archive_ready' and delay == 'archive' and data['generation'] == generation
                or kind == 'published' and data['observed_at'] - 10 * generation == delay):
            row = data['statistics']['rows'][audit.ACTOR]
            if '.' in field:
                section, key = field.split('.')
                row[section][key] = value
                if section == 'settled_damage':
                    # Even mutually consistent copies must agree with the hits.
                    row['partial_damage'][key] = value
            elif value is DROP:
                del row[field]
            else:
                row[field] = value

    return fixture(alter, native_first=native_first, refresh_round=2)


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,reason', [(2, 'published_damage'), ('archive', 'archive_damage')])
@pytest.mark.parametrize('field,value', ROW_CASES)
def test_damage_projection(generation, delay, reason, field, value):
    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*publication_fixture(delay, field, value, generation=generation))


@pytest.mark.parametrize('field,value', [
    ('mitigation_before', 0), ('observed_mitigation_after', 153), ('mitigation_matched_hits', 1),
    ('shield_absorbed', 1), ('overkill_damage', 1), ('settled_damage.mitigation_complete', True),
])
def test_damage_projection_before_hit(field, value):
    with pytest.raises(audit.Refused, match='premature_damage'):
        audit.check_stream(*publication_fixture(1, field, value))


@pytest.mark.parametrize('delay', [5, 6])
def test_damage_projection_second_hit_and_refresh(delay):
    with pytest.raises(audit.Refused, match='published_damage'):
        audit.check_stream(*publication_fixture(delay, 'mitigation_after', 153.0))


def test_damage_projection_requires_positive_mitigation_basis():
    with pytest.raises(audit.Refused, match='damage_not_reconciled'):
        audit.check_stream(*settlement_fixture(1, 2, ('mitigation_before',), 0))


@pytest.mark.parametrize('kind,reason', [('published', 'published_damage'), ('archive_ready', 'archive_damage')])
def test_damage_projection_team_total(kind, reason):
    def alter(record, data):
        if record == kind and data['statistics']['rows'][audit.ACTOR]['damage'] == 153:
            data['statistics']['overkill_damage'] = 1

    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*fixture(alter))


@pytest.mark.parametrize('field', ['adapter_sha256', 'assembled_sha256', 'submitted_sha256'])
def test_concurrent_probe_identity_rejects_other_candidate(field):
    other = probe_fixture(preparation.NEXT_BATTLE_CANDIDATE)

    def alter(kind, data):
        if kind == 'observer_ready':
            data['probe_source'][field] = other[field]

    with pytest.raises(audit.Refused, match='wrong_production_payload'):
        audit.check_stream(*fixture(alter))


CONNECTION_CASES = [
    ('process_pid', 3), ('process_pid', 2.0), ('process_created_filetime', audit.EPOCH + 10_000_001),
    ('process_created_filetime', float(audit.EPOCH + 10_000_000)), ('connection_ok', False),
    ('connection_ok', 1), ('error', 'disconnected'), ('code', 'error'), ('status', 'error'),
    ('version_status', 'incompatible'), ('version_expected', 'other'), ('version_actual', 'other'),
    ('platform', 'other'), ('native_game_root', 'D:/another'), ('native_game_root', 'game'),
    ('details.fixed_module_bytes_match', 1), ('details.build.known_build', False),
    ('details.build.amd64', 1), ('details.build.source_build', 'foreign'), ('details.build.files', []),
] + [(key, DROP) for key in connection_fixture(dict(pid=2, birth_filetime=1))]


def connection_case(field, value, *, native_first):
    def alter(kind, data):
        if kind == 'connected':
            target = data['diagnostics']
            *path, key = field.split('.')
            for part in path:
                target = target[part]
            if value is DROP:
                del target[key]
            else:
                target[key] = value
    return fixture(alter, native_first=native_first)


@pytest.mark.parametrize('field,value', CONNECTION_CASES)
def test_connection_diagnostics_on_concurrent_capture(field, value):
    with pytest.raises(audit.Refused, match='invalid_connection_diagnostics'):
        audit.check_stream(*connection_case(field, value, native_first=False))


@pytest.mark.parametrize('target', ['ready', 'summary', 'root', 'both'])
def test_connection_diagnostics_bind_to_host_and_capture(target):
    args = fixture()
    ready, root, summary = args[1]['arkpie_ready'], args[2], args[3]
    if target == 'root':
        root['image'] = 'D:/elsewhere/Arknights.exe'
    else:
        if target != 'summary':
            ready['game_version'] = 'other'
        if target != 'ready':
            summary['game_version'] = 'other'
    with pytest.raises(audit.Refused, match='invalid_connection_diagnostics'):
        audit.check_stream(*args)


@pytest.mark.parametrize('source', ['connected', 'ready', 'summary', 'all'])
def test_connection_diagnostics_reject_contradictory_environment(source):
    def alter(kind, data):
        if kind == 'connected' and source in ('connected', 'all'):
            data['environment']['version_status'] = 'incompatible'

    args = fixture(alter)
    for key, row in [('ready', args[1]['arkpie_ready']), ('summary', args[3])]:
        if source in (key, 'all'):
            row['log_header']['environment']['version_status'] = 'incompatible'
    with pytest.raises(audit.Refused, match='invalid_connection_diagnostics'):
        audit.check_stream(*args)


CAPTURE_CASES = [
    ('metadata', 'head', '0' * 40), ('metadata', 'stage', 'SK-4'),
    ('metadata', 'platform', 'other'), ('metadata', 'native_pc_event_backend', 'frida'),
    ('metadata', 'event_observation', False), ('metadata', 'require_events', False),
    ('metadata', 'event_observation', 1), ('metadata', 'require_events', 1.0),
    ('metadata', 'native_pc_event_backend', DROP), ('metadata', 'event_observation', DROP),
    ('metadata', 'native_game_root', 'other'), ('metadata', 'frida_remote', 'other'),
    ('metadata', 'capture_seconds_after_baseline', 60), ('metadata', 'baseline_poll_seconds', 1),
    ('metadata', 'steady_poll_seconds', DROP), ('metadata', 'log_header', {'source': 'other'}),
    ('ready', 'stage', 'SK-4'), ('ready', 'require_events', 1),
    ('ready', 'native_game_root', DROP), ('summary', 'event_observation', 1),
    ('summary', 'native_pc_event_backend', 'other'), ('summary', 'steady_poll_seconds', 0),
]
OBSERVER_CASES = [
    ('observer_ready', key, value)
    for key in ('mitigation_ready', 'skill_ready', 'skill_cast_state_ready',
                'enemy_phase_ready', 'enemy_state_ready', 'enemy_max_hp_ready',
                'mitigation_factory_ready', 'mitigation_no_event_ready')
    for value in (False, DROP, 1)
] + [('observer_ready', key, 'failed') for key in (
    'mitigation_error', 'skill_finish_error', 'skill_cast_state_error',
    'mitigation_no_event_error', 'mitigation_factory_error')] + [
    ('observer_ready', 'mitigation_diagnostics', dict(no_event_ready=True, factory_ready=False)),
]


PREPARATION_CASES = [
    ('prepared', False), ('prepared', 1), ('claimed', False), ('claimed', 1), ('closed', True), ('closed', 0),
    ('process_instance', [3, audit.EPOCH + 10_000_000]), ('process_instance', [2, audit.EPOCH + 10_000_001]),
    ('process_instance', [2.0, audit.EPOCH + 10_000_000]),
    ('process_instance', [2, float(audit.EPOCH + 10_000_000)]),
    ('source_build', 'other'), ('source_sha256', probe_fixture(preparation.RC58_CANDIDATE)['submitted_sha256']),
    ('dll_sha256', probe_fixture(preparation.RC58_CANDIDATE)['dll_sha256']),
    ('cleanup_errors', {'stage': 'failed'}),
] + [(key, DROP) for key in ('prepared', 'claimed', 'closed', 'process_instance',
                             'source_build', 'source_sha256', 'dll_sha256', 'cleanup_errors')]


def startup_fixture(source, field, value, *, native_first=True):
    def alter(kind, data):
        if kind == 'native_pc_bootstrap' and source == 'preparation':
            kind, data = 'preparation', data['preparation']
        if kind == source:
            if value is DROP:
                del data[field]
            else:
                data[field] = value

    args = fixture(alter, native_first=native_first, pin=preparation.NEXT_BATTLE_CANDIDATE)
    alter('ready', args[1]['arkpie_ready'])
    alter('summary', args[3])
    return args


@pytest.mark.parametrize('field,value', PREPARATION_CASES)
@pytest.mark.parametrize('native_first', [False, True])
def test_bootstrap_preparation_matches_claimed_candidate(native_first, field, value):
    args = startup_fixture('preparation', field, value, native_first=native_first)
    with pytest.raises(audit.Refused, match='invalid_native_preparation'):
        audit.check_stream(*args, profile=preparation.NEXT_BATTLE_PROFILE,
                           native_ready_ns=6_000_000_000 if native_first else None)


@pytest.mark.parametrize('source,field,value', OBSERVER_CASES)
def test_concurrent_observer_readiness(source, field, value):
    args = startup_fixture(source, field, value, native_first=False)
    with pytest.raises(audit.Refused, match='invalid_observer_ready'):
        audit.check_stream(*args, profile=preparation.NEXT_BATTLE_PROFILE)


@pytest.mark.parametrize('source,field,value', CAPTURE_CASES + OBSERVER_CASES)
def test_capture_configuration_and_observer_quality(source, field, value):
    from acceptance.prepare_ark41 import NEXT_BATTLE_PROFILE

    args = startup_fixture(source, field, value)
    reason = 'invalid_observer_ready' if source == 'observer_ready' else 'capture_boundary'
    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*args, profile=NEXT_BATTLE_PROFILE, native_ready_ns=6_000_000_000)


QUALITY_CASES = [
    (2, 'mitigation_ready', False), (2, 'all_not_ready', False),
    (2, 'mitigation_ready', DROP), (2, 'mitigation_ready', 1),
    (2, 'mitigation_unknown', True), (2, 'mitigation_unknown', DROP),
    (2, 'mitigation_unknown', 0), (2, 'quality_contract_version', 2),
    (1, 'mitigation_ready', False), (5, 'mitigation_ready', False),
    (2, 'shield_unknown', True), (2, 'shield_unknown', DROP),
    (2, 'skill_unknown', True), (2, 'engagement_unknown', True),
    (2, 'skill_ready', False), (2, 'skill_ready', 1), (2, 'skill_ready', DROP),
    (2, 'mitigation_error', 'failed'), (2, 'all_skills_not_ready', False),
    (2, 'damage_settlement_first_issue', DROP), (2, 'error', DROP),
    (2, 'mitigation_diagnostics', dict(no_event_ready=False, factory_ready=True)),
]


def quality_fixture(generation, delay, field, value, *, native_first=False):
    if field not in ('all_not_ready', 'all_skills_not_ready'):
        return owner_fixture(generation, delay, ('events', 'drain', field), value, native_first=native_first)

    def alter(kind, data):
        if kind == 'lifecycle_observation' and data['sample']['observed_at'] == 10 * generation + delay:
            for name in ('before', 'after', 'drain'):
                key = 'skill_ready' if field == 'all_skills_not_ready' else 'mitigation_ready'
                data['events'][name][key] = False

    return fixture(alter, native_first=native_first)


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,field,value', QUALITY_CASES)
def test_drain_quality(generation, delay, field, value):
    with pytest.raises(audit.Refused, match='event_diagnostic'):
        audit.check_stream(*quality_fixture(generation, delay, field, value))


MARK_QUALITY_CASES = [
    (delay, field, value) for delay in (1, 2, 5)
    for field, value in (('mitigation_ready', False), ('skill_ready', False))
] + [
    (2, 'mitigation_ready', DROP), (2, 'mitigation_ready', 1),
    (2, 'skill_ready', DROP), (2, 'skill_ready', 1), (2, 'skill_unknown', DROP),
    (2, 'mitigation_unknown', True), (2, 'skill_unknown', True), (2, 'skill_unknown', 0),
    (2, 'shield_unknown', True), (2, 'damage_unknown', True), (2, 'engagement_unknown', True),
    (2, 'mitigation_error', 'failed'), (2, 'quality_contract_version', 2),
    (2, 'source_character_uid_ready', False), (2, 'character_lifecycle_ready', False),
    (2, 'enemy_entry_ready', False), (2, 'enemy_entry_unknown', True),
    (2, 'damage_settlement_unlocalized_unknown', True), (2, 'unknown_sources', ['unknown']),
    (2, 'damage_settlement_source_issues', ['unknown']),
    (2, 'engagement_unknown_sources', ['unknown']),
    (2, 'mitigation_diagnostics', dict(no_event_ready=True, factory_ready=True, factory_error='failed')),
]


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('side', ['before', 'after'])
@pytest.mark.parametrize('delay,field,value', MARK_QUALITY_CASES)
def test_physical_mark_quality(generation, side, delay, field, value):
    args = owner_fixture(generation, delay, ('events', side, field), value)
    with pytest.raises(audit.Refused, match='event_diagnostic'):
        audit.check_stream(*args)


@pytest.mark.parametrize('change', [None, 'published', 'archive_ready', 'lifecycle_summary'])
def test_production_replay_checks_full_records(change):
    from capture_battles import BattleSessions, observation_from_json
    from test_replay_terminal_outcome import scenario

    # Use a complete recorded lifecycle and its pending-to-confirmed ACK, with
    # a publication from the real reducer at the second physical sample.
    records = scenario(confirmed=True)
    sessions = BattleSessions(records[0]['data']['feed'])
    for record in records[1:3]:
        sessions.consume(observation_from_json(record['data']))
    records.insert(3, dict(kind='published', data=dict(session=sessions.battle_id,
                                                       statistics=sessions.adapter.result())))
    if change:
        entry = next(record['data'] for record in records if record['kind'] == change)
        entry['statistics']['rows']['a']['healing'] = 123
    raw = b''.join(json.dumps(record).encode() + b'\n' for record in records)
    if change:
        with pytest.raises(audit.Refused, match='journal_replay_mismatch'):
            audit.check_production_replay(raw)
    else:
        audit.check_production_replay(raw)


@pytest.mark.parametrize('delay', [2, 5, 6], ids=['first', 'second', 'refresh'])
@pytest.mark.parametrize('field,value', DAMAGE_CASES)
def test_published_settlement(delay, field, value):
    with pytest.raises(audit.Refused, match='published_damage'):
        audit.check_stream(*publication_fixture(delay, field, value))


@pytest.mark.parametrize('field', ['damage', 'settled_damage.known_hp_damage', 'settled_damage.observed_hits'])
def test_published_settlement_before_hit(field):
    with pytest.raises(audit.Refused, match='premature_damage'):
        audit.check_stream(*publication_fixture(1, field, 153))


@pytest.mark.parametrize('case,reason', [
    ('global_total', 'published_damage'), ('sum_damage', 'published_damage'),
    ('native_rows', 'published_damage'), ('sample_rows', 'published_damage'),
    ('both_rows', 'published_damage'), ('coverage', 'archive_coverage'),
])
def test_published_settlement_counters(case, reason):
    def alter(kind, data):
        if kind == 'lifecycle_observation' and data['sequence'] == 2 and case in ('sample_rows', 'both_rows'):
            data['sample'] = copy.deepcopy(data['sample'])
            data['sample']['rows'][0]['damage'] = 306
        if kind == 'published' and data['observed_at'] == 12:
            if case == 'coverage':
                data['statistics']['coverage_start'] = 0.13
                data['statistics']['rows'][audit.ACTOR]['lifecycle_presence_complete'] = False
            elif case in ('native_rows', 'both_rows'):
                data['native_rows'][0]['damage'] = 306
            elif case != 'sample_rows':
                data[case] = 306

    with pytest.raises(audit.Refused, match=reason):
        audit.check_stream(*fixture(alter))


SUMMARY_CASES = ['missing', 'duplicate', 'late_observation', 'after_coverage', 'battle_id', 'event_status',
                 'event_error', 'missing_error', 'ack', 'pending', 'watermark', 'statistics',
                 'state', 'connection', 'reason']


def summary_fixture(case, *, native_first=False):
    def alter(kind, data):
        if kind != 'lifecycle_summary':
            return
        if case in ('battle_id', 'event_status', 'event_error', 'state', 'connection', 'reason'):
            data[case] = 'error'
        elif case == 'missing_error':
            del data['event_error']
        elif case == 'ack':
            data['metadata']['terminal_ack_status'] = 'pending'
        elif case == 'pending':
            data['metadata']['terminal_pending'] = 0
        elif case == 'watermark':
            data['metadata']['event_source_final_watermark']['sequence'] -= 1
        elif case == 'statistics':
            data['statistics']['rows'][audit.ACTOR]['damage'] = 153

    args = fixture(alter, native_first=native_first)
    lines = args[0].splitlines(keepends=True)
    if case == 'missing':
        del lines[-3]
    elif case == 'duplicate':
        lines.insert(-2, lines[-3])
    elif case == 'late_observation':
        idle = dict(kind='waiting', feed='case', sequence=7, generation=2)
        lines.insert(-2, json.dumps(dict(kind='lifecycle_observation', data=idle, wall=29)).encode() + b'\n')
    elif case == 'after_coverage':
        lines[-3], lines[-2] = lines[-2], lines[-3]
    args[0] = b''.join(lines)
    return args


@pytest.mark.parametrize('case', SUMMARY_CASES)
def test_lifecycle_summary_binding(case):
    with pytest.raises(audit.Refused, match='lifecycle_summary|duplicate_journal_marker'):
        audit.check_stream(*summary_fixture(case))


SEED_CASES = ['start', 'hit', 'both', 'missing', 'file', 'suffix']


def seed_fixture(generation, case, *, native_first=False):
    args = fixture(native_first=native_first)
    hit = args[1]['rounds'][generation - 1]
    if case == 'missing':
        del hit['start_status']['result']
    elif case == 'file':
        hit['hit_status']['result'] = LOADED.replace('scenario.json', 'another.json')
    elif case == 'suffix':
        hit['start_status']['result'] += '，seed=20261204'
    else:
        for phase in (('start', 'hit') if case == 'both' else (case,)):
            hit[phase + '_status']['result'] = LOADED.replace('20261203', '20261204')
    return args


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case', SEED_CASES)
def test_replay_seed_binding(generation, case):
    with pytest.raises(audit.Refused, match='replay_seed'):
        audit.check_stream(*seed_fixture(generation, case))


class TestDamageAudit(unittest.TestCase):
    def test_one_hit_and_valid_queued_second_hit(self):
        reports = audit.check_stream(*fixture())
        self.assertEqual([(x["observed_hits"], x["damage"], x["sequence_first"], x["sequence_last"])
                          for x in reports], [(1, 153, 1, 5), (2, 306, 6, 11)])
        self.assertEqual(reports[1]["hit_frames"], [769, 804])
        self.assertTrue(all(r["terminal_ack"] and r["archive_readback"] for r in reports))

    def test_damaged_or_truncated_journal(self):
        cases = fixture()
        with self.assertRaisesRegex(audit.Refused, "truncated_journal"):
            audit.check_stream(cases[0][:-1], *cases[1:])
        for raw in [b'{"kind":1,"kind":2}', b'{"wall":NaN}']:
            with self.assertRaises(audit.Refused):
                audit.decode(raw)

    def test_wrong_order_dropped_or_replayed_hit(self):
        for reason, modify in [
            ("duplicate_or_out_of_order_event", lambda e: e.update(sequence=10)),
            ("damage_not_reconciled", lambda e: e.update(hp_before=3700, hp_after=3547)),
            ("damage_identity", lambda e: e.update(source_character_uid="foreign")),
            ("damage_not_reconciled", lambda e: e.update(real_delta=-1)),
            ("damage_not_reconciled", lambda e: e.update(target_uid="unseen")),
            ("event_order", lambda e: e.update(frame=750)),
        ]:
            def alter(kind, data):
                if kind == "lifecycle_observation" and data["sequence"] == 6:
                    modify(data["events"]["drain"]["events"][0])
            with self.subTest(reason=reason), self.assertRaisesRegex(audit.Refused, reason):
                audit.check_stream(*fixture(alter))

    def test_history_disk_readback_requires_all_fields(self):
        args = fixture()
        args[4]["case:2"]["statistics"]["rows"][audit.ACTOR]["observed_damage"] = 153
        with self.assertRaisesRegex(audit.Refused, "archive_readback_mismatch"):
            audit.check_stream(*args)
        del args[4]["case:2"]
        with self.assertRaisesRegex(audit.Refused, "history_set"):
            audit.check_stream(*args)

    def test_final_coverage_must_be_verified(self):
        for reason, modify in [
            ("archive_coverage", lambda a: a["statistics"].update(coverage_start=0.13)),
            ("archive_lifecycle", lambda a: a["statistics"]["rows"][audit.ACTOR].update(
                lifecycle_terminal_complete=False)),
            ("archive_watermark", lambda a: a["metadata"]["native_counter_watermark"].update(sequence=0)),
            ("missing_terminal_ack", lambda a: a["metadata"].update(terminal_pending=True)),
            ("archive_damage", lambda a: a["statistics"]["rows"][audit.ACTOR]["settled_damage"].update(
                unverified_hits=1)),
        ]:
            def alter(kind, data):
                if kind == "archive_ready" and data["generation"] == 2:
                    modify(data)
            with self.subTest(reason=reason), self.assertRaisesRegex(audit.Refused, reason):
                audit.check_stream(*fixture(alter))

    def test_controller_counter_disagreement_or_stale_timeline(self):
        args = fixture()
        args[1]["sandbox_leaves"][1]["status"]["damage"].update(events="1", actual="153")
        with self.assertRaisesRegex(audit.Refused, "inconsistent_hit_count"):
            audit.check_stream(*args)
        args = fixture()
        args[5]["damage_hits"][0]["value"] = 306
        with self.assertRaisesRegex(audit.Refused, "first_timeline"):
            audit.check_stream(*args)

    def test_reject_post_exit_archive_or_error(self):
        args = fixture()
        args[-1] = 27*10**9
        with self.assertRaisesRegex(audit.Refused, "journal_time"):
            audit.check_stream(*args)

        def alter(kind, data):
            if kind == "history_saved":
                data["written"] = False
        with self.assertRaisesRegex(audit.Refused, "history_not_saved"):
            audit.check_stream(*fixture(alter))

    def test_invalid_reference_rejected_before_open(self):
        with self.assertRaises(audit.Refused):
            audit.audit("../run")
        with self.assertRaisesRegex(audit.Refused, "one_root_required"):
            audit.audit("00000000-0000-0000-0000-000000000000", run_dir=".", run_root=".")


@pytest.mark.parametrize('generation,fault', [(generation, fault) for generation in (1, 2) for fault in [
    'before_first_time', 'before_first_frame', 'first_same_frame_conflict',
    'within_batch_same_frame_conflict', 'next_batch_same_frame_conflict',
    'next_batch_time_reversal', 'missing', 'negative', 'bool', 'infinite', 'nan',
] if generation == 2 or not fault.startswith('next_batch')])
def test_battle_clock_rejects_invalid_or_regressing_events(generation, fault):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['generation'] != generation:
            return
        events = data['events']['drain']['events']
        if data['sequence'] == (generation - 1) * 3 + 2:
            if fault == 'before_first_time': events[0]['game_time'] = 0.01
            elif fault == 'before_first_frame': events[0].update(frame=0, game_time=1/32)
            elif fault == 'first_same_frame_conflict': events[0].update(frame=1, game_time=1)
            elif fault == 'within_batch_same_frame_conflict': events[1]['frame'] = events[0]['frame']
            elif fault == 'missing': del events[0]['game_time']
            elif fault == 'negative': events[0]['game_time'] = -1
            elif fault == 'bool': events[0]['game_time'] = True
            elif fault == 'infinite': events[0]['game_time'] = float('inf')
            elif fault == 'nan': events[0]['game_time'] = float('nan')
        if data['sequence'] == (generation - 1) * 3 + 3:
            if fault.startswith('next_batch'):
                if events:
                    event = events[0]
                else:
                    # A no-event read cannot reset the last observed event clock.
                    return
                event.update(frame=769, game_time=26 if fault.endswith('conflict') else 1)

    with pytest.raises(audit.Refused, match='event_clock|event_order|invalid_number'):
        audit.check_stream(*fixture(alter))


@pytest.mark.parametrize('mode', ['same_frame', 'equal_time', 'new_battle_reset'])
def test_battle_clock_accepts_equal_points_and_resets_per_battle(mode):
    def alter(kind, data):
        if kind != 'lifecycle_observation':
            return
        events = data['events']['drain']['events']
        if not events or data['sequence'] % 3 != 2:
            return
        if mode == 'same_frame':
            events[0].update(frame=1, game_time=1/32)
        elif mode == 'equal_time':
            events[0]['game_time'] = 1/32
    rows = audit.check_stream(*fixture(alter))
    assert [row['damage'] for row in rows] == [153, 306]
    assert [row['sequence_first'] for row in rows] == [1, 6]


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('fault', ['earlier_frame', 'earlier_time', 'same_frame_conflict'])
def test_new_event_cannot_precede_previous_empty_read(generation, fault):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['generation'] != generation:
            return
        batch = data['events']['drain']['events']
        if not batch or batch[0]['kind'] != 'enemy_enter':
            return
        event = batch[0]
        if fault == 'earlier_frame': event.update(frame=115, game_time=115/32)
        elif fault == 'earlier_time': event['game_time'] = 115/32
        else: event['frame'] = 116
    with pytest.raises(audit.Refused, match='event_clock_order|event_order'):
        audit.check_stream(*fixture(alter, empty_read=True))


@pytest.mark.parametrize('fault', ['earlier_frame', 'earlier_time', 'same_frame_conflict'])
def test_new_event_cannot_precede_previous_nonempty_read(fault):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['sequence'] != 6:
            return
        event = data['events']['drain']['events'][0]
        if fault == 'earlier_frame': event['frame'] = 769
        elif fault == 'earlier_time': event['game_time'] = 770/32 - 0.01
        else: event['frame'] = 770
    with pytest.raises(audit.Refused, match='event_clock_order|event_order'):
        audit.check_stream(*fixture(alter))


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('mode', ['equal_point', 'equal_time'])
def test_previous_empty_read_allows_equal_clock(generation, mode):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['generation'] != generation:
            return
        batch = data['events']['drain']['events']
        if batch and batch[0]['kind'] == 'enemy_enter':
            if mode == 'equal_point': batch[0]['frame'] = 116
            batch[0]['game_time'] = 116/32
    rows = audit.check_stream(*fixture(alter, empty_read=True))
    assert [row['damage'] for row in rows] == [153, 306]
    assert [row['sequence_first'] for row in rows] == [1, 6]


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('fault', ['sample_clock', 'mark_binding', 'drain_binding',
                                  'mark_sequence', 'drain_clock', 'missing_sample',
                                  'regressing_sample', 'same_frame_sample_conflict'])
def test_later_empty_read_requires_verified_sample_and_marks(generation, fault):
    def alter(kind, data):
        if kind != 'lifecycle_observation' or data['generation'] != generation:
            return
        ev = data['events']
        if ev['drain']['frame'] != 116:
            return
        if fault == 'sample_clock': data['sample']['game_time'] += 1
        elif fault == 'mark_binding': ev['after']['source_build'] = 'foreign'
        elif fault == 'drain_binding': ev['drain']['source_build'] = 'foreign'
        elif fault == 'mark_sequence': ev['after']['sequence'] += 1
        elif fault == 'drain_clock': ev['drain']['game_time'] += 1
        elif fault == 'missing_sample': del data['sample']
        else:
            # The first read was frame 1, time 1/32. This is internally
            # consistent but contradicts that previously confirmed waterline.
            clock = dict(frame=0, game_time=0) if fault == 'regressing_sample' else dict(frame=1, game_time=2/32)
            for point in (data['sample'], ev['before'], ev['after'], ev['drain']):
                point.update(clock)
    with pytest.raises(audit.Refused, match='invalid_sample_read|event_clock_order|event_order'):
        audit.check_stream(*fixture(alter, empty_read=True))


if __name__ == "__main__":
    unittest.main()
