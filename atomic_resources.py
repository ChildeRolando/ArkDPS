"""Target balances and ordered resource writes for one bounded transaction.

No roster, attack classification or damage estimate is necessary to replay a
resource movement. A replay on its own never grants a payment to a player.
"""
from dataclasses import dataclass, field
from itertools import pairwise
from math import isfinite
import re
from struct import pack, unpack

MAX_FRAMES = 8192
MAX_TARGETS = 2048
MAX_SAFE = 9007199254740991


def _require(condition, message):
    if not condition:
        raise ValueError('atomic HP: ' + message)


def _integer(value, *, zero=False):
    return type(value) is int and (0 if zero else 1) <= value <= MAX_SAFE


def _number(value, *, positive=False):
    if type(value) not in (int, float):
        return False
    try:
        return isfinite(value) and (not positive or value >= 0)
    except OverflowError:
        return False


@dataclass
class _OwnedDebits:
    first: int
    last: int
    total: float = 0
    lethal: int = 0


@dataclass(frozen=True)
class ComponentLoss:
    """Missing optional detail. An old count cannot identify individual owners."""
    count: int
    owners: tuple | None
    may_hide_observation: bool


@dataclass
class _MovementEvidence:
    observed_debits: dict
    linked: dict
    stationary: set
    entry_bounds: dict
    hp_gap: bool
    hp_reconciled: bool
    closed: dict | None = None
    nested_conflicts: set = field(default_factory=set)

    def observed_amount(self, owner):
        """Sum of observed deductions only. Zero observations do not certify zero damage."""
        debit = self.observed_debits.get(owner)
        return debit.total if debit is not None else 0


def component_loss(body, nodes):
    """A dropped payload occupies a frame slot, never a payment or a write."""
    count = body.get('component_omitted', 0)
    _require(_integer(count, zero=True) and count <= len(nodes), 'invalid component bound')
    if not count:
        _require('omitted_frames' not in body, 'unexpected omission references')
        return None
    available = {key for key, node in nodes.items() if node['target_index'] is not None}
    _require(count <= len(available), 'component loss on unbound root')
    for group in (body['components'], body.get('observations', [])):
        _require(type(group) is list and len(group) + count <= len(available), 'invalid component bound')
        for row in group:
            owner = row.get('frame_id') if type(row) is dict else None
            _require(_integer(owner) and owner in available, 'invalid or repeated component owner')
            available.remove(owner)
    if 'omitted_frames' not in body:
        # A legacy count may have included observations. Even when only
        # one slot is possible, the archive supplies no owner reference.
        return ComponentLoss(count, None, any(nodes[key]['event_sequence'] is None for key in available))
    owners = body['omitted_frames']
    _require(type(owners) is list and len(owners) == count, 'invalid omission references')
    observation = False
    for key in owners:
        _require(_integer(key) and key in available, 'invalid or reused omitted frame')
        available.remove(key)
        node = nodes[key]
        if node['event_sequence'] is None:
            target = body['targets'][node['target_index']]
            _require(node['target_uid'] is not None and node['target_uid'] == target['target_uid'],
                     'omitted observation changed target')
            observation = True
    return ComponentLoss(count, tuple(owners), observation)


def _detached_finish(check, target, remaining):
    _require(check.keys() == {'version', 'sequence', 'target_uid', 'target_cid', 'endpoints', 'writer_hp'}
             and type(check['version']) is int and check['version'] == 1
             and _integer(check['sequence']) and target['verified']
             and check['target_uid'] == target['target_uid']
             and isinstance(check['target_cid'], str) and 0 < len(check['target_cid']) <= 128,
             'unbound retirement')
    pairs = check['endpoints']
    _require(type(pairs) is list and 0 < len(pairs) <= remaining
             and _number(check['writer_hp']) and check['writer_hp'] == 0
             and all(type(pair) is list and len(pair) == 2
                     and all(_number(hp) and hp == 0 for hp in pair) for pair in pairs),
             'invalid retirement endpoints')
    return check['sequence'], remaining - len(pairs)


def _owner_ranges(steps):
    # A transfer cursor counts completed writes, not calls. Both outgoing
    # and incoming owners can be observed at the very same cursor.
    for (start, owner), (end, _) in pairwise(steps):
        if owner is not None:
            yield start, end, owner


def _require_writer_order(steps, edges):
    """Match observed owners to the target stack without rewinding it."""
    # An unknown frame cannot prove who was active. The edge still counts
    # in the cursor and call nesting checks. Repeated observations need not
    # advance the stack. Taking the earliest match keeps every later option.
    known = (edge for edge in edges if edge[2] is not None)
    edge = next(known, None)
    for start, end, owner in _owner_ranges(steps):
        while edge is not None and edge[2] == owner and start <= edge[1] <= end:
            edge = next(known, None)
        if edge is None:
            return
    _require(edge is None, 'impossible writer order')


def _descendant(nodes, frame, ancestor):
    # The caller has replayed and bounded the tree (depth <= 32).
    while frame:
        frame = nodes[frame]['parent_frame_id']
        if frame == ancestor:
            return True
    return False


