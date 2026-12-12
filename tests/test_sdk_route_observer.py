from contextlib import contextmanager
import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from acceptance.local_runtime import sdk_route_observer as observer
from acceptance.local_runtime.sdk_route_client import OwnedRootApi, validate_frozen


def policy():
    return {'schema': 1, 'candidate': True, 'routes': [{
        'original': 'https://fixture.invalid/version?appcode=80',
        'local': 'http://127.0.0.1:18080/version'}]}


@pytest.mark.parametrize('target', ['https://127.0.0.1:18080/version', 'http://localhost:18080/version',
                                    'http://127.0.0.1:18080@external.invalid/version',
                                    'http://127.0.0.1:0/version', 'http://127.0.0.1:18080/version?token=secret'])
def test_policy_cannot_redirect_to_an_external_or_implicit_endpoint(target):
    value = policy()
    value['routes'][0]['local'] = target
    with pytest.raises(ValueError): observer.policy_digest(value)


def test_duplicate_originals_are_rejected_and_capture_only_policy_is_explicit_candidate():
    value = policy()
    value['routes'].append(value['routes'][0].copy())
    with pytest.raises(ValueError, match='duplicate'): observer.policy_digest(value)
    assert len(observer.policy_digest({'schema': 1, 'candidate': True, 'routes': []})) == 64


def test_public_evidence_has_no_raw_query_or_unknown_file_path():
    receipt = {'events': [{'kind': 'version_url', 'private_original': 'https://host/path?token=private',
                           'original': {'target': 'https://host/path', 'sha256': 'digest'}},
                          {'kind': 'file_read', 'private_file': 'sdkdata/account-secret.bin', 'file': 'sha256:abc'}]}
    public = observer.public_receipt(receipt)
    assert 'private' not in json.dumps(public)
    assert receipt['events'][0]['private_original'].endswith('token=private')


def test_owned_api_never_discovers_or_opens_a_foreign_or_preexisting_root():
    api = OwnedRootApi.__new__(OwnedRootApi)
    api.pid = None
    api.api = SimpleNamespace(open_process=lambda *args: pytest.fail('foreign process was opened'))
    assert api.named_processes() == []
    with pytest.raises(RuntimeError, match='foreign'): api.open_process(123, 0x43a)
    with pytest.raises(RuntimeError, match='preexisting'):
        api.bind({'owner_pid': os.getppid(), 'birth_filetime': 100, 'pid': 123}, 101)


@pytest.mark.parametrize('fault', ['expired', 'bundle_changed', 'python_changed', 'game_changed', 'unreserved'])
def test_frozen_controller_rejects_changed_inputs_before_any_process_api(tmp_path, monkeypatch, fault):
    game = tmp_path / 'game'; game.mkdir()
    files = {}
    for index in range(17):
        path = game / str(index); path.write_bytes(bytes([index]))
        files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    bundle = tmp_path / 'controller.py'; bundle.write_text('frozen source')
    python = tmp_path / 'python.exe'; python.write_bytes(b'pinned Python')
    (tmp_path / 'attempt.json').write_text('{}')
    plan = {'files': files, 'sdk_route': {'game_root': str(game), 'expires_unix_ms': 2000,
        'bundle_files': {bundle.name: hashlib.sha256(bundle.read_bytes()).hexdigest()},
        'python_files': {str(python): hashlib.sha256(python.read_bytes()).hexdigest()}}}
    monkeypatch.setattr('acceptance.local_runtime.sdk_route_client.time.time', lambda: 1)
    if fault == 'expired': plan['sdk_route']['expires_unix_ms'] = 500
    if fault == 'bundle_changed': bundle.write_text('changed')
    if fault == 'python_changed': python.write_bytes(b'changed')
    if fault == 'game_changed': (game / '16').write_bytes(b'changed')
    if fault == 'unreserved': (tmp_path / 'attempt.json').unlink()
    path = tmp_path / 'plan.json'; path.write_text(json.dumps(plan))
    with pytest.raises(ValueError): validate_frozen(tmp_path, hashlib.sha256(path.read_bytes()).hexdigest())


