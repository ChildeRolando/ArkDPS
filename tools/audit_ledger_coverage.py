"""Reconcile original v8/C8 releases, one scope at a time.

Diagnostics explain missing facts. They have no authority over amounts.
The journal, acknowledgement, historical reduction and counter scopes
are reported separately. No game, database or active collector is needed.
"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import pairwise
import json
import re
from math import isclose, isfinite
from pathlib import Path
from runpy import run_path
import sys

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from atomic_components import UnappliedModifier
from atomic_resources import replay_resources, resource_journal
from atomic_hp import preflight_settlements, unverified_debit_conflicts
from boss_catalog import valid_rank_catalog
from terminal_counters import ROW_FIELDS, archived_terminal_counters

# The bundled collector also owns a top-level package named tools.
# Load this offline sibling without claiming that package name.
_samples = run_path(str(Path(__file__).with_name('ledger_samples.py')))
ObservationAudit, NominalBounds = _samples['ObservationAudit'], _samples['NominalBounds']
_boundaries = run_path(str(Path(__file__).with_name('ledger_boundaries.py')))
BoundaryAudit, BoundaryBatch = _boundaries['BoundaryAudit'], _boundaries['BoundaryBatch']
AXES = ('hp', 'shield', 'nominal', 'terminal', 'mitigation')
IDENTITY = ('native_session', 'native_generation', 'source_build', 'native_stage_id', 'damage_settlement_scope')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def add_hit(totals, loss, shield, complete, nominal, terminal, pair):
    totals['hits'] += 1
    for name, value in (('hp', loss), ('observed_shield', shield), ('nominal', nominal)):
        if value is not None:
            totals[name + '_hits'] += 1
            totals[name] += value
    totals['effective_lower_bound'] += (loss or 0) + (shield or 0)
    if complete:
        totals['shield_hits'] += 1
        totals['shield'] += shield
        if loss is not None:
            totals['effective_hits'] += 1
            totals['effective'] += loss + shield
    if pair is not None:
        totals['mitigation_hits'] += 1
        totals['mitigation_before'] += pair[0]
        totals['mitigation_after'] += pair[1]
    if terminal:
        totals['terminal_hits'] += 1
        totals[terminal] += 1
        if terminal == 'alive':
            totals['overkill_hits'] += 1
        elif loss and complete and nominal is not None:
            totals['overkill_hits'] += 1
            totals['overkill'] += max(0, nominal - loss - shield)


def components(fact, result):
    layers = fact.get('shield_layers') or []
    accumulator = fact.get('hit_accumulator')
    complete = accumulator is not None
    shield = sum(layer['absorbed'] for layer in layers) if layers or complete else None
    if complete:
        require(shield == int(accumulator['apply_return_bits']) / 2**32, 'shield mismatch')
    nominal = (fact.get('nominal') or {}).get('amount')
    execution = fact.get('execution')
    if execution and execution['offer'] is not None:
        require(nominal is None and complete and shield == 0
                and int(execution['offer']) == accumulator['unit_input'] * 2**32
                and int(execution['remainder']) == accumulator['unit_output'] * 2**32,
                'independent amount mismatch')
        nominal = accumulator['unit_output']
    terminal = (fact.get('terminal') or {}).get('state')
    pair = fact.get('mitigation')
    if pair and fact['version'] in (6, 7, 8, 9):
        before_bits, formula_bits = map(int, pair)
        match = fact['nominal'].get('match')
        require(formula_bits == (int(match['entry_bits']) if match else nominal * 2**32),
                'formula source mismatch')
        pair = before_bits / 2**32, nominal
    elif pair:
        pair = pair['before'], pair['after']
    actual = ((result.shield, result.shield_total_known, result.nominal, result.terminal, result.mitigation)
              if result else (None, False, None, None, None))
    require(actual == (shield, complete, nominal, terminal, pair), 'component mismatch')
    return actual


def _activity_position(steps, cursor, frame):
    """Locate a sampled caller in the target's sequence of pushes and pops.

    A cursor counts completed transfers. A frame can be exposed repeatedly
    at the same cursor, with a whole child lifetime between two exposures.
    The first and last exposure of a frame bound its active lifetime. Neither
    the requested writer's return nor a zero balance proves a frame closed.
    """
    if frame is None:
        return dict(status='unknown_owner', cursor=cursor)
    opened, last = {}, {}
    candidates = []
    for pos, ((lo, owner), (hi, _)) in enumerate(pairwise(steps)):
        if owner is None:
            continue
        opened.setdefault(owner, pos)
        last[owner] = pos
        if lo <= cursor <= hi and owner == frame:
            candidates.append(pos)
    if not candidates:
        return dict(status='conflict', cursor=cursor)
    earliest, latest = candidates[0], candidates[-1]
    groups = dict(closed_before=[], active_at=[], opened_after=[], uncertain=[])
    for owner, begin in opened.items():
        if last[owner] < earliest:
            key = 'closed_before'
        elif begin > latest:
            key = 'opened_after'
        elif begin <= earliest and last[owner] >= latest:
            key = 'active_at'
        else:
            key = 'uncertain'
        groups[key].append(owner)
    return dict(status='unique' if len(candidates) == 1 else 'ambiguous',
                cursor=cursor, target_steps=candidates, **groups)


class LedgerAudit:
    """Do not join split generations, incomplete beginnings or unrelated histories."""

    def __init__(self):
        self.cursor = self.batches = self.notes = 0
        self.pending_publication = None
        self.identity = self.coverage = None
        self.android_anchor = None
        self.counter_publication = None
        self.total = Counter({key: 0 for key in (
            'hits', 'hp', 'hp_hits', 'shield', 'shield_hits', 'observed_shield', 'observed_shield_hits',
            'nominal', 'nominal_hits', 'effective', 'effective_hits', 'effective_lower_bound',
            'terminal_hits', 'mitigation_hits', 'overkill', 'overkill_hits')})
        self.sources = defaultdict(Counter)
        self.targets = defaultdict(Counter)
        self.gaps = Counter()
        self.observer_gaps = Counter()
        self.executions = Counter(hp=0, amount=0)
        self.nominal_bounds = NominalBounds()
        self.observations = ObservationAudit()
        self.boundaries = BoundaryAudit()
        self.non_enemy = []
        self.retired_writes = []
        self.write_windows = []
        self.resource_breaks = []
        self.withheld_without_boundary = []
        self.examples = []
        self.issues = Counter()
        self.debits = Counter({key: 0 for key in (
            'verified', 'verified_writes', 'withheld', 'withheld_writes', 'without_original',
            'without_original_writes', 'without_original_targets', 'reported_unassigned',
            'reported_unassigned_targets')})
        self.debit_examples = []
        self.unassigned_shields = Counter(complete_frames=0, complete_amount=0,
                                          lower_bound_frames=0, lower_bound_amount=0, targets=0)
        self.shield_examples = []
        self.loss_examples = []
        self.zero_resource = Counter()
        self.rank_bound = False
        self.rank_catalog = None

    def observe_publication(self, window):
        """Keep only the counter envelopes. Never retain an entire drained event list."""
        if self.counter_publication is None:
            self.counter_publication = {}
        if 'terminal_tail_version' not in window and 'terminal_raw_mark' not in window:
            return
        if self.counter_publication:
            self.counter_publication = {'ambiguous': True}
            return
        for key in ('sequence', 'before', 'after', 'terminal_boundary', 'terminal_tail_version'):
            self.counter_publication[key] = window.get(key)
        for key in ('terminal_raw_mark', 'drain'):
            envelope = window.get(key)
            if type(envelope) is dict:
                self.counter_publication[key] = {k: envelope.get(k) for k in (
                    'through', 'terminal_boundary', 'partial_damage_version',
                    'atomic_hp_settlement_version', 'terminal_counter_snapshot_version')}

    def observe_catalog(self, window):
        rank = window.get('enemy_rank_catalog')
        require('enemy_rank_catalog' not in window or valid_rank_catalog(rank), 'invalid rank catalog')
        require(not self.rank_bound or self.rank_catalog == rank, 'rank catalog changed within a battle')
        self.rank_bound, self.rank_catalog = True, rank

    def _check_release(self, batch, window, sample):
        """A read carries the publication tip but delivers only (after, through]."""
        events = batch['events']
        end = self.cursor + len(events)
        require(type(batch['after']) is int and batch['after'] == self.cursor
                and type(batch['through']) is int and batch['through'] == end
                and type(batch['sequence']) is int and all(
                    type(e['sequence']) is int and e['sequence'] == i
                    for i, e in enumerate(events, self.cursor + 1)), 'noncontiguous release')
        # The next guarded read starts after the previous closing mark.
        # Its delivered range must contain all previously deferred callbacks.
        clocks = {}
        previous_tip = self.cursor
        if self.pending_publication is not None:
            prior, clocks, _ = self.pending_publication
            previous_tip = prior['sequence']
            require(previous_tip <= end, 'unreleased events from snapshot window')
            clocks = clocks.copy()
        tip = end
        if window is not None and 'ordinary_event_window' in window:
            from event_probe import contract_for
            from event_stream import snapshot_cut
            contract = contract_for(sample=sample, descriptor=window.get('probe_contract'))
            mark = window['after']
            require(snapshot_cut(sample, mark, contract, window) == end, 'wrong snapshot release bound')
            tip = mark['sequence']
            require(window['before']['sequence'] >= previous_tip
                    and batch.get('native_publication') == mark.get('native_publication')
                    and batch.get('ledger_coverage') == mark.get('ledger_coverage'),
                    'release differs from verified publication')
            for seq, frame, when in window['ordinary_event_window']['events']:
                clocks[seq] = frame, when
        require(batch['sequence'] == tip, 'noncontiguous release')
        for event in events:
            clock = clocks.pop(event['sequence'], None)
            require(clock is None or clock == (event.get('frame'), event.get('game_time')),
                    'delivery clock differs from event window')
        return end, clocks

    def add(self, batch, *, window=None, sample=None):
        require(batch.get('partial_damage_version') == 8 and batch.get('atomic_hp_settlement_version') == 8,
                'expected v8 capability 8')
        identity = {key: batch.get(key) for key in IDENTITY}
        require(self.identity is None or identity == self.identity, 'scope changed')
        self.identity = identity
        events = batch['events']
        end, pending = self._check_release(batch, window, sample)
        require(not batch.get('error') and batch.get('atomic_hp_pending_frames') == 0
                and batch.get('transactions_open') == 0, 'unclosed release')
        # Coverage is cumulative at the publisher's mark. Validate each mark
        # exactly once, even when the next read advances past more than one hit.
        notes = batch.get('hp_context', ())
        if self.pending_publication is not None:
            prior, _, sampled = self.pending_publication
            tip = prior['sequence']
            count = tip - self.cursor
            early, later = [], []
            for note in notes:
                if note.get('kind') == 'atomic_hit_observation':
                    require(type(note.get('commit_sequence')) is int, 'invalid observation position')
                    (early if note['commit_sequence'] <= tip else later).append(note)
                elif note.get('kind') == 'ledger_non_enemy_unit':
                    calls = prior['ledger_coverage'].get('non_enemy_calls', 0)
                    require(type(note.get('ordinal')) is int and type(calls) is int, 'invalid non-enemy ordinal')
                    (early if note['ordinal'] <= calls else later).append(note)
            sampled.update(self._consume(events[:count], early, tip))
            self._verify_coverage(prior, sampled)
            events, notes = events[count:], later
            self.pending_publication = None
        sampled = self._consume(events, notes, end)
        self.batches += int(bool(batch['events']))
        if pending:
            require(type(batch.get('ledger_coverage')) is dict, 'missing coverage')
            envelope = {k: batch.get(k) for k in ('sequence', 'ledger_coverage', *self.ISSUE_FIELDS)}
            self.pending_publication = envelope, pending, sampled
        else:
            self._verify_coverage(batch, sampled)

    def _consume(self, events, notes, end):
        decisions = preflight_settlements(events, 8, 8, baseline_sequence=self.cursor)
        hp, parts = decisions.hp, decisions.components
        originals = {e['sequence']: e for e in events if e['kind'] == 'damage_settlement'}
        require(hp.keys() == originals.keys(), 'original coverage mismatch')
        annotated = {}
        first_writes = {}
        bindings = BoundaryBatch()
        for event in events:
            if event['kind'] != 'atomic_hp_commit':
                continue
            body = event['proof']['atomic_hp_commit']
            journal = replay_resources(resource_journal(body))
            bindings.bind(event['sequence'], body, journal)
            # The sampled retry is the first HP setter, whereas an
            # interruption is the first activity of any kind after finish.
            # They share an observation only when those are the same event.
            if body['complete']:
                for index, origin, cursor, cause in body.get('interruptions', ()):
                    if cause == 'post_finish_hp_setter':
                        writer, _, _, _, sequence = body['transfers'][origin]
                        first_writes[event['sequence'], writer, sequence] = cursor, journal.owner_steps[index]
            for index, span in journal.interrupted_spans().items():
                self.resource_breaks.append(dict(span, commit=event['sequence'], target=index,
                                                 target_uid=body['targets'][index]['target_uid'],
                                                 withheld=index in journal.withheld))
            # A denial can have no localizable change at all. Keep that
            # fact separate from an observed break at cursor zero.
            unplaced = journal.withheld.difference(journal.breaks)
            if unplaced:
                by_target = {i: dict(commit=event['sequence'], target=i, target_uid=t['target_uid'],
                                     frames=[], writes=[])
                             for i, t in enumerate(body['targets']) if i in unplaced}
                for frame in body['frames']:
                    if frame['target_index'] in by_target:
                        by_target[frame['target_index']]['frames'].append(frame['frame_id'])
                for cursor, write in enumerate(journal.writes):
                    if write[1] in by_target:
                        by_target[write[1]]['writes'].append(cursor)
                self.withheld_without_boundary.extend(by_target.values())
            for index, window in journal.write_windows.items():
                self.write_windows.append(dict(window, commit=event['sequence'], target=index,
                                               target_uid=body['targets'][index]['target_uid']))
            if body.get('observations'):
                self.total['unassigned_observations'] += len(body['observations'])
                self.total.setdefault('unassigned_writes', 0)
            if journal.detached:
                self.total['detached_writes'] += len(journal.detached)
            self.total['roots'] += 1
            self.total['targets'] += len(body['targets'])
            self.total['omitted'] += body['component_omitted']
            loss = decisions.losses.get(event['sequence'])
            if loss is not None:
                self.issues['omitted_component_frames'] += loss.count
                if loss.may_hide_observation:
                    self.total['roots_with_possible_observation_loss'] += 1
                if len(self.loss_examples) < 32:
                    self.loss_examples.append(dict(commit=event['sequence'], count=loss.count,
                                                   frames=list(loss.owners[:32]) if loss.owners else None,
                                                   may_hide_observation=loss.may_hide_observation))
            self.total['windows'] += len(body['intervals'])
            if not body['complete']:
                self.issues['incomplete_roots'] += 1
            # Recompute the leaves by owner independently of the reader.
            debits = Counter()
            positions = {}
            for pos, (owner, kind, before, after, reference) in enumerate(body['transfers']):
                self.total['writes'] += 1
                if owner is not None and kind == 'finish' and type(reference) is dict:
                    self.total['retirement_writers'] += 1
                    self.total['retirement_notifications'] += len(reference['endpoints'])
                if kind == 'rebase':
                    self.total['rebases'] += 1
                elif after < before:
                    if owner is not None:
                        debits[owner] += before - after
                        positions.setdefault(owner, [pos, pos])[1] = pos
                elif after == before:
                    self.total['unchanged'] += 1
                else:
                    self.total['recoveries'] += 1
            require(journal.debits == debits, 'resource replay disagrees with HP writers')
            self._audit_debits(event['sequence'], body, journal, hp, debits)
            self._audit_unassigned_shields(event['sequence'], body, journal)
            for _, cause in journal.breaks.values():
                if cause.startswith('post_finish_'):
                    self.total[cause] += 1
            raw = {c['frame_id']: c for c in body['components']}
            closed = {c[0] for c in body.get('closed_hp', {}).get('windows', ())}
            for frame in body['frames']:
                seq, owner = frame['event_sequence'], frame['frame_id']
                if seq is None:
                    self.total['frames_without_hit'] += 1
                    continue
                hit, loss = originals[seq], hp[seq]
                target = body['targets'][frame['target_index']]
                fact = raw.get(owner, {})
                execution = fact.get('execution')
                if execution:
                    # Check the aggregate from the independent writer journal
                    # against both the execution result and the actual original.
                    hp_before, hp_after = frame['hp_endpoints']
                    require(debits[owner] > 0 and execution['completed'] and execution['cancel'] == 0
                            and execution['signed_open'] == '0'
                            and int(execution['signed_close']) == -debits[owner] * 2**32
                            and hp_before - hp_after == debits[owner]
                            and fact['source_instance_uid'] == hit['source_instance_uid']
                            and frame['target_uid'] == target['target_uid'] == hit['target_uid'],
                            'independent HP mismatch')
                    self.executions['hp'] += int(not target['verified'])
                    self.executions['amount'] += int(execution['offer'] is not None)
                authorized = target['verified'] or owner in closed or execution is not None
                require(loss == (debits[owner] if authorized else None), 'writer mismatch')
                groups = (self.total, self.sources[hit.get('source') or '<unattributed>'],
                          self.targets[hit['target_uid']])
                if 'unapplied' in fact:
                    receipt = parts.get(seq)
                    proof = fact['unapplied']
                    unit = 'unit' in proof
                    require(type(receipt) is UnappliedModifier and loss == 0
                            and frame['hp_span'][0] == frame['hp_span'][1]
                            and int(proof['match']['entry_bits']) == receipt.formula_bits
                            and (unit or not receipt.formula_bits or frame['hp_endpoints'] == [0, 0]),
                            'unapplied modifier conflicts with its original')
                    if unit:
                        trace = proof['unit']
                        require(trace['unit_input'] == trace['unit_output'] == receipt.formula_bits / 4294967296
                                and not trace['blocks'] and trace['apply_return_bits'] == '0'
                                and proof['unit_return_at'] == frame['hp_span'][0]
                                and frame['hp_endpoints'][0] == frame['hp_endpoints'][1],
                                'unapplied Unit conflicts with the ledger')
                    for counts in groups:
                        counts['unapplied'] += 1
                        if unit:
                            counts['stationary_units'] += 1
                    continue
                shield, complete, nominal, terminal, pair = components(fact, parts.get(seq))
                require(journal.absorption.get(owner) == shield and complete == (owner in journal.complete_shields),
                        'resource replay disagrees with shield')
                if loss == 0 and complete and shield == 0:
                    self.zero_resource['counted_hits'] += 1
                    if nominal is not None:
                        self.zero_resource['positive_offers'] += 1
                        self.zero_resource['nominal'] += nominal
                self.total['layers'] += len(fact.get('shield_layers') or [])
                for counts in groups:
                    add_hit(counts, loss, shield, complete, nominal, terminal, pair)
                known = loss is not None, complete, nominal is not None, terminal is not None, pair is not None
                gaps = {k for k, ok in zip(AXES, known) if not ok}
                self.gaps.update(gaps)
                # An interruption or missing formula may coexist with a
                # separately proven debit or amount. Reconcile both ledgers.
                evidence = gaps.copy()
                if not target['verified']:
                    evidence.add('hp')
                if not fact.get('nominal'):
                    evidence.add('nominal')
                    self.nominal_bounds.observe(fact.get('hit_accumulator'), loss)
                self.observer_gaps.update(evidence)
                annotated[seq] = (event['sequence'], owner, evidence), fact, positions.get(owner, (None, None))
                if gaps and len(self.examples) < 32:
                    self.examples.append(dict(sequence=seq, commit=event['sequence'], target=hit['target_uid'],
                                              source=hit.get('source'), missing=sorted(gaps)))
        sampled = Counter()
        for note in notes:
            if note.get('kind') == 'ledger_non_enemy_unit':
                self._non_enemy_sample(note, end)
                continue
            if note.get('kind') != 'atomic_hit_observation':
                continue
            seq = note['event_sequence']
            sample = note.get('gaps') or {}
            require(type(note['version']) is int and note['version'] == 2 and type(seq) is int and seq in annotated
                    and type(note['commit_sequence']) is int and type(note['frame_id']) is int
                    and type(sample) is dict and all(type(v) is str and v for v in sample.values())
                    and note['target_uid'] == originals[seq]['target_uid'], 'unbound or conflicting observation')
            binding, fact, indices = annotated.pop(seq)
            require(binding == (note['commit_sequence'], note['frame_id'], set(sample)),
                    'unbound or conflicting observation')
            if not self.observations.add(originals[seq], fact, note, indices):
                self.issues['sample_conflicts'] += 1
            if 'retired_write' in note:
                body = events[note['commit_sequence'] - self.cursor - 1]['proof']['atomic_hp_commit']
                self._retired_write(note, body, hp[seq], first_writes)
            sampled.update(k + '.' + v for k, v in sample.items())
            self.notes += 1
        self.cursor = end
        self.boundaries.add(events, bindings)
        return sampled

    def _retired_write(self, note, body, hp, first_writes):
        """Tie an observation to a target interruption. Never price either endpoint."""
        row = note['retired_write']
        owner = note['frame_id']
        frames = {f['frame_id']: f for f in body['frames']}
        require(type(row) is dict and row.keys() == {'phase', 'finish_sequence', 'frame_id', 'before', 'after'}
                and not body['targets'][frames[owner]['target_index']]['verified']
                and (hp is None or hp > 0 and any(c['frame_id'] == owner and 'execution' in c
                                                 for c in body['components']))
                and type(row['finish_sequence']) is int
                and row['phase'] in ('writer', 'notification', 'foreign', 'returned')
                and note.get('retired_by') == owner
                and any(w[0] == owner and w[1] == 'finish' and w[4] == row['finish_sequence']
                        for w in body['transfers']), 'unbound retired write')
        target = frames[owner]['target_index']
        retry = row['frame_id']
        require(retry is None or type(retry) is int and retry in frames
                and frames[retry]['target_index'] == target, 'wrong retry target')
        require(all(x is None or type(x) in (float, int) and isfinite(x) and 0 <= x < 1e9
                    for x in (row['before'], row['after']))
                and (row['phase'] != 'foreign' or retry is row['before'] is row['after'] is None),
                'invalid retry observation')
        position = dict(status='no_shared_boundary')
        boundary = first_writes.get((note['commit_sequence'], owner, row['finish_sequence']))
        if boundary is not None:
            cursor, steps = boundary
            position = _activity_position(steps, cursor, retry)
            if position['status'] == 'conflict':
                self.issues['retired_write_order_conflict'] += 1
        self.retired_writes.append(dict(row, event_sequence=note['event_sequence'],
                                        target_uid=note['target_uid'], retired_by=owner,
                                        commit=note['commit_sequence'], target=target, position=position))

    def _non_enemy_sample(self, note, end):
        """Keep bounded counter-scope observations separate from the financial records."""
        prior = self.non_enemy[-1]['ordinal'] if self.non_enemy else 0
        require(len(self.non_enemy) < 32 and note.get('version') == 1
                and type(note.get('ordinal')) is int and note['ordinal'] > prior
                and type(note.get('after_sequence')) is int and self.cursor <= note['after_sequence'] <= end
                and all(isinstance(note.get(k), str) and note[k].startswith(('char_', 'token_'))
                        for k in ('target', 'source'))
                and all(type(note.get(k)) is int and 0 < note[k] <= 0xffffffff
                        for k in ('source_instance_uid', 'source_character_uid', 'target_uid'))
                and type(note.get('damage_type')) is int and note['damage_type'] in (1, 2, 3, 5)
                and type(note.get('frame')) is int and note['frame'] >= 0
                and type(note.get('retired')) is bool
                and all(type(note.get(k)) in (int, float) and isfinite(note[k])
                        for k in ('game_time', 'hp_before', 'unit_input', 'unit_output', 'real_delta')),
                'invalid non-enemy observation')
        self.non_enemy.append(note)

    def _audit_debits(self, commit, body, journal, hp, debits):
        """Partition actual debits independently of all cumulative diagnostics.

        The presence of an original is weaker than authority to pay it. An
        unverified target may even report a debit absent from the journal.
        Keep those two failures separate and never manufacture a transfer.
        """
        numbers = {f['frame_id']: f['event_sequence'] for f in body['frames']}
        amounts = [Counter() for _ in body['targets']]
        first = {}
        for cursor, (owner, index, kind, before, after, _) in enumerate(journal.writes):
            # Count actual writes independently of optional payloads. An
            # empty frame alone is not an observation of zero writes.
            seq = numbers[owner] if owner is not None else None
            if seq is None:
                self.total['unassigned_writes'] += 1
            if kind == 'rebase' or after >= before:
                continue
            if seq is None:
                part = 'without_original'
                first.setdefault(index, (cursor, owner))
            else:
                part = 'withheld' if hp[seq] is None else 'verified'
            loss = before - after
            amounts[index]['total'] += loss  # same transfer order as the writer
            amounts[index][part] += loss
            self.debits[part] += loss
            self.debits[part + '_writes'] += 1
        conflicts = unverified_debit_conflicts(body, debits.__getitem__)
        for index, target in enumerate(body['targets']):
            seen = amounts[index]
            # A target may be outside the payment domain or its evidence
            # incomplete. Neither absence nor surplus identifies a player.
            fields = (target['unbound_hp_debit'], target['unattributed_hp_debit'])
            invalid = any(v is None or v < 0 for v in fields)
            reported = None if invalid else sum(fields)
            faults = conflicts.get(index, [])
            if target['total_hp_debit'] != seen['total']:
                faults.append('target_debit_mismatch')
            if invalid:
                faults.append('missing_debit_allocation')
            elif reported:
                self.debits['reported_unassigned'] += reported
                self.debits['reported_unassigned_targets'] += 1
            if index in first:
                self.debits['without_original_targets'] += 1
            if index in first or reported:
                faults.append('unassigned_debit_targets')
            if not faults:
                continue
            self.issues.update(faults)
            if len(self.debit_examples) < 32:
                cursor, owner = first.get(index, (None, None))
                example = dict(commit=commit, target=index, target_uid=target['target_uid'],
                               first_unlinked_write=cursor, frame=owner, observed=dict(seen),
                               reported_total=target['total_hp_debit'], reported_unassigned=reported, issues=faults)
                if cursor in journal.detached:
                    example['writer'] = journal.detached[cursor]
                self.debit_examples.append(example)

    def _audit_unassigned_shields(self, commit, body, journal):
        """Count each positive observation once, whether or not HP moved.

        A layer and its matched accumulator describe the same absorption.
        A layer without a complete accumulator only proves a lower bound.
        Neither is an original or belongs in a player's payment totals.
        """
        if not body.get('observations'):
            return
        targets = set()
        for frame in body['frames']:
            if frame['event_sequence'] is not None:
                continue
            owner, index = frame['frame_id'], frame['target_index']
            amount = journal.absorption.get(owner)
            if not amount:
                continue
            targets.add(index)
            part = 'complete' if owner in journal.complete_shields else 'lower_bound'
            self.unassigned_shields[part + '_frames'] += 1
            self.unassigned_shields[part + '_amount'] += amount
            if len(self.shield_examples) < 32:
                self.shield_examples.append(dict(commit=commit, target=index, frame=owner,
                    target_uid=body['targets'][index]['target_uid'], evidence=part, amount=amount))
        if targets:
            self.unassigned_shields['targets'] += len(targets)
            self.issues['unassigned_shield_targets'] += len(targets)

    ISSUE_FIELDS = ('unbound_hp_frames', 'overflowed_transactions', 'hp_context_dropped',
                    'enemy_damage_unknown', 'damage_settlement_unlocalized_unknown')

    def _verify_coverage(self, batch, sampled):
        coverage = batch.get('ledger_coverage') or {}
        unapplied = coverage.get('unapplied', 0)
        require(coverage.get('version') == 1 and type(coverage.get('hits')) is int
                and type(unapplied) is int and unapplied == self.total['unapplied']
                and coverage['hits'] == self.total['hits'] + unapplied, 'missing or mismatched coverage')
        require(type(coverage.get('output_observer')) is bool, 'missing output observer status')
        calls, samples = (coverage.get(key, 0) for key in ('non_enemy_calls', 'non_enemy_samples'))
        require(('non_enemy_calls' in coverage) == ('non_enemy_samples' in coverage)
                and type(calls) is int and type(samples) is int
                and len(self.non_enemy) <= samples <= min(calls, 32)
                and (not self.non_enemy or self.non_enemy[-1]['ordinal'] <= calls)
                and (not self.coverage or calls >= self.coverage.get('non_enemy_calls', 0)
                     and samples >= self.coverage.get('non_enemy_samples', 0)),
                'invalid non-enemy counts')
        retries = coverage.get('retired_writes', {})
        require(type(retries) is dict and retries.keys() <= {'writer', 'notification', 'foreign', 'returned'}
                and all(type(x) is int and x > 0 for x in retries.values())
                and not Counter(r['phase'] for r in self.retired_writes) - Counter(retries)
                and not Counter((self.coverage or {}).get('retired_writes', {})) - Counter(retries)
                and sum(retries.values()) <= self.observer_gaps['hp'], 'invalid retired write counts')
        executions = coverage.get('execution', {'hp':0, 'amount':0})
        require(type(executions) is dict and executions.keys() == {'hp','amount'}
                and all(type(x) is int and x >= 0 for x in executions.values())
                and executions == dict(self.executions), 'independent receipt counts disagree')
        if not coverage['output_observer']:
            self.issues['output_observer_unavailable'] = 1
        reasons = coverage['gaps']
        counts = Counter()
        for cause, count in reasons.items():
            axis, _, detail = cause.partition('.')
            require(axis in AXES and detail and type(count) is int and count > 0, 'invalid cause')
            counts[axis] += count
        require(counts == self.observer_gaps, 'diagnostics disagree with facts')
        orphan = coverage['orphan_hp']
        require(type(coverage['orphan_targets']) is int and coverage['orphan_targets'] >= 0
                and type(orphan) in (int, float) and isfinite(orphan) and orphan >= 0
                and bool(coverage['orphan_targets']) == bool(orphan), 'invalid orphan totals')
        previous = Counter((self.coverage or {}).get('gaps', {}))
        current = Counter(reasons)
        if self.coverage:
            require(not previous - current
                    and all(coverage[key] >= self.coverage[key] for key in ('orphan_targets', 'orphan_hp')),
                    'diagnostic rollback')
        # Samples are bound to fresh originals. Spare counts from earlier
        # releases cannot justify a different cause on a later sample.
        fresh = current - previous
        require(not sampled - fresh, 'sample cause outside release')
        self.nominal_bounds.close({key.partition('.')[2]: value for key, value in fresh.items()
                                   if key.startswith('nominal.')})
        self.coverage = coverage
        for key in self.ISSUE_FIELDS:
            if batch.get(key):
                self.issues[key] = max(self.issues[key], int(batch[key]))

    def report(self, *, include_observations=False):
        require(self.pending_publication is None, 'unreleased events from snapshot window')
        require(self.coverage is not None, 'missing ledger coverage')
        if not self.total['hits'] and not self.total['unapplied']:
            self.issues['no_original_hits'] = 1
        outside = {'observed_debits': dict(self.debits, examples=self.debit_examples)}
        if include_observations or self.observations.conflicts:
            outside['observation_checks'] = self.observations.report(self.coverage['gaps'])
        if include_observations:
            outside['observed_boundaries'] = self.boundaries.report()
            outside['nominal_bounds'] = self.nominal_bounds.report()
        if self.unassigned_shields['targets']:
            outside['unassigned_shields'] = dict(self.unassigned_shields, examples=self.shield_examples)
        if self.loss_examples:
            outside['component_loss_examples'] = self.loss_examples
        if self.coverage.get('non_enemy_calls'):
            queued = self.coverage['non_enemy_samples']
            outside['non_enemy'] = dict(samples=self.non_enemy, undelivered=queued - len(self.non_enemy),
                                        unsampled=self.coverage['non_enemy_calls'] - queued)
        if self.resource_breaks:
            outside['resource_breaks'] = self.resource_breaks
        if self.withheld_without_boundary:
            outside['withheld_without_boundary'] = self.withheld_without_boundary
        if self.write_windows:
            outside['write_windows'] = self.write_windows
        retries = self.coverage.get('retired_writes', {})
        if retries:
            outside['retired_writes'] = dict(samples=self.retired_writes,
                                             unsampled=sum(retries.values()) - len(self.retired_writes))
        if self.rank_catalog is not None:
            outside['enemy_rank_catalog'] = self.rank_catalog
        return dict(identity=self.identity, through=self.cursor, batches=self.batches, totals=self.total, **outside,
                    by_source=self.sources, by_target_uid=self.targets, issues=self.issues,
                    gaps=self.gaps, diagnostic_totals=self.coverage, samples=self.notes, examples=self.examples)


# Always compare all fields, even if the archive has no assigned rows.
_ASSIGNED = ('hits', 'hp_hits', 'hp', 'observed_shield', 'shield_hits', 'effective_hits',
             'effective_lower_bound', 'nominal_hits', 'nominal', 'mitigation_hits',
             'mitigation_before', 'mitigation_after', 'overkill_hits', 'overkill')


def differences(assigned, raw):
    return {key: assigned.get(key, 0) - raw.get(key, 0) for key in _ASSIGNED
            if not isclose(assigned.get(key, 0), raw.get(key, 0), rel_tol=1e-12, abs_tol=1e-8)}


def _archive_signatures(archive):
    """Only fields sent to history. Storage timestamps and policy metadata are not replay inputs."""
    def fingerprint(value):
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        return sha256(encoded.encode('utf-8')).hexdigest()

    names = ('battle_id', 'generation', 'reason', 'metadata', 'statistics', 'last_sample',
             'event_status', 'event_error', 'snapshot_intervals')
    fields = {k: fingerprint(archive[k]) for k in names if k in archive}
    owners = {k: fingerprint(row) for k, row in archive['statistics']['rows'].items()}
    return fields, owners


class HistoryReplay:
    """Verify payment routing by replay, never by assuming direct source == final owner."""

    def __init__(self):
        from capture_battles import ProductReplay

        self.product = ProductReplay()
        self.signatures = {}
        self.issue = None
        self.closed = False

    def ingest(self, record, part, line):
        if self.issue:
            return
        try:
            actual = self.product.ingest(record)
            if actual is not None:
                key = actual['battle_id']
                require(key not in self.signatures, 'replayed battle ID reused')
                self.signatures[key] = _archive_signatures(actual)
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as error:
            # Keep the independent ledger and delivery results available even
            # when the product evidence cannot establish a historical owner.
            self.issue = f'{part}:{line}: {error}'

    def finish(self, expected):
        if self.issue:
            return
        try:
            result = self.product.finish()
            require(result['archives'] == len(self.signatures) == expected, 'replay archive count differs')
            self.closed = True
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as error:
            self.issue = str(error)

    def compare(self, saved):
        if self.issue or not self.closed:
            return dict(verified=False, issue=self.issue or 'incomplete lifecycle replay')
        key = saved['battle_id']
        if key not in self.signatures:
            return dict(verified=False, issue='history has no replayed handoff')
        fields, owners = self.signatures[key]
        observed, rows = _archive_signatures(saved)
        changed = sorted(k for k in fields.keys() | observed.keys() if fields.get(k) != observed.get(k))
        moved = sorted(k for k in owners.keys() | rows.keys() if owners.get(k) != rows.get(k))
        return dict(verified=not changed and not moved, changed_fields=changed, changed_owners=moved,
                    replayed_owners=len(owners), replayed_statistics_sha256=fields['statistics'])


def compare_history(audit, data, *, replay=None):
    from battle_history import BattleRecord

    stats = BattleRecord.from_dict(data).statistics
    require(stats.get('hp_settlement_basis') == 'atomic_hp_v8_ledger_only', 'expected ledger-only history')
    if audit.rank_bound:
        require(stats.get('enemy_rank_catalog') == audit.rank_catalog, 'unrelated history rank catalog')
    require(stats.get('unapplied_modifiers', 0) == audit.total['unapplied'], 'unapplied history count mismatch')
    metadata = data['metadata']
    watermark = metadata.get('event_source_final_watermark') or {}
    require(watermark.get('sequence') == audit.cursor and all(value is not None and watermark.get(k) == value
            for k, value in audit.identity.items()), 'unrelated history watermark')
    confirmed = metadata.get('terminal_ack_status') == 'confirmed' and metadata.get('event_source_prefix_complete') is True
    totals = Counter()
    assigned, incomplete = {}, {}
    for owner, row in stats['rows'].items():
        lane = row.get('settled_damage')
        if not lane:
            continue
        hp, effective = lane['hp_evidence'], lane['effective_evidence']
        require(hp['legacy_complete_hits'] == hp['legacy_complete_hp_damage'] == 0, 'legacy history payout')
        amounts = dict(hits=hp['observed_hits'], hp_hits=hp['canonical_hits'], hp=lane['known_hp_damage'],
                       observed_shield=lane['known_shield_damage'], shield_hits=effective['shield_total_hits'],
                       effective_hits=effective['verified_hits'], effective_lower_bound=lane['effective_damage'] or 0,
                       nominal_hits=lane['nominal_hits'], nominal=lane['observed_damage'] or 0,
                       mitigation_hits=lane['mitigation_matched_hits'],
                       mitigation_before=lane['observed_mitigation_before'] or 0,
                       mitigation_after=lane['observed_mitigation_after'] or 0,
                       overkill_hits=lane['overkill_matched_hits'], overkill=lane['observed_overkill_damage'] or 0)
        totals.update(amounts)
        if lane['observed_hits']:
            assigned[owner] = amounts
            flags = dict(effective=effective['complete'], nominal=lane['observed_damage_complete'],
                         mitigation=lane['mitigation_complete'], overkill=lane['overkill_coverage_complete'],
                         skill_effective=lane['skill_split_effective_complete'], skill_nominal=lane['skill_split_complete'])
            incomplete[owner] = [axis for axis, ok in flags.items() if not ok]
    # A token or elemental source can have a different credited owner. Report
    # such moves separately, so equal global sums cannot hide a routing change.
    transfers = {}
    for key in sorted(set(assigned) | audit.sources.keys()):
        delta = differences(assigned.get(key, {}), audit.sources.get(key, {}))
        if delta:
            transfers[key] = delta
    # Unassigned hits still carry observed resources. Only compare the three
    # fields retained by history. This check proves neither complete evidence
    # nor player attribution, and never nets a routing discrepancy away.
    unassigned = stats.get('settlement_unassigned') or {}
    observed = dict(hits=totals['hits'] + unassigned.get('hits', 0),
                    hp=totals['hp'] + unassigned.get('hp', 0),
                    observed_shield=totals['observed_shield'] + unassigned.get('shield', 0))
    balance = differences(observed, {k: audit.total[k] for k in observed})
    # Native totals can include friendly damage. A difference is a comparison
    # of domains, never an authorization to pay the difference to an actor.
    result = dict(battle_id=data['battle_id'], final_ack=confirmed, assigned=totals,
                  observed_resources=observed, observed_resources_minus_original=balance,
                  assigned_minus_original=differences(totals, audit.total), assigned_by_owner=assigned,
                  owner_minus_direct_source=transfers, incomplete_by_owner=incomplete,
                  unassigned=stats.get('settlement_unassigned'), native_counters=None)
    if replay is not None:
        result['archive_replay'] = replay.compare(data)
    try:
        counters = archived_terminal_counters(data.get('last_sample'), metadata,
                                              publication=audit.counter_publication)
    except (ValueError, OverflowError) as error:
        # Report a contradictory comparison without erasing valid payments.
        result['native_counter_issue'] = str(error)
    else:
        if counters is not None:
            rows = (dict(zip(ROW_FIELDS, values)) for values in counters.rows)
            result['native_counters'] = dict(global_total=counters.global_total, by_source={
                r['id']: dict(native_damage=r['damage'], ledger_hp=audit.sources.get(r['id'], {}).get('hp', 0))
                for r in rows})
    return result


def has_native_opening(window):
    drain = window.get('drain') or {}
    return 'native_battle_start_events' in drain or 'native_battle_start_events_complete' in drain


def _android_ordinary(row):
    from event_probe import MUMU_C8_CONTRACT

    sample = row.get('sample') or {}
    window = row['events']
    return (not sample.get('autochess_context') and (
        (sample.get('battle_metadata') or {}).get('platform') == 'android'
        or window.get('probe_contract') == MUMU_C8_CONTRACT.describe()
        or (window.get('drain') or {}).get('probe_contract') == MUMU_C8_CONTRACT.describe()))


def _check_android_sample(row, identity, process, audit):
    """Rebind every ordinary window, including Destroy after the objects disappear."""
    from event_probe import MUMU_C8_CONTRACT, NativeJournalBinding, android_journal_identity

    window, sample = row['events'], row.get('sample')
    drain = window.get('drain')
    descriptor = MUMU_C8_CONTRACT.describe()
    require(window.get('probe_contract') == descriptor and type(drain) is dict
            and drain.get('probe_contract') == descriptor, 'missing Android C8 contract')
    tail = (row.get('kind') == 'end' and type(window.get('terminal_tail_version')) is int
            and window['terminal_tail_version'] == 1)
    if sample is None:
        require(tail and audit.android_anchor is not None, 'missing Android sample')
        sample = audit.android_anchor
    require(type(sample) is dict and sample.get('session') == f"{row['feed']}:{row['generation']}"
            and not sample.get('autochess_context') and 'native_window_guard' not in sample,
            'expected ordinary Android sample')
    for key in ('before', 'after', 'drain'):
        point = window.get(key)
        require(android_journal_identity(sample, point)
                and (audit.android_anchor is None or android_journal_identity(audit.android_anchor, point)),
                f'Android sample disagrees with guarded {key}')
        require(identity and all(NativeJournalBinding._same(point.get(k), identity.get(k)) for k in IDENTITY),
                'Android scope differs from opening')
    if tail:
        require(all(NativeJournalBinding._same(window['before'], item) for item in (
            window['after'], window.get('terminal_boundary'), drain.get('terminal_boundary'))),
            'Android terminal fence differs')
    for envelope in ((drain, window.get('terminal_raw_mark')) if tail else (drain, window['before'], window['after'])):
        require(type(envelope) is dict and all(type(envelope.get(key)) is int and envelope[key] == 8
                for key in ('partial_damage_version', 'atomic_hp_settlement_version')), 'expected Android C8')
    birth = tuple(sample['native_session'].rsplit(':', 5)[:3])
    require(process is None or process == birth, 'Android process changed within battle')
    if audit.android_anchor is None:
        require(audit.identity is None, 'missing Android opening binding')
        audit.android_anchor = {k: sample[k] for k in (
            'session', 'native_session', 'battle_metadata', 'battle_identity', 'observer_logger')}
    return birth


def check_ordinary_sample(row, identity, process, audit):
    """Bind each desktop sample to its own guarded read and the accepted opening."""
    from event_probe import NativePcBinding, _native_pc_mark_binding_valid

    if audit.android_anchor is not None or _android_ordinary(row):
        return _check_android_sample(row, identity, process, audit)
    sample, window = row.get('sample'), row['events']
    if sample is None and row.get('kind') != 'sample':
        return  # A terminal tail can consist solely of delivery evidence.
    require(type(sample) is dict and sample.get('session') == f"{row['feed']}:{row['generation']}",
            'sample session differs from battle')
    require((sample.get('battle_metadata') or {}).get('platform') == 'native_pc',
            'expected ordinary PC sample')
    for key in ('before', 'after'):
        if key == 'before' and key not in window:
            continue
        mark = window.get(key)
        require(type(mark) is dict and _native_pc_mark_binding_valid(sample, mark),
                f'sample disagrees with guarded {key} mark')
        require(identity and all(NativePcBinding._same(mark.get(k), identity.get(k)) for k in IDENTITY),
                'sample mark differs from opening')
    birth = tuple(sample['native_window_guard']['process_instance_before'])
    require(process is None or process == birth, 'process changed within battle')
    drain = window.get('drain')
    if drain is not None:
        require(all(NativePcBinding._same(drain.get(k), identity.get(k)) for k in IDENTITY)
                and all(k not in drain or NativePcBinding._same(drain[k], expected)
                        for k, expected in zip(('native_process_pid', 'native_process_created_filetime'), birth)),
                'sample drain differs from opening')
    return birth


class BattleSeries:
    """One ordinary desktop run, fresh ledger per verified opening."""

    def __init__(self):
        self.scopes = {}
        self.after = {}
        self.opening_events = {}
        self.process = None

    def select(self, row, receipts):
        from event_probe import verified_native_battle_start

        generation, window = row['generation'], row['events']
        require(type(generation) is int and generation > 0, 'invalid generation')
        previous = next(reversed(self.scopes), None)
        if generation == previous:
            require(not has_native_opening(window), 'repeated opening in generation')
            check_ordinary_sample(row, self.scopes[generation].identity, self.process, self.scopes[generation])
            return self.scopes[generation], row
        start = receipts.confirmed
        require(not receipts.pending and start == receipts.seen and not receipts.issues,
                'unconfirmed prefix at opening')
        if previous is not None:
            prior = receipts.generations.get(previous, {})
            require(generation > previous and prior.get('terminal_confirmed')
                    and prior['through'] == self.scopes[previous].cursor == start,
                    'new battle before confirmed terminal')
        drain = window.get('drain')
        require(row.get('kind') == 'sample' and type(drain) is dict and type(window.get('after')) is dict
                and type(row.get('sample')) is dict,
                'missing first ordinary sample')
        boundary = verified_native_battle_start(row['sample'], drain, window['after'], window=window)
        require(boundary is not None and boundary[0]['sequence'] == start,
                'missing or discontinuous native opening')
        audit = LedgerAudit()
        process = check_ordinary_sample(row, drain, None, audit)
        require(self.process in (None, process), 'process changed between battles')
        prefix = boundary[1]
        require(type(drain['through']) is int and type(drain['after']) is int
                and drain['through'] == window['sequence'] == start + len(prefix)
                and drain['after'] in (start, drain['through']), 'invalid retained opening range')
        if previous is not None:
            last = self.scopes[previous].identity
            point = boundary[0]
            # Unloading can advance either native counter between the previous
            # release and the next playing transition. No event may be skipped.
            require(last and drain['source_build'] == last['source_build'] and point['version'] == 2
                    and drain['native_session'] != last['native_session']
                    and point['previous_native_generation'] >= last['native_generation']
                    and point['previous_damage_settlement_scope'] >= last['damage_settlement_scope']
                    and drain['native_generation'] > last['native_generation']
                    and drain['damage_settlement_scope'] > last['damage_settlement_scope'],
                    'reused or unrelated native scope')
        self.process = process
        self.after[generation], self.opening_events[generation] = start, len(prefix)
        self.scopes[generation] = audit
        audit.cursor = start
        if prefix:
            # The storage envelope is an empty baseline, followed logically by
            # the independently verified range. Never edit the input batch.
            restored = dict(drain, after=start, events=prefix)
            if 'native_battle_start_hp_context' in drain:
                notes = drain['native_battle_start_hp_context']
                require(type(notes) is list and not drain.get('hp_context'), 'ambiguous opening observations')
                restored['hp_context'] = notes
            row = dict(row, events=dict(window, drain=restored))
        return audit, row

    def report(self, receipts, directory, *, replay=None):
        delivery = receipts.report()
        require(self.scopes and list(self.scopes) == list(receipts.generations)
                and delivery['status'] == 'observed_prefix_confirmed', 'incomplete series delivery')
        archives = {}
        for path in sorted(directory.glob('*.json')):
            raw = path.read_bytes()
            record = json.loads(raw)
            g = record['generation']
            require(type(g) is int and g in self.scopes and g not in archives
                    and record['battle_id'] == f'{receipts.feed}:{g}', 'unrelated or duplicate history')
            archives[g] = record, sha256(raw).hexdigest()
        require(archives.keys() == self.scopes.keys(), 'missing series history')
        results = []
        for g, audit in self.scopes.items():
            group = receipts.generations[g]
            require(group.get('terminal_confirmed') and group.get('terminal_owner_confirmed')
                    and group['after'] == self.after[g] and group['through'] == audit.cursor,
                    'missing or mismatched terminal receipt')
            require(audit.identity and all(v is not None for v in audit.identity.values()), 'missing capture identity')
            record, digest = archives[g]
            history = compare_history(audit, record, replay=replay)
            report = audit.report(include_observations=True)
            report.update(generation=g, after=self.after[g], retained_opening_events=self.opening_events[g],
                          history=dict(history, sha256=digest), zero_resource=audit.zero_resource)
            results.append(report)
        require(delivery['by_source'].get('native_battle_start_events', 0) == sum(self.opening_events.values()),
                'missing opening delivery')
        return dict(battles=results, through=results[-1]['through'], delivery=delivery)


class MuMuForeground:
    """A single unmodified capture_cli journal. No desktop headers or invented part IDs."""

    def __init__(self, head):
        self.head, self.target, self.writer = head, None, None
        self.closed = False

    def ingest(self, kind, data, line):
        if line == 1:
            header = data.get('log_header') or {}
            require(kind == 'metadata' and header.get('source') == 'foreground_capture'
                    and header.get('debug_mode') is True and header['settings']['platform'] == 'mumu'
                    and data.get('require_events') is True and data.get('head') == self.head == header['build']['head']
                    and type(self.head) is str and re.fullmatch('[0-9a-f]{40}', self.head),
                    'missing or mismatched foreground MuMu header')
            return
        require(not self.closed and kind not in ('metadata', 'log_header', 'failure', 'cleanup_error',
                'cleanup_deferred', 'event_capture_segment'), 'interrupted or mixed foreground journal')
        if kind == 'connected':
            diagnostics = data['diagnostics']
            pid, instance, version = data['pid'], data['process_instance'], diagnostics.get('version_actual')
            require(self.target is None and diagnostics.get('connection_ok') is True
                    and diagnostics.get('platform') == 'mumu' and diagnostics.get('version_status') == 'compatible'
                    and type(version) is str and version and type(pid) is int and pid > 0
                    and type(instance) is list and len(instance) == 2 and type(instance[0]) is str and instance[0]
                    and ':' not in instance[0] and type(instance[1]) is int and instance[1] > 0,
                    'unverified foreground MuMu process')
            self.target = (instance[0], str(instance[1]), str(pid)), 'android:' + version
        elif kind == 'observer_ready':
            probe = data.get('probe_source') or {}
            require(self.target and self.writer is None and type(data.get('native_android_worker_version')) is int
                    and data['native_android_worker_version'] == 1 and type(probe.get('assembly_version')) is int
                    and probe['assembly_version'] == 6 and probe.get('settlement_writer') == 'ledger'
                    and all(type(probe.get(key)) is str and re.fullmatch('[0-9a-f]{64}', probe[key])
                            for key in ('assembled_sha256', 'native_sha256', 'bridge_sha256')),
                    'expected one Android native C8 observer')
            self.writer = probe['assembled_sha256']
        elif kind == 'lifecycle_observation' and 'sequence' in (data.get('events') or {}):
            drain = data['events'].get('drain') or {}
            session = drain.get('native_session')
            require(self.writer and type(session) is str and _android_ordinary(data)
                    and (tuple(session.rsplit(':', 5)[:3]), drain.get('source_build')) == self.target,
                    'foreground observation changed Android process or build')
        elif kind == 'stopped':
            require(self.writer and not data.get('cleanup_errors'),
                    'unconfirmed foreground stop')
            self.closed = True


def audit_capture(files, history=None, *, expected_head=None, history_dir=None, mumu_cli=False):
    from event_probe import unique_message_fields

    files = sorted(files)
    foreground = MuMuForeground(expected_head) if mumu_cli else None
    if foreground:
        require(len(files) == 1 and files[0].name == 'capture.jsonl'
                and (history is not None or history_dir is not None),
                'MuMu CLI requires one capture.jsonl and matching history')
    require(history is None or history_dir is None, 'select a single record or a directory')
    series = BattleSeries() if history_dir is not None else None
    replay = HistoryReplay() if history is not None or history_dir is not None else None
    delivery_tools = run_path(str(Path(__file__).with_name('audit_event_receipts.py')))
    audit, receipts, sources = LedgerAudit(), delivery_tools['EventReceipts'](), {}
    run = None
    for path in files:
        require(path.name not in sources, 'duplicate part')
        receipts.start_part(path.name, foreground=bool(foreground))
        digest = sha256()
        with path.open('rb') as stream:
            for line, raw in enumerate(stream, 1):
                digest.update(raw)
                row = json.loads(raw, object_pairs_hook=unique_message_fields)
                kind, data = row['kind'], row['data']
                if foreground:
                    foreground.ingest(kind, data, line)
                if replay is not None:
                    # Feed the original observation, before a retained opening
                    # is projected into an ordinary batch for the resource audit.
                    replay.ingest(row, path.name, line)
                if line == 1:
                    if foreground:
                        run = None, foreground.head
                        continue
                    require(kind == 'log_header' and data.get('source') == 'desktop_capture', 'missing log header')
                    head = data['build']['head']
                    identity = data['desktop_run_id'], head
                    require(re.fullmatch('[0-9a-f]{40}', head) and re.fullmatch('[0-9a-f]{32}', identity[0])
                            and (expected_head is None or head == expected_head)
                            and (run is None or identity == run), 'mixed or unexpected capture identity')
                    run = identity
                    continue
                require(kind != 'log_header', 'unexpected header inside part')
                original = data
                if kind == 'lifecycle_observation' and 'sequence' in (data.get('events') or {}):
                    window = data['events']
                    try:
                        # A retained opening has the same representation in a
                        # single-battle journal. Keep the original for receipts.
                        if series is None and has_native_opening(window):
                            require(not receipts.generations, 'late native opening')
                            series = BattleSeries()
                        if series is not None:
                            if history_dir is None and series.scopes:
                                require(data['generation'] in series.scopes, 'expected one continuous scope')
                            audit, data = series.select(data, receipts)
                        elif (audit.android_anchor is not None or _android_ordinary(data)
                              or (data.get('sample') or {}).get('native_window_guard') is not None):
                            check_ordinary_sample(data, audit.identity or window.get('drain'), None, audit)
                    except ValueError as error:
                        raise ValueError(f'{path.name}:{line}: {error}') from error
                receipts.ingest(kind, original, line)
                if kind != 'lifecycle_observation':
                    continue
                window = data.get('events') or {}
                if 'sequence' not in window:
                    continue
                require('scope_successor_tail' not in window and 'scope_successor_head' not in window,
                        'expected one continuous scope')
                audit.observe_publication(window)
                drain = window.get('drain')
                if drain is not None:
                    require(drain['through'] == window['sequence'], 'window bound mismatch')
                    if data.get('kind') == 'sample':
                        audit.observe_catalog(window)
                    audit.add(drain, window=window, sample=data.get('sample'))
                else:
                    require(audit.cursor == window['sequence'], 'missing drain')
        require(path.stat().st_size > 0, 'empty part')
        sources[path.name] = digest.hexdigest()
    if foreground:
        require(foreground.closed, 'missing foreground stop')
    origin = (dict(source='foreground_capture', writer_sha256=foreground.writer)
              if foreground else dict(desktop_run_id=run[0]))
    if replay is not None:
        replay.finish(len(series.scopes) if history_dir is not None else 1)
    if history_dir is not None:
        result = series.report(receipts, history_dir, replay=replay)
        return dict(result, **origin, head=run[1], sources=sources)
    result = audit.report(include_observations=True)
    delivery = receipts.report()
    require(all(value is not None for value in audit.identity.values()), 'missing capture identity')
    result.update(**origin, head=run[1], sources=sources, delivery=delivery, history=None)
    if history is not None:
        raw = history.read_bytes()
        result['history'] = compare_history(audit, json.loads(raw), replay=replay)
        result['history']['sha256'] = sha256(raw).hexdigest()
    return result


def totals_reconciled(report):
    """Aggregate and diagnostic checks alone cannot establish who received a payment."""
    history = report['history']
    return bool(report['totals']['hits'] and not report['diagnostic_totals']['orphan_targets']
                and not report['issues'] and (not history or (
                    history['final_ack'] and not history.get('native_counter_issue')
                    and not history.get('observed_resources_minus_original')
                    and not history['assigned_minus_original']
                    and not (history['unassigned'] or {}).get('hits'))))


def reconciled(report):
    """A supplied history also needs a closed, matching product replay."""
    history = report['history']
    return totals_reconciled(report) and (
        history is None or (history.get('archive_replay') or {}).get('verified') is True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures', type=Path, help='Frozen directory containing exactly one continuous capture')
    records = parser.add_mutually_exclusive_group()
    records.add_argument('--history', type=Path, help='Matching single-player battle record')
    records.add_argument('--history-dir', type=Path,
                         help='Audit consecutive ordinary PC or Android battles with one matching JSON record per battle')
    parser.add_argument('--head', help='Require this full candidate commit')
    parser.add_argument('--mumu-cli', action='store_true',
                        help='Read one MuMu capture.jsonl with --head and matching history, without desktop parts')
    args = parser.parse_args()
    try:
        result = audit_capture(args.captures.glob('*.jsonl'), args.history, expected_head=args.head,
                               history_dir=args.history_dir, mumu_cli=args.mumu_cli)
    except (KeyError, TypeError, ValueError, OSError, OverflowError, AttributeError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    delivery = result['delivery']
    if (delivery['status'] != 'observed_prefix_confirmed' or delivery['confirmed_through'] != result['through']
            or delivery['terminal_review'] or not all(map(reconciled, result.get('battles', [result])))):
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
