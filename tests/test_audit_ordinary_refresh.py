"""Only synthetic journal fragments, no game or external process."""
import json

from pathlib import Path
from runpy import run_path

import pytest


_module = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ordinary_refresh.py'))
analyze = _module['analyze']
audit = _module['audit']


def sample(seq, at, speed=2):
    return 'lifecycle_observation', dict(kind='sample', sequence=seq, feed='f', generation=1,
        events={'drain': {'events': [{}]}}, sample=dict(session='s', state=2, speed=speed,
        observed_at=100 + at, captured_monotonic=at, paused=False,
        battle_metadata=dict(platform='native_pc', stage_id='TW-8')))


def mark(t, phase, **extras):
    return 'native_hook_request_timing', dict(op='mark', sampling=phase, started_perf_counter=t,
        transport_ms=1, outcome='success', **extras)


def fixture():
    attempts = [
        dict(burst=1.2, start=1.2, finish=1.21, attempt=1, previous=1,
             outcome='native_clock_busy', native_window=dict(clock=1, window_us=7000)),
        dict(burst=1.2, start=1.226, finish=1.236, attempt=2, previous=1,
             outcome='event_barrier_busy', stage='guarded_events'),
        dict(burst=1.45, start=1.45, finish=1.47, attempt=1, previous=1, outcome='sample'),
    ]
    return [sample(1, 1), mark(1.2, 'fresh'),
            mark(1.226, 'fresh', retry_elapsed_ms=26, retry_due_ms=25), mark(1.234, 'confirm'),
            mark(1.45, 'fresh'), mark(1.46, 'confirm'), sample(2, 1.451),
            ('native_sample_attempts', dict(version=1, dropped=0, attempts=attempts)),
            ('lifecycle_observation', dict(kind='end', feed='f', generation=1)),
            ('archive_ready', dict(generation=1, event_status='finished')),
            ('worker_stopped', dict(pending_history_count=0, cleanup_ok=True))]


def with_wakes():
    rows = fixture()
    batch = rows[7][1]
    batch['version'] = 2
    for row in batch['attempts']:
        row.update(offered_opening=False, retry_wait=None)
    batch['attempts'][0]['retry_wait'] = dict(start=1.211, target=1.225, due=1.225,
                                               woke=1.2254, checked=1.226)
    rows[2][1]['retry_target_ms'] = 25
    return rows


def test_wake_and_next_attempt_are_different_clocks():
    result = analyze(with_wakes())
    assert result['complete']
    detail = result['double_speed']
    assert detail['wait_trace_pairs'] == 1 and detail['offered_openings'] == 0
    paced = detail['waits']['paced']
    assert paced['outcomes'] == {'admitted': 1}
    assert paced['wake_minus_due_ms']['p95'] == pytest.approx(.4)
    assert paced['check_after_wake_ms']['p95'] == pytest.approx(.6)
    assert detail['wake_minus_due_ms']['p95'] == 1  # Existing per-mark measure.


def transition():
    rows = with_wakes()
    rows[0] = sample(1, 1, 0)
    rows[0][1]['sample']['frame'] = 40
    rows[6][1]['sample']['frame'] = 67
    rows[7][1]['scope'] = 'ordinary_active'
    rows[7][1]['attempts'][0]['retry_wait'].update(opening_frames=12, opening_seconds=.2)
    rows[8:8] = [mark(1.65, 'fresh'), mark(1.66, 'confirm'), sample(3, 1.67),
                 ('native_sample_attempts', dict(version=2, dropped=0, scope='ordinary_active', attempts=[
                     dict(burst=1.65, start=1.65, finish=1.68, attempt=1, previous=2, outcome='sample',
                          offered_opening=False, retry_wait=None)]))]
    return rows


def test_mark_transport_uses_elapsed_pairs_and_all_rejected_attempts():
    rows = transition()
    rows[1][1]['transport_ms'] = 4.5
    report = analyze(rows)
    change = report['speed_changes']
    starting = change['into_double']
    assert starting['observed_pair_seconds'] == pytest.approx(.451)
    assert starting['mark_transport_total_ms'] == 8.5
    assert starting['mark_transport_ms_per_second'] == pytest.approx(8.5 / .451)
    for group in (report['double_speed'], change['first_double_pair']):
        assert group['observed_pair_seconds'] == pytest.approx(.219)
        assert group['mark_transport_total_ms'] == 2
        assert group['mark_transport_ms_per_second'] == pytest.approx(2 / .219)
    assert change['following_double']['observed_pair_seconds'] is None
    assert change['following_double']['mark_transport_total_ms'] is None
    assert change['following_double']['mark_transport_ms_per_second'] is None


