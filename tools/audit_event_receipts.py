"""Offline checks for a continuous native event stream, independent of FPS.

An RPC can succeed with the wrong receipt. A terminal watermark still needs
independent reducer/counter and archive verification, even with a good reply.
"""
from collections import Counter
from re import search


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _index(value, first=0):
    _check(type(value) is int and first <= value < 2**53, 'invalid_index')
    return value


def _events(batch, after):
    records = batch['events']
    _check(type(records) is list and _index(batch['after']) == after
           and _index(batch['through']) == after + len(records)
           and all(_index(e['sequence']) == i for i, e in enumerate(records, after + 1)),
           'noncontiguous_batch')
    return records


class EventReceipts:
    """Use a single feed and cursor. Fail closed on a gap, reset or ambiguous join."""

    def __init__(self):
        self.feed = self.cursor = self.split = None
        self.observation = self.generation = self.seen = self.confirmed = self.parts = 0
        self.generations = {}
        self.pending = []
        self.issues = Counter()
        self.examples = []
        self.via = Counter()
        self.legacy = self.retries = self.replies = 0
        self.frida_rows = self.frida_replies = self.frida_through = 0
        self.last_advance = self.frida_source_change = self.frida_owner = None

    def _issue(self, reason, where):
        self.issues[reason] += 1
        if len(self.examples) < 12:
            self.examples.append(dict(reason=reason, where=where))

    def start_part(self, name, *, foreground=False):
        self.parts += 1
        if foreground:
            if self.parts != 1 or name != 'capture.jsonl':
                self._issue('unverified_part_order', name)
            return
        match = search(r'-part-(\d+)\.jsonl$', name)
        if not match or int(match[1]) != self.parts:
            self._issue('unverified_part_order', name)

    def ingest(self, kind, data, line):
        where = f'{self.parts}:{line}'
        try:
            if kind == 'lifecycle_observation':
                self._observe(data, where)
            elif kind == 'native_hook_request_timing' and data.get('op') == 'ack':
                self._ack(data, where)
            elif kind == 'native_pc_request_timing' and data.get('op') == 'ack':
                self._frida_ack(data)
            elif kind in ('connected', 'observer_ready', 'lifecycle_header') and self.seen:
                self.frida_source_change = where
            elif kind == 'native_source_diagnostics':
                owner = tuple(data.get(k) for k in ('pid', 'process_created_filetime', 'queue_epoch'))
                if self.seen and self.frida_owner not in (None, owner):
                    self.frida_source_change = where
                self.frida_owner = owner
            elif kind == 'terminal_ack_decision':
                self._terminal_decision(data, where)
            elif kind == 'event_capture_segment':
                self._issue('stream_segment_changed', where)
        except ValueError as exc:
            self._issue(str(exc), where)
        except (IndexError, TypeError, AttributeError, KeyError, OverflowError):
            self._issue('malformed_record', where)

    def _observe(self, row, where):
        feed, number, g = row['feed'], _index(row['sequence'], 1), _index(row['generation'])
        _check(type(feed) is str and feed and self.feed in (None, feed), 'feed_changed')
        self.feed = feed
        if number != self.observation + 1 or g < self.generation:
            self._issue('observation_gap_or_rollback', where)
        self.observation, self.generation = number, g
        event = row.get('events') or {}
        if 'sequence' not in event:
            _check(not any(k in event for k in ('drain', 'scope_successor_tail', 'scope_successor_head',
                                                'terminal_tail_version')), 'missing_event_sequence')
            return
        end = _index(event['sequence'])
        drain = event.get('drain')
        source = 'drain'
        if 'scope_successor_head' in event:
            head = event['scope_successor_head']
            _check(drain is None and 'scope_successor_tail' not in event and self.split is not None
                   and _index(head['version']) == 1 and _index(head['after']) == self.seen
                   and (_index(head['observation']), g, self.seen, end) == self.split, 'unmatched_head')
            self.split = None
            source = 'successor_head'
        else:
            _check(self.split is None, 'missing_head')
            if drain and ('native_battle_start_events' in drain or 'native_battle_start_events_complete' in drain):
                # The original baseline is empty. Validate the separate retained
                # range as delivery only. Business binding belongs to the ledger.
                prefix = drain['native_battle_start_events']
                _check(row['kind'] == 'sample' and g not in self.generations and not self.pending
                       and not any(k in event for k in ('scope_successor_tail', 'terminal_tail_version'))
                       and 'autochess_round_start_events' not in drain
                       and drain['native_battle_start_events_complete'] is True and drain['events'] == []
                       and _index(drain['after']) in (self.seen, end)
                       and _index(drain['through']) == _index(drain['native_battle_start_read_through']) == end
                       and _index(drain['initial_boundary']['sequence']) == self.seen == self.confirmed
                       and _index(drain['native_battle_start_read_after']) == self.seen
                       and _index(drain['native_battle_start_committed_sequence']) == self.seen
                       and type(prefix) is list and len(prefix) == end - self.seen
                       and all(_index(e['sequence']) == i for i, e in enumerate(prefix, self.seen + 1)),
                       'incomplete_native_battle_prefix')
                source = 'native_battle_start_events'
            elif (drain and not drain.get('events') and end > self.seen
                    and drain.get('autochess_round_start_events_complete') is True):
                _check(not _events(drain, end), 'unexpected_round_start_batch')
                prefix = drain['autochess_round_start_events']
                _check(type(prefix) is list and prefix and len(prefix) <= end
                       and all(_index(e['sequence']) == i for i, e in enumerate(prefix, end-len(prefix)+1))
                       and len(prefix) >= end - self.seen, 'incomplete_round_prefix')
                source = 'autochess_round_start_events'
            else:
                records = _events(drain, self.seen) if drain is not None else []
                _check(end == self.seen + len(records), 'unexplained_advance')
                if 'scope_successor_tail' in event:
                    tail = event['scope_successor_tail']
                    _check(_index(tail['version']) == 1 and _index(tail['after']) == self.seen, 'invalid_tail')
                    cursor = self.seen
                    for page in tail['window_pages']:
                        items = _events(page['batch'], cursor)
                        start = cursor - self.seen
                        n = min(len(items), max(0, len(records) - start))
                        _check(items[:n] == records[start:start+n], 'tail_content_changed')
                        cursor += len(items)
                    _check(cursor > end, 'missing_successor_events')
                    self.split = number, g + 1, end, cursor
        _check(end >= self.seen, 'sequence_rollback')
        group = self.generations.setdefault(g, dict(generation=g, after=self.seen, through=self.seen,
            batches=0, replies=0, cumulative=0, terminal_tail=None))
        _check(not group['terminal_tail'] or end == self.seen, 'advance_after_terminal')
        if 'terminal_tail_version' in event:
            _check(_index(event['terminal_tail_version']) == 1 and _index(event['read_after']) == self.seen
                   and _index(event['after']['sequence']) == end and group['terminal_tail'] is None,
                   'invalid_terminal_range')
            group['terminal_tail'] = dict(where=where, through=end)
        if end == self.seen:
            return
        _check(group['through'] == self.seen, 'generation_gap')
        if not group['batches']:
            group['first_batch'] = where
        group.update(last_batch=where, batches=group['batches'] + 1, through=end)
        self.via[source] += end - self.seen
        self.seen = end
        self.pending.append((g, end))
        self.last_advance = number

    def _terminal_decision(self, row, where):
        group = self.generations.get(self.generation)
        through = _index(row['through'])
        _check(_index(row['version']) == 1 and row['feed'] == self.feed
               and _index(row['generation'], 1) == self.generation
               and _index(row['observation'], 1) == self.observation
               and type(row['confirmed']) is bool and group and group['terminal_tail']
               and through == self.seen == group['terminal_tail']['through']
               and not group.get('terminal_owner_confirmed'), 'unbound_terminal_decision')
        group['terminal_decisions'] = group.get('terminal_decisions', 0) + 1
        group['terminal_decision_at'] = where
        group['terminal_owner_confirmed'] = row['confirmed']
        if row['confirmed']:
            _check(self.confirmed == through and not self.pending, 'missing_terminal_reply')
            group['terminal_confirmed'] = True

    def _frida_ack(self, row):
        # The desktop Frida wrapper checks the server's returned sequence.
        # It does not log cursor identity or previous ACK. Match one explicit
        # reply per advancing observation, leaving strict pending intact.
        self.frida_rows += 1
        _check(not self.cursor and not self.legacy, 'mixed_ack_formats')
        _check(self.observation == self.last_advance and self.frida_replies + 1 == len(self.pending)
               and not self.generations[self.generation].get('terminal_owner_confirmed')
               and self.frida_through < self.seen == _index(row.get('ack_sequence'), 1),
               'unexpected_frida_ack_range')
        _check(row.get('outcome') == 'success' and row.get('acknowledgement') == 'confirmed'
               and 'error_type' in row and row['error_type'] is None
               and not any(key.startswith('ack_') and key != 'ack_sequence' for key in row),
               'unconfirmed_frida_ack')
        self.frida_through = self.seen
        self.frida_replies += 1

    def _ack(self, row, where):
        _check(not self.frida_rows, 'mixed_ack_formats')
        if 'ack_version' not in row:
            self.legacy += 1
            return
        _check(_index(row['ack_version']) == 1, 'unsupported_ack')
        cursor = _index(row['ack_cursor'], 1)
        _check(self.cursor in (None, cursor) and row['ack_same_cursor'] is True, 'cursor_changed')
        self.cursor = cursor
        end = _index(row['ack_requested'], 1)
        _check(_index(row['ack_previous']) == self.confirmed and self.pending and end == self.seen,
               'unexpected_ack_range')
        if row['outcome'] in ('retry', 'transport_error'):
            _check(row['ack_returned'] is None and row['ack_reply_matches'] is False, 'ambiguous_retry')
            self.retries += 1
            return
        _check(row['outcome'] == 'success' and row['ack_reply_matches'] is True
               and _index(row['ack_returned']) == end, 'reply_mismatch')
        for generation, through in self.pending:
            group = self.generations[generation]
            group['cumulative' if through < end else 'replies'] += 1
            group.update(covered_through=through, last_reply=where)
        self.confirmed = end
        self.replies += 1
        self.pending.clear()

    def report(self, *, incomplete=False):
        issues = self.issues.copy()
        if incomplete:
            issues['unverified_journal_rows_or_parts'] += 1
        if self.split:
            issues['missing_successor_head'] += 1
        if self.legacy:
            issues['unsequenced_ack'] += self.legacy
        extra = {}
        if self.frida_rows:
            if self.frida_source_change:
                issues['frida_source_changed'] += 1
            # A bound local terminal decision is still insufficient for the
            # strict audit. Distinguish this from a missing sequential reply.
            matched = (not set(issues).difference({'missing_terminal_reply'})
                       and self.frida_rows == self.frida_replies == len(self.pending)
                       and self.frida_through == self.seen > 0)
            extra['frida_ordered'] = dict(status='matched' if matched else 'incomplete',
                rows=self.frida_rows, replies=self.frida_replies, matched_through=self.frida_through,
                cursor_verified=False, terminal_review=[g['generation'] for g in self.generations.values()
                    if g['terminal_tail'] and not (matched and g.get('terminal_owner_confirmed'))])
            issues['frida_ack_cursor_not_recorded'] += self.frida_rows
        if self.pending:
            issues['unconfirmed_batches'] += len(self.pending)
        if not self.seen:
            issues['no_observed_events'] += 1
        return dict(status='incomplete' if issues else 'observed_prefix_confirmed',
                    through=self.seen, confirmed_through=self.confirmed, by_source=self.via, **extra,
                    batches=sum(g['batches'] for g in self.generations.values()),
                    replies=self.replies, retries=self.retries, unsequenced=self.legacy,
                    terminal_review=[g['generation'] for g in self.generations.values()
                                     if g['terminal_tail'] and not g.get('terminal_confirmed')],
                    issues=issues, examples=self.examples, generations=list(self.generations.values()),
                    scope='Observed journal prefix and producer replies only. '
                          'Verify business acceptance, terminal counters and archive independently.')
