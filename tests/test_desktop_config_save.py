"""Protocol regressions using a blocked writer and a real DesktopState."""
import io
import json
import queue
import threading
import time
from unittest.mock import Mock

from desktop_bridge import DesktopState, serve


def run(state, worker, script):
    output = io.StringIO()

    def replies():
        return [json.loads(line) for line in output.getvalue().splitlines()]

    class Input:
        steps = script(replies)

        def readline(self, limit):
            return json.dumps(dict(version=1, **next(self.steps))) + '\n'

    serve(Input(), output, state, worker)
    return replies()


class Worker:
    def __init__(self):
        self.events = queue.Queue()
        self.close = Mock()
        self.set_debug_mode = Mock()


def poll(replies, start, token):
    deadline = time.monotonic() + 20
    while True:
        assert time.monotonic() < deadline
        yield dict(id=start, op='save_status', save_id=token)
        if not (replies()[-1].get('result') or {}).get('pending_save'):
            return
        start += 1
        time.sleep(0.005)


def test_pending_save_is_ordered_replayable_and_keeps_live_samples(tmp_path):
    state, worker = DesktopState(tmp_path), Worker()
    entered, release = threading.Event(), threading.Event()
    original = state.store.save
    old = state.layout

    def save(layout):
        entered.set()
        assert release.wait(10)
        original(layout)

    state.store.save = Mock(side_effect=save)

    def script(replies):
        yield dict(id=1, op='hello')
        assert replies()[-1]['result']['deferred_save']
        command = dict(id=2, op='panel_add', defer_save=True)
        yield command
        assert entered.wait(3)
        assert replies()[-1]['result'] == {'pending_save': 2}
        worker.events.put(('connection', '采集中'))
        yield command
        assert replies()[1] == replies()[2]
        yield dict(id=3, op='save_status', save_id=True)
        assert not replies()[-1]['ok']
        yield dict(id=4, op='theme', theme='people')
        assert not replies()[-1]['ok']
        yield dict(id=5, op='snapshot')
        assert replies()[-1]['state']['connection_text'] == '采集中'
        pending = dict(id=6, op='save_status', save_id=2)
        yield pending
        assert state.layout is old
        assert len(replies()[-1]['state']['layout']['panels']) == 1
        release.set()
        yield pending
        assert replies()[-2] == replies()[-1]
        yield from poll(replies, 7, 2)
        done = replies()[-1]
        assert done['ok'] and done['result'] is None
        yield dict(id=done['id'], op='save_status', save_id=2)
        assert replies()[-1] == done
        yield dict(id=done['id'] + 1, op='quit')

    assert run(state, worker, script)[-1]['kind'] == 'bye'
    state.store.save.assert_called_once()
    assert len(DesktopState(tmp_path).layout.panels) == len(state.layout.panels) == 2
    worker.close.assert_called_once()


def test_failed_save_does_not_publish_or_notify_and_next_save_works(tmp_path):
    state, worker = DesktopState(tmp_path), Worker()
    release = threading.Event()
    old = state.layout

    def fail(layout):
        assert release.wait(10)
        raise OSError('disk full')

    original = state.store.save
    state.store.save = fail

    def script(replies):
        yield dict(id=1, op='hello')
        command = dict(op='debug_mode', enabled=not old.debug_mode, defer_save=True)
        yield dict(id=2, **command)
        release.set()
        yield from poll(replies, 3, 2)
        assert replies()[-1]['error'] == 'disk full'
        assert state.layout is old
        worker.set_debug_mode.assert_not_called()
        state.store.save = original
        retry = replies()[-1]['id'] + 1
        yield dict(id=retry, **command)
        if replies()[-1]['result']:
            yield from poll(replies, retry + 1, retry)
        worker.set_debug_mode.assert_called_once_with(not old.debug_mode)
        yield dict(id=replies()[-1]['id'] + 1, op='quit')

    run(state, worker, script)
    assert DesktopState(tmp_path).layout.debug_mode != old.debug_mode


def test_update_cannot_ack_pending_save_and_exit_still_closes_collectors(tmp_path):
    state, worker = DesktopState(tmp_path), Worker()
    release, stopped = threading.Event(), threading.Event()

    def block(layout):
        release.wait(5)
        stopped.set()

    state.store.save = block

    def script(replies):
        yield dict(id=1, op='hello')
        yield dict(id=2, op='panel_add', defer_save=True)
        yield dict(id=3, op='quit', require_history_saved=True)
        assert not replies()[-1]['ok']
        worker.close.assert_not_called()
        yield dict(id=4, op='quit')

    try:
        assert run(state, worker, script)[-1]['kind'] == 'bye'
        worker.close.assert_called_once()
        assert len(state.layout.panels) == 1
    finally:
        release.set()
        assert stopped.wait(2)