def test_both_sides_of_a_speed_change_have_their_own_attempts():
    data = analyze(transition())
    changes = data['speed_changes']
    assert data['complete'] and data['fresh_within_2s'] and changes['active_trace']
    assert changes['into_double']['waits']['paced']['opening_hints'] == 1
    assert changes['into_double']['marks'] == 5 and changes['into_double']['failed_bursts'] == 1
    assert changes['first_double_pair']['marks'] == data['double_speed']['marks'] == 2
    assert changes['following_double']['pairs'] == 0
    assert changes['into_double']['observed_ms']['maximum'] == pytest.approx(451)


def test_missing_switch_trace_is_not_ignored_when_fast_pairs_are_complete():
    rows = transition()
    rows.pop(7)
    report = analyze(rows)
    assert not report['complete'] and report['issues'] == {'incomplete_transition_evidence': 1}
    assert report['double_speed']['trace_pairs'] == 1 and report['fresh_within_2s'] is None


@pytest.mark.parametrize('change', [dict(opening_frames=True), dict(opening_seconds=0),
                                    dict(opening_frames=14), dict(opening_seconds=.25),
                                    dict(opening_seconds=.19, opening_frames=11),
                                    dict(opening_seconds=.05, opening_frames=3),
                                    dict(opening_seconds=3., opening_frames=180), dict(opening_seconds=None)])
def test_invalid_speed_change_evidence(change):
    rows = transition()
    rows[7][1]['attempts'][0]['retry_wait'].update(change)
    with pytest.raises(ValueError):
        analyze(rows)


@pytest.mark.parametrize('fault', ['frame', 'time', 'outcome', 'target'])
def test_plausible_opening_must_fit_in_the_actual_interval(fault):
    rows = transition()
    first = rows[7][1]['attempts'][0]
    if fault == 'frame':
        rows[6][1]['sample']['frame'] = 51
    elif fault == 'time':
        rows[6][1]['sample']['captured_monotonic'] = 1.19
    elif fault == 'outcome':
        first['native_window']['clock'] = 0
    else:
        first.update(outcome='event_barrier_busy', stage='ordinary_opening')
    with pytest.raises(ValueError, match='opening'):
        analyze(rows)


def test_cannot_combine_legacy_trace_with_expanded_coverage():
    rows = transition()
    del rows[7][1]['scope']
    with pytest.raises(ValueError):
        analyze(rows)


@pytest.mark.parametrize('start,woke,checked,outcome', [
    (1.237, 1.245, 1.246, 'due_after_budget'),
    (1.211, 1.243, 1.244, 'expired_at_wake'),
    (1.211, 1.237, 1.241, 'expired_at_check'),
    (1.211, 1.221, None, 'interrupted'),
])
def test_wait_without_a_new_mark_is_retained(start, woke, checked, outcome):
    rows = with_wakes()
    attempts = rows[7][1]['attempts']
    attempts.pop(1)
    attempts[0]['retry_wait'] = dict(start=start, target=None, due=start+.005, woke=woke, checked=checked)
    del rows[2:4]
    result = analyze(rows)
    assert result['complete'] == (outcome != 'interrupted')
    detail = result['double_speed']
    assert detail['waits']['rest']['outcomes'] == {outcome: 1}
    assert detail['paced_ms']['count'] == 0 and detail['marks'] == 3


def test_reused_opening_can_admit_a_retry_without_fresh_rpc():
    rows = with_wakes()
    rows[7][1]['attempts'][1]['offered_opening'] = True
    rows.pop(2)
    result = analyze(rows)
    detail = result['double_speed']
    assert result['complete'] and detail['offered_openings'] == 1
    assert detail['waits']['paced']['outcomes'] == {'admitted': 1}
    assert detail['paced_ms']['count'] == 0


