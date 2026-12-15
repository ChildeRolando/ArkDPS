"""Retained QA evidence must identify the controller the host actually launched."""
import hashlib
import json
from pathlib import Path

import pytest

from acceptance.local_runtime import sdk_exit_policy as policy
from acceptance.local_runtime import sk5_data_audit as data


ENTRY = 'collector/acceptance/local_runtime/coexistence.py'
LEGACY_CONTROLLERS = {
    None: '7039197a109c5d3bc418331f59a66d152bdbef415f4a0acfe38643bb19d2e3b9',
    10: 'ec49c69f4f206ed180e7795351b5814072bf07c2a0fdbc086c03821f53be6350',
}


@pytest.fixture
def retained_profile(tmp_path, monkeypatch):
    """Use synthetic bytes; no real client, controller or private receipts are copied."""
    run, game = tmp_path / 'run', tmp_path / 'game'
    game.mkdir()
    files = {f'input-{i}': 'f' * 64 for i in range(17)}
    monkeypatch.setattr(policy, 'CLIENT_SET', hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest())
    pinned = {run / 'host_direct_observation.ps1': policy.HOST_PIN}
    for name, digest in policy.PLUGIN_HASHES.items():
        pinned[run / 'coexistence/framework/plugins' / name] = digest
    for path in [*pinned, run / ENTRY]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture only', encoding='utf-8')
    real_sha = policy.sha
    monkeypatch.setattr(policy, 'sha', lambda path: pinned.get(path) or real_sha(path))
    plan = dict(variant='normal-window', observe_sdk=True, files=files, observer_sha256=policy.HOST_PIN,
                coexistence=dict(variant='minimal', framework_phase='with-client', preload_order='concurrent',
                                 require_checkin=True, entry=ENTRY, candidate_sha256=data.CANDIDATE,
                                 framework_sha256=data.FRAMEWORK, scenario_sha256=data.SCENARIO,
                                 framework_method='remote-thread'),
                sdk_route=dict(game_root=str(game), script_sha256=
                               '0ca52fb184522e2e43875b15e8466a222d0bf88e9ec929e601090496aa7b1961'))
    return run, game, plan, pinned


@pytest.mark.parametrize('idle', [None, 10])
def test_original_frozen_controllers_remain_valid(retained_profile, idle):
    run, game, plan, pinned = retained_profile
    if idle is not None:
        plan['coexistence']['post_capture_idle_s'] = idle
    pinned[run / ENTRY] = LEGACY_CONTROLLERS[idle]
    assert policy.check_profile(run, game, plan)['controller'] == LEGACY_CONTROLLERS[idle]


@pytest.mark.parametrize('entry', [None, '', 'other.py', '../coexistence.py',
                                  '/collector/acceptance/local_runtime/coexistence.py',
                                  r'C:\other\coexistence.py', r'\\server\share\coexistence.py',
                                  'collector/acceptance/../local_runtime/coexistence.py',
                                  'collector/acceptance/local_runtime/coexistence.py:stream', 17, []])
def test_frozen_file_cannot_authorize_a_different_host_entry(retained_profile, entry):
    run, game, plan, pinned = retained_profile
    pinned[run / ENTRY] = LEGACY_CONTROLLERS[None]
    plan['coexistence']['entry'] = entry
    with pytest.raises(policy.Refusal, match='different_controller_entry'):
        policy.check_profile(run, game, plan)


def test_frozen_file_cannot_authorize_an_absent_host_entry(retained_profile):
    run, game, plan, pinned = retained_profile
    pinned[run / ENTRY] = LEGACY_CONTROLLERS[None]
    del plan['coexistence']['entry']
    with pytest.raises(policy.Refusal, match='different_controller_entry'):
        policy.check_profile(run, game, plan)


@pytest.mark.parametrize('idle', [None, 10])
def test_controller_digest_is_specific_to_its_idle_configuration(retained_profile, idle):
    run, game, plan, pinned = retained_profile
    if idle is not None:
        plan['coexistence']['post_capture_idle_s'] = idle
    pinned[run / ENTRY] = LEGACY_CONTROLLERS[10 if idle is None else None]
    with pytest.raises(policy.Refusal, match='different_controller'):
        policy.check_profile(run, game, plan)


