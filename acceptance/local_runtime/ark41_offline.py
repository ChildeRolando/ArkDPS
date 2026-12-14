"""Coordinate file preparation and read-only review of retained SK-5 runs."""
from collections import Counter
import json
import os
from pathlib import Path
import re
from uuid import UUID

from acceptance import prepare_ark41 as preparation
from acceptance.compare_pc_live_probes import read_capture
from event_probe import verified_native_battle_start
from . import sdk_exit_policy as exits
from . import sk5_data_audit as data


FILE_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
               ArithmeticError, RecursionError, RuntimeError)
PRODUCTION_DLL = 'collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.dll'


def verify_preparation(root, profile='rc58'):
    """Recheck reusable staged bytes, including their existing production admission."""
    pin = preparation.sk5_candidate(profile)
    inventory_pin = (preparation.RC58_INVENTORY_SHA256 if profile == 'rc58'
                     else preparation.NEXT_BATTLE_INVENTORY_SHA256)
    receipt_path = root / 'prepare-result.json'
    receipt = exits.read(receipt_path)
    inventory_path = root / 'inventory.json'
    preparation.require_digest(receipt['inventory']['sha256'], preparation.file_sha256(inventory_path),
                               'prepared inventory')
    preparation.require_digest(inventory_pin, receipt['inventory']['sha256'], f'fixed {profile} inventory')
    inventory = exits.read(inventory_path)
    exits.require(receipt['status'] == 'prepared_only'
                  and receipt['inputs']['profile'] == profile
                  and all(type(receipt[key]) is type(value) and receipt[key] == value
                          for key, value in preparation.OFFLINE_STATUS.items()),
                  'not_rc58_preparation' if profile == 'rc58' else 'wrong_preparation_profile')
    if profile == preparation.NEXT_BATTLE_PROFILE:
        exits.require(receipt['inputs']['candidate'] == {k: pin[k] for k in ('head', 'tag', 'archive', 'sha256')},
                      'prepared_input_mismatch')
    for label, expected in (('candidate', pin['sha256']),
                            ('framework', data.FRAMEWORK), ('scene', data.SCENARIO)):
        exits.require(receipt['inputs'][label]['sha256'] == expected, 'prepared_input_mismatch')
    preflight = json.loads(preparation.read_pinned_small_file(
        Path(receipt['inputs']['directory']) / preparation.PREFLIGHT, preparation.PREFLIGHT_SHA256))
    preparation.verify_client(Path(receipt['inputs']['client']['root']), preflight)
    for group, plugins in preparation.GROUP_PLUGINS.items():
        for component in ('ArkDPS', 'ArkFramework'):
            folder = root / group / component
            actual = {}
            for path in folder.rglob('*'):
                exits.require(path.resolve(strict=True) == path, 'redirected_prepared_file')
                if path.is_file():
                    actual[path.relative_to(folder).as_posix()] = preparation.file_sha256(path)
            exits.require(actual == inventory[group][component], 'prepared_payload_changed')
        preparation.package_identity(root / group / 'ArkDPS', inventory[group]['ArkDPS'], pin)
        exits.require(sorted(p.name for p in (root / group / 'ArkFramework/plugins').iterdir())
                      == sorted(plugins), 'prepared_plugins_changed')
        exits.require((root / group / 'output').is_dir()
                      and not any((root / group / 'output').iterdir()), 'prepared_output_not_empty')
    return receipt, {'receipt_sha256': exits.sha(receipt_path), 'inventory_sha256': exits.sha(inventory_path)}