def test_script_unload_timeout_retains_ownership_until_detach(monkeypatch):
    @contextmanager
    def no_rpc(*args): yield
    monkeypatch.setattr(observer, 'bounded_rpc', no_rpc)
    class InvalidOperation(Exception): pass
    class Transport(Exception): pass
    session = SimpleNamespace(is_detached=False)
    sdk = observer.SdkRouteScript(session, {}, frida=SimpleNamespace(
        InvalidOperationError=InvalidOperation, TransportError=Transport))
    def timeout(): raise TimeoutError('native frame still pending')
    script = SimpleNamespace(exports_sync=SimpleNamespace(stop=lambda: None), unload=timeout)
    sdk.script = script
    with pytest.raises(TimeoutError): sdk.close()
    assert sdk.script is script
    session.is_detached = True
    sdk.close()
    assert sdk.script is None


def test_partial_native_record_is_not_mistaken_for_a_failed_launch(tmp_path, monkeypatch):
    from acceptance.local_runtime import sdk_route_client as client
    path = tmp_path / 'root-created.json'
    path.write_text('{')
    monkeypatch.setattr(client.time, 'sleep', lambda _: path.write_text('{"pid":123,"birth_filetime":456}'))
    assert client.wait_native_record(path, client.time.monotonic() + 1) == {'pid': 123, 'birth_filetime': 456}


def covered_observation():
    def entry(module, name, installed, first, **extra):
        return {'module':module,'name':name,'installed_sequence':installed,'first_call_sequence':first,
                'target_verified':True,'coverage':'covered','call_count':1,**extra}
    return {'watcher_armed':True,'ready':True,'pending':[],'failed':None,'coverage_gaps':[],
        'modules':[{'name':'SDK.dll','stage':'installed'},{'name':'GameAssembly.dll','stage':'installed'}],
        'entries':[entry('SDK.dll','InitLibrary',2,3,sdk_init=True),
                   entry('GameAssembly.dll','LoadExtraConfig',4,5,return_kind='configuration'),
                   entry('GameAssembly.dll','BuildVersionUrl',7,8,return_kind='url')],
        'events':[{'sequence':1,'kind':'watcher_armed'},
                  {'sequence':6,'kind':'configuration','module':'GameAssembly.dll','name':'LoadExtraConfig'},
                  {'sequence':9,'kind':'version_url','module':'GameAssembly.dll','name':'BuildVersionUrl'},
                  {'sequence':10,'kind':'ready'}]}


def test_ready_without_verified_entry_facts_is_not_complete_measurement():
    from acceptance.local_runtime.sdk_route_client import measurement_coverage
    assert measurement_coverage({'events':[{'sequence':1,'kind':'ready'}]})['measurement_complete'] is False


def test_covered_sdk_call_before_full_target_ready_is_valid():
    from acceptance.local_runtime.sdk_route_client import measurement_coverage
    observed = covered_observation()
    assert observed['entries'][0]['first_call_sequence'] < observed['events'][-1]['sequence']
    assert measurement_coverage(observed)['measurement_complete'] is True
    observed['ready'] = False
    observed['pending'] = ['future-sdk.dll']
    flags = measurement_coverage(observed)
    assert flags['early_sdk_entry_observed'] and not flags['measurement_complete']
    assert flags['coverage_gaps'] == []


@pytest.mark.parametrize('fault',['first_before_hook','unverified_target','known_gap','return_before_entry'])
def test_entry_coverage_missing_or_unverified_is_not_repaired_by_global_ready(fault):
    from acceptance.local_runtime.sdk_route_client import measurement_coverage
    observed = covered_observation()
    if fault == 'first_before_hook': observed['entries'][0]['first_call_sequence'] = 1
    if fault == 'unverified_target': observed['entries'][0]['target_verified'] = False
    if fault == 'known_gap': observed['coverage_gaps'] = [{'module':'SDK.dll','evidence':'initial_module_present'}]
    if fault == 'return_before_entry': observed['events'][1]['sequence'] = 1
    assert measurement_coverage(observed)['measurement_complete'] is False


