"""Join a quiescent event observer to frame-guarded native snapshots.

The observer must serialize marks with callback entry/exit and retain numbered
records until the host has committed the corresponding watermark.
"""
from atomic_hp import preflight_settlements
from collections import deque
from copy import deepcopy

from boss_catalog import capture_rank_catalog
from collector import BattleChanged, SampleUnavailable, UnsupportedVersion, read_counter_roster
from event_probe import ObserverReadRetry
from event_probe import (MUMU_C8_CONTRACT, NativePcBinding, NativePcProbeContract, _ROUND_START_BINDING, _ROUND_START_PREFIX_LIMIT,
                         atomic_hp_declared, atomic_hp_settlement_capability,
                         autochess_raw_read_scope, _round_start_integer, _valid_round_start_point,
                         native_battle_start_boundary, verified_native_battle_start,
                         bind_native_autochess_pair, contract_for)
from roster import RosterUnavailable
from event_stream import StreamGap, BarrierBusy, baseline_barrier, reducer_input
from snapshot_adapter import BattleStatisticsAdapter, FrameMismatch, MappingUnavailable


def apply_event_quality(statistics, payload, enemy_damage_quality, *, baseline_frame, initial_drain):
    """Apply the existing event-family quality rules to one scoped core."""
    if 'enemy_hp_mode' in payload:
        mode = payload['enemy_hp_mode']
        if mode not in ('events', 'snapshots'):
            raise ValueError('unsupported enemy HP collection mode')
        statistics.enemy_hp_mode = mode
    for source in payload.get('unknown_sources') or ():
        statistics.mark_overkill_unknown(source)
    for source in payload.get('engagement_unknown_sources') or ():
        statistics.mark_engagement_unknown(source)
    if payload['damage_unknown']:
        statistics.mark_all_overkill_unknown()
    if payload['engagement_unknown']:
        statistics.mark_all_engagement_unknown()
    if payload['shield_unknown']:
        statistics.mark_shields_unknown()
    if payload['skill_unknown']:
        statistics.mark_skill_unknown()
    if not payload['mitigation_ready'] or payload['mitigation_unknown']:
        statistics.mark_mitigation_unknown()
    if 'boss_damage_ready' in payload or statistics.boss_damage is not None:
        statistics.observe_boss_damage(complete=payload.get('boss_damage_ready') is True
                                       and not payload.get('boss_damage_unknown'))
    if 'enemy_entry_ready' in payload or 'enemy_entry_unknown' in payload:
        statistics.observe_enemy_entry(
            baseline_frame,
            complete=(payload.get('enemy_entry_ready') is True
                      and payload.get('enemy_entry_unknown') is not True
                      and (initial_drain
                           or statistics.enemy_entry_start_frame is not None)),
        )
    if payload.get('enemy_phase_unknown') or payload.get('enemy_phase_ready') is False:
        statistics.mark_enemy_phase_unknown()
    if 'enemy_state_ready' in payload or 'enemy_state_unknown' in payload:
        statistics.observe_enemy_state(
            baseline_frame,
            complete=(payload.get('enemy_state_ready') is True
                      and payload.get('enemy_state_unknown') is not True
                      and (initial_drain
                           or statistics.enemy_state_start_frame is not None)),
        )
    elif statistics.enemy_state_start_frame is not None:
        statistics.mark_enemy_state_unknown()
    if 'enemy_damage_ready' in enemy_damage_quality or statistics.enemy_damage is not None:
        statistics.observe_enemy_damage(complete=(
            enemy_damage_quality.get('enemy_damage_ready') is True
            and enemy_damage_quality.get('enemy_damage_unknown') is not True
            and (initial_drain or statistics.enemy_damage is not None)))


class CaptureRetry(RuntimeError):
    """No stable frame was obtained; queued events remain available."""


def confirm_sampling_mark(observer, opening, *, with_presence=False):
    """Close one acquisition without asking native sampling for another hook.

    Providers still return their own independently verified closing mark. The
    ordinary barrier below remains the authority for matching clocks/scopes.
    """
    name = 'confirm_mark_with_presence' if with_presence else 'confirm_mark'
    confirm = getattr(observer, name, None)
    if callable(confirm):
        return confirm(opening)
    return observer.mark_with_presence() if with_presence else observer.mark()


_ROUND_START_READ_SIZE = 2048


def _round_start_read_scope(payload):
    # Historical zero-origin frame fallback stays in the canonical parser.
    return autochess_raw_read_scope(payload)[1]


