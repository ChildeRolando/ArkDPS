"""Read-only comparison of existing private Windows startup receipts.

No process, network or service actions. Output is an allowlist of lifecycle facts
and fingerprint comparisons; it neither implements the host verdict nor grants GO.
The authoritative abnormal-exit repair belongs to ARK-39 / PR #107.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urlsplit


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha256(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            value.update(block)
    return value.hexdigest()


def read(path):
    require(path.stat().st_size <= 16 << 20, 'receipt_size_limit')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def relative_hashes(rows):
    """Windows plans contain both slash styles. Never compare empty subsets."""
    require(isinstance(rows, dict), 'hash_map_required')
    result = {}
    for name, digest in rows.items():
        require(isinstance(name, str), 'bundle_path_invalid')
        path = PurePosixPath(name.replace('\\', '/'))
        require(path.parts and not path.is_absolute() and '..' not in path.parts
                and all(':' not in part for part in path.parts), 'bundle_path_invalid')
        key = path.as_posix().casefold()
        require(key not in result, 'duplicate_bundle_path')
        require(isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest), 'digest_invalid')
        result[key] = digest
    return result


def _utc(value):
    # .NET emits seven fraction digits; Python 3.10 accepts at most six here.
    # This service-age comparison has microsecond precision; process intervals
    # below retain the original integer FILETIME values.
    normalized = re.sub(r'(\.[0-9]{6})[0-9]+(?=[+-][0-9]{2}:[0-9]{2}$)',
                        r'\1', value.replace('Z', '+00:00'))
    stamp = datetime.fromisoformat(normalized)
    require(stamp.tzinfo is not None, 'timestamp_timezone_required')
    return stamp


def audit_run(root, expected_plan_sha, service_receipt):
    require(sha256(root / 'plan.json') == expected_plan_sha, 'plan_hash_mismatch')
    plan, sdk, host = (read(root / name) for name in
                       ('plan.json', 'sdk-route-summary.json', 'private/host-bootstrap.json'))
    run_id = plan['run_id']
    require(sdk['run_id'] == host['run_id'] == run_id
            and sdk['plan_sha256'] == expected_plan_sha, 'run_identity_mismatch')
    game = host['root']
    require(type(game['pid']) is int and game['pid'] > 0
            and sdk['root']['pid'] == game['pid']
            and str(sdk['root']['created']) == str(game['birth_filetime']), 'process_identity_mismatch')
    require(sha256(root / 'private/host-process-check.json') == sdk['host_process_check_sha256'],
            'owner_receipt_hash_mismatch')
    owner = read(root / 'private/host-process-check.json')
    require(owner['run_id'] == run_id and owner['root']['pid'] == game['pid']
            and owner['root']['birth_filetime'] == game['birth_filetime'], 'owner_identity_mismatch')
    bundles = relative_hashes(plan['sdk_route']['bundle_files'])
    code = {name: digest for name, digest in bundles.items()
            if name.startswith('collector/') and PurePosixPath(name).suffix in ('.py', '.js', '.ps1', '.cs')}
    framework = {name: digest for name, digest in bundles.items()
                 if name.startswith('coexistence/framework/') and PurePosixPath(name).suffix in ('.dll', '.exe')}
    gadget = {name: digest for name, digest in bundles.items() if name.startswith('collector/vendor/frida/')}
    require(bool(code), 'frozen_code_missing')
    for name, digest in (code | framework | gadget).items():
        require(sha256(root.joinpath(*PurePosixPath(name).parts)) == digest, 'frozen_code_hash_mismatch')
    service = read(service_receipt)
    require(service['localarknights_commit'] and service['upstream_jar_sha256'], 'service_identity_missing')
    binding_key = next(iter(relative_hashes({plan['sdk_route']['binding_file']: '0'*64})))
    binding_path = root.joinpath(*PurePosixPath(binding_key).parts)
    require(binding_key in bundles and sha256(binding_path) == bundles[binding_key], 'binding_hash_mismatch')
    routes = read(binding_path)['policy']['routes']
    target = urlsplit(service['service_target'])
    require(target.scheme == 'http' and target.hostname == '127.0.0.1' and target.port is not None,
            'service_origin_invalid')
    require(routes and all((urlsplit(row['local']).scheme, urlsplit(row['local']).netloc)
                           == (target.scheme, target.netloc) for row in routes), 'service_binding_mismatch')
    children = host['processes']
    # Original Windows receipts sometimes encode an empty collection as {}.
    require(isinstance(children, list) or children == {}, 'process_list_invalid')
    children = children or []
    lifetime = [game, *children]
    require(all(type(p['birth_filetime']) is int and type(p['exit_filetime']) is int
                and p['birth_filetime'] <= p['exit_filetime'] for p in lifetime), 'process_lifetime_invalid')
    counts = host['process_start_coverage']
    policy = plan.get('coexistence', {})
    service_age = (_utc(game['birth_utc']) - _utc(service['service']['created_utc'])).total_seconds() * 1000
    require(service_age >= 0, 'service_created_after_root')
    row = {
        'run_id': run_id, 'pid': game['pid'], 'birth_utc': game['birth_utc'], 'exit_utc': game['exit_utc'],
        'root_lifetime_ms': (game['exit_filetime'] - game['birth_filetime']) / 10_000,
        'root_exit_code_hex': game.get('exit_code_hex'),
        'forced_root_termination': host.get('forced_root_termination'),
        'root_exit_confirmed': host['root_only_stop'] == 'exit_confirmed',
        'child_exit_codes': [p.get('exit_code_hex') for p in children],
        'child_exit_after_root_ms': [(p['exit_filetime'] - game['exit_filetime']) / 10_000 for p in children],
        'process_start_coverage_complete': counts.get('complete'),
        'active_processes': counts.get('active_processes'),
        'service_age_at_root_ms': service_age,
        'service_cleanup_confirmed': service['cleanup_confirmed'],
        'service_exit_codes': service['owned_process_exit_codes'],
        'service_remaining_listener_counts': {key: len(value) for key, value in service['owned_listeners_after_exit'].items()},
        'service_healthy_recorded': service['service_healthy'],
        'protocol_fixture_pass': service['protocol_fixture']['pass'],
        'variant': policy.get('variant'), 'preload_order': policy.get('preload_order'),
        'declared_framework_plugins': sorted(PurePosixPath(name).name for name in framework if '/plugins/' in name),
        'framework_phase_policy': policy.get('framework_phase'),
        'script_stage': sdk.get('sdk_script_stage'), 'script_start_timing': sdk.get('observer_start_timing'),
        'error_type': (sdk.get('first_error') or {}).get('type'),
        'sdk_runtime_ready': sdk['runtime_ready'],
        'sdk_event_count': len(sdk.get('event_journal', [])),
        'host_network_read_counts': {key: host.get('network', {}).get(key)
            if type(host.get('network', {}).get(key)) is int else None for key in ('ipv4_reads', 'ipv6_reads')},
        'host_network_observation_scope': 'Zero reads do not prove absence of other targets or resource contention',
        'normal_exit_inferred_from_zero_active': False,
        'receipt_sha256': {name: sha256(root / name) for name in
            ('plan.json', 'sdk-route-summary.json', 'private/host-bootstrap.json', 'private/host-process-check.json')},
        'service_receipt_sha256': sha256(service_receipt),
    }
    co_path = root / 'coexistence-result.json'
    if co_path.exists():
        co = read(co_path)
        require(co['run_id'] == run_id and co['plan_sha256'] == expected_plan_sha, 'coexistence_identity_mismatch')
        require(co['root']['pid'] == game['pid'] and co['root']['birth_filetime'] == game['birth_filetime'],
                'coexistence_process_mismatch')
        row['recorded_rounds'] = len(co.get('rounds', []))
        fw = co.get('framework_loader') or {}
        if fw:
            require(fw['pid'] == game['pid'] and fw['creation_time'] == game['birth_filetime'], 'framework_process_mismatch')
        row['framework_ready_recorded'] = fw.get('success') is True and fw.get('phase') == 4
    else:
        row.update(recorded_rounds=0, framework_ready_recorded=False)
    row['_fingerprints'] = {'client_files': relative_hashes(plan['files']),
        'python_files': plan['sdk_route']['python_files'], 'collector_code': code,
        'framework_files': framework, 'gadget_files': gadget, 'candidate_archive': policy.get('candidate_sha256'),
        'owner': [plan['observer_sha256'], plan['native_sha256']],
        'original_sdk_script': plan['sdk_route']['script_sha256'],
        'server': [service['localarknights_commit'], service['upstream_jar_sha256'], service['loopback_jar_sha256']],
        'route_path_shapes': sorted((urlsplit(row['original']).path, urlsplit(row['local']).path) for row in routes),
        'resources': [service['advertised_windows_client'], service['advertised_windows_resources'], service['served_resource_manifest_sha256']]}
    row['_lifetime'] = (game['birth_filetime'], max(p['exit_filetime'] for p in lifetime))
    return row


def audit_residual(owner_path, cleanup_path, verification_path):
    """Join an excluded run's unexited child to its later identity-checked cleanup."""
    host, cleanup, verification = (read(p) for p in (owner_path, cleanup_path, verification_path))
    matches = [p for p in host['processes'] if p['pid'] == cleanup['child']]
    require(len(matches) == 1, 'residual_child_missing')
    child = matches[0]
    require(child['parent_pid'] == host['root']['pid'] == cleanup['owner']
            and str(child['birth_filetime']) == str(cleanup['birth']), 'residual_identity_mismatch')
    require(cleanup['verified'] is True and cleanup['pathVerified'] is True
            and cleanup['confirmed'] is True and cleanup['outcome'] == 'gone'
            and all(type(verification[k]) is int and verification[k] == 0
                    for k in ('process_count', 'listener_count', 'netstat_match_count')), 'residual_cleanup_unconfirmed')
    def filetime(value):
        delta = _utc(value) - datetime(1601, 1, 1, tzinfo=timezone.utc)
        fraction = re.search(r'\.([0-9]+)(?:Z|[+-][0-9]{2}:[0-9]{2})$', value)
        digits = fraction[1] if fraction else ''
        require(len(digits) <= 7, 'filetime_precision_unsupported')
        return ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 10 + int((digits + '0000000')[6])
    started, ended, observed = (filetime(t) for t in (cleanup['started'], cleanup['ended'], verification['observed']))
    require(started <= ended <= observed, 'residual_cleanup_time_order')
    require(child['birth_filetime'] <= started, 'residual_birth_after_cleanup')
    return {'pid': child['pid'], 'owner_run_id': host['run_id'], 'birth_utc': child['birth_utc'],
            'cleanup_started_utc': cleanup['started'], 'cleanup_ended_utc': cleanup['ended'],
            'cleanup_verified': True,
            'receipt_sha256': {'owner': sha256(owner_path), 'cleanup': sha256(cleanup_path), 'verification': sha256(verification_path)},
            '_birth': child['birth_filetime'], '_present_through': started, '_gone_by': ended}


