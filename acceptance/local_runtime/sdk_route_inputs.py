"""Build fixed input descriptors on disk. Does not load SDKs or start a game."""
import hashlib
import json
from pathlib import Path
import time

from native_pc.inspect_sdk_pe import exports
from native_pc.inspect_sdk_routing_native import DiskPe
from acceptance.local_runtime.sdk_route_observer import policy_digest, SCRIPT

HERE = Path(__file__).resolve().parent
GAME_ENTRIES = {
    'SDK.LoadExtraConfig': (0x5e12810, 'configuration'),
    'Client.BuildVersionUrl': (0x6b0adf0, 'url'),
    'Client.InitSystems': (0x2cc9d30, None),
    'Client.ConfirmExtraConfig': (0x6b11e80, None),
    'SDK.DataActionCallback': (0x5e112b0, None),
    'SDK.ManagedFrame':(0x5e29ad0,None),
    'SDK.TickFrame':(0x5e25de0,None),
    'Client.GameSdkCompleted':(32485744,None),
    'Client.LoginResponse':(32455104,None),
    'Client.SyncResponse':(32462048,None),
    'Client.PlayerReady':(32458144,None),
    'Client.HomeRequested':(32452672,None),
    'Client.PreloginStart':(32610832,None),
    'SDK.AuthResult':(98659600,None),
    'SDK.AuthCompleted':(98660640,None),
    'SDK.AuthUrl':(98607952,'observed_url'),
    'SDK.U8AuthResponse':(98685888,None),
    'Client.ReadyToLoginWork':(32658064,None),
    'SDK.PublicAuth':(98703296,None),
    'Client.LoginViewStart':(32450512,None),
    'Client.StartMainLogin':(32450272,None),
    'Client.InvokeU8Auth':(32454560,None),
    'Client.U8Post':(46967856,None),
    'SDK.PublicLogin':(0x5e221e0,None),
    'SDK.LoginContinuation':(98657936,None),
    'SDK.LoginResult':(98658688,None),
    'SDK.LoginFailure':(98658800,None),
    'SDK.LoginWithPlugin':(98610864,None),
    'SDK.NativePluginLogin':(17942800,None),
    'SDK.NativePluginReady':(17951584,None),
    'SDK.LoginRender':(17949344,None),
    'SDK.WinLogin':(98642944,None),
    'SDK.IsNativePlugin':(98720080,None),
    'SDK.NextFrameDispatch':(98702944,None),
    'SDK.ManagedInitSuccess':(98697200,None),
    'SDK.AsyncCallback':(0x5e10f70,None),
    'SDK.Metadata':(98642320,None),
    'SDK.Message': (0x5e13550, None),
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
    'SDK.LoadExtraConfigNative': 'Ark50LoadSdk', 'SDK.DataActionCallback': 'Ark50DataCallback', 'SDK.Message':'Ark50SdkMessage',
    'SDK.LatestGameCallback': 'Ark50LatestGameCallback',
    'SDK.GameUpdateInit': 'Ark50GameUpdateInit',
    'Client.OverrideRouter': 'Ark50OverrideRouter',
    'Client.SetNetworkResponse': 'Ark50SetNetworkResponse',
    'SDK.QtCreateRequest': 'Ark50QtCreateRequest',
    'SDK.Metadata':'Ark50LoadSdkMetadata',
    'SDK.NativePluginLogin':'Ark50NativePluginLogin','SDK.NativePluginReady':'Ark50NativePluginReady','SDK.LoginRender':'Ark50LoginRender',
    'SDK.NativeLogin':'Ark50SdkLogin','SDK.LoginWithPlugin':'Ark50LoginWithPlugin','SDK.WinLogin':'Ark50WinLogin','SDK.IsNativePlugin':'Ark50IsNativePlugin',
    'Client.GameSdkCompleted':'Ark50GameSdkCompleted',
    'Client.LoginResponse':'Ark50LoginResponse','Client.SyncResponse':'Ark50SyncResponse','Client.PlayerReady':'Ark50PlayerReady','Client.HomeRequested':'Ark50HomeRequested',
    'SDK.AuthResult':'Ark50AuthResult','SDK.AuthCompleted':'Ark50AuthCompleted',
    'Client.PreloginStart':'Ark50PreloginStart','SDK.AuthUrl':'Ark50AuthUrl','SDK.U8AuthResponse':'Ark50U8AuthResponse',
    'SDK.PublicAuth':'Ark50PublicAuth','Client.ReadyToLoginWork':'Ark50ReadyToLoginWork',
    'Client.LoginViewStart':'Ark50LoginViewStart','Client.StartMainLogin':'Ark50StartMainLogin','Client.InvokeU8Auth':'Ark50InvokeU8Auth','Client.U8Post':'Ark50U8Post',
    'SDK.LoginResult':'Ark50LoginResult','SDK.LoginFailure':'Ark50LoginFailure',
    'SDK.LoginContinuation':'Ark50LoginContinuation','SDK.NextFrameDispatch':'Ark50NextFrameDispatch','SDK.ManagedInitSuccess':'Ark50ManagedInitSuccess',
    'SDK.ManagedFrame':'Ark50ManagedFrame','SDK.TickFrame':'Ark50TickFrame','SDK.PublicLogin':'Ark50PublicLogin','SDK.AsyncCallback':'Ark50AsyncCallback',
    'SDK.ObjectDestroy':'Ark50ObjectDestroy','SDK.EventGet':'Ark50EventGet','SDK.EventPost':'Ark50EventPost','SDK.WidgetShow':'Ark50WidgetShow',
    'SDK.HgGrantResult':'Ark50HgGrantResult','SDK.HgBasicResult':'Ark50HgBasicResult','SDK.HgLoginStep':'Ark50HgLoginStep',
    'SDK.HgAppConfig':'Ark50HgAppConfig','SDK.HgServerTime':'Ark50HgServerTime','SDK.HgInitReady':'Ark50HgInitReady',
    'Client.CheckGameInfoAction': 'Ark50CheckGameInfoAction',
    'SDK.LoadExtraConfig': 'Ark50LoadExtraConfig', 'Client.BuildVersionUrl': 'Ark50BuildVersionUrl',
}


