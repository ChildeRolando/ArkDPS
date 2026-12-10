"""Actual native/Frida SDK return-boundary matrix. Never starts or attaches a game."""
import argparse
from contextlib import nullcontext
from unittest.mock import patch
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from acceptance.local_runtime.frida_fixture import (http_fixture, read_fixture_line, rpc, HTTP_BODY)
from acceptance.local_runtime.sdk_route_inputs import fixture_descriptor, sha256, add_dispatch_helper
from acceptance.local_runtime.sdk_route_observer import SdkRouteScript, public_receipt, SCRIPT, policy_digest, canonical
from acceptance.local_runtime.serve import write_json
from native_pc.frida_runtime import FRIDA_VERSION, GADGET_NAME, GADGET_SHA256
from native_pc.probe_native_pc import WindowsApi, same_path

CASES = ('positive', 'empty_configuration', 'malformed_length', 'invalid_json', 'wrong_target',
         'late_ready', 'wrong_build', 'wrong_module', 'wrong_birth', 'expired_configuration', 'empty_object', 'late_module', 'network_fields_privacy', 'callback_burst', 'windows_query', 'router_override', 'router_hash_mismatch', 'qt_positive', 'qt_unknown', 'qt_api_fingerprint', 'qt_oversized', 'qt_app_query','qt_basic_query','qt_agreement_query','qt_agreement_missing_query','qt_agreement_changed_token','qt_agreement_extra_query', 'synthetic_login','synthetic_client_workflow','synthetic_sdk_auth','synthetic_u8_rejected','synthetic_u8_unknown','synthetic_bad_result','synthetic_unknown','synthetic_thread','synthetic_expired','synthetic_destroyed','synthetic_wrong_object','synthetic_wrong_method','synthetic_wrong_dialog')
EXPECTED = {'qt_api_fingerprint':'entry_fingerprint_mismatch','qt_oversized':'qt_request_api_failed', 'qt_unknown':'unknown_sdk_target', 'router_hash_mismatch':'unregistered_extra_configuration', 'empty_configuration': 'empty_configuration', 'malformed_length': 'malformed_string_length',
            'invalid_json': 'invalid_configuration_json', 'wrong_target': 'unknown_original_target',
            'late_ready': 'entry_coverage_missing', 'wrong_build': 'module_identity_mismatch',
            'wrong_module': 'module_identity_mismatch', 'wrong_birth': 'process_birth_mismatch',
            'expired_configuration': 'process_or_configuration_mismatch', 'empty_object': 'empty_configuration_shape',
            'candidate_capture_only': 'unknown_original_target', 'late_module': 'entry_coverage_missing'}
CALLS = ('SDK.InitLibrary', 'SDK.PreInit', 'SDK.GameUpdateInit', 'Client.InitSystems', 'SDK.LoadExtraConfigNative',
         'SDK.LoadExtraConfig', 'Client.ConfirmExtraConfig', 'Client.BuildVersionUrl')


APP_QUERY_SOURCE='https://as.hypergryph.com/app/v1/config?appCode=0123456789abcdef&platform=3'
APP_QUERY_PATH='/app/v1/config?appCode=0123456789abcdef&platform=3'
BASIC_QUERY_PATH='/user/info/v1/basic?token=0123456789abcdef0123456789abcdef'
BASIC_QUERY_SOURCE='https://as.hypergryph.com'+BASIC_QUERY_PATH
AGREEMENT_QUERY_PATH='/u8/user/info/v2/agreement_version?token=0123456789abcdef0123456789abcdef'
AGREEMENT_QUERY_SOURCE='https://as.hypergryph.com'+AGREEMENT_QUERY_PATH
AGREEMENT_REFUSALS=('qt_agreement_missing_query','qt_agreement_changed_token','qt_agreement_extra_query')

