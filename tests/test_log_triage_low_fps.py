"""Regression tests for native FPS journal triggers and their normal tailer input."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools' / 'log_triage'))
import fps
from db import TriageDB
from keeper import RuleSink
from rules import load_rules
from tailer import Tailer

BASE = datetime(2026, 12, 10, tzinfo=timezone.utc)
CAPTURE_RUN = 'wpf-20261210-000001-000001-' + 'a' * 32
FPS_RUN = 'wpf-20261210-000001-000000-' + 'b' * 32
DESKTOP_RUN = 'd' * 32


def timestamp(seconds):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def window(index, value, *, status='ok', birth=444, start=None):
    start = index if start is None else start
    return dict(sample_seq=index, status=status, source='dxgi_present', fps=value,
                frame_count=value, pid=11, process_created_filetime=birth, duration_ms=1000,
                window_start_utc=timestamp(start), window_end_utc=timestamp(start + 1),
                observed_at_utc=timestamp(start + 4))


def write(part, entries, *, append=False):
    with part.open('ab' if append else 'wb') as stream:
        for kind, data in entries:
            stream.write(json.dumps(dict(kind=kind, data=data)).encode() + b'\n')


def test_invalid_missing_and_reused_windows_cannot_complete_a_streak():
    state = {}
    assert fps.advance(state, window(1, 0, status='warming')) is None
    assert fps.advance(state, window(2, True)) is None
    assert fps.advance(state, window(3, 40)) is None
    assert fps.advance(state, window(4, 40, birth=445)) is None
    assert fps.advance(state, window(5, 40, birth=445, start=9)) is None
    assert fps.advance(state, window(6, 40, birth=445, start=10)) is None
    assert fps.advance(state, window(7, 40, birth=445, start=11)) == 'sustained'
    assert fps.advance(state, window(8, 0, birth=445, start=12)) == 'severe'
    assert fps.advance(state, window(8, 0, birth=445, start=12)) is None


def test_same_present_window_and_inconsistent_counts_do_not_trigger():
    state = {}
    assert fps.advance(state, window(1, 2)) == 'severe'
    assert fps.advance(state, window(2, 2, start=1)) is None
    assert fps.advance(state, window(3, 2, start=1)) is None
    assert fps.advance(state, window(4, 2, start=2)) is None
    forged = dict(window(5, 0, start=3), frame_count=60)
    assert fps.advance(state, forged) is None
    for invalid in (dict(duration_ms=900), dict(pid=2**32),
                    dict(clock_source='android_monotonic'), dict(sample_seq=True)):
        assert fps.advance(state, dict(window(5, 0), **invalid)) is None
    android = dict(window(6, 0), source='surfaceflinger', serial='test-emulator',
                   guest_pid=12, bucket_start_ns=9_000_000_000, bucket_end_ns=2_000_000_000)
    assert fps.advance(state, android) is None
    android.update(sample_seq=7, bucket_start_ns=1_000_000_000)
    assert fps.advance(state, dict(android, serial=' ')) is None
    assert fps.advance(state, dict(android, clock_source='windows_qpc')) is None
    assert fps.advance(state, android) == 'severe'


def test_sequence_restart_cannot_mix_streaks_or_silence_new_measurements():
    state = {}
    assert fps.advance(state, window(99, 40)) is None
    assert fps.advance(state, window(100, 40)) is None
    assert fps.advance(state, window(1, 40, start=101)) is None
    assert fps.advance(state, window(2, 40, start=102)) is None
    assert fps.advance(state, window(3, 40, start=103)) == 'sustained'
    assert fps.advance(state, window(1, 0, start=104, birth=555)) == 'severe'


def test_transition_and_sustained_capture_have_bounded_triggers():
    state = {}
    values = [60, 60, 35, 40, 44, 12, 0, 40, 60, 60, 60, 22]
    assert [(index, reason) for index, value in enumerate(values, 1)
            if (reason := fps.advance(state, window(index, value)))] == [
                (5, 'sustained'), (6, 'severe'), (12, 'severe')]
    state.clear()
    assert [i for i in range(1, 91) if fps.advance(state, window(i, 40))] == [3, 19, 35, 51, 67, 83]


def test_new_streak_after_retained_window_is_saved_even_without_three_healthy_seconds():
    state = {}
    values = [0] + [46, 40] * 9 + [40] * 3 + [60] * 4
    assert [i for i, v in enumerate(values, 1)
            if fps.advance(state, window(i, v))] == [1, 21]


def test_time_can_run_out_before_row_budget():
    state = {}
    hits = []
    for i in range(1, 17):
        # A 10 ms gap between successive one-second measurements.
        if fps.advance(state, window(i, 20, start=i * 1.01)):
            hits.append(i)
    assert hits == [1, 16]


def test_return_to_severe_outside_retained_context_is_a_new_signal():
    state = {}
    values = [20] + [46, 40] * 15 + [18]
    assert [i for i, value in enumerate(values, 1)
            if fps.advance(state, window(i, value))] == [1, 32]


def test_rotation_and_duplicate_deliveries_use_up_retained_rows_across_restart(tmp_path):
    fps_dir = tmp_path / 'performance' / 'fps'
    fps_dir.mkdir(parents=True)
    hdr = ('log_header', dict(desktop_run_id=DESKTOP_RUN, source='game_fps', utc=timestamp(0)))
    first = fps_dir / (FPS_RUN + '-part-000001.jsonl')
    second = fps_dir / (FPS_RUN + '-part-000002.jsonl')
    database = tmp_path / 'triage.db'
    # One valid severe window followed by 13 more deliveries of that exact window.
    write(first, [hdr] + [('game_fps', window(i, 20, start=1)) for i in range(1, 15)])
    with TriageDB(database) as db:
        Tailer(fps_dir, db, sink=RuleSink(db, load_rules())).read_new()
        assert len(db.seeds(rule=fps.RULE_ID)['items']) == 1
    # The new part header is the 14th retained row. The 16th falls outside.
    write(second, [hdr, ('game_fps', window(15, 20, start=2)),
                   ('game_fps', window(16, 12, start=3))])
    with TriageDB(database) as db:
        tailer = Tailer(fps_dir, db, sink=RuleSink(db, load_rules()))
        tailer.read_new(rescan=True)
        assert tailer.read_new(rescan=True)[1] == 0
        db.expire_raw(now=10**10)
        hits = sorted(db.seeds(rule=fps.RULE_ID)['items'], key=lambda item: item['utc'])
        assert [item['utc'] for item in hits] == [timestamp(2), timestamp(4)]
        assert db.kept_context(hits[1]['id'])['source'] == 'kept'


def test_tailer_reads_sibling_fps_and_keeps_actual_window_across_restart(tmp_path):
    runtime = tmp_path / 'ArkDPS-test' / 'collector' / 'runtime'
    capture = runtime / 'captures'
    fps_dir = runtime / 'performance' / 'fps'
    fps_dir.mkdir(parents=True)
    capture.mkdir()
    fps_part = fps_dir / (FPS_RUN + '-part-000001.jsonl')
    capture_part = capture / fps_part.name
    hdr = ('log_header', dict(desktop_run_id=DESKTOP_RUN, source='game_fps', utc=timestamp(0)))
    write(fps_part, [hdr, ('game_fps', window(1, 40)), ('game_fps', window(2, 43))])
    write(capture_part, [('log_header', dict(desktop_run_id=DESKTOP_RUN, source='desktop_capture',
                                             utc=timestamp(0)))])
    database = tmp_path / 'triage.db'
    with TriageDB(database) as db:
        assert Tailer(capture, db, sink=RuleSink(db, load_rules())).read_new()[0] == 4
        assert not db.seeds(rule=fps.RULE_ID)['items']
    write(fps_part, [('game_fps', window(3, 44)), ('game_fps', window(4, 25)),
                     ('game_fps', window(5, 18)), ('game_fps', window(6, 60))], append=True)
    with TriageDB(database) as db:
        tailer = Tailer([capture, fps_dir], db, sink=RuleSink(db, load_rules()))
        assert tailer.read_new()[0] == 4
        hits = sorted(db.seeds(rule=fps.RULE_ID)['items'], key=lambda row: row['utc'])
        assert [row['utc'] for row in hits] == [timestamp(4), timestamp(5)]
        assert len(db.seeds(query='卡顿')['items']) == 2
        for query in ('low fps', 'low-fps', '卡顿', '低帧率', '掉帧'):
            assert [r['id'] for r in db.search(query)] == [r['id'] for r in reversed(hits)]
        assert len(db.search('low-fps', table='raw')) == 5
        for item in hits:
            episode = db.kept_context(item['id'])
            raw = next(row for row in episode['records'] if row['is_seed'])
            assert raw['verified'] and json.loads(raw['text'])['data']['window_end_utc'] == item['utc']
        assert tailer.read_new() == (0, 0)
        assert tailer.read_new(rescan=True)[1] == 0
        db.expire_raw(now=10**10)
        assert db.kept_context(hits[0]['id'])['source'] == 'kept'


def test_fps_only_input_tails_later_capture_directory(tmp_path):
    runtime = tmp_path / 'ArkDPS-test' / 'collector' / 'runtime'
    capture = runtime / 'captures'
    fps_dir = runtime / 'performance' / 'fps'
    fps_dir.mkdir(parents=True)
    write(fps_dir / (FPS_RUN + '-part-000001.jsonl'),
          [('log_header', dict(desktop_run_id=DESKTOP_RUN, source='game_fps', utc=timestamp(0))),
           ('game_fps', window(1, 0))])
    with TriageDB(tmp_path / 'triage.db') as db:
        tailer = Tailer(fps_dir, db, sink=RuleSink(db, load_rules()))
        assert tailer.read_new()[0] == 2
        capture.mkdir()
        write(capture / (CAPTURE_RUN + '-part-000001.jsonl'),
              [('log_header', dict(desktop_run_id=DESKTOP_RUN, source='desktop_capture', utc=timestamp(0))),
               ('native_capture_pressure', dict(utc=timestamp(2), phase='steady'))])
        assert tailer.read_new()[0] == 2
        seed = db.seeds(rule=fps.RULE_ID)['items'][0]
        related = db.kept_context(seed['id'])['related_capture']['records']
        assert [row['kind'] for row in related] == ['native_capture_pressure']
        assert related[0]['verified']