def test_unobserved_optional_entry_stays_unknown_instead_of_inferred_missing():
    from acceptance.local_runtime.sdk_route_client import measurement_coverage
    observed = covered_observation()
    observed['entries'].append({'module':'SDK.dll','name':'OptionalSetup','target_verified':True,
        'installed_sequence':2,'first_call_sequence':None,'coverage':'await_first_call'})
    result = measurement_coverage(observed)
    assert result['measurement_complete'] and result['coverage_gaps'] == []
    assert result['unobserved_entries'] == ['SDK.dll!OptionalSetup']


def test_rebuild_command_uses_powershell_literal_paths_without_backslash_escaping():
    from acceptance.local_runtime.prepare_sdk_route import ps_literal
    assert ps_literal('D:\\folder with space\\package.ps1') == "'D:\\folder with space\\package.ps1'"
    assert ps_literal("a'b") == "'a''b'"


def test_changed_script_is_rejected_before_session_creation():
    value = policy()
    binding = {'policy': value, 'policy_sha256': observer.policy_digest(value), 'script_sha256': '0' * 64}
    session = SimpleNamespace(create_script=lambda *args, **kwargs: pytest.fail('changed script reached Frida'))
    sdk = observer.SdkRouteScript(session, binding, frida=None)
    with pytest.raises(ValueError, match='frozen_script_hash_mismatch'):
        sdk.start()


def scripted_session(monkeypatch, kinds):
    @contextmanager
    def no_rpc(*args): yield
    monkeypatch.setattr(observer, 'bounded_rpc', no_rpc)
    value = policy()
    binding = {'policy': value, 'policy_sha256': observer.policy_digest(value),
               'script_sha256': hashlib.sha256(observer.SCRIPT.read_bytes()).hexdigest(),
               'pid': 123, 'run_id': 'owned-run'}
    class Script:
        def on(self, name, handler): self.handler = handler
        def load(self):
            for kind in kinds:
                if kind == 'js_error':
                    self.handler({'type':'error','description':'fixture JS exception'}, None)
                else:
                    payload = {key:binding[key] for key in ('pid','run_id','policy_sha256')}
                    payload.update(type=kind,code='entry_coverage_missing')
                    self.handler({'type':'send','payload':payload}, None)
    return observer.SdkRouteScript(SimpleNamespace(create_script=lambda *a, **k: Script()), binding, frida=None)


def test_progress_before_armed_is_not_ready_or_a_protocol_error(monkeypatch):
    import time
    sdk = scripted_session(monkeypatch, ['sdk_route_progress','sdk_route_armed','sdk_route_progress','sdk_route_ready'])
    sdk.start()
    assert sdk.armed and not sdk.ready
    sdk.wait_ready(time.monotonic()+.1)
    assert sdk.ready


@pytest.mark.parametrize('kind, message', [('sdk_route_failed','entry_coverage_missing'),('js_error','sdk_route_script_error')])
def test_failed_or_js_error_before_armed_is_reported_immediately(monkeypatch, kind, message):
    sdk = scripted_session(monkeypatch, ['sdk_route_progress',kind])
    with pytest.raises(RuntimeError,match=message): sdk.start()
    assert not sdk.armed and not sdk.ready and sdk.fatal.is_set()


def test_armed_without_modules_reports_module_deadline_without_fake_ready(monkeypatch):
    import time
    sdk = scripted_session(monkeypatch,['sdk_route_armed'])
    sdk.start()
    with pytest.raises(TimeoutError,match='sdk_route_module_deadline'):
        sdk.wait_ready(time.monotonic()+.01)
    assert sdk.armed and not sdk.ready


