"""Build fixed input descriptors on disk. Does not load SDKs or start a game."""
import hashlib
import json
from pathlib import Path
import time

from tools.inspect_sdk_pe import exports
from tools.inspect_sdk_routing_native import DiskPe
from acceptance.local_runtime.sdk_route_observer import policy_digest, SCRIPT

HERE = Path(__file__).resolve().parent
GAME_ENTRIES = {
    'SDK.LoadExtraConfig': (0x5e12810, 'configuration'),
    'Client.BuildVersionUrl': (0x6b0adf0, 'url'),
    'Client.InitSystems': (0x2cc9d30, None),
    'Client.ConfirmExtraConfig': (0x6b11e80, None),
    'SDK.DataActionCallback': (0x5e112b0, None),
    'SDK.LatestGameCallback': (0x1f2a080, None),
    'Client.CheckGameInfoAction': (0x1f2b0d0, None),
    'SDK.GetLatestGame': (0x6ac9380, None),
    'SDK.GameUpdateInit': (0x6ac94e0, None),
    'Client.OverrideRouter': (0x6ae9420, None),
    'Client.BuildNetworkConfigUrl': (0x6b0af30, 'observed_url'),
    'Client.BuildRemoteConfigUrl': (0x6b0b100, 'observed_url'),
    'Client.SetNetworkResponse': (0x6b0a290, None),
}
STRING_EXPORTS = {'length': 'il2cpp_string_length', 'chars': 'il2cpp_string_chars',
                  'create': 'il2cpp_string_new_utf16', 'retain': 'il2cpp_gchandle_new',
                  'release': 'il2cpp_gchandle_free'}
FIXTURE_ENTRIES = {
    'SDK.InitLibrary': 'Ark50InitLibrary', 'SDK.PreInit': 'Ark50PreInit',
    'Client.InitSystems': 'Ark50InitSystems', 'Client.ConfirmExtraConfig': 'Ark50ConfirmConfig',
    'SDK.LoadExtraConfigNative': 'Ark50LoadSdk', 'SDK.DataActionCallback': 'Ark50DataCallback',
    'SDK.LatestGameCallback': 'Ark50LatestGameCallback',
    'SDK.GameUpdateInit': 'Ark50GameUpdateInit',
    'Client.OverrideRouter': 'Ark50OverrideRouter',
    'Client.SetNetworkResponse': 'Ark50SetNetworkResponse',
    'Client.CheckGameInfoAction': 'Ark50CheckGameInfoAction',
    'SDK.LoadExtraConfig': 'Ark50LoadExtraConfig', 'Client.BuildVersionUrl': 'Ark50BuildVersionUrl',
}


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def pin_entry(pe, *, rva=None, export=None):
    if export is not None:
        entry = exports(pe)[export]
        if entry['forwarded']:
            raise ValueError('forwarded_entry_rejected')
        rva = entry['rva']
    if not pe.executable(pe.base + rva):
        raise ValueError('entry_not_executable')
    raw = pe.bytes(pe.offset(pe.base + rva, 32), 32)
    result = {'prefix_bytes': len(raw), 'prefix_sha256': hashlib.sha256(raw).hexdigest()}
    result.update({'export': export} if export is not None else {'rva': rva})
    return result


def module(path, expected):
    path = Path(path).resolve(strict=True)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('module_hash_mismatch: ' + path.name)
    return {'name': path.name, 'path': str(path), 'sha256': expected, 'entries': []}, DiskPe(raw)


def common(policy, file_root, expires_unix_ms):
    if not time.time() * 1000 < expires_unix_ms <= (time.time() + 3600) * 1000:
        raise ValueError('expired_or_excessive_configuration')
    return {'script_sha256': sha256(SCRIPT), 'policy': policy, 'policy_sha256': policy_digest(policy), 'expires_unix_ms': expires_unix_ms,
            'file_root': str(Path(file_root).resolve()), 'file_prefixes': [], 'public_files': [], 'early_modules': []}


