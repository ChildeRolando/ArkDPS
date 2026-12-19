"""Post-battle fixed-hit scenarios for a witnessed, ordered chain of positive multipliers.

These calculations answer a conditional question. They neither infer who applied
a rate from the damage value nor simulate the rest of the battle.
"""
from fractions import Fraction
from math import comb

Q = 1 << 32
MAX_BITS = (1 << 63) - 1
MAX_EXTERNAL = 6  # at most 64 different subsets, never evaluated in the collector


class Unproved(ValueError):
    """A scenario does not have the stated domain or the required observations."""


def positive(value):
    if type(value) is not int or not 0 < value <= MAX_BITS:
        raise Unproved('quantity_outside_domain')
    return value


def multiply(value, rate):
    return positive((positive(value) * positive(rate)) >> 32)


def single_rate(before, after):
    """Solve after = floor(before * rate / Q) in non-wrapping Q32.32.

    Only apply this to an independently identified multiplication. A ratio
    between unrelated observations cannot establish an action or an actor.
    """
    x, y = positive(before), positive(after)
    low = (y*Q + x - 1) // x
    high = ((y+1)*Q - 1) // x
    if low > high:
        raise Unproved('no_exact_rate')
    if low != high:
        raise Unproved('ambiguous_rate')
    if multiply(x, low) != y:
        raise Unproved('rate_replay_mismatch')
    return low


def shares(base, steps, owner, cap, nominal, paid):
    """Keep self effects, toggle external actors together, in native order.

    Values and caps are raw integer bits. The shares are exact rational bits.
    Suppressing an action leaves the other recorded actions fixed, including
    their selection. The game might choose other actions in an actual rerun.
    """
    positive(base)
    positive(cap)
    positive(nominal)
    positive(paid)
    if not owner or not steps or any(not actor for actor, _ in steps):
        raise Unproved('unresolved_actor')
    if any(positive(rate) < Q for _, rate in steps):
        raise Unproved('reduction_not_amplification')
    slots = {}
    for actor, _ in steps:
        if actor != owner and actor not in slots:
            slots[actor] = len(slots)
    n = len(slots)
    if n > MAX_EXTERNAL:
        raise Unproved('too_many_external_actors')
    # Full replay first. Never distribute an unexplained residual.
    def scenario(mask):
        value = base
        for actor, factor in steps:
            if actor == owner or mask & (1 << slots[actor]):
                value = multiply(value, factor)
        return value, min(value, cap)

    count = 1 << n
    if scenario(count-1) != (nominal, paid):
        raise Unproved('full_replay_mismatch')
    return distribute(owner, slots, [scenario(mask) for mask in range(count)])


def distribute(owner, slots, values):
    """Exact average marginal contributions for already replayed coalitions.

    Bit i toggles every contribution of one provider. Entry zero keeps the
    recipient and their own actions. The last entry is the full scenario.
    """
    n = len(slots)
    if (owner in slots or set(slots.values()) != set(range(n))
            or n > MAX_EXTERNAL or len(values) != 1 << n or not values[0]
            or any(len(row) != len(values[0]) for row in values)):
        raise Unproved('invalid_coalitions')
    count = len(values)
    weights = [Fraction(1, n*comb(n-1, k)) for k in range(n)]

    def column(index):
        allocation = {owner: Fraction(values[0][index])}
        for actor, bit in slots.items():
            flag = 1 << bit
            allocation[actor] = sum((values[mask|flag][index] - values[mask][index])
                                    * weights[mask.bit_count()] for mask in range(count) if not mask & flag)
        if min(allocation.values()) < 0 or sum(allocation.values()) != values[-1][index]:
            raise Unproved('distribution_mismatch')
        return allocation

    return tuple(column(i) for i in range(len(values[0])))
