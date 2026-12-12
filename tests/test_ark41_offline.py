"""The offline coordinator must retain failures and cannot launch a payload."""
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from acceptance.local_runtime import ark41_offline as offline
from acceptance.local_runtime import coexistence


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


@pytest.mark.parametrize('receipt', ['present', 'missing', 'invalid'])
def test_same_entry_retains_raw_startup_failure_without_running_payloads(tmp_path, monkeypatch, receipt):
    runs, services, prepared = (tmp_path / name for name in ('runs', 'services', 'prepared'))
    for directory in (runs, services, prepared):
        directory.mkdir()
    key = str(uuid4())
    run = runs / ('host-direct-normal-' + key)
    save(run / 'plan.json', {'run_id': key})
    save(run / 'private/host-bootstrap.json', {
        'run_id': key, 'forced_root_termination': False,
        'root': {'exit_code_hex': '0x00000000'},
        'processes': [{'exit_code_hex': '0xC0000005'}],
    })
    save(run / 'sdk-route-summary.json', {
        'run_id': key, 'runtime_ready': False,
        'first_error': {'type': 'OperationCancelledError', 'detail': 'PRIVATE TOKEN'},
        'observer_start_timing': {'deadline_fired': True},
    })
    if receipt == 'present':
        save(run / 'coexistence-result.json', {'run_id': key, 'error': {'type': 'RuntimeError'}})
    elif receipt == 'invalid':
        (run / 'coexistence-result.json').write_text('invalid JSON', encoding='utf-8')
    before = {str(path): path.read_bytes() for path in run.rglob('*') if path.is_file()}
    request = tmp_path / 'requests' / 'request.json'
    save(request, {'schema': 1, 'runs': str(runs), 'services': str(services), 'attempts': [{'run_id': key}]})
    monkeypatch.setattr(offline, 'verify_preparation', lambda root: (
        {'inputs': {'client': {'root': str(tmp_path)}}}, {'receipt_sha256': 'test'}))

    def forbidden(*args, **kwargs):
        raise AssertionError('Offline review entered a live path')

    monkeypatch.setattr(coexistence, 'run', forbidden)
    monkeypatch.setattr(offline.preparation, 'prepare', forbidden)
    output = tmp_path / 'result'
    args = ['--offline-ark41', str(request), '--prepared', str(prepared),
            '--output-dir', str(tmp_path / 'unused' / '..' / 'result')]
    assert coexistence.main(args) == 1
    result = json.loads((output / 'result.json').read_text(encoding='utf-8'))
    assert result['counts'] == {'pass': 0, 'pending': 0, 'fail': 1}
    assert result['first_failure'] == {'run_id': key, 'reason': 'startup_timeout'}
    assert result['attempts'][0]['raw_outcome']['child_exit_codes'] == ['0xC0000005']
    row = result['attempts'][0]
    assert row['raw_outcome']['root_exit_code'] == '0x00000000'
    assert row['raw_outcome']['sdk_error_type'] == 'OperationCancelledError'
    assert set(row['input_sha256']) >= {'plan.json', 'private/host-bootstrap.json', 'sdk-route-summary.json'}
    if receipt != 'present':
        assert row['capture_receipt_error'] == ('missing_capture_receipt' if receipt == 'missing'
                                                else 'invalid_capture_receipt')
    assert result['actual_client_executions'] == 0
    assert not result['consecutive_three_runs_verified']
    assert not result['whole_ticket_acceptance']
    assert 'PRIVATE TOKEN' not in (output / 'result.json').read_text(encoding='utf-8')
    assert {str(path): path.read_bytes() for path in run.rglob('*') if path.is_file()} == before
    assert coexistence.main(args) == 1  # Reusing an output cannot erase its original failure.
    assert json.loads((output / 'result.json').read_text(encoding='utf-8')) == result