def producer_start_evidence(directory, source, hit):
    """Bind the retained producer prefix to the first already guarded mark."""
    raw = (directory / 'coexistence/capture/capture.jsonl').read_bytes()
    digest = data.digest(raw)
    exits.require(digest == source.manifest['journal_sha256'], 'journal_changed')
    for line in raw.splitlines():
        row = data.decode(line)
        if row['kind'] != 'lifecycle_observation':
            continue
        entry = row['data']
        sample, events = entry.get('sample'), entry.get('events') or {}
        if not isinstance(sample, dict) or sample.get('native_session') != hit['native_session']:
            continue
        drain, mark = events.get('drain'), events.get('after')
        if drain is None:
            continue
        exits.require(entry['generation'] == hit['round'] and mark == source.first_mark
                      and drain['native_session'] == hit['native_session'], 'different_start_mark')
        origin = verified_native_battle_start(sample, drain, mark)
        return {'verified': origin is not None, 'boundary': origin[0] if origin else None,
                'prefix_event_count': len(origin[1]) if origin else None, 'journal_sha256': digest}
    raise data.Refused('missing_first_guarded_record')


def guarded_sources(directory, controller, profile='rc58'):
    """Reuse the production journal verifier without promoting its partial coverage."""
    pin = preparation.sk5_candidate(profile)
    reports = []
    for hit in controller['rounds']:
        try:
            source = read_capture(directory / 'coexistence/capture', 'native-hooks',
                                  native_session=hit['native_session'])
        except ValueError:
            raise data.Refused('guarded_source_rejected') from None
        exits.require(source.terminal and set(source.partial_reasons) <= {'late_or_nonzero_baseline'},
                      'guarded_source_incomplete')
        manifest = source.manifest
        submitted = manifest['observed_probe_sources']
        exits.require(manifest['head'] == pin['head'] and submitted and all(
            item.get('provider') == 'arkdps-native-hooks' and item.get('frida_required') is False
            and item.get('dll_sha256') == pin['members_sha256'][PRODUCTION_DLL]
            for item in submitted), 'wrong_production_payload')
        producer = producer_start_evidence(directory, source, hit)
        reports.append({
            'round': hit['round'], 'native_session': hit['native_session'],
            'terminal_verified': source.terminal,
            'source_initial_prefix_verified': source.initial_prefix_evidence['verified'],
            'initial_prefix_evidence': source.initial_prefix_evidence,
            'producer_start_evidence': producer,
            'source_start_verified': producer['verified'] or source.initial_prefix_evidence['verified'] is True,
            'first_mark': {key: source.first_mark[key] for key in ('frame', 'game_time', 'sequence')},
            'source_authenticity_verified': manifest['source_authenticity_verified'],
            'partial_reasons': source.partial_reasons,
        })
    return reports


def verify_retained_package(directory, cfg, inventory, source=None):
    """Match the retained per-run package to the already verified staged inventory."""
    folder = directory / 'coexistence/candidate/ArkDPS'
    # An unedited plan in a derived negative control still names the source
    # run. Only the bytes under the supplied copy are used for the comparison.
    original = (source if source is not None else directory) / 'coexistence/candidate/ArkDPS'
    exits.require(folder.resolve(strict=True) == folder and original.resolve(strict=True) == original
                  and Path(cfg['python']) == original / 'python/python.exe', 'wrong_retained_package')
    actual = {}
    for path in folder.rglob('*'):
        exits.require(path.resolve(strict=True) == path, 'redirected_retained_file')
        if path.is_file():
            actual[path.relative_to(folder).as_posix()] = exits.sha(path)
    exits.require(inventory and actual == inventory, 'retained_payload_changed')
    return len(actual)


def startup_observation(timing, root, sdk):
    """Describe the tool wait and client lifetime independently. No new time gate."""
    cancelled = False
    if (sdk.get('first_error') or {}).get('type') == 'OperationCancelledError':
        stage, script_stage = sdk.get('stage'), sdk.get('sdk_script_stage')
        startup = 'ordinary_loader_authenticate_create_script_load_armed'
        if stage == startup and script_stage in ('session.create_script', 'script.load'):
            cancelled = True
        elif script_stage == 'watcher_armed_wait' and stage in (
                startup, 'await_target_modules_ready', 'observe_covered_sdk_and_version_returns'):
            cancelled = False
        else:
            # Missing or conflicting stages cannot locate the whole-run error.
            cancelled = None
    limit, elapsed = timing.get('limit_s'), timing.get('elapsed_ms')
    fired = timing.get('deadline_fired')
    wait = {
        'timer_fired': fired if type(fired) is bool else None,
        'operation_cancelled': cancelled,
        'limit_s': limit if type(limit) is int and limit > 0 else None,
        'elapsed_ms': elapsed if type(elapsed) is int and elapsed >= 0 else None,
    }
    birth = exits.process_identity(root)[1]
    end = root.get('exit_filetime')
    lifetime = None
    if type(end) is int and birth < end <= 0xFFFFFFFFFFFFFFFF:
        lifetime = round((end - birth) / 10000, 4)
    return {'observer_wait': wait, 'game_lifetime_ms': lifetime}