def test_public_private_prefix_is_removed_recursively():
    raw = {'events':[{'network':{'public':'safe','private_target':'https://host/path?secret=private'},
        'private_network_targets':{'routerUrl':'private'},'nested':[{'private_token':'private','type':'string'}]}]}
    public = observer.public_receipt(raw)
    assert 'private' not in json.dumps(public)
    assert public['events'][0]['nested'] == [{'type':'string'}]
    assert raw['events'][0]['private_network_targets'] == {'routerUrl':'private'}


@pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell child environment')
def test_preparer_child_ignores_inherited_conflicting_utility_module(tmp_path, monkeypatch):
    import subprocess
    from acceptance.local_runtime.prepare_sdk_route import windows_powershell_env
    shadow = tmp_path/'Microsoft.PowerShell.Utility'; shadow.mkdir()
    (shadow/'Microsoft.PowerShell.Utility.psd1').write_text(
        "@{ModuleVersion='99.0.0';RootModule='missing.psm1';FunctionsToExport=@('Get-FileHash')}")
    monkeypatch.setenv('PSModulePath',str(tmp_path))
    parent = dict(os.environ)
    shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    data = tmp_path/'payload'; data.write_bytes(b'frozen')
    script = "$ErrorActionPreference='Stop'; (Get-FileHash -LiteralPath '"+str(data).replace("'","''")+"' -Algorithm SHA256).Hash"
    command = [str(shell),'-NoProfile','-Command',script]
    broken = subprocess.run(command,env=parent,capture_output=True,text=True,timeout=10)
    assert broken.returncode != 0 and 'Get-FileHash' in broken.stderr
    fixed_env = windows_powershell_env()
    assert dict(os.environ) == parent
    assert len([key for key in fixed_env if key.upper()=='PSMODULEPATH']) == 1
    assert str(tmp_path) not in fixed_env['PSModulePath']
    fixed = subprocess.run(command,env=fixed_env,capture_output=True,text=True,timeout=10)
    assert fixed.returncode == 0, fixed.stderr
    assert fixed.stdout.strip().lower() == hashlib.sha256(b'frozen').hexdigest()


def test_native_attach_failure_retains_precise_rpc_stage(monkeypatch):
    import sys
    @contextmanager
    def no_rpc(*args): yield
    monkeypatch.setattr(observer, 'bounded_rpc', no_rpc)
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace())
    def attach(*args, **kwargs):
        raise TimeoutError('attach RPC timed out')
    record = {'pid':123, 'created':456}
    runtime = SimpleNamespace(wait_ready=lambda *a: record, _alive=lambda r:True,
        _module_present=lambda r:True, _reserve_observer=lambda *a:None,
        _connect=lambda *a:(None, SimpleNamespace(attach=attach), None))
    session = observer.RuntimeSdkRouteSession(runtime, {'pid':123,'created':'456'})
    with pytest.raises(TimeoutError, match='attach RPC'):
        session.start()
    assert session.start_phase == 'device.attach_native'
    assert session.observer is None and session.reserved


def test_observed_windows_query_has_an_explicit_platform_adapter():
    original = 'https://launcher.hypergryph.com/api/game/get_latest?appcode=fixture&channel=default&version=80.0.0&platform=Windows&sub_channel=1&source=game'
    value = {'schema':1,'candidate':True,'routes':[{'original':original,
        'local':'http://127.0.0.1:18080/api/game/get_latest?platform=Windows'}]}
    assert observer.policy_digest(value)
    for fault in ('platform=Android','platform=Windows&token=secret'):
        bad = copy.deepcopy(value)
        bad['routes'][0]['local'] = 'http://127.0.0.1:18080/api/game/get_latest?'+fault
        with pytest.raises(ValueError): observer.policy_digest(bad)
    bad = copy.deepcopy(value)
    bad['routes'][0]['original'] = original.replace('launcher.hypergryph.com','unregistered.invalid')
    with pytest.raises(ValueError): observer.policy_digest(bad)


@pytest.mark.parametrize('router',['https://127.0.0.1:18080/','http://external.invalid/','http://127.0.0.1:18080/?secret=x','http://127.0.0.1:65536/'])
def test_extra_config_patch_only_allows_a_pinned_loopback_root(router):
    value=policy(); value['extra_config']={'sha256':'a'*64,'router_url':router}
    with pytest.raises(ValueError): observer.policy_digest(value)


