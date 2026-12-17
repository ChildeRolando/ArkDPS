from copy import deepcopy
import json
import subprocess
import sys

import pytest

from acceptance.local_runtime.audit_startup_receipts import (
    audit_residual, audit_run, compare_runs, relative_hashes, sha256,
)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf8')


def receipts(tmp_path):
    root = tmp_path / 'private-run'
    code = root / 'collector/demo.py'
    code.parent.mkdir(parents=True)
    code.write_text('pass\n', encoding='utf8')
    binding = root / 'private-inputs/binding.json'
    write(binding, {'policy': {'routes': [{'original': 'https://official.invalid/config',
                                          'local': 'http://127.0.0.1:12345/config'}]}})
    plan = {'run_id': 'run-a', 'observer_sha256': '1'*64, 'native_sha256': '2'*64,
            'files': {'GameAssembly.dll': '3'*64}, 'sdk_route': {
                'bundle_files': {'collector\\demo.py': sha256(code), 'private-inputs/binding.json': sha256(binding)},
                'binding_file': 'private-inputs/binding.json',
                'script_sha256': '4'*64, 'python_files': {'private-python': '5'*64}}}
    write(root / 'plan.json', plan)
    owner = {'run_id': 'run-a', 'root': {'pid': 10, 'birth_filetime': 100_000}}
    write(root / 'private/host-process-check.json', owner)
    sdk = {'run_id': 'run-a', 'plan_sha256': sha256(root / 'plan.json'),
           'root': {'pid': 10, 'created': '100000'},
           'host_process_check_sha256': sha256(root / 'private/host-process-check.json'),
           'runtime_ready': False, 'password': 'do-not-export-account'}
    write(root / 'sdk-route-summary.json', sdk)
    host = {'run_id': 'run-a', 'root': {'pid': 10, 'birth_filetime': 100_000, 'exit_filetime': 200_000,
            'birth_utc': '2026-12-12T12:00:00.1234567Z', 'exit_utc': '2026-12-12T12:00:00.1334567Z',
            'exit_code_hex': '0x00000001'}, 'root_only_stop': 'exit_confirmed',
            'forced_root_termination': True, 'processes': [],
            'process_start_coverage': {'complete': True, 'active_processes': 0}}
    write(root / 'private/host-bootstrap.json', host)
    service = {'localarknights_commit': 'source', 'upstream_jar_sha256': 'a'*64,
            'service_target': 'http://127.0.0.1:12345',
            'loopback_jar_sha256': 'b'*64, 'service': {'created_utc': '2026-12-12T11:59:59Z'},
            'cleanup_confirmed': True, 'owned_process_exit_codes': {'service': 1, 'database': 0},
            'owned_listeners_after_exit': {'service': [], 'database': []}, 'service_healthy': True,
            'protocol_fixture': {'pass': True}, 'advertised_windows_client': '2.8.01',
            'advertised_windows_resources': 'resources', 'served_resource_manifest_sha256': 'c'*64,
            'secret': 'do-not-export-service'}
    service_file = tmp_path / 'service.json'
    write(service_file, service)
    return root, sha256(root / 'plan.json'), service_file


def audit_cli(manifest, output):
    return subprocess.run(
        [sys.executable, '-B', '-m', 'acceptance.local_runtime.audit_startup_receipts',
         '--manifest', manifest, '--output', output],
        capture_output=True, timeout=30,
    )


@pytest.fixture
def startup_manifest(tmp_path):
    root, digest, service = receipts(tmp_path)
    manifest = tmp_path / 'manifest.json'
    write(manifest, {'reference_run': 'run-a', 'runs': [
        {'root': str(root), 'plan_sha256': digest, 'service_receipt': str(service)}]})
    return manifest


