"""Offline boundaries for the frozen native-first SK-5 acceptance profile."""
import json
import os
from decimal import Decimal

import pytest

from acceptance.local_runtime import sdk_exit_policy as policy
from test_sk5_controller_identity import retained_profile, timed_profile, timed_receipts


@pytest.fixture
def native_first_profile(timed_profile):
    run, game, plan, pinned = timed_profile
    plan['coexistence'].update(framework_phase='after-arkpie', preload_order='native-first')
    for name, digest in {
        'coexistence.py': '88f006f627dc28f67c1947309eb024006fe63e450347e731469a5e7bd9eade7b',
        'sdk_route_client.py': 'f4787cf2e1f32fb4f02f3f2550491c8043291bfc87a4b225450de1f4538453e1',
        'game_startup.py': 'a1f16679f7087f156f6697aa065044c570ed09a4885b1a28b3c7292dc2d9ba6e',
    }.items():
        relative = 'collector/acceptance/local_runtime/' + name
        pinned[run / relative] = digest
        plan['sdk_route']['bundle_files'][relative.replace('/', '\\')] = digest
    return run, game, plan, pinned


def test_native_first_requires_the_complete_frozen_six_file_configuration(native_first_profile):
    run, game, plan, pinned = native_first_profile
    result = policy.check_profile(run, game, plan, 'ark41-next-battle')
    assert result['framework_phase'] == 'after-arkpie'
    assert result['preload_order'] == 'native-first'
    assert len(result['timed_files']) == 6
    for name, digest in result['timed_files'].items():
        assert pinned[run / name] == digest
        pinned[run / name] = 'f' * 64
        with pytest.raises(policy.Refusal):
            policy.check_profile(run, game, plan, 'ark41-next-battle')
        pinned[run / name] = digest


@pytest.mark.parametrize('case', ['phase', 'order', 'idle', 'explicit_none_idle', 'old_host', 'rc58'])
def test_native_first_does_not_authorize_mixed_profiles(native_first_profile, case):
    run, game, plan, pinned = native_first_profile
    cfg = plan['coexistence']
    build = 'ark41-next-battle'
    if case == 'phase':
        cfg['framework_phase'] = 'with-client'
    elif case == 'order':
        cfg['preload_order'] = 'concurrent'
    elif case in ('idle', 'explicit_none_idle'):
        cfg['post_capture_idle_s'] = 10 if case == 'idle' else None
    elif case == 'old_host':
        plan['observer_sha256'] = pinned[run / 'host_direct_observation.ps1'] = policy.HOST_PIN
    else:
        from acceptance import prepare_ark41 as prep
        build = 'rc58'
        cfg['candidate_sha256'] = prep.RC58_CANDIDATE['sha256']
    with pytest.raises(policy.Refusal):
        policy.check_profile(run, game, plan, build)


@pytest.fixture
def native_first_clock(timed_receipts):
    co, sdk, root, summary = timed_receipts
    co['game_startup'].update(confirmed_at=119.9994, initial_wall_ns=6_000_000_000,
                              monotonic_elapsed_ns=114_000_000_000, elapsed_ms=114999)
    return {'timed_files': {'collector/acceptance/local_runtime/game_startup.py':
                            'a1f16679f7087f156f6697aa065044c570ed09a4885b1a28b3c7292dc2d9ba6e'}}, co, sdk, root, summary


def test_native_first_confirms_lobby_before_capture_on_the_utc_clock(native_first_clock):
    profile, co, sdk, root, summary = native_first_clock
    policy.check_timed_receipt(profile, co, sdk, root, lambda: summary)


@pytest.mark.parametrize('confirmed,valid', [
    ('119.9995', True), ('119.9995000000000001', False), ('1e9999', False),
])
def test_native_first_checks_exact_lobby_clock_against_capture(native_first_clock, confirmed, valid):
    profile, co, sdk, root, summary = native_first_clock
    co['game_startup'].update(confirmed_at=json.loads(confirmed, parse_float=Decimal), elapsed_ms=115000)
    if valid:
        policy.check_timed_receipt(profile, co, sdk, root, lambda: summary)
    else:
        with pytest.raises(policy.Refusal, match='contradictory_startup_order'):
            policy.check_timed_receipt(profile, co, sdk, root, lambda: summary)