def test_controller_path_cannot_redirect_to_another_file(retained_profile, monkeypatch):
    run, game, plan, pinned = retained_profile
    controller = run / ENTRY
    pinned[controller] = LEGACY_CONTROLLERS[None]
    path_type = type(controller)
    real_resolve = path_type.resolve

    def redirected(path, *args, **kwargs):
        return run / 'other.py' if path == controller else real_resolve(path, *args, **kwargs)

    # Simulate resolution through a Windows reparse point without requiring UAC.
    monkeypatch.setattr(path_type, 'resolve', redirected)
    with pytest.raises(policy.Refusal, match='different_controller_entry'):
        policy.check_profile(run, game, plan)


@pytest.mark.parametrize('idle', [None, 10])
def test_new_candidate_without_approved_controller_cannot_inherit_legacy_identity(retained_profile, idle, monkeypatch):
    monkeypatch.setattr(policy, 'CONTROLLER_PINS', {}, raising=False)
    from acceptance.prepare_ark41 import NEXT_BATTLE_CANDIDATE, NEXT_BATTLE_PROFILE
    run, game, plan, pinned = retained_profile
    plan['coexistence']['candidate_sha256'] = NEXT_BATTLE_CANDIDATE['sha256']
    if idle is not None:
        plan['coexistence']['post_capture_idle_s'] = idle
    pinned[run / ENTRY] = LEGACY_CONTROLLERS[idle]
    with pytest.raises(policy.Refusal, match='missing_approved_controller'):
        policy.check_profile(run, game, plan, NEXT_BATTLE_PROFILE)


def frozen_manifest():
    index = Path(policy.__file__).parent / 'evidence/ark41-offline-coordination-20261213.json'
    return json.loads(index.read_text(encoding='utf-8'))['next_battle_candidate']['retained_controller_identity']


def test_receipt_identities_match_the_frozen_candidate_and_old_templates():
    from acceptance import prepare_ark41 as prep
    catalog = frozen_manifest()
    assert catalog['entry'] == ENTRY == policy.CONTROLLER_ENTRY
    assert catalog['profile'] == prep.NEXT_BATTLE_PROFILE
    assert catalog['candidate_head'] == prep.NEXT_BATTLE_CANDIDATE['head']
    assert catalog['candidate_archive_sha256'] == prep.NEXT_BATTLE_CANDIDATE['sha256']
    assert catalog['prepared_inventory_sha256'] == prep.NEXT_BATTLE_INVENTORY_SHA256
    assert catalog['execution_ready'] is False and catalog['whole_ticket_acceptance'] is False
    rows = catalog['records']
    assert len(rows) == 2
    assert {r['post_capture_idle_s']: r['template_sha256'] for r in rows} == LEGACY_CONTROLLERS
    expected = {r['post_capture_idle_s']: r['expected_sha256'] for r in rows}
    assert len(set(expected.values()) | set(LEGACY_CONTROLLERS.values())) == 4
    assert policy.CONTROLLER_PINS == {
        (prep.RC58_CANDIDATE['head'], prep.RC58_CANDIDATE['sha256']): LEGACY_CONTROLLERS,
        (catalog['candidate_head'], catalog['candidate_archive_sha256']): expected,
    }


