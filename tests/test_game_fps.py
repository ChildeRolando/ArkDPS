"""DXGI frame evidence, clock windows and monitor ownership regressions."""

import ctypes as C
import queue
import threading
from types import SimpleNamespace
from pathlib import Path
from runpy import run_path

import pytest

import game_fps as fps


def _frame(windows, ticks, chain=5, *, tid=1, flags=0, result=0):
    windows.start(tid, ticks - 1, chain, flags)
    windows.stop(tid, ticks, result)


def _native(pid=42, birth=111, root='C:/Games/Arknights'):
    return (dict(platform='native_pc', native_game_root=root),
            dict(platform='native_pc', status='ready_unique', connection_ok=True, process_pid=pid,
                 process_created_filetime=birth, native_game_root=root))


def test_exact_windows_count_only_successful_present_and_zero_when_stalled():
    windows = fps._PresentWindows(0, 100)
    _frame(windows, 10)
    windows.stop(99, 23, 0)
    _frame(windows, 101)
    _frame(windows, 110)
    _frame(windows, 120, flags=1)
    _frame(windows, 121, result=0x887A000A)
    _frame(windows, 122, chain=0)
    assert windows.collect(224) == ('warming', None, None, None, None)
    assert windows.collect(225) == ('warming', None, 0, None, None)
    assert windows.collect(325) == ('ok', 2, 1, None, 10_000)
    assert windows.collect(425) == ('ok', 0, 2, None, None)


def test_frame_timing_is_opt_in_and_pairs_by_primary_completion_across_boundaries():
    w = fps._PresentWindows(5000, 1000)
    _frame(w, 5050)
    _frame(w, 6050)
    w.set_frame_timing(True, 6051)
    assert w.collect(7250)[0] == 'warming'
    assert w.collect(8250)[0:2] == ('ok', 1)
    assert w.last_timeline is None
    _frame(w, 7900)
    _frame(w, 7050, tid=2)  # Delivered out of order.
    _frame(w, 7060, chain=22)
    _frame(w, 7100, flags=1)
    _frame(w, 7150, result=-1)
    w.start(1, 7980, 5, 0)
    w.stop(1, 8050, 0)
    assert w.collect(9250)[0:2] == ('ok', 2)
    assert w.last_timeline == dict(version=1, frequency=1000, chain_epoch=1,
                                   start_qpc=7000, stop_offsets=[50, 900], overflow=False)
    assert w.collect(10250) == ('ok', 1, 3, None, 70000)
    assert w.last_timeline['stop_offsets'] == [50]
    assert w.collect(11250)[0:2] == ('ok', 0)
    assert w.last_timeline['stop_offsets'] == []
    w.set_frame_timing(False, 11251)
    _frame(w, 10100)
    assert w.collect(12250)[0] == 'ok'
    assert w.last_timeline is None and w.frame_stamps is None


def test_frame_timing_never_truncates_or_reuses_an_invalid_window():
    w = fps._PresentWindows(0, 1000)
    w.set_frame_timing(True, 0)
    _frame(w, 100)
    for i in range(w.MAX_FRAME_STAMPS + 1):
        _frame(w, 1001 + i)
    assert w.collect(2250)[0] == 'warming' and w.last_timeline is None
    assert w.collect(3250)[:2] == ('ok', w.MAX_FRAME_STAMPS + 1)
    assert w.last_timeline['overflow'] and w.last_timeline['stop_offsets'] is None
    _frame(w, 2100)
    assert w.collect(4250)[0] == 'ok'
    assert w.last_timeline['stop_offsets'] == [100]
    _frame(w, 2150)
    assert w.collect(5250)[0] == 'lost' and w.last_timeline is None
    for i in range(6, 23):
        _frame(w, i * 1000 + 10)
    assert len(w.frame_stamps) <= 8
    assert w.collect(24250)[0] == 'ok'
    assert not w.frame_stamps and w.last_timeline['start_qpc'] == 22000
    for i in (23, 24):
        for j in range(6):
            _frame(w, i * 1000 + j, chain=2)
    assert w.collect(25250)[0] == 'warming' and w.last_timeline is None
    assert w.collect(26250)[0] == 'ok' and w.last_timeline['chain_epoch'] == 2
    assert w.collect(27250, loss=True)[0] == 'lost' and w.last_timeline is None