def check_saved_run(directory, key, game, profile='rc58', inventory=None, source=None):
    files = data.Evidence(directory)
    plan = files.obj('plan.json')
    host = files.obj('private/host-bootstrap.json')
    sdk = files.obj('sdk-route-summary.json')
    exits.require(plan['run_id'] == host['run_id'] == sdk['run_id'] == key,
                  'wrong_run_identity')
    controller = None
    receipt_error = None
    try:
        controller = files.obj('coexistence-result.json', exact_clocks=True)
        exits.require(isinstance(controller, dict), 'invalid_capture_receipt')
        error = controller.get('error')
        exits.require((error is None or isinstance(error, dict)
                       and (error.get('type') is None or isinstance(error['type'], str)))
                      and isinstance(controller.get('run_id'), str)
                      and str(UUID(controller['run_id'])) == controller['run_id']
                      and exits.process_identity(controller.get('root')) is not None
                      and isinstance(controller.get('plan_sha256'), str)
                      and re.fullmatch(r'[0-9a-fA-F]{64}', controller['plan_sha256']), 'invalid_capture_receipt')
    except FILE_ERRORS:
        controller = None
        receipt_error = ('invalid_capture_receipt' if (directory / 'coexistence-result.json').exists()
                         else 'missing_capture_receipt')
    result = {
        'run_id': key, 'status': 'fail', 'accepted': False,
        'raw_outcome': {
            'forced_root_termination': host['forced_root_termination'],
            'root_exit_code': host['root']['exit_code_hex'],
            'child_exit_codes': [item['exit_code_hex'] for item in host['processes']],
            'sdk_runtime_ready': sdk['runtime_ready'],
            'sdk_error_type': (sdk.get('first_error') or {}).get('type'),
            'capture_error_type': ((controller or {}).get('error') or {}).get('type'),
        },
        'capture_receipt_error': receipt_error,
        'input_sha256': files.digests,
    }
    try:
        exits.require(exits.birth_matches(sdk['root'], host['root']), 'wrong_execution')
        exits.require(sdk.get('plan_sha256') == files.digests['plan.json']
                      and str(host.get('sdk_route_summary_sha256')).lower()
                      == files.digests['sdk-route-summary.json'], 'evidence_binding')
        if controller is not None:
            exits.require(controller.get('run_id') == key, 'wrong_run_identity')
            exits.require(exits.birth_matches(controller['root'], host['root']), 'wrong_execution')
            exits.require(controller['plan_sha256'] == files.digests['plan.json'], 'evidence_binding')
        timing = sdk.get('observer_start_timing') or {}
        if isinstance(timing, dict):
            result['raw_outcome'].update(startup_observation(
                timing, host['root'], sdk))
        if profile != 'rc58':
            result['raw_outcome']['deadline_fired'] = timing.get('deadline_fired') is True
            cfg = plan.get('coexistence')
            exits.require(isinstance(cfg, dict) and cfg.get('candidate_sha256'), 'missing_record_candidate')
            exits.require(cfg['candidate_sha256'] == preparation.sk5_candidate(profile)['sha256'],
                          'wrong_record_candidate')
        if timing.get('deadline_fired') is True:
            files.verify_unchanged()
            return result | {'reason': 'startup_timeout'}
        exits.require(host['forced_root_termination'] is False, 'unclean_game')
        mode = exits.classify_tree(host, game)
        checked = exits.check_profile(directory, game, plan, profile)
        if profile != 'rc58':
            for name, digest in checked.get('timed_files', {exits.CONTROLLER_ENTRY: checked['controller']}).items():
                files.read(name)
                exits.require(files.digests[name] == digest, 'controller_changed')
            result['retained_package_files'] = verify_retained_package(
                directory, plan['coexistence'], inventory, source)
        exits.require(controller is not None, receipt_error)
        if profile == preparation.NEXT_BATTLE_PROFILE and 'timed_files' in checked:
            exits.check_timed_receipt(checked, controller, sdk, host['root'],
                                      lambda: files.obj('coexistence/capture/summary.json', exact_clocks=True))
        exits.verify_execution(controller, host['root'], profile)
        exits.require((directory / 'coexistence/capture/READY.json').is_file(), 'missing_ready')
        exits.require(files.obj('coexistence/capture/READY.json', exact_clocks=True) == controller['arkpie_ready'],
                      'ready_mismatch')
        proof = data.audit(key, run_dir=directory, profile=profile)
        # Retain digests on failure, but publish no provisional per-round ACKs.
        result['input_sha256'] = dict(files.digests, **proof['digests'])
        guards = guarded_sources(directory, controller, profile)
        for name in ('capture.jsonl', 'summary.json'):
            relative = 'coexistence/capture/' + name
            exits.require(exits.sha(directory / relative) == proof['digests'][relative], 'capture_digest_changed')
        files.verify_unchanged()
    except FILE_ERRORS as error:
        reason = str(error) if isinstance(error, (data.Refused, exits.Refusal)) else 'missing_or_invalid_evidence'
        return result | {'reason': reason}
    return result | {
        'reason': None, 'exit': mode,
        'data_audit_intact': True, 'data_scope': proof['scope'], 'rounds': proof['rounds'],
        'data_intact': all(row['source_start_verified'] is True for row in guards),
        'source_initial_prefix_complete': all(row['source_start_verified'] is True for row in guards),
        'guarded_sources': guards,
    }