OBSERVATION_OPTIONS = {
    'SDK.ManagedFrame':{'argument_kind':'managed_frame'},'SDK.TickFrame':{'argument_kind':'managed_frame'},
    'Client.LoginResponse':{'argument_kind':'game_login_response'},
    'Client.SyncResponse':{'argument_kind':'game_sync_response'},
    'Client.PreloginStart':{'argument_kind':'prelogin_view'},
    'SDK.U8AuthResponse':{'argument_kind':'u8_auth_response','string_param':1},
    'SDK.AuthResult':{'argument_kind':'u8_auth_result'},
    'Client.LoginViewStart':{'argument_kind':'game_login_view'},
    'Client.U8Post':{'argument_kind':'game_u8_post'},
    'SDK.PublicLogin':{'argument_kind':'managed_login_entry'},
    'SDK.LoginResult':{'argument_kind':'managed_login_result','string_param':1},
    'SDK.LoginFailure':{'argument_kind':'managed_login_failure'},
    'SDK.IsNativePlugin':{'return_bool':True},
    'SDK.NativePluginReady':{'return_bool':True},
    'SDK.LoginRender':{'argument_kind':'managed_login_render'},
    'SDK.Metadata':{'argument_kind':'sdk_metadata_return'},
    'SDK.AsyncCallback':{'argument_kind':'sdk_async_callback','string_param':1,'index_param':0},
    "SDK.ObjectDestroy":{"argument_kind":"sdk_object_destroy"},
    "SDK.EventGet":{"argument_kind":"sdk_event_source"},
    "SDK.EventPost":{"argument_kind":"sdk_event_post"},
    "SDK.WidgetShow":{"argument_kind":"sdk_widget_show"},
    "SDK.HgAppConfig":{"scalar_param":1,"scalar_kind":"network_error"},
    "SDK.HgGrantResult":{"scalar_param":1,"scalar_kind":"network_error","argument_kind":"sdk_grant_result","object_param":2},
    "SDK.HgBasicResult":{"scalar_param":1,"scalar_kind":"network_error"},
    "SDK.HgLoginStep":{"scalar_param":1,"scalar_kind":"login_step","secondary_scalar_param":2},
    "SDK.HgServerTime":{"scalar_param":1,"scalar_kind":"network_error"},
    "SDK.HgInitReady":{"scalar_param":1,"scalar_kind":"success_bool"},
    "SDK.Message":{"argument_kind":"sdk_message","tag_param":0,"payload_param":1},
    "SDK.DataActionCallback": {
        "index_param": 0
    },
    "SDK.GameUpdateInit": {
        "return_int32": True
    },
    "SDK.QtCreateRequest": {
        "argument_kind": "qt_request"
    },
    "Client.SetNetworkResponse": {
        "string_param": 1,
        "argument_kind": "network_response"
    },
    "Client.OverrideRouter": {
        "string_param": 1,
        "argument_kind": "route_input"
    },
    "SDK.LatestGameCallback": {
        "string_param": 1,
        "argument_kind": "version_response"
    },
    "Client.CheckGameInfoAction": {
        "argument_kind": "version_decision",
        "object_param": 0
    }
}

