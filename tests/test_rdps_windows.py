"""A controlled timer is a counterexample generator, not a game timing formula."""
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
from types import ModuleType

import pytest

pkg = ModuleType('_rdps_window_research')
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / 'tools')]
sys.modules[pkg.__name__] = pkg
from _rdps_window_research.rdps_calculation import Q, Unproved, shares
from _rdps_window_research.rdps_windows import Impact, Trace, Window, window_shares

EMPTY, A, B, BOTH = map(frozenset, ('', 'A', 'B', 'AB'))
W = Window('attacker', 'dummy#1', 'fixed-clock-and-commands', 0, 12, 350*Q, 100*Q)


def trial(arm, *, w=W, strength=20, speed=1, amp=(5, 8), phase=0):
    # One provider increases both attack and speed. A second one doubles
    # damage during a fixed slice. No new attacks after target HP hits zero.
    hp, shield = w.hp, w.shield
    times, hits = [], []
    for tick in range(w.start, w.stop):
        phase += 2 + (speed if 'A' in arm else 0)
        if phase < 8:
            continue
        phase -= 8
        attack = (100 + (strength if 'A' in arm else 0))*Q
        base = attack - 40*Q
        amount = base * (2 if 'B' in arm and amp[0] <= tick < amp[1] else 1)
        absorb = min(shield, amount)
        paid = min(hp, amount - absorb)
        hits.append(Impact(len(times), 0, tick, w.target, attack, base, amount, paid, absorb))
        times.append(tick)
        hp -= paid
        shield -= absorb
        if not hp:
            break
    return Trace(w, tuple(times), tuple(hits), hp, shield, True)


def table(**kwargs):
    return {mask: trial(mask, **kwargs) for mask in (EMPTY, A, B, BOTH)}


def test_grouped_joint_attack_speed_and_amplification_with_overkill():
    rows = table()
    assert rows[EMPTY].releases == (3, 7, 11)
    assert rows[BOTH].releases == (2, 5, 7, 10)
    assert rows[BOTH].end_hp == 0 and rows[BOTH].impacts[-1].hp == 50*Q
    # Nominal totals are 180, 320, 240, 480. HP totals are 80, 220, 140, 350.
    result = window_shares(trial(BOTH), ['A', 'B', 'A'], rows)
    assert result == window_shares(trial(BOTH), ['B', 'A'], dict(reversed(rows.items())))
    nominal, hp, shield = result
    assert nominal == {'attacker': 180*Q, 'A': 190*Q, 'B': 110*Q}
    assert hp == {'attacker': 80*Q, 'A': 175*Q, 'B': 95*Q}
    assert shield == {'attacker': 100*Q, 'A': 0, 'B': 0}
    assert all(type(value) is Fraction for axis in result for value in axis.values())


@pytest.mark.parametrize('stop,extra', [(2, 0), (3, 1), (4, 0), (12, 1)])
def test_speed_may_move_or_add_a_whole_hit(stop, extra):
    w = replace(W, stop=stop, shield=0)
    arms = {mask: trial(mask, w=w, strength=0) for mask in (EMPTY, A)}
    nominal, hp, _ = window_shares(arms[A], ['A'], arms)
    assert nominal['A'] == hp['A'] == extra*60*Q


def test_moving_the_only_shot_out_of_amplification_is_not_positive_credit():
    rows = table(w=replace(W, stop=4), strength=0, amp=(3, 4))
    with pytest.raises(Unproved, match='negative_marginal'):
        window_shares(rows[BOTH], ['A', 'B'], rows)


def test_distinct_unobserved_schedules_cannot_be_identified_by_full_arm_alone():
    w = replace(W, stop=6, shield=0)
    observed = trial(A, w=w, strength=0)
    same = {A: observed, EMPTY: replace(observed, releases=(3, 5), impacts=(
        replace(observed.impacts[0], tick=3), observed.impacts[1]))}
    slower = {A: observed, EMPTY: trial(EMPTY, w=w)}
    assert window_shares(observed, ['A'], same)[1]['A'] == 0
    assert window_shares(observed, ['A'], slower)[1]['A'] == 60*Q