def _read_long_round_start_prefix(observer, sequence, batch, contract):
    point = batch.get('autochess_round_start')
    if (batch.get('autochess_round_start_events_complete') is not False
            or batch.get('autochess_round_start_events') != []
            or not _valid_round_start_point(point) or not _round_start_integer(sequence)
            or not _ROUND_START_READ_SIZE < sequence - point['sequence'] <= _ROUND_START_PREFIX_LIMIT):
        return batch
    read_range = getattr(observer, 'read_round_start_range', None)
    if not callable(read_range):
        raise StreamGap('event probe cannot read bounded AutoChess round-start prefixes')
    # PC binds these two fields in the host observer. Android replies carry
    # raw native roots, which the host checks against the independent sample.
    transport_keys = ('native_session', 'source_build')
    text_keys = ('native_stage_id', *(key for key in transport_keys
                 if isinstance(contract, NativePcProbeContract) or contract is MUMU_C8_CONTRACT or key in batch))
    if (any(not NativePcBinding._same(batch.get(key), point[key]) for key in _ROUND_START_BINDING)
            or any(not isinstance(batch.get(key), str) or not batch[key] for key in text_keys)):
        raise StreamGap('AutoChess round-start origin does not match its first read')
    scope = _round_start_read_scope(batch)
    if _round_start_read_scope(point) != scope:
        raise StreamGap('AutoChess round-start origin scope or accounts changed')
    binding_keys = (*_ROUND_START_BINDING, *transport_keys)
    records = []
    for after in range(point['sequence'], sequence, _ROUND_START_READ_SIZE):
        through = min(after + _ROUND_START_READ_SIZE, sequence)
        try:
            chunk = read_range(after, through)
        except (ObserverReadRetry, BattleChanged, UnsupportedVersion, StreamGap):
            raise
        except (RuntimeError, TypeError, ValueError) as exc:
            raise StreamGap('could not read the AutoChess round-start event range') from exc
        if not isinstance(chunk, dict) or chunk.get('error') or chunk.get('stopped'):
            raise StreamGap('could not read the AutoChess round-start event range')
        if chunk.get('retry'):
            raise CaptureRetry('AutoChess round-start event range requires a new read')
        if (any((key in chunk) != (key in batch)
                or not NativePcBinding._same(chunk.get(key), batch.get(key)) for key in binding_keys)
                or _round_start_read_scope(chunk) != scope):
            raise StreamGap('AutoChess round-start event range changed its source or scope')
        events = chunk.get('events')
        if (not isinstance(events, list) or len(events) != through - after
                or any(not isinstance(event, dict) for event in events)):
            raise StreamGap('incomplete AutoChess round-start event range')
        records.extend(events)
    return dict(batch, autochess_round_start_events=records, autochess_round_start_events_complete=True)


def _same_battle_start_cursor(observer, lifetime, start):
    ack = getattr(observer, '_acknowledged_sequence', None)
    cursor = getattr(observer, '_committed_sequence', None)
    return (type(cursor) is int and cursor == start and type(ack) is int and ack == start
            and lifetime is not None and getattr(observer, '_cursor_lifetime', None) is lifetime
            and not getattr(observer, '_ack_error', None))


def _read_native_battle_start_prefix(observer, sequence, batch, contract, lifetime):
    """Read only (previous terminal, current mark], retaining the process-wide event IDs."""
    point = native_battle_start_boundary(batch)
    if point is None or not (isinstance(contract, NativePcProbeContract) or contract is MUMU_C8_CONTRACT):
        return batch
    committed = getattr(observer, '_committed_sequence', None)
    read_range = getattr(observer, 'read_round_start_range', None)
    start = point['sequence']
    prior_terminal = 'previous_terminal' in point
    if (type(committed) is not int or committed != start or not callable(read_range)
            or type(sequence) is not int or not start <= sequence <= start + _ROUND_START_PREFIX_LIMIT
            or (prior_terminal and not _same_battle_start_cursor(observer, lifetime, start))):
        return batch
    if any(key in batch and (type(batch[key]) is not int or batch[key] != sequence)
           for key in ('after', 'through')):
        raise StreamGap('native battle-start baseline range changed')
    records, contexts = [], []
    for after in range(start, sequence, _ROUND_START_READ_SIZE):
        through = min(sequence, after + _ROUND_START_READ_SIZE)
        page = read_range(after, through)
        if not isinstance(page, dict) or page.get('error') or page.get('stopped'):
            raise StreamGap('native battle-start prefix is unavailable')
        if page.get('retry'):
            raise CaptureRetry('native battle-start prefix requires retry')
        if (any(key in page and (type(page[key]) is not int or page[key] != value)
                for key, value in (('after', after), ('through', through)))
                or native_battle_start_boundary(page) != point
                or any(not NativePcBinding._same(page.get(key), batch.get(key))
                       for key in (*_ROUND_START_BINDING, 'native_session', 'source_build', 'damage_settlement_scope'))
                or not isinstance(page.get('events'), list)
                or len(page['events']) != through - after):
            raise StreamGap('native battle-start prefix binding or range changed')
        if prior_terminal and not _same_battle_start_cursor(observer, lifetime, start):
            raise StreamGap('native battle-start cursor changed during prefix read')
        records.extend(page['events'])
        # A native baseline is an empty (sequence, sequence] read. Its
        # diagnostic samples travel with the retained pages, never as hits.
        if (batch.get('atomic_hp_settlement_version') == 8 and not batch.get('hp_context')
                and isinstance(page.get('hp_context'), list)):
            contexts.extend(page['hp_context'])
    if contexts:
        batch = dict(batch, native_battle_start_hp_context=contexts)
    if prior_terminal:
        batch = dict(batch, native_battle_start_acknowledged_sequence=start)
    batch = dict(batch, native_battle_start_events=records,
                 native_battle_start_read_after=start, native_battle_start_read_through=sequence,
                 native_battle_start_committed_sequence=committed,
                 native_battle_start_events_complete=True)
    return batch