@pytest.mark.parametrize('build', ['rc58', 'ark41-next-battle'])
@pytest.mark.parametrize('idle', [None, 10])
@pytest.mark.parametrize('observed', ['right', 'old_or_new', 'other_idle', 'wrong_entry', 'no_file', 'unknown'])
def test_controller_commit_archive_configuration_and_entry_must_agree(retained_profile, build, idle, observed):
    from acceptance import prepare_ark41 as prep
    run, game, plan, pinned = retained_profile
    cfg = plan['coexistence']
    cfg['candidate_sha256'] = prep.sk5_candidate(build)['sha256']
    if idle is not None:
        cfg['post_capture_idle_s'] = idle
    new = {r['post_capture_idle_s']: r['expected_sha256'] for r in frozen_manifest()['records']}
    own, other = (LEGACY_CONTROLLERS, new) if build == 'rc58' else (new, LEGACY_CONTROLLERS)
    pinned[run / ENTRY] = own[idle]
    if observed == 'right':
        assert policy.check_profile(run, game, plan, build)['controller'] == own[idle]
        return
    if observed == 'old_or_new':
        pinned[run / ENTRY] = other[idle]
    if observed == 'other_idle':
        pinned[run / ENTRY] = own[10 if idle is None else None]
    if observed == 'wrong_entry':
        cfg['entry'] = 'collector/other.py'
    if observed == 'no_file':
        (run / ENTRY).unlink()
    if observed == 'unknown':
        pinned[run / ENTRY] = 'f' * 64
    with pytest.raises(policy.Refusal, match='different_controller'):
        policy.check_profile(run, game, plan, build)


@pytest.mark.parametrize('invalid', [10.0, '10', 0, False, 9, 11, [], {}])
def test_noncanonical_idle_cannot_select_a_controller(retained_profile, invalid):
    run, game, plan, pinned = retained_profile
    plan['coexistence']['post_capture_idle_s'] = invalid
    pinned[run / ENTRY] = LEGACY_CONTROLLERS[10]
    with pytest.raises(policy.Refusal, match='different_controller'):
        policy.check_profile(run, game, plan)


@pytest.mark.parametrize('field', ['head', 'sha256'])
def test_changed_build_under_same_profile_name_is_not_approved(retained_profile, monkeypatch, field):
    from acceptance import prepare_ark41 as prep
    run, game, plan, pinned = retained_profile
    pin = prep.NEXT_BATTLE_CANDIDATE
    monkeypatch.setitem(pin, field, 'f' * len(pin[field]))
    plan['coexistence']['candidate_sha256'] = pin['sha256']
    pinned[run / ENTRY] = frozen_manifest()['records'][0]['expected_sha256']
    with pytest.raises(policy.Refusal, match='missing_approved_controller'):
        policy.check_profile(run, game, plan, prep.NEXT_BATTLE_PROFILE)


@pytest.fixture
def timed_profile(retained_profile, request):
    from acceptance import prepare_ark41 as prep
    run, game, plan, pinned = retained_profile
    idle = getattr(request, 'param', None)
    cfg, sdk = plan['coexistence'], plan['sdk_route']
    base = 'collector/acceptance/local_runtime/'
    cfg.update(game_start_seconds=120, observation_seconds=245,
               candidate_sha256=prep.NEXT_BATTLE_CANDIDATE['sha256'])
    if idle is not None:
        cfg['post_capture_idle_s'] = idle
    sdk.update(observation_seconds=245, owner_deadline_seconds=255,
               entry=base + 'sdk_route_client.py', bundle_files={})
    plan['observer_sha256'] = pinned[run / 'host_direct_observation.ps1'] = policy.TIMED_HOST
    sdk['bundle_files']['host_direct_observation.ps1'] = policy.TIMED_HOST
    for name, digest in {**policy.TIMED_COMPONENTS[idle], 'game_startup.py': policy.TIMED_CLOCK,
                         'sdk_route_probe.js': sdk['script_sha256']}.items():
        path = run / base / name
        path.touch()
        pinned[path] = sdk['bundle_files'][(base + name).replace('/', '\\')] = digest
    return run, game, plan, pinned


@pytest.mark.parametrize('timed_profile', [None, 10], indirect=True)
def test_timed_controller_is_bound_to_all_six_files(timed_profile):
    run, game, plan, pinned = timed_profile
    result = policy.check_profile(run, game, plan, 'ark41-next-battle')
    assert result['controller'] == pinned[run / ENTRY]
    assert len(result['timed_files']) == 6
    for name, digest in result['timed_files'].items():
        assert pinned[run / name] == digest
        pinned[run / name] = 'a' * 64
        with pytest.raises(policy.Refusal):
            policy.check_profile(run, game, plan, 'ark41-next-battle')
        pinned[run / name] = digest