def _replay_write_windows(body, nodes, trace, owner_steps):
    """Bind post-finish calls to their writer without creating balance entries.

    The cursor counts actual transfers. Even a fully closed tree of calls
    cannot exclude a store and restore between two observed boundaries.
    """
    windows = body['write_windows']
    interrupted = {t: origin for t, origin, _, _ in body.get('interruptions', ())}
    _require(type(windows) is list and 0 < len(windows) <= len(interrupted), 'invalid writer count')
    budget = MAX_FRAMES
    for window in windows:
        _require(type(window) is dict and window.keys() == {
            'version', 'target', 'origin', 'sequence', 'owner', 'cut', 'edges'}
            and type(window['version']) is int and window['version'] in (1, 2)
            and type(window['cut']) is bool, 'invalid writer window')
        target, origin, owner = window['target'], window['origin'], window['owner']
        _require(_integer(target, zero=True) and _integer(origin, zero=True)
                 and interrupted.pop(target, None) == origin and _integer(owner)
                 and _integer(window['sequence']), 'detached writer window')
        finish = body['transfers'][origin]
        _require(finish[0] == owner and finish[4] == window['sequence'], 'wrong retirement owner')
        edges = window['edges']
        _require(type(edges) is list and 0 < len(edges) <= 2 * budget + 1, 'invalid writer edges')
        stack, cursor = [], origin + 1
        calls = peak = 0
        closed = changed = False
        missing_frame = different_frame = missing_hp = 0
        for row, edge in enumerate(edges, 1):
            _require(type(edge) is list and len(edge) == 4, 'invalid writer edge')
            tag, position, frame, hp = edge
            _require(type(tag) is int and _integer(position) and cursor <= position <= len(body['transfers'])
                     and (frame is None or _integer(frame) and frame in nodes
                          and nodes[frame]['target_index'] == target
                          and nodes[frame]['hp_span'][0] <= position <= nodes[frame]['hp_span'][1])
                     and (hp is None or (frame == owner or window['version'] == 2
                          and tag != 0 and frame is not None and _descendant(nodes, frame, owner))
                          and _number(hp, positive=True) and hp < 1e9),
                     'invalid writer boundary')
            cursor = position
            if tag > 0:
                # MaxHP notification, normal setter or direct setter.
                _require(tag in (1, 2, 3) and budget > 0 and len(stack) < 32, 'writer capacity')
                budget -= 1
                calls += 1
                stack.append(row)
                peak = max(peak, len(stack))
            elif tag < 0:
                _require(stack and stack.pop() == -tag, 'crossed writer returns')
            else:
                _require(not stack and row == len(edges) and calls and not window['cut'], 'invalid writer return')
                closed = True
            # The stack frame is an observation about the call, not proof
            # that the target instance or HP could be bound at this edge.
            if frame is None:
                missing_frame += 1
            elif frame != owner:
                different_frame += 1
            if hp is None:
                missing_hp += 1
            elif hp != 0:
                changed = True
        _require(calls > 0, 'empty writer window')
        _require_writer_order(owner_steps[target], edges)
        if trace is not None:
            trace.write_windows[target] = dict(sequence=window['sequence'], owner=owner, calls=calls, depth=peak,
                                               closed=closed, cut=window['cut'], unbound=missing_hp > 0,
                                               missing_frame=missing_frame, different_frame=different_frame,
                                               missing_hp=missing_hp, nonzero=changed, edges=edges)


@dataclass
class ResourceTrace:
    # Observed writes remain inspectable across a break. Their sum is not
    # a payable amount. The first broken boundary ends the proven prefix.
    writes: list
    breaks: dict
    absorption: dict
    withheld: set
    debits: dict
    recoveries: dict
    rebases: dict
    unchanged: set
    complete_shields: set
    write_windows: dict
    owner_steps: dict = field(default_factory=dict, repr=False)
    detached: dict = field(default_factory=dict)

    def observe(self, cursor, owner, index, kind, before, after, reference, witness=None):
        self.writes.append((owner, index, kind, before, after, reference))
        if witness is not None:
            self.detached[cursor] = witness
        if before == after:
            self.unchanged.add(cursor)
        elif owner is None:
            # No shared bucket for writers on unrelated instances.
            return
        elif kind == 'rebase':
            self.rebases[owner] = self.rebases.get(owner, 0) + (after - before)
        elif before > after:
            self.debits[owner] = self.debits.get(owner, 0) + (before - after)
        else:
            self.recoveries[owner] = self.recoveries.get(owner, 0) + (after - before)

    def interrupted_spans(self):
        """Partition observed writes at each target's first broken boundary.

        Cursors refer to the whole transfer journal, not to per-target counts.
        Resolve after replay because a later check can move a boundary back.
        Neither side authorizes payment. Even an empty suffix can have unknown
        activity (an attempted write need not have committed a transfer).
        owner_path lists possible innermost frames at the cut in traversal
        order. It does not assert that any one of them attempted the write.
        """
        spans = {}
        for index, (cursor, cause) in self.breaks.items():
            path = [owner for start, end, owner in _owner_ranges(self.owner_steps.get(index, ()))
                    if start <= cursor <= end]
            spans[index] = dict(cursor=cursor, cause=cause, before=[], after=[], owner_path=path)
        for position, write in enumerate(self.writes):
            span = spans.get(write[1])
            if span is not None:
                span['before' if position < span['cursor'] else 'after'].append(position)
        return spans

    def interrupt(self, index, cursor, cause):
        if index not in self.breaks or cursor < self.breaks[index][0]:
            self.breaks[index] = (cursor, cause)


def _verify_resource_exit(window, node, target, frame_count, last_write):
    """An HP window must end on its actual instance and a local witnessed write."""
    end = window.get('exit_witness')
    _require(type(end) is dict and end.keys() == {
        'target_instance', 'target_uid', 'target_cid', 'last_write', 'frames_seen'
    } and node['event_sequence'] is None and target['verified']
             and end['target_instance'] == target['target_instance']
             and end['target_uid'] == target['target_uid'] == node['target_uid']
             and end['target_cid'] == window['target_cid']
             and _integer(end['frames_seen']) and end['frames_seen'] == frame_count
             and _integer(end['last_write'], zero=True)
             and node['hp_span'][0] <= end['last_write'] == last_write < node['hp_span'][1],
             'unbound resource window exit')


_WINDOW_TOTALS = ('total_hp_debit', 'total_hp_heal', 'total_maxhp_rebase')
_WINDOW_KEYS = frozenset(('version', 'frame_id', 'entry_sequence', 'exit_sequence', 'target_cid',
                          'hp_before', 'hp_after', *_WINDOW_TOTALS))
_WINDOW_LAYOUTS = {4: _WINDOW_KEYS, 5: _WINDOW_KEYS | {'closing_frame_id'}, 6: _WINDOW_KEYS | {'exit_witness'}}


