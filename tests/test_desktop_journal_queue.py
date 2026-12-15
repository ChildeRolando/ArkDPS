"""A slow debug volume must not own the clock of a battle or a UI sample."""
from threading import Event, get_ident

import pytest

import desktop_audit
from capture_cli import json_value
from desktop_audit import DesktopAuditReader, DesktopCaptureJournal
from test_desktop_audit import _records, _test_header
from test_lifecycle_events import connected


def make(path, *, warn=pytest.fail, debug_mode=True, **kwargs):
    return DesktopCaptureJournal(path, encoder=json_value, header=_test_header, warn=warn,
                                 debug_mode=debug_mode, background=True, **kwargs)


def publication(*values):
    return dict(statistics=dict(session='one', enemy_state=dict(start_frame=4,
                events=[dict(sequence=i) for i in values])))


def gate_write(monkeypatch, *, fail=None, select=lambda data: True):
    started, release, returned, lost = Event(), Event(), Event(), Event()
    persist = DesktopCaptureJournal._persist
    failed = desktop_audit._JournalQueue._failed
    owner = get_ident()

    def write(self, part, payload):
        assert type(payload) is bytes and get_ident() != owner
        if not started.is_set() and select(payload):
            started.set()
            if not release.wait(5):
                raise TimeoutError('producer waited for writer')
            if fail is not None:
                raise fail
        persist(self, part, payload)
        returned.set()

    def mark(self, error):
        failed(self, error)
        lost.set()

    monkeypatch.setattr(DesktopCaptureJournal, '_persist', write)
    monkeypatch.setattr(desktop_audit._JournalQueue, '_failed', mark)
    return started, release, returned, lost


def test_live_read_and_next_publication_finish_while_previous_write_is_held(tmp_path, monkeypatch):
    started, release, _, _ = gate_write(monkeypatch, select=lambda data: b'"kind":"published"' in data)
    session, collector, _, _ = connected()
    with make(tmp_path) as journal:
        session.audit = journal.write
        try:
            first = session.read()
            assert started.wait(3)
            collector.frame += 10
            second = session.read()
            assert second['frame'] > first['frame']
            snapshot = journal._output.snapshot()
            assert snapshot['pending_records'] > 1 and snapshot['pending_bytes'] > 0
        finally:
            release.set()
            session.close()
    final = journal._output.snapshot()
    assert final['pending_records'] == final['pending_bytes'] == final['abandoned'] == final['rejected'] == 0
    assert final['written'] > 2 and final['max_write_ns'] > 0 and final['max_queue_ns'] > 0
    reader = DesktopAuditReader()
    records = [reader.restore(item) for item in _records(next(tmp_path.glob('*.jsonl')))]
    assert [v['data']['frame'] for v in records if v['kind'] == 'published'] == [first['frame'], second['frame']]


@pytest.mark.parametrize('limit', [1, 320, 64 * 1024])
def test_bytes_rotations_debug_toggle_and_deltas_match_synchronous_prefix(tmp_path, limit):
    detailed = [True]
    sync = DesktopCaptureJournal(tmp_path / 'ref', encoder=json_value, header=_test_header, warn=pytest.fail,
                                 debug_mode=lambda: detailed[0], segment_bytes=limit)
    bg = make(tmp_path / 'bg', segment_bytes=limit, debug_mode=lambda: detailed[0])
    with sync, bg:
        for n in range(1, 9):
            detailed[0] = n != 4
            state = publication(*range(n))
            for j in (sync, bg):
                j.write('published', state)
            state['statistics']['enemy_state']['events'].append(dict(sequence=-1))
    def contents(path):
        result = []
        for f in sorted(path.glob('*.jsonl')):
            rows = _records(f)
            assert rows[0]['kind'] == 'log_header'
            for item in rows:
                if item['kind'] == 'debug_mode':
                    del item['data']['utc']
            result.append(rows)
        return result
    assert contents(tmp_path / 'ref') == contents(tmp_path / 'bg')
    reader = DesktopAuditReader()
    values = [reader.restore(row) for rows in contents(tmp_path / 'bg') for row in rows]
    assert [v['data'] for v in values if v['kind'] == 'published'] == [
        publication(*range(n)) for n in range(1, 9) if n != 4]