def read_event_batch(observer, sequence, *, baseline=False):
    contract = contract_for(observer)
    if (contract.bounded_reads_required
            and not (callable(getattr(observer, 'read_through', None))
                     and callable(getattr(observer, 'commit_events', None)))):
        raise StreamGap('event probe must support bounded reads and commit acknowledgements')
    try:
        read_baseline = getattr(observer, 'read_baseline', None) if baseline else None
        if callable(read_baseline):
            lifetime = getattr(observer, '_cursor_lifetime', None)
            batch = read_baseline(sequence)
            if not isinstance(batch, dict):
                raise StreamGap('invalid event baseline response')
            if any(isinstance(field, str) and field.startswith('native_battle_start_') for field in batch):
                raise StreamGap('producer supplied host-only native battle-start evidence')
            if not (batch.get('error') or batch.get('stopped') or batch.get('retry')):
                if batch.get('events') != []:
                    raise StreamGap('event baseline did not return an empty window')
                batch = _read_long_round_start_prefix(observer, sequence, batch, contract)
                batch = _read_native_battle_start_prefix(observer, sequence, batch, contract, lifetime)
        elif hasattr(observer, 'read_through'):
            batch = observer.read_through(sequence)
        else:
            batch = observer.drain()
        return dict(batch, probe_contract=contract.describe())
    except ObserverReadRetry as exc:
        raise CaptureRetry(str(exc)) from exc