def _target_windows(body, nodes, primary, floor, stop, bind_window):
    """Index declarations only. The transfer stack proves who can open and close each one."""
    rows, targets = body['intervals'], body['targets']
    _require(type(rows) is list and len(rows) <= len(nodes), 'invalid target window bound')
    if len(targets) == 1 and primary is not None:
        _require(not rows, 'unexpected primary target window')
        return {}
    by_owner, groups = {}, {}
    for row in rows:
        version = row.get('version') if type(row) is dict else None
        _require(type(version) is int and version in _WINDOW_LAYOUTS and row.keys() == _WINDOW_LAYOUTS[version]
                 and _integer(row['frame_id']), 'invalid target window')
        owner = row['frame_id']
        _require(owner in nodes and owner not in by_owner, 'invalid target window owner')
        node = nodes[owner]
        index = node['target_index']
        entered, exited = row['entry_sequence'], row['exit_sequence']
        _require(index is not None and index != primary and targets[index]['verified']
                 and _integer(entered, zero=True) and _integer(exited, zero=True)
                 and floor <= entered <= exited < stop and (version == 6 or entered < exited)
                 and isinstance(row['target_cid'], str) and 0 < len(row['target_cid']) <= 128,
                 'target window has no bound owner')
        if version == 4:
            _require(node['event_sequence'] == exited, 'target window lacks its original hit')
        else:
            _require(node['event_sequence'] is None, 'payable resource window')
            if version == 5:
                # The ordered replay also requires this event to be inside the
                # opening frame, last on return, and used exactly once.
                key = row['closing_frame_id']
                _require(_integer(key) and key in nodes and nodes[key]['target_index'] == index
                         and nodes[key]['event_sequence'] == exited, 'invalid observation-only window')
        _require(all(_number(row[k], positive=True) for k in ('hp_before', 'hp_after', *_WINDOW_TOTALS[:2]))
                 and _number(row['total_maxhp_rebase']), 'invalid target window amounts')
        debit, heal, rebase = (row[k] for k in _WINDOW_TOTALS)
        _require(abs(row['hp_before'] - row['hp_after'] - (debit - heal - rebase))
                 <= max(.05, debit * 1e-6), 'target window does not conserve')
        if bind_window is not None:
            bind_window(row, node)
        groups.setdefault(index, []).append(row)
        by_owner[owner] = row

    for index, target in enumerate(targets):
        if index == primary or not target['verified']:
            continue
        spans = groups.get(index)
        _require(spans, 'missing verified target windows')
        # Old archives may list disjoint intervals in a different order.
        # Keep the original order at equal event cursors. Only the transfer
        # walk below can verify their write positions and actual returns.
        spans.sort(key=lambda row: row['entry_sequence'])
        hp, through = target['hp_before'], floor
        for row in spans:
            _require(through <= row['entry_sequence'] and hp == row['hp_before']
                     and row['target_cid'] == spans[0]['target_cid'], 'discontinuous target windows')
            hp, through = row['hp_after'], row['exit_sequence']
        _require(hp == target['hp_after'] and all(
            abs(sum(item[k] for item in spans) - target[k]) <= max(.05, abs(target[k]) * 1e-6)
            for k in _WINDOW_TOTALS), 'target windows disagree with ledger')
    return by_owner


def _detached_writer(witness, targets):
    """A valid setter pair with no matching Apply frame. Never a payment reference."""
    _require(type(witness) is dict and witness.keys() == {
        'version', 'target_index', 'target_instance', 'target_uid', 'target_cid', 'sequence'}
        and type(witness['version']) is int and witness['version'] == 1, 'invalid detached writer')
    index, uid = witness['target_index'], witness['target_uid']
    _require(_integer(index, zero=True) and index < len(targets)
             and not targets[index]['verified'] and witness['target_instance'] == targets[index]['target_instance']
             and type(uid) is str and re.fullmatch(r'[1-9][0-9]{0,9}', uid) and int(uid) <= 0xffffffff
             and type(witness['target_cid']) is str and 0 < len(witness['target_cid']) <= 128
             and (witness['sequence'] is None or _integer(witness['sequence'])),
             'unbound detached writer')
    return index


def _closed_windows(body, nodes):
    """Bind a returned owner to two independent cursors before an observed break."""
    proof = body['closed_hp']
    _require(body['complete'] and type(proof) is dict and proof.keys() == {'version', 'windows'}
             and type(proof['version']) is int and proof['version'] == 1
             and type(proof['windows']) is list and 0 < len(proof['windows']) <= len(nodes),
             'invalid closed HP proof')
    cuts = {index: origin for index, origin, _, _ in body['interruptions']}
    owners, through = {}, {}
    for row in proof['windows']:
        _require(type(row) is list and len(row) == 4, 'invalid closed HP window')
        owner, entry, exit_at, cid = row
        _require(_integer(owner) and owner in nodes and owner not in owners
                 and _integer(entry, zero=True) and _integer(exit_at) and entry < exit_at
                 and type(cid) is str and 0 < len(cid) <= 128, 'invalid closed HP owner')
        node = nodes[owner]
        index = node['target_index']
        _require(index in cuts and node['event_sequence'] == exit_at
                 and exit_at < body['transfers'][cuts[index]][4], 'HP window crosses its boundary')
        owners[owner] = (entry, cid)
        through[index] = cuts[index]
    return owners, through


