"""Real multi-DLL LoadLibrary regression for the shared SDK script/controller."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from acceptance.local_runtime.frida_fixture import http_fixture, read_fixture_line, rpc, HTTP_BODY
from acceptance.local_runtime.sdk_route_inputs import fixture_descriptor, module, pin_entry, sha256
from acceptance.local_runtime.sdk_route_observer import SdkRouteScript, public_receipt, SCRIPT
from acceptance.local_runtime.sdk_route_client import measurement_coverage
from acceptance.local_runtime.serve import write_json
from native_pc.frida_runtime import FRIDA_VERSION, GADGET_NAME, GADGET_SHA256
from native_pc.probe_native_pc import WindowsApi, same_path

CASES = ('delayed_8s', 'missing_module', 'case_insensitive', 'nested_init_load',
         'fingerprint_failure', 'entry_failure', 'js_exception', 'preinitialized_module', 'version_before_targets')


def one_case(frida, work, executable, dlls, gadget, case, policy):
    output = work / case; output.mkdir()
    nonce, token = secrets.token_hex(16), secrets.token_urlsafe(32)
    with socket.socket() as reservation:
        reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
    config = gadget.with_suffix('.config')
    write_json(config, {'interaction': {'type':'listen', 'address':'127.0.0.1', 'port':port,
        'on_load':'resume', 'on_port_conflict':'fail', 'token':token}})
    child = observer = session = manager = None
    result = {'case':case, 'pass':False, 'runtime_ready':False, 'cleanup_errors':[]}
    begin = time.monotonic()
    try:
        with (output/'native.jsonl').open('wb') as stream, (output/'native.stderr').open('wb') as errors:
            child = subprocess.Popen([str(executable),str(gadget),nonce,case,*map(str,dlls)], cwd=output,
                stdin=subprocess.PIPE, stdout=stream, stderr=errors, creationflags=subprocess.CREATE_NO_WINDOW)
            identity = read_fixture_line(child, output/'native.jsonl', 0)
            api = WindowsApi(); birth, _ = api.process_times(int(child._handle))
            if (child.pid != identity['pid'] or birth != identity['birth_filetime'] or child.poll() is not None
                    or not same_path(api.image_path(int(child._handle)), executable)):
                raise RuntimeError('owned_handle_identity_mismatch')
            binding = fixture_descriptor(executable, policy, int((time.time()+120)*1000))
            binding.update(pid=child.pid, created=str(birth), image_path=str(executable), run_id=nonce)
            for index, dll in enumerate(dlls):
                spec, pe = module(dll, sha256(dll))
                spec['entries'] = [{'name':'DelayedSDK.InitLibrary' if index == 0 else 'DependentSDK.InitLibrary',
                    'sdk_init':True, **pin_entry(pe, export='Ark50DelayedInit')}]
                binding['modules'].append(spec)
            binding['early_modules'] = [d.name for d in dlls]
            if case == 'case_insensitive':
                for spec in binding['modules']:
                    spec['name'], spec['path'] = spec['name'].swapcase(), spec['path'].swapcase()
            if case == 'fingerprint_failure': binding['modules'][1]['sha256'] = '0'*64
            if case == 'entry_failure': binding['modules'][1]['entries'][0]['prefix_sha256'] = '0'*64
            if case == 'js_exception': binding['early_modules'] = None # Actual JS TypeError, no synthetic send.
            write_json(output/'binding.json',binding)
            result.update(identity=identity, script_sha256=sha256(SCRIPT), policy_sha256=binding['policy_sha256'],
                          binding_sha256=sha256(output/'binding.json'))
            manager = frida.get_device_manager()
            with rpc(frida):
                device = manager.add_remote_device('127.0.0.1:'+str(port), token=token)
                if [row.pid for row in device.enumerate_processes()] != [child.pid]:
                    raise RuntimeError('authenticated_fixture_pid_mismatch')
                session = device.attach(child.pid)
            observer = SdkRouteScript(session,binding,frida=frida)
            try:
                observer.start()
                result['armed_seconds'] = time.monotonic()-begin
                initial = observer.receipt()
                result['armed_observation'] = public_receipt(initial)
                if initial['watcher_armed'] is not True or initial['ready'] or len(initial['pending']) != 2:
                    raise AssertionError('armed_is_not_full_ready')
                if case == 'js_exception': raise AssertionError('expected_real_js_exception')
                child.stdin.write(b'R'); child.stdin.flush()
                observer.wait_ready(time.monotonic() + (15 if case == 'delayed_8s' else 3))
                if case not in ('delayed_8s','case_insensitive','nested_init_load'):
                    raise AssertionError('negative_case_falsely_ready')
            except (RuntimeError, TimeoutError) as error:
                result['wait_error'] = str(error)
                expected = {'missing_module':'sdk_route_module_deadline', 'preinitialized_module':'entry_coverage_missing',
                    'version_before_targets':'target_set_not_ready',
                    'fingerprint_failure':'module_identity_mismatch', 'entry_failure':'entry_fingerprint_mismatch',
                    'js_exception':'sdk_route_script_error'}
                if case not in expected or expected[case] not in str(error): raise
            if case == 'js_exception':
                if observer.script_error is None: raise AssertionError('missing_real_js_exception')
                result['script_error'] = observer.script_error
                result['observation'] = None
            elif case == 'preinitialized_module':
                observed = observer.receipt()
                result['observation'] = public_receipt(observed)
                if (observed['ready'] or observed['failed'] != 'entry_coverage_missing'
                        or identity['initial_sdk_calls'] != 1 or not 0 < identity['preinit_qpc'] <= identity['gadget_load_qpc']
                        or not observed['coverage_gaps'] or any(gap['module'].lower() != dlls[0].name.lower() for gap in observed['coverage_gaps'])):
                    raise AssertionError('actual_pre_hook_call_not_rejected_per_module')
                result['genuine_missed_first_call_proven'] = True
                result['native_ordering'] = 'verified native call counter read before LoadLibrary(Gadget); QPC can tie at counter resolution'
            else:
                native = read_fixture_line(child,output/'native.jsonl',1)
                if native['nonce'] != nonce: raise AssertionError('native_nonce_mismatch')
                result['native_loading'] = native
                if case == 'delayed_8s':
                    delay = (native['first_loaded']-native['load_begin'])/identity['qpc_frequency']
                    if delay <= 8: raise AssertionError('fixture_did_not_really_delay_load')
                    result['actual_load_delay_seconds'] = delay
                if case in ('delayed_8s','case_insensitive','nested_init_load'):
                    before = observer.receipt()
                    if not before['ready'] or before['pending'] or before['failed']:
                        raise AssertionError('full_ready_conditions_missing')
                    child.stdin.write(b'C'); child.stdin.flush()
                    consumed = read_fixture_line(child,output/'native.jsonl',2)
                    if consumed['nonce'] != nonce or not consumed['consumed'] or consumed['http'] != {'status':200,'bytes':len(HTTP_BODY)}:
                        raise AssertionError('shared_native_adapter_consumption_failed')
                    result['consumption'] = consumed
                    result['coverage'] = measurement_coverage(observer.receipt())
                    if not result['coverage']['measurement_complete']:
                        raise AssertionError('positive_entry_coverage_not_complete')
                observed = observer.receipt()
                result['observation'] = public_receipt(observed)
                if case == 'missing_module':
                    if observed['ready'] or not observed['pending'] or observed['installation_stage'] != 'waiting_modules':
                        raise AssertionError('missing_module_not_distinguished')
                if case == 'nested_init_load':
                    sequence = observed['events']
                    def first(kind, name):
                        return next(e['sequence'] for e in sequence if e['kind']==kind and e.get('name','').lower()==name.lower())
                    installed = first('module_installed',dlls[0].name)
                    init = first('call','DelayedSDK.InitLibrary')
                    seen = first('module_seen',dlls[1].name)
                    dependent_installed = first('module_installed',dlls[1].name)
                    dependent_init = first('call','DependentSDK.InitLibrary')
                    ready = next(e['sequence'] for e in sequence if e['kind']=='ready')
                    if not (installed < init < seen < dependent_installed < ready < dependent_init
                            and observed['ready'] and observed['failed'] is None and not observed['coverage_gaps']
                            and native['init_entered']):
                        raise AssertionError('legal_nested_init_was_not_covered')
                    for entry in observed['entries']:
                        if entry['first_call_sequence'] is not None and not (entry['installed_sequence'] < entry['first_call_sequence'] and entry['coverage']=='covered'):
                            raise AssertionError('first_call_precedes_its_own_hook')
                    result['nested_sequence'] = {'sdk_installed':installed,'sdk_first_call':init,'dependency_seen':seen,
                        'dependency_installed':dependent_installed,'all_target_ready':ready,'dependency_first_call':dependent_init}
                if case == 'version_before_targets':
                    early = read_fixture_line(child,output/'native.jsonl',2)
                    if (early['nonce'] != nonce or early['early_target_chars'] != 0 or observed['ready']
                            or observed['failed'] != 'target_set_not_ready' or observed['coverage_gaps']
                            or any(e['kind']=='converted' for e in observed['events'])):
                        raise AssertionError('early_version_boundary_did_not_fail_closed')
                    result['early_return'] = early
                if case in ('fingerprint_failure','entry_failure'):
                    if not any(e['kind']=='module_validation_failed' for e in observed['events']):
                        raise AssertionError('module_validation_stage_missing')
                if not any(e['kind']=='module_seen' and e['matched'] is False for e in observed['events']):
                    raise AssertionError('unmatched_modules_not_reported')
            result['pass'] = True
    finally:
        # End the owned pending stdin ReadFile before script/session unload.
        if child is not None:
            if child.poll() is None:
                try:
                    child.stdin.write(b'Q'); child.stdin.flush(); child.wait(timeout=5)
                except Exception as error:
                    result['cleanup_errors'].append('native_exit: '+str(error))
                    child.kill(); child.wait(timeout=5)
            child.stdin.close(); result['owned_child_exit'] = child.returncode
        if observer is not None:
            try: observer.close()
            except Exception as error: result['cleanup_errors'].append('script: '+str(error))
        if session is not None and not session.is_detached:
            try:
                with rpc(frida): session.detach()
            except Exception as error: result['cleanup_errors'].append('session: '+str(error))
        if manager is not None:
            try:
                with rpc(frida): manager.remove_remote_device('127.0.0.1:'+str(port))
            except Exception as error: result['cleanup_errors'].append('device: '+str(error))
        config.unlink(missing_ok=True)
        result['elapsed_seconds'] = time.monotonic()-begin
        write_json(output/'receipt.json',result)
    if result['cleanup_errors']: raise RuntimeError(str(result['cleanup_errors']))
    return result


def run(package, compiler, root):
    import frida
    gadget_source = package/'collector/vendor/frida'/FRIDA_VERSION/GADGET_NAME
    if (sys.version_info[:3] != (3,12,10) or frida.__version__ != FRIDA_VERSION or
            not same_path(sys.executable,package/'python/python.exe') or sha256(gadget_source) != GADGET_SHA256):
        raise ValueError('pinned_prepared_runtime_required')
    work = root/('sdk-modules-'+secrets.token_hex(8)); work.mkdir(parents=True)
    print(str(work),flush=True)
    executable, gadget = work/'ark50-module-fixture.exe', work/'ark50-module-gadget.dll'
    dlls = [work/'ark50-late-sdk.dll',work/'ark50-dependency.dll']
    source = Path(__file__).with_suffix('.cpp')
    env = {**os.environ,'PATH':str(compiler.parent)+os.pathsep+os.environ['PATH']}
    base = [str(compiler),'-std=c++17','-O2','-static',str(source)]
    subprocess.run([*base,'-municode','-o',str(executable),'-lwinhttp'],env=env,check=True,timeout=40)
    for dll in dlls:
        subprocess.run([*base,'-shared','-DARK50_DELAYED_DLL','-o',str(dll)],env=env,check=True,timeout=40)
    shutil.copyfile(gadget_source,gadget)
    results = []
    with http_fixture('/ark50-fixture/shared') as (port,requests):
        policy = {'schema':1,'candidate':True,'routes':[{
            'original':'https://ark50.fixture.invalid/version?appcode=80&source=synthetic',
            'local':'http://127.0.0.1:'+str(port)+'/ark50-fixture/shared'}]}
        for case in CASES:
            results.append(one_case(frida,work,executable,dlls,gadget,case,policy))
        if len(requests) != 3: raise AssertionError('only_full_ready_cases_may_consume')
    result = {'fixture_pass':all(c['pass'] for c in results),'runtime_ready':False,
        'script_sha256':sha256(SCRIPT),'source_sha256':sha256(source),'cases':results,'server_requests':requests,
        'executable_sha256':sha256(executable),'dll_sha256':{d.name:sha256(d) for d in dlls}}
    write_json(work/'summary.json',result)
    print(json.dumps({'cases_passed':len(results),'script_sha256':sha256(SCRIPT),'runtime_ready':False}),flush=True)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package',type=Path,required=True)
    parser.add_argument('--compiler',type=Path,required=True)
    parser.add_argument('--run-root',type=Path,required=True)
    args = parser.parse_args()
    run(args.package.resolve(strict=True),args.compiler.resolve(strict=True),args.run_root.resolve())