def test_pending_and_success_do_not_replace_first_failure():
    rows = [dict(run_id='a', status='fail', reason='archive_coverage', accepted=False),
            dict(run_id='b', status='pending', reason='pre_restart_seal_required', accepted=False),
            dict(run_id='c', status='sdk_shutdown_warning', reason=None, accepted=True)]
    result = offline.aggregate(rows)
    assert result['exit_code'] == 1
    assert result['counts'] == {'pass': 1, 'pending': 1, 'fail': 1}
    assert result['first_failure'] == {'run_id': 'a', 'reason': 'archive_coverage'}
    assert result['attempts'] == rows
    assert offline.aggregate(rows[1:])['exit_code'] == 2
    result = offline.aggregate([rows[-1]] * 3)
    assert result['exit_code'] == 0
    assert result['consecutive_three_runs_verified'] is False
    assert result['normal_terminal_pass'] is False


def test_full_run_stays_pending_until_its_own_seal_is_verified(tmp_path, monkeypatch):
    key = str(uuid4())
    monkeypatch.setattr(offline, 'check_saved_run', lambda *args: dict(
        reason=None, exit='late_sdk_only', source_initial_prefix_complete=True))
    monkeypatch.setattr(offline.exits, 'inspect', lambda *args: dict(exit='late_sdk_only', fingerprint='original'))
    pending = offline.evaluate_attempt({'run_id': key}, tmp_path, tmp_path, tmp_path)
    assert pending['status'] == 'pending' and not pending['accepted']
    assert pending['reason'] == 'pre_restart_seal_required'
    record = tmp_path / 'seal.json'
    save(record, {'run_id': key})
    monkeypatch.setattr(offline.exits, 'next_attempt', lambda *args: 'next')
    decision = dict(state='sdk_shutdown_warning', next_run_id='next', next_run_accepted=False,
                    lossless_exit_verified=False, normal_terminal_pass=False)
    monkeypatch.setattr(offline.exits, 'adjudicate', lambda *args: decision)
    result = offline.evaluate_attempt({'run_id': key, 'record': str(record)}, tmp_path, tmp_path, tmp_path)
    assert result['accepted'] and result['exit_decision'] == decision
    assert result['lossless_exit_verified'] is False


def test_changed_seal_and_valid_negative_control_never_pass(tmp_path, monkeypatch):
    key = str(uuid4())
    monkeypatch.setattr(offline, 'check_saved_run', lambda *args: dict(
        reason=None, exit='late_sdk_only', source_initial_prefix_complete=True))
    monkeypatch.setattr(offline.exits, 'inspect', lambda *args: dict(exit='late_sdk_only', fingerprint='original'))
    monkeypatch.setattr(offline.exits, 'next_attempt', lambda *args: 'next')
    record = tmp_path / 'seal.json'
    save(record, {})

    def adjudicate(*args):
        record.write_text('changed', encoding='utf-8')
        return dict(state='sdk_shutdown_warning', lossless_exit_verified=False)

    monkeypatch.setattr(offline.exits, 'adjudicate', adjudicate)
    result = offline.evaluate_attempt({'run_id': key, 'record': str(record)}, tmp_path, tmp_path, tmp_path)
    assert result['reason'] == 'seal_changed' and not result['accepted']
    result = offline.evaluate_attempt({'run_id': key, 'derived_directory': str(tmp_path)},
                                      tmp_path, tmp_path, tmp_path)
    assert result['input_scope'] == 'offline_derived_negative'
    assert result['reason'] == 'negative_control_was_not_rejected' and not result['accepted']


@pytest.mark.parametrize('change, reason', [
    ({'terminal': False}, 'guarded_source_incomplete'),
    ({'partial_reasons': ['missing_terminal']}, 'guarded_source_incomplete'),
    ({'dll': 'unknown'}, 'wrong_production_payload'),
])
def test_existing_source_verifier_and_packaged_identity_are_required(tmp_path, monkeypatch, change, reason):
    dll = change.get('dll', offline.preparation.RC58_CANDIDATE['members_sha256'][offline.PRODUCTION_DLL])
    source = SimpleNamespace(
        terminal=change.get('terminal', True), partial_reasons=change.get('partial_reasons', []),
        first_mark={'frame': 0, 'game_time': 0, 'sequence': 0},
        initial_prefix_evidence={'verified': False},
        manifest={'head': offline.data.HEAD, 'source_authenticity_verified': False, 'observed_probe_sources': [
            {'provider': 'arkdps-native-hooks', 'dll_sha256': dll, 'frida_required': False}]})
    monkeypatch.setattr(offline, 'read_capture', lambda *args, **kwargs: source)
    with pytest.raises(offline.exits.Refusal, match=reason):
        offline.guarded_sources(tmp_path, {'rounds': [{'round': 1, 'native_session': 'real-scope'}]})