def replay_transfers(body, nodes, fresh_floor, stop_sequence, bind=None, retire=None, trace=None, *, bind_window=None):
    """Replay each actual change under the innermost owner for that target.

    The frame list is in entry order. Its half-open movement spans must nest,
    and original events must close in return order. No endpoint or parent
    residual supplies a missing movement. Work and storage are linear.
    """
    flow = body['transfers']
    _require(type(flow) is list and len(flow) <= MAX_FRAMES, 'invalid transfer bound')
    targets = body['targets']
    if 'interruptions' in body:
        # A failed or concurrent write has no reliable pair of endpoints.
        # Bind its position to a real finish. Never append a synthetic write.
        boundaries = body['interruptions']
        _require(type(boundaries) is list and 0 < len(boundaries) <= len(targets), 'invalid boundary count')
        seen = set()
        for item in boundaries:
            _require(type(item) is list and len(item) == 4, 'invalid boundary')
            index, origin, stop, reason = item
            _require(_integer(index, zero=True) and index < len(targets) and index not in seen
                     and not targets[index]['verified'] and _integer(origin, zero=True)
                     and _integer(stop) and origin < stop <= len(flow)
                     and reason in ('post_finish_hp_setter', 'post_finish_max_hp_setter',
                                    'post_finish_enter', 'post_finish_recycled', 'post_finish_fake_death',
                                    'post_finish_reborn', 'post_finish_repeated'), 'invalid lifecycle interruption')
            finish = flow[origin]
            _require(type(finish) is list and len(finish) == 5 and finish[1] == 'finish'
                     and _integer(finish[0]) and finish[0] in nodes
                     and nodes[finish[0]]['target_index'] == index and _integer(finish[4]),
                     'interruption detached from finish')
            seen.add(index)
            if trace is not None:
                trace.interrupt(index, stop, reason)
    closed, through = _closed_windows(body, nodes) if 'closed_hp' in body else (None, None)
    # Closing HP, debits, recoveries and MaxHP net adjustment.
    balances = [[t['hp_before'], 0, 0, 0] for t in targets]
    primary = nodes[body['root_frame_id']]['target_index']
    windows = _target_windows(body, nodes, primary, fresh_floor, stop_sequence, bind_window)
    openings, active, stack = {}, {}, []
    # Ordinary hits and observations have an event number. An HP writer
    # does not. Track cursor cuts only when a window uses this second clock.
    cuts = [] if any(item['version'] == 6 for item in windows.values()) else None
    last_write = [-1] * len(targets) if cuts is not None else None
    # Use the same active stack for actual transfers and boundary evidence.
    # Normal payment replay without a writer window needs no second journal.
    owner_steps = {} if 'write_windows' in body else None
    if trace is not None:
        owner_steps = trace.owner_steps
    debits, linked, stationary, retired = {}, {}, set(), set()
    # Sequence bounds follow the actual traversal, including nested returns
    # and linked observations, even when a component was omitted for space.
    order, entry_positions, bounds = [fresh_floor], {}, {}
    # Validate nested intervals independently even on an interrupted target.
    # Do not promote them to ordinary stationary or verified frames.
    nested_conflicts = set()
    last_change = [-1] * len(targets)
    cursor, remaining = 0, MAX_FRAMES
    hp_gap = False
    # This is numerical continuity of the observed journal. A target can
    # balance even when no original or player is eligible to claim its cost.
    reconciled = body.get('complete', True) and not body.get('interruptions')
    instances = {}

    def index_identity(index, uid):
        nonlocal reconciled
        # A second UID at a recycled address is evidence too. It cannot
        # belong to a paid target at another address in this transaction.
        if uid is None:
            reconciled = False
            if trace is not None:
                trace.interrupt(index, cursor, 'missing_identity')
            return
        previous = instances.setdefault(uid, index)
        if previous != index:
            reconciled = False
            _require(not (targets[index]['verified'] or targets[previous]['verified']), 'ambiguous resource instance')
            _require(not through or (index not in through and previous not in through), 'ambiguous closed instance')
            if trace is not None:
                trace.interrupt(index, cursor, 'ambiguous_instance')
                trace.interrupt(previous, cursor, 'ambiguous_instance')

    for index, target in enumerate(targets):
        index_identity(index, target['target_uid'])

    def advance(stop):
        nonlocal cursor, remaining, hp_gap, reconciled
        _require(cursor <= stop <= len(flow), 'overlapping transfer spans')
        while cursor < stop:
            item = flow[cursor]
            _require(type(item) is list and len(item) == 5, 'invalid transfer')
            owner, kind, before, after, reference = item
            _require(kind in ('hp', 'rebase', 'finish', 'fake_death')
                     and _number(before, positive=True) and _number(after, positive=True)
                     and (kind not in ('finish', 'fake_death') or before > 0 and after == 0),
                     'invalid transfer movement')
            witness = None
            if owner is None:
                witness, node = reference, None
                index = _detached_writer(witness, targets)
                reference = witness['sequence']
                if witness['target_uid'] != targets[index]['target_uid']:
                    reconciled = False
                    index_identity(index, witness['target_uid'])
                    if trace is not None:
                        trace.interrupt(index, cursor, 'identity')
            else:
                _require(_integer(owner) and owner in nodes, 'invalid transfer owner')
                node = nodes[owner]
                index = node['target_index']
                _require(active.get(index) and active[index][-1] == owner, 'transfer outside its owner')
                _require(owner not in windows or windows[owner]['version'] in (4, 6), 'observation window owns a transfer')
            if last_write is not None:
                last_write[index] = cursor
            target = targets[index]
            balance = balances[index]
            if kind == 'finish' and type(reference) is dict:
                if retire is not None:
                    reference, remaining = retire(reference, target, node, remaining)
                else:
                    reference, remaining = _detached_finish(reference, target, remaining)
            connected = index not in retired and balance[0] == before
            if not connected or reference is None and (kind == 'finish' or kind == 'rebase' and before != after):
                reconciled = False
            if trace is not None:
                if not connected:
                    trace.interrupt(index, cursor, 'write_after_finish' if index in retired else 'opening')
                if reference is None and (kind == 'finish' or kind == 'rebase' and before != after):
                    trace.interrupt(index, cursor, 'missing_observation')
                trace.observe(cursor, owner, index, kind, before, after, reference, witness)
            if target['verified'] or (through and cursor < through.get(index, 0)):
                _require(connected, 'disconnected HP transfer')
                if kind == 'finish':
                    _require(reference is not None and node['event_sequence'] is not None,
                             'unbound lethal transfer')
                elif kind == 'rebase':
                    _require(before == after or reference is not None, 'unwitnessed MaxHP change')
            if kind == 'finish':
                retired.add(index)
            balance[0] = after
            if before != after:
                last_change[index] = cursor
            if kind == 'rebase':
                balance[3] += after - before
            elif after > before:
                balance[2] += after - before
            elif after < before:
                balance[1] += before - after
                # A real deduction on an observation-only frame cannot be
                # represented by any original, even on a rejected target.
                if node is None or node['event_sequence'] is None:
                    hp_gap = True
                # A bad target cannot pay, but the actual writes still
                # constrain every receipt claiming this frame's resources.
                if owner is not None:
                    state = debits.setdefault(owner, _OwnedDebits(cursor, cursor))
                    state.total += before - after
                    state.last = cursor
                    state.lethal += int(after == 0)
            if reference is not None:
                _require(_integer(reference) and order[-1] < reference < stop_sequence
                         and reference not in linked, 'invalid transfer observation order')
                if bind is not None:
                    bind(reference, node, kind, before, after, witness)
                order.append(reference)
                linked[reference] = owner
            cursor += 1

    def close():
        nonlocal reconciled
        node = stack.pop()
        owner, index = node['frame_id'], node['target_index']
        advance(node['hp_span'][1])
        if index is None:
            return
        outer = active[index][0]
        active[index].pop()
        if active[index] and (last_change[index] >= node['hp_span'][0]
                              or node['hp_endpoints'][0] != node['hp_endpoints'][1]
                              or node['hp_endpoints'][1] != balances[index][0]
                              or node.get('hp_loss', 0) != 0):
            nested_conflicts.update(active[index])
        if owner_steps is not None:
            owner_steps[index].append((cursor, active[index][-1] if active[index] else None))
        if node['hp_endpoints'][1] is None or node['hp_endpoints'][1] != balances[index][0]:
            reconciled = False
            if trace is not None:
                trace.interrupt(index, cursor, 'closing')
        if closed and owner in closed:
            debit = debits.get(owner)
            _require(cursor <= through[index] and debit is not None and not debit.lethal and debit.total > 0
                     and node['hp_endpoints'][1] == balances[index][0] and balances[index][0] > 0
                     and node['hp_loss'] == debit.total, 'unproved closed HP debit')
        if targets[index]['verified']:
            _require(node['hp_endpoints'][1] == balances[index][0], 'disconnected frame HP closing')
            if last_change[index] < node['hp_span'][0]:
                stationary.add(owner)
            amount = debits[owner].total if owner in debits else 0
            _require(not amount or node['event_sequence'] is not None, 'positive frame has no original event')
            if index != primary:
                openings[outer][1] += amount
            if trace is None or 'hp_loss' in node:
                _require(node['hp_loss'] == amount, 'reported HP differs from owned writes')
        if owner in windows:
            start, assigned = openings.pop(owner)
            window, end = windows[owner], balances[index]
            _require(abs(assigned - window['total_hp_debit']) <= max(.05, window['total_hp_debit'] * 1e-6),
                     'target window attribution mismatch')
            _require(start[0] == window['hp_before'] and end[0] == window['hp_after']
                     and [end[i] - start[i] for i in range(1, 4)] ==
                     [window['total_hp_debit'], window['total_hp_heal'], window['total_maxhp_rebase']],
                     'target window disagrees with transfers')
        if node['event_sequence'] is not None:
            _require(order[-1] < node['event_sequence'], 'disordered transfer owner')
            order.append(node['event_sequence'])
            k = entry_positions[owner]
            bounds[owner] = (order[k - 1], order[k])
            if closed and owner in closed:
                _require(order[k - 1] <= closed[owner][0] < order[k], 'closed HP entry out of order')
        if owner in windows:
            if cuts is not None:
                cuts.append((len(order), window['exit_sequence']))
            if window['version'] == 6:
                _require(owner not in debits, 'resource window claims a debit')
                _verify_resource_exit(window, node, targets[index], len(entry_positions), last_write[index])
            else:
                k = entry_positions[owner]
                _require(k < len(order) and order[k - 1] <= window['entry_sequence'] < order[k]
                         and window['exit_sequence'] == order[-1], 'disordered target window')

    for node in nodes.values():
        parent, key, index = node['parent_frame_id'], node['frame_id'], node['target_index']
        span = node['hp_span']
        _require(type(span) is list and len(span) == 2 and all(_integer(n, zero=True) for n in span)
                 and span[0] <= span[1] <= len(flow), 'invalid transfer span')
        while stack and stack[-1]['frame_id'] != parent:
            close()
        _require((stack and stack[-1]['frame_id'] == parent) or (not stack and parent == 0)
                 and span == [0, len(flow)], 'disconnected transfer tree')
        _require(len(stack) < 32, 'excessive transfer depth')
        advance(span[0])
        entry_positions[key] = len(order)
        endpoints = node['hp_endpoints']
        if index is None:
            # This root supplies only the extent of an observed invocation.
            # Never add it to the per-target owner stack. Its children still
            # need real target windows, even if only one instance was seen.
            _require(key == body['root_frame_id'] and node['target_uid'] is node['event_sequence'] is None
                     and endpoints == [None, None], 'unbound root claims target evidence')
            stack.append(node)
            continue
        _require(type(endpoints) is list and len(endpoints) == 2
                 and all(n is None or _number(n) for n in endpoints), 'invalid frame HP endpoints')
        if targets[index]['verified'] or (closed and key in closed):
            _require(all(_number(n, positive=True) for n in endpoints)
                     and endpoints[0] == balances[index][0], 'disconnected frame HP opening')
        same_instance = node['target_uid'] == targets[index]['target_uid']
        if not same_instance or endpoints[0] is None or endpoints[0] != balances[index][0]:
            reconciled = False
        if targets[index]['verified'] or (through and index in through):
            _require(same_instance, 'transfer frame changed target')
        elif not same_instance:
            uid = node['target_uid']
            _require(uid is None or type(uid) is str and re.fullmatch(r'[1-9][0-9]{0,9}', uid)
                     and int(uid) <= 0xffffffff, 'invalid resource UID')
            index_identity(index, uid)
        if trace is not None:
            if not same_instance:
                trace.interrupt(index, cursor, 'identity')
            if endpoints[0] is None or endpoints[0] != balances[index][0]:
                trace.interrupt(index, cursor, 'opening')
        chain = active.setdefault(index, [])
        if chain and (not same_instance or endpoints[0] is None or endpoints[0] != balances[index][0]):
            nested_conflicts.update(chain)
        if index != primary and targets[index]['verified']:
            # One outer owner for this instance. Intervening frames on other
            # targets neither open a new window nor release this one.
            _require((key in windows) == (not chain), 'missing or nested target window')
            window = windows[chain[0] if chain else key]
            number = node['event_sequence']
            _require(number is None or window['entry_sequence'] < number <= window['exit_sequence'],
                     'hit outside target window')
        chain.append(key)
        if owner_steps is not None:
            owner_steps.setdefault(index, []).append((cursor, key))
        if key in windows:
            openings[key] = [balances[index].copy(), 0]
            if cuts is not None:
                cuts.append((len(order), windows[key]['entry_sequence']))
        stack.append(node)
    while stack:
        close()
    if cuts is not None:
        # All calls share the event cursor, including siblings on other targets.
        # Equal cuts are possible only between the same two observed events.
        previous = fresh_floor
        for position, number in cuts:
            upper = order[position] if position < len(order) else stop_sequence
            _require(_integer(number, zero=True) and previous <= number
                     and order[position - 1] <= number < upper, 'disordered resource window')
            previous = number
    for index, (target, balance) in enumerate(zip(targets, balances)):
        if balance[1] != target['total_hp_debit']:
            hp_gap = True
        if balance != [target['hp_after'], target['total_hp_debit'], target['total_hp_heal'],
                       target['total_maxhp_rebase']]:
            reconciled = False
            if trace is not None:
                trace.interrupt(index, cursor, 'totals')
            _require(not target['verified'], 'target differs from its transfer journal')
    if 'write_windows' in body:
        _replay_write_windows(body, nodes, trace, owner_steps)
    return _MovementEvidence(debits, linked, stationary, bounds, hp_gap, reconciled, closed, nested_conflicts)


