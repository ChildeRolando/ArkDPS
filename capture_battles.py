"""Capture the product lifecycle path for deterministic replay and live QA.

This module observes only. Stage entry/deployment/pause stay with MAA or the
player. A capture does not claim that unknown results or practice flags are zero.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from itertools import chain
import json
from pathlib import Path
import time

from battle_lifecycle import BattleObservation, BattleRuntime, BattleSessions, MappingRetry
from collector import Collector, BattleChanged, DEFAULT_ADB, DEFAULT_SERIAL
from desktop_audit import CAPTURE_NAME, DesktopAuditReader
from roster import CharacterEntry, RosterSnapshot
from event_capture import CaptureRetry
from event_probe import native_queue_reset_receipt, unique_message_fields
from log_context import LogContext
from snapshot_adapter import AdapterError, MappingUnavailable


def capture(seconds, output, adb=DEFAULT_ADB, serial=DEFAULT_SERIAL):
    """Snapshot diagnostic via the production session, with the original journal.

    This adapter changes only the evidence envelope. CollectionSession owns
    connection/cleanup, BattleRuntime commits observations, and BattleSessions
    alone selects terminal evidence. No second snapshot or finish loop lives here.
    """
    from collection_session import CollectionSession

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    runtime = BattleRuntime()
    session = None
    deadline = time.monotonic() + seconds
    reconnect_at = 0.
    summary = dict(feed=runtime.feed.id, samples=0, archives=0, errors=0,
                   adb=adb, serial=serial)
    with (output / 'observations.jsonl').open('x', encoding='utf-8') as stream:
        def write(record):
            stream.write(json.dumps(record, ensure_ascii=False, default=sorted) + '\n')
            stream.flush()

        context = LogContext(Path(__file__).resolve().parent / 'runtime',
            connection_override=dict(platform='mumu', adb_path=adb, serial=serial, auto_detect=False),
            layout_override=dict(event_observation=False))
        header = context.header('lifecycle_capture', debug_mode=True)
        write({'header': {**summary, 'log_header': header['data']}})

        pending_records = []

        def flush_records():
            if runtime.sessions.connection == 'disconnected':
                for record in reversed(pending_records):
                    if 'observation' in record:
                        record['connection'] = 'disconnected'
                        break
            for record in pending_records:
                write(record)
            pending_records.clear()

        def audit(kind, data):
            # Keep old raw observations and archive schema, without deriving
            # lifecycle facts from published/display samples.
            if kind == 'lifecycle_observation':
                pending_records.append({'observation': asdict(data)})
            elif kind == 'archive_ready':
                summary['archives'] += 1
                pending_records.append({'archive_ready': data})
            elif kind == 'event_capture_segment':
                pending_records.append({'event_capture_segment': data})
            elif kind == 'connected':
                diagnostics = data['diagnostics']
                write({'connected': dict(pid=data['pid'],
                    process_instance=data.get('process_instance'),
                    version=diagnostics.get('version_actual'),
                    environment=context.update_environment(diagnostics))})

        # Even a zero-duration/never-connected diagnostic records its final
        # disconnect through the same Runtime commit owner.
        runtime.record = lambda observation: audit('lifecycle_observation', observation)
        try:
            while time.monotonic() < deadline:
                if session is None:
                    if time.monotonic() < reconnect_at:
                        time.sleep(.2)
                        continue
                    session = CollectionSession(adb, serial, collector=Collector(adb, serial),
                                                frida_remote=None, audit=audit)
                    session.enable_lifecycle(runtime)
                    try:
                        session.connect()
                        print('lifecycle_ready', flush=True)
                    except Exception as exc:
                        summary['errors'] += 1
                        runtime.disconnected(str(exc))
                        write({'connection': 'disconnected', 'error': str(exc), 'phase': 'connect'})
                        # A cleanup failure must retain this owner and abort,
                        # rather than constructing a replacement session.
                        session.close()
                        flush_records()
                        session = None
                        reconnect_at = time.monotonic() + 2
                        continue
                try:
                    session.read()
                except CaptureRetry as exc:
                    if isinstance(exc, MappingRetry):
                        for record in pending_records:
                            raw = record.get('observation') or {}
                            if raw.get('sequence') == exc.observation.sequence:
                                record['retry'] = str(exc)
                                break
                    pending_records.append({'retry': str(exc)})
                except Exception as exc:
                    summary['errors'] += 1
                    write({'error': str(exc)})
                    if isinstance(exc, (BattleChanged, OSError)):
                        session.close()
                        write({'connection': 'disconnected'})
                        session = None
                        reconnect_at = time.monotonic() + 2
                # Count accepted sample observations, not failed mapping attempts
                # or terminal/display publications. The replay uses the same rule.
                summary['samples'] += sum(int((r.get('observation') or {}).get('kind') == 'sample'
                    and 'retry' not in r) for r in pending_records)
                flush_records()
                time.sleep(.2)
        finally:
            try:
                if session is not None:
                    session.close()
                else:
                    runtime.disconnected('capture_stopped')
            finally:
                flush_records()
                summary['last_state'] = runtime.sessions.live()
                write({'summary': summary})
                (output / 'summary.json').write_text(
                    json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    return summary


_OBSERVED_HEALING_DERIVED_METRICS = frozenset({
    'observed_healing_total', 'observed_healing_complete', 'observed_recent_healing',
    'observed_recent_healing_window', 'observed_recent_healing_complete',
})
_LIFECYCLE_DERIVED_METRICS = frozenset({
    'lifecycle_presence_seconds', 'lifecycle_presence_complete',
    'lifecycle_presence_window', 'lifecycle_terminal_complete', 'observed_healing_window',
})
_OPTIONAL_DERIVED_METRICS = _OBSERVED_HEALING_DERIVED_METRICS | _LIFECYCLE_DERIVED_METRICS | frozenset({
    'mitigation_rate', 'mitigation_before', 'mitigation_after', 'mitigation_unknown_reason',
    'observed_mitigation_rate', 'observed_mitigation_before', 'observed_mitigation_after',
    'mitigation_matched_hits',
    'observed_skill_damage', 'observed_non_skill_damage',
    'observed_skill_damage_effective', 'observed_non_skill_damage_effective',
    'partial_damage',
})
_TERMINOLOGY_REASON_FIELDS = {
    'mitigation_unknown_reason', 'overkill_unknown_reason', 'skill_split_reason',
}
_LEGACY_REASON_TEXT = {
    '事件观测未建立': '事件观察未建立',
    '未观测到弹药技能的实际结束': '未观察到弹药技能的实际结束',
    '未观测到技能效果的实际结束': '未观察到技能效果的实际结束',
}
_INITIAL_SKILL_REASON = '部分命中的采集起点技能状态未确认'
_OLD_MITIGATION_REASON = '部分命中缺少同一次结算的公式前后值或归属'
_MATCHED_MITIGATION_REASON = '已记录命中的公式前后值均已配对，整局事件覆盖未确认'


def _same_json(actual, recorded):
    return json.dumps(actual, sort_keys=True) == json.dumps(recorded, sort_keys=True)


def _recorded_settlement(lane, recorded):
    if not isinstance(lane, dict) or not isinstance(recorded, dict):
        return lane
    out = dict(lane)
    # HP source provenance was added after the first capability-three journal.
    # Old records omit it; a record that contains it must compare it exactly.
    if 'hp_evidence' not in recorded:
        out.pop('hp_evidence', None)
    if 'skill_initial_unknown_reason_codes' not in recorded:
        out.pop('skill_initial_unknown_reason_codes', None)
        initial_hits = lane.get('skill_initial_unknown_hits')
        if (lane.get('skill_split_reason') == _INITIAL_SKILL_REASON
                and recorded.get('skill_split_reason') is None
                and lane.get('skill_split_complete') is False
                and type(initial_hits) is int and initial_hits > 0
                and recorded.get('skill_initial_unknown_hits') == initial_hits):
            if 'skill_split_reason' in recorded:
                out['skill_split_reason'] = None
            else:
                out.pop('skill_split_reason')
    hits = lane.get('observed_hits')
    matched = lane.get('mitigation_matched_hits')
    if (lane.get('mitigation_reason') == _MATCHED_MITIGATION_REASON
            and recorded.get('mitigation_reason') == _OLD_MITIGATION_REASON
            and type(hits) is int and hits > 0 and type(matched) is int and matched == hits
            and lane.get('mitigation_complete') is False and lane.get('complete') is False
            and 'mitigation_unverified_share' in lane and lane['mitigation_unverified_share'] is None):
        out['mitigation_reason'] = _OLD_MITIGATION_REASON
    return out


def _recorded_metrics(row, recorded, *, optional=True):
    if not isinstance(row, dict) or not isinstance(recorded, dict):
        return row
    # Both ordinary and scoped old journals predate these derived values.
    # A new journal that supplies any of them still verifies it exactly.
    optional_metrics = (_OPTIONAL_DERIVED_METRICS if optional else
                        _OBSERVED_HEALING_DERIVED_METRICS | _LIFECYCLE_DERIVED_METRICS)
    out = {key: value for key, value in row.items()
           if key not in optional_metrics or key in recorded}
    # Boss rows also expose the same settlement lane directly.
    if 'hp_evidence' not in recorded:
        out.pop('hp_evidence', None)
    if 'settled_damage' in row:
        out['settled_damage'] = _recorded_settlement(row['settled_damage'], recorded.get('settled_damage'))
    if 'partial_damage' in out and isinstance(recorded.get('partial_damage'), dict):
        # Modern partial rows mirror the same settlement evidence. Apply only
        # its guarded diagnostic-version comparison, never numeric repair.
        out['partial_damage'] = _recorded_settlement(row['partial_damage'], recorded['partial_damage'])
    if 'boss_damage' in row:
        out['boss_damage'] = _recorded_metrics(row['boss_damage'], recorded.get('boss_damage'), optional=optional)
    return out


def _published_statistics(actual, recorded, version):
    """Old live views predate short rate windows. Never drop a recorded value."""
    if version == 1 and isinstance(actual, dict) and isinstance(recorded, dict):
        rows, old = actual.get('rows'), recorded.get('rows')
        if isinstance(rows, dict) and isinstance(old, dict):
            legacy = {}
            for key, row in rows.items():
                target = old.get(key)
                if isinstance(target, dict) and 'short_damage_window' not in target and 'short_damage_window' in row:
                    row = {k: v for k, v in row.items() if k != 'short_damage_window'}
                legacy[key] = row
            actual = dict(actual, rows=legacy)
    return _same_statistics(actual, recorded)


def _same_statistics(actual, recorded):
    if isinstance(actual, dict) and isinstance(recorded, dict):
        if actual.get('atomic_hp_settlement_version') == 8:
            return _same_json(actual, recorded)
        rows, recorded_rows = actual.get('rows'), recorded.get('rows')
        if isinstance(rows, dict) and isinstance(recorded_rows, dict):
            # Older journals can omit derived metrics. Check every value the
            # writer recorded, including optional fields when present.
            actual = dict(actual, rows={
                owner: _recorded_metrics(row, recorded_rows.get(owner) or {})
                for owner, row in rows.items()
            })
            recorded = dict(recorded, rows={
                owner: {
                    key: _LEGACY_REASON_TEXT.get(value, value)
                    if key in _TERMINOLOGY_REASON_FIELDS and isinstance(value, str)
                    else value
                    for key, value in row.items()
                }
                for owner, row in recorded_rows.items()
            })
    return _same_json(actual, recorded)


def _recorded_player(player, recorded):
    if not isinstance(player, dict) or not isinstance(recorded, dict):
        return player
    out = dict(player)
    if 'skill_initialization' not in recorded:
        out.pop('skill_initialization', None)
    stats, old_stats = player.get('statistics'), recorded.get('statistics')
    if isinstance(stats, dict) and isinstance(old_stats, dict):
        if stats.get('atomic_hp_settlement_version') == 8:
            return player
        rows, old_rows = stats.get('rows'), old_stats.get('rows')
        if isinstance(rows, dict) and isinstance(old_rows, dict):
            out['statistics'] = dict(stats, rows={owner: _recorded_metrics(row, old_rows.get(owner), optional=False)
                                                 for owner, row in rows.items()})
    actors, old_actors = player.get('actor_ledgers'), recorded.get('actor_ledgers')
    if isinstance(actors, list) and isinstance(old_actors, list) and len(actors) == len(old_actors):
        out['actor_ledgers'] = [
            dict(actor, ledger=_recorded_settlement(actor['ledger'], old_actor.get('ledger')))
            if isinstance(actor, dict) and 'ledger' in actor and isinstance(old_actor, dict) else actor
            for actor, old_actor in zip(actors, old_actors)
        ]
    return out


def _recorded_multiplayer_scope(scope, recorded):
    if not isinstance(scope, dict) or not isinstance(recorded, dict):
        return scope
    players, old_players = scope.get('players'), recorded.get('players')
    if isinstance(players, list) and isinstance(old_players, list) and len(players) == len(old_players):
        return dict(scope, players=[_recorded_player(player, old_player)
                                    for player, old_player in zip(players, old_players)])
    return scope


def _recorded_multiplayer(scope, recorded):
    out = _recorded_multiplayer_scope(scope, recorded)
    if not isinstance(scope, dict) or not isinstance(recorded, dict):
        return out
    previous, old_previous = scope.get('previous_rounds'), recorded.get('previous_rounds')
    if isinstance(previous, list) and isinstance(old_previous, list) and len(previous) == len(old_previous):
        out = dict(out, previous_rounds=[_recorded_multiplayer_scope(prior, old_prior)
                                        for prior, old_prior in zip(previous, old_previous)])
    return out


def _same_lifecycle_state(actual, recorded, *, publication_version=2):
    if 'multiplayer' in actual:
        actual = dict(actual, multiplayer=_recorded_multiplayer(actual['multiplayer'], recorded.get('multiplayer')))
    sample, old_sample = actual.get('last_sample'), recorded.get('last_sample')
    if isinstance(sample, dict) and isinstance(old_sample, dict) and 'multiplayer' in sample:
        actual = dict(actual, last_sample=dict(sample, multiplayer=_recorded_multiplayer(
            sample['multiplayer'], old_sample.get('multiplayer'))))
    if 'statistics' in actual and 'statistics' in recorded:
        return (_published_statistics(actual['statistics'], recorded['statistics'], publication_version)
                and _same_json({key: value for key, value in actual.items() if key != 'statistics'},
                               {key: value for key, value in recorded.items() if key != 'statistics'}))
    return _same_json(actual, recorded)


def same_archive(actual, recorded):
    # Pre-history journals did not contain snapshot interval history. Keep
    # their existing evidence replayable; new journals verify the field too.
    if 'snapshot_intervals' not in recorded:
        actual = {key: value for key, value in actual.items() if key != 'snapshot_intervals'}
    return _same_lifecycle_state(actual, recorded)


def _replay_archive(sessions, pending, recorded, outcomes, *, explicit=False):
    """Replay the recorded transport decision after consuming the final tail.

    BattleSessions only consumes observations. In a live run BattleRuntime
    finishes the ACK afterwards, before CollectionSession hands off the archive.
    Older journals have no separate transport row. Keep this input explicit,
    and never treat replay as independent confirmation from the producer.
    """
    if not pending:
        return False
    actual = pending.pop(0)
    meta = actual.get('metadata') or {}
    # The damage wire is v8 for all ledger capabilities. A missing decision
    # must not downgrade an older capability to the legacy archive protocol.
    if (explicit or (actual.get('statistics') or {}).get('damage_settlement_version') == 8
            or meta.get('terminal_ack_status') != 'pending'):
        return actual if same_archive(actual, recorded) else None
    if not isinstance(recorded, dict) or not isinstance(recorded.get('metadata'), dict):
        return False
    status = recorded['metadata'].get('terminal_ack_status')
    final = meta.get('event_source_final_watermark')
    if (status not in ('confirmed', 'pending')
            or meta.get('event_source_prefix_complete') is not True
            or meta.get('terminal_pending') is not False
            or not isinstance(final, dict) or type(final.get('sequence')) is not int):
        return False
    current = sessions.battle_id == actual['battle_id'] and sessions.generation == actual['generation']
    if current and (sessions.metadata.get('terminal_ack_status') != 'pending'
                    or not _same_json(sessions.metadata.get('event_source_final_watermark'), final)):
        return False
    # pop_archives detached this reduced battle before transport confirmation.
    # A successor may already be live. Apply the production ACK transition to
    # the archive's own state, then strictly compare all remaining fields.
    owner = BattleSessions(sessions.feed_id)
    owner.battle_id, owner.generation = actual['battle_id'], actual['generation']
    owner.metadata = dict(meta)
    owner.terminal_acknowledged(status == 'confirmed')
    projected = dict(actual, metadata=owner.metadata,
                     event_status=owner.event_status, event_error=owner.event_error)
    if not same_archive(projected, recorded):
        return False
    if current:
        sessions.terminal_acknowledged(status == 'confirmed')
    outcomes.append(dict(generation=actual['generation'], sequence=final['sequence'],
                         status=status, source='archive_ready', transport_verified_by_replay=False))
    return projected


def _replayed(sessions, samples, archives, outcomes):
    result = dict(samples=samples, archives=archives, last_state=sessions.live())
    if outcomes:
        result['recorded_terminal_acks'] = outcomes
    return result


def replay(path):
    path = Path(path)
    match = CAPTURE_NAME.fullmatch(path.name)
    if match and match['part'] is not None and path.is_file():
        return _replay_segments(path, match['run'])
    with path.open(encoding='utf-8') as stream:
        return replay_journal(stream)


def replay_journal(stream):
    """Decode one open journal. Never discover adjacent files outside its digest."""
    first = stream.readline()
    if not first:
        raise ValueError('empty capture journal')
    row = json.loads(first, object_pairs_hook=unique_message_fields)
    if not isinstance(row, dict):
        raise ValueError('invalid capture journal header')
    lines = chain((first,), stream)
    if 'kind' in row:
        return replay_product(lines)
    return _replay_snapshots(lines)


def _replay_segments(path, run):
    segments = []
    for candidate in path.parent.glob(f'{run}-part-*.jsonl'):
        match = CAPTURE_NAME.fullmatch(candidate.name)
        if match and candidate.is_file():
            segments.append((int(match['part']), candidate))
    segments.sort()

    def lines():
        for _, segment in segments:
            with segment.open(encoding='utf-8') as stream:
                yield from stream

    if all(number == expected for expected, (number, _) in enumerate(segments, start=1)):
        return replay_product(lines())

    # Each segment starts its own enemy delta prefix. A retained tail can be
    # inspected even after the original lifecycle baseline has been removed.
    last_publication = None
    records = samples = 0
    reader = DesktopAuditReader()
    for line in lines():
        record = reader.restore(json.loads(line, object_pairs_hook=unique_message_fields))
        records += 1
        if record['kind'] == 'lifecycle_observation':
            samples += record['data']['kind'] == 'sample'
        elif record['kind'] == 'published':
            last_publication = record['data']
    return dict(coverage='retained_only', segments=[number for number, _ in segments],
                records=records, samples=samples, last_publication=last_publication)


_SNAPSHOT_RECORD_FIELDS = frozenset({
    'header', 'observation', 'event_capture_segment', 'archive_ready', 'summary',
})


def _replay_snapshots(lines):
    sessions = None
    pending = []
    outcomes = []
    samples = archives = 0
    finished = False
    seen_feeds = set()
    for line in lines:
        value = json.loads(line, object_pairs_hook=unique_message_fields)
        if not isinstance(value, dict) or 'kind' in value:
            raise ValueError('mixed or invalid snapshot journal')
        if len(_SNAPSHOT_RECORD_FIELDS.intersection(value)) > 1:
            raise ValueError('conflicting snapshot record fields')
        if finished:
            raise ValueError('records after capture summary')
        if 'header' in value:
            if sessions is not None:
                raise ValueError('duplicate capture header')
            sessions = BattleSessions(value['header']['feed'])
            seen_feeds.add(sessions.feed_id)
        elif 'event_capture_segment' in value:
            sessions = _replay_capture_segment(sessions, value['event_capture_segment'], seen_feeds)
            pending.extend(sessions.pop_archives())
        elif 'observation' in value:
            raw = value['observation']
            try:
                sessions.consume(observation_from_json(raw))
            except MappingUnavailable:
                if 'retry' not in value:
                    raise
            else:
                samples += int(raw['kind'] == 'sample')
            if 'connection' in value:
                sessions.connection = value['connection']
            pending.extend(sessions.pop_archives())
        elif 'archive_ready' in value:
            if not _replay_archive(sessions, pending, value['archive_ready'], outcomes):
                raise ValueError('archive differs from replayed lifecycle/statistics')
            archives += 1
        elif 'summary' in value:
            expected = value['summary']
            if (samples != expected['samples'] or archives != expected['archives'] or
                    not _same_lifecycle_state(sessions.live(), expected['last_state'])):
                raise ValueError('summary differs from replay')
            finished = True
    if sessions is None or pending or not finished:
        raise ValueError('missing header, summary or archive handoff')
    return _replayed(sessions, samples, archives, outcomes)


def observation_from_json(raw):
    raw = dict(raw)
    roster = raw.get('roster')
    if roster is not None:
        raw['roster'] = RosterSnapshot(
            frame=roster['frame'], entries=tuple(CharacterEntry(**entry) for entry in roster['entries']),
            present_unique_ids=frozenset(roster['present_unique_ids']),
            present_known=roster['present_known'], local_player_side=roster.get('local_player_side'))
    return BattleObservation(**raw)


def _replay_capture_segment(sessions, data, seen_feeds):
    if (sessions is None or not isinstance(data, dict)
            or data.get('previous_feed') != sessions.feed_id
            or not isinstance(data.get('feed'), str) or data['feed'] in seen_feeds):
        raise ValueError('invalid capture segment handoff')
    queue_reset, queue_gap = data.get('queue_reset'), data.get('queue_gap')
    if data.get('reason') in ('mumu_observer_reconnected', 'pc_observer_reconnected'):
        if (set(data) != {'reason', 'previous_feed', 'feed'} or not data['feed']
                or sessions.latest_sample is None or sessions.state not in ('playing', 'frozen')):
            raise ValueError('invalid capture segment handoff')
    elif data.get('reason') == 'native_event_queue_reset':
        if 'revision' in data or not native_queue_reset_receipt(queue_reset):
            raise ValueError('invalid capture segment handoff')
        if 'queue_gap' in data and (queue_gap is None or not _same_json(queue_gap, sessions.queue_recovery_gap(queue_reset))):
            raise ValueError('invalid capture segment queue gap')
    elif ('queue_reset' in data or 'queue_gap' in data or type(data.get('revision')) is not int
          or not 1 <= data['revision'] <= 2147483647):
        raise ValueError('invalid capture segment handoff')
    successor = sessions.next_capture_segment(data.get('reason'), data['feed'], queue_reset=queue_reset,
                                              queue_gap=queue_gap)
    seen_feeds.add(successor.feed_id)
    return successor


def _replay_terminal_ack(sessions, decision, delivered):
    # A local disposition is a separate input to replay. Neither the saved
    # archive nor the fact that the reducer finished proves a producer ACK.
    if sessions is None or not isinstance(decision, dict):
        raise ValueError('unexpected terminal ACK decision')
    meta = sessions.metadata
    final = meta.get('event_source_final_watermark')
    if (sessions.battle_id in delivered or not isinstance(final, dict)
            or meta.get('event_source_prefix_complete') is not True
            or meta.get('terminal_ack_status') != 'pending'
            or type(decision.get('confirmed')) is not bool
            or decision.get('feed') != sessions.feed_id
            or any(type(decision.get(key)) is not int or decision[key] != value
                   for key, value in (('version', 1), ('generation', sessions.generation),
                                      ('observation', sessions.sequence), ('through', final.get('sequence'))))):
        raise ValueError('unbound terminal ACK decision')
    sessions.terminal_acknowledged(decision['confirmed'])


class ProductReplay:
    """One offline lifecycle consumer, shared by product replay and ledger audits."""

    def __init__(self):
        self.reader = DesktopAuditReader()
        self.sessions = None
        self.pending = []
        self.samples = self.archives = 0
        self.delivered = set()
        self.finished = False
        self.failures = 0
        self.seen_feeds = set()
        self.outcomes = []
        self.explicit_ack = False
        self.publication_version = 1

    def ingest(self, record):
        """Return the computed archive only after its recorded handoff agrees."""
        if (not isinstance(record, dict) or not isinstance(record.get('kind'), str)
                or 'data' not in record or _SNAPSHOT_RECORD_FIELDS.intersection(record)):
            raise ValueError('mixed or invalid product journal')
        record = self.reader.restore(record)
        sessions = self.sessions
        kind, data = record['kind'], record['data']
        if ((kind == 'log_header' and data.get('debug_mode') is False)
                or (kind == 'debug_mode' and data.get('enabled') is False)):
            raise ValueError('详细采样未覆盖日志全程，无法完整回放。请在复现前开启调试模式。')
        if kind == 'lifecycle_header':
            if sessions is not None:
                raise ValueError('duplicate lifecycle header')
            self.publication_version = data.get('publication_version', 1)
            if type(self.publication_version) is not int or self.publication_version not in (1, 2):
                raise ValueError('unsupported publication version')
            self.sessions = BattleSessions(data['feed'])
            self.seen_feeds.add(self.sessions.feed_id)
        elif kind == 'event_capture_segment':
            if self.finished or self.failures:
                raise ValueError('capture segment outside a valid lifecycle journal')
            self.sessions = _replay_capture_segment(sessions, data, self.seen_feeds)
        elif kind == 'terminal_ack_decision':
            if self.failures or self.finished:
                raise ValueError('terminal ACK outside an accepted lifecycle')
            _replay_terminal_ack(sessions, data, self.delivered)
            self.explicit_ack = True
        elif kind == 'lifecycle_observation':
            if sessions is None or self.finished:
                raise ValueError('observation outside lifecycle journal')
            observation = observation_from_json(data)
            if 'terminal_ack_decision_version' in (observation.events or {}):
                version = observation.events['terminal_ack_decision_version']
                if (type(version) is not int or version != 1 or observation.kind != 'end'
                        or 'terminal_tail_version' not in observation.events):
                    raise ValueError('invalid terminal ACK contract')
                self.explicit_ack = True
            try:
                sessions.consume(observation)
            except MappingUnavailable:
                return
            except (AdapterError, ValueError):
                # The following recorded gap must close the failed read. It
                # cannot publish a value or silently erase an archive signal.
                self.failures += 1
                return
            if observation.kind == 'gap':
                self.failures = 0
                if observation.reason == 'capture_stopped':
                    sessions.connection = 'disconnected'
            self.samples += int(observation.kind == 'sample')
        elif kind == 'archive_ready':
            # Live ownership lasts through terminal confirmation or retry.
            # A journal can record the decision after the last observation.
            if sessions is not None:
                hold = None
                if (sessions.battle_id != data.get('battle_id')
                        and sessions.metadata.get('terminal_ack_status') == 'pending'):
                    hold = (sessions.battle_id, sessions.metadata['event_source_final_watermark'])
                self.pending.extend(sessions.pop_archives(pending_terminal=hold))
            archive = _replay_archive(sessions, self.pending, data, self.outcomes, explicit=self.explicit_ack)
            if not archive:
                raise ValueError('archive differs from replayed lifecycle/events')
            self.delivered.add(data['battle_id'])
            self.archives += 1
            return archive
        elif kind == 'published':
            if (sessions is None or self.failures or not _published_statistics(
                    sessions.adapter.result(), data['statistics'], self.publication_version)):
                raise ValueError('published statistics differ from replay')
            if data['session'] != sessions.battle_id:
                raise ValueError('published battle ID differs from lifecycle')
        elif kind == 'lifecycle_summary':
            if self.finished:
                raise ValueError('duplicate lifecycle summary')
            if sessions is None or not _same_lifecycle_state(sessions.live(), data, publication_version=self.publication_version):
                raise ValueError('summary differs from replay')
            self.finished = True

    def finish(self):
        if (self.sessions is None or self.pending or self.sessions.pop_archives()
                or not self.finished or self.failures):
            raise ValueError('missing lifecycle header, summary or archive handoff')
        return _replayed(self.sessions, self.samples, self.archives, self.outcomes)


def replay_product(lines):
    """Verify the GUI/CLI journal, including event drains, publications and handoffs."""
    replay = ProductReplay()
    for line in lines:
        replay.ingest(json.loads(line, object_pairs_hook=unique_message_fields))
    return replay.finish()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=float, default=300)
    parser.add_argument('--output')
    parser.add_argument('--adb', default=DEFAULT_ADB)
    parser.add_argument('--serial', default=DEFAULT_SERIAL)
    parser.add_argument('--replay')
    args = parser.parse_args()
    if args.replay:
        result = replay(args.replay)
    else:
        if not args.output or args.seconds <= 0:
            parser.error('capture requires --output and positive --seconds')
        result = capture(args.seconds, args.output, args.adb, args.serial)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