def test_offline_flags_cannot_be_mixed_with_live_coordination():
    with pytest.raises(SystemExit) as error:
        coexistence.main(['--offline-ark41', 'request.json', '--inputs', '.', '--output-dir', 'out',
                          '--run-root', 'live', '--plan-sha256', 'x'])
    assert error.value.code == 2


def test_rewriting_both_inventory_and_receipt_cannot_change_the_frozen_payload(tmp_path, monkeypatch):
    inventories = {}
    for group, plugins in offline.preparation.GROUP_PLUGINS.items():
        folder = tmp_path / group
        changed = folder / 'ArkDPS/collector/stats_core.py'
        changed.parent.mkdir(parents=True)
        changed.write_bytes(b'changed but consistently declared in a replacement manifest')
        framework = folder / 'ArkFramework/plugins'
        framework.mkdir(parents=True)
        for plugin in plugins:
            (framework / plugin).write_bytes(b'fixed plugin fixture')
        (folder / 'output').mkdir()
        inventories[group] = {
            'ArkDPS': {'collector/stats_core.py': offline.exits.sha(changed)},
            'ArkFramework': {f'plugins/{name}': offline.exits.sha(framework / name) for name in plugins},
        }
    inventory = tmp_path / 'inventory.json'
    save(inventory, inventories)
    save(tmp_path / 'prepare-result.json', {
        **offline.preparation.OFFLINE_STATUS, 'status': 'prepared_only',
        'inventory': {'sha256': offline.exits.sha(inventory)},
        'inputs': {'profile': 'rc58', 'directory': str(tmp_path), 'client': {'root': str(tmp_path)},
                   **{label: {'sha256': expected} for label, expected in (
                       ('candidate', offline.data.CANDIDATE), ('framework', offline.data.FRAMEWORK),
                       ('scene', offline.data.SCENARIO))}},
    })
    # The existing package checker authenticates files against their own manifest.
    # A consistently rewritten declaration must still fail this fixed archive identity.
    monkeypatch.setattr(offline.preparation, 'read_pinned_small_file', lambda *args: b'{}')
    monkeypatch.setattr(offline.preparation, 'verify_client', lambda *args: None)
    monkeypatch.setattr(offline.preparation, 'package_identity', lambda *args: None)
    with pytest.raises(ValueError, match='fixed rc58 inventory SHA-256 mismatch'):
        offline.verify_preparation(tmp_path)


@pytest.mark.parametrize('wrong_identity', [False, True])
def test_missing_capture_preserves_forced_stop_and_checks_available_identities(tmp_path, wrong_identity):
    key = str(uuid4())
    save(tmp_path / 'plan.json', {'run_id': key})
    save(tmp_path / 'private/host-bootstrap.json', {
        'run_id': key, 'forced_root_termination': True,
        'root': {'exit_code_hex': '0x00000001'}, 'processes': [],
    })
    save(tmp_path / 'sdk-route-summary.json', {
        'run_id': str(uuid4()) if wrong_identity else key, 'runtime_ready': False,
    })
    if wrong_identity:
        with pytest.raises(offline.exits.Refusal, match='wrong_run_identity'):
            offline.check_saved_run(tmp_path, key, tmp_path)
        return
    row = offline.check_saved_run(tmp_path, key, tmp_path)
    assert row['reason'] == 'unclean_game' and not row['accepted']
    assert row['capture_receipt_error'] == 'missing_capture_receipt'
    assert row['raw_outcome']['forced_root_termination'] is True
    assert row['raw_outcome']['root_exit_code'] == '0x00000001'
    assert len(row['input_sha256']) == 3