def test_sdk_app_config_preserves_its_observed_required_query():
    source='https://as.hypergryph.com/app/v1/config?appCode=0123456789abcdef&platform=3'
    local='http://127.0.0.1:18080/app/v1/config?appCode=0123456789abcdef&platform=3'
    value={'schema':1,'candidate':True,'routes':[{'original':source,'local':local}]}
    assert observer.policy_digest(value)
    for bad in (local.split('?')[0],local.replace('platform=3','platform=2'),local+'&token=secret'):
        value['routes'][0]['local']=bad
        with pytest.raises(ValueError): observer.policy_digest(value)


@pytest.mark.parametrize('local_suffix', ['', '?token=ffffffffffffffffffffffffffffffff', '?token=0123456789abcdef0123456789abcdef&extra=1'])
def test_observed_agreement_token_query_is_never_dropped_or_changed(local_suffix):
    original='https://as.hypergryph.com/u8/user/info/v2/agreement_version?token=0123456789abcdef0123456789abcdef'
    policy={'schema':1,'candidate':True,'routes':[{'original':original,'local':'http://127.0.0.1:18080/u8/user/info/v2/agreement_version'+local_suffix}]}
    with pytest.raises(ValueError): observer.validate_policy(policy)

def test_observed_agreement_token_query_can_be_exactly_preserved():
    path='/u8/user/info/v2/agreement_version?token=0123456789abcdef0123456789abcdef'
    observer.validate_policy({'schema':1,'candidate':True,'routes':[{'original':'https://as.hypergryph.com'+path,'local':'http://127.0.0.1:18080'+path}]})


def business_receipt():
    observed = covered_observation()
    rows = [
        {'kind': 'network_response', 'returned': True, 'synthetic_game_network_ready': True},
        {'kind': 'managed_sdk_login_result', 'accepted': True, 'code_matches_synthetic': True},
        {'kind': 'u8_auth_completed', 'accepted': True},
        {'kind': 'game_response_consumed', 'boundary': 'game_login_response', 'accepted': True},
        {'kind': 'game_response_consumed', 'boundary': 'game_sync_response', 'accepted': True},
        {'kind': 'game_local_player_ready', 'login_accepted': True, 'sync_accepted': True},
        {'kind': 'game_home_requested', 'login_accepted': True, 'sync_accepted': True},
    ]
    observed['events'] += [dict(row, sequence=index) for index, row in enumerate(rows, 11)]
    return {'observation': observed, 'first_error': None, 'script_error': None,
            'cleanup_errors': [], 'root_exit_confirmed_before_release': True,
            'run_id': 'owned-run', 'plan_sha256': 'a' * 64, 'root': {'pid': 5160, 'created': '123'},
            'host_process_check': {'run_id': 'owned-run', 'plan_sha256': 'a' * 64,
                'root': {'pid': 5160, 'birth_filetime': 123}, 'root_only_stop': 'exit_confirmed',
                'unresolved_descendants': {}, 'unregistered_descendants': {}, 'exit_code': 0,
                'process_start_coverage': {'source': 'job_completion_port_and_accounting', 'complete': True,
                    'root_pid': 5160, 'root_birth_filetime': '123', 'armed_filetime': '122', 'total_processes': 1,
                    'observed_starts': 1, 'active_processes': 0}}}


def test_local_ready_requires_business_consumption_not_measurement_alone():
    from acceptance.local_runtime.sdk_route_client import local_ready_evidence
    receipt = business_receipt()
    assert local_ready_evidence(receipt, normal_game_startup=True)['runtime_ready']
    assert not local_ready_evidence(receipt, normal_game_startup=False)['runtime_ready']
    receipt['observation']['events'] = receipt['observation']['events'][:4]
    assert not local_ready_evidence(receipt, normal_game_startup=True)['runtime_ready']