def test_unchanged_hit_schedule_agrees_with_fixed_hit_in_fractional_bits():
    w = replace(W, stop=4, hp=1000*Q, shield=0)
    def one(rate):
        x = 11*Q + 1
        y = x*rate//Q
        return Trace(w, (1,), (Impact(0, 0, 3, w.target, x, x, y, y, 0),), w.hp-y, 0, True)
    rows = {EMPTY: one(Q), A: one(2*Q), B: one(3*Q//2), BOTH: one(3*Q)}
    observed = rows[BOTH]
    nom, hp, _ = window_shares(observed, ['A', 'B'], rows)
    x, y = observed.impacts[0].base, observed.impacts[0].hp
    assert (nom, hp) == shares(x, [('A', 2*Q), ('B', 3*Q//2)], w.owner, w.hp, y, y)
    assert hp['A'].denominator == 2


def test_miss_delayed_hit_and_multihit_do_not_require_one_hit_per_release():
    w = replace(W, shield=0)
    obs = trial(EMPTY, w=w)
    a, b, c = obs.impacts
    obs = replace(obs, impacts=(replace(b, tick=8), replace(a, tick=9), replace(c, action=0, part=1)))
    assert window_shares(obs, ['A'], {EMPTY: obs, A: obs})[1]['A'] == 0


@pytest.mark.parametrize('key,change', [
    (EMPTY, dict(complete=False)), (A, dict(end_hp=10)), (B, dict(end_shield=None)),
    (B, dict(window=replace(W, controls='skill timing changed'))),
    (B, dict(window=replace(W, start=False))),
    (B, dict(window=replace(W, target='dummy#2'))),
    (A, dict(releases=(3, 2, 7, 10))), (A, dict(releases=(2, 5, 7, 12))),
    (A, dict(releases=(2, 5, 7, 9.0))),
])
def test_reject_unmatched_or_incomplete_arms(key, change):
    rows = table()
    rows[key] = replace(rows[key], **change)
    with pytest.raises(Unproved):
        window_shares(trial(BOTH), ['A', 'B'], rows)


@pytest.mark.parametrize('change', [
    dict(action=-1), dict(part=True), dict(tick=1), dict(tick=12), dict(target='dummy#2'),
    dict(attack=None), dict(base=None), dict(hp=1), dict(shield=1), dict(nominal=-1),
])
def test_refuse_repair_of_missing_impact_evidence(change):
    rows = table()
    first, *others = rows[A].impacts
    rows[A] = replace(rows[A], impacts=(replace(first, **change), *others))
    with pytest.raises(Unproved):
        window_shares(trial(BOTH), ['A', 'B'], rows)


def test_duplicate_and_changed_replay_same_total_are_rejected():
    rows = table()
    first, *others = rows[BOTH].impacts
    for change in (dict(tick=3), dict(base=first.base+1), dict(attack=first.attack+1)):
        rows[BOTH] = replace(rows[BOTH], impacts=(replace(first, **change), *others))
        with pytest.raises(Unproved, match='full_replay_mismatch'):
            window_shares(trial(BOTH), ['A', 'B'], rows)
    rows[BOTH] = replace(rows[BOTH], impacts=(first, first, *others))
    with pytest.raises(Unproved, match='unbound_impact'):
        window_shares(trial(BOTH), ['A', 'B'], rows)


def test_wrong_or_missing_coalitions_and_unresolved_actors():
    for actors in (['A', ''], ['A', W.owner], [], ['A']*2, list('ABCDEFG')):
        with pytest.raises(Unproved):
            window_shares(trial(BOTH), actors, table())
    for unexpected in ({}, {frozenset({'C'}): trial(A)}):
        rows = table()
        del rows[A]
        with pytest.raises(Unproved, match='incomplete_coalitions'):
            window_shares(trial(BOTH), ['A', 'B'], rows | unexpected)


def test_target_retirement_changes_the_number_of_releases():
    rows = table(w=replace(W, hp=140*Q, shield=0))
    assert rows[EMPTY].releases == (3, 7, 11)
    assert rows[BOTH].releases == (2, 5)
    # An earlier kill can *reduce* total nominal, even for a positive buff.
    with pytest.raises(Unproved, match='negative_marginal'):
        window_shares(rows[BOTH], ['A', 'B'], rows)
    invalid = replace(rows[BOTH], releases=(2, 5, 7))
    with pytest.raises(Unproved, match='inconsistent_end'):
        window_shares(invalid, ['A', 'B'], rows)


def test_target_already_dead_at_entry_is_not_a_miss_or_a_payable_window():
    dead = Trace(replace(W, hp=0), (), (), 0, W.shield, True)
    with pytest.raises(Unproved, match='invalid_window'):
        window_shares(dead, ['A'], {EMPTY: dead, A: dead})
    live = replace(dead, window=W, end_hp=W.hp)
    assert all(sum(axis.values()) == 0 for axis in window_shares(live, ['A'], {EMPTY: live, A: live}))