@pytest.mark.parametrize('certified_only', [False, True])
@pytest.mark.parametrize('exit_state', ['sealed', 'unsealed', 'clean'])
def test_each_round_requires_audited_source_inception_even_at_physical_frame_zero(
        tmp_path, monkeypatch, certified_only, exit_state):
    from test_compare_pc_live_probes import (
        SESSION, SECOND_SESSION, multi_capture, write_records,
    )
    key = str(uuid4())
    run = tmp_path / ('host-direct-normal-' + key)
    capture = run / 'coexistence/capture'
    capture.parent.mkdir(parents=True)
    records = multi_capture(capture)
    for record in records:
        if record['kind'] == 'observer_ready':
            record['data']['probe_source'] = {
                'provider': 'arkdps-native-hooks', 'frida_required': False,
                'dll_sha256': offline.preparation.RC58_CANDIDATE['members_sha256'][offline.PRODUCTION_DLL],
            }
    write_records(capture, records)
    summary = json.loads((capture / 'summary.json').read_text())
    summary['head'] = offline.data.HEAD
    save(capture / 'summary.json', summary)
    # The certified first round is the positive control. Adding the second
    # round retains physical frame 0 but has no source inception certificate.
    sessions = [SESSION] if certified_only else [SESSION, SECOND_SESSION]
    save(run / 'plan.json', {'run_id': key})
    save(run / 'private/host-bootstrap.json', {
        'run_id': key, 'forced_root_termination': False,
        'root': {'exit_code_hex': '0x00000000'}, 'processes': [],
    })
    save(run / 'sdk-route-summary.json', {'run_id': key, 'runtime_ready': True})
    save(run / 'coexistence-result.json', {
        'run_id': key, 'arkpie_ready': {},
        'rounds': [dict(round=index, native_session=session) for index, session in enumerate(sessions, 1)],
    })
    save(capture / 'READY.json', {})
    monkeypatch.setattr(offline.exits, 'classify_tree', lambda *args: 'late_sdk_only')
    monkeypatch.setattr(offline.exits, 'check_profile', lambda *args: None)
    monkeypatch.setattr(offline.exits, 'verify_execution', lambda *args: None)
    rounds = [dict(round=index, damage=153, terminal_ack=True) for index in (1, 2)]
    monkeypatch.setattr(offline.data, 'audit', lambda *args, **kwargs: {
        'scope': 'controlled_audit', 'rounds': rounds, 'digests': {},
    })
    monkeypatch.setattr(offline.exits, 'inspect', lambda *args: dict(
        exit='clean' if exit_state == 'clean' else 'late_sdk_only', fingerprint='original'))
    monkeypatch.setattr(offline.exits, 'next_attempt', lambda *args: 'next')
    decision = dict(state='sdk_shutdown_warning', lossless_exit_verified=False, data_intact=True)
    monkeypatch.setattr(offline.exits, 'adjudicate', lambda *args: decision)
    seal = tmp_path / 'seal.json'
    save(seal, {})
    spec = dict(run_id=key)
    if exit_state == 'sealed':
        spec['record'] = str(seal)
    row = offline.evaluate_attempt(spec, tmp_path, tmp_path, tmp_path)
    assert row['accepted'] is (certified_only and exit_state != 'unsealed')
    assert row['data_intact'] is certified_only
    assert row['rounds'] == rounds  # Keep hit reconciliation even on a coverage refusal.
    if exit_state == 'sealed':
        assert row['exit_decision'] == decision  # SDK qualification grants no source coverage.
    else:
        assert row['exit_assessment']['status'] == ('pending' if exit_state == 'unsealed' else 'clean')
    assert row['guarded_sources'][-1]['first_mark']['frame'] == 0
    assert row['guarded_sources'][-1]['source_initial_prefix_verified'] is certified_only
    if not certified_only:
        assert row['reason'] == 'source_initial_prefix_unverified'
        assert offline.aggregate([row])['exit_code'] == 1