def compare_runs(rows, reference_run, residuals=()):
    require(bool(rows) and len({r['run_id'] for r in rows}) == len(rows), 'duplicate_or_empty_runs')
    require(all(r['_fingerprints']['collector_code'] for r in rows), 'frozen_code_missing')
    reference = next((r for r in rows if r['run_id'] == reference_run), None)
    require(reference is not None, 'reference_missing')
    public = []
    for row in rows:
        a, b = row['_fingerprints'], reference['_fingerprints']
        item = {key: value for key, value in row.items() if not key.startswith('_')}
        item['same_as_reference'] = {key: a[key] == b[key] for key in a}
        ac, bc = a['collector_code'], b['collector_code']
        item['changed_collector_files'] = sorted(key for key in ac.keys() & bc.keys() if ac[key] != bc[key])
        item['added_collector_files'] = sorted(ac.keys() - bc.keys())
        item['removed_collector_files'] = sorted(bc.keys() - ac.keys())
        item['known_residual_at_root_birth'] = [r['pid'] for r in residuals
            if r['_birth'] <= row['_lifetime'][0] <= r['_present_through']]
        item['known_residual_already_cleared'] = [r['pid'] for r in residuals if row['_lifetime'][0] >= r['_gone_by']]
        public.append(item)
    intervals = sorted((r['_lifetime'][0], r['_lifetime'][1], r['run_id']) for r in rows)
    overlaps = [[a[2], b[2]] for i, a in enumerate(intervals) for b in intervals[i+1:]
                if b[0] < a[1]]
    return {'schema': 1, 'kind': 'offline_startup_receipt_comparison', 'reference_run': reference_run,
            'runs': public, 'overlapping_recorded_process_trees': overlaps,
            'known_residuals': [{k: v for k, v in r.items() if not k.startswith('_')} for r in residuals],
            'overlap_scope': 'Only supplied roots, children and explicitly audited residuals; other processes and resource contention unknown',
            'cause_of_script_timeouts': 'unknown', 'game_launched': False, 'go_configurations': []}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--manifest', type=Path, required=True, help='Private paths and expected plan hashes')
    cli.add_argument('--output', type=Path, required=True, help='Must not already exist')
    args = cli.parse_args()
    manifest = read(args.manifest)
    rows = [audit_run(Path(row['root']), row['plan_sha256'], Path(row['service_receipt'])) for row in manifest['runs']]
    residuals = [audit_residual(Path(r['owner']), Path(r['cleanup']), Path(r['verification']))
                 for r in manifest.get('residuals', [])]
    summary = json.dumps(compare_runs(rows, manifest['reference_run'], residuals), indent=2) + '\n'
    try:
        with args.output.open('x', encoding='utf-8') as output:
            output.write(summary)
    except FileExistsError:
        cli.error('--output already exists. Choose a new file.')


if __name__ == '__main__':
    main()