@pytest.mark.parametrize('limits', [dict(queue_records=1), dict(queue_bytes=350)])
def test_capacity_counts_active_bytes_keeps_prefix_and_starts_a_new_baseline(tmp_path, monkeypatch, limits):
    started, release, returned, _ = gate_write(monkeypatch)
    warnings = []
    now = [10.]
    monkeypatch.setattr(desktop_audit.time, 'monotonic', lambda: now[0])
    with make(tmp_path, warn=warnings.append, **limits) as journal:
        try:
            journal.write('published', publication(1))
            assert started.wait(3)
            journal.write('published', publication(1, 2))
            assert '队列已满' in warnings[0] and journal.retry_at == 20.
            assert journal._output.snapshot()['rejected'] == 1
            journal.write('published', publication(1, 2, 3))
        finally:
            release.set()
        assert returned.wait(3)
        # Wait for the in-flight write to release its ticket.
        with journal._output._gate:
            assert journal._output._gate.wait_for(lambda: not journal._output._count, timeout=3)
        now[0] = 21.
        journal.write('published', publication(1, 2, 3, 4))
    parts = sorted(tmp_path.glob('*.jsonl'))
    assert [f.stem[-6:] for f in parts] == ['000001', '000003']
    assert len(warnings) == 1
    assert _records(parts[0])[-1]['data']['offset'] == _records(parts[1])[-1]['data']['offset'] == 0
    assert DesktopAuditReader().restore(_records(parts[1])[-1])['data'] == publication(1, 2, 3, 4)


def test_failed_disk_write_discards_dependent_deltas_and_exposes_gap(tmp_path, monkeypatch):
    started, release, _, lost = gate_write(monkeypatch, fail=OSError('disk refused'),
                                          select=lambda data: b'"offset":1' in data)
    warnings, now = [], [2.]
    monkeypatch.setattr(desktop_audit.time, 'monotonic', lambda: now[0])
    with make(tmp_path, warn=warnings.append) as journal:
        journal.write('published', publication(1))
        journal.write('published', publication(1, 2))
        try:
            assert started.wait(3)
            journal.write('published', publication(1, 2, 3))
        finally:
            release.set()
        assert lost.wait(3)
        journal.write('published', publication(1, 2, 3, 4))
        assert journal.retry_at == 12 and len(warnings) == 1 and 'disk refused' in warnings[0]
        now[0] = 13.
        journal.write('published', publication(1, 2, 3, 4, 5))
        journal.write('performance_timing', dict(schema=1, source='collector', phases={}))
    parts = sorted(tmp_path.glob('*.jsonl'))
    assert [f.stem[-6:] for f in parts] == ['000001', '000003']
    assert len(_records(parts[0])) == 2
    header, delta, timing = _records(parts[1])
    assert header['kind'] == 'log_header' and delta['data']['offset'] == 0
    assert DesktopAuditReader().restore(delta)['data'] == publication(1, 2, 3, 4, 5)
    assert timing['data']['journal_io']['abandoned'] == 2


@pytest.mark.parametrize('error', [MemoryError(), SystemError(), InterruptedError()])
def test_writer_fatal_error_is_delivered_on_the_owner(tmp_path, monkeypatch, error):
    started, release, _, lost = gate_write(monkeypatch, fail=error)
    with make(tmp_path) as journal:
        journal.write('published', publication(1))
        release.set()
        assert started.wait(3) and lost.wait(3)
        with pytest.raises(type(error)) as caught:
            journal.write('published', publication(2))
        assert caught.value is error


def test_final_write_error_reported_without_a_following_record(tmp_path, monkeypatch):
    started, release, _, _ = gate_write(monkeypatch, fail=PermissionError())
    warnings = []
    with make(tmp_path, warn=warnings.append) as journal:
        journal.write('published', publication(1))
        release.set()
    assert started.is_set() and warnings == ['采集日志暂不可写，关闭时有 1 条记录未保存。']
    assert not journal._output._thread.is_alive()
    assert not list(tmp_path.glob('*.jsonl'))


def test_failed_close_after_successful_writes_has_its_own_warning(tmp_path, monkeypatch):
    warnings = []
    journal = make(tmp_path, warn=warnings.append)
    close = journal._output._close

    def unavailable():
        close()
        raise OSError('cannot finish the log')

    monkeypatch.setattr(journal._output, '_close', unavailable)
    with journal:
        journal.write('published', publication(1))
    assert not journal._output._thread.is_alive()
    assert warnings == ['采集日志关闭失败，部分诊断日志可能未完整保存。']
    assert journal._output.snapshot()['abandoned'] == 0
    path, = tmp_path.glob('*.jsonl')
    assert DesktopAuditReader().restore(_records(path)[-1])['data'] == publication(1)


def test_thread_start_error_is_visible_and_does_not_admit_unwritable_rows(tmp_path, monkeypatch):
    warnings, now = [], [1.]
    monkeypatch.setattr(desktop_audit.time, 'monotonic', lambda: now[0])
    journal = make(tmp_path, warn=warnings.append)
    thread = journal._output._thread
    start = thread.start

    def unavailable():
        raise RuntimeError('temporarily out of threads')

    monkeypatch.setattr(thread, 'start', unavailable)
    with journal:
        journal.write('published', publication(1))
        assert len(warnings) == 1 and not journal._output.snapshot()['pending_records']
        monkeypatch.setattr(thread, 'start', start)
        now[0] += 11.
        journal.write('published', publication(1, 2))
    log, = tmp_path.glob('*.jsonl')
    assert log.stem.endswith('-000002')
    assert DesktopAuditReader().restore(_records(log)[-1])['data'] == publication(1, 2)