def read_partial_scope_prefix(observer, after, evidence, sample, *, cursor_lifetime,
                              successor_tail=None, previous=None, closed_reset=False, compact_tail=False):
    """Read an owned current-scope prefix; neither baseline nor ACK is advanced.

    ``previous`` names the published capture's own accepted sample and mark.
    A prefix that begins with that owner's delayed old-scope tail is proved
    against it, so the strict current-window validator cannot mistake a real
    round transition for a foreign record.
    """
    from event_probe import (_PENDING_SCOPE_PAGE_SIZE, _ROUND_START_PREFIX_LIMIT,
                             _PENDING_SCOPE_BYTES, check_cursor_lifetime, verified_partial_scope_prefix)
    import json
    through = evidence.get('sequence')
    if (type(after) is not int or after < 0 or type(through) is not int
            or not after < through <= after + _ROUND_START_PREFIX_LIMIT):
        raise StreamGap('invalid retained partial prefix range')
    read_range = getattr(observer, 'read_round_start_range', None)
    if not callable(read_range):
        raise StreamGap('event probe cannot read retained partial prefixes')
    contract = contract_for(observer, sample)
    pages, records, cursor, size = [], [], after, 0
    while cursor < through:
        end = min(cursor + _PENDING_SCOPE_PAGE_SIZE, through)
        try:
            check_cursor_lifetime(observer, cursor_lifetime)
            batch = read_range(cursor, end)
            check_cursor_lifetime(observer, cursor_lifetime)
        except ObserverReadRetry as exc:
            raise CaptureRetry(str(exc)) from exc
        if isinstance(batch, dict) and batch.get('retry'):
            raise CaptureRetry('retained partial prefix read requires retry')
        if not isinstance(batch, dict) or not isinstance(batch.get('events'), list):
            raise StreamGap('invalid retained partial prefix reply')
        page = dict(after=cursor, through=end, batch=batch)
        try:
            size += len(json.dumps(page, ensure_ascii=True, allow_nan=False).encode('utf-8'))
        except (TypeError, ValueError, OverflowError) as exc:
            raise StreamGap('invalid retained partial prefix JSON') from exc
        if size > _PENDING_SCOPE_BYTES:
            raise StreamGap('retained partial prefix exceeds byte budget')
        pages.append(deepcopy(page))
        records.extend(batch['events'])
        cursor = end
    tx = dict(version=1, after=after, pages=pages)
    if closed_reset:
        from event_probe import verified_scope_successor_tail
        result = dict(evidence, closed_reset_prefix=tx)
        verified_scope_successor_tail(successor_tail['previous_sample'], successor_tail['accepted_mark'],
            sample, result, previous_sequence=after, previous_cursor=successor_tail.get('previous_cursor'),
            closed_reset=True)
        return result
    drain = dict(pages[-1]['batch'], events=records, probe_contract=contract.describe())
    if previous is not None:
        tx = dict(tx, version=2, previous=deepcopy(previous))
    result = dict(evidence, drain=drain, partial_scope_prefix=tx)
    if successor_tail is None:
        # The transaction stays at the accepted cursor; the validator returns
        # the head boundary, and install skips the owner's proved tail.
        verified_partial_scope_prefix(sample, result, previous_sequence=after)
    else:
        from event_probe import ScopeTailBudgetExceeded, compact_scope_tail_pages, verified_scope_successor_tail
        tx = result.pop('partial_scope_prefix')
        flat = {key: value for key, value in tx.items() if key != 'previous'}
        proof = dict(flat, **successor_tail)
        compact_tail = compact_tail or len(pages) > 1
        result['scope_successor_tail'] = proof
        while True:
            if compact_tail:
                proof.update(version=2, pages=compact_scope_tail_pages(pages, through))
                if 'window_pages' in proof:
                    proof['window_pages'] = compact_scope_tail_pages(successor_tail['window_pages'], through)
            try:
                if 'window_pages' not in successor_tail:
                    partition = verified_scope_successor_tail(successor_tail['previous_sample'],
                        successor_tail['accepted_mark'], sample, result, previous_sequence=after,
                        previous_cursor=successor_tail.get('previous_cursor'), _partition=True)
                    if partition['through'] < through:
                        # Fetch an exact source-owned short range. Do not slice a
                        # full raw page into a reply the source never supplied.
                        shorter = dict(evidence, sequence=partition['through'])
                        return read_partial_scope_prefix(observer, after, shorter, sample,
                            cursor_lifetime=cursor_lifetime, compact_tail=compact_tail,
                            successor_tail=dict(successor_tail, window_pages=deepcopy(pages)))
                verified_scope_successor_tail(successor_tail['previous_sample'], successor_tail['accepted_mark'],
                                              sample, result, previous_sequence=after,
                                              previous_cursor=successor_tail.get('previous_cursor'))
                return result
            except ScopeTailBudgetExceeded:
                if not compact_tail:
                    # The receiver measured the entire envelope, including
                    # the sample and both fences. Reuse the pages we acquired.
                    compact_tail = True
                    continue
            except StreamGap:
                pass
            break
        # The complete same-source prefix may instead prove that the new
        # combat already has real output. Neither validator permits a mix.
        result.pop('scope_successor_tail')
        result['partial_scope_prefix'] = flat
        verified_partial_scope_prefix(sample, result, previous_sequence=after)
    return result


def read_pending_scope_prefix(observer, anchor, evidence, sample, *, cursor_lifetime):
    """Acquire retained pages once; Sessions and multiplayer never read them."""
    from event_probe import (_verified_pending_scope_anchor, _PENDING_SCOPE_PAGE_SIZE,
                             verified_pending_scope_start, _ROUND_START_PREFIX_LIMIT, _PENDING_SCOPE_BYTES,
                             check_cursor_lifetime)
    check_cursor_lifetime(observer, cursor_lifetime)
    point, _, contract = _verified_pending_scope_anchor(anchor)
    after, through = anchor['sequence'], evidence['sequence']
    if (type(through) is not int or not after <= through <= after + _ROUND_START_PREFIX_LIMIT):
        raise StreamGap('pending scope prefix cursor is outside its budget')
    read_range = getattr(observer, 'read_round_start_range', None)
    if not callable(read_range):
        raise StreamGap('event probe cannot read retained pending scope prefixes')
    import json
    size = len(json.dumps(anchor, ensure_ascii=True, allow_nan=False).encode('utf-8'))
    pages, records = [], []
    while after < through:
        end = min(after + _PENDING_SCOPE_PAGE_SIZE, through)
        try:
            check_cursor_lifetime(observer, cursor_lifetime)
            batch = read_range(after, end)
            check_cursor_lifetime(observer, cursor_lifetime)
        except ObserverReadRetry as exc:
            raise CaptureRetry(str(exc)) from exc
        if isinstance(batch, dict) and batch.get('retry'):
            raise CaptureRetry('pending scope prefix read requires retry')
        if not isinstance(batch, dict) or not isinstance(batch.get('events'), list):
            raise StreamGap('invalid pending scope prefix reply')
        if len(batch['events']) != end - after:
            raise StreamGap('incomplete pending scope prefix reply')
        page = dict(after=after, through=end, batch=batch)
        try:
            size += len(json.dumps(page, ensure_ascii=True, allow_nan=False).encode('utf-8'))
        except (ValueError, TypeError, OverflowError) as exc:
            raise StreamGap('invalid pending scope raw JSON') from exc
        if size > _PENDING_SCOPE_BYTES:
            raise StreamGap('pending scope prefix exceeds byte budget')
        pages.append(deepcopy(page))
        records.extend(batch['events'])
        after = end
    # Empty ranges still use a real raw read at the current endpoint, not a
    # new baseline that could exclude the first later hit.
    try:
        check_cursor_lifetime(observer, cursor_lifetime)
        batch = pages[-1]['batch'] if pages else read_range(after, through)
        check_cursor_lifetime(observer, cursor_lifetime)
    except ObserverReadRetry as exc:
        raise CaptureRetry(str(exc)) from exc
    if not isinstance(batch, dict) or batch.get('retry'):
        raise CaptureRetry('pending scope empty range requires retry')
    if not pages and batch.get('events') != []:
        raise StreamGap('pending scope empty range returned an unexpected prefix')
    result = dict(evidence, drain=dict(batch, events=records, probe_contract=contract.describe()),
                  pending_scope_start=dict(version=1, anchor=deepcopy(anchor), pages=pages))
    checked = dict(sample, native_session=sample.get('native_session', sample.get('session')))
    verified_pending_scope_start(checked, result, previous_sequence=anchor['sequence'])
    return result