def test_frame_timing_only_reaches_the_independent_journal():
    samples = queue.Queue()

    class Trace:
        last_timeline = {'stop_offsets': [10]}

        def __init__(self, target):
            self.target = target

        def poll(self):
            return 'ok', 1, 100, 101, None, 500

        def close(self):
            pass

    enabled = threading.Event()
    enabled.set()
    monitor = fps.GameFpsMonitor(emit=samples.put, frame_timing=enabled.is_set, _trace_factory=Trace)
    try:
        monitor.configure(*_native())
        assert samples.get(timeout=3)['present_timeline'] == Trace.last_timeline
        assert 'present_timeline' not in monitor.snapshot()
        enabled.clear()
        assert 'present_timeline' not in samples.get(timeout=3)
    finally:
        monitor.close()


def test_duration_of_a_call_spanning_zero_fps_is_reported_only_after_completion():
    windows = fps._PresentWindows(0, 100)
    _frame(windows, 10)
    _frame(windows, 110)
    windows.start(1, 195, 5, 0)
    windows.start(2, 180, 6, 0)  # A slower call on an overlay chain.
    assert windows.collect(225)[0] == 'warming'
    assert windows.collect(325) == ('ok', 1, 1, None, 10_000)
    for ticks in (425, 525, 625):
        assert windows.collect(ticks) == ('ok', 0, ticks // 100 - 2, None, None)
    windows.stop(1, 506, 0)
    windows.stop(2, 530, 0)
    _frame(windows, 540)
    assert windows.collect(725) == ('ok', 2, 5, None, 3_110_000)
    assert windows.collect(825) == ('ok', 0, 6, None, None)


def test_zero_windows_keep_dominant_chain_but_sustained_replacement_recovers():
    windows = fps._PresentWindows(0, 100)
    _frame(windows, 10)
    _frame(windows, 110)
    assert windows.collect(225)[0] == 'warming'
    assert windows.collect(325)[:2] == ('ok', 1)
    for second in (2, 3):
        _frame(windows, second * 100 + 20, chain=6)
        assert windows.collect(second * 100 + 225)[:2] == ('ok', 0)
    for second in (4, 5):
        for ticks in range(second * 100 + 10, second * 100 + 20):
            _frame(windows, ticks, chain=7)
        expected = ('warming', None) if second == 4 else ('ok', 10)
        assert windows.collect(second * 100 + 225)[:2] == expected
    assert windows.collect(825)[:2] == ('ok', 0)


def test_loss_and_late_events_produce_unavailable_and_reject_contaminated_windows():
    windows = fps._PresentWindows(0, 100)
    _frame(windows, 10)
    _frame(windows, 110)
    assert windows.collect(225)[0] == 'warming'
    assert windows.collect(325)[:2] == ('ok', 1)
    _frame(windows, 122)
    assert windows.collect(425) == ('lost', None, 1, 'dxgi_etw_late_delivery', None)
    _frame(windows, 450)
    assert windows.collect(525) == ('warming', None, None, None, None)
    _frame(windows, 510)
    assert windows.collect(725) == ('ok', 1, 5, None, 10_000)
    assert windows.collect(825, loss=True) == ('lost', None, None, 'dxgi_etw_lost', None)
    assert windows.collect(925) == ('warming', None, None, None, None)


def test_successful_orphan_stop_after_first_window_invalidates_its_bucket():
    windows = fps._PresentWindows(0, 100)
    _frame(windows, 10)
    _frame(windows, 110)
    assert windows.collect(225)[0] == 'warming'
    assert windows.collect(325)[:2] == ('ok', 1)
    windows.stop(1, 220, 0)
    assert windows.collect(425) == ('lost', None, 2, 'dxgi_etw_present_pair', None)


def _event(windows, event_id, data, *, pid=42, ticks=0, flags=0, cpu=(0, 0)):
    record = fps._EventRecord()
    record.header.provider = fps._GUID.from_buffer_copy(fps._DXGI)
    record.header.pid, record.header.tid = pid, 55
    record.header.descriptor.id = event_id
    record.header.timestamp, record.header.flags = ticks, flags
    record.header.processor_time = cpu[0] | cpu[1] << 32
    buffer = C.create_string_buffer(data)
    record.data_size = len(data)
    record.data = C.addressof(buffer)
    fps._consume_present(record, 42, windows)


def test_timer_resolution_is_the_sdk_field_not_the_qpc_frequency():
    # x64 TRACE_LOGFILE_HEADER follows two pointers, a clock, two DWORDs
    # and an 88-byte EVENT_TRACE in EVENT_TRACE_LOGFILEW.
    log = fps._TraceLogfile()
    assert C.sizeof(log) == 448 and log.__class__.logfile_header.offset == 120
    C.c_uint32.from_buffer(log, 120 + 24).value = 156250
    assert log.logfile_header.timer_resolution == 156250


@pytest.mark.parametrize('width,flag', [(4, 0x20), (8, 0x40)])
def test_present_pairs_use_completion_bucket_primary_chain_and_event_header(width, flag):
    w = fps._PresentWindows(0, 1000)
    w.set_frame_timing(True, 0)
    def submit(start, stop, *, chain=99, options=flag, payload=bytes(4), result=0):
        # SyncInterval comes after Flags. Do not log the swap chain address.
        buf = chain.to_bytes(width, 'little') + (2).to_bytes(4, 'little') + payload
        _event(w, 42, buf, ticks=start, flags=options, cpu=(10, 17))
        _event(w, 43, result.to_bytes(4, 'little'), ticks=stop, flags=options, cpu=(11, 17))
    submit(60, 70)
    submit(991, 1102, payload=(1).to_bytes(4, 'little'))
    submit(1140, 1150, chain=200)
    submit(1240, 1247, options=flag | 0x10)
    submit(1248, 1250, options=flag | 0x02, payload=b'')
    submit(1300, 1350, result=1)
    assert w.collect(2250)[0] == 'warming'
    assert w.collect(3250)[:2] == ('ok', 3)
    assert w.last_timeline['stop_offsets'] == [102, 247, 250]
    assert w.last_timeline['present_calls'] == [
        [111, 55, 2, 1, 10, 17, 11, 17],
        [7, 55, 2, 0, None, None, None, None],
        [2, 55, 2, None, None, None, None, None]]
    w.set_frame_timing(False, 3251)
    submit(4000, 4010)
    assert w.frame_stamps is None and w.last_timeline is None


@pytest.mark.parametrize('pointer_size,flags', [(4, 0x20), (8, 0)])
def test_etw_payload_filter_decodes_target_pid_and_rejects_truncated_records(pointer_size, flags):
    windows = fps._PresentWindows(0, 100)
    start = (0x3490).to_bytes(pointer_size, 'little') + bytes(4)
    for ticks in (10, 110):
        _event(windows, 42, start, ticks=ticks, flags=flags)
        _event(windows, 43, bytes(4), ticks=ticks + 1)
        _event(windows, 42, start, pid=41, ticks=ticks + 2, flags=flags)
        _event(windows, 43, bytes(4), pid=41, ticks=ticks + 3)
    assert windows.collect(225)[0] == 'warming'
    assert windows.collect(325) == ('ok', 1, 1, None, 10_000)
    _event(windows, 42, b'bad', ticks=215, flags=flags)
    assert windows.collect(425) == ('lost', None, 2, 'dxgi_etw_present_format', None)


def test_resolution_needs_explicit_current_process_instance_or_android_endpoint():
    connection, diagnostic = _native()
    assert fps._resolve_target(connection, diagnostic).birth == 111
    assert fps._resolve_target(connection, None).reason == 'awaiting_game_process'
    assert fps._resolve_target(connection, diagnostic | {'process_created_filetime': None}).pid is None
    assert fps._resolve_target(connection, diagnostic | {'status': 'error'}).pid is None
    assert fps._resolve_target(connection, diagnostic | {'native_game_root': 'C:/Other'}).pid is None
    assert fps._resolve_target(connection, diagnostic | {'native_game_root': r'c:\games\arknights'}).pid == 42
    assert fps._resolve_target(None, None).reason == 'awaiting_android_device'
    android = dict(connection_ok=True, adb_path='adb.exe', selected_serial='127.0.0.1:16384')
    assert fps._resolve_target({'platform': 'mumu'}, android).serial == android['selected_serial']
    assert fps._resolve_target({'platform': 'mumu', 'serial': 'other'}, android).serial is None


@pytest.mark.parametrize('hz,ticks,walls,expected', [
    (10_000_000, [200, 10_200], [1.0], (200, 1.0, 10_200)),
    (10_000_000, [0, 100_446, 100_447, 100_453], [2.0, 2.01], (100_447, 2.01, 100_453)),
    (1_000, [20, 30, 33, 40], [4.0, 4.02], (33, 4.02, 40)),
    (1_000, [0, 8, 9, 20], [6.0, 6.01], (0, 6.0, 8)),
])
def test_utc_sample_retries_only_a_wide_bracket_once(monkeypatch, hz, ticks, walls, expected):
    clock, wall = iter(ticks), iter(walls)
    monkeypatch.setattr(fps.time, 'time', wall.__next__)
    assert fps._utc_sample(SimpleNamespace(qpc=clock.__next__), hz) == expected
    assert not list(clock) and not list(wall)


@pytest.mark.parametrize('ticks', [[2, 1], [1, 12, 11, 13], [1, 12, 13, 12]])
def test_utc_sample_never_masks_qpc_regression(ticks):
    with pytest.raises(fps._FpsError, match='dxgi_etw_clock'):
        fps._utc_sample(SimpleNamespace(qpc=iter(ticks).__next__), 1000)


def test_slow_utc_retry_keeps_wall_jump_and_original_frame_stamps(monkeypatch):
    # The collector vendor also owns a top-level tools package.
    timeline_error = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_frame_times.py'))['_timeline']
    trace = object.__new__(fps._DxgiTrace)
    trace.session = fps._U64(1)
    trace.name, trace.process, trace.target = 'trace-one', 1, SimpleNamespace(birth=1)
    trace.process_result, trace.callback_failed, trace.loss = None, False, (0, 0)
    trace.frame_timing, trace.origin_utc, trace.origin_span = True, 100, 1
    bucket = dict(version=1, frequency=10_000, start_qpc=0, chain_epoch=1,
                  stop_offsets=[200, 610], overflow=False)
    trace.windows = SimpleNamespace(frequency=10_000, origin=0, last_timeline=bucket,
                                    set_frame_timing=lambda *_: None,
                                    collect=lambda *_: ('ok', 2, 0, None, 41_000))
    # The more precise bracket spans a different wall-clock value. The real
    # jump must remain visible even though the first sample looked in sync.
    trace.api = SimpleNamespace(qpc=iter([20_000, 20_001, 20_101, 20_102, 20_104]).__next__,
                                verify_instance=lambda *_: None, check=lambda *_: None,
                                ControlTraceW=lambda *_: 0)
    monkeypatch.setattr(fps.time, 'time', iter([102.0051, 103.0103]).__next__)
    assert trace.poll() == ('ok', 2, 100, 101, None, 41_000)
    assert trace.last_timeline == dict(bucket, trace_id='one', clock_span_qpc=3, utc_skew_us=1_000_000)
    assert timeline_error(dict(present_timeline=trace.last_timeline, frame_count=2)) == 'clock_uncertain'


def test_failed_stop_keeps_owned_session_for_retry():
    trace = object.__new__(fps._DxgiTrace)
    trace.session = fps._U64(123)
    trace.consumer, trace.thread, trace.process = None, None, 99
    trace.name = 'owned_test'
    outcomes = iter((5, 0))
    closed = []
    trace.api = SimpleNamespace(ControlTraceW=lambda *_: next(outcomes), CloseHandle=closed.append)
    with pytest.raises(fps._FpsError, match='dxgi_etw_stop'):
        trace.close()
    assert trace.session.value == 123 and trace.process == 99
    trace.close()
    assert trace.session.value == 0 and trace.process is None and closed == [99]


def test_startup_cleanup_failure_carries_owner_until_stop(monkeypatch):
    outcomes = iter((5, 0))
    closed = []
    api = SimpleNamespace(open_instance=lambda *_: 99, ControlTraceW=lambda *_: next(outcomes),
                          CloseHandle=closed.append)
    monkeypatch.setattr(fps, '_WindowsEtw', lambda: api)

    def fail_start(trace):
        trace.session.value = 123
        raise fps._FpsError('dxgi_etw_open', 6)

    monkeypatch.setattr(fps._DxgiTrace, '_start', fail_start)
    with pytest.raises(fps._FpsError, match='dxgi_etw_stop') as failure:
        fps._DxgiTrace(fps._Target(source='dxgi_present', pid=42, birth=111))
    retained = failure.value.cleanup_trace
    assert retained.session.value == 123 and closed == []
    retained.close()
    assert retained.session.value == 0 and closed == [99]


def test_monitor_owns_close_retry_when_connection_instance_changes():
    samples = queue.Queue()
    instances = []

    class Trace:
        def __init__(self, target):
            self.target, self.close_attempts = target, 0
            instances.append(self)

        def poll(self):
            return 'ok', self.target.pid, 100, 101, None, 1234

        def close(self):
            self.close_attempts += 1
            if self.target.pid == 42 and self.close_attempts == 1:
                raise fps._FpsError('dxgi_etw_stop', 5)

    monitor = fps.GameFpsMonitor(emit=samples.put, _trace_factory=Trace)
    try:
        monitor.configure(*_native())
        first = samples.get(timeout=3)
        assert first['longest_completed_present_us'] == 1234
        assert (first['pid'], first['fps'], first['duration_ms']) == (42, 42, 1000)
        first['fps'] = -1
        assert monitor.snapshot()['fps'] == 42
        monitor.configure(*_native(77, 222))
        assert monitor.snapshot()['fps'] is None
        error = samples.get(timeout=3)
        assert (error['pid'], error['status'], error['error_code'], error['winerror']) == (
            77, 'error', 'dxgi_etw_stop', 5)
        recovered = samples.get(timeout=3)
        assert (recovered['pid'], recovered['fps']) == (77, 77)
        assert first['sample_seq'] < error['sample_seq'] < recovered['sample_seq']
    finally:
        monitor.close()
    assert [trace.close_attempts for trace in instances] == [2, 1]


def test_android_window_has_guest_clock_and_no_invented_host_anchor():
    emitted = threading.Event()

    class Android:
        def __init__(self, adb, serial):
            assert (adb, serial) == ('adb.exe', 'serial')

        def poll(self):
            return SimpleNamespace(fps=0, frames=0, bucket_end_ns=5_000_000_000,
                                   window_seconds=1.0, reason='', pid=77)

    monitor = fps.GameFpsMonitor(emit=lambda _: emitted.set(), _android_factory=Android)
    try:
        monitor.configure({'platform': 'mumu'},
                          {'connection_ok': True, 'adb_path': 'adb.exe', 'selected_serial': 'serial'})
        assert emitted.wait(timeout=3)
        result = monitor.snapshot()
        assert result['source'] == 'surfaceflinger'
        assert result['clock_source'] == 'android_monotonic'
        assert result['fps'] == 0 and result['duration_ms'] == 1000 and result['guest_pid'] == 77
        assert (result['bucket_start_ns'], result['bucket_end_ns']) == (4_000_000_000, 5_000_000_000)
        assert result['window_start_utc'] is None and result['window_end_utc'] is None
        assert result['observed_at_utc'].endswith('+00:00')
    finally:
        monitor.close()