@pytest.mark.parametrize('field,value', [
    ('confirmed_at', None), ('confirmed_at', True), ('confirmed_at', float('nan')),
    ('confirmed_at', float('inf')), ('confirmed_at', 5), ('confirmed_at', 119.9996),
    ('initial_wall_ns', True), ('initial_wall_ns', 4_999_999_999),
    ('initial_wall_ns', 120_000_000_000), ('monotonic_elapsed_ns', 0),
    ('monotonic_elapsed_ns', 120_000_000_000), ('monotonic_elapsed_ns', 1.0),
    ('elapsed_ms', 114998),
])
def test_native_first_rejects_missing_or_conflicting_startup_clocks(native_first_clock, field, value):
    profile, co, sdk, root, summary = native_first_clock
    co['game_startup'][field] = value
    with pytest.raises(policy.Refusal):
        policy.check_timed_receipt(profile, co, sdk, root, lambda: summary)


def save(run, relative, value):
    path = run / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


@pytest.fixture
def local_components(tmp_path, request):
    offset = getattr(request, 'param', 0)
    root = dict(pid=41, birth_filetime=policy.EPOCH * policy.TICKS + 50_000_000 + offset // 100,
                exit_filetime=policy.EPOCH * policy.TICKS + 200_000_000 + offset // 100, in_copy=True)
    key = '00000000-0000-4000-8000-000000000001'
    names = ('private/coexistence-preloaded.json', 'coexistence/capture/framework-loader.json')
    origin = save(tmp_path, 'private/root-created.json', root)
    save(tmp_path, names[0], dict(run_id=key, root=root))
    loader = dict(pid=41, creation_time=root['birth_filetime'], watch=False,
                  stage='framework_ready', success=True, phase=4)
    save(tmp_path, names[1], loader)
    co = save(tmp_path, 'coexistence-result.json', dict(
        framework_loader=loader, game_startup=dict(confirmed_at=6.0 + offset / 1_000_000_000)))
    proof = dict(run_id=key, pid=41, birth_filetime=root['birth_filetime'],
                 started_ns=5_100_000_000 + offset, ready_ns=5_500_000_000 + offset,
                 receipts={name: policy.sha(tmp_path / name) for name in names})
    save(tmp_path, 'private/local-components-ready.json', proof)
    progress = tmp_path / 'private/startup-progress.jsonl'
    progress.write_text('\n'.join(json.dumps(row) for row in (
        dict(phase='prepare', state='entered', ns=0), dict(phase='startup', state='completed'))))
    for name, stamp in zip(names, (5_300_000_000, 5_400_000_000)):
        stamp += offset
        os.utime(tmp_path / name, ns=(stamp, stamp))
    return tmp_path, key, root, {'coexistence-result.json': co,
                                'private/root-created.json': origin}, {}, proof


def test_native_first_requires_process_bound_component_receipts(local_components):
    run, key, root, files, digests, _ = local_components
    policy.check_local_components(run, key, root, files, digests)
    assert set(files) == {'coexistence-result.json', 'private/root-created.json',
                          'private/coexistence-preloaded.json',
                          'coexistence/capture/framework-loader.json',
                          'private/local-components-ready.json', 'private/startup-progress.jsonl'}
    assert all(policy.sha(files[name]) == digest for name, digest in digests.items())


@pytest.mark.parametrize('ready_ns', [
    5_299_999_900,  # Before the preload receipt.
    5_399_999_900,  # Before the framework receipt.
    6_000_000_100,  # After lobby confirmation.
    7_200_000_000,  # After the first replay command at 7 s.
])
def test_native_first_refuses_components_ready_outside_framework_to_lobby_window(
        local_components, ready_ns):
    run, key, root, files, digests, proof = local_components
    proof['ready_ns'] = ready_ns
    save(run, 'private/local-components-ready.json', proof)
    with pytest.raises(policy.Refusal, match='local_component_times'):
        policy.check_local_components(run, key, root, files, digests)


@pytest.mark.parametrize('ready_ns', [5_400_000_000, 6_000_000_000])
def test_native_first_accepts_equal_framework_or_lobby_boundaries(local_components, ready_ns):
    run, key, root, files, digests, proof = local_components
    proof['ready_ns'] = ready_ns
    save(run, 'private/local-components-ready.json', proof)
    policy.check_local_components(run, key, root, files, digests)


@pytest.mark.parametrize('local_components', [1_797_285_300_000_000_000], indirect=True)
@pytest.mark.parametrize('edge,delta,valid', [
    ('framework', -100, False), ('framework', 0, True),
    ('lobby', 100, False), ('lobby', 0, True),
])
def test_native_first_keeps_component_order_at_epoch_tick_precision(
        local_components, edge, delta, valid):
    run, key, root, files, digests, proof = local_components
    boundary = ((run / 'coexistence/capture/framework-loader.json').stat().st_mtime_ns
                if edge == 'framework' else 1_797_285_306_000_000_000)
    proof['ready_ns'] = boundary + delta
    save(run, 'private/local-components-ready.json', proof)
    if valid:
        policy.check_local_components(run, key, root, files, digests)
    else:
        with pytest.raises(policy.Refusal, match='local_component_times'):
            policy.check_local_components(run, key, root, files, digests)


@pytest.mark.parametrize('local_components', [1_797_285_333_000_000_000], indirect=True)
@pytest.mark.parametrize('confirmed,valid', [
    ('1797285339.0473944', False),
    ('1797285339.0473945', True),
    ('1797285339.0473946', True),
    ('0', False), ('-1', False),
    ('"1797285339.0473945"', False),
])
def test_native_first_preserves_raw_json_lobby_ticks(local_components, confirmed, valid):
    run, key, root, files, digests, proof = local_components
    # These distinct JSON numbers collapse to the same float at epoch scale.
    assert json.loads('1797285339.0473944') == json.loads('1797285339.0473945')
    co = policy.read(files['coexistence-result.json'])
    co['game_startup']['confirmed_at'] = 'RAW_CLOCK'
    files['coexistence-result.json'].write_text(
        json.dumps(co).replace('"RAW_CLOCK"', confirmed), encoding='utf-8')
    proof['ready_ns'] = 1_797_285_339_047_394_500
    save(run, 'private/local-components-ready.json', proof)
    if valid:
        assert policy.check_local_components(run, key, root, files, digests) == Decimal(confirmed)
    else:
        with pytest.raises(policy.Refusal, match='local_component_times'):
            policy.check_local_components(run, key, root, files, digests)


@pytest.mark.parametrize('confirmed', [None, True, float('nan'), float('inf')])
def test_native_first_requires_a_finite_lobby_clock_for_component_order(local_components, confirmed):
    run, key, root, files, digests, _ = local_components
    co = policy.read(files['coexistence-result.json'])
    co['game_startup']['confirmed_at'] = confirmed
    save(run, 'coexistence-result.json', co)
    with pytest.raises(policy.Refusal, match='local_component_times'):
        policy.check_local_components(run, key, root, files, digests)


@pytest.mark.parametrize('entrypoint', ['saved', 'inspect'])
@pytest.mark.parametrize('case,reason', [
    ('original', 'after_clocks'), ('equal_lobby', 'after_clocks'),
    ('controller_conflict', 'contradictory_startup_order'),
    ('summary_conflict', 'contradictory_startup_order'),
    ('ready_conflict', 'ready_mismatch'),
    ('ready_type', 'ready_mismatch'),
    ('lobby_after_capture', 'contradictory_startup_order'),
])
def test_both_paths_preserve_capture_json_ticks(tmp_path, monkeypatch, entrypoint, case, reason):
    from acceptance.local_runtime import ark41_offline as offline, sk5_data_audit as data

    key = '00000000-0000-4000-8000-000000000001'
    runs = tmp_path / 'runs'
    run = policy.attempt_path(runs, key)
    capture, earlier = '1797285510.0248592', '1797285510.0248591'
    assert json.loads(capture) == json.loads(earlier)
    root = dict(pid=41, birth_filetime=(policy.EPOCH + 1797285500) * policy.TICKS,
                exit_filetime=(policy.EPOCH + 1797285550) * policy.TICKS, exit_code_hex=policy.ZERO)

    def write(name, value, clock=capture, lobby=earlier):
        path = save(run, name, value)
        path.write_text(path.read_text(encoding='utf-8').replace('"CAPTURE_CLOCK"', clock)
                        .replace('"LOBBY_CLOCK"', lobby), encoding='utf-8')
        return policy.sha(path)

    write('attempt.json', dict(run_id=key, reserved_utc='2026-12-14T21:58:19Z'))
    digest = write('plan.json', dict(run_id=key, coexistence=dict(
        candidate_sha256=policy.TIMED_PROFILE[1])))
    check = dict(run_id=key, plan_sha256=digest)
    check_sha = write('private/host-process-check.json', check)
    sdk = dict(run_id=key, root=root, plan_sha256=digest, runtime_ready=True, first_error=None,
               host_process_check=check, host_process_check_sha256=check_sha,
               observer_start_timing=dict(limit_s=120, elapsed_ms=100, deadline_fired=False))
    sdk_sha = write('sdk-route-summary.json', sdk)
    first = 1_797_285_511_000_000_000
    co = dict(run_id=key, root=root, plan_sha256=digest, error=None, capture_errors=[],
              capture_thread_stopped=True, framework_loader=dict(success=True, phase=4),
              normal_terminal='unverified', sandbox_leave_observed=True,
              arkpie_ready=dict(started_at='CAPTURE_CLOCK', event_observation=True),
              stages=[{}, dict(command='replay start scenario.json', issued_ns=first)],
              rounds=[dict(started_ns=first)], game_startup=dict(
                  state='ready', limit_s=120, elapsed_ms=10025, confirmed_at='LOBBY_CLOCK',
                  initial_wall_ns=1_797_285_501_000_000_000, monotonic_elapsed_ns=9_000_000_000))
    clock = earlier if case in ('controller_conflict', 'lobby_after_capture') else capture
    lobby = capture if case in ('equal_lobby', 'lobby_after_capture') else earlier
    write('coexistence-result.json', co, clock=clock, lobby=lobby)
    ready = dict(co['arkpie_ready'], event_observation=1) if case == 'ready_type' else co['arkpie_ready']
    write('coexistence/capture/READY.json', ready,
          clock=earlier if case in ('ready_conflict', 'lobby_after_capture') else capture)
    write('coexistence/capture/summary.json', dict(started_at='CAPTURE_CLOCK'),
          clock=earlier if case in ('summary_conflict', 'lobby_after_capture') else capture)
    write('private/host-bootstrap.json', dict(run_id=key, root=root, processes=[],
          forced_root_termination=False, sdk_route_summary_sha256=sdk_sha))
    write('private/root-created.json', root)
    write('private/sdk-route-stop-request.json', dict(run_id=key, **root))
    write('private/coexistence-business-ready.json', {})
    profile = dict(controller='a' * 64, timed_files={
        'collector/acceptance/local_runtime/game_startup.py': policy.UTC_CLOCK})
    monkeypatch.setattr(policy, 'check_profile', lambda *a: profile)
    monkeypatch.setattr(policy, 'classify_tree', lambda *a: 'clean')
    monkeypatch.setattr(offline, 'verify_retained_package', lambda *a: 0)
    monkeypatch.setattr(policy, 'check_business', lambda *a: None)
    monkeypatch.setattr(policy, 'check_controller', lambda *a: None)
    monkeypatch.setattr(policy, 'verify_execution', lambda *a: None)
    # The profile's frozen file has already been verified by check_profile.
    write('collector/acceptance/local_runtime/game_startup.py', {})
    profile['timed_files']['collector/acceptance/local_runtime/game_startup.py'] = policy.sha(
        run / 'collector/acceptance/local_runtime/game_startup.py')
    monkeypatch.setattr(policy, 'UTC_CLOCK', profile['timed_files'][
        'collector/acceptance/local_runtime/game_startup.py'])

    def after_clocks(*args, **kwargs):
        raise policy.Refusal('after_clocks')

    monkeypatch.setattr(data, 'audit', after_clocks)
    monkeypatch.setattr(policy, 'check_service', after_clocks)
    if entrypoint == 'saved':
        result = offline.check_saved_run(run, key, tmp_path / 'game', profile='ark41-next-battle')
        assert result['reason'] == reason and result['accepted'] is False
        assert not result.get('data_intact')
    else:
        with pytest.raises(policy.Refusal, match=reason):
            policy.inspect(runs, tmp_path / 'services', key, 'ark41-next-battle')


@pytest.mark.parametrize('summary_clock,wall,reason', [
    ('1797285510.0248592', '1797285510.0248592', 'incomplete_rounds'),
    ('1797285510.0248591', '1797285510.0248592', 'capture_start_mismatch'),
    ('1797285510.0248592', '1797285510.0248591', 'capture_start_mismatch'),
])
def test_journal_metadata_keeps_exact_start_and_wall_clocks(summary_clock, wall, reason):
    from acceptance.local_runtime import sk5_data_audit as data
    from test_sk5_data_audit import fixture

    args = fixture()
    # Isolate the first metadata row; a consistent row reaches the later,
    # independent incomplete-rounds check, while conflicts fail immediately.
    row = json.loads(args[0].splitlines()[0])
    row.update(wall='WALL')
    row['data']['started_at'] = 'START'
    args[0] = (json.dumps(row).replace('"WALL"', wall).replace('"START"', '1797285510.0248592') + '\n').encode()
    args[1]['arkpie_ready']['started_at'] = Decimal(summary_clock)
    args[3]['started_at'] = Decimal(summary_clock)
    args[-1] = 1_797_285_512_000_000_000
    with pytest.raises(data.Refused, match=reason):
        data.check_stream(*args)


def test_precise_receipt_decoding_keeps_other_numeric_types(tmp_path):
    from acceptance.local_runtime import sk5_data_audit as data

    raw = ('{"started_at":1797285510.0248591,"arkpie_ready":{"started_at":1797285510.0248592},'
           '"game_startup":{"confirmed_at":1797285510.0248591,"elapsed_ms":10025},'
           '"samples":412,"ratio":0.1,"values":[0.1,true],"error":null}')
    path = tmp_path / 'receipt.json'
    path.write_text(raw, encoding='utf-8')
    for value in (policy.read(path, exact_clocks=True), data.decode(raw, exact_clocks=True)):
        assert value['started_at'] < value['arkpie_ready']['started_at']
        assert value['game_startup']['confirmed_at'] == value['started_at']
        assert type(value['samples']) is type(value['game_startup']['elapsed_ms']) is int
        assert type(value['ratio']) is type(value['values'][0]) is float
        assert value['values'][1] is True and value['error'] is None


@pytest.mark.parametrize('case', ['run', 'pid', 'birth', 'digest', 'reversed', 'before_birth',
                                  'after_exit', 'duration', 'boolean_time', 'incomplete_progress',
                                  'missing_component'])
def test_native_first_refuses_unbound_or_incomplete_local_components(local_components, case):
    run, key, root, files, digests, proof = local_components
    if case in ('run', 'pid', 'birth', 'digest'):
        field, value = {'run': ('run_id', 'wrong'), 'pid': ('pid', 42),
                        'birth': ('birth_filetime', root['birth_filetime'] + 1),
                        'digest': ('receipts', {})}[case]
        proof[field] = value
    elif case == 'reversed':
        proof['ready_ns'] = proof['started_ns'] - 1
    elif case == 'before_birth':
        proof['started_ns'] = 4_999_999_999
    elif case == 'after_exit':
        proof['ready_ns'] = 20_000_000_000
    elif case == 'duration':
        proof['ready_ns'] = proof['started_ns'] + 12_000_000_001
    elif case == 'boolean_time':
        proof['ready_ns'] = True
    elif case == 'incomplete_progress':
        (run / 'private/startup-progress.jsonl').write_text('{}')
    else:
        (run / 'coexistence/capture/framework-loader.json').unlink()
    save(run, 'private/local-components-ready.json', proof)
    with pytest.raises(policy.Refusal):
        policy.check_local_components(run, key, root, files, digests)


@pytest.fixture
def first_timeline(tmp_path):
    raw = dict(revision=9, active=True, recording=True, damage_hits=[dict(frame=769, value=153)])
    path = save(tmp_path, 'coexistence/capture/first-timeline.json', raw)
    proof = dict(revision=9, checks=1, source_ns=20, status_ns=30, saved_ns=40, frame=780,
                 battle_id='battle1', native_session='native1', battle='1', hits=1, sha256=policy.sha(path))
    co = dict(first_timeline_capture=proof,
              rounds=[dict(battle_id='battle1', native_session='native1', started_ns=10,
                           hit_status=dict(mtime_ns=25, frame=775, damage=dict(battle='1', events='1')))],
              sandbox_leaves=[dict(battle_id='battle1', issued_ns=50,
                                   status=dict(frame=790, damage=dict(events='1')))])
    return tmp_path, co


def test_first_timeline_capture_is_saved_before_issuing_leave(first_timeline):
    run, co = first_timeline
    policy.check_first_capture(run, co)


@pytest.mark.parametrize('field,value', [
    ('battle_id', 'other'), ('native_session', 'other'), ('battle', '2'), ('sha256', 'bad'),
    ('revision', 8), ('checks', 0), ('source_ns', 10), ('saved_ns', 51), ('status_ns', 24),
    ('frame', 774), ('frame', 804), ('hits', 2), ('hits', True),
])
def test_first_timeline_capture_rejects_foreign_stale_or_late_evidence(first_timeline, field, value):
    run, co = first_timeline
    co['first_timeline_capture'][field] = value
    with pytest.raises(policy.Refusal):
        policy.check_first_capture(run, co)