def test_cli_writes_new_summary_only_after_validation(tmp_path, startup_manifest):
    output = tmp_path / 'summary.json'
    result = audit_cli(startup_manifest, output)
    assert result.returncode == 0, result.stderr
    summary = json.loads(output.read_text(encoding='utf-8'))
    assert summary['runs'][0]['run_id'] == 'run-a'
    assert summary['go_configurations'] == []

    manifest = json.loads(startup_manifest.read_text(encoding='utf-8'))
    manifest['reference_run'] = 'missing'
    write(startup_manifest, manifest)
    invalid = tmp_path / 'invalid.json'
    result = audit_cli(startup_manifest, invalid)
    assert result.returncode != 0 and b'reference_missing' in result.stderr
    assert not invalid.exists()


@pytest.mark.parametrize('target', ['manifest.json', 'service.json', 'host-link.json', 'previous.json'])
def test_cli_rejects_existing_output_and_preserves_receipts(tmp_path, startup_manifest, target):
    host = tmp_path / 'private-run/private/host-bootstrap.json'
    output = tmp_path / target
    if target == 'host-link.json':
        output.hardlink_to(host)
    elif target == 'previous.json':
        write(output, {'previous': True})
    before = {p: p.read_bytes() for p in (startup_manifest, tmp_path / 'service.json', host, output)}

    result = audit_cli(startup_manifest, output)
    assert all(p.read_bytes() == original for p, original in before.items())
    assert result.returncode != 0
    assert b'--output already exists' in result.stderr

    retry = audit_cli(startup_manifest, tmp_path / 'retry.json')
    assert retry.returncode == 0, retry.stderr


def test_windows_bundle_slashes_do_not_silently_produce_empty_code_comparison():
    assert relative_hashes({'collector\\demo.py': '1'*64}) == {'collector/demo.py': '1'*64}
    with pytest.raises(ValueError, match='duplicate_bundle_path'):
        relative_hashes({'collector\\demo.py': '1'*64, 'collector/demo.py': '2'*64})
    with pytest.raises(ValueError, match='bundle_path_invalid'):
        relative_hashes({'../demo.py': '1'*64})


def test_resource_reclamation_never_infers_normal_exit_and_only_allowlisted_data_leaves(tmp_path):
    args = receipts(tmp_path)
    row = audit_run(*args)
    report = compare_runs([row], 'run-a')
    public = report['runs'][0]
    assert public['active_processes'] == 0
    assert public['root_exit_confirmed'] is True
    assert public['forced_root_termination'] is True
    assert public['root_exit_code_hex'] == '0x00000001'
    assert public['service_age_at_root_ms'] == pytest.approx(1123.456)
    assert public['service_exit_codes']['service'] == 1
    assert public['normal_exit_inferred_from_zero_active'] is False
    assert public['same_as_reference']['collector_code'] is True
    assert 'do-not-export' not in json.dumps(report)
    assert 'private-python' not in json.dumps(report)
    assert report['go_configurations'] == []


@pytest.mark.parametrize('mutation,reason', [
    ('owner_birth', 'owner_identity_mismatch'), ('sdk_birth', 'process_identity_mismatch'),
    ('code_changed', 'frozen_code_hash_mismatch'), ('plan_changed', 'plan_hash_mismatch'),
    ('wrong_service', 'service_binding_mismatch'), ('binding_changed', 'binding_hash_mismatch'),
])
def test_mixed_or_modified_frozen_receipts_are_rejected(tmp_path, mutation, reason):
    root, digest, service = receipts(tmp_path)
    if mutation == 'owner_birth':
        path = root / 'private/host-process-check.json'
        write(path, {'run_id': 'run-a', 'root': {'pid': 10, 'birth_filetime': 999}})
        sdk_path = root / 'sdk-route-summary.json'
        sdk = json.loads(sdk_path.read_text())
        sdk['host_process_check_sha256'] = sha256(path)
        write(sdk_path, sdk)
    elif mutation == 'sdk_birth':
        path = root / 'sdk-route-summary.json'
        sdk = json.loads(path.read_text()); sdk['root']['created'] = '999'; write(path, sdk)
    elif mutation == 'code_changed':
        (root / 'collector/demo.py').write_text('changed\n')
    elif mutation == 'wrong_service':
        row = json.loads(service.read_text()); row['service_target'] = 'http://127.0.0.1:54321'; write(service, row)
    elif mutation == 'binding_changed':
        write(root / 'private-inputs/binding.json', {})
    else:
        write(root / 'plan.json', {})
    with pytest.raises(ValueError, match=reason):
        audit_run(root, digest, service)