@pytest.mark.parametrize('what', ['mixed_host', 'mixed_controller', 'idle', 'rc58', 'old_observer',
                                  'wrong_clock', 'case_alias', 'entry', 'budget', 'partial_bundle',
                                  'old_window', 'mismatch', 'wrong_type', 'old_owner', 'missing_budget'])
def test_timed_profile_rejects_cross_configuration_records(timed_profile, what):
    run, game, plan, pinned = timed_profile
    cfg, sdk = plan['coexistence'], plan['sdk_route']
    profile = 'ark41-next-battle'
    if what == 'mixed_host':
        plan['observer_sha256'] = pinned[run / 'host_direct_observation.ps1'] = policy.HOST_PIN
    elif what == 'mixed_controller':
        pinned[run / ENTRY] = policy.CONTROLLER_PINS[policy.TIMED_PROFILE][None]
    elif what == 'idle':
        cfg['post_capture_idle_s'] = 10
    elif what == 'rc58':
        cfg['candidate_sha256'] = data.CANDIDATE
        profile = 'rc58'
    elif what == 'old_observer':
        pinned[run / ENTRY.replace('coexistence.py', 'sdk_route_observer.py')] = '0' * 64
    elif what == 'wrong_clock':
        sdk['bundle_files'][ENTRY.replace('coexistence.py', 'game_startup.py').replace('/', '\\')] = '1' * 64
    elif what == 'case_alias':
        sdk['bundle_files'][ENTRY.upper()] = pinned[run / ENTRY]
    elif what == 'entry':
        sdk['entry'] = 'other.py'
    elif what == 'budget':
        cfg['game_start_seconds'] = 20
    elif what == 'partial_bundle':
        del sdk['bundle_files']['host_direct_observation.ps1']
    elif what == 'old_window':
        cfg['observation_seconds'] = 145
    elif what == 'mismatch':
        sdk['observation_seconds'] = 145
    elif what == 'wrong_type':
        cfg['game_start_seconds'] = 120.0
    elif what == 'old_owner':
        sdk['owner_deadline_seconds'] = 155
    else:
        del cfg['game_start_seconds']
    with pytest.raises(policy.Refusal):
        policy.check_profile(run, game, plan, profile)


@pytest.fixture
def timed_receipts():
    birth = policy.EPOCH * policy.TICKS + 50_000_000
    root = dict(pid=41, birth_filetime=birth, exit_filetime=birth + 1210_000_000)
    first = 119_999_600_000  # 114999.6 ms after birth; rounds to 115000 ms.
    co = {'game_startup': dict(limit_s=120, state='ready', elapsed_ms=115000),
          'arkpie_ready': dict(started_at=119.9995),
          'stages': [{}, dict(command='replay start scenario.json', issued_ns=first)],
          'rounds': [dict(started_ns=first)]}
    sdk = {'observer_start_timing': dict(limit_s=120, deadline_fired=False, elapsed_ms=24500)}
    return co, sdk, root, dict(started_at=co['arkpie_ready']['started_at'])


def test_timed_lobby_wait_and_observer_must_be_independently_verified(timed_profile, timed_receipts):
    run, game, plan, _ = timed_profile
    profile = policy.check_profile(run, game, plan, 'ark41-next-battle')
    co, sdk, root, summary = timed_receipts
    policy.check_timed_receipt(profile, co, sdk, root, lambda: summary)
    for row, key, bad in [(co, 'state', 'timeout'), (co, 'elapsed_ms', -1), (co, 'limit_s', 20),
                          (sdk, 'elapsed_ms', True), (sdk, 'deadline_fired', True), (sdk, 'limit_s', 20)]:
        obj = next(iter(row.values()))
        old = obj[key]
        obj[key] = bad
        with pytest.raises(policy.Refusal, match='unverified_timed_startup'):
            policy.check_timed_receipt(profile, co, sdk, root, lambda: summary)
        obj[key] = old
    for a, b in [(co, {}), ({}, sdk)]:
        with pytest.raises(policy.Refusal, match='unverified_timed_startup'):
            policy.check_timed_receipt(profile, a, b, root, lambda: summary)
    policy.check_timed_receipt({}, {}, {}, {}, {})