def game_descriptor(game, policy, expires_unix_ms):
    game = Path(game).resolve(strict=True)
    pins = json.loads((HERE / 'host_direct_inputs.json').read_text())
    result = common(policy, game, expires_unix_ms)
    assembly, pe = module(game / 'GameAssembly.dll', pins['GameAssembly.dll'])
    assembly['string_api'] = {name: pin_entry(pe, export=export) for name, export in STRING_EXPORTS.items()}
    for name, (rva, kind) in GAME_ENTRIES.items():
        entry = {'name': name, **pin_entry(pe, rva=rva)}
        if kind:
            entry['return_kind'] = kind
        if name == 'SDK.DataActionCallback':
            entry['index_param'] = 0
        if name == 'SDK.GameUpdateInit':
            entry['return_int32'] = True
        if name == 'Client.SetNetworkResponse':
            entry.update(string_param=1,argument_kind='network_response')
        if name == 'Client.OverrideRouter':
            entry.update(string_param=1,argument_kind='route_input')
        if name == 'SDK.LatestGameCallback':
            entry.update(string_param=1, argument_kind='version_response')
        if name == 'Client.CheckGameInfoAction':
            entry.update(argument_kind='version_decision', object_param=0)
        assembly['entries'].append(entry)
    modules = [assembly]
    for filename, names in {
        'U8SDK.dll': ('HGU8SDKInitLibrary', 'HGU8SDKPreInit', 'HGU8SDKLoadExtraConfig'),
        'hgsdk.dll': ('HgSdkSetupSDKConfig', 'HgSdkSetExtraConfig', 'HgSdkInit'),
    }.items():
        sdk, pe = module(game / filename, pins[filename])
        for name in names:
            entry = {'name': name, **pin_entry(pe, export=name)}
            if name in ('HGU8SDKInitLibrary', 'HGU8SDKPreInit'):
                entry['sdk_init'] = True
            if name == 'HGU8SDKLoadExtraConfig':
                entry['index_param'] = 0
            sdk['entries'].append(entry)
        if filename == 'U8SDK.dll':
            # InitLibrary calls this verified body directly, bypassing the named
            # PreInit export. Observe time only; decode no native parameters.
            sdk['entries'].append({'name': 'SDK.PreInitBody', 'sdk_init': True,
                                   **pin_entry(pe, rva=0x67e00)})
        modules.append(sdk)
    result.update(modules=modules, early_modules=['GameAssembly.dll', 'U8SDK.dll', 'hgsdk.dll'],
                  file_prefixes=['u8data/config/', 'sdkdata/'],
                  public_files=[name.lower() for name in json.loads((HERE / 'distribution_config_inputs.json').read_text())])
    return result


def fixture_descriptor(executable, policy, expires_unix_ms):
    executable = Path(executable)
    result = common(policy, executable.parent, expires_unix_ms)
    image, pe = module(executable, sha256(executable))
    image['string_api'] = {name: pin_entry(pe, export=export) for name, export in {
        'length': 'Ark50StringLength', 'chars': 'Ark50StringChars', 'create': 'Ark50StringNew',
        'retain': 'Ark50RetainString', 'release': 'Ark50ReleaseString'}.items()}
    for name, export in FIXTURE_ENTRIES.items():
        entry = {'name': name, **pin_entry(pe, export=export)}
        if name in GAME_ENTRIES and GAME_ENTRIES[name][1]:
            entry['return_kind'] = GAME_ENTRIES[name][1]
        if name in ('SDK.InitLibrary', 'SDK.PreInit'):
            entry['sdk_init'] = True
        if name in ('SDK.LoadExtraConfigNative', 'SDK.DataActionCallback'):
            entry['index_param'] = 0
        if name == 'SDK.GameUpdateInit':
            entry['return_int32'] = True
        if name == 'Client.SetNetworkResponse':
            entry.update(string_param=1,argument_kind='network_response')
        if name == 'Client.OverrideRouter':
            entry.update(string_param=1,argument_kind='route_input')
        if name == 'SDK.LatestGameCallback':
            entry.update(string_param=1, argument_kind='version_response')
        if name == 'Client.CheckGameInfoAction':
            entry.update(argument_kind='version_decision', object_param=0)
        image['entries'].append(entry)
    result.update(modules=[image], file_prefixes=['sdk-'],
                  fixture_state={'module': image['name'], **pin_entry(pe, export='Ark50InitializationState')})
    return result