def test_comparison_detects_code_changes_and_recorded_process_overlap(tmp_path):
    row = audit_run(*receipts(tmp_path))
    changed = deepcopy(row)
    changed['run_id'] = 'run-b'
    changed['_fingerprints']['collector_code']['collector/demo.py'] = 'f'*64
    changed['_lifetime'] = (150_000, 250_000)
    report = compare_runs([row, changed], 'run-a')
    assert report['runs'][1]['same_as_reference']['collector_code'] is False
    assert report['runs'][1]['changed_collector_files'] == ['collector/demo.py']
    assert report['overlapping_recorded_process_trees'] == [['run-a', 'run-b']]
    row['_fingerprints']['collector_code'] = {}
    with pytest.raises(ValueError, match='frozen_code_missing'):
        compare_runs([row], 'run-a')


@pytest.mark.parametrize('wrong_root,reason', [
    ('coexistence', 'coexistence_process_mismatch'), ('framework', 'framework_process_mismatch'),
])
def test_framework_or_capture_from_another_process_is_rejected(tmp_path, wrong_root, reason):
    root, digest, service = receipts(tmp_path)
    co = {'run_id': 'run-a', 'plan_sha256': digest, 'root': {'pid': 10, 'birth_filetime': 100_000},
          'framework_loader': {'pid': 10, 'creation_time': 100_000, 'success': True, 'phase': 4}}
    if wrong_root == 'coexistence':
        co['root']['birth_filetime'] = 999
    else:
        co['framework_loader']['creation_time'] = 999
    write(root / 'coexistence-result.json', co)
    with pytest.raises(ValueError, match=reason):
        audit_run(root, digest, service)


def test_known_residual_is_not_hidden_by_zero_active_counts_in_other_runs(tmp_path):
    row = audit_run(*receipts(tmp_path))
    owner = tmp_path / 'old-owner.json'; cleanup = tmp_path / 'cleanup.json'; verified = tmp_path / 'verified.json'
    write(owner, {'run_id': 'old', 'root': {'pid': 1}, 'processes': [
        {'pid': 2, 'parent_pid': 1, 'birth_filetime': 1, 'birth_utc': '1601-01-01T00:00:00.0000001Z'}]})
    write(cleanup, {'owner': 1, 'child': 2, 'birth': '1', 'verified': True, 'pathVerified': True,
        'confirmed': True, 'outcome': 'gone', 'started': '2026-12-12T15:31:03.8231994Z', 'ended': '2026-12-12T15:31:06Z'})
    write(verified, {'process_count': 0, 'listener_count': 0, 'netstat_match_count': 0, 'observed': '2026-12-12T15:31:35Z'})
    residual = audit_residual(owner, cleanup, verified)
    assert residual['_present_through'] % 10 == 4
    report = compare_runs([row], 'run-a', [residual])
    assert report['runs'][0]['active_processes'] == 0
    assert report['runs'][0]['known_residual_at_root_birth'] == [2]
    assert report['overlapping_recorded_process_trees'] == []
    alternate = json.loads(cleanup.read_text())
    alternate['started'] = '2026-12-12T23:31:03.8231994+08:00'
    write(cleanup, alternate)
    assert audit_residual(owner, cleanup, verified)['_present_through'] == residual['_present_through']
    changed = json.loads(cleanup.read_text()); changed['birth'] = '99'; write(cleanup, changed)
    with pytest.raises(ValueError, match='residual_identity_mismatch'):
        audit_residual(owner, cleanup, verified)