@pytest.mark.parametrize('first_ms,lobby_ms,wait_ms,valid', [
    (37127.8656, 27417, 79, True),
    (37127.8656, 115000, 79, False),  # Lobby reported after the client's exit.
    (37127.8656, 27417, 1000000, False),
    (37127.8656, 37128, 79, True),  # Nearest millisecond is allowed.
    (37127.8656, 37129, 79, False),
    (37127.8656, 27417, 30000, False),  # Tool must finish before lobby readiness.
    (0, 0, 0, False),
    (-1, 0, 0, False),
    (111730.6044, 27417, 79, False),  # Command at process exit.
    (120000, 120000, 120000, False),  # Valid timer, but command after process exit.
    (37127.5001, 37128, 37128, True),  # Capture precedes replay within rounding tolerance.
    (37127.4999, 37128, 79, False),
    (37127.8656, 0, 0, True),
])
def test_timed_startup_is_bound_to_process_and_first_command(
        timed_receipts, first_ms, lobby_ms, wait_ms, valid):
    co, sdk, root, summary = timed_receipts
    root['exit_filetime'] = root['birth_filetime'] + 1117306044
    first = (root['birth_filetime'] - policy.EPOCH * policy.TICKS) * 100 + round(first_ms * 1_000_000)
    co['stages'][1]['issued_ns'] = co['rounds'][0]['started_ns'] = first
    co['arkpie_ready']['started_at'] = (first - 100) / 1_000_000_000
    summary['started_at'] = co['arkpie_ready']['started_at']
    co['game_startup']['elapsed_ms'] = lobby_ms
    sdk['observer_start_timing']['elapsed_ms'] = wait_ms
    if valid:
        policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)
    else:
        with pytest.raises(policy.Refusal):
            policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)


@pytest.mark.parametrize('change', ['wrong_command', 'different_round', 'boolean_time', 'float_time',
                                  'missing_stages', 'missing_rounds'])
def test_timed_receipt_requires_the_actual_first_replay(timed_receipts, change):
    co, sdk, root, summary = timed_receipts
    if change == 'wrong_command':
        co['stages'][1]['command'] = 'leave'
    elif change == 'different_round':
        co['rounds'][0]['started_ns'] += 1
    elif change in ('boolean_time', 'float_time'):
        first = True if change == 'boolean_time' else float(co['stages'][1]['issued_ns'])
        co['stages'][1]['issued_ns'] = co['rounds'][0]['started_ns'] = first
    else:
        co[change.removeprefix('missing_')] = []
    with pytest.raises(policy.Refusal):
        policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)


def test_timed_receipt_accepts_the_rounded_startup_limit(timed_receipts):
    co, sdk, root, summary = timed_receipts
    birth = (root['birth_filetime'] - policy.EPOCH * policy.TICKS) * 100
    first = birth + 120_000_100_000
    co['stages'][1]['issued_ns'] = co['rounds'][0]['started_ns'] = first
    co['arkpie_ready']['started_at'] = (birth + 119_999_500_000) / 1_000_000_000
    summary['started_at'] = co['arkpie_ready']['started_at']
    co['game_startup']['elapsed_ms'] = sdk['observer_start_timing']['elapsed_ms'] = 120000
    policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)


