"""A round-transition frame must not destroy the capture it is proving.

The battle state machine treats phase 7 (settlement) and phase 3 (preparation)
as legitimate round endings (``_autochess_successor_ends_round``). The partial
prefix proof used to demand phase 4/5/6 for every context it read, including
the owner of a retained delayed tail. When a sample landed in the one-frame
window between the last combat record and the next round, the proof raised a
StreamGap, the capture closed, and with it went the owner reference the next
attempt needed - a multi-minute outage from a single transition frame.
"""
import pytest

import event_probe as probe
from test_native_pc_generation_binding import mark, sample, world

COMBAT = (4, 5, 6)
SCOPE_KEY = '0x10000:0x20000:0x30000:0x40000:0x50000:autochess:1'


def _bound(phase, round_=8):
    """A real native mark whose normalised context is a valid AutoChess scope."""
    collector, binding = world()
    bound = binding.bind('mark', mark())
    smp = sample(collector, bound)
    bound = dict(bound, native_autochess_context=dict(
        protocol_version=1, status='available', verified_same_frame=True,
        frame=bound['frame'], game_time=bound['game_time'], scope_key=SCOPE_KEY,
        phase=phase, round=round_, self_player_index=1, collection_mode='local',
        memberships=[], players=[dict(index=1, uid='1', nick_name='a', nick_number='1')]))
    return bound, smp


@pytest.mark.parametrize('phase', COMBAT)
def test_combat_phases_prove_a_current_window(phase):
    bound, smp = _bound(phase)
    context = probe.autochess_event_mark_context(smp, bound)
    accounts = probe._autochess_scope_accounts(context, require_match=False)
    assert accounts[0]['phase'] == phase


@pytest.mark.parametrize('phase', (3, 7))
def test_transition_phases_never_prove_a_current_window(phase):
    bound, smp = _bound(phase)
    context = probe.autochess_event_mark_context(smp, bound)
    with pytest.raises(probe.StreamGap):
        probe._autochess_scope_accounts(context, require_match=False)


@pytest.mark.parametrize('phase', (3, 7))
def test_transition_phases_still_prove_an_owner(phase):
    # The owner answers a different question and must accept the same frame the
    # state machine already accepted as a round ending.
    bound, smp = _bound(phase, round_=7)
    context = probe.autochess_event_mark_context(smp, bound)
    accounts = probe._autochess_scope_accounts(context, require_match=False, phases=None)
    assert accounts[0]['phase'] == phase


def test_retained_owner_accepts_a_transition_frame():
    bound, smp = _bound(7, round_=7)
    owner_sample = dict(smp, state=2, native_counter_scope='events_only',
                        autochess_context=probe.autochess_event_mark_context(smp, bound))
    owner = probe._retained_partial_scope_owner(
        dict(sample=owner_sample, mark=bound), smp)
    assert owner is not None and owner[0]['phase'] == 7


@pytest.mark.parametrize('phase', ['acquisition', 'pending_prefix', 'accepted_before_acquisition'])
def test_cursor_lifetime_gap_keeps_its_reason_across_phases(phase):
    with pytest.raises(probe.StreamGap) as caught:
        probe.check_cursor_lifetime(object(), object(), phase=phase)
    assert probe.stream_gap_failure_context(caught.value, 'acquire')['reason'] == 'cursor_lifetime'


def test_reason_map_classifies_every_raise_site():
    import re
    from pathlib import Path

    source = Path(probe.__file__).read_text(encoding='utf-8')
    mapped = set(probe._STREAM_GAP_REASONS)
    raised = set(re.findall(r"StreamGap\(\s*'([^']+)'", source))
    missing = sorted(raised - mapped)
    assert not missing, missing