def one_case(frida, executable, gadget, work, case, policy, helper=None):
    case_root = work / case
    case_root.mkdir()
    nonce, token = secrets.token_hex(16), secrets.token_urlsafe(32)
    agreement_case=case=='qt_agreement_query' or case in AGREEMENT_REFUSALS
    native_case='qt_agreement_query' if agreement_case else case
    config = gadget.with_suffix('.config')
    with socket.socket() as reservation:
        reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
        write_json(config, {'interaction': {'type': 'listen', 'address': '127.0.0.1', 'port': port,
                                           'on_load': 'resume', 'on_port_conflict': 'fail', 'token': token}})
    child = session = observer = manager = None
    outcome = {'case': case, 'pass': False, 'runtime_ready': False, 'phase': 'launch_owned_fixture'}
    try:
        with (case_root / 'native.jsonl').open('wb') as stream, (case_root / 'native.stderr').open('wb') as errors:
            child = subprocess.Popen([str(executable), str(gadget), nonce, '1', native_case], cwd=case_root,
                stdin=subprocess.PIPE, stdout=stream, stderr=errors, creationflags=subprocess.CREATE_NO_WINDOW)
            identity = read_fixture_line(child, case_root / 'native.jsonl', 0)
            api = WindowsApi()
            birth, _ = api.process_times(int(child._handle))
            if (identity['pid'] != child.pid or identity['birth_filetime'] != birth
                    or child.poll() is not None or not same_path(api.image_path(int(child._handle)), executable)):
                raise RuntimeError('owned_handle_identity_mismatch')
            if case.startswith('synthetic_') or agreement_case or case in ('qt_positive','qt_app_query','qt_basic_query'):
                source = 'https://as.hypergryph.com/user/auth/v1/token_by_phone_password' if case.startswith('synthetic_') else AGREEMENT_QUERY_SOURCE if agreement_case else BASIC_QUERY_SOURCE if case=='qt_basic_query' else APP_QUERY_SOURCE if case=='qt_app_query' else 'https://sdk.fixture.invalid/app/v1/config?nonce=sdk-private'
                local = policy['routes'][0]['local'].split('/ark50-fixture')[0]+(AGREEMENT_QUERY_PATH if agreement_case else BASIC_QUERY_PATH if case=='qt_basic_query' else APP_QUERY_PATH) if agreement_case or case in ('qt_app_query','qt_basic_query') else policy['routes'][0]['local']
                policy = {**policy,'routes':[*policy['routes'],{'original':source,'local':local}]}
            if case.startswith('synthetic_'):
                import hashlib
                raw=b'{"networkOptions":{"routerUrl":""},"gameConfig":{"channel":"synthetic","env":"prod"}}'
                origin=policy['routes'][0]['local'].split('/ark50-fixture')[0]
                policy={**policy,'extra_config':{'sha256':hashlib.sha256(raw).hexdigest(),'router_url':origin+'/'},'routes':[*policy['routes'],{'original':BASIC_QUERY_SOURCE,'local':origin+BASIC_QUERY_PATH},{'original':'https://'+('unregistered.fixture.invalid' if case=='synthetic_u8_unknown' else 'u8.fixture.invalid')+'/user/v1/getToken','local':policy['routes'][0]['local']}]}
            binding = fixture_descriptor(executable, policy, int((time.time() + 120) * 1000))
            binding.update(pid=child.pid, created=str(birth), image_path=str(executable), run_id=nonce,
                           file_root=str(case_root), public_files=['sdk-' + nonce + '.bin'])
            if case in ('router_override','router_hash_mismatch'):
                import hashlib
                raw = b'{"networkOptions":{"routerUrl":""},"gameConfig":{"channel":"synthetic","env":"prod"}}'
                policy = {**policy, 'extra_config':{'sha256':hashlib.sha256(raw).hexdigest() if case=='router_override' else '0'*64,
                    'router_url':policy['routes'][0]['local'].split('/ark50-fixture')[0]+'/'}}
                binding = fixture_descriptor(executable, policy, int((time.time() + 120) * 1000))
                binding.update(pid=child.pid, created=str(birth), image_path=str(executable),run_id=nonce,
                               file_root=str(case_root),public_files=['sdk-'+nonce+'.bin'])
            if case.startswith('synthetic_'):
                if case=='synthetic_client_workflow': binding['normal_game_startup']=True
                if helper is None: raise ValueError('MSVC_dispatch_fixture_required')
                binding['private_synthetic_identity']={'phone':'00000000000','password':'fixture-synthetic-password'}
                add_dispatch_helper(binding,helper)
                if case=='synthetic_expired': binding['expires_unix_ms']=int(time.time()*1000)+2000
            if case == 'qt_api_fingerprint': binding['modules'][0]['qt_api']['request_url']['prefix_sha256']='0'*64
            if case == 'late_module': binding['early_modules'] = [executable.name]
            if case == 'wrong_build': binding['modules'][0]['sha256'] = '0' * 64
            if case == 'wrong_module': binding['modules'][0]['path'] = str(work / 'foreign.exe')
            if case == 'wrong_birth': binding['created'] = str(birth + 1)
            if case == 'expired_configuration': binding['expires_unix_ms'] = int(time.time() * 1000) - 1
            if case in AGREEMENT_REFUSALS:
                # Bypass only the fixture's Python policy validation to exercise
                # the independent JS guard with an actual native Qt-style call.
                route=binding['policy']['routes'][-1]
                route['local']=(route['local'].split('?')[0] if case=='qt_agreement_missing_query' else
                    route['local'].replace('0123456789abcdef0123456789abcdef','f'*32) if case=='qt_agreement_changed_token' else route['local']+'&extra=1')
                import hashlib
                binding['policy_sha256']=hashlib.sha256(canonical(binding['policy'])).hexdigest()
                outcome['negative_binding_mutation']=True
            binding['private_journal_path']=str(case_root/'private-sdk-events.jsonl')
            write_json(case_root / 'binding.json', binding)
            outcome.update(process=identity, script_sha256=sha256(SCRIPT),
                           binding_sha256=sha256(case_root / 'binding.json'), policy_sha256=binding['policy_sha256'])
            manager = frida.get_device_manager()
            address = '127.0.0.1:' + str(port)
            with rpc(frida):
                device = manager.add_remote_device(address, token=token)
                if [item.pid for item in device.enumerate_processes()] != [child.pid]:
                    raise RuntimeError('authenticated_fixture_pid_mismatch')
                session = device.attach(child.pid)
            observer = SdkRouteScript(session, binding, frida=frida)
            outcome['phase'] = 'install_and_ready'
            start_error = None
            try:
                # The malformed-policy cases test JS defense independently of
                # the already-tested controller policy rejection. Patch only this
                # owned fixture process; production admission is unchanged.
                admission=(patch('acceptance.local_runtime.sdk_route_observer.policy_digest',return_value=binding['policy_sha256'])
                    if case in AGREEMENT_REFUSALS else nullcontext())
                with admission: observer.start()
                observer.wait_ready(time.monotonic() + 8)
            except Exception as error:
                start_error = str(error)
            startup_failure = case in ('late_ready', 'late_module', 'wrong_build', 'wrong_module', 'wrong_birth', 'expired_configuration','qt_api_fingerprint')
            if startup_failure:
                if start_error is None or EXPECTED[case] not in start_error:
                    raise RuntimeError('wrong_startup_failure: ' + str(start_error))
            else:
                if start_error is not None:
                    raise RuntimeError(start_error)
                outcome['phase'] = 'invoke_real_native_returns'
                child.stdin.write(b'R'); child.stdin.flush()
                native = read_fixture_line(child, case_root / 'native.jsonl', 1)
                observed = observer.receipt()
                if observer.script_error is not None:
                    raise RuntimeError('fixture_script_error: '+str(observer.script_error))
                write_json(case_root / 'private-observation.json', observed)
                journal=[json.loads(line) for line in (case_root/'private-sdk-events.jsonl').read_text(encoding='utf-8').splitlines()]
                if not journal or any(e['pid']!=child.pid or e['run_id']!=binding['run_id'] for e in journal):
                    raise RuntimeError('private_journal_identity_or_events_missing')
                if [e['kind'] for e in journal] != [e['kind'] for e in observed['events'] if e['kind'] in {e['kind'] for e in journal}]:
                    raise RuntimeError('private_journal_order_drift')
                outcome['observation'] = public_receipt(observed)
                outcome['native'] = native
                calls = [row['name'] for row in observed['events'] if row['kind'] == 'call']
                if case == 'callback_burst':
                    callback = next(row for row in observed['entries'] if row['name'] == 'SDK.DataActionCallback')
                    if (callback['call_count'] != 10000 or callback['call_events_retained'] != 8
                            or callback['calls_summarized'] != 9992 or callback['last_index'] != 9999
                            or callback['coverage'] != 'covered'):
                        raise RuntimeError('actual_callback_burst_accounting_failed')
                    if calls[:8] != ['SDK.DataActionCallback'] * 8:
                        raise RuntimeError('callback_first_samples_missing')
                    calls = calls[8:]
                    prop=next(e for e in observed['entries'] if e['name']=='SDK.IsNativePlugin')
                    if prop['call_count']!=10000 or prop['result_count']!=10000 or prop['result_events_retained']!=8 or prop['last_result'] is not False or calls[:8]!=['SDK.IsNativePlugin']*8:
                        raise RuntimeError('native_property_burst_accounting_failed')
                    calls=calls[8:]
                expected_calls = list(CALLS) + (['SDK.LatestGameCallback','Client.CheckGameInfoAction','SDK.AsyncCallback'] if native['consumed'] else [])
                if agreement_case or case in ('qt_positive','qt_unknown','qt_oversized','qt_app_query','qt_basic_query'):
                    expected_calls.insert(len(CALLS),'SDK.QtCreateRequest')
                    if native['consumed']:
                        expected_calls[len(CALLS)+1:len(CALLS)+1]=['SDK.HgAppConfig','SDK.HgServerTime','SDK.HgInitReady','SDK.Message']
                        stages=[(e['name'],e['value']) for e in observed['events'] if e['kind']=='sdk_stage']
                        if stages != [('SDK.HgAppConfig',0),('SDK.HgServerTime',0),('SDK.HgInitReady',True)]:
                            raise RuntimeError('typed_sdk_stage_sequence_missing')
                        message=next(e for e in observed['events'] if e['kind']=='sdk_message')
                        if message['method']!='OnInitSuccess' or message['status']!={'code':0}:
                            raise RuntimeError('sdk_message_boundary_missing')
                    sdk_request = next((e for e in observed['events'] if e['kind']=='sdk_request'),None)
                    if case != 'qt_oversized' and (sdk_request['private_target'] != (AGREEMENT_QUERY_SOURCE if agreement_case else BASIC_QUERY_SOURCE if case=='qt_basic_query' else APP_QUERY_SOURCE if case=='qt_app_query' else 'https://sdk.fixture.invalid/app/v1/config?nonce=sdk-private') or 'sdk-private' in json.dumps(public_receipt(observed))):
                        raise RuntimeError('sdk_target_capture_or_privacy_failed')
                    if (agreement_case or case=='qt_basic_query') and '0123456789abcdef0123456789abcdef' in json.dumps(public_receipt(observed)):
                        raise RuntimeError('sdk_basic_token_public_leak')
                    converted_sdk = [e for e in observed['events'] if e['kind']=='sdk_request_converted']
                    if case in ('qt_positive','qt_app_query','qt_basic_query','qt_agreement_query') and (len(converted_sdk)!=1 or native['sdk_target_chars']==0):
                        raise RuntimeError('registered_sdk_target_not_converted')
                    if case in AGREEMENT_REFUSALS and (converted_sdk or native['sdk_target_chars']!=0):
                        raise RuntimeError('invalid_agreement_query_not_emptied')
                    if case in ('qt_unknown','qt_oversized') and (converted_sdk or native['sdk_target_chars']!=0):
                        raise RuntimeError('unregistered_sdk_target_not_emptied')
                if case.startswith('synthetic_'):
                    extra=['SDK.EventGet','SDK.HgAppConfig','SDK.HgServerTime','SDK.HgInitReady']+(['Client.PreloginStart','Client.ReadyToLoginWork'] if case in ('synthetic_client_workflow','synthetic_sdk_auth','synthetic_u8_rejected') else ['Client.LoginViewStart'])+['Client.SetNetworkResponse','SDK.ManagedFrame','SDK.TickFrame']
                    if case=='synthetic_client_workflow': extra+=['Client.LoginViewStart','SDK.PublicLogin']
                    if case not in ('synthetic_wrong_object','synthetic_wrong_method'): extra+=['SDK.LoginContinuation','SDK.LoginWithPlugin','SDK.NativePluginLogin','SDK.NativePluginReady','SDK.LoginRender']
                    if case not in ('synthetic_wrong_object','synthetic_wrong_method','synthetic_wrong_dialog'): extra+=['SDK.WidgetShow']
                    if case in ('synthetic_login','synthetic_client_workflow','synthetic_sdk_auth','synthetic_u8_rejected','synthetic_u8_unknown','synthetic_bad_result','synthetic_unknown'): extra+=['SDK.EventPost','SDK.QtCreateRequest']
                    if case in ('synthetic_login','synthetic_client_workflow','synthetic_sdk_auth','synthetic_u8_rejected','synthetic_u8_unknown','synthetic_bad_result'): extra+=['SDK.HgBasicResult','SDK.HgGrantResult','SDK.HgLoginStep','SDK.Metadata','SDK.TickFrame','SDK.LoginResult']+(['Client.GameSdkCompleted'] if case=='synthetic_client_workflow' else [])+['SDK.TickFrame']+(['SDK.AuthUrl','SDK.U8AuthResponse','SDK.AuthResult']+([] if case=='synthetic_u8_rejected' else ['SDK.AuthCompleted'])+['SDK.TickFrame']+([] if case=='synthetic_u8_rejected' else ['Client.LoginViewStart','SDK.TickFrame']) if case in ('synthetic_sdk_auth','synthetic_u8_rejected') else [])+([] if case in ('synthetic_bad_result','synthetic_u8_rejected') else ['Client.U8Post'])
                    if case=='synthetic_destroyed': extra+=['SDK.ObjectDestroy']
                    if case=='synthetic_client_workflow': extra+=['SDK.U8AuthResponse','SDK.AuthResult','SDK.AuthCompleted']
                    if case in ('synthetic_client_workflow','synthetic_sdk_auth'): extra+=['Client.LoginResponse','Client.SyncResponse','Client.PlayerReady','Client.HomeRequested']
                    if case=='synthetic_client_workflow': extra+=['Client.LoginResponse','Client.PlayerReady','Client.HomeRequested']
                    expected_calls[len(CALLS):len(CALLS)]=extra
                    if native['auth_arguments'] is not (case in ('synthetic_login','synthetic_client_workflow','synthetic_sdk_auth','synthetic_u8_rejected','synthetic_u8_unknown','synthetic_bad_result','synthetic_unknown')) or any(e['kind']=='synthetic_auth_queued' for e in observed['events']) is (case in ('synthetic_wrong_object','synthetic_wrong_method','synthetic_wrong_dialog')):
                        raise RuntimeError('native_synthetic_business_api_arguments_invalid')
                    if case=='synthetic_login':
                        result=next(e for e in observed['events'] if e['kind']=='managed_sdk_login_result')
                        if result['accepted'] is not True or result['isSuc'] is not True or result['code_matches_synthetic'] is not True: raise RuntimeError('SDK_semantic_result_not_verified')
                        game=next(e for e in observed['events'] if e['kind']=='game_login_requested')
                        if not game['null_listener'] or not game['local_network']: raise RuntimeError('normal_game_login_guards_missing')
                        if len([e for e in observed['events'] if e['kind']=='game_u8_request_converted'])!=1: raise RuntimeError('real_native_U8_boundary_not_adapted')
                        shown=next(e for e in observed['events'] if e['kind']=='sdk_widget_shown')
                        if shown['types']!=['LoginWidget']: raise RuntimeError('known_widget_type_not_observed')
                        resolved=next(e for e in observed['events'] if e['kind']=='managed_sdk_login_result')
                        if resolved['success'] is not True or resolved['fields']['uid']['chars']!=8 or 'fixture-private-auth-token' in json.dumps(observed): raise RuntimeError('normal_sdk_promise_result_missing_or_leaked')
                        grant=next(e for e in observed['events'] if e['kind']=='sdk_grant_result')
                        if grant['application_code']!=0 or grant['field_28']['chars']!=26 or grant['field_30']['chars']!=8 or 'fixture-private-grant-code' in json.dumps(observed): raise RuntimeError('typed_grant_result_or_privacy_failed')
                        stage=next(e for e in observed['events'] if e['kind']=='sdk_stage' and e['name']=='SDK.HgLoginStep')
                        if stage['value']!=4 or stage['secondary']!=2: raise RuntimeError('typed_login_step_not_observed')
                        meta=next(e for e in observed['events'] if e['kind']=='sdk_metadata')
                        if meta['token']['chars']!=26 or 'fixture-private-auth-token' in json.dumps(observed): raise RuntimeError('metadata_privacy_or_type_failed')
                        after=next(e for e in observed['events'] if e['kind']=='post_grant_sdk_metadata_observed')
                        if after['state']['token']['sha256']!=meta['token']['sha256']: raise RuntimeError('post_grant_normal_api_state_mismatch')
                        account=next(e for e in observed['events'] if e['kind']=='sdk_cached_account')
                        if account!={**account,'observed':True,'present':True,'chars':11,'matches_synthetic':True}: raise RuntimeError('normal_cached_account_api_missing')
                    if 'fixture-synthetic-password' in json.dumps(public_receipt(observed)):
                        raise RuntimeError('synthetic_identity_public_leak')
                if case.startswith('synthetic_'):
                    if native['business_invocations'] != (0 if case in ('synthetic_wrong_object','synthetic_wrong_method','synthetic_wrong_dialog') else 1):
                        raise RuntimeError('normal_business_login_native_invocation_mismatch')
                    if native['managed_invocations'] != (0 if case in ('synthetic_wrong_object','synthetic_wrong_method') else 1):
                        raise RuntimeError('normal_managed_login_native_invocation_mismatch')
                if case == 'router_override':
                    expected_calls.insert(expected_calls.index('Client.ConfirmExtraConfig'),'Client.OverrideRouter')
                    expected_calls.append('Client.SetNetworkResponse')
                    network = next(e for e in observed['events'] if e['kind']=='network_response')
                    if network['returned'] is not True or network['private_network_targets']['gs'] != 'http://127.0.0.1:18080/?token=network-secret' or 'network-secret' in json.dumps(public_receipt(observed)):
                        raise RuntimeError('typed_network_response_or_privacy_failed')
                    route = next(e for e in observed['events'] if e['kind']=='router_input')
                    if route['private_target'] != policy['extra_config']['router_url']:
                        raise RuntimeError('normal_router_override_did_not_consume_adapted_config')
                if calls != expected_calls:
                    raise RuntimeError('native_call_sequence_mismatch: ' + str(calls))
                if [e['value'] for e in observed['events'] if e['kind']=='native_result' and e['name']=='SDK.GameUpdateInit'] != [0]:
                    raise RuntimeError('native_update_init_result_missing')
                files = [row for row in observed['events'] if row['kind'].startswith('file_')]
                if ([row['kind'] for row in files] != ['file_open', 'file_read', 'file_close']
                        or any(row['handle'] != native['handle'] or row['succeeded'] is not True for row in files)
                        or files[1]['bytes'] != native['read_bytes'] or native['nonce'] != nonce):
                    raise RuntimeError('actual_file_read_correlation_failed')
                if [row.get('index') for row in observed['events'] if row['kind'] == 'call' and row.get('name') == 'SDK.LoadExtraConfigNative'] != [42]:
                    raise RuntimeError('native_action_index_missing')
                converted = [row for row in observed['events'] if row['kind'] == 'converted']
                if case in ('positive', 'network_fields_privacy', 'callback_burst', 'windows_query', 'router_override', 'qt_positive', 'qt_app_query', 'qt_basic_query','qt_agreement_query', 'synthetic_login', 'local_unavailable'):
                    if observed['failed'] is not None or len(converted) != (2 if case in ('synthetic_sdk_auth','synthetic_u8_rejected') else 1):
                        raise RuntimeError('registered_original_not_converted')
                    if case in ('positive', 'network_fields_privacy', 'callback_burst', 'windows_query', 'router_override', 'qt_positive', 'qt_app_query','qt_basic_query','qt_agreement_query', 'synthetic_login') and (native['consumed'] is not True or
                            native['http'] != {'status': 200, 'bytes': len(HTTP_BODY)}):
                        raise RuntimeError('native_client_did_not_consume_local_response')
                    if native['consumed']:
                        response = next(e for e in observed['events'] if e['kind']=='version_response')
                        decision = next(e for e in observed['events'] if e['kind']=='version_decision')
                        if response['fields'] != {'code':0,'action':0,'state':0,'version':'80.0.0'} or decision['accepted'] is not True or decision['version'] != '80.0.0':
                            raise RuntimeError('native_version_consumption_boundary_missing')
                    if case == 'local_unavailable' and native['consumed'] is not False:
                        raise RuntimeError('unavailable_local_target_was_not_rejected')
                elif case in ('synthetic_client_workflow','synthetic_sdk_auth'):
                    if case=='synthetic_client_workflow':
                        transition=next(e for e in observed['events'] if e['kind']=='normal_prelogin_transition')
                        login=next(e for e in observed['events'] if e['kind']=='managed_sdk_login_result')
                        if transition['u8_response_accepted'] or transition['sequence']>=login['sequence'] or any(e['kind']=='normal_sdk_login_requested' for e in observed['events']): raise RuntimeError('normal_game_startup_was_duplicated_or_claimed_auth')
                    consumed=[e for e in observed['events'] if e['kind']=='game_response_consumed']
                    if len(consumed)!=(3 if case=='synthetic_client_workflow' else 2) or not all(e['accepted'] for e in consumed[:2]) or not any(e['kind']=='game_home_requested' and e['sync_accepted'] for e in observed['events']): raise RuntimeError('actual_native_game_response_consumption_missing')
                    if case=='synthetic_client_workflow':
                        last_ready=[e for e in observed['events'] if e['kind']=='game_local_player_ready'][-1]
                        last_home=[e for e in observed['events'] if e['kind']=='game_home_requested'][-1]
                        if consumed[-1]['accepted'] or last_ready['login_accepted'] or last_ready['sync_accepted'] or last_home['login_accepted'] or last_home['sync_accepted']:
                            raise RuntimeError('rejected_login_retained_previous_sync_acceptance')
                elif case in ('synthetic_u8_rejected',):
                    if observed['failed']!=('synthetic_u8_auth_rejected' if case=='synthetic_u8_rejected' else None) or not any(e['kind']=='normal_sdk_auth_requested' for e in observed['events']) or any(e['kind']=='normal_prelogin_transition' for e in observed['events']) is (case=='synthetic_u8_rejected') or not any(e['kind']=='u8_auth_response' and e['accepted'] is (case!='synthetic_u8_rejected') for e in observed['events']): raise RuntimeError('standalone_normal_SDK_auth_not_exercised')
                elif case in ('synthetic_u8_unknown','synthetic_bad_result'):
                    expected='unknown_game_u8_target' if case=='synthetic_u8_unknown' else 'synthetic_sdk_login_result_rejected'
                    if observed['failed']!=expected or any(e['kind']=='game_u8_request_converted' for e in observed['events']): raise RuntimeError('game_auth_negative_not_rejected')
                    if any(e['kind']=='game_login_requested' for e in observed['events']) is (case=='synthetic_bad_result'): raise RuntimeError('invalid_SDK_result_started_game_login')
                elif case in ('synthetic_wrong_object','synthetic_wrong_method','synthetic_wrong_dialog'):
                    expected='managed_sdk_dialog_type_mismatch' if case=='synthetic_wrong_dialog' else 'managed_sdk_instance_type_mismatch' if case=='synthetic_wrong_object' else 'managed_sdk_method_identity_mismatch'
                    if observed['failed']!=expected or native['consumed'] or native['sdk_target_chars']!=0 or observed['synthetic_dispatch_state']!=0:
                        raise RuntimeError('unverified_managed_sdk_target_not_refused')
                elif case in ('synthetic_thread','synthetic_expired','synthetic_destroyed'):
                    expected='sdk_event_source_destroyed' if case=='synthetic_destroyed' else 'synthetic_auth_dispatch_failed'
                    if observed['failed']!=expected or native['consumed'] or native['sdk_target_chars']!=0 or observed['synthetic_dispatch_state']!=(-5 if case=='synthetic_destroyed' else -2):
                        raise RuntimeError('invalid_queued_call_not_refused')
                elif case=='synthetic_unknown':
                    if observed['failed']!='unknown_sdk_target' or native['consumed'] or native['sdk_target_chars']!=0 or observed['synthetic_dispatch_state']!=3:
                        raise RuntimeError('queued_unknown_target_not_refused')
                elif case in AGREEMENT_REFUSALS:
                    if observed['failed']!='invalid_loopback_target' or native['consumed'] or native['sdk_target_chars']!=0: raise RuntimeError('invalid_agreement_query_not_refused')
                elif case in ('qt_unknown','qt_oversized'):
                    if observed['failed']!=EXPECTED[case] or len(converted)!=1 or native['consumed']:
                        raise RuntimeError('sdk_unknown_not_failed_closed_after_version')
                elif (observed['failed'] != EXPECTED[case] or converted or native['consumed'] is not False):
                    raise RuntimeError('negative_case_did_not_fail_closed')
                if native['consumed']:
                    callback=next(e for e in observed['events'] if e['kind']=='sdk_async_callback')
                    if callback['index']!=73 or callback['status']!={'status':0} or callback['chars']!=12:
                        raise RuntimeError('actual_async_callback_boundary_missing')
                if case == 'network_fields_privacy':
                    config_event = next(row for row in observed['events'] if row['kind'] == 'configuration')
                    expected_targets = {
                        'routerUrl': 'https://router.fixture.invalid/start?token=private-route',
                        'gameServerUrl': 'https://user:pass@game.fixture.invalid/account?signature=secret',
                        'sdkServerUrl': 'https://sdk.fixture.invalid/{platform}/',
                        'u8ServerUrl': 'https://u8.fixture.invalid/{0}/token?nonce=sdk-secret'}
                    if config_event['private_network_targets'] != expected_targets:
                        raise RuntimeError('private_allowlisted_targets_missing_or_extra')
                    if any(config_event['network_targets'][name]['present'] for name in ('configUrl', 'hotUpdateUrl', 'versionUrl')):
                        raise RuntimeError('absent_sdk_target_was_inferred')
                    public = json.dumps(outcome['observation'])
                    if any(secret in public for secret in ('private-route', 'user:pass', 'signature=secret', 'sdk-secret', 'not-collected', 'private-value')):
                        raise RuntimeError('public_sdk_target_secret_leak')
                outcome['native'] = native
                outcome['actual_file_cycle_under_1ms'] = native['file_ticks'] * 1000 < identity['qpc_frequency']
            try:
                observed = observer.receipt()
            except Exception:
                observed = {'ready': False, 'failed': start_error, 'events': [], 'script_error': observer.script_error}
            write_json(case_root / 'private-observation.json', observed)
            outcome.update(observation=public_receipt(observed), start_error=start_error, phase='stop_owned_fixture')
            if not startup_failure:
                # The native fixture is waiting in ReadFile(stdin). End that
                # retained native invocation before releasing its script/session.
                child.stdin.write(b'Q'); child.stdin.flush()
                if child.wait(timeout=5) != 0: raise RuntimeError('owned_fixture_exit_failed')
            observer.close(); observer = None
            outcome.update(pass_=True, phase='complete')
            outcome['pass'] = outcome.pop('pass_')
    except BaseException as error:
        outcome['error'] = {'type': type(error).__name__, 'detail': str(error)}
        raise
    finally:
        cleanup_errors = []
        if child is not None and child.poll() is None:
            try:
                child.stdin.write(b'Q'); child.stdin.flush(); child.wait(timeout=5)
            except Exception as error:
                cleanup_errors.append('native_exit: ' + str(error))
                child.kill(); child.wait(timeout=5)
        try:
            if observer is not None:
                try: observer.close()
                except Exception as error: cleanup_errors.append('script: ' + str(error))
            if session is not None and not session.is_detached:
                try:
                    with rpc(frida): session.detach()
                except Exception as error: cleanup_errors.append('session: ' + str(error))
            if manager is not None:
                try:
                    with rpc(frida): manager.remove_remote_device('127.0.0.1:' + str(port))
                except Exception as error: cleanup_errors.append('device: ' + str(error))
        finally:
            if child is not None:
                if child.poll() is None:
                    child.kill(); child.wait(timeout=5)
                child.stdin.close()
                outcome['owned_child_exit'] = child.returncode
            config.unlink(missing_ok=True)
            outcome['cleanup_errors'] = cleanup_errors
            write_json(case_root / 'receipt.json', outcome)
    return outcome