@pytest.mark.parametrize('fault', ['missing', 'due', 'admission', 'target', 'mark', 'backwards'])
def test_uncertain_or_changed_wait_is_rejected(fault):
    rows = with_wakes()
    attempt = rows[7][1]['attempts'][0]
    if fault == 'missing':
        del attempt['retry_wait']
    elif fault == 'due':
        attempt['retry_wait']['due'] = 1.211
    elif fault == 'admission':
        attempt['retry_wait']['checked'] = 1.2259
    elif fault == 'target':
        attempt['retry_wait']['target'] = 1.25
    elif fault == 'mark':
        rows[2][1]['retry_target_ms'] = 25.01
    elif fault == 'backwards':
        attempt['retry_wait']['woke'] = 1.2
    with pytest.raises(ValueError):
        analyze(rows)


def test_attempts_and_accepted_intervals_have_independent_denominators():
    data = analyze(fixture())
    assert data['complete'] and data['fresh_within_2s']
    detail = data['double_speed']
    assert (detail['pairs'], detail['bursts'], detail['failed_bursts']) == (1, 2, 1)
    assert detail['marks_per_sample'] == 5
    assert detail['events_per_second'] == pytest.approx(1 / .451)
    assert detail['wake_minus_due_ms']['median'] == 1
    assert detail['fresh_to_confirm_ms']['median'] == pytest.approx(9)
    assert detail['stages'] == {'guarded_events': 1}
    assert detail['rejected_clock_window_ms']['maximum'] == 7
    assert data['observed_interval_ms']['tail']['p95'] == pytest.approx(451)


def test_stale_during_delivery_counts_even_with_short_sample_interval():
    rows = fixture()
    rows.insert(-2, ('capture_health', dict(generation=1, phase='stale')))
    result = analyze(rows)
    assert result['complete'] and result['captured_over_2s'] == []
    assert not result['fresh_within_2s']


@pytest.mark.parametrize('change', ['legacy', 'lost', 'rejected', 'exit', 'archive', 'missing_phase', 'no_close'])
def test_incomplete_runs_cannot_pass(change):
    rows = fixture()
    if change == 'legacy':
        rows.pop(7)
    elif change == 'lost':
        rows[7][1]['dropped'] = 1
    elif change == 'rejected':
        rows[7][1]['attempts'][-1]['outcome'] = 'event_barrier_busy'
    elif change == 'exit':
        rows.pop()
    elif change == 'archive':
        rows[-2][1]['event_status'] = 'gap'
    elif change == 'missing_phase':
        del rows[1][1]['sampling']
    elif change == 'no_close':
        rows.pop(5)
    data = analyze(rows)
    assert not data['complete'] and data['fresh_within_2s'] is None
    if change in ('rejected', 'legacy'):
        assert data['double_speed']['bursts'] is None


@pytest.mark.parametrize('bad', ['time', 'outside', 'retry', 'overlap', 'owner', 'scope'])
def test_untrusted_clocks_or_mixed_owners_are_not_joined(bad):
    rows = fixture()
    if bad == 'time':
        rows[6][1]['sample']['captured_monotonic'] = float('nan')
    elif bad == 'outside':
        rows[1][1]['started_perf_counter'] = 1.17
    elif bad == 'retry':
        rows[2][1]['retry_elapsed_ms'] = 19.
    elif bad == 'overlap':
        rows[7][1]['attempts'][0]['finish'] = 1.3
    elif bad == 'owner':
        rows[6][1]['feed'] = 'another'
    elif bad == 'scope':
        rows[0][1]['sample']['battle_metadata']['stage_id'] = 'AUTOCHESS'
    with pytest.raises(ValueError):
        analyze(rows)


@pytest.mark.parametrize('part,run', [(2, 'A'), (3, 'A'), (2, 'B')])
def test_one_contiguous_complete_run(tmp_path, part, run):
    def write(n, owner, rows):
        header = ('log_header', dict(build=dict(head='fixture'), source='desktop_capture',
                                     desktop_run_id=owner, debug_mode=True))
        body = ''.join(json.dumps(dict(kind=k, data=v)) + '\n' for k, v in [header, *rows])
        (tmp_path / f'wpf-full-part-{n:06d}.jsonl').write_text(body, encoding='utf-8')
    records = fixture()
    write(1, 'A', records[:4])
    write(part, run, records[4:])
    if part == 2 and run == 'A':
        result = audit(tmp_path)
        assert result['complete'] and len(result['source']['parts']) == 2
    else:
        with pytest.raises(ValueError):
            audit(tmp_path)