def execution_owners(body, nodes, movements):
    """Verify each original's resource path separately from target continuity.

    Transfers have already been replayed on the owner stack. A signed return
    can corroborate those debits, never replace them. Interleaved writes for
    other subjects do not affect this path. Work is linear in the commit.
    """
    facts = body.get('components')
    _require(type(facts) is list and len(facts) <= MAX_FRAMES, 'invalid component count')
    balances = {}
    for fact in facts:
        if type(fact) is not dict or 'execution' not in fact:
            continue
        owner = fact.get('frame_id')
        _require(_integer(owner) and owner in nodes and owner not in balances, 'invalid execution owner')
        frame, proof = nodes[owner], fact['execution']
        _require(owner not in movements.nested_conflicts, 'conflicting nested execution')
        _require(frame['target_index'] is not None, 'execution has no target')
        target = body['targets'][frame['target_index']]
        _require(target['unattributed_hp_debit'] == target['unbound_hp_debit'] == 0
                 and target['total_hp_debit'] == target['attributed_hp_debit'] == target['event_bound_hp_debit'],
                 'execution has an unallocated debit')
        debit = movements.observed_debits.get(owner)
        _require(body['complete'] and fact.get('version') == 9 and debit and debit.total > 0
                 and frame['hp_loss'] == debit.total and frame['event_sequence'] is not None
                 and _integer(fact.get('source_instance_uid')) and frame['source']
                 and type(fact.get('hit_accumulator')) is dict, 'unbound execution')
        _require(type(proof) is dict and proof.keys() == {'version', 'completed', 'cancel',
                 'unit_return_at', 'signed_open', 'signed_close', 'offer', 'remainder'}
                 and _integer(proof['version']) and proof['version'] == 1 and proof['completed'] is True
                 and type(proof['cancel']) is int and proof['cancel'] == 0
                 and _integer(proof['unit_return_at'], zero=True)
                 and frame['hp_span'][0] <= proof['unit_return_at'] <= debit.first,
                 'invalid execution order')
        raw = debit.total * (1 << 32)
        _require(raw <= MAX_SAFE and int(raw) == raw and proof['signed_open'] == '0'
                 and proof['signed_close'] == str(-int(raw)), 'execution contradicts HP writes')
        balances[owner] = frame['hp_endpoints'][0]
    if not balances:
        return ()
    for owner, kind, before, after, ref in body['transfers']:
        if owner not in balances:
            continue
        _require(before == balances[owner] and 0 <= after <= before
                 and (kind != 'rebase' or before == after), 'disconnected execution')
        if kind == 'finish':
            seq = ref['sequence'] if type(ref) is dict else ref
            _require(movements.linked.get(seq) == owner, 'unbound execution observation')
        balances[owner] = after
    for owner, closing in balances.items():
        node = nodes[owner]
        _require(node['hp_endpoints'][1] == closing and node['hp_endpoints'][0] - closing == node['hp_loss'],
                 'unbalanced execution')
    # Writer calls are observations only. Any conflict or open edge vetoes
    # the owner concerned without imposing a decision on unrelated frames.
    interrupted = {body['transfers'][origin][0]: reason
                   for _, origin, _, reason in body.get('interruptions', ())}
    for window in body.get('write_windows', ()):
        owner = window['owner']
        if owner in balances:
            edges = window['edges']
            _require(interrupted.get(owner) in ('post_finish_hp_setter', 'post_finish_max_hp_setter'),
                     'execution crossed a lifecycle boundary')
            _require(not window['cut'] and edges[-1][0] == 0
                     and edges[-1][2] == owner
                     and all(edge[2] is not None and edge[3] == balances[owner]
                             and (edge[0] >= 0 or edges[-edge[0]-1][2] == edge[2])
                             for edge in edges),
                     'conflicting execution boundary')
            del interrupted[owner]
    _require(interrupted.keys().isdisjoint(balances), 'missing execution boundary')
    return balances.keys()