def run(package, compiler, root, selected=None, msvc_env=None, dispatch_build=None):
    import frida
    gadget_source = package / 'collector' / 'vendor' / 'frida' / FRIDA_VERSION / GADGET_NAME
    if (os.name != 'nt' or struct.calcsize('P') != 8 or sys.version_info[:3] != (3, 12, 10)
            or not same_path(sys.executable, package / 'python/python.exe')
            or frida.__version__ != FRIDA_VERSION or sha256(gadget_source) != GADGET_SHA256):
        raise ValueError('pinned_prepared_runtime_required')
    work = root / ('sdk-returns-' + secrets.token_hex(8)); work.mkdir(parents=True)
    print('Native SDK return fixture: ' + str(work), flush=True)
    executable, gadget = work / 'ark50-sdk-fixture.exe', work / 'ark50-sdk-gadget.dll'
    helper=None
    if msvc_env is not None:
        if dispatch_build is None: raise ValueError('dispatch_build_required')
        build=json.loads((dispatch_build/'build.json').read_text())
        helper=dispatch_build/'ark50_sdk_dispatch.dll'
        if build['dll_sha256']!=sha256(helper) or build['source_sha256']!=sha256(Path(__file__).with_name('sdk_dispatch.cpp')):
            raise ValueError('dispatch_build_hash_mismatch')
        script=work/'build.cmd'
        script.write_text(f'@echo off\ncall "{msvc_env}" >nul\nif errorlevel 1 exit /b %errorlevel%\ncl /nologo /std:c++17 /O2 /MT /EHsc "{Path(__file__).with_suffix(".cpp")}" /Fe:"{executable}" /Fo:"{work / "fixture.obj"}" /link winhttp.lib /INCREMENTAL:NO /OPT:NOICF > "{work / "build.log"}" 2>&1\nexit /b %errorlevel%\n',encoding='utf-8')
        subprocess.run(['cmd.exe','/d','/c',str(script)],check=True,timeout=60,cwd=work)
    else:
        env = {**os.environ, 'PATH': str(compiler.parent) + os.pathsep + os.environ['PATH']}
        subprocess.run([str(compiler), '-std=c++17', '-O2', '-static', '-municode', str(Path(__file__).with_suffix('.cpp')),
                        '-o', str(executable), '-lwinhttp'], env=env, check=True, timeout=40)
    shutil.copyfile(gadget_source, gadget)
    if sha256(gadget) != GADGET_SHA256: raise RuntimeError('gadget_copy_hash_changed')
    cases = []
    with http_fixture(('/ark50-fixture/shared',APP_QUERY_PATH,BASIC_QUERY_PATH,AGREEMENT_QUERY_PATH)) as (port, requests):
        policy = {'schema': 1, 'candidate': True, 'routes': [{
            'original': 'https://ark50.fixture.invalid/version?appcode=80&source=synthetic',
            'local': 'http://127.0.0.1:' + str(port) + '/ark50-fixture/shared'}]}
        for case in CASES:
            if case.startswith('synthetic_') and helper is None and selected is None: continue
            if case != 'windows_query' and (selected is None or case in selected):
                cases.append(one_case(frida, executable, gadget, work, case, policy,helper))
        expected_paths=[]
        for result in cases:
            case=result['case']
            if case in AGREEMENT_REFUSALS: expected_paths.append('/ark50-fixture/shared')
            elif case=='qt_agreement_query': expected_paths.extend(['/ark50-fixture/shared',AGREEMENT_QUERY_PATH])
            elif case=='qt_basic_query': expected_paths.extend(['/ark50-fixture/shared',BASIC_QUERY_PATH])
            elif case=='qt_app_query': expected_paths.extend(['/ark50-fixture/shared',APP_QUERY_PATH])
            elif case in ('synthetic_u8_unknown','synthetic_bad_result'): expected_paths.extend(['/ark50-fixture/shared']*2)
            elif case=='synthetic_u8_rejected': expected_paths.extend(['/ark50-fixture/shared']*3)
            elif case in ('qt_positive','synthetic_login','synthetic_client_workflow','synthetic_sdk_auth'): expected_paths.extend(['/ark50-fixture/shared']*(4 if case in ('synthetic_sdk_auth','synthetic_u8_rejected') else 3 if case in ('synthetic_login','synthetic_client_workflow') else 2))
            elif case in ('synthetic_thread','synthetic_expired','synthetic_destroyed','synthetic_wrong_object','synthetic_wrong_method','synthetic_wrong_dialog','synthetic_unknown','positive','network_fields_privacy','callback_burst','router_override','qt_unknown','qt_oversized'):
                expected_paths.append('/ark50-fixture/shared')
        if requests != [{'method':'GET','path':path,'status':200,'bytes':len(HTTP_BODY)} for path in expected_paths]:
            raise RuntimeError('server_saw_missing_or_extra_requests')
    query_requests = []
    if selected is None or 'windows_query' in selected:
        with http_fixture('/api/game/get_latest?platform=Windows') as (query_port, query_requests):
            query_policy = {'schema':1,'candidate':True,'routes':[{
                'original':'https://launcher.hypergryph.com/api/game/get_latest?appcode=fixture&channel=default&version=80.0.0&platform=Windows&sub_channel=1&source=game',
                'local':'http://127.0.0.1:'+str(query_port)+'/api/game/get_latest?platform=Windows'}]}
            cases.append(one_case(frida, executable, gadget, work, 'windows_query', query_policy))
            if query_requests != [{'method':'GET','path':'/api/game/get_latest?platform=Windows',
                                   'status':200,'bytes':len(HTTP_BODY)}]:
                raise RuntimeError('windows_query_adapter_request_missing')
    if selected is None or 'local_unavailable' in selected:
        cases.append(one_case(frida, executable, gadget, work, 'local_unavailable', policy))
    capture_policy = {'schema': 1, 'candidate': True, 'routes': []}
    if selected is None or 'candidate_capture_only' in selected:
        cases.append(one_case(frida, executable, gadget, work, 'candidate_capture_only', capture_policy))
    if len({row['script_sha256'] for row in cases}) != 1:
        raise RuntimeError('shared_script_changed')
    result = {'candidate_capture_policy_sha256': policy_digest(capture_policy), 'fixture_pass': all(row['pass'] for row in cases), 'runtime_ready': False,
              'real_client_verified': False, 'source_sha256': sha256(Path(__file__).with_suffix('.cpp')),
              'shared_native_source_sha256': sha256(Path(__file__).with_name('frida_fixture.cpp')),
              'executable_sha256': sha256(executable), 'gadget_sha256': GADGET_SHA256,
              'script_sha256': sha256(SCRIPT), 'server_requests': requests, 'query_server_requests':query_requests, 'cases': cases}
    write_json(work / 'summary.json', result)
    print(json.dumps({'cases_passed': len(cases), 'script_sha256': result['script_sha256'], 'runtime_ready': False}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--compiler', type=Path, required=True)
    parser.add_argument('--run-root', type=Path, required=True)
    parser.add_argument('--msvc-env',type=Path)
    parser.add_argument('--dispatch-build',type=Path)
    parser.add_argument('--case', action='append', choices=CASES + ('local_unavailable', 'candidate_capture_only'))
    args = parser.parse_args()
    run(args.package.resolve(strict=True), args.compiler.resolve(strict=True), args.run_root.resolve(), args.case,args.msvc_env,args.dispatch_build)
