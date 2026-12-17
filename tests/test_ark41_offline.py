"""The offline coordinator must retain failures and cannot launch a payload."""
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from acceptance.local_runtime import ark41_offline as offline
from acceptance.local_runtime import coexistence
from test_sk5_data_audit import (
    CONNECTION_CASES, PREPARATION_CASES, connection_case,
    CHECKPOINT_CASES, SETTLEMENT_CASES, checkpoint_fixture, settlement_fixture,
    CAPTURE_CASES, MARK_QUALITY_CASES, OBSERVER_CASES, QUALITY_CASES, ROW_CASES, quality_fixture, startup_fixture,
    DAMAGE_CASES, HIT_CASES, LEAVE_CASES, LIFECYCLE_CASES, LOADED, OBSERVATION_CASES, PROGRESS_CASES,
    OWNER_CASES, PROJECTION_CASES, READ_IDENTITY_CASES, READ_PAIR_CASES, REFRESH_CASES, REQUEST_CASES,
    SEED_CASES, SUMMARY_CASES, owner_fixture, request_fixture,
    first_hit_fixture, fixture, leave_fixture, lifecycle_fixture, observation_fixture, progress_fixture,
    projection_fixture, publication_fixture, read_identity_fixture, read_pair_fixture, seed_fixture,
    summary_fixture, terminal_refresh_fixture, probe_fixture,
)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


def bound_receipts(run, key, *, forced=False, deadline=False, runtime_ready=False):
    identity = dict(pid=41, birth_filetime=1234567)
    save(run / 'plan.json', {'run_id': key})
    plan_sha = offline.exits.sha(run / 'plan.json')
    save(run / 'sdk-route-summary.json', {
        'run_id': key, 'root': identity, 'plan_sha256': plan_sha,
        'runtime_ready': runtime_ready,
        'first_error': {'type': 'OperationCancelledError', 'detail': 'PRIVATE TOKEN'} if deadline else None,
        'observer_start_timing': {'deadline_fired': deadline},
    })
    save(run / 'private/host-bootstrap.json', {
        'run_id': key, 'forced_root_termination': forced,
        'sdk_route_summary_sha256': offline.exits.sha(run / 'sdk-route-summary.json'),
        'root': {**identity, 'exit_code_hex': '0x00000001' if forced else '0x00000000'},
        'processes': [{'exit_code_hex': '0xC0000005'}],
    })
    return dict(run_id=key, root=identity, plan_sha256=plan_sha)


@pytest.mark.parametrize('deadline', [False, True])
@pytest.mark.parametrize('receipt', ['present', 'present_created', 'present_string_birth',
                                     'missing', 'invalid', 'invalid_error', 'invalid_error_type',
                                     'invalid_root', 'empty_root', 'missing_birth', 'zero_birth',
                                     'invalid_birth', 'invalid_pid', 'missing_pid',
                                     'overflow_pid', 'overflow_birth', 'overflow_created',
                                     'invalid_plan', 'empty_plan', 'short_plan', 'long_plan',
                                     'nonhex_plan', 'newline_plan',
                                     'invalid_run_id', 'empty_run_id', 'malformed_run_id',
                                     'compact_run_id', 'uppercase_run_id', 'braced_run_id',
                                     'urn_run_id', 'spaced_run_id'])