def _nonnegative_fixed_bits(value):
    if type(value) is str and re.fullmatch(r'0|[1-9][0-9]{0,18}', value):
        raw = int(value)
        if raw <= (1 << 63) - 1:
            return raw
    return None


def _hit_accumulator(total, layers, hp):
    """Recompute absorption from one ordered set of observed assignments."""
    fields = {'apply_entry_bits', 'apply_return_bits', 'unit_entry_bits', 'unit_return_bits',
              'unit_input', 'unit_output', 'blocks'}
    endpoints = {'entry_bits', 'return_bits'}
    assignment = endpoints | {'assign_entry_bits', 'assign_return_bits', 'absorbed_bits'}
    _require(type(total) is dict and total.keys() == fields, 'invalid hit accumulator')
    raw = _nonnegative_fixed_bits(total['apply_return_bits'])
    _require(raw is not None and raw <= MAX_SAFE
             and total['apply_entry_bits'] == total['unit_entry_bits'] == '0'
             and total['unit_return_bits'] == total['apply_return_bits']
             and _number(total['unit_input']) and total['unit_input'] > 0
             and _number(total['unit_output'], positive=True)
             and (hp is None or hp <= total['unit_output']),
             'hit accumulator endpoints disagree')
    # The attack can change inside Unit before the first shield. Only observed
    # assignments move the accumulator. A stationary block is still a receipt.
    blocks = total['blocks']
    _require(type(blocks) is list and len(blocks) <= MAX_FRAMES, 'invalid hit accumulator blocks')
    ordered = sorted(layers or (), key=lambda item: item['entry_order'])
    balance = index = 0
    remainder = None
    for block in blocks:
        _require(type(block) is dict and block.keys() in (endpoints, assignment)
                 and block['entry_bits'] == str(balance), 'invalid hit accumulator block')
        if block.keys() == endpoints:
            _require(block['return_bits'] == str(balance), 'stationary block changed accumulator')
            continue
        _require(index < len(ordered), 'missing shield layer')
        layer = ordered[index]
        delta = _nonnegative_fixed_bits(block['absorbed_bits'])
        _require(delta is not None and 0 < delta <= raw
                 and block['assign_entry_bits'] == block['assign_return_bits'] == str(balance)
                 and block['return_bits'] == str(balance + delta)
                 and layer['version'] == 2 and layer['absorbed'] == delta / 4294967296
                 and (remainder is None or layer['incoming'] == remainder),
                 'hit accumulator assignment disagrees with layer')
        balance += delta
        index += 1
        remainder = layer['incoming'] - layer['absorbed']
    _require(balance == raw and index == len(ordered)
             and (remainder is None or remainder == total['unit_output']), 'hit accumulator does not conserve')
    return raw / 4294967296


