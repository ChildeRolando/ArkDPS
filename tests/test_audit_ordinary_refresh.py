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