def evaluate_exit(spec, runs, services, profile, checked):
    """Qualify a single audited attempt. No successor may rescue an incomplete one."""
    key = spec['run_id']
    proof = exits.inspect(runs, services, key, profile)
    exits.require(proof['exit'] == checked['exit'] and proof['run_id'] == key
                  and all(proof['evidence'][name] == digest
                          for name, digest in checked['input_sha256'].items()
                          if name in proof['evidence']), 'evidence_changed')
    result = {'fingerprint': proof['fingerprint']}
    if proof['exit'] == 'clean':
        return result | {'status': 'clean', 'accepted': True, 'lossless_exit_verified': True}
    exits.require(proof['exit'] == 'late_sdk_only' and proof['restart_only'] is False,
                  'other_exit_error')
    exits.require(checked['source_initial_prefix_complete'] is True and checked['data_intact'] is True,
                  'source_initial_prefix_unverified')
    # If supplied, old checkpoints are additional evidence. Never generate, replace
    # or require one, and do not infer anything about a later run.
    if spec.get('record') is not None:
        record = Path(spec['record'])
        record_sha = exits.sha(record)
        stamp = exits.read(record)
        exits.require(exits.sha(record) == record_sha, 'seal_changed')
        exits.require(stamp['run_id'] == key and stamp['fingerprint'] == proof['fingerprint']
                      and exits.utc_ticks(stamp['verified_utc']) >= proof['closed'], 'invalid_seal')
        result['seal_sha256'] = record_sha
    decision = dict(state='sdk_shutdown_warning', scope='retained_sk5_sandbox_only',
                    run_id=key, warning_allowed=True, lossless_exit_verified=False,
                    restart_verified=False, normal_terminal_pass=False, data_intact=True,
                    shutdown=proof['shutdown'], fingerprint=proof['fingerprint'])
    return result | {'status': decision['state'], 'accepted': True, 'exit_decision': decision,
                     'lossless_exit_verified': False}