def test_same_entry_retains_raw_startup_failure_without_running_payloads(tmp_path, monkeypatch, receipt, deadline):
    runs, services, prepared = (tmp_path / name for name in ('runs', 'services', 'prepared'))
    for directory in (runs, services, prepared):
        directory.mkdir()
    key = str(uuid4())
    run = runs / ('host-direct-normal-' + key)
    controller = bound_receipts(run, key, forced=True, deadline=deadline)
    controller['error'] = {'type': 'RuntimeError'}
    if receipt == 'invalid':
        (run / 'coexistence-result.json').write_text('invalid JSON', encoding='utf-8')
    elif receipt != 'missing':
        controller.update({
            'present_created': {'root': {'pid': 41, 'created': '1234567'}},
            'present_string_birth': {'root': {'pid': 41, 'birth_filetime': '1234567'}},
            'invalid_error': {'error': 'PRIVATE TOKEN'},
            'invalid_error_type': {'error': {'type': ['PRIVATE TOKEN']}},
            'invalid_root': {'root': []},
            'empty_root': {'root': {}},
            'missing_birth': {'root': {'pid': 41}},
            'zero_birth': {'root': {'pid': 41, 'birth_filetime': 0}},
            'invalid_birth': {'root': {'pid': 41, 'created': 'invalid'}},
            'invalid_pid': {'root': {'pid': True, 'birth_filetime': 1234567}},
            'missing_pid': {'root': {'birth_filetime': 1234567}},
            'overflow_pid': {'root': {'pid': 2**32, 'birth_filetime': 1234567}},
            'overflow_birth': {'root': {'pid': 41, 'birth_filetime': 2**64}},
            'overflow_created': {'root': {'pid': 41, 'created': str(2**64)}},
            'invalid_plan': {'plan_sha256': []},
            'empty_plan': {'plan_sha256': ''},
            'short_plan': {'plan_sha256': 'a' * 63},
            'long_plan': {'plan_sha256': 'a' * 65},
            'nonhex_plan': {'plan_sha256': 'g' * 64},
            'newline_plan': {'plan_sha256': controller['plan_sha256'] + '\n'},
            'invalid_run_id': {'run_id': []},
            'empty_run_id': {'run_id': ''},
            'malformed_run_id': {'run_id': 'not-a-uuid'},
            'compact_run_id': {'run_id': key.replace('-', '')},
            'uppercase_run_id': {'run_id': 'AAAAAAAA-BBBB-4CCC-8DDD-EEEEEEEEEEEE'},
            'braced_run_id': {'run_id': '{' + key + '}'},
            'urn_run_id': {'run_id': 'urn:uuid:' + key},
            'spaced_run_id': {'run_id': key + ' '},
        }.get(receipt, {}))
        save(run / 'coexistence-result.json', controller)
    before = {str(path): path.read_bytes() for path in run.rglob('*') if path.is_file()}
    request = tmp_path / 'requests' / 'request.json'
    save(request, {'schema': 1, 'runs': str(runs), 'services': str(services), 'attempts': [{'run_id': key}]})
    monkeypatch.setattr(offline, 'verify_preparation', lambda root, profile='rc58': (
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
    assert result['first_failure'] == {'run_id': key, 'reason': 'startup_timeout' if deadline else 'unclean_game'}
    assert result['attempts'][0]['raw_outcome']['child_exit_codes'] == ['0xC0000005']
    row = result['attempts'][0]
    assert row['raw_outcome']['root_exit_code'] == '0x00000001'
    assert row['raw_outcome']['forced_root_termination'] is True
    assert row['raw_outcome']['sdk_error_type'] == ('OperationCancelledError' if deadline else None)
    assert set(row['input_sha256']) >= {'plan.json', 'private/host-bootstrap.json', 'sdk-route-summary.json'}
    if not receipt.startswith('present'):
        assert row['capture_receipt_error'] == ('missing_capture_receipt' if receipt == 'missing'
                                                else 'invalid_capture_receipt')
        assert row['raw_outcome']['capture_error_type'] is None
    else:
        assert row['capture_receipt_error'] is None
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


def inspected(key, mode='late_sdk_only'):
    return dict(exit=mode, run_id=key, fingerprint='original', evidence={'plan.json': 'fixed'},
                closed=100, restart_only=False,
                shutdown={'sdk_delay_ticks': 12, 'shutdown_status': 'abnormal_exit'})


def complete(**changes):
    return dict(reason=None, exit='late_sdk_only', source_initial_prefix_complete=True,
                data_intact=True, input_sha256={'plan.json': 'fixed'}) | changes


@pytest.mark.parametrize('profile', ['rc58', offline.preparation.NEXT_BATTLE_PROFILE])
def test_full_run_qualified_independently_of_any_successor(tmp_path, monkeypatch, profile):
    key = str(uuid4())
    monkeypatch.setattr(offline, 'check_saved_run', lambda *args: complete())
    monkeypatch.setattr(offline.exits, 'inspect', lambda *args: inspected(key))
    monkeypatch.setattr(offline.exits, 'next_attempt', lambda *args: pytest.fail('unexpected restart gate'))
    row = offline.evaluate_attempt({'run_id': key}, tmp_path, tmp_path, tmp_path, profile)
    assert row['accepted'] and row['status'] == 'sdk_shutdown_warning'
    assert row['lossless_exit_verified'] is False
    result = offline.aggregate([row])
    assert result['exit_code'] == 0 and result['warnings'] == [row['exit_decision']]
    warning = result['warnings'][0]
    assert warning['shutdown'] == inspected(key)['shutdown']
    assert not any(warning[name] for name in ('restart_verified', 'normal_terminal_pass', 'lossless_exit_verified'))


def test_changed_seal_and_valid_negative_control_never_pass(tmp_path, monkeypatch):
    key = str(uuid4())
    monkeypatch.setattr(offline, 'check_saved_run', lambda *args: complete())
    monkeypatch.setattr(offline.exits, 'inspect', lambda *args: inspected(key))
    record = tmp_path / 'seal.json'
    save(record, {})

    def changed(*args):
        record.write_text('changed', encoding='utf-8')
        return {}

    monkeypatch.setattr(offline.exits, 'read', changed)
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
    payload = probe_fixture(offline.preparation.RC58_CANDIDATE, tmp_path, monkeypatch)
    if 'dll' in change:
        payload['dll_sha256'] = change['dll']
    source = SimpleNamespace(
        terminal=change.get('terminal', True), partial_reasons=change.get('partial_reasons', []),
        first_mark={'frame': 0, 'game_time': 0, 'sequence': 0},
        initial_prefix_evidence={'verified': False},
        manifest={'head': offline.data.HEAD, 'source_authenticity_verified': False, 'observed_probe_sources': [payload]})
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
    bound_receipts(tmp_path, key, forced=True)
    if wrong_identity:
        sdk = offline.exits.read(tmp_path / 'sdk-route-summary.json')
        sdk['run_id'] = str(uuid4())
        save(tmp_path / 'sdk-route-summary.json', sdk)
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
            record['data']['probe_source'] = probe_fixture(offline.preparation.RC58_CANDIDATE, run, monkeypatch)
    write_records(capture, records)
    summary = json.loads((capture / 'summary.json').read_text())
    summary['head'] = offline.data.HEAD
    save(capture / 'summary.json', summary)
    # The certified first round is the positive control. Adding the second
    # round retains physical frame 0 but has no source inception certificate.
    sessions = [SESSION] if certified_only else [SESSION, SECOND_SESSION]
    binding = bound_receipts(run, key, runtime_ready=True)
    save(run / 'coexistence-result.json', {
        **binding, 'arkpie_ready': {},
        'rounds': [dict(round=index, native_session=session) for index, session in enumerate(sessions, 1)],
    })
    save(capture / 'READY.json', {})
    mode = 'clean' if exit_state == 'clean' else 'late_sdk_only'
    monkeypatch.setattr(offline.exits, 'classify_tree', lambda *args: mode)
    monkeypatch.setattr(offline.exits, 'check_profile', lambda *args: None)
    monkeypatch.setattr(offline.exits, 'verify_execution', lambda *args: None)
    rounds = [dict(round=index, damage=153, terminal_ack=True) for index in (1, 2)]
    monkeypatch.setattr(offline.data, 'audit', lambda *args, **kwargs: {
        'scope': 'controlled_audit', 'rounds': rounds, 'digests': {
            'coexistence/capture/' + name: offline.exits.sha(capture / name)
            for name in ('capture.jsonl', 'summary.json')},
    })
    proof = inspected(key, mode)
    proof['evidence']['plan.json'] = offline.exits.sha(run / 'plan.json')
    monkeypatch.setattr(offline.exits, 'inspect', lambda *args: proof)
    seal = tmp_path / 'seal.json'
    save(seal, dict(run_id=key, fingerprint='original', verified_utc='2026-01-01T00:00:01Z'))
    spec = dict(run_id=key)
    if exit_state == 'sealed':
        spec['record'] = str(seal)
    row = offline.evaluate_attempt(spec, tmp_path, tmp_path, tmp_path)
    assert row['accepted'] is certified_only
    assert row['data_intact'] is certified_only
    assert row['rounds'] == rounds  # Keep hit reconciliation even on a coverage refusal.
    if certified_only:
        assert row['status'] == ('clean' if exit_state == 'clean' else 'sdk_shutdown_warning')
        assert ('seal_sha256' in row) is (exit_state == 'sealed')
    else:
        assert 'exit_decision' not in row and offline.aggregate([row])['warnings'] == []
    # A separate failure of the guarded source must not leak preliminary ACKs.
    with monkeypatch.context() as patch:
        def refused(*args):
            raise offline.data.Refused('guarded_source_rejected')
        patch.setattr(offline, 'guarded_sources', refused)
        bad = offline.evaluate_attempt(spec, tmp_path, tmp_path, tmp_path)
        assert bad['reason'] == 'guarded_source_rejected'
        assert not bad.get('data_audit_intact') and 'rounds' not in bad
        assert 'coexistence/capture/capture.jsonl' in bad['input_sha256']
    assert row['guarded_sources'][-1]['first_mark']['frame'] == 0
    assert row['guarded_sources'][-1]['source_initial_prefix_verified'] is certified_only
    if not certified_only:
        assert row['reason'] == 'source_initial_prefix_unverified'
        assert offline.aggregate([row])['exit_code'] == 1


@pytest.mark.parametrize('deadline', [False, True])
@pytest.mark.parametrize('receipt, broken, reason', [
    (receipt, broken, reason) for broken, reason in [
    ('none', None), ('sdk_birth', 'wrong_execution'), ('sdk_pid', 'wrong_execution'),
    ('sdk_plan', 'evidence_binding'), ('host_sdk', 'evidence_binding'),
    ('capture_birth', 'wrong_execution'), ('capture_plan', 'evidence_binding'),
    ('capture_run', 'wrong_run_identity'),
    ] for receipt in ('missing', 'present')
    if receipt == 'present' or not broken.startswith('capture_')])
def test_startup_classification_requires_bound_process_and_evidence(
        tmp_path, deadline, receipt, broken, reason):
    key = str(uuid4())
    run = tmp_path / ('host-direct-normal-' + key)
    controller = bound_receipts(run, key, forced=True, deadline=deadline)
    sdk = offline.exits.read(run / 'sdk-route-summary.json')
    host = offline.exits.read(run / 'private/host-bootstrap.json')
    if broken in ('sdk_birth', 'sdk_pid'):
        sdk['root']['birth_filetime' if broken == 'sdk_birth' else 'pid'] += 1
    elif broken == 'sdk_plan':
        sdk['plan_sha256'] = '0' * 64
    save(run / 'sdk-route-summary.json', sdk)
    host['sdk_route_summary_sha256'] = offline.exits.sha(run / 'sdk-route-summary.json')
    if broken == 'host_sdk':
        host['sdk_route_summary_sha256'] = '0' * 64
    save(run / 'private/host-bootstrap.json', host)
    if broken == 'capture_birth':
        controller['root']['birth_filetime'] += 1
    elif broken == 'capture_plan':
        controller['plan_sha256'] = '0' * 64
    elif broken == 'capture_run':
        controller['run_id'] = str(uuid4())
    if receipt == 'present':
        save(run / 'coexistence-result.json', controller)
    row = offline.evaluate_attempt({'run_id': key}, tmp_path, tmp_path, tmp_path)
    assert row['reason'] == (reason or ('startup_timeout' if deadline else 'unclean_game'))
    assert not row['accepted']
    assert row['raw_outcome']['forced_root_termination'] is True
    assert row['raw_outcome']['root_exit_code'] == '0x00000001'
    assert len(row['input_sha256']) == (4 if receipt == 'present' else 3)


@pytest.mark.parametrize('deadline', [False, True])
@pytest.mark.parametrize('identity, valid', [
    ({'pid': 41, 'birth_filetime': 1234567}, True),
    ({'pid': 41, 'birth_filetime': '1234567'}, True),
    ({'pid': 41, 'created': '1234567'}, True),
    ({'pid': 1, 'birth_filetime': 1}, True),
    ({'pid': 2**32 - 1, 'birth_filetime': 2**64 - 1}, True),
    ({'pid': 2**32 - 1, 'birth_filetime': str(2**64 - 1)}, True),
    ({'pid': 2**32 - 1, 'created': str(2**64 - 1)}, True),
    ({'pid': 2**32, 'birth_filetime': 1234567}, False),
    ({'pid': 41, 'birth_filetime': 2**64}, False),
    ({'pid': 41, 'birth_filetime': str(2**64)}, False),
    ({'pid': 41, 'created': str(2**64)}, False),
    ({'pid': 41, 'birth_filetime': '9' * 5000}, False),
    ({'pid': 41, 'created': '0' * 5000 + '1234567'}, True),
    ({'pid': 41}, False),
    ({'pid': 41, 'birth_filetime': None}, False),
    *[({'pid': 41, 'birth_filetime': value}, False)
      for value in (0, '0', -1, '-1', True, 1234567.0, '1.234567e6', '', 'invalid')],
    *[({'pid': value, 'birth_filetime': 1234567}, False) for value in (None, 0, -1, True, '41', 41.0)],
    ({'birth_filetime': 1234567}, False),
])
def test_startup_requires_valid_identity_even_when_both_receipts_agree(tmp_path, deadline, identity, valid):
    key = str(uuid4())
    run = tmp_path / ('host-direct-normal-' + key)
    bound_receipts(run, key, forced=True, deadline=deadline)
    sdk = offline.exits.read(run / 'sdk-route-summary.json')
    host = offline.exits.read(run / 'private/host-bootstrap.json')
    sdk['root'] = deepcopy(identity)
    host['root'] = {**identity, 'exit_code_hex': '0x00000001'}
    save(run / 'sdk-route-summary.json', sdk)
    host['sdk_route_summary_sha256'] = offline.exits.sha(run / 'sdk-route-summary.json')
    save(run / 'private/host-bootstrap.json', host)
    row = offline.evaluate_attempt({'run_id': key}, tmp_path, tmp_path, tmp_path)
    assert row['reason'] == (('startup_timeout' if deadline else 'unclean_game') if valid else 'wrong_execution')
    assert not row['accepted']
    assert row['capture_receipt_error'] == 'missing_capture_receipt'
    assert row['raw_outcome']['forced_root_termination'] is True
    assert row['raw_outcome']['root_exit_code'] == '0x00000001'
    assert row['input_sha256'] == {name: offline.exits.sha(run / name) for name in (
        'plan.json', 'private/host-bootstrap.json', 'sdk-route-summary.json')}


@pytest.mark.parametrize('deadline', [False, True])
@pytest.mark.parametrize('record_birth', ['birth_filetime', 'created'])
@pytest.mark.parametrize('sdk_birth, host_birth', [(None, None), (0, 0), ('1234567', 1234567),
                                                 (1234567, '1234567'), ('1234568', 1234567)])
def test_startup_birth_representations_are_validated_on_both_sides(
        tmp_path, deadline, record_birth, sdk_birth, host_birth):
    key = str(uuid4())
    run = tmp_path / ('host-direct-normal-' + key)
    bound_receipts(run, key, forced=True, deadline=deadline)
    sdk = offline.exits.read(run / 'sdk-route-summary.json')
    host = offline.exits.read(run / 'private/host-bootstrap.json')
    sdk['root'] = {'pid': 41}
    if sdk_birth is not None:
        sdk['root'][record_birth] = sdk_birth
    host['root']['birth_filetime'] = host_birth
    save(run / 'sdk-route-summary.json', sdk)
    host['sdk_route_summary_sha256'] = offline.exits.sha(run / 'sdk-route-summary.json')
    save(run / 'private/host-bootstrap.json', host)
    row = offline.evaluate_attempt({'run_id': key}, tmp_path, tmp_path, tmp_path)
    valid_match = sdk_birth in ('1234567', 1234567)
    assert row['reason'] == (('startup_timeout' if deadline else 'unclean_game')
                             if valid_match else 'wrong_execution')
    assert row['raw_outcome']['root_exit_code'] == '0x00000001'
    assert len(row['input_sha256']) == 3


@pytest.mark.parametrize('deadline', [False, True])
@pytest.mark.parametrize('owner', ['sdk', 'host', 'capture'])
@pytest.mark.parametrize('extra_field', ['birth_filetime', 'created'])
@pytest.mark.parametrize('extra_birth, valid', [
    (1234567, True), ('0001234567', True), ('0' * 5000 + '1234567', True),
    (1234568, False), ('1234568', False),
    (None, False), (0, False), ('0', False), (-1, False), ('-1', False),
    (True, False), (1234567.0, False), ('1.234567e6', False), ('1234567\n', False),
    (2**64, False), (str(2**64), False), ('9' * 5000, False),
], ids=['equal', 'padded', 'long-padded', 'different-int', 'different-string',
        'null', 'zero-int', 'zero-string', 'negative-int', 'negative-string',
        'bool', 'float', 'exponent', 'newline', 'overflow-int', 'overflow-string', 'huge'])
def test_all_supplied_birth_fields_must_be_valid_and_agree(
        tmp_path, deadline, owner, extra_field, extra_birth, valid):
    key = str(uuid4())
    run = tmp_path / ('host-direct-normal-' + key)
    controller = bound_receipts(run, key, forced=True, deadline=deadline)
    sdk = offline.exits.read(run / 'sdk-route-summary.json')
    host = offline.exits.read(run / 'private/host-bootstrap.json')
    receipt = {'sdk': sdk, 'host': host, 'capture': controller}[owner]
    primary_field = 'created' if extra_field == 'birth_filetime' else 'birth_filetime'
    receipt['root'] = {**receipt['root'], primary_field: 1234567, extra_field: extra_birth}
    save(run / 'sdk-route-summary.json', sdk)
    host['sdk_route_summary_sha256'] = offline.exits.sha(run / 'sdk-route-summary.json')
    save(run / 'private/host-bootstrap.json', host)
    save(run / 'coexistence-result.json', controller)
    before = {path.name: path.read_bytes() for path in run.rglob('*.json')}
    row = offline.evaluate_attempt({'run_id': key}, tmp_path, tmp_path, tmp_path)
    reason = 'startup_timeout' if deadline else 'unclean_game'
    if not valid and owner != 'capture':
        reason = 'wrong_execution'
    assert row['reason'] == reason and not row['accepted']
    assert row['capture_receipt_error'] == (
        'invalid_capture_receipt' if not valid and owner == 'capture' else None)
    assert row['raw_outcome']['forced_root_termination'] is True
    assert row['raw_outcome']['root_exit_code'] == '0x00000001'
    assert row['raw_outcome']['sdk_error_type'] == ('OperationCancelledError' if deadline else None)
    assert row['input_sha256'] == {name: offline.exits.sha(run / name) for name in (
        'plan.json', 'sdk-route-summary.json', 'private/host-bootstrap.json', 'coexistence-result.json')}
    result = offline.aggregate([row])
    assert result['exit_code'] == 1
    assert result['first_failure'] == {'run_id': key, 'reason': reason}
    assert result['whole_ticket_acceptance'] is False
    assert {path.name: path.read_bytes() for path in run.rglob('*.json')} == before


@pytest.mark.parametrize('broken', ['none', 'session', 'generation', 'mark', 'digest', 'producer'])
def test_retained_producer_origin_is_bound_to_first_guarded_mark(tmp_path, monkeypatch, broken):
    from test_native_battle_start_prefix import acquired

    sample, drain, mark, _, _, _ = acquired()
    # rc.58's first physical read may be late even with a proven empty prefix.
    mark['sequence'] = 0
    drain.update(native_battle_start_events=[], native_battle_start_read_through=0)
    original = deepcopy((sample, drain, mark))
    records, sources, hits = [], {}, []
    for index in (1, 2):
        current_sample, current_drain, current_mark = deepcopy(original)
        session = sample['native_session'] if index == 1 else 'second'
        for part in (current_sample, current_drain, current_mark):
            part['native_session'] = session
        if index == 2:
            for part in (current_sample, current_mark):
                part.update(frame=0, game_time=0)
            current_mark['sequence'] = 5
            for name in list(current_drain):
                if name.startswith('native_battle_start_'):
                    del current_drain[name]
            current_mark.pop('initial_boundary')
        entry = dict(generation=index, sample=current_sample,
                     events=dict(after=current_mark, drain=current_drain))
        sources[session] = SimpleNamespace(
            first_mark=deepcopy(current_mark), terminal=True, partial_reasons=['late_or_nonzero_baseline'],
            initial_prefix_evidence={'verified': False, 'reason': 'no_audited_prefix_for_first_accepted_mark'})
        hits.append(dict(round=index, native_session=session))
        records.append(dict(kind='lifecycle_observation', data=entry))
    first = records[0]['data']
    if broken == 'session':
        first['events']['drain']['native_session'] = 'different'
    elif broken == 'generation':
        first['generation'] = 2
    elif broken == 'mark':
        first['events']['after']['sequence'] = 1
    elif broken == 'producer':
        first['events']['drain']['native_battle_start_events_complete'] = False
    capture = tmp_path / 'coexistence/capture'
    capture.mkdir(parents=True)
    journal = capture / 'capture.jsonl'
    journal.write_text('\n'.join(map(json.dumps, records)) + '\n', encoding='utf-8')
    payload = probe_fixture(offline.preparation.RC58_CANDIDATE, tmp_path, monkeypatch)
    for source in sources.values():
        source.manifest = dict(
            head=offline.data.HEAD, journal_sha256='0' * 64 if broken == 'digest' else offline.exits.sha(journal),
            source_authenticity_verified=False, observed_probe_sources=[payload])
    monkeypatch.setattr(offline, 'read_capture', lambda *args, native_session: sources[native_session])
    if broken != 'none':
        with pytest.raises(offline.FILE_ERRORS):
            offline.guarded_sources(tmp_path, dict(rounds=hits))
        return
    guards = offline.guarded_sources(tmp_path, dict(rounds=hits))
    first, second = guards
    assert first['source_start_verified'] is True
    assert first['source_initial_prefix_verified'] is False  # Keep the original audit diagnostic.
    assert first['initial_prefix_evidence']['reason'] == 'no_audited_prefix_for_first_accepted_mark'
    proof = first['producer_start_evidence']
    assert proof['verified'] is True
    assert proof['boundary']['frame'] == proof['boundary']['sequence'] == 0
    assert proof['prefix_event_count'] == 0
    assert proof['journal_sha256'] == offline.exits.sha(journal)
    assert second['first_mark']['frame'] == 0 and second['first_mark']['sequence'] == 5
    assert second['producer_start_evidence']['verified'] is False
    assert second['source_start_verified'] is False
    monkeypatch.setattr(offline, 'check_saved_run', lambda *args: dict(
        reason=None, source_initial_prefix_complete=all(row['source_start_verified'] for row in guards),
        guarded_sources=guards, rounds=[dict(damage=153)] * 2))
    monkeypatch.setattr(offline, 'evaluate_exit', lambda *args: dict(
        status='sdk_shutdown_warning', accepted=True))
    row = offline.evaluate_attempt({'run_id': str(uuid4())}, tmp_path, tmp_path, tmp_path)
    assert row['reason'] == 'source_initial_prefix_unverified' and not row['accepted']
    assert row['rounds'] == [dict(damage=153)] * 2
    assert 'exit_assessment' not in row and not offline.aggregate([row])['warnings']


NEW_PROFILE = offline.preparation.NEXT_BATTLE_PROFILE
NEW_BUILD = offline.preparation.NEXT_BATTLE_CANDIDATE


@pytest.mark.parametrize('name', ['rc56', '', None, 'unlisted', {}, True])
def test_only_reviewed_sk5_names_can_select_a_build(name):
    with pytest.raises(ValueError):
        offline.preparation.sk5_candidate(name)


def test_request_does_not_infer_new_identity_from_the_version_or_directory(tmp_path, monkeypatch):
    key = str(uuid4())
    run = tmp_path / 'runs' / ('host-direct-normal-' + key)
    bound_receipts(run, key, forced=True, deadline=True)
    request = tmp_path / 'request.json'
    spec = dict(schema=1, runs=str(run.parent), services=str(run.parent), attempts=[dict(run_id=key)],
                profile=NEW_PROFILE)
    save(request, spec)

    def forbidden(*args, **kw):
        raise AssertionError('A candidate must use its own checked preparation')

    monkeypatch.setattr(offline.preparation, 'prepare', forbidden)
    assert offline.run(request, tmp_path / 'out', inputs=run.parent) == 1
    result = json.loads((tmp_path / 'out' / 'result.json').read_text())
    assert result['reason'] == 'explicit_prepared_candidate_required'
    assert not result['whole_ticket_acceptance']


@pytest.mark.parametrize('wrong', [True, False])
def test_new_build_retains_timeout_without_certifying_wrong_package(tmp_path, wrong):
    key = str(uuid4())
    run = tmp_path / ('host-direct-normal-' + key)
    bound_receipts(run, key, forced=True, deadline=True)
    save(run / 'plan.json', dict(run_id=key, coexistence=dict(
        candidate_sha256=offline.data.CANDIDATE if wrong else NEW_BUILD['sha256'])))
    sdk = run / 'sdk-route-summary.json'
    save(sdk, offline.exits.read(sdk) | dict(plan_sha256=offline.exits.sha(run / 'plan.json')))
    host = run / 'private/host-bootstrap.json'
    save(host, offline.exits.read(host) | dict(sdk_route_summary_sha256=offline.exits.sha(sdk)))
    row = offline.evaluate_attempt(dict(run_id=key), tmp_path, tmp_path, tmp_path, NEW_PROFILE)
    assert not row['accepted'] and row['raw_outcome']['deadline_fired'] is True
    assert row['reason'] == ('wrong_record_candidate' if wrong else 'startup_timeout')


@pytest.mark.parametrize('defect', ['extra', 'changed', 'missing', 'wrong_root'])
def test_retained_package_is_equal_to_the_prepared_package(tmp_path, defect):
    folder = tmp_path / 'coexistence/candidate/ArkDPS'
    exe = folder / 'python/python.exe'
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b'fixture only')
    cfg = dict(python=str(exe))
    inventory = {'python/python.exe': offline.exits.sha(exe)}
    offline.verify_retained_package(tmp_path, cfg, inventory)
    if defect == 'extra':
        (folder / 'unlisted').write_bytes(b'extra')
    if defect == 'changed':
        exe.write_bytes(b'other')
    if defect == 'missing':
        exe.unlink()
    if defect == 'wrong_root':
        cfg.update(python=str(tmp_path / 'python.exe'))
    with pytest.raises(offline.exits.Refusal, match='retained_'):
        offline.verify_retained_package(tmp_path, cfg, inventory)


def test_build_is_checked_in_both_ready_and_journal():
    from test_sdk_exit_policy import execution
    from test_bound_battle_audit import terminal_journal
    co, root = execution()
    with pytest.raises(offline.exits.Refusal, match='wrong_ready_identity'):
        offline.exits.verify_execution(co, root, NEW_PROFILE)
    co['arkpie_ready']['head'] = NEW_BUILD['head']
    offline.exits.verify_execution(co, root, NEW_PROFILE)
    with pytest.raises(offline.exits.Refusal, match='wrong_ready_identity'):
        offline.exits.verify_execution(co, root)
    case = terminal_journal(3, tail=True, next_prefix=True)
    with pytest.raises(offline.data.Refused, match='capture_boundary'):
        offline.data.check_stream(*case, profile=NEW_PROFILE)
    case[0] = case[0].replace(offline.data.HEAD.encode(), NEW_BUILD['head'].encode())
    case[1]['arkpie_ready']['head'] = case[3]['head'] = NEW_BUILD['head']
    with pytest.raises(offline.data.Refused, match='wrong_production_payload'):
        offline.data.check_stream(*case, profile=NEW_PROFILE)
    old_probe = case[6]
    old_source = json.dumps(old_probe).encode()
    case[6] = probe_fixture(NEW_BUILD)
    new_source = json.dumps(case[6]).encode()
    assert len(old_source) == len(new_source) and case[0].count(old_source) == 1
    case[0] = case[0].replace(old_source, new_source)
    with pytest.raises(offline.data.Refused, match='invalid_native_preparation'):
        offline.data.check_stream(*case, profile=NEW_PROFILE)
    for field in ('submitted_sha256', 'dll_sha256'):
        old_digest = old_probe[field].encode()
        assert case[0].count(old_digest) == 1
        case[0] = case[0].replace(old_digest, case[6][field].encode())
    rows = offline.data.check_stream(*case, profile=NEW_PROFILE)
    assert rows[1]['retained_source_prefix']['version'] == 2
    assert all(row['terminal_ack'] for row in rows)
    with pytest.raises(offline.data.Refused, match='capture_boundary'):
        offline.data.check_stream(*case)


@pytest.mark.parametrize('profile', ['rc58', NEW_PROFILE])
@pytest.mark.parametrize('conflict', ['adapter_sha256', 'assembled_sha256', 'submitted_sha256',
                                     'manifest', 'bytes', 'missing', 'matched_replacement', 'none'])
def test_guarded_probe_identity(tmp_path, monkeypatch, profile, conflict):
    pin = offline.preparation.sk5_candidate(profile)
    other = NEW_BUILD if profile == 'rc58' else offline.preparation.RC58_CANDIDATE
    payload = probe_fixture(pin, tmp_path, monkeypatch)
    package = tmp_path / 'coexistence/candidate/ArkDPS'
    manifest = package / 'metadata/release.json'
    script = package / 'collector/event_probe_native_pc.js'
    if conflict == 'manifest':
        manifest.write_bytes(manifest.read_bytes() + b' ')
    elif conflict == 'bytes':
        script.write_bytes(script.read_bytes().replace(b'\r\n', b'\n'))
    elif conflict == 'missing':
        script.unlink()
    elif conflict == 'matched_replacement':
        # Even a self-consistent replacement script, manifest entry and receipt must fail.
        script.write_bytes(script.read_bytes().replace(pin['head'].encode(), other['head'].encode()))
        alternate = probe_fixture(other)
        manifest.write_bytes(manifest.read_bytes().replace(payload['adapter_sha256'].encode(),
                                                          alternate['adapter_sha256'].encode()))
        payload = dict(alternate, dll_sha256=payload['dll_sha256'])
    elif conflict != 'none':
        payload[conflict] = probe_fixture(other)[conflict]
    source = SimpleNamespace(
        terminal=True, partial_reasons=[], first_mark=dict(frame=0, game_time=0, sequence=0),
        initial_prefix_evidence={'verified': False},
        manifest=dict(head=pin['head'], source_authenticity_verified=False, observed_probe_sources=[payload]))
    monkeypatch.setattr(offline, 'read_capture', lambda *args, **kwargs: source)
    monkeypatch.setattr(offline, 'producer_start_evidence', lambda *args: {'verified': True})
    control = {'rounds': [dict(native_session='x', round=1)]}
    if conflict == 'none':
        assert offline.guarded_sources(tmp_path, control, profile)[0]['source_start_verified']
    else:
        with pytest.raises((offline.exits.Refusal, offline.data.Refused), match='wrong_production_payload'):
            offline.guarded_sources(tmp_path, control, profile)


@pytest.mark.parametrize('correct_head,correct_dll', [(True, False), (False, True), (True, True)])
def test_retained_source_must_use_new_build_and_member(monkeypatch, tmp_path, correct_head, correct_dll):
    old = offline.preparation.RC58_CANDIDATE
    dll = (NEW_BUILD if correct_dll else old)['members_sha256'][offline.PRODUCTION_DLL]
    payload = probe_fixture(NEW_BUILD, tmp_path, monkeypatch)
    payload['dll_sha256'] = dll
    source = SimpleNamespace(
        terminal=True, partial_reasons=[], first_mark=dict(frame=0, game_time=0, sequence=0),
        initial_prefix_evidence={'verified': False},
        manifest={'head': (NEW_BUILD if correct_head else old)['head'], 'source_authenticity_verified': False,
                  'observed_probe_sources': [payload]})
    monkeypatch.setattr(offline, 'read_capture', lambda *args, **kwargs: source)
    monkeypatch.setattr(offline, 'producer_start_evidence', lambda *args: {'verified': True})
    control = {'rounds': [dict(native_session='x', round=1)]}
    if correct_head and correct_dll:
        assert offline.guarded_sources(tmp_path, control, NEW_PROFILE)[0]['source_start_verified']
    else:
        with pytest.raises(offline.exits.Refusal, match='wrong_production_payload'):
            offline.guarded_sources(tmp_path, control, NEW_PROFILE)


@pytest.mark.parametrize('change, reason', [
    ({'evidence': {'plan.json': 'replaced'}}, 'evidence_changed'),
    ({'exit': 'clean'}, 'evidence_changed'),
    ({'run_id': 'different'}, 'evidence_changed'),
    ({'restart_only': True}, 'other_exit_error'),
])
def test_warning_cannot_mix_proof_scopes(tmp_path, monkeypatch, change, reason):
    key = str(uuid4())
    monkeypatch.setattr(offline, 'check_saved_run', lambda *args: complete())
    monkeypatch.setattr(offline.exits, 'inspect', lambda *args: inspected(key) | change)
    row = offline.evaluate_attempt(dict(run_id=key), tmp_path, tmp_path, tmp_path, NEW_PROFILE)
    assert row['reason'] == reason and not row['accepted']
    receipt = offline.aggregate([row])
    assert receipt['exit_code'] == 1 and receipt['warnings'] == []


@pytest.mark.parametrize('warn', [True, False])
@pytest.mark.parametrize('defect', ['none', 'missing', 'skip', 'overlap', 'reuse', 'changed',
                                    'reorder', 'failure', 'configuration', 'tie'])
def test_retained_order_checks_all_reservations_and_distinct_executions(tmp_path, monkeypatch, defect, warn):
    rows, proofs = [], {}
    for n in (1, 2, 3):
        key = str(uuid4())
        directory = tmp_path / ('host-direct-normal-' + key)
        save(directory / 'attempt.json', dict(run_id=key, reserved_utc=f'2026-01-01T00:00:0{n}Z'))
        ticks = offline.exits.read_attempt(directory)[0]
        proofs[key] = dict(run_id=key, reserved=ticks, birth=ticks+1, closed=ticks+2,
                           service=str(n), profile=dict(fixture='db-local-id', candidate_sha256=NEW_BUILD['sha256']),
                           fingerprint=str(n), exit='clean')
        rows.append(dict(run_id=key, fingerprint=str(n), accepted=True, status='clean'))
    second = proofs[rows[1]['run_id']]
    if warn:
        key = rows[1]['run_id']
        second.update(inspected(key), closed=second['closed'])
        monkeypatch.setattr(offline, 'check_saved_run', lambda *args: complete())
        monkeypatch.setattr(offline.exits, 'inspect', lambda *args: second)
        rows[1] = offline.evaluate_attempt(dict(run_id=key), tmp_path, tmp_path, tmp_path, NEW_PROFILE)
    if defect in ('skip', 'tie'):
        extra = str(uuid4())
        suffix = '1.5' if defect == 'skip' else '2'
        save(tmp_path / ('host-direct-normal-' + extra) / 'attempt.json',
             dict(run_id=extra, reserved_utc=f'2026-01-01T00:00:0{suffix}Z'))
    if defect == 'missing':
        rows.pop()
    if defect == 'overlap':
        second.update(closed=proofs[rows[-1]['run_id']]['birth'])
    if defect == 'reuse':
        second.update(service='1')
    if defect == 'changed':
        second.update(fingerprint='changed')
    if defect == 'configuration':
        second['profile'].update(candidate_sha256='other')
    if defect == 'reorder':
        rows.reverse()
    if defect == 'failure':
        rows[1].update(accepted=False, status='fail', reason='startup_timeout')
    monkeypatch.setattr(offline.exits, 'inspect', lambda runs, services, key, profile: proofs[key])
    result = offline.retained_triplet(tmp_path, tmp_path, rows, NEW_PROFILE)
    assert result['verified'] is (defect == 'none')
    if warn and defect == 'none':
        rows[1]['lossless_exit_verified'] = True
        assert not offline.retained_triplet(tmp_path, tmp_path, rows, NEW_PROFILE)['verified']
    assert not offline.aggregate(rows)['consecutive_three_runs_verified']
    assert not offline.aggregate(rows)['whole_ticket_acceptance']



def test_unknown_candidate_name_cannot_be_ignored(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    request = tmp_path / 'request.json'
    save(request, dict(schema=1, runs=str(source), services=str(source), attempts=[dict(run_id=str(uuid4()))],
                       profile='not-a-build'))

    def forbidden(*args, **kw):
        raise AssertionError('Unknown profile reached the historical reader')

    monkeypatch.setattr(offline, 'verify_preparation', forbidden)
    assert offline.run(request, tmp_path / 'out', prepared=source) == 1
    result = offline.exits.read(tmp_path / 'out/result.json')
    assert result['attempts'] == [] and not result['whole_ticket_acceptance']


def test_candidate_has_no_sdk_restart_scope(tmp_path):
    with pytest.raises(offline.exits.Refusal, match='restart_exception_not_applicable'):
        offline.exits.inspect(tmp_path, tmp_path, str(uuid4()), NEW_PROFILE, restart_only=True)


def test_negative_copies_keep_original_path_but_verify_only_their_own_files(tmp_path):
    source, copied = tmp_path / 'source', tmp_path / 'copy'
    part = Path('coexistence/candidate/ArkDPS/python/python.exe')
    for root in (source, copied):
        (root / part).parent.mkdir(parents=True)
        (root / part).write_bytes(b'fixture only')
    cfg = dict(python=str(source / part))
    inventory = {'python/python.exe': offline.exits.sha(source / part)}
    assert offline.verify_retained_package(copied, cfg, inventory, source) == 1
    with pytest.raises(offline.exits.Refusal, match='wrong_retained_package'):
        offline.verify_retained_package(copied, dict(python=str(copied / part)), inventory, source)
    (copied / part).write_bytes(b'changed copy')
    with pytest.raises(offline.exits.Refusal, match='retained_payload_changed'):
        offline.verify_retained_package(copied, cfg, inventory, source)


def test_absent_candidate_still_records_original_timeout(tmp_path):
    key = str(uuid4())
    bound_receipts(tmp_path / ('host-direct-normal-' + key), key, forced=True, deadline=True)
    row = offline.evaluate_attempt(dict(run_id=key), tmp_path, tmp_path, tmp_path, NEW_PROFILE)
    assert row['reason'] == 'missing_record_candidate' and row['raw_outcome']['deadline_fired'] is True
    assert not row['accepted'] and 'rounds' not in row


@pytest.mark.parametrize('fired,limit,elapsed,error,reason', [
    (False, 60, 23500, None, 'unclean_game'),
    (False, 20, 20001, None, 'unclean_game'),
    (True, 20, 20016, 'OperationCancelledError', 'startup_timeout'),
    (True, 8, 8016, 'OperationCancelledError', 'startup_timeout'),
    (False, 20, 210, 'OperationCancelledError', 'unclean_game'),
    (True, 20, 20000, None, 'startup_timeout'),
    (True, True, -1, None, 'startup_timeout'),
    (True, 'PRIVATE TOKEN', 1.5, None, 'startup_timeout'),
    (True, None, False, None, 'startup_timeout'),
])
def test_tool_deadline_and_game_lifetime_are_separate(tmp_path, fired, limit, elapsed, error, reason):
    key = str(uuid4())
    folder = tmp_path / ('host-direct-normal-' + key)
    bound_receipts(folder, key, forced=True, deadline=fired)
    sdk, host = folder / 'sdk-route-summary.json', folder / 'private/host-bootstrap.json'
    state = offline.exits.read(sdk)
    state['observer_start_timing'].update(limit_s=limit, elapsed_ms=elapsed, private='PRIVATE TOKEN')
    state['first_error'] = None if not error else dict(type=error)
    state.update(stage='ordinary_loader_authenticate_create_script_load_armed',
                 sdk_script_stage='session.create_script')
    save(sdk, state)
    proc = offline.exits.read(host)
    proc['root']['exit_filetime'] = proc['root']['birth_filetime'] + 110_000 * 10000
    save(host, proc | dict(sdk_route_summary_sha256=offline.exits.sha(sdk)))
    row = offline.evaluate_attempt(dict(run_id=key), tmp_path, tmp_path, tmp_path)
    assert row['reason'] == reason and not row['accepted']
    assert row['raw_outcome']['game_lifetime_ms'] == 110_000
    assert row['raw_outcome']['observer_wait'] == {
        'timer_fired': fired, 'operation_cancelled': error == 'OperationCancelledError',
        'limit_s': limit if type(limit) is int and limit > 0 else None,
        'elapsed_ms': elapsed if type(elapsed) is int and elapsed >= 0 else None,
    }
    assert 'PRIVATE TOKEN' not in json.dumps(row)


@pytest.mark.parametrize('stage,script_stage,error,fired,elapsed,cancelled', [
    ('ordinary_loader_authenticate_create_script_load_armed', 'session.create_script',
     'OperationCancelledError', True, 20016, True),
    ('ordinary_loader_authenticate_create_script_load_armed', 'script.load',
     'OperationCancelledError', False, 210, True),
    ('ordinary_loader_authenticate_create_script_load_armed', 'watcher_armed_wait',
     'OperationCancelledError', False, 79, False),
    ('await_target_modules_ready', 'watcher_armed_wait',
     'OperationCancelledError', False, 79, False),
    ('observe_covered_sdk_and_version_returns', 'watcher_armed_wait',
     'OperationCancelledError', False, 79, False),
    (None, None, 'OperationCancelledError', True, 20016, None),
    (None, 'session.create_script', 'OperationCancelledError', False, 79, None),
    ('ordinary_loader_authenticate_create_script_load_armed', None,
     'OperationCancelledError', True, 20016, None),
    ('unknown', 'session.create_script', 'OperationCancelledError', True, 20016, None),
    ('ordinary_loader_authenticate_create_script_load_armed', 'unknown',
     'OperationCancelledError', True, 20016, None),
    ('observe_covered_sdk_and_version_returns', 'session.create_script',
     'OperationCancelledError', False, 79, None),
    (None, None, 'RuntimeError', False, 79, False),
    (None, None, None, False, 79, False),
])
def test_wait_cancellation_is_attributed_to_its_recorded_stage(
        tmp_path, stage, script_stage, error, fired, elapsed, cancelled):
    key = str(uuid4())
    folder = tmp_path / ('host-direct-normal-' + key)
    bound_receipts(folder, key, forced=True, deadline=fired)
    sdk, host = folder / 'sdk-route-summary.json', folder / 'private/host-bootstrap.json'
    state = offline.exits.read(sdk)
    state['observer_start_timing'].update(limit_s=20, elapsed_ms=elapsed)
    state['first_error'] = dict(type=error, detail='PRIVATE TOKEN') if error else None
    state.update({name: value for name, value in (
        ('stage', stage), ('sdk_script_stage', script_stage)) if value is not None})
    save(sdk, state)
    save(host, offline.exits.read(host) | dict(sdk_route_summary_sha256=offline.exits.sha(sdk)))
    before = {path: path.read_bytes() for path in folder.rglob('*') if path.is_file()}

    row = offline.evaluate_attempt(dict(run_id=key), tmp_path, tmp_path, tmp_path)

    assert row['raw_outcome']['observer_wait'] == {
        'timer_fired': fired, 'operation_cancelled': cancelled, 'limit_s': 20, 'elapsed_ms': elapsed,
    }
    assert row['raw_outcome']['sdk_error_type'] == error
    assert row['reason'] == ('startup_timeout' if fired else 'unclean_game')
    assert not row['accepted']
    assert {path: path.read_bytes() for path in before} == before
    assert 'PRIVATE TOKEN' not in json.dumps(row)


def test_unbound_receipts_do_not_report_stage_or_duration(tmp_path):
    key = str(uuid4())
    folder = tmp_path / ('host-direct-normal-' + key)
    bound_receipts(folder, key, forced=True, deadline=True)
    host = folder / 'private/host-bootstrap.json'
    save(host, offline.exits.read(host) | dict(sdk_route_summary_sha256='0' * 64))
    row = offline.evaluate_attempt(dict(run_id=key), tmp_path, tmp_path, tmp_path)
    assert row['reason'] == 'evidence_binding'
    assert 'game_lifetime_ms' not in row['raw_outcome']
    assert 'observer_wait' not in row['raw_outcome']


def framework_log(case):
    seed = 'timeline seed observed=123 requested=20261203 applied=20261203 locked=0'
    locked = 'timeline seed observed=20261203 requested=-1 applied=-1 locked=1'
    leave = '已离开本地战斗，返回 home'
    prefix = '[2026-12-15 05:55:42.958][PID 2][1] BetterBattle: '
    messages = [LOADED, seed, leave, locked]
    second = messages.copy()
    if case in ('requested', 'applied'):
        second[1] = seed.replace(case + '=20261203', case + '=20261204')
    elif case == 'file':
        second[0] = LOADED.replace('scenario.json', 'other.json')
    elif case == 'locked_only':
        del second[1]
    elif case == 'duplicate':
        second.insert(1, seed)
    elif case == 'outside':
        second[1], second[2] = leave, seed
    elif case == 'both_first':
        messages.insert(1, second.pop(1))
    lines = [prefix + message for message in messages + second]
    if case == 'pid':
        lines[5] = lines[5].replace('PID 2', 'PID 20')
    return '\n'.join(lines)


def save_audit_run(tmp_path, monkeypatch, args, *, capture_start=None, pin=offline.preparation.RC58_CANDIDATE,
                   ready_ns=6_000_000_000, seed_case=None, alter_replay=None, full_replay=False):
    import os
    raw, controller, root, summary, histories, timeline, _, exit_ns = args
    key = str(uuid4())
    frozen = Path(offline.data.__file__).parent / 'scenarios/ark39-sk5.json'
    scenario = frozen.read_bytes().replace(b'\r\n', b'\n')
    assert offline.data.digest(scenario) == offline.data.SCENARIO
    if seed_case == 'scenario':
        scenario = scenario.replace(b'20261203', b'20261204')
        monkeypatch.setattr(offline.data, 'SCENARIO', offline.data.digest(scenario))
    scenario_sha = offline.data.digest(scenario)
    probe_fixture(pin, tmp_path, monkeypatch)
    root.update(in_copy=True, exit_code_hex='0x00000000',
                exit_filetime=offline.data.EPOCH + exit_ns // 100)
    plan = dict(run_id=key, coexistence=dict(variant='minimal', scenario_sha256=scenario_sha,
                candidate_sha256=pin['sha256'], framework_sha256=offline.data.FRAMEWORK))
    if controller.get('framework_load_order') == 'after-arkpie':
        plan['coexistence'].update(framework_phase='after-arkpie', preload_order='native-first')
    else:
        plan['coexistence'].update(framework_phase='with-client', preload_order='concurrent')
    save(tmp_path / 'plan.json', plan)
    plan_sha = offline.exits.sha(tmp_path / 'plan.json')
    sdk = dict(run_id=key, root=root, plan_sha256=plan_sha, runtime_ready=True)
    save(tmp_path / 'sdk-route-summary.json', sdk)
    save(tmp_path / 'private/host-bootstrap.json', dict(run_id=key, root=root, processes=[],
        forced_root_termination=False, coexistence_controller_exit=0,
        sdk_route_summary_sha256=offline.exits.sha(tmp_path / 'sdk-route-summary.json')))
    ready = controller['arkpie_ready']
    if capture_start is not None:
        ready['started_at'] = capture_start
    controller.update(run_id=key, root=root, plan_sha256=plan_sha, variant='minimal', error=None,
                      capture_thread_stopped=True, capture_errors=[], sandbox_leave_observed=True,
                      framework_loader=dict(success=True), arkpie_ready=ready)
    save(tmp_path / 'coexistence-result.json', controller)
    capture = tmp_path / 'coexistence/capture'
    save(capture / 'READY.json', ready)
    (capture / 'capture.jsonl').write_bytes(raw)
    summary.update(pid=root['pid'], started_at=ready['started_at'], error=None)
    save(capture / 'summary.json', summary)
    recorded = json.loads(scenario)
    timeline.update(stage_code='SK-5', source='replay', source_file='scenario.json',
                    meta=deepcopy(recorded['meta']), nodes=deepcopy(recorded['tree']['nodes']), operation_count=2)
    if alter_replay:
        alter_replay(recorded, timeline)
    save(capture / 'first-timeline.json', timeline)
    save(capture / 'first-operations.json', recorded)
    scenario_file = tmp_path / 'coexistence/framework/scenario.json'
    scenario_file.parent.mkdir(parents=True)
    scenario_file.write_bytes(scenario)
    logs = scenario_file.parent / 'logs'
    logs.mkdir()
    (logs / 'ArkFramework.log').write_text(framework_log(seed_case), encoding='utf-8')
    for battle, history in histories.items():
        save(tmp_path / offline.data.HISTORY / (offline.data.digest(battle.encode()) + '.json'), history)
    for path in tmp_path.rglob('*'):
        if path.is_file():
            stamp = ready_ns if path.name == 'READY.json' else exit_ns - 1_000_000_000
            os.utime(path, ns=(stamp, stamp))
    # Isolate the shared data audit from separately covered runtime and source policy.
    monkeypatch.setattr(offline.exits, 'classify_tree', lambda *args: 'clean')
    monkeypatch.setattr(offline.exits, 'check_profile', lambda *args: {})
    monkeypatch.setattr(offline.exits, 'verify_execution', lambda *args: None)
    monkeypatch.setattr(offline, 'guarded_sources', lambda *args: [dict(source_start_verified=True)])
    if not full_replay:
        # Compact two-battle records isolate the SK-5 checks. They omit the
        # full production lifecycle tested by test_production_replay_checks_full_records.
        def check_replay_input(journal):
            assert journal == raw
        monkeypatch.setattr(offline.data, 'check_production_replay', check_replay_input)
    return key


def test_production_replay_required_before_sdk_warning(tmp_path, monkeypatch):
    # Passing the targeted checks alone cannot certify a partial journal.
    args = fixture(native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'journal_replay_mismatch',
                         args[1]['rounds'][0]['started_ns'], full_replay=True)


@pytest.mark.parametrize('capture_start,journal_start,valid', [
    (2, 2, True), (2.0, 2, True), (4, 2, False),
    (1.9999999, 1.9999999, True), (2.0000001, 2.0000001, False), (4, 4, False),
])
def test_saved_run_checks_the_journal_even_when_ready_and_summary_agree(
        tmp_path, monkeypatch, capture_start, journal_start, valid):
    def alter(kind, data):
        if kind == 'metadata':
            data['started_at'] = journal_start

    key = save_audit_run(tmp_path, monkeypatch, fixture(alter), capture_start=capture_start)

    row = offline.check_saved_run(tmp_path, key, tmp_path)

    assert bool(row.get('data_intact')) is valid
    assert bool(row.get('data_audit_intact')) is valid
    assert bool(row.get('source_initial_prefix_complete')) is valid
    if valid:
        assert row['reason'] is None and len(row['rounds']) == 2
    else:
        assert row['reason'] == 'capture_start_mismatch' and 'rounds' not in row


@pytest.mark.parametrize('native_first', [True, False], ids=['native_first', 'concurrent'])
@pytest.mark.parametrize('field,value', PREPARATION_CASES)
def test_bootstrap_preparation_gates_sdk_warning(tmp_path, monkeypatch, native_first, field, value):
    args = startup_fixture('preparation', field, value, native_first=native_first)
    check_native_warning(tmp_path, monkeypatch, args, 'invalid_native_preparation', 6_000_000_000)


@pytest.mark.parametrize('native_first', [True, False], ids=['native_first', 'concurrent'])
@pytest.mark.parametrize('case,reason', [
    ('ready', None), ('equal', None),
    ('connected_only', 'missing_native_readiness'), ('observer_only', 'missing_native_readiness'),
    ('missing_observer', 'missing_native_readiness'), ('missing_bootstrap', 'missing_native_readiness'),
    ('wrong_source', 'wrong_production_payload'), ('wrong_dll', 'wrong_production_payload'),
    ('observer_failed', 'invalid_observer_ready'), ('failed', 'invalid_native_bootstrap'),
    ('cancelled', 'invalid_native_bootstrap'), ('not_ready', 'invalid_native_bootstrap'),
    ('no_observers', 'invalid_native_bootstrap'), ('missing_lease', 'invalid_native_bootstrap'),
    ('observer_error', 'journal_error'), ('native_pc_bootstrap_error', 'journal_error'),
    ('observer_cleanup_error', 'journal_error'),
    ('observer_ready', 'duplicate_journal_marker'), ('native_pc_bootstrap', 'duplicate_journal_marker'),
    ('no_preparation', 'invalid_native_preparation'), ('null_preparation', 'invalid_native_preparation'),
    ('bad_preparation', 'invalid_native_preparation'),
    ('not_resident', 'invalid_native_bootstrap'), ('dead_thread', 'invalid_native_bootstrap'),
    ('pending_loader', 'invalid_native_bootstrap'), ('failed_recovery', 'invalid_native_bootstrap'),
    ('inactive', 'invalid_native_bootstrap'), ('code', 'invalid_native_bootstrap'),
    ('late_watch', 'invalid_native_bootstrap'), ('unarmed', 'invalid_native_bootstrap'),
    ('no_material', 'invalid_native_bootstrap'), ('no_watch', 'invalid_native_bootstrap'),
    ('mitigation', 'invalid_observer_ready'), ('skill', 'invalid_observer_ready'),
    ('terminal_error', 'invalid_observer_ready'),
    ('out_of_order', 'missing_native_readiness'), ('early_ready', 'ready_before_capture'),
    ('error', 'invalid_native_bootstrap'), ('foreign_provider', 'invalid_native_bootstrap'),
    ('wrong_pid', 'invalid_native_bootstrap'), ('wrong_birth', 'invalid_native_bootstrap'),
    ('float_birth', 'invalid_native_bootstrap'), ('wrong_build', 'wrong_source_build'),
    ('connected_pid', 'wrong_ready_identity'), ('ready_pid', 'wrong_ready_identity'),
    ('ready_late', 'ready_after_command'), ('late_100ns', 'capture_after_command'),
    ('late_200ns', 'capture_after_command'),
])
def test_frozen_readiness_gates_sdk_warning(tmp_path, monkeypatch, native_first, case, reason):
    def alter(kind, data):
        if kind == 'connected' and case == 'connected_pid':
            data['pid'] += 1
        if kind == 'observer_ready':
            data['probe_source'].update({'wrong_source': dict(provider='other'),
                                         'wrong_dll': dict(dll_sha256='0' * 64)}.get(case, {}))
            data.update({'observer_failed': dict(enemy_entry_ready=False), 'skill': dict(skill_ready=False),
                         'mitigation': dict(mitigation_ready=False),
                         'terminal_error': dict(terminal_error='failed')}.get(case, {}))
        if kind == 'native_pc_bootstrap':
            data.update({'failed': dict(status='failed'), 'error': dict(error='failure'),
                         'cancelled': dict(cancelled=True), 'not_ready': dict(ready_generation=0),
                         'no_observers': dict(active_observers=0),
                         'inactive': dict(active_observers=True), 'code': dict(code='failure'),
                         'late_watch': dict(armed_filetime=data['lease']['created']), 'unarmed': dict(armed_filetime=0),
                         'no_material': dict(material_generation=0), 'no_watch': dict(watch_generation=False),
                         'not_resident': dict(expected_resident=False), 'dead_thread': dict(thread_alive=False),
                         'pending_loader': dict(pending_loader=True), 'failed_recovery': dict(recovery='cleanup'),
                         'null_preparation': dict(preparation=None), 'bad_preparation': dict(preparation=[]),
                         'foreign_provider': dict(provider='other')}.get(case, {}))
            if case == 'no_preparation':
                del data['preparation']
            lease = data['lease']
            lease.update({'wrong_pid': dict(pid=3), 'wrong_birth': dict(created=lease['created'] + 1),
                          'float_birth': dict(created=float(lease['created'])),
                          'wrong_build': dict(source_build='other')}.get(case, {}))
            if case == 'missing_lease':
                del data['lease']

    wall = {'equal': '1797285513.8331511', 'late_100ns': '1797285513.8331512',
            'late_200ns': '1797285513.8331513'}.get(case)
    args = fixture(alter, native_first=native_first, pin=NEW_BUILD, epoch=1797285503, bootstrap_wall=wall)
    raw, controller = args[:2]
    first = controller['rounds'][0]
    first['started_ns'] = 1797285513833151100
    lines = raw.splitlines(keepends=True)
    if case in ('connected_only', 'observer_only'):
        first['boundary']['offset'] = sum(map(len, lines[:2 if case == 'connected_only' else 3]))
    if case == 'ready_pid':
        controller['arkpie_ready']['pid'] += 1
    if case in ('missing_observer', 'missing_bootstrap'):
        marker = b'observer_ready' if case == 'missing_observer' else b'native_pc_bootstrap'
        args[0] = raw.replace(marker, b'x' * len(marker), 1)
    if case == 'out_of_order':
        lines[2] = lines[2].replace(b'observer_ready', b'native_pc_bootstrap')
        lines[3] = lines[3].replace(b'native_pc_bootstrap', b'observer_ready')
        args[0] = b''.join(lines)
    if case in ('observer_ready', 'native_pc_bootstrap', 'observer_error', 'native_pc_bootstrap_error',
                'observer_cleanup_error'):
        # A second marker after the frozen prefix must not rescue or contradict the first.
        lines.insert(-1, lines[-1].replace(b'stopped', case.encode()))
        args[0] = b''.join(lines)

    ready_ns = first['started_ns'] + (100 if case == 'ready_late' else 0)
    if case == 'early_ready':
        ready_ns = args[3]['started_at'] * 10**9 - 100
    if not native_first and case in ('early_ready', 'ready_late'):
        # Only native-first pins READY.json's filesystem time.
        reason = None
    check_native_warning(tmp_path, monkeypatch, args, reason, ready_ns)


@pytest.mark.parametrize('case,reason', [
    ('original', None), ('equal', None), ('zero', 'controller_boundary'),
    ('before_publication', 'controller_boundary'), ('inside_line', 'controller_boundary'),
    ('foreign_scope', 'controller_boundary'),
    ('includes_read', 'stale_first_read'), ('includes_equal_read', 'stale_first_read'),
    ('early_read', 'stale_first_read'), ('late_100ns', 'capture_after_command'),
])
def test_second_replay_boundary_gates_sdk_warning(tmp_path, monkeypatch, case, reason):
    from test_sk5_data_audit import second_replay_fixture

    args = second_replay_fixture(case, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('native_first', [True, False], ids=['native_first', 'concurrent'])
@pytest.mark.parametrize('init_ready,reason', [
    ({'pid': 2}, None), ({'pid': 3}, 'wrong_ready_identity'), ({}, 'wrong_ready_identity'),
    ({'pid': 2.0}, 'wrong_ready_identity'), ({'pid': '2'}, 'wrong_ready_identity'),
    ({'pid': True}, 'wrong_ready_identity'),
])
def test_game_init_pid_gates_sdk_warning(tmp_path, monkeypatch, native_first, init_ready, reason):
    args = fixture(native_first=native_first, pin=NEW_BUILD, init_ready=init_ready)
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case,reason', OBSERVATION_CASES)
def test_observation_binding_gates_sdk_warning(tmp_path, monkeypatch, generation, case, reason):
    args = observation_fixture(generation, case, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,case,reason', READ_IDENTITY_CASES)
def test_read_identity_gates_sdk_warning(tmp_path, monkeypatch, generation, delay, case, reason):
    args = read_identity_fixture(generation, delay, case, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,case', READ_PAIR_CASES)
def test_physical_read_pair_gates_sdk_warning(tmp_path, monkeypatch, generation, delay, case):
    args = read_pair_fixture(generation, delay, case, native_first=True)
    reason = 'invalid_first_read' if delay == 1 else 'invalid_sample_read'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,path,value,reason', OWNER_CASES)
def test_physical_owner_gates_sdk_warning(tmp_path, monkeypatch, generation, delay, path, value, reason):
    args = owner_fixture(generation, delay, path, value, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation,delay', [(1, 2), (2, 2), (2, 5)])
@pytest.mark.parametrize('path,value', SETTLEMENT_CASES)
def test_hit_settlement_gates_sdk_warning(tmp_path, monkeypatch, generation, delay, path, value):
    args = settlement_fixture(generation, delay, path, value, native_first=True)
    reason = 'published_damage' if path == ('mitigation_before',) else 'damage_not_reconciled'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation,delay,side,fault', CHECKPOINT_CASES)
def test_checkpoint_order_gates_sdk_warning(tmp_path, monkeypatch, generation, delay, side, fault):
    args = checkpoint_fixture(generation, delay, side, fault, native_first=True)
    reason = 'invalid_first_read' if delay == 1 else 'invalid_sample_read'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,side,case', REQUEST_CASES)
def test_physical_request_gates_sdk_warning(tmp_path, monkeypatch, generation, delay, side, case):
    args = request_fixture(generation, delay, side, case, native_first=True)
    reason = 'invalid_first_read' if delay == 1 else 'invalid_sample_read'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case,reason', REFRESH_CASES)
def test_terminal_refresh_binding_gates_sdk_warning(tmp_path, monkeypatch, generation, case, reason):
    args = terminal_refresh_fixture(generation, case, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case', HIT_CASES)
def test_first_hit_binding_gates_sdk_warning(tmp_path, monkeypatch, generation, case):
    args = first_hit_fixture(generation, case, native_first=True)
    reason = None if case == 'valid' else 'first_hit_proof'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,reason', [(2, 'published_damage'), ('archive', 'archive_damage')])
@pytest.mark.parametrize('field,value', ROW_CASES)
def test_damage_projection_gates_sdk_warning(tmp_path, monkeypatch, generation, delay, reason, field, value):
    args = publication_fixture(delay, field, value, generation=generation, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('delay,field,value', QUALITY_CASES)
def test_drain_quality_gates_sdk_warning(tmp_path, monkeypatch, generation, delay, field, value):
    args = quality_fixture(generation, delay, field, value, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'event_diagnostic', args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('field,value', CONNECTION_CASES)
def test_connection_diagnostics_gate_sdk_warning(tmp_path, monkeypatch, field, value):
    args = connection_case(field, value, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'invalid_connection_diagnostics', 6_000_000_000)


@pytest.mark.parametrize('field', list(probe_fixture(NEW_BUILD)))
@pytest.mark.parametrize('missing', [True, False])
def test_probe_identity_gates_sdk_warning(tmp_path, monkeypatch, field, missing):
    def alter(kind, data):
        if kind == 'observer_ready':
            source = data['probe_source']
            if missing:
                del source[field]
            else:
                value = source[field]
                if type(value) is bool:
                    source[field] = int(value)
                elif type(value) is int:
                    source[field] = float(value)
                else:
                    source[field] = ('0' if value[0] != '0' else '1') + value[1:]
    check_native_warning(tmp_path, monkeypatch, fixture(alter, native_first=True),
                         'wrong_production_payload', 6_000_000_000)


@pytest.mark.parametrize('source,field,value', CAPTURE_CASES + OBSERVER_CASES)
def test_capture_configuration_and_observer_quality_gate_sdk_warning(tmp_path, monkeypatch, source, field, value):
    args = startup_fixture(source, field, value)
    reason = 'invalid_observer_ready' if source == 'observer_ready' else 'capture_boundary'
    if source == 'summary' and field in ('event_observation', 'native_pc_event_backend'):
        reason = 'production_capture'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('side', ['before', 'after'])
@pytest.mark.parametrize('delay,field,value', MARK_QUALITY_CASES)
def test_physical_mark_quality_gates_sdk_warning(tmp_path, monkeypatch, generation, side, delay, field, value):
    args = owner_fixture(generation, delay, ('events', side, field), value, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'event_diagnostic', args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('delay', [2, 6], ids=['first', 'refresh'])
@pytest.mark.parametrize('field,value', DAMAGE_CASES)
def test_published_settlement_gates_sdk_warning(tmp_path, monkeypatch, delay, field, value):
    args = publication_fixture(delay, field, value, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'published_damage', args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('case', SUMMARY_CASES)
def test_lifecycle_summary_binding_gates_sdk_warning(tmp_path, monkeypatch, case):
    args = summary_fixture(case, native_first=True)
    reason = 'duplicate_journal_marker' if case == 'duplicate' else 'lifecycle_summary'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case', SEED_CASES)
def test_replay_seed_binding_gates_sdk_warning(tmp_path, monkeypatch, generation, case):
    args = seed_fixture(generation, case, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'replay_seed', args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('case', ['valid', 'scenario', 'file', 'requested', 'applied', 'pid',
                                  'locked_only', 'duplicate', 'outside', 'both_first'])
def test_replay_seed_binding_requires_framework_application(tmp_path, monkeypatch, case):
    args = fixture(native_first=True)
    reason = None if case == 'valid' else 'replay_seed'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'], seed_case=case)


@pytest.mark.parametrize('delay,case,reason', PROJECTION_CASES)
def test_publication_projection_gates_sdk_warning(tmp_path, monkeypatch, delay, case, reason):
    args = projection_fixture(delay, case, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('field,value', LEAVE_CASES)
def test_retained_leave_snapshot_gates_sdk_warning(tmp_path, monkeypatch, generation, field, value):
    args = leave_fixture(generation, field, value, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'exit_snapshot', args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('case', LIFECYCLE_CASES)
def test_publication_lifecycle_gates_sdk_warning(tmp_path, monkeypatch, generation, case):
    args = lifecycle_fixture(generation, case, native_first=True)
    reason = None if case in ('pending', 'finished') else 'publication_lifecycle'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('generation', [1, 2])
@pytest.mark.parametrize('status,field,value', PROGRESS_CASES)
def test_replay_progress_gates_sdk_warning(tmp_path, monkeypatch, generation, status, field, value):
    args = progress_fixture(generation, status, field, value, native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'replay_progress', args[1]['rounds'][0]['started_ns'])


@pytest.mark.parametrize('document', ['operations', 'timeline', 'both'])
@pytest.mark.parametrize('field,value', [
    ('id', 'other'), ('skill_index', 1), ('level', 80), ('skill_level', 9), ('evolve', 1),
    ('potential', 4), ('trust', 99), ('module_id', 'changed'), ('module_level', False),
    ('module_level', None), ('squad', []), ('squad', None),
])
def test_replay_squad_gates_sdk_warning(tmp_path, monkeypatch, document, field, value):
    def alter(recorded, timeline):
        for name, obj in [('operations', recorded), ('timeline', timeline)]:
            if document in (name, 'both'):
                start = obj['meta']['start']
                target = start if field == 'squad' else start['squad'][0]
                if value is None:
                    del target[field]
                else:
                    target[field] = value

    args = fixture(native_first=True)
    check_native_warning(tmp_path, monkeypatch, args, 'replay_squad', args[1]['rounds'][0]['started_ns'],
                         alter_replay=alter)


@pytest.mark.parametrize('case', ['valid', 'deploy', 'withdraw', 'extra', 'count', 'stage'])
def test_replay_plan_gates_sdk_warning(tmp_path, monkeypatch, case):
    def alter(recorded, timeline):
        if case == 'deploy':
            timeline['nodes'][0]['operations']['487'][0][3] = [3, 5]
        elif case == 'withdraw':
            del recorded['tree']['nodes'][0]['operations']['2243']
        elif case == 'extra':
            recorded['tree']['nodes'].append(dict(operations={}))
        elif case == 'count':
            timeline['operation_count'] = 1
        elif case == 'stage':
            recorded['meta']['stage_id'] = 'other'

    args = fixture(native_first=True)
    reason = None if case == 'valid' else 'deployment_plan'
    check_native_warning(tmp_path, monkeypatch, args, reason, args[1]['rounds'][0]['started_ns'],
                         alter_replay=alter)


def check_native_warning(tmp_path, monkeypatch, args, reason, ready_ns, *, seed_case=None, alter_replay=None,
                         full_replay=False):
    run = tmp_path / 'run'
    key = save_audit_run(run, monkeypatch, args, pin=NEW_BUILD, ready_ns=ready_ns,
                         seed_case=seed_case, alter_replay=alter_replay, full_replay=full_replay)
    monkeypatch.setattr(offline.exits, 'attempt_path', lambda *args: run)
    monkeypatch.setattr(offline.exits, 'classify_tree', lambda *args: 'late_sdk_only')
    monkeypatch.setattr(offline.exits, 'check_profile', lambda *args: dict(controller='unused', timed_files={}))
    monkeypatch.setattr(offline.exits, 'check_timed_receipt', lambda *args: None)
    monkeypatch.setattr(offline, 'verify_retained_package', lambda *args: 1)
    proof = inspected(key)
    proof['evidence']['plan.json'] = offline.exits.sha(run / 'plan.json')
    monkeypatch.setattr(offline.exits, 'inspect', lambda *args: proof)
    row = offline.evaluate_attempt(dict(run_id=key), tmp_path, tmp_path, tmp_path, NEW_PROFILE)
    result = offline.aggregate([row])
    assert row['reason'] == reason
    if reason is None:
        assert row['data_intact'] and result['exit_code'] == 0 and len(result['warnings']) == 1
        assert len(row['rounds']) == 2
    else:
        assert result['exit_code'] == 1 and result['warnings'] == []
        assert not row.get('data_intact') and not row.get('data_audit_intact')
        assert 'rounds' not in row and 'exit_decision' not in row