def acknowledge_event_batch(observer, sequence):
    """Confirm a host-owned prefix, returning False for an uncertain response.

    The producer must bind commits to their stream, or never reuse sequence
    numbers within an observer lifetime. A separate mark is not a transaction
    that can bind a later integer-only commit across a producer-side reset.
    """
    if contract_for(observer).bounded_reads_required and not callable(getattr(observer, 'commit_events', None)):
        raise StreamGap('event probe must support commit acknowledgements')
    if hasattr(observer, 'commit_events'):
        try:
            # Older providers signal success with None; supported observers
            # return False when the producer has not confirmed this prefix.
            return observer.commit_events(sequence) is not False
        except ObserverReadRetry:
            # The host already accepted this prefix. The producer may also
            # have accepted the ack before its response was lost.
            return False
    return True


def source_attribution_batch(drained, after, through, *, sample=None, mark=None, window=None):
    """Use identity evidence only from this battle's uncommitted, bounded prefix."""
    version = drained.get('source_attribution_version')
    if type(version) is not int or version != 1 or drained.get('error') or drained.get('stopped'):
        return {}
    events = drained.get('events', ())
    if sample is not None and mark is not None:
        try:
            origin = verified_native_battle_start(sample, drained, mark, window=window)
        except StreamGap:
            return {}  # Ingestion reports the invalid prefix; it grants no ownership here.
        if origin is not None:
            after, events = origin[0]['sequence'], origin[1]
    return dict(source_attribution=True, settlement_version=drained.get('partial_damage_version'),
                source_events=(
        event for event in events
        if isinstance(event, dict) and type(event.get('sequence')) is int
        and after < event['sequence'] <= through
    ))


def read_terminal_mark(observer):
    if hasattr(observer, 'read_terminal_mark'):
        return observer.read_terminal_mark()
    return observer.mark()