def evaluate_attempt(spec, runs, services, game, profile='rc58', inventory=None):
    """Archive, source inception and full service cleanup must all agree."""
    key = spec['run_id']
    result = {'run_id': key, 'status': 'fail', 'accepted': False}
    try:
        source = exits.attempt_path(runs, key)
        derived = spec.get('derived_directory')
        directory = Path(derived).resolve(strict=True) if derived else source
        exits.require(not derived or directory != source.resolve(), 'derived_source_must_be_a_copy')
        result['input_scope'] = 'offline_derived_negative' if derived else 'retained_real_client_records'
        result.update(check_saved_run(directory, key, game, profile, inventory, source))
        if result['reason'] is not None:
            return result
        if derived:
            return result | {'reason': ('negative_control_was_not_rejected'
                                       if result['source_initial_prefix_complete']
                                       else 'source_initial_prefix_unverified')}
        if result['source_initial_prefix_complete'] is not True:
            return result | {'status': 'fail', 'accepted': False, 'reason': 'source_initial_prefix_unverified'}
        outcome = evaluate_exit(spec, runs, services, profile, result)
        result.update(outcome, exit_assessment=outcome)
        return result
    except FILE_ERRORS as error:
        reason = str(error) if isinstance(error, (data.Refused, exits.Refusal)) else 'missing_or_invalid_evidence'
        return result | {'status': 'fail', 'accepted': False, 'reason': reason}


def aggregate(attempts):
    counts = Counter('pass' if item['accepted'] else item['status'] for item in attempts)
    code = 1 if not attempts or counts['fail'] else 2 if counts['pending'] else 0
    return {
        'scope': 'offline_review_of_retained_records',
        'status': {0: 'offline_pass', 1: 'offline_fail', 2: 'offline_pending'}[code],
        'exit_code': code,
        'counts': {key: counts[key] for key in ('pass', 'pending', 'fail')},
        'first_failure': next(({'run_id': row['run_id'], 'reason': row['reason']}
                               for row in attempts if row['status'] == 'fail'), None),
        'attempts': attempts,
        'warnings': [item['exit_decision'] for item in attempts
                     if item['accepted'] and item.get('exit_decision', {}).get('warning_allowed') is True],
        'actual_client_executions': 0,
        'consecutive_three_runs_verified': False,
        'normal_terminal_pass': False,
        'normal_terminal': 'unverified',
        'whole_ticket_acceptance': False,
    }


def retained_triplet(runs, services, rows, profile):
    """Check only retained order and identity. These records cannot prove absence of human input."""
    def setup(item):
        # UIDs belong to separate databases. Repeated local IDs do not establish account reuse.
        return {k: v for k, v in item['profile'].items() if k != 'fixture'}

    if len(rows) != 3 or not all(row['accepted'] is True for row in rows):
        return {'verified': False, 'reason': 'three_accepted_records_required'}
    try:
        prior = None
        services_seen = set()
        for row in rows:
            key = row['run_id']
            proof = exits.inspect(runs, services, key, profile)
            if proof['exit'] == 'late_sdk_only':
                warning = row['exit_decision']
                exits.require(row['status'] == warning['state'] == 'sdk_shutdown_warning'
                              and row['lossless_exit_verified'] is warning['lossless_exit_verified'] is False
                              and row['source_initial_prefix_complete'] is row['data_intact'] is True
                              and warning['warning_allowed'] is True and warning['run_id'] == key
                              and warning['fingerprint'] == proof['fingerprint']
                              and warning['shutdown'] == proof['shutdown'], 'unverified_warning')
            else:
                exits.require(proof['exit'] == row['status'] == 'clean', 'unexpected_exit')
            exits.require(proof['fingerprint'] == row['fingerprint']
                          and proof['service'] not in services_seen, 'changed_or_reused_execution')
            if prior is not None:
                exits.require(exits.next_attempt(runs, prior['run_id']) == key,
                              'nonconsecutive_reservations')
                exits.require(prior['closed'] < proof['reserved'] <= proof['birth'],
                              'overlapping_reservations')
                exits.require(setup(prior) == setup(proof), 'different_configuration')
            services_seen.add(proof['service'])
            prior = proof
        return {'verified': True, 'reason': None}
    except FILE_ERRORS as error:
        reason = str(error) if isinstance(error, exits.Refusal) else 'triplet_evidence_invalid'
        return {'verified': False, 'reason': reason}


