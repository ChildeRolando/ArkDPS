"""CI exercises the split oracle with the already-sanitized paired TW-8 fixture."""
from copy import deepcopy
from dataclasses import replace
import importlib.util
import json
from pathlib import Path

import pytest

from atomic_hp import atomic_settlement_resolutions


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('tw8_replay', HERE.parent / 'tools/replay_tw8_dev35.py')
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


@pytest.fixture
def transaction():
    raw = json.loads((HERE / 'fixtures/tw8_dev35_cross_target.json').read_bytes())
    return raw, atomic_settlement_resolutions(raw, 8, 5, baseline_sequence=2939)


def test_both_sides_of_a_split_need_independent_bounds(transaction):
    raw, decisions = transaction
    original = deepcopy(raw)
    results = list(replay.check_splits(raw, 2939, decisions))
    assert results[0] == (2940, 'rejected_right', 'atomic HP: invalid component sequence bounds')
    assert results[1:] == [(n, 'rejected_left', 'atomic HP: bounded prefix ends before root commit')
                           for n in range(2941, 2946)]
    assert raw == original


def test_joined_decisions_are_checked_even_if_both_halves_are_allowed(transaction):
    raw, decisions = transaction
    # A final record without any evidence of its own is legal after this closed root.
    batch = raw + [dict(sequence=2947, kind='skill_end')]
    assert list(replay.check_splits(batch, 2939, decisions))[-1] == (2946, 'same', None)
    altered = (decisions[0] | {2941: 0}, decisions[1])
    with pytest.raises(ValueError, match='changed decisions at cut 2946'):
        list(replay.check_splits(batch, 2939, altered))


@pytest.mark.parametrize('mutation', ['borrow_debit', 'infer_zero', 'invent_shield', 'invent_lethal_total'])
def test_different_missing_evidence_cannot_be_upgraded(transaction, mutation):
    hp, parts = transaction[1]
    replay.check_missing_evidence(hp, parts)
    if mutation == 'borrow_debit':
        hp[2941] = hp[2943]
    elif mutation == 'infer_zero':
        hp[2942] = 0
    elif mutation == 'invent_shield':
        parts[2945] = replace(parts[2945], shield=0)
    else:
        parts[2945] = replace(parts[2945], shield_total_known=True)
    with pytest.raises(ValueError, match='crossed targets|became certified'):
        replay.check_missing_evidence(hp, parts)


def test_missing_or_rewritten_freeze_does_not_accept_a_local_verdict(tmp_path):
    (tmp_path / 'history.json').write_text('{}', encoding='utf8')
    (tmp_path / 'dev35.json').write_text('{"status":"PASS_FROZEN_PRODUCT_REPLAY"}', encoding='utf8')
    with pytest.raises(ValueError, match='missing or changed'):
        replay.replay(tmp_path)