MANAGED_EXPORTS={
    'domain':'il2cpp_domain_get','assembly':'il2cpp_domain_assembly_open','image':'il2cpp_assembly_get_image',
    'klass':'il2cpp_class_from_name','method':'il2cpp_class_get_method_from_name','token':'il2cpp_method_get_token',
    'flags':'il2cpp_method_get_flags','count':'il2cpp_method_get_param_count','object_class':'il2cpp_object_get_class',
    'assignable':'il2cpp_class_is_assignable_from','invoke':'il2cpp_runtime_invoke','thread':'il2cpp_thread_current'}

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
    result['normal_game_startup'] = True
    assembly, pe = module(game / 'GameAssembly.dll', pins['GameAssembly.dll'])
    assembly['string_api'] = {name: pin_entry(pe, export=export) for name, export in STRING_EXPORTS.items()}
    assembly['managed_api']={name:pin_entry(pe,export=export) for name,export in MANAGED_EXPORTS.items()}
    for name, (rva, kind) in GAME_ENTRIES.items():
        entry = {'name': name, **pin_entry(pe, rva=rva)}
        if kind:
            entry['return_kind'] = kind
        entry.update(OBSERVATION_OPTIONS.get(name, {}))
        assembly['entries'].append(entry)
    modules = [assembly]
    for filename, names in {
        'U8SDK.dll': ('HGU8SDKInitLibrary', 'HGU8SDKPreInit', 'HGU8SDKLoadExtraConfig','HGU8SDKLogin'),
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
            sdk['qt_api']={'sdk_login':pin_entry(pe,export='HGU8SDKLogin')}
        if filename == 'U8SDK.dll':
            # InitLibrary calls this verified body directly, bypassing the named
            # PreInit export. Observe time only; decode no native parameters.
            sdk['entries'].append({'name': 'SDK.PreInitBody', 'sdk_init': True,
                                   **pin_entry(pe, rva=0x67e00)})
        if filename == 'hgsdk.dll':
            sdk['qt_api']={key:pin_entry(pe,rva=rva) for key,rva in {'sdk_event_post':0x85c10,'map_insert':0x43c10,'map_destroy':0x15a80}.items()}
            sdk['entries'].append({'name':'SDK.EventGet','argument_kind':'sdk_event_source',**pin_entry(pe,rva=0x86220)})
            sdk['entries'].append({'name':'SDK.EventPost','argument_kind':'sdk_event_post',**pin_entry(pe,rva=0x85c10)})
            # Qt moc metadata pins QHgSdkImpl::onAppConfig/onServerTimer
            # (this, NetworkError, const opaque-result&) and initReady(this,bool).
            # Only the verified scalar is read; result structures stay opaque.
            for name,rva in {'SDK.HgAppConfig':0x737a0,'SDK.HgServerTime':0x73ca0,'SDK.HgInitReady':0xafb60,'SDK.HgGrantResult':0x47d50,'SDK.HgBasicResult':0x46880,'SDK.HgLoginStep':0x46340}.items():
                sdk['entries'].append({'name':name,**pin_entry(pe,rva=rva),**OBSERVATION_OPTIONS[name]})
        modules.append(sdk)
    # These Qt SDK dependencies are pinned separately; the existing 17-file
    # client admission remains mandatory. Named exports plus x64 bodies establish
    # MSVC this/sret ordering; no SDK account/config pointer is guessed.
    for filename, expected, functions in (
        ('Qt5Core.dll','8966411e8882de9b99368877062db4b2b09c77537f19207cec1152160285034f',{"grant_string_size":"?size@QString@@QEBAHXZ","grant_string_utf16":"?utf16@QString@@QEBAPEBGXZ","bytes_from_utf8":"??0QByteArray@@QEAA@PEBDH@Z","map_create":"?createData@QMapDataBase@@SAPEAU1@XZ","inherits":"?inherits@QObject@@QEBA_NPEBD@Z","to_encoded":"?toEncoded@QUrl@@QEBA?AVQByteArray@@V?$QUrlTwoFlags@W4UrlFormattingOption@QUrl@@W4ComponentFormattingOption@2@@@@Z","data":"?constData@QByteArray@@QEBAPEBDXZ","size":"?size@QByteArray@@QEBAHXZ","bytes_destroy":"??1QByteArray@@QEAA@XZ","url_destroy":"??1QUrl@@QEAA@XZ","string_from_utf8":"?fromUtf8@QString@@SA?AV1@PEBDH@Z","string_destroy":"??1QString@@QEAA@XZ","url_from_string":"??0QUrl@@QEAA@AEBVQString@@W4ParsingMode@0@@Z"}),
        ('Qt5Network.dll','a945c01410c751fdd44307cba7d03c9e4ebf1b93ac230867472790e2e4f33da7',{"request_url":"?url@QNetworkRequest@@QEBA?AVQUrl@@XZ","request_copy":"??0QNetworkRequest@@QEAA@AEBV0@@Z","request_empty":"??0QNetworkRequest@@QEAA@XZ","request_set_url":"?setUrl@QNetworkRequest@@QEAAXAEBVQUrl@@@Z","request_destroy":"??1QNetworkRequest@@QEAA@XZ"})):
        sdk, pe = module(game / filename, expected)
        sdk['qt_api'] = {name:pin_entry(pe,export=export) for name,export in functions.items()}
        if filename == 'Qt5Core.dll':
            sdk['entries'].append({'name':'SDK.ObjectDestroy','argument_kind':'sdk_object_destroy',**pin_entry(pe,export='??1QObject@@UEAA@XZ')})
        if filename == 'Qt5Network.dll':
            sdk['entries'].append({'name':'SDK.QtCreateRequest','argument_kind':'qt_request',
                **pin_entry(pe,export='?createRequest@QNetworkAccessManager@@MEAAPEAVQNetworkReply@@W4Operation@1@AEBVQNetworkRequest@@PEAVQIODevice@@@Z')})
        modules.append(sdk)
    dispatch,pe=module(game/'QtUIFrame.dll','8ccaaf651d0de4979d4f5f0cb998058725a9e4da181acbaab0636098e2aa8059')
    dispatch['qt_api']={'sdk_dispatch':pin_entry(pe,export='workAsynPluginThread_UIFrame')}
    modules.append(dispatch)
    widgets,pe=module(game/'Qt5Widgets.dll','44626713dfd5a7f845cc99227ae2f4cde856b70fa1cf04105dae609ec293f8db')
    widgets['entries']=[{'name':'SDK.WidgetShow','argument_kind':'sdk_widget_show',**pin_entry(pe,export='?show@QWidget@@QEAAXXZ')}]
    modules.append(widgets)
    result.update(modules=modules, early_modules=['GameAssembly.dll', 'U8SDK.dll', 'hgsdk.dll','Qt5Network.dll','Qt5Widgets.dll'],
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
        if name == 'SDK.LoadExtraConfigNative':
            entry['index_param'] = 0
        entry.update(OBSERVATION_OPTIONS.get(name, {}))
        image['entries'].append(entry)
    image['managed_api']={name:pin_entry(pe,export='Ark50Managed_'+name) for name in MANAGED_EXPORTS}
    image['qt_api'] = {key:pin_entry(pe,export=export) for key,export in {
        'grant_string_size':'Ark50GrantStringSize','grant_string_utf16':'Ark50GrantStringUtf16',
        'sdk_dispatch':'Ark50Dispatch','sdk_login':'Ark50SdkLogin','sdk_event_post':'Ark50EventPost','map_insert':'Ark50MapInsert','map_destroy':'Ark50MapDestroy',
        'bytes_from_utf8':'Ark50BytesUtf8','map_create':'Ark50MapCreate','inherits':'Ark50Inherits',
        'request_url':'Ark50QtUrl','to_encoded':'Ark50QtEncoded','data':'Ark50QtData','size':'Ark50QtSize',
        'bytes_destroy':'Ark50QtDestroy','url_destroy':'Ark50QtDestroy','string_destroy':'Ark50QtDestroy',
        'string_from_utf8':'Ark50QtUtf8','url_from_string':'Ark50QtFromString','request_copy':'Ark50QtCopy',
        'request_empty':'Ark50QtEmpty','request_set_url':'Ark50QtSetUrl','request_destroy':'Ark50QtDestroy'}.items()}
    result.update(modules=[image], file_prefixes=['sdk-'],
                  fixture_state={'module': image['name'], **pin_entry(pe, export='Ark50InitializationState')})
    return result


def add_dispatch_helper(binding,path):
    helper,pe=module(path,sha256(path))
    helper['qt_api']={key:pin_entry(pe,export=name) for key,name in {'helper_submit':'Ark50SubmitSynthetic','helper_stage':'Ark50DispatchStage','helper_state':'Ark50DispatchState','helper_cancel':'Ark50CancelSynthetic'}.items()}
    binding['modules'].append(helper)
    binding['dispatch_helper']={'path':helper['path'],'sha256':helper['sha256']}