def run(request_path, output, *, inputs=None, prepared=None):
    """Publish an exclusive offline receipt. All source paths remain read-only."""
    request_path = request_path.resolve(strict=True)
    request = exits.read(request_path)
    exits.require(type(request['schema']) is int and request['schema'] == 1
                  and isinstance(request['attempts'], list)
                  and 0 < len(request['attempts']) <= 100, 'invalid_offline_request')
    runs, services = (Path(request[key]).resolve(strict=True) for key in ('runs', 'services'))
    keys = [row['run_id'] for row in request['attempts']]
    exits.require(len(keys) == len(set(keys)), 'duplicate_attempt')
    output = Path(os.path.abspath(output))
    protected = [runs, services, preparation.LAB_ROOT / 'game']
    protected.extend(Path(row['derived_directory']).resolve() for row in request['attempts']
                     if row.get('derived_directory'))
    protected.extend(Path(path).resolve() for path in (inputs, prepared) if path is not None)
    exits.require(output.resolve() == output and all(not output.is_relative_to(path) for path in protected),
                  'output_overlaps_evidence')
    output.mkdir()
    try:
        request_sha = exits.sha(request_path)
        profile = request.get('profile', 'rc58')
        pin = preparation.sk5_candidate(profile)
        if prepared is None:
            exits.require(profile == 'rc58', 'explicit_prepared_candidate_required')
            prepared = preparation.prepare(inputs, profile='rc58').parent
        prepared = prepared.resolve(strict=True)
        receipt, identity = verify_preparation(prepared, profile)
        inventory = None
        if profile == preparation.NEXT_BATTLE_PROFILE:
            # Bind the data used for the per-run check to the immutable inventory.
            raw = (prepared / 'inventory.json').read_bytes()
            exits.require(data.digest(raw) == preparation.NEXT_BATTLE_INVENTORY_SHA256,
                          'prepared_inventory_changed')
            inventory = json.loads(raw)['A']['ArkDPS']
            exits.require(identity['inventory_sha256'] == preparation.NEXT_BATTLE_INVENTORY_SHA256,
                          'prepared_inventory_changed')
        game = Path(receipt['inputs']['client']['root']).resolve(strict=True)
        if profile != 'rc58':
            exits.require(game == (runs.parent / 'game').resolve(strict=True), 'wrong_receipt_client')
        rows = [evaluate_attempt(spec, runs, services, game, profile, inventory)
                for spec in request['attempts']]
        exits.require(exits.sha(request_path) == request_sha, 'request_changed')
        result = aggregate(rows) | {
            'request_sha256': request_sha,
            'preparation': {'directory': str(prepared), **identity},
            'candidate_head': pin['head'],
            'candidate_archive_sha256': pin['sha256'],
            'tool_sha256': {path.name: exits.sha(path) for path in (
                Path(__file__), Path(exits.__file__), Path(data.__file__), Path(preparation.__file__))},
        }
        if profile != 'rc58':
            result['profile'] = profile
            check = retained_triplet(runs, services, rows, profile)
            result['retained_order'] = check
            if len(rows) == 3 and not check['verified'] and result['exit_code'] == 0:
                result.update(status='offline_fail', exit_code=1, reason=check['reason'])
    except FILE_ERRORS as error:
        reason = str(error) if isinstance(error, (data.Refused, exits.Refusal)) else 'preparation_or_request_failed'
        result = aggregate([]) | {'status': 'offline_fail', 'exit_code': 1, 'reason': reason}
        (output / 'failure.txt').write_text(str(error), encoding='utf-8')
    preparation.write_json(output / 'result.json', result)
    print(json.dumps({'status': result['status'], 'exit_code': result['exit_code'],
                      'warning_count': len(result['warnings']),
                      'result': str(output / 'result.json')}, sort_keys=True))
    return result['exit_code']
