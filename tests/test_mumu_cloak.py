import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import mumu_arm64_fakes as arm

from event_observer import FridaEventObserver, ObserverStatus
from mumu import cloak as process_cloak


ROOT = Path(__file__).resolve().parent.parent


def test_node_fixture_checks_registry_filter_wiring_and_absence_of_name_rules():
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is required for the cloak.js fixture')
    result = subprocess.run([node, str(ROOT / 'tests' / 'mumu_cloak_fixture.js'), str(ROOT / 'mumu' / 'cloak.js')],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'ok'


def test_node_fixture_registers_native_worker_threads_before_releasing_them():
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is required for the arm64.js fixture')
    result = subprocess.run([node, str(ROOT / 'tests' / 'mumu_arm64_cloak_fixture.js'), str(ROOT / 'mumu' / 'arm64.js')],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'ok'


def test_process_cloak_tracks_state_and_eternalization():
    messages = []

    class Script:
        is_destroyed = False

        def on(self, event, callback):
            messages.append(event)
            self.callback = callback

        def load(self):
            self.callback({'type': 'send', 'payload': dict(kind=process_cloak.KIND,
                                                           installed=True, already=False, cloaked=3)}, None)

        def eternalize(self):
            assert not self.is_destroyed
            self.eternalized = True
            self.is_destroyed = True

        def unload(self):
            self.is_destroyed = True

    session = SimpleNamespace(create_script=lambda source: Script())
    cloak = process_cloak.ProcessCloak(session)
    assert cloak.destroyed and not cloak.keep()
    assert cloak.create() is cloak
    assert messages == ['message']
    cloak.load()
    assert cloak.state == dict(kind=process_cloak.KIND, installed=True, already=False, cloaked=3)
    assert not cloak.destroyed and cloak.keep()
    cloak.eternalize()
    assert cloak.eternalized and cloak.destroyed
    assert not cloak.keep()


def test_process_cloak_accepts_unverified_status_and_unloads_it():
    class Script:
        is_destroyed = False

        def on(self, event, callback):
            self.callback = callback

        @property
        def exports_sync(self):
            return SimpleNamespace(status=lambda: (_ for _ in ()).throw(RuntimeError('no rpc')))

        def load(self):
            pass

        def unload(self):
            self.is_destroyed = True

    script = Script()
    cloak = process_cloak.ProcessCloak(SimpleNamespace(create_script=lambda source: script))
    cloak.start()
    assert cloak.state is None
    assert cloak.loaded and cloak.keep()
    cloak.script = script
    cloak.unload()
    assert cloak.script is None and cloak.destroyed


class Harness:
    def __init__(self, monkeypatch, *, cloak_state=None, cloak_load_fails=False,
                 eternalize_fails=False, worker_load_fails=False):
        self.events = []
        self.active = arm.install(monkeypatch, pid=193)
        events, outer = self.events, self
        self.cloak_script = None
        self.session = None

        class CloakScript:
            is_destroyed = False

            def on(self, event, callback):
                assert event == 'message'

            def load(self):
                events.append('load-cloak')
                if cloak_load_fails:
                    raise RuntimeError('cloak load failed')

            @property
            def exports_sync(self):
                return SimpleNamespace(status=self.status)

            def status(self):
                events.append('status')
                return dict(kind=process_cloak.KIND, installed=True, already=False, cloaked=12) \
                    if cloak_state is None else dict(cloak_state)

            def eternalize(self):
                events.append('eternalize')
                if eternalize_fails:
                    raise RuntimeError('eternalize failed')
                self.is_destroyed = True

            def unload(self):
                events.append('unload-cloak')
                self.is_destroyed = True

        class WorkerScript:
            is_destroyed = False

            def on(self, event, callback):
                assert event == 'message'
                self.callback = callback

            def load(self):
                events.append('load-worker')
                if worker_load_fails:
                    raise RuntimeError('worker load failed')
                self.callback({'type': 'send', 'payload': arm.ready(193)}, None)

            @property
            def exports_sync(self):
                return self

            def stop(self):
                events.append('stop-worker')
                return arm.stopped()

            def unload(self):
                events.append('unload-worker')
                self.is_destroyed = True

        class ProbeSession:
            is_detached = False

            def on(self, event, callback):
                assert event == 'detached'

            def create_script(self, source):
                if source == process_cloak.source():
                    events.append('create-cloak')
                    outer.cloak_script = CloakScript()
                    return outer.cloak_script
                events.append('create-worker')
                return WorkerScript()

            def detach(self):
                self.is_detached = True
                events.append('detach')

        self.session = ProbeSession()

        def attach(pid, *, realm):
            events.append(('attach', pid, realm))
            assert realm == 'emulated'
            return self.session

        manager = SimpleNamespace(add_remote_device=lambda remote: SimpleNamespace(attach=attach))
        monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(
            __version__='17.26.1', get_device_manager=lambda: manager))
        self.observer = FridaEventObserver(self.active, '127.0.0.1:27043')


def test_start_installs_cloak_before_the_worker_and_records_status(monkeypatch):
    harness = Harness(monkeypatch)
    harness.observer.start()
    assert harness.observer.status == ObserverStatus.READY
    assert harness.events == [('attach', 193, 'emulated'), 'create-cloak', 'load-cloak', 'status',
                              'create-worker', 'load-worker']
    assert harness.observer.probe_modes['cloak'] == dict(kind=process_cloak.KIND, installed=True,
                                                         already=False, cloaked=12)
    assert harness.observer.cloak.keep()


def test_stop_eternalizes_installed_cloak_before_detaching(monkeypatch):
    harness = Harness(monkeypatch)
    harness.observer.start()
    harness.events.clear()
    harness.observer.stop()
    assert harness.events == ['stop-worker', 'unload-worker', 'eternalize', 'detach']
    assert harness.cloak_script.is_destroyed and not harness.observer.cloak
    assert harness.observer.session is harness.observer.script is None
    assert harness.observer.cleanup_errors == {}
    assert not hasattr(harness.observer, '_thread_guard')


def test_already_installed_cloak_is_unloaded_not_eternalized(monkeypatch):
    harness = Harness(monkeypatch, cloak_state=dict(kind=process_cloak.KIND, installed=False,
                                                    already=True, cloaked=12))
    harness.observer.start()
    harness.events.clear()
    harness.observer.stop()
    assert harness.events == ['stop-worker', 'unload-worker', 'unload-cloak', 'detach']
    assert not harness.observer.cloak


def test_cloak_load_failure_keeps_the_original_error_and_detaches(monkeypatch):
    harness = Harness(monkeypatch, cloak_load_fails=True)
    with pytest.raises(RuntimeError, match='cloak load failed'):
        harness.observer.start()
    assert harness.observer.status == ObserverStatus.FAILED
    assert harness.events == [('attach', 193, 'emulated'), 'create-cloak', 'load-cloak', 'detach']
    assert harness.session.is_detached
    assert harness.observer.cloak is harness.observer.session is None
    assert harness.observer.cleanup_errors == {}


def test_worker_load_failure_eternalizes_the_installed_cloak(monkeypatch):
    harness = Harness(monkeypatch, worker_load_fails=True)
    with pytest.raises(RuntimeError, match='worker load failed'):
        harness.observer.start()
    assert harness.events == [('attach', 193, 'emulated'), 'create-cloak', 'load-cloak', 'status',
                              'create-worker', 'load-worker', 'unload-worker', 'eternalize', 'detach']
    assert harness.session.is_detached
    assert harness.observer.cloak is None
    assert harness.observer.cleanup_errors == {}


def test_eternalize_failure_still_detaches_and_records_the_error(monkeypatch):
    harness = Harness(monkeypatch, eternalize_fails=True)
    harness.observer.start()
    harness.events.clear()
    with pytest.raises(RuntimeError, match='cloak: eternalize failed'):
        harness.observer.stop()
    assert harness.events == ['stop-worker', 'unload-worker', 'eternalize', 'detach']
    assert harness.session.is_detached
    assert harness.observer.cleanup_errors == {'cloak': 'eternalize failed'}
    assert harness.observer.cloak is not None