def _float32(value):
    try:
        return unpack('<f', pack('<f', value))[0]
    except OverflowError:
        return None


def _frame_visits(nodes):
    """The application tree has already passed transfer and depth checks."""
    stack = []
    for owner, node in nodes.items():
        while stack and stack[-1] != node['parent_frame_id']:
            stack.pop()
            if stack:
                yield tuple(stack)
        stack.append(owner)
        yield tuple(stack)
    while len(stack) > 1:
        stack.pop()
        yield tuple(stack)


def _check_shield_order(nodes, edges):
    # An unrecorded attempt can leave gaps, never duplicate positions or
    # crossing returns. Match both edges against the earliest eligible frame
    # visit. Later observations cannot advance back to a completed child.
    visits = _frame_visits(nodes)
    active = next(visits, ())
    pending = []
    copying = False
    for position in sorted(edges):
        owner, version, closing = edges[position]
        # A copied Execute checks the top Apply on both sides. A direct
        # modifier reference may instead belong to a still-active ancestor.
        while active and (active[-1] != owner if version == 2 else owner not in active):
            _require(not copying, 'intervening Apply during shield copy')
            active = next(visits, ())
        _require(active, 'impossible shield owner order')
        if closing is not None:
            if version == 2:
                # The producer disallows another Execute while a copied
                # modifier is active, even on a different buff or target.
                _require(not copying, 'overlapping shield copies')
                copying = True
            pending.append(closing)
        else:
            _require(pending and pending.pop() == position, 'crossed shield callbacks')
            if version == 2:
                copying = False
    _require(not pending, 'unclosed shield callbacks')


class ShieldLedger:
    """Each root owns one bounded set of layers, shared across all targets."""

    def __init__(self, *, nodes=None):
        self.layers = {}
        self.total_layers = self.total_blocks = 0
        self.nodes = nodes
        self.edges = None

    def observe(self, target, shield, *, owner=None):
        layers = self.layers
        layer_fields = {'version', 'layer_id', 'buff_uid', 'buff_key', 'entry_order', 'exit_order',
                        'before', 'after', 'absorbed', 'incoming'}
        layer_v2_fields = layer_fields | {'source_mode', 'debit_mode', 'assignment_input'}
        observed_shield = None
        if shield is not None:
            _require(type(shield) is list and len(shield) <= MAX_FRAMES, 'invalid shield component bound')
            self.total_layers += len(shield)
            _require(self.total_layers <= MAX_FRAMES, 'root shield layer budget exceeded')
            observed_shield = 0.0 if shield else None
            for layer in shield:
                _require(type(layer) is dict and type(layer.get('version')) is int
                         and layer['version'] in (1, 2)
                         and layer.keys() == (layer_fields if layer['version'] == 1 else layer_v2_fields)
                         and isinstance(layer['layer_id'], str)
                         and re.fullmatch(r'0x[0-9a-fA-F]{1,16}', layer['layer_id'])
                         and int(layer['layer_id'], 16) > 0
                         and _integer(layer['buff_uid']) and isinstance(layer['buff_key'], str)
                         and 0 < len(layer['buff_key']) <= 200
                         and _integer(layer['entry_order']) and _integer(layer['exit_order'])
                         and layer['entry_order'] < layer['exit_order']
                         and all(_number(layer[key], positive=True)
                                 for key in ('before', 'absorbed', 'incoming'))
                         and layer['absorbed'] > 0 and layer['absorbed'] <= layer['before']
                         and layer['absorbed'] <= layer['incoming'],
                         'invalid shield layer receipt')
                if layer['version'] == 1:
                    _require(_number(layer['after'], positive=True)
                             and layer['before'] >= layer['after']
                             and abs(layer['before'] - layer['after'] - layer['absorbed']) <= .01,
                             'invalid shield layer receipt')
                else:
                    # The dynamic assignment may debit the entire incoming
                    # amount and become negative. Only the captured absorbed
                    # argument supplies shield damage, never this counter delta.
                    _require(type(layer['source_mode']) is str and layer['source_mode'] in ('dynamic', 'fixed')
                             and type(layer['debit_mode']) is str and layer['debit_mode'] in ('absorbed', 'incoming')
                             and layer['before'] > 0 and _float32(layer['before']) == layer['before']
                             and _number(layer['after']) and _float32(layer['after']) == layer['after']
                             and _number(layer['assignment_input']) and layer['assignment_input'] > 0
                             and layer['absorbed'] <= layer['assignment_input']
                             and (layer['debit_mode'] == 'incoming' or layer['after'] >= 0)
                             and abs(layer['assignment_input'] - layer['before']) <= .01
                             and layer['after'] == _float32(layer['assignment_input'] - layer[
                                 'absorbed' if layer['debit_mode'] == 'absorbed' else 'incoming']),
                             'invalid shield layer v2 receipt')
                if self.nodes is not None:
                    if self.edges is None:
                        self.edges = {}
                    start, stop = layer['entry_order'], layer['exit_order']
                    # componentOrder advances at most twice per admitted
                    # attempt. Paid and unclaimed observations share it.
                    _require(owner in self.nodes and stop <= 2 * MAX_FRAMES
                             and start not in self.edges and stop not in self.edges,
                             'invalid or repeated shield callback position')
                    self.edges[start] = (owner, layer['version'], stop)
                    self.edges[stop] = (owner, layer['version'], None)
                key = int(layer['layer_id'], 16)
                identity = (layer['buff_uid'], layer['buff_key'], target['target_uid'])
                bucket = layers.setdefault(key, (identity, []))
                _require(bucket[0] == identity, 'shield layer identity changed')
                bucket[1].append(layer)
                observed_shield += layer['absorbed']
            _require(observed_shield is None or _number(observed_shield, positive=True), 'shield sum overflow')
        return observed_shield

    def reconcile(self, total, layers, observed_hp, *, reported_hp=None):
        value = _hit_accumulator(total, layers, observed_hp)
        # A declaration can contradict the Unit output. It cannot reduce
        # the independently replayed debit, even on a denied target.
        _require(reported_hp is None or reported_hp <= total['unit_output'],
                 'reported HP contradicts accumulator')
        self.total_blocks += len(total['blocks'])
        _require(self.total_blocks <= MAX_FRAMES, 'root block budget exceeded')
        return value

    def close(self):
        if self.edges and self.total_layers > 1:
            _check_shield_order(self.nodes, self.edges)
        for _, receipts in self.layers.values():
            receipts.sort(key=lambda layer: layer['entry_order'])
            for left, right in zip(receipts, receipts[1:]):
                # V2 dynamic reads the very same stored Float32 output. A fresh
                # fixed input may differ; the V1 tolerance remains unchanged.
                continuous = (abs(left['after'] - right['before']) <= .01 if right['version'] == 1 else
                              right['source_mode'] == 'fixed' or left['after'] == right['before'])
                _require(left['exit_order'] <= right['entry_order']
                         and continuous,
                         'overlapping, repeated or disconnected shield layer receipts')