@pytest.mark.parametrize('entrypoint', ['saved', 'inspect'])
@pytest.mark.parametrize('case,reason', [
    ('valid', 'after_timing'),
    ('late_lobby', 'contradictory_startup_order'),
    ('lobby_after_capture', 'contradictory_startup_order'),
    ('absurd_wait', 'unverified_timed_startup'),
    ('ready_summary_conflict', 'contradictory_startup_order'),
    ('summary_missing', 'contradictory_startup_order'),
    ('summary_bool', 'contradictory_startup_order'),
    ('summary_string', 'contradictory_startup_order'),
    ('summary_nan', 'contradictory_startup_order'),
    ('summary_infinity', 'contradictory_startup_order'),
    ('incomplete_without_summary', 'unverified_timed_startup'),
])
def test_both_acceptance_paths_reject_timing_contradictions(
        tmp_path, monkeypatch, timed_receipts, entrypoint, case, reason):
    from uuid import uuid4
    from acceptance import prepare_ark41 as prep
    from acceptance.local_runtime import ark41_offline as offline

    key = str(uuid4())
    runs = tmp_path / 'runs'
    run = policy.attempt_path(runs, key)

    def save(name, value):
        path = run / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')
        return policy.sha(path)

    co, sdk, root, summary = timed_receipts
    save('attempt.json', dict(run_id=key, reserved_utc='1970-01-01T00:00:04Z'))
    digest = save('plan.json', dict(run_id=key, coexistence=dict(
        candidate_sha256=prep.NEXT_BATTLE_CANDIDATE['sha256'])))
    check = dict(run_id=key, plan_sha256=digest)
    check_sha = save('private/host-process-check.json', check)
    sdk.update(run_id=key, root=root, plan_sha256=digest, runtime_ready=True,
               first_error=None, host_process_check=check, host_process_check_sha256=check_sha)
    if case == 'late_lobby':
        co['game_startup']['elapsed_ms'] = 120000
    elif case == 'lobby_after_capture':
        birth = (root['birth_filetime'] - policy.EPOCH * policy.TICKS) * 100
        first = birth + 37_127_865_600
        co['stages'][1]['issued_ns'] = co['rounds'][0]['started_ns'] = first
        co['arkpie_ready']['started_at'] = (birth + 33_262_370_000) / 1_000_000_000
        summary['started_at'] = co['arkpie_ready']['started_at']
        co['game_startup']['elapsed_ms'] = 35000
    elif case == 'absurd_wait':
        sdk['observer_start_timing']['elapsed_ms'] = 1000000
    summary = dict(started_at=co['arkpie_ready']['started_at'])
    if case == 'ready_summary_conflict':
        birth = (root['birth_filetime'] - policy.EPOCH * policy.TICKS) * 100
        first = birth + 37_127_865_600
        co['stages'][1]['issued_ns'] = co['rounds'][0]['started_ns'] = first
        co['game_startup']['elapsed_ms'] = 35000
        co['arkpie_ready']['started_at'] = (birth + 36_000_000_000) / 1_000_000_000
        summary['started_at'] = (birth + 33_262_370_300) / 1_000_000_000
    elif case == 'summary_missing':
        summary = {}
    elif case.startswith('summary_'):
        summary['started_at'] = dict(bool=True, string='119.9995', nan=float('nan'),
                                     infinity=float('inf'))[case.removeprefix('summary_')]
    if case == 'incomplete_without_summary':
        co['game_startup'] = {'state': 'interrupted'}
    else:
        save('coexistence/capture/summary.json', summary)
    save('coexistence/capture/READY.json', co['arkpie_ready'])
    sdk_sha = save('sdk-route-summary.json', sdk)
    co.update(run_id=key, root=root, plan_sha256=digest, error=None)
    save('coexistence-result.json', co)
    root['exit_code_hex'] = policy.ZERO
    save('private/host-bootstrap.json', dict(run_id=key, root=root, processes=[],
        forced_root_termination=False, sdk_route_summary_sha256=sdk_sha))
    save('private/root-created.json', root)
    save('private/sdk-route-stop-request.json', dict(run_id=key, **root))
    save('private/coexistence-business-ready.json', {})
    monkeypatch.setattr(policy, 'check_profile', lambda *a: dict(controller='a' * 64, timed_files={}))
    monkeypatch.setattr(policy, 'classify_tree', lambda *a: 'clean')
    monkeypatch.setattr(offline, 'verify_retained_package', lambda *a: 0)

    def after_timing(*args):
        raise policy.Refusal('after_timing')

    monkeypatch.setattr(policy, 'check_business', after_timing)
    monkeypatch.setattr(policy, 'verify_execution', after_timing)
    if entrypoint == 'saved':
        result = offline.check_saved_run(run, key, tmp_path / 'game', profile=prep.NEXT_BATTLE_PROFILE)
        if case in ('summary_nan', 'summary_infinity'):
            reason = 'invalid_number'  # Evidence rejects non-JSON numeric constants at decode.
        assert result['reason'] == reason and result['accepted'] is False
        assert not result.get('data_intact')
    else:
        with pytest.raises(policy.Refusal, match=reason):
            policy.inspect(runs, tmp_path / 'services', key, prep.NEXT_BATTLE_PROFILE)