class LiveEventCapture:
    def __init__(self, collector, observer=None, audit=None):
        self.collector = collector
        self.observer = observer
        self.contract = contract_for(observer)
        self.audit = audit or (lambda *_args: None)
        self.adapter = BattleStatisticsAdapter()
        self.pending = deque()
        self.last_sample = None
        self.baseline_sequence = None
        self.initial_drain = True
        self._enemy_damage_ready = None
        self._atomic_hp_capability = None
        self.closed = False
        self.scope_successor_window = None
        self.scope_successor_prefix_closed = False

    def close(self):
        if not self.closed:
            # Event coverage is separate from native snapshots/presence.
            self.adapter.on_event_gap()
            self.closed = True

    def _mark(self, opening=None):
        try:
            mark = (self.observer.mark() if opening is None
                    else confirm_sampling_mark(self.observer, opening))
        except ObserverReadRetry as exc:
            raise CaptureRetry(str(exc)) from exc
        except Exception as exc:
            self.close()
            raise StreamGap(f'observer unavailable: {exc}') from exc
        self.audit('observer_mark', mark)
        if not isinstance(mark, dict):
            self.close()
            raise StreamGap('invalid observer mark')
        if mark.get('error'):
            self.close()
            raise StreamGap(f"observer callback error: {mark['error']}")
        if mark.get('stopped'):
            self.close()
            raise StreamGap('observer stopped')
        if mark.get('retry') is True:
            raise CaptureRetry('observer clock advanced during the frame read')
        return mark

    def _check_session(self, sample):
        if self.adapter.session is not None and (
                self.adapter.session != sample.get('session')
                or sample['game_time'] < self.adapter.last_game_time
                or sample['frame'] < self.adapter.last_frame):
            self.close()
            raise BattleChanged('battle identity or clock changed while observing')

    def snapshot(self):
        """Continue native counters after event loss, preserving frozen coverage."""
        try:
            sample, roster = read_counter_roster(self.collector)
        except (BattleChanged, UnsupportedVersion):
            self.close()
            raise
        except (SampleUnavailable, RosterUnavailable, FrameMismatch) as exc:
            raise CaptureRetry(str(exc)) from exc
        self.audit('sample', {'sample': sample, 'roster': roster})
        if roster.frame != sample.get('frame'):
            raise CaptureRetry('snapshot and roster are from different frames')
        self._check_session(sample)
        self.adapter.update(sample, roster)
        self.last_sample = sample
        return self.adapter.result()

    def sample(self):
        if self.closed:
            raise StreamGap('event capture is closed')
        if self.observer is None:
            return self.snapshot()
        try:
            before = self._mark()
            sample, roster = read_counter_roster(self.collector)
            after = self._mark(before)
            self.audit('sample', {'before': before, 'sample': sample, 'roster': roster, 'after': after})
        except (StreamGap, BattleChanged, UnsupportedVersion):
            self.close()
            raise
        except (SampleUnavailable, RosterUnavailable, FrameMismatch) as exc:
            self.audit('retry', {'reason': str(exc)})
            raise CaptureRetry(str(exc)) from exc
        except CaptureRetry:
            raise
        except Exception:
            self.close()
            raise
        self._check_session(sample)
        if roster.frame != sample.get('frame'):
            raise CaptureRetry('snapshot and roster are from different frames')
        try:
            sequence = baseline_barrier(before, sample, after, contract=contract_for(self.observer, sample))
            bind_native_autochess_pair(sample, before, after)
        except BarrierBusy as exc:
            raise CaptureRetry(str(exc)) from exc
        except StreamGap:
            self.close()
            raise
        try:
            try:
                contract = contract_for(self.observer, sample)
                drained = read_event_batch(self.observer, sequence,
                    baseline=contract.raw_replay and self.baseline_sequence is None)
                contract.validate_binding(sample, drained)
            except (BarrierBusy, ObserverReadRetry) as exc:
                raise CaptureRetry(str(exc)) from exc
            except CaptureRetry:
                raise
            except Exception as exc:
                raise StreamGap(f'observer event batch unavailable: {exc}') from exc
            self.adapter.update(sample, roster, **source_attribution_batch(
                drained, self.adapter.event_stream.sequence if self.adapter.event_stream else sequence, sequence,
                sample=sample, mark=after))
            # The direct collector has no BattleFeed envelope. Store the same
            # projection choice beside its first diagnostic drain.
            if self.initial_drain and atomic_hp_settlement_capability(drained) == 8:
                catalog = self.adapter.statistics.enemy_rank_catalog = capture_rank_catalog()
                drained = dict(drained, enemy_rank_catalog=catalog)
            self.audit('drain', drained)
            result = self.ingest(sample, roster, sequence, drained, mark=after)
            acknowledge_event_batch(self.observer, sequence)
            return result
        except CaptureRetry:
            raise
        except MappingUnavailable as exc:
            if self.baseline_sequence is None and self.adapter.statistics is None:
                raise CaptureRetry(str(exc)) from exc
            self.close()
            raise
        except Exception:
            self.close()
            raise

    def _apply_quality(self, payload, enemy_damage_quality):
        if self.adapter.statistics is not None:
            apply_event_quality(self.adapter.statistics, payload, enemy_damage_quality,
                                baseline_frame=self.adapter.event_stream.baseline_frame,
                                initial_drain=self.initial_drain)

    def ingest(self, sample, roster, sequence, drained, *, mark=None, allow_late_baseline=False,
               partial_prefix=None, successor_tail=None, window=None):
        """Apply an acquired barrier/drain to the lifecycle-owned adapter.

        Acquisition has already bracketed the singleton and updated the native
        baseline. The observation generation is checked before reaching here.
        """
        try:
            held_sample = self.last_sample
            tail = None
            if successor_tail is not None:
                from event_probe import verified_scope_successor_tail
                tx = successor_tail['scope_successor_tail']
                stream = self.adapter.event_stream
                origin = getattr(self, 'scope_successor_origin_mark', None)
                cursor = None if origin is None else dict(sequence=stream.sequence, frame=stream.frame,
                    game_time=stream.game_time, origin_mark=origin)
                tail = verified_scope_successor_tail(tx['previous_sample'], tx['accepted_mark'],
                    sample, successor_tail, previous_sequence=stream.sequence, previous_cursor=cursor)
                if self.baseline_sequence is None or self.closed or self.pending:
                    raise StreamGap('successor tail requires an established open capture')
                last = tail['records'][-1]
                self.adapter.statistics.advance(last['game_time'])
                self.adapter.statistics.invalidate_snapshots()
                self.adapter.types_current.clear()
            contract = contract_for(self.observer, sample, drained.get('probe_contract'))
            self.contract = contract
            contract.validate_binding(sample, mark)
            version = drained.get('partial_damage_version')
            atomic_mode = type(version) is int and version == 8
            capability = atomic_hp_settlement_capability(drained)
            if not self.initial_drain and self._atomic_hp_capability != capability:
                raise StreamGap('atomic HP capability changed within a capture')
            if atomic_hp_declared(drained, mark) and (
                    capability is None or atomic_hp_settlement_capability(mark) != capability
                    or any(type(e.get('sequence')) is not int or e['sequence'] > sequence
                           for e in drained.get('events', ()) if isinstance(e, dict))):
                raise StreamGap('atomic HP requires a complete declared bounded window')
            from event_probe import verified_partial_scope_prefix
            try:
                partial = (verified_partial_scope_prefix(sample, partial_prefix)
                           if partial_prefix is not None and 'drain' in partial_prefix else None)
            except ObserverReadRetry as exc:
                # Acquisition retries a tail-only prefix; install can only see
                # one if the evidence it was handed is not this window's.
                raise StreamGap('retained partial prefix evidence is missing') from exc
            if partial_prefix is not None and partial is None and 'drain' in partial_prefix:
                raise StreamGap('retained partial prefix evidence is missing')
            if tail is None or not tail['resetting']:
                if partial is None or partial.get('old_through') is None:
                    # A proved owner tail keeps its own capture-time clock and
                    # is skipped below the new baseline, so only a pure
                    # current-window prefix is judged against this window.
                    contract.validate_batch(sample, sequence, drained, stream=self.adapter.event_stream,
                                            require_complete_prefix=atomic_mode)
            if partial is not None and (self.baseline_sequence is not None
                    or partial_prefix.get('drain') != drained or partial_prefix.get('sequence') != sequence
                    or partial_prefix.get('after') != mark
                    # The matched drains contain the whole retained prefix; the
                    # proved head must reach this window's own watermark, which
                    # is an independent read fact rather than the sample clock.
                    or partial['events'][-1]['sequence'] != sequence):
                raise StreamGap('retained partial prefix is not this initial captured window')
            try:
                prior_stream = self.adapter.event_stream
                resolve = (prior_stream.received.preflight_settlements if prior_stream is not None
                           else preflight_settlements)
                settlement = resolve(drained.get('events', ()), version, capability,
                    accepted_sequence=prior_stream.sequence if self.baseline_sequence is not None and prior_stream is not None else None,
                    baseline_sequence=(partial['after'] if partial is not None else
                                       prior_stream.baseline_sequence if prior_stream is not None else 0),
                    retained_after=partial['retained_after'] if partial is not None else None)
            except ValueError as exc:
                raise StreamGap(str(exc)) from exc
            if self.baseline_sequence is None:
                origin = verified_native_battle_start(sample, drained, mark, window=window)
                if origin is not None and partial is not None:
                    raise StreamGap('retained partial prefix cannot replace a verified zero origin')
                if origin is not None:
                    try:
                        settlement = preflight_settlements(origin[1], version, capability,
                            baseline_sequence=origin[0]['sequence'])
                    except ValueError as exc:
                        raise StreamGap(str(exc)) from exc
                self.baseline_sequence = origin[0]['sequence'] if origin is not None else partial['after'] if partial is not None else sequence
                self.adapter.start_events(origin[0]['sequence'] if origin is not None else None,
                                          session=sample['session'], frame=sample['frame'],
                                          sequence=self.baseline_sequence, allow_late_baseline=allow_late_baseline,
                                          retained_zero_origin=origin is not None, retained_partial_prefix=partial)
                if origin is not None:
                    drained = dict(drained, events=origin[1])
            stream = self.adapter.event_stream
            if drained.get('error'):
                raise StreamGap(f"observer callback error: {drained['error']}")
            if drained.get('stopped'):
                raise StreamGap('observer stopped')
            # A replayable drain is bounded by sequence, but its diagnostic
            # fields may come from a later round. Use the quiescent mark for
            # round-scoped damage quality and retain the old journal contract.
            damage_quality = drained
            if mark is not None and mark.get('damage_settlement_quality_version') == 1:
                damage_quality = {
                    'enemy_damage_ready': mark.get('enemy_damage_ready') is True,
                    'enemy_damage_unknown': mark.get('enemy_damage_unknown') is not False,
                }
            ready_declaration = drained.get('enemy_damage_ready')
            mark_declaration = mark.get('enemy_damage_ready') if mark is not None else None
            if (type(ready_declaration) is bool and type(mark_declaration) is bool
                    and ready_declaration != mark_declaration):
                raise StreamGap('enemy certificate capability differs between mark and drain')
            if self.initial_drain:
                self._enemy_damage_ready = ready_declaration if type(ready_declaration) is bool else None
            elif self._enemy_damage_ready is not None and any(
                    type(value) is bool and value != self._enemy_damage_ready
                    for value in (ready_declaration, mark_declaration)):
                raise StreamGap('enemy certificate capability changed within an observation stream')
            version = drained.get('partial_damage_version')
            if type(version) is int and version in (1, 2, 3, 4, 5, 6, 7, 8):
                self.adapter.statistics.partial_damage_enabled = True
                if version >= 2:
                    self.adapter.statistics.reconcile_damage_scope = True
                if version >= 3:
                    self.adapter.statistics.settlement_enabled = True
                    self.adapter.statistics.damage_settlement_version = version
                    self.adapter.statistics.atomic_hp_settlement_version = capability
                    # Capability fallback is an explicit initial producer declaration,
                    # never a missing flag normalized to False or a later family change.
                    if self.initial_drain:
                        self.adapter.statistics.legacy_observation_mode = (
                            capability != 8 and drained.get('enemy_damage_ready') is False
                            and drained.get('enemy_damage_unknown') is False
                            and (mark is None or mark.get('enemy_damage_ready') is False
                                 and mark.get('enemy_damage_unknown') is False))
                    ready = damage_quality.get('damage_settlement_ready', damage_quality.get('enemy_damage_ready'))
                    unknown = damage_quality.get('damage_settlement_unknown',
                                                 damage_quality.get('enemy_damage_unknown'))
                    deliberate_legacy = (
                        getattr(self.adapter.statistics, 'legacy_observation_mode', False)
                        and drained.get('enemy_damage_ready') is False
                        and drained.get('enemy_damage_unknown') is False
                        and (mark is None or mark.get('enemy_damage_ready') is False
                             and mark.get('enemy_damage_unknown') is False)
                        and not bool(unknown))
                    if tail is None:
                        self.adapter.statistics.settlement_stream_incomplete |= (
                            ready is not True and not deliberate_legacy or bool(unknown))
            if tail is None:
                self._apply_quality(contract.normalize_quality(drained), damage_quality)
            self.pending.extend(drained['events'])
            while self.pending:
                event = self.pending[0]
                if not isinstance(event, dict) or not isinstance(event.get('sequence'), int):
                    raise StreamGap('invalid event record')
                if event['sequence'] > sequence:
                    break
                self.pending.popleft()
                if ((self.initial_drain and event['sequence'] <= self.baseline_sequence)
                        or ((contract.raw_replay or atomic_mode) and event['sequence'] <= stream.sequence)):
                    # Native replays were compared against the original record
                    # before this frame's roster could change its attribution.
                    continue
                hp_evidence, decision, payload = reducer_input(event, settlement, capability)
                self.adapter.accept_event(hp_evidence, decision,
                                          session=sample['session'], refresh_result=False,
                                          replay_record=event if contract.raw_replay or atomic_mode else None, **payload)
            self._atomic_hp_capability = capability
            self.initial_drain = False
            if any(event.get('sequence', -1) <= sequence for event in self.pending):
                raise StreamGap('event records were delivered out of order')
            point = tail['records'][-1] if tail is not None else sample
            stream.watermark(session=sample['session'], sequence=sequence,
                             frame=point['frame'], game_time=point['game_time'])
            if tail is not None:
                self.adapter.last_frame, self.adapter.last_game_time = point['frame'], point['game_time']
            self.adapter.last_result = self.adapter.statistics.result()
            if tail is not None:
                self.scope_successor_origin_mark = deepcopy(tail['origin_mark'])
                self.scope_successor_window = dict(sample=deepcopy(sample), mark=deepcopy(mark),
                    sequence=sequence, frame=point['frame'], game_time=point['game_time'],
                    resetting=tail['resetting'])
            else:
                self.scope_successor_window = None
            self.last_sample = held_sample if tail is not None else sample
            return self.adapter.result()
        except (BarrierBusy, ObserverReadRetry) as exc:
            # Admission has not consumed an event: a later native scope needs
            # a new paired snapshot, while the retained prefix stays replayable.
            raise CaptureRetry(str(exc)) from exc
        except MappingUnavailable as exc:
            if self.baseline_sequence is None and self.adapter.statistics is None:
                raise CaptureRetry(str(exc)) from exc
            self.close()
            raise
        except Exception:
            self.close()
            raise