def resource_journal(body):
    """Project a validated C8 receipt onto the independent resource evidence.

    Deliberately omit reported per-frame losses, player identity, combat
    classification, offers, mitigation and terminal payment decisions.
    """
    def select(rows, fields):
        return [{key: row[key] for key in fields if key in row} for row in rows]

    journal = {k: body[k] for k in ('root_frame_id', 'transfers', 'intervals', 'interruptions',
                                     'write_windows', 'component_omitted', 'omitted_frames') if k in body}
    journal['frames'] = select(body['frames'], ('frame_id', 'parent_frame_id', 'target_index',
                                              'event_sequence', 'target_uid', 'hp_endpoints', 'hp_span'))
    journal['targets'] = select(body['targets'], ('target_instance', 'target_uid', 'verified', 'hp_before',
                                                  'hp_after', 'total_hp_debit', 'total_hp_heal',
                                                  'total_maxhp_rebase'))
    for name in ('components', 'observations'):
        journal[name] = select(body.get(name, ()), ('frame_id', 'shield_layers', 'hit_accumulator'))
    return journal


def replay_resources(body):
    """Audit a C8 journal with just target, transaction and write receipts.

    This verifies local arithmetic, nesting and continuity. Event provenance
    and permission to settle require the canonical stream preflight as well.
    The caller may strip all unrelated fields before replay.
    """
    targets, frames = body['targets'], body['frames']
    _require(type(targets) is list and 0 < len(targets) <= MAX_TARGETS
             and type(frames) is list and 0 < len(frames) <= MAX_FRAMES
             and _integer(body['root_frame_id']), 'invalid audit root')
    addresses, nodes = set(), {}
    for target in targets:
        address, uid = target['target_instance'], target['target_uid']
        _require(isinstance(address, str) and 0 < len(address) <= 32 and address not in addresses
                 and type(target['verified']) is bool and (uid is None and not target['verified']
                 or isinstance(uid, str) and re.fullmatch(r'[1-9][0-9]{0,9}', uid) and int(uid) <= 0xffffffff),
                 'invalid resource identity')
        addresses.add(address)
        for name in ('hp_before', 'hp_after', 'total_hp_debit', 'total_hp_heal', 'total_maxhp_rebase'):
            value = target[name]
            _require(value is None and not target['verified']
                     or _number(value, positive=name != 'total_maxhp_rebase'), 'invalid resource balance')
    for frame in frames:
        key, parent, index = frame['frame_id'], frame['parent_frame_id'], frame['target_index']
        seq = frame['event_sequence']
        _require(_integer(key) and key not in nodes and _integer(parent, zero=True)
                 and (parent in nodes if nodes else parent == 0 and key == body['root_frame_id'])
                 and (index is None and parent == 0 or _integer(index, zero=True) and index < len(targets))
                 and (seq is None or _integer(seq)),
                 'invalid audit frame')
        nodes[key] = frame
    trace = ResourceTrace(write_windows={}, writes=[], breaks={}, absorption={}, debits={}, recoveries={}, rebases={},
                          unchanged=set(), complete_shields=set(),
                          withheld={i for i, t in enumerate(targets) if not t['verified']})
    # Reject an invalid publication manifest, but keep it out of physical
    # movements. The complete stream preflight owns the loss report.
    component_loss(body, nodes)
    moves = replay_transfers(body, nodes, 0, MAX_SAFE + 1, trace=trace)
    ledger = ShieldLedger(nodes=nodes)
    seen = set()
    for group in (body['components'], body.get('observations', [])):
        _require(type(group) is list and len(group) <= len(nodes), 'invalid audit components')
        for item in group:
            owner = item['frame_id']
            _require(_integer(owner) and owner in nodes and nodes[owner]['target_index'] is not None
                     and owner not in seen, 'ambiguous resource owner')
            seen.add(owner)
            target = targets[nodes[owner]['target_index']]
            layers = item.get('shield_layers')
            value = ledger.observe(target, layers, owner=owner)
            total = item.get('hit_accumulator')
            if total is not None:
                value = ledger.reconcile(total, layers, moves.observed_amount(owner))
                trace.complete_shields.add(owner)
            if value is not None:
                trace.absorption[owner] = value
    ledger.close()
    return trace
