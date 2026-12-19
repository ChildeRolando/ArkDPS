"""Conditional assistance in a closed, single-attacker, single-target trial.

There is no attack scheduler here. Each counterfactual supplies its *own*
release times and ordered impacts. The caller must hold the initial state,
instructions, randomness and time horizon fixed and remove all help from
each excluded provider together. No SP feedback, other attackers, incoming
projectiles, regeneration or changing shield rules in this experiment.

An exact fit of the full branch is necessary but does not certify the other
branches. Nothing in this module issues player credit or runs during play.
"""
from dataclasses import dataclass

from .rdps_calculation import MAX_BITS, MAX_EXTERNAL, Unproved, distribute


@dataclass(frozen=True)
class Window:
    owner: str
    target: str       # One target lifetime, not a character or enemy key.
    controls: str     # Identity of fixed setup and instructions.
    start: int        # Inclusive simulation tick.
    stop: int         # Exclusive. Never derive it from the last hit.
    hp: int           # All amounts are raw Q32.32 bits.
    shield: int


@dataclass(frozen=True)
class Impact:
    action: int       # Index into this branch's releases, including misses.
    part: int         # Distinct sub-hit within that action.
    tick: int
    target: str
    attack: int       # After attack effects, before mitigation.
    base: int         # After mitigation, before final multipliers.
    nominal: int
    hp: int
    shield: int


@dataclass(frozen=True)
class Trace:
    window: Window
    releases: tuple[int, ...]
    impacts: tuple[Impact, ...]   # Settlement order, which can differ from release order.
    end_hp: int
    end_shield: int
    complete: bool


def _natural(n):
    return type(n) is int and 0 <= n <= MAX_BITS


def _totals(trace, window):
    if (type(trace) is not Trace or type(trace.window) is not Window or trace.complete is not True
            or trace.window != window or not all(map(_natural, (
                trace.window.start, trace.window.stop, trace.window.hp, trace.window.shield)))
            or type(trace.releases) is not tuple or type(trace.impacts) is not tuple):
        raise Unproved('incomparable_trace')
    last = window.start
    for tick in trace.releases:
        if not _natural(tick) or not last <= tick < window.stop:
            raise Unproved('invalid_release')
        last = tick
    hp, shield, last = window.hp, window.shield, window.start
    seen = set()
    nominal = 0
    for hit in trace.impacts:
        if (type(hit) is not Impact or hit.target != window.target
                or not _natural(hit.action) or hit.action >= len(trace.releases)
                or not _natural(hit.part) or not _natural(hit.tick)
                or not max(last, trace.releases[hit.action]) <= hit.tick < window.stop
                or (hit.action, hit.part) in seen):
            raise Unproved('unbound_impact')
        seen.add((hit.action, hit.part))
        last = hit.tick
        # Only a simple, non-refilling absorb shield and a fixed HP cap.
        # Check the supplied debits. Never fill an absent amount from a cap.
        if (not hp or not all(map(_natural, (hit.attack, hit.base, hit.nominal, hit.hp, hit.shield)))
                or hit.shield != min(shield, hit.nominal)
                or hit.hp != min(hp, hit.nominal - hit.shield)):
            raise Unproved('unsupported_settlement')
        nominal += hit.nominal
        hp -= hit.hp
        shield -= hit.shield
    if (not _natural(trace.end_hp) or not _natural(trace.end_shield)
            or (hp, shield) != (trace.end_hp, trace.end_shield)
            or not hp and trace.releases[-1] > last):
        raise Unproved('inconsistent_end')
    return nominal, window.hp - hp, window.shield - shield


def window_shares(observed, providers, scenarios):
    """Return conditional nominal, HP and shield allocations, in rational bits.

    A key is the frozenset of providers still helping. The cohort is declared
    separately so missing arms cannot silently shrink it. A negative marginal
    can be real when timing moves a hit outside another effect. Reject that
    trial for nonnegative transfers instead of clamping the marginal to zero.
    """
    if type(observed) is not Trace or type(observed.window) is not Window:
        raise Unproved('missing_observation')
    w = observed.window
    if (not all(type(s) is str and s.strip() for s in (w.owner, w.target, w.controls))
            or not all(map(_natural, (w.start, w.stop, w.hp))) or w.start >= w.stop or not w.hp):
        raise Unproved('invalid_window')
    _totals(observed, w)
    if (not isinstance(providers, (list, tuple, frozenset)) or not providers
            or not all(type(s) is str and s.strip() for s in providers) or w.owner in providers):
        raise Unproved('unresolved_provider')
    slots = {actor: i for i, actor in enumerate(sorted(set(providers)))}
    if len(slots) > MAX_EXTERNAL:
        raise Unproved('too_many_external_actors')
    count = 1 << len(slots)
    if not isinstance(scenarios, dict) or len(scenarios) != count:
        raise Unproved('incomplete_coalitions')
    values = []
    for mask in range(count):
        key = frozenset(actor for actor, bit in slots.items() if mask & (1 << bit))
        if key not in scenarios:
            raise Unproved('incomplete_coalitions')
        trace = scenarios[key]
        values.append(_totals(trace, w))
        if mask == count - 1 and trace != observed:
            raise Unproved('full_replay_mismatch')
        for bit in slots.values():
            if mask & (1 << bit):
                without = values[mask ^ (1 << bit)]
                if any(x < y for x, y in zip(values[mask], without)):
                    raise Unproved('negative_marginal')
    return distribute(w.owner, slots, values)