@pytest.mark.parametrize('capture_ms,lobby_ms,valid', [
    (33262.370, 27417, True),
    (33262.370, 35000, False),  # R22: lobby between capture and the first command.
    (27417, 27417, True),
    (27416.5, 27417, True),  # Exactly half a millisecond of producer rounding.
    (27416.499, 27417, False),
    (27416.501, 27417, True),
    (0, 0, False),
    (-1, 0, False),
    (37127.8656, 27417, False),  # Capture must precede the first replay.
    (38000, 27417, False),
])
def test_timed_lobby_must_precede_capture_start(timed_receipts, capture_ms, lobby_ms, valid):
    co, sdk, root, summary = timed_receipts
    # Exercise real-world epoch magnitudes as well as the integral FILETIME clock.
    root['birth_filetime'] += 1_765_600_000 * policy.TICKS
    root['exit_filetime'] += 1_765_600_000 * policy.TICKS
    birth = (root['birth_filetime'] - policy.EPOCH * policy.TICKS) * 100
    first = birth + 37_127_865_600
    co['stages'][1]['issued_ns'] = co['rounds'][0]['started_ns'] = first
    co['arkpie_ready']['started_at'] = (birth + round(capture_ms * 1_000_000)) / 1_000_000_000
    summary['started_at'] = co['arkpie_ready']['started_at']
    co['game_startup']['elapsed_ms'] = lobby_ms
    sdk['observer_start_timing']['elapsed_ms'] = 0
    if valid:
        policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)
    else:
        with pytest.raises(policy.Refusal, match='contradictory_startup_order'):
            policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)


@pytest.mark.parametrize('ready', [None, [], {}, {'started_at': None}, {'started_at': True},
                                 {'started_at': '119.9995'}, {'started_at': float('nan')},
                                 {'started_at': float('inf')}, {'started_at': -float('inf')}])
def test_timed_capture_start_requires_a_finite_timestamp(timed_receipts, ready):
    co, sdk, root, summary = timed_receipts
    co['arkpie_ready'] = ready
    with pytest.raises(policy.Refusal, match='contradictory_startup_order'):
        policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)


@pytest.mark.parametrize('ready_start,summary_start,valid', [
    (119.9995, 119.9995, True),
    (119, 119.0, True),
    (119.0, 119, True),
    (119.9995, 119.9994, False),  # Same producer metadata must match without ms tolerance.
    (119.9994, 119.9995, False),
    (None, None, False),
    (True, True, False),
    (1, True, False),
    (True, 1, False),
    ('119.9995', '119.9995', False),
    (float('nan'), float('nan'), False),
    (float('inf'), float('inf'), False),
    (-float('inf'), -float('inf'), False),
])
def test_timed_ready_and_production_summary_share_one_numeric_start(
        timed_receipts, ready_start, summary_start, valid):
    co, sdk, root, summary = timed_receipts
    co['game_startup']['elapsed_ms'] = sdk['observer_start_timing']['elapsed_ms'] = 0
    co['arkpie_ready']['started_at'] = ready_start
    summary['started_at'] = summary_start
    if valid:
        policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)
    else:
        with pytest.raises(policy.Refusal, match='contradictory_startup_order'):
            policy.check_timed_receipt({'timed_files': {}}, co, sdk, root, lambda: summary)
