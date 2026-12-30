"""Quiet, undelivered diagnostics must not be made into events or confirmed receipts."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from capture_cli import json_value
from collection_session import CollectionSession
from desktop_audit import DesktopCaptureJournal
from native_pc.native_hook_source import unpublished_study_receipt
from test_atomic_diagnostic_tail import probe


def test_scaling_arm_is_opt_in_and_invalidates_a_prepared_observer(monkeypatch):
    from native_pc import native_hook_source as source
    from native_pc import internal_entry
    for name in ('ARKDPS_STUDY_NATIVE_SETTLEMENT', 'ARKDPS_STUDY_NATIVE_SCALE',
                 'ARKDPS_TRACE_HP_CONTEXT', 'ARKDPS_STUDY_APPLY_RESULTS'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(internal_entry, 'portable_manifest', lambda root: dict(pc_settlement_version=8))
    monkeypatch.setattr(source, 'assemble_probe_source', lambda *args, **kw: SimpleNamespace(source='LEDGER'))
    root = Path(__file__).resolve().parents[1]
    def material():
        return source._native_source(root)[1]
    assert material() == 'LEDGER'
    monkeypatch.setenv('ARKDPS_STUDY_NATIVE_SCALE', '1')
    assert material() == 'LEDGER'
    monkeypatch.setenv('ARKDPS_STUDY_NATIVE_SETTLEMENT', '1')
    env = source._effective_native_environment()
    scaling = material()
    assert source._current_native_environment(env)
    assert not source._current_native_environment(tuple(map(int,env)))
    monkeypatch.delenv('ARKDPS_STUDY_NATIVE_SCALE')
    assert not source._current_native_environment(env)
    assert scaling == 'globalThis.arkdpsStudyNativeScale=true;\n' + material()
    assert 'arkNativeStudy' in material() and material().endswith('LEDGER')
    monkeypatch.setenv('ARKDPS_TRACE_HP_CONTEXT', '1')
    with pytest.raises(ValueError):
        material()


@pytest.fixture(scope='module')
def stop_reply():
    result = subprocess.check_output(['node', 'tests/native_study_neutrality.js', '--stop-json'],
                                     cwd=Path(__file__).resolve().parents[1])
    return json.loads(result)


@pytest.mark.parametrize('detailed', [True, False])
def test_pending_diagnostic_stays_outside_confirmed_prefix(stop_reply, tmp_path, detailed):
    owner, actions = probe(dict(native_quiet=True, active=0, native_study_stop=stop_reply))
    warnings = []
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=warnings.append, debug_mode=detailed) as journal:
        owner.set_request_timing_audit(journal.write, enabled=lambda: detailed)
        session = CollectionSession(None, None, collector=SimpleNamespace(close=lambda: actions.append('collector')),
                                    audit=journal.write)
        session.observer = owner
        session.close()
        assert session.closed and not session.cleanup_errors and owner.hook_disable_confirmed
    assert not warnings and actions == ['reset','release','collector']
    rows = [json.loads(s) for f in tmp_path.glob('wpf-*.jsonl') for s in f.read_text(encoding='utf8').splitlines()]
    late = [r['data'] for r in rows if r['kind']=='unpublished_native_study']
    assert len(late) == int(detailed)
    assert not any(r['kind'] in ('terminal_ack_decision','lifecycle_observation') for r in rows)
    if detailed:
        assert late == [dict(native_quiet=True, active=0, receipt=stop_reply)]
        tail = late[0]['receipt']['tail']
        assert tail['acknowledged'] == tail['sequence'] == 4
        assert tail['contexts'][0]['eventSequence'] == 5


def test_closed_receipt_is_bounded_and_malformed_diagnostics_never_block_close(stop_reply):
    saved = unpublished_study_receipt(stop_reply)
    assert saved == stop_reply and saved['tail'] is not stop_reply['tail']
    malformed = []
    for key, value in [('sequence',5), ('bytes', 131073), ('omitted',1), ('acknowledged',False)]:
        malformed.append(dict(saved, tail=dict(saved['tail'], **{key:value})))
    for key, value in [('eventSequence',4),('context',{'kind':'damage_settlement'})]:
        raw = deepcopy(saved)
        raw['tail']['contexts'][0][key] = value
        malformed.append(raw)
    malformed.append(dict(saved, last_edge=7))
    for raw in malformed:
        assert unpublished_study_receipt(raw) is None
        owner, actions = probe(dict(native_quiet=True,active=0,native_study_stop=raw))
        owner.stop()
        assert owner.hook_disable_confirmed and actions == ['reset','release']
