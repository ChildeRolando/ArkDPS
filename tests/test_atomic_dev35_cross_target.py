"""TW-8 frame 7778, with the four process addresses replaced by local aliases."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from atomic_hp import atomic_settlement_resolutions


@pytest.fixture
def transaction():
    path = Path(__file__).parent / 'fixtures' / 'tw8_dev35_cross_target.json'
    return json.loads(path.read_bytes())


def resolve(events):
    return atomic_settlement_resolutions(events, 8, 5, baseline_sequence=2939)


def test_equal_amounts_do_not_share_hp_shield_or_terminal_evidence(transaction):
    before = deepcopy(transaction)
    hp, parts = resolve(transaction)
    assert transaction == before
    assert set(hp) == set(parts) == set(range(2941, 2946))
    # Two hits on the shielded target have the same nominal amounts as
    # two independently observed HP writes on another target in the same root.
    for shield, direct, amount in ((2941, 2943, 78.92569925729185),
                                   (2942, 2944, 2367.7709424404893)):
        assert parts[shield].nominal == parts[direct].nominal == amount
        assert hp[shield] is None and transaction[shield - 2940]['amount'] == 0
        assert parts[shield].shield == amount and not parts[shield].shield_total_known
        assert hp[direct] == amount and parts[direct].terminal == 'alive'
        assert parts[direct].shield == 0 and parts[direct].shield_total_known

    # The parent died with an incomplete old hit. Its independent HP and
    # formula survive, but the difference cannot be assigned to overkill.
    assert transaction[-2]['settlement_complete'] is False
    assert hp[2945] == 3.384739622240886
    assert parts[2945].nominal == 1050.0524423497263
    assert parts[2945].terminal == 'finished'
    assert parts[2945].shield is None and not parts[2945].shield_total_known


@pytest.mark.parametrize('index', [0, 1])
def test_moving_an_equal_amount_interval_to_the_shield_target_is_rejected(transaction, index):
    hit = transaction[1 + index]
    interval = transaction[-1]['proof']['atomic_hp_commit']['intervals'][index]
    assert interval['hp_debit'] == hit['shield_absorbed']
    interval.update(frame_id=hit['proof']['atomic_hp_pending']['frame_id'],
                    target_cid=hit['target'], entry_sequence=hit['sequence'] - 1,
                    exit_sequence=hit['sequence'])
    with pytest.raises(ValueError, match='interval HP does not conserve'):
        resolve(transaction)
