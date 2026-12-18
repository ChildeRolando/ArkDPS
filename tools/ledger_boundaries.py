"""Compare observed enemy HP boundaries after C8 release preflight.

Two equal endpoints cannot certify an interval. A difference identifies where
to look, never a missing payment. No combat classification or actor is used.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass

from atomic_hp import _scope
from atomic_resources import MAX_TARGETS, _integer, _number
from event_probe import validated_enemy_birth_proof


@dataclass
class _Life:
    address: str
    cid: str
    entry: int
    last: dict
    pending: int | None = None


class BoundaryBatch:
    """Only the references needed for one release, never a retained journal."""

    def __init__(self):
        self.claims = {}
        self.first = {}
        self.ends = set()

    def bind(self, sequence, body, journal):
        def claim(index, reference):
            if reference is not None:
                self.claims[reference] = sequence
                key = sequence, index
                self.first[key] = min(reference, self.first.get(key, reference))

        for frame in body['frames']:
            claim(frame['target_index'], frame['event_sequence'])
        for _, index, kind, _, _, reference in journal.writes:
            claim(index, reference)
            if kind in ('finish', 'fake_death'):
                self.ends.add((sequence, index))


def _point(row, hp):
    return dict(kind=row['kind'], sequence=row['sequence'], frame=row['frame'], hp=hp)


def _external_hp(row):
    proof = row.get('proof')
    return (isinstance(proof, dict) and proof.get('method') in (
            'Entity.OnAttributeDirty', 'Entity.SetHpInternal', 'Entity.SetHpInternalDirectly')
            and row.get('source', False) is None and type(row.get('amount')) is int and row['amount'] == 0
            and 'enemy_regen_ticks' not in row
            and _number(row.get('hp_before'), positive=True) and _number(row.get('hp_after'), positive=True))


class BoundaryAudit:
    """One instance per battle. Forget a broken binding until another real entry."""

    def __init__(self):
        self.active = {}
        self.addresses = {}
        self.clock = self.scope = None
        self.examples = []
        self.by_edge = defaultdict(Counter)
        self.counts = Counter()
        self.stops = Counter()

    def _forget(self, uid, reason):
        life = self.active.pop(uid, None)
        if life is not None:
            del self.addresses[life.address]
            self.stops[reason] += 1

    def _clear(self, reason):
        if self.active:
            self.stops[reason] += len(self.active)
            self.active.clear()
            self.addresses.clear()

    def _clock(self, row):
        frame, when = row.get('frame'), row.get('game_time')
        try:
            scope = _scope(row)
        except ValueError:
            self._clear('scope')
            return False
        if (not _integer(frame, zero=True) or not _number(when, positive=True)
                or 'native_autochess_scope' in row and scope is None):
            self._clear('clock')
            return False
        if self.clock is not None:
            f, t = self.clock
            if frame < f or when < t or frame == f and when != t:
                self._clear('clock')
            if self.scope != scope:
                self._clear('scope')
        self.clock, self.scope = (frame, when), scope
        return True

    def _entry(self, row, uid):
        self._forget(uid, 'new_entry')
        birth = validated_enemy_birth_proof(row)
        if birth is None or row.get('target_uid', uid) != uid:
            self.counts['unbound_entries'] += 1
            return
        address = birth['target_instance']
        self._forget(self.addresses.get(address), 'address_reused')
        if not _number(row.get('hp_after'), positive=True) or len(self.active) >= MAX_TARGETS:
            self.counts['unbound_entries'] += 1
            return
        self.active[uid] = _Life(address, birth['target'], row['sequence'], _point(row, row['hp_after']))
        self.addresses[address] = uid
        self.counts['bound_entries'] += 1

    def _compare(self, uid, life, row, before, after):
        prior = life.last
        change = 'lower' if before < prior['hp'] else 'higher' if before > prior['hp'] else 'equal'
        self.counts[change] += 1
        self.by_edge[prior['kind'] + '/' + row['kind']][change] += 1
        if change != 'equal' and len(self.examples) < 32:
            self.examples.append(dict(target_uid=uid, entry=life.entry, previous=prior,
                                      current=_point(row, before)))
        life.last = _point(row, after)
        life.pending = None

    def _root(self, row, batch):
        body = row['proof']['atomic_hp_commit']
        for index, target in enumerate(body['targets']):
            uid, address = target['target_uid'], target['target_instance']
            life = self.active.get(uid)
            if self.addresses.get(address) != uid:
                self._forget(self.addresses.get(address), 'address_reused')
                self._forget(uid, 'identity')
            elif life is not None:
                if not body['complete'] or not target['verified']:
                    self._forget(uid, 'unverified')
                elif (life.pending not in (None, row['sequence'])
                      or batch.first.get((row['sequence'], index), row['sequence']) <= life.entry):
                    self._forget(uid, 'overlap')
                else:
                    self._compare(uid, life, row, target['hp_before'], target['hp_after'])
                    if (row['sequence'], index) in batch.ends:
                        self._forget(uid, 'terminal')
                    continue
            self.counts['excluded_targets'] += 1

    def add(self, events, batch):
        for row in events:
            kind = row['kind']
            if not self._clock(row):
                if kind == 'atomic_hp_commit':
                    self.counts['excluded_targets'] += len(row['proof'][kind]['targets'])
                continue
            if kind == 'unknown':
                self._clear('unknown')
                continue
            if kind == 'atomic_hp_commit':
                self._root(row, batch)
                continue
            original = kind == 'damage_settlement'
            if not original and kind not in ('enemy_enter', 'enemy_finish', 'enemy_fake_death',
                                             'enemy_reborn', 'enemy_hp'):
                continue
            uid = row.get('target_uid' if original else 'target_instance')
            if not isinstance(uid, str) or not uid:
                self._clear('identity')
                continue
            if kind == 'enemy_enter':
                self._entry(row, uid)
                continue
            life = self.active.get(uid)
            if life is None:
                continue
            claim = batch.claims.get(row['sequence'])
            if (row.get('target') != life.cid or original and row.get('target_instance') != life.address
                    or row.get('target_uid', uid) != uid):
                self._forget(uid, 'identity')
            elif life.pending is not None and life.pending != claim:
                self._forget(uid, 'overlap')
            elif claim is not None:
                # A linked finish can precede the hit. Compare the opening
                # once, at its commit, then end the life at that same commit.
                life.pending = claim
            elif kind == 'enemy_hp' and _external_hp(row):
                self._compare(uid, life, row, row['hp_before'], row['hp_after'])
            else:
                self._forget(uid, 'lifecycle' if kind != 'enemy_hp' else 'unverified')

    def report(self):
        return dict(counts=dict(self.counts), by_edge={k: dict(v) for k, v in self.by_edge.items()},
                    stops=dict(self.stops), examples=list(self.examples))