@pytest.mark.parametrize('fault', ['missing', 'run', 'plan', 'pid', 'birth', 'root_alive',
                                  'unresolved', 'unregistered', 'missing_registration', 'failed', 'null_exit', 'false_exit',
                                  'missing_coverage', 'incomplete_coverage', 'coverage_pid', 'coverage_birth',
                                  'missing_event', 'active_process', 'empty_count', 'late_arm', 'missing_arm', 'false_active'])
def test_local_ready_requires_same_round_host_process_verdict(fault):
    from acceptance.local_runtime.sdk_route_client import local_ready_evidence
    receipt = business_receipt()
    check = receipt['host_process_check']
    if fault == 'missing': receipt.pop('host_process_check')
    if fault == 'run': check['run_id'] = 'previous-run'
    if fault == 'plan': check['plan_sha256'] = 'b' * 64
    if fault == 'pid': check['root']['pid'] += 1
    if fault == 'birth': check['root']['birth_filetime'] += 1
    if fault == 'root_alive': check['root_only_stop'] = 'exit_unconfirmed'
    if fault == 'unresolved': check['unresolved_descendants'] = {'36548': 'native_parent_birth_or_image_mismatch'}
    if fault == 'unregistered': check['unregistered_descendants'] = {'36548': 'image_not_registered'}
    if fault == 'missing_registration': check.pop('unregistered_descendants')
    if fault == 'failed': check['exit_code'] = 1
    if fault == 'null_exit': check['exit_code'] = None
    if fault == 'false_exit': check['exit_code'] = False
    if fault == 'missing_coverage': check.pop('process_start_coverage')
    if fault == 'incomplete_coverage': check['process_start_coverage']['complete'] = False
    if fault == 'coverage_pid': check['process_start_coverage']['root_pid'] += 1
    if fault == 'coverage_birth': check['process_start_coverage']['root_birth_filetime'] = '124'
    if fault == 'missing_event': check['process_start_coverage']['observed_starts'] = 0
    if fault == 'active_process': check['process_start_coverage']['active_processes'] = 1
    if fault == 'empty_count': check['process_start_coverage']['total_processes'] = 0
    if fault == 'late_arm': check['process_start_coverage']['armed_filetime'] = '124'
    if fault == 'missing_arm': check['process_start_coverage'].pop('armed_filetime')
    if fault == 'false_active': check['process_start_coverage']['active_processes'] = False
    verdict = local_ready_evidence(receipt, normal_game_startup=True)
    assert not verdict['runtime_ready'] and not verdict['owned_process_tree_verified']


@pytest.mark.parametrize('fault', ['network', 'sdk_identity', 'u8', 'login', 'sync', 'player', 'home',
                                  'relogin', 'wrong_order', 'late_failure', 'root_alive', 'cleanup'])
def test_local_ready_rejects_missing_or_stale_business_evidence(fault):
    from acceptance.local_runtime.sdk_route_client import local_ready_evidence
    receipt = business_receipt()
    rows = receipt['observation']['events']
    if fault == 'network': rows[4]['returned'] = False
    if fault == 'sdk_identity': rows[5]['code_matches_synthetic'] = False
    for index, kind in enumerate(('u8', 'login', 'sync'), 6):
        if fault == kind: rows[index]['accepted'] = False
    if fault == 'player': rows[9]['sync_accepted'] = False
    if fault == 'home': rows[10]['login_accepted'] = False
    if fault == 'relogin': rows.append({'kind': 'game_response_consumed',
        'boundary': 'game_login_response', 'accepted': False, 'sequence': 18})
    if fault == 'wrong_order': rows[8]['sequence'] = 18
    if fault == 'late_failure': receipt['observation']['failed'] = 'unknown_sdk_target'
    if fault == 'root_alive': receipt['root_exit_confirmed_before_release'] = False
    if fault == 'cleanup': receipt['cleanup_errors'].append('release_failed')
    assert not local_ready_evidence(receipt, normal_game_startup=True)['runtime_ready']
