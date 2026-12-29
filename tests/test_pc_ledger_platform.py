"""A PC and a MuMu checkout may share a reader, never a fallback writer."""
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from collection_session import CollectionSession
from event_probe import assemble_probe_source
from test_atomic_ledger_build_flag import package
from test_native_pc_observer_worker import run_worker


def test_archived_mumu_program_did_not_change_during_pc_migration():
    # Hash of the four LF-normalized inputs in order at public rc.68 (bb2aef4).
    android = assemble_probe_source('mumu')
    assert android.assembled_sha256 == '80b7e372bf011d66953bab279871ca5de8d61e300ffca311117b818dcfa5bbd7'
    assert android.audit()['assembly_version'] == 3
    assert 'settlement_writer' not in android.audit()
    pc = assemble_probe_source('native_pc')
    assert pc.audit()['settlement_writer'] == 'ledger'
    assert pc.audit()['assembly_version'] == 5
    assert pc.runtime_file != android.runtime_file
    assert pc.store_file != android.store_file


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_missing_writer_does_not_use_other_platform(tmp_path, platform):
    root = Path(__file__).resolve().parents[1]
    for name in ('native_pc', 'mumu'):
        writer = assemble_probe_source(name)
        for path in (writer.adapter_file, writer.store_file, writer.context_file, writer.runtime_file):
            if name == platform and path == writer.runtime_file:
                continue
            target = tmp_path / path
            target.parent.mkdir(exist_ok=True)
            target.write_bytes((root / path).read_bytes())
    with pytest.raises(FileNotFoundError, match='event_probe_runtime'):
        assemble_probe_source(platform, directory=tmp_path)


@pytest.mark.parametrize('path', ['mumu/event_probe_runtime.js', 'mumu/event_probe_store.js',
                                  'mumu_observer.py', 'mumu_diagnostics.py', 'mumu_thread_guard.py'])
def test_pc_bundle_rejects_emulator_modules(path):
    with pytest.raises(RuntimeError, match='Unexpected writer'):
        package.assert_no_frida_payload(['collector/' + path])


def test_missing_pc_provider_cannot_prepare_an_android_session(monkeypatch):
    monkeypatch.setitem(sys.modules, 'event_observer', None)
    collector = SimpleNamespace(diagnostics=SimpleNamespace(platform='native_pc'))
    def unexpected():
        pytest.fail('no observer or endpoint may be prepared without a PC source')
    session = CollectionSession(None, None, collector=collector, frida_remote=None, prepare_observer=unexpected)
    assert not session._attach_observer()
    assert session.event_status == 'failed' and '缺少原生事件源' in session.event_error
    assert session.observer is None and session.observer_factory is None


def test_pc_worker_does_not_import_emulator_on_start_read_or_close(tmp_path, monkeypatch):
    for name in ('mumu_diagnostics', 'mumu_observer', 'mumu_thread_guard', 'event_observer'):
        monkeypatch.setitem(sys.modules, name, None)
    state, calls, events = run_worker(tmp_path, monkeypatch, bootstrap_pending=True)
    assert calls.count(('pc_startup', 'started')) == calls.count(('pc_startup', 'closed')) == 1
    assert ('observer', ('recording', None)) in events
    assert state.snapshot()['event_status'] == 'recording'
