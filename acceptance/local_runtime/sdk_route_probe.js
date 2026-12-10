'use strict';
// This source is shared byte-for-byte by the owned native fixture and the client package.
// The controller verifies launch handle/birth and hashes before supplying observerPlan.
const plan = observerPlan;
if (!Array.isArray(plan.modules) || !Array.isArray(plan.early_modules)) throw new Error('invalid_module_plan');
const events = [];
const handles = new Map();
const pins = [];
const hooks = [];
const installed = new Set();
const qt = Object.create(null), qtAddresses=Object.create(null), managed=Object.create(null);
let sdkInitialized=false, sdkLoginIssued=false, nativeSdkLoginIssued=false, pluginLoginPending=false, nativePluginVerified=false, nativePluginReady=false, syntheticPostIssued=false, eventSource=null;
let sdkLoginAccepted=false,sdkAccountMatches=false,gameLoginController=null,gameThread=null,gameLoginIssued=false,localNetworkReady=false,sdkAuthIssued=false,preloginView=null,preloginThread=null,preloginReady=false,preloginRequested=false,u8AuthAccepted=false,u8AuthCompleted=false,u8UidDigest=null,gameLoginAccepted=false,gameSyncAccepted=false,gameSdkCompleted=false;
const synthetic=plan.private_synthetic_identity;
if (synthetic!==undefined && (Object.keys(synthetic).sort().join(',')!=='password,phone' ||
    !/^000[0-9]{8}$/.test(synthetic.phone) || typeof synthetic.password!=='string' ||
    synthetic.password.length<20 || synthetic.password.length>96 ||
    !plan.policy.routes.some(r=>r.original==='https://as.hypergryph.com/user/auth/v1/token_by_phone_password')))
    throw new Error('invalid_private_synthetic_identity');
const entryStates = new Map();
const coverageGaps = [];
const widgetTypesSeen=new Set();
for (const module of plan.modules) for (const entry of module.entries) {
    const key = module.name.toLowerCase() + '!' + entry.name;
    entryStates.set(key, { module: module.name, name: entry.name, sdk_init: entry.sdk_init === true,
        return_kind: entry.return_kind || null, target_verified: false, installed_sequence: null,
        first_call_sequence: null, call_count: 0, coverage: 'not_installed' });
}
let sequence = 0, armed = false, ready = false, failed = null, api = null, fixtureState = null;
let installationStage = 'validate_process';
const moduleStates = new Map(plan.modules.map(spec => [spec.name.toLowerCase(),
    { name: spec.name, stage: 'waiting_load' }]));
const pending = () => Array.from(moduleStates.values()).filter(row => row.stage !== 'installed').map(row => row.name);
function notify(type, details) {
    send(Object.assign({ type, pid: Process.id, run_id: plan.run_id, policy_sha256: plan.policy_sha256 }, details));
}
const normalize = value => value.replace(/\//g, '\\').toLowerCase();
const digest = value => Checksum.compute('sha256', value);
const qpcModule = Process.getModuleByName('kernel32.dll');
const counter = new NativeFunction(qpcModule.getExportByName('QueryPerformanceCounter'), 'bool', ['pointer'], { scheduling: 'exclusive' });
const clockBuffer = Memory.alloc(8);
function stamp() { counter(clockBuffer); return clockBuffer.readU64().toString(); }
function event(kind, details) {
    if (events.length >= 2048) { failed = failed || 'event_limit'; return; }
    const row = Object.assign({ sequence: ++sequence, kind, qpc: stamp() }, details);
    events.push(row);
    if(plan.private_journal_path!==undefined && ['configuration','configuration_converted','version_url','request_url','converted','sdk_request','sdk_request_converted','sdk_stage','sdk_event_source','sdk_event_thread_mismatch','normal_sdk_login_requested','synthetic_auth_queued','synthetic_auth_api_error','network_response','native_exception','sdk_async_callback','managed_sdk_login_invoked','managed_sdk_api_error','normal_sdk_login_observed','normal_native_sdk_login_requested','managed_sdk_business_login_invoked','sdk_metadata','post_grant_sdk_metadata_observed','sdk_grant_result','sdk_widget_shown','sdk_cached_account','managed_sdk_login_result','game_login_view','game_login_requested','normal_sdk_auth_requested','normal_prelogin_transition','u8_auth_response','u8_auth_completed','game_response_consumed','game_local_player_ready','game_home_requested','game_u8_request','game_u8_request_converted','rejected'].includes(kind)) {
        try {
            const journal=new File(plan.private_journal_path,'a');
            try { journal.write(JSON.stringify(Object.assign({pid:Process.id,run_id:plan.run_id},row))+'\n'); journal.flush(); } finally { journal.close(); }
        } catch(error) { failed=failed||'private_journal_failed'; notify('sdk_route_failed',{code:'private_journal_failed'}); }
    }
    if (kind.startsWith('module_') || kind === 'installation_stage')
        notify('sdk_route_progress', Object.assign({ kind }, details));
    return row;
}
function fail(code) {
    if (failed !== null) return;
    failed = code;
    installationStage = 'failed';
    event('rejected', { code });
    notify('sdk_route_failed', { code });
}
function fileHash(path) {
    const file = new File(path, 'rb');
    const hash = new Checksum('sha256');
    try {
        for (;;) {
            const block = file.readBytes(65536);
            if (block.byteLength === 0) break;
            hash.update(block);
        }
        return hash.getString();
    } finally { file.close(); }
}
function target(module, spec) {
    const address = spec.export ? module.getExportByName(spec.export) : module.base.add(spec.rva);
    const region = Process.findRangeByAddress(address);
    if (Process.findModuleByAddress(address)?.base.compare(module.base) !== 0 ||
        region === null || !region.protection.includes('x') ||
        digest(address.readByteArray(spec.prefix_bytes)) !== spec.prefix_sha256) {
        throw new Error('entry_fingerprint_mismatch');
    }
    return address;
}
function stringValue(value) {
    if (value.isNull()) throw new Error('null_string');
    const length = api.length(value);
    if (length < 0 || length > 65536) throw new Error('malformed_string_length');
    if (length === 0) return '';
    const chars = api.chars(value);
    if (chars.isNull()) throw new Error('null_string_chars');
    return chars.readUtf16String(length);
}
function makeString(value) {
    if (pins.length >= 128) throw new Error('retained_string_limit');
    const text = Memory.allocUtf16String(value);
    const result = api.create(text, value.length);
    if (result.isNull()) throw new Error('string_allocation_failed');
    const handle = api.retain(result, 0);
    if (handle === 0) throw new Error('string_retention_failed');
    pins.push(handle);
    return result;
}
function shape(value, depth) {
    if (value === null) return { type: 'null' };
    if (typeof value === 'string') return { type: 'string', chars: value.length, sha256: digest(value) };
    if (typeof value !== 'object') return { type: typeof value };
    if (Array.isArray(value)) return { type: 'array', length: value.length };
    if (depth === 3) return { type: 'object' };
    const fields = Object.create(null);
    const names = Object.keys(value).sort();
    if (names.length > 128) throw new Error('configuration_field_limit');
    for (const name of names) fields[name] = shape(value[name], depth + 1);
    return { type: 'object', fields };
}
function publicTarget(value) {
    // Never emit query values, fragments or userinfo to the public receipt.
    const match = /^(https?):\/\/([^\/?#@]+)(\/[^?#]*)?(?:\?[^#]*)?$/.exec(value);
    if (!match) return { chars: value.length, sha256: digest(value), target: null };
    return { chars: value.length, sha256: digest(value), target: match[1] + '://' + match[2] + (match[3] || '/') };
}
function networkTargets(config) {
    // Only the statically verified SDK networkOptions fields; no account/payment scan.
    const names = ['routerUrl', 'gameServerUrl', 'sdkServerUrl', 'u8ServerUrl', 'hotUpdateUrl', 'configUrl', 'versionUrl'];
    const options = config.networkOptions;
    const present = options !== null && typeof options === 'object' && !Array.isArray(options);
    const summary = Object.create(null), originals = Object.create(null);
    for (const name of names) {
        if (!present || !Object.prototype.hasOwnProperty.call(options, name)) { summary[name] = { present: false }; continue; }
        const value = options[name];
        summary[name] = { present: true, type: value === null ? 'null' : typeof value };
        if (typeof value === 'string') {
            summary[name].url = publicTarget(value);
            originals[name] = value;
        }
    }
    return { network_targets: summary, private_network_targets: originals };
}

function localRouteAllowed(route) {
    if(/^https:\/\/as\.hypergryph\.com\/u8\/user\/info\/v2\/agreement_version(?:[?]|$)/.test(route.original)) {
        const source=/^https:\/\/as\.hypergryph\.com\/u8\/user\/info\/v2\/agreement_version\?(token=[a-f0-9]{32})$/.exec(route.original);
        const local=/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/u8\/user\/info\/v2\/agreement_version\?(.+)$/.exec(route.local);
        return source!==null && local!==null && source[1]===local[1];
    }
    if(new RegExp('^https://as[.]hypergryph[.]com/user/info/v1/basic(?:[?]|$)').test(route.original)) {
        const source=new RegExp('^https://as[.]hypergryph[.]com/user/info/v1/basic[?](token=[a-f0-9]{32})$').exec(route.original);
        const local=new RegExp('^http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}/user/info/v1/basic[?](.+)$').exec(route.local);
        return source!==null && local!==null && source[1]===local[1];
    }
    const sdkSource=/^https:\/\/as\.hypergryph\.com\/app\/v1\/config\?(appCode=[A-Za-z0-9_-]{16}&platform=[0-9])$/.exec(route.original);
    const sdkLocal=/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/app\/v1\/config\?(.+)$/.exec(route.local);
    if (sdkSource !== null && sdkLocal !== null && sdkSource[1] === sdkLocal[1]) return true;
    if (sdkSource !== null && /^http:\/\/127\.0\.0\.1:[0-9]+\/app\/v1\/config(?:\?|$)/.test(route.local)) return false;
    if (/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/[A-Za-z0-9_./%-]*$/.test(route.local)) return true;
    return /^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/api\/game\/get_latest\?platform=Windows$/.test(route.local) &&
        /^https:\/\/launcher\.hypergryph\.com\/api\/game\/get_latest\?appcode=[A-Za-z0-9._%-]+&channel=[A-Za-z0-9._%-]+&version=[A-Za-z0-9._%-]+&platform=Windows&sub_channel=[A-Za-z0-9._%-]+&source=[A-Za-z0-9._%-]+$/.test(route.original);
}

function qtCall(key,...args) {
    try { return qt[key](...args); }
    catch (error) {
        const failure=new Error('qt_native_api_failed');
        failure.api=key; failure.private_detail=String(error); throw failure;
    }
}

function installQtApi(module, specs) {
    const signatures = {
        helper_stage:['int',[]],helper_cancel:['void',[]],helper_submit:['int',['pointer']],helper_state:['int',[]],sdk_dispatch:['void',['pointer']],
        grant_string_size:['int',['pointer']],grant_string_utf16:['pointer',['pointer']],
        sdk_login:['void',[]],sdk_event_post:['void',['pointer','int','pointer','pointer','pointer','pointer']],
        map_create:['pointer',[]],map_destroy:['void',['pointer']],
        map_insert:['pointer',['pointer','pointer','pointer','pointer']],
        bytes_from_utf8:['pointer',['pointer','pointer','int']],inherits:['bool',['pointer','pointer']],
        to_encoded:['pointer',['pointer','pointer','int']], data:['pointer',['pointer']], size:['int',['pointer']],
        bytes_destroy:['void',['pointer']], url_destroy:['void',['pointer']],
        string_from_utf8:['pointer',['pointer','pointer','int']], string_destroy:['void',['pointer']],
        url_from_string:['pointer',['pointer','pointer','int']], request_url:['pointer',['pointer','pointer']],
        request_copy:['pointer',['pointer','pointer']], request_empty:['pointer',['pointer']],
        request_set_url:['void',['pointer','pointer']], request_destroy:['void',['pointer']],
    };
    for (const [key,spec] of Object.entries(specs)) {
        if (signatures[key] === undefined) throw new Error('unknown_qt_api');
        const address=target(module,spec); qtAddresses[key]=address;
        qt[key] = new NativeFunction(address,...signatures[key],{scheduling:'exclusive',
            // Default preserves Interceptor callbacks; do not reactivate Stalker.
            traps:'default'});
    }
}

function installManagedApi(module,specs) {
    const signatures={domain:['pointer',[]],assembly:['pointer',['pointer','pointer']],image:['pointer',['pointer']],
        klass:['pointer',['pointer','pointer','pointer']],method:['pointer',['pointer','pointer','int']],
        token:['uint32',['pointer']],flags:['uint32',['pointer','pointer']],count:['uint32',['pointer']],
        object_class:['pointer',['pointer']],assignable:['bool',['pointer','pointer']],
        invoke:['pointer',['pointer','pointer','pointer','pointer']],thread:['pointer',[]]};
    for(const [key,spec] of Object.entries(specs)) {
        if(signatures[key]===undefined) throw new Error('unknown_managed_sdk_api');
        managed[key]=new NativeFunction(target(module,spec),...signatures[key],{scheduling:'cooperative'});
    }
}
function invokeManagedSdkLogin(thread) {
    if(plan.normal_game_startup===true || synthetic===undefined || sdkLoginIssued || !sdkInitialized || !ready || failed!==null) return;
    if(Date.now()>=plan.expires_unix_ms) { fail('expired_configuration'); return; }
    try {
        if(managed.thread().isNull()) throw new Error('managed_sdk_thread_not_attached');
        const assembly=managed.assembly(managed.domain(),Memory.allocUtf8String('Hypergryph.OneChannel.dll'));
        if(assembly.isNull()) throw new Error('managed_sdk_assembly_unavailable');
        const image=managed.image(assembly);
        const base=managed.klass(image,Memory.allocUtf8String('U8.SDK'),Memory.allocUtf8String('U8SDKInterface'));
        const win=managed.klass(image,Memory.allocUtf8String('U8.SDK'),Memory.allocUtf8String('SDKInterfaceWIN'));
        if(base.isNull() || win.isNull()) throw new Error('managed_sdk_class_unavailable');
        function method(name,token,isStatic) {
            const result=managed.method(base,Memory.allocUtf8String(name),0), impl=Memory.alloc(4);
            impl.writeU32(0);
            if(result.isNull() || managed.token(result)!==token || managed.count(result)!==0 ||
                ((managed.flags(result,impl)&16)!==0)!==isStatic) throw new Error('managed_sdk_method_identity_mismatch');
            return result;
        }
        function invoke(method,object) {
            const exception=Memory.alloc(8); exception.writePointer(ptr(0));
            const result=managed.invoke(method,object,ptr(0),exception);
            if(!exception.readPointer().isNull()) throw new Error('managed_sdk_invocation_exception');
            return result;
        }
        const getter=method('get_Instance',100663601,true), login=method('PublicLogin',100663627,false);
        const instance=invoke(getter,ptr(0));
        if(instance.isNull()) throw new Error('managed_sdk_instance_unavailable');
        const actual=managed.object_class(instance);
        if(!actual.equals(win) || !managed.assignable(base,actual)) throw new Error('managed_sdk_instance_type_mismatch');
        sdkLoginIssued=true;
        event('normal_sdk_login_requested',{entry:'U8SDKInterface.PublicLogin',method_token:100663627,thread});
        const promise=invoke(login,instance);
        if(promise.isNull()) throw new Error('managed_sdk_login_promise_missing');
        for(const value of [instance,promise]) {
            const handle=api.retain(value,0); if(handle===0) throw new Error('managed_sdk_retention_failed'); pins.push(handle);
        }
        event('managed_sdk_login_invoked',{token:100663627,thread,promise_returned:true});
    } catch(error) { event('managed_sdk_api_error',{code:error.message}); fail(error.message); }
}

function invokeSdkBusinessLogin(dialog,thread) {
    if(synthetic===undefined || nativeSdkLoginIssued || !nativePluginVerified || !nativePluginReady || !sdkLoginIssued) return;
    if(!ready || failed!==null || Date.now()>=plan.expires_unix_ms) { fail('managed_business_login_not_ready'); return; }
    try {
        if(managed.thread().isNull()) throw new Error('managed_sdk_thread_not_attached');
        const assembly=managed.assembly(managed.domain(),Memory.allocUtf8String('Assembly-CSharp.dll'));
        if(assembly.isNull()) throw new Error('managed_game_assembly_unavailable');
        const klass=managed.klass(managed.image(assembly),Memory.allocUtf8String('HGSDK.V2'),Memory.allocUtf8String('HGSDKV2LoginDialog'));
        if(klass.isNull() || !managed.object_class(dialog).equals(klass)) throw new Error('managed_sdk_dialog_type_mismatch');
        const method=managed.method(klass,Memory.allocUtf8String('_LoginImpl'),2),impl=Memory.alloc(4);impl.writeU32(0);
        if(method.isNull() || managed.token(method)!==100664745 || managed.count(method)!==2 || (managed.flags(method,impl)&16)!==0) throw new Error('managed_sdk_business_method_mismatch');
        // The ordinary _Login() body selects type=1 when HasCachedUser is false.
        // Supply only the validated synthetic phone through this normal SDK option;
        // do not read/change UI controls or use a cached account.
        const type=Memory.alloc(4);type.writeS32(1);const args=Memory.alloc(16);args.writePointer(type);args.add(8).writePointer(makeString(synthetic.phone));
        const exception=Memory.alloc(8);exception.writePointer(ptr(0));
        nativeSdkLoginIssued=true;
        event('normal_native_sdk_login_requested',{entry:'HGSDKV2LoginDialog._LoginImpl',method_token:100664745,login_type:1,cached_phone:false,synthetic_phone_supplied:true,thread});
        managed.invoke(method,dialog,args,exception);
        if(!exception.readPointer().isNull()) throw new Error('managed_sdk_business_invocation_exception');
        event('managed_sdk_business_login_invoked',{method_token:100664745,thread});
    } catch(error) { event('managed_sdk_api_error',{code:error.message}); fail(error.message); }
}

let sdkMetaClass=null,sdkMetaDigest=null,grantObserved=false,postGrantMetaObserved=false;
function observeSdkMetadata(result,state,source='normal_return') {
    try {
        const data={present:!result.isNull()};
        if(data.present) {
            if(sdkMetaClass===null) {
                const assembly=managed.assembly(managed.domain(),Memory.allocUtf8String('Hypergryph.OneChannel.dll'));
                if(assembly.isNull()) throw new Error('sdk_metadata_assembly_missing');
                sdkMetaClass=managed.klass(managed.image(assembly),Memory.allocUtf8String('U8.SDK'),Memory.allocUtf8String('SDKMeta'));
            }
            if(sdkMetaClass.isNull() || !managed.object_class(result).equals(sdkMetaClass)) throw new Error('sdk_metadata_class_mismatch');
            // Fixed v29 SDKMeta class: token String +0x28, extension String +0x38.
            // Retain only length/digest/JSON structure; no account/token value is emitted.
            for(const [name,offset] of [['token',0x28],['extension',0x38]]) {
                const value=result.add(offset).readPointer();
                if(value.isNull()) data[name]={present:false};
                else {
                    const text=stringValue(value);data[name]={present:true,chars:text.length,sha256:digest(text)};
                    if(name==='extension') { let parsed=null;try{parsed=JSON.parse(text);}catch(_){};data[name].structure=shape(parsed,0); }
                }
            }
        }
        const hash=digest(JSON.stringify(data));state.last_sdk_metadata=data;
        if(hash!==sdkMetaDigest) { sdkMetaDigest=hash; event('sdk_metadata',Object.assign({source},data)); }
    } catch(error) { event('managed_sdk_api_error',{code:error.message});fail('sdk_metadata_decode_failed'); }
}

function observePostGrantMetadata(thread) {
    if(!grantObserved || postGrantMetaObserved || !syntheticPostIssued || failed!==null || !ready) return;
    postGrantMetaObserved=true;
    try {
        if(Date.now()>=plan.expires_unix_ms) throw new Error('expired_configuration');
        if(managed.thread().isNull()) throw new Error('managed_sdk_thread_not_attached');
        const assembly=managed.assembly(managed.domain(),Memory.allocUtf8String('Hypergryph.OneChannel.dll'));
        const klass=managed.klass(managed.image(assembly),Memory.allocUtf8String('U8.SDK'),Memory.allocUtf8String('U8SDKInterface'));
        function call(name,token,isStatic,object) {
            const method=managed.method(klass,Memory.allocUtf8String(name),0),impl=Memory.alloc(4);impl.writeU32(0);
            if(method.isNull() || managed.token(method)!==token || managed.count(method)!==0 || (((managed.flags(method,impl)&16)!==0)!==isStatic)) throw new Error('managed_sdk_metadata_method_mismatch');
            const exception=Memory.alloc(8);exception.writePointer(ptr(0));
            const result=managed.invoke(method,object,ptr(0),exception);
            if(!exception.readPointer().isNull()) throw new Error('managed_sdk_metadata_invocation_exception');
            return result;
        }
        const instance=call('get_Instance',100663601,true,ptr(0));
        if(instance.isNull() || !managed.assignable(klass,managed.object_class(instance))) throw new Error('managed_sdk_instance_type_mismatch');
        const result=call('PublicLoadSDKMeta',100663658,false,instance),state={};
        observeSdkMetadata(result,state,'post_grant_normal_api');
        event('post_grant_sdk_metadata_observed',{thread,state:state.last_sdk_metadata});
        {
            const game=managed.assembly(managed.domain(),Memory.allocUtf8String('Assembly-CSharp.dll'));
            const type=managed.klass(managed.image(game),Memory.allocUtf8String('HGSDK.V2'),Memory.allocUtf8String('HGSDKV2'));
            const method=managed.method(type,Memory.allocUtf8String('GetRecentLoginUserFromSDK'),0),impl=Memory.alloc(4);impl.writeU32(0);
            if(method.isNull() || managed.token(method)!==100664714 || managed.count(method)!==0 || (managed.flags(method,impl)&16)===0) throw new Error('managed_sdk_account_query_method_mismatch');
            const exception=Memory.alloc(8);exception.writePointer(ptr(0));
            const value=managed.invoke(method,ptr(0),ptr(0),exception);
            if(!exception.readPointer().isNull()) throw new Error('managed_sdk_account_query_exception');
            const phone=value.isNull() ? null : stringValue(value);
            sdkAccountMatches=phone===synthetic.phone;
            event('sdk_cached_account',{observed:true,present:phone!==null,chars:phone?.length??0,matches_synthetic:phone===synthetic.phone});
        }
    } catch(error) { event('managed_sdk_api_error',{code:error.message});fail(error.message); }
}


// The fixed StartMainLoginProcess body explicitly accepts a null LoginListener;
// its normal path invokes PublicAuth and schedules the SDK's next-frame request.
function captureGameLoginView(object,thread) {
    if(synthetic===undefined || gameLoginController!==null) return;
    const assembly=managed.assembly(managed.domain(),Memory.allocUtf8String('Assembly-CSharp.dll'));
    const klass=managed.klass(managed.image(assembly),Memory.allocUtf8String('Torappu.UI.Login'),Memory.allocUtf8String('LoginViewController'));
    if(klass.isNull() || object.isNull() || !managed.object_class(object).equals(klass)) throw new Error('game_login_view_type_mismatch');
    const handle=api.retain(object,0); if(handle===0) throw new Error('game_login_view_retention_failed');pins.push(handle);
    gameLoginController=object;gameThread=thread;event('game_login_view',{thread,verified:true});
}
function invokeGameLogin(thread) {
    if(plan.normal_game_startup===true && !gameSdkCompleted) return;
    if(synthetic===undefined || gameLoginIssued || gameLoginController===null || !sdkLoginAccepted || !sdkAccountMatches || !localNetworkReady || !ready || failed!==null) return;
    try {
        if(Date.now()>=plan.expires_unix_ms) throw new Error('expired_configuration');
        if(thread!==gameThread || managed.thread().isNull()) throw new Error('game_login_thread_mismatch');
        const klass=managed.object_class(gameLoginController);
        const method=managed.method(klass,Memory.allocUtf8String('StartMainLoginProcess'),1),impl=Memory.alloc(4);impl.writeU32(0);
        if(method.isNull() || managed.token(method)!==100810491 || managed.count(method)!==1 || (managed.flags(method,impl)&16)!==0) throw new Error('game_login_method_mismatch');
        const args=Memory.alloc(8);args.writePointer(ptr(0));const exception=Memory.alloc(8);exception.writePointer(ptr(0));
        gameLoginIssued=true;
        event('game_login_requested',{method_token:100810491,thread,null_listener:true,synthetic_sdk_result:true,local_network:true});
        managed.invoke(method,gameLoginController,args,exception);
        if(!exception.readPointer().isNull()) throw new Error('game_login_invocation_exception');
    } catch(error) {event('managed_sdk_api_error',{code:error.message});fail(error.message);}
}


function invokeSdkAuth(thread) {
    if(plan.normal_game_startup===true || synthetic===undefined || sdkAuthIssued || gameLoginController!==null || !sdkLoginAccepted || !sdkAccountMatches || !localNetworkReady || !ready || failed!==null) return;
    try {
        if(Date.now()>=plan.expires_unix_ms) throw new Error('expired_configuration');
        if(managed.thread().isNull()) throw new Error('managed_sdk_thread_not_attached');
        const assembly=managed.assembly(managed.domain(),Memory.allocUtf8String('Hypergryph.OneChannel.dll'));
        const klass=managed.klass(managed.image(assembly),Memory.allocUtf8String('U8.SDK'),Memory.allocUtf8String('U8SDKInterface'));
        const getter=managed.method(klass,Memory.allocUtf8String('get_Instance'),0),method=managed.method(klass,Memory.allocUtf8String('PublicAuth'),1),impl=Memory.alloc(4);impl.writeU32(0);
        if(getter.isNull() || managed.token(getter)!==100663601 || method.isNull() || managed.token(method)!==100663629 || managed.count(method)!==1 || (managed.flags(method,impl)&16)!==0) throw new Error('managed_sdk_auth_method_mismatch');
        const exception=Memory.alloc(8);exception.writePointer(ptr(0));
        const instance=managed.invoke(getter,ptr(0),ptr(0),exception);
        if(!exception.readPointer().isNull() || instance.isNull() || !managed.assignable(klass,managed.object_class(instance))) throw new Error('managed_sdk_auth_instance_mismatch');
        const args=Memory.alloc(8);args.writePointer(makeString(''));
        sdkAuthIssued=true;event('normal_sdk_auth_requested',{method_token:100663629,thread,empty_captcha:true});
        const promise=managed.invoke(method,instance,args,exception);
        if(!exception.readPointer().isNull() || promise.isNull()) throw new Error('managed_sdk_auth_invocation_exception');
        const handle=api.retain(promise,0);if(handle===0) throw new Error('managed_sdk_auth_retention_failed');pins.push(handle);
    } catch(error) {event('managed_sdk_api_error',{code:error.message});fail(error.message);}
}


function observeU8Result(object,info,source) {
    // U8AuthResponse is a value type: unboxed result/uid/channelUid/token.
    const fields={result:object.readS32()};
    for(const [key,offset] of [['uid',8],['channelUid',16],['token',24]]) {
        const value=object.add(offset).readPointer(),text=value.isNull() ? '' : stringValue(value);
        fields[key]={chars:text.length,sha256:digest(text)};
    }
    const expected=plan.policy.routes.map(r=>/^https:\/\/as\.hypergryph\.com\/user\/info\/v1\/basic\?token=([a-f0-9]{32})$/.exec(r.original)).find(x=>x!==null)?.[1];
    u8AuthAccepted=fields.result===0 && fields.uid.chars>0 && expected!==undefined && fields.token.sha256===digest(expected);
    if(u8AuthAccepted) u8UidDigest=fields.uid.sha256;
    event('u8_auth_response',Object.assign(info,{fields,accepted:u8AuthAccepted,source}));
    if(synthetic!==undefined && !u8AuthAccepted) fail('synthetic_u8_auth_rejected');

}

function requestNormalPreloginTransition(thread) {
    if(synthetic===undefined || preloginRequested || preloginView===null || !preloginReady || !localNetworkReady || !ready || failed!==null) return;
    // Opening the normal login workflow grants no authentication. In client
    // mode that workflow owns PublicLogin; standalone SDK probes remain separate.
    if(plan.normal_game_startup===true ? !sdkInitialized : !u8AuthAccepted || !u8AuthCompleted || !sdkLoginAccepted || !sdkAccountMatches) return;
    try {
        if(Date.now()>=plan.expires_unix_ms) throw new Error('expired_configuration');
        if(thread!==preloginThread || managed.thread().isNull()) throw new Error('prelogin_thread_mismatch');
        const klass=managed.object_class(preloginView),method=managed.method(klass,Memory.allocUtf8String('OnPanelFinishClick'),0),impl=Memory.alloc(4);impl.writeU32(0);
        if(method.isNull() || managed.token(method)!==100811028 || managed.count(method)!==0 || (managed.flags(method,impl)&16)!==0) throw new Error('prelogin_transition_method_mismatch');
        const exception=Memory.alloc(8);exception.writePointer(ptr(0));preloginRequested=true;
        event('normal_prelogin_transition',{entry:'HotUpdateViewController.OnPanelFinishClick',token:100811028,thread,ready_node_observed:true,u8_response_accepted:u8AuthAccepted,normal_game_startup:plan.normal_game_startup===true});
        managed.invoke(method,preloginView,ptr(0),exception);
        if(!exception.readPointer().isNull()) throw new Error('prelogin_transition_exception');
    } catch(error) {event('managed_sdk_api_error',{code:error.message});fail(error.message);}
}


function observeGameResponse(object,kind) {
    // Every new login response starts a new acceptance cycle, including refusals.
    if(kind==='game_login_response') {gameLoginAccepted=false;gameSyncAccepted=false;}
    const assembly=managed.assembly(managed.domain(),Memory.allocUtf8String('Assembly-CSharp.dll'));
    const klass=managed.klass(managed.image(assembly),Memory.allocUtf8String('Torappu'),Memory.allocUtf8String(kind==='game_login_response' ? 'LoginResponse' : 'SyncDataResponse'));
    if(object.isNull() || klass.isNull() || !managed.object_class(object).equals(klass)) throw new Error('game_response_class_mismatch');
    const fields={result:object.add(kind==='game_login_response' ? 16 : 32).readS32()};
    if(kind==='game_login_response') {
        for(const [key,offset] of [['uid',24],['secret',32]]) {const value=object.add(offset).readPointer(),text=value.isNull() ? '' : stringValue(value);fields[key]={chars:text.length,sha256:digest(text)};}
        fields.service_license_version=object.add(40).readS32();
        const expected=plan.policy.routes.map(r=>/^https:\/\/as\.hypergryph\.com\/user\/info\/v1\/basic\?token=([a-f0-9]{32})$/.exec(r.original)).find(x=>x!==null)?.[1];
        gameLoginAccepted=fields.result===0 && u8UidDigest!==null && fields.uid.sha256===u8UidDigest && expected!==undefined && fields.secret.sha256===digest(expected);
    } else {fields.ts=object.add(40).readS64().toString();gameSyncAccepted=fields.result===0 && gameLoginAccepted && BigInt(fields.ts)>0n;}
    event('game_response_consumed',{boundary:kind,fields,accepted:kind==='game_login_response' ? gameLoginAccepted : gameSyncAccepted});
}

function qtRequestUrl(request) {
    const url = Memory.alloc(64), encoded = Memory.alloc(64);
    let hasUrl=false, hasBytes=false;
    try {
        if (!qtCall('request_url',request,url).equals(url)) throw new Error('qt_url_sret_mismatch');
        hasUrl=true;
        if (!qtCall('to_encoded',url,encoded,0).equals(encoded)) throw new Error('qt_bytes_sret_mismatch');
        hasBytes=true;
        const length=qtCall('size',encoded);
        if (length < 0 || length > 8192) throw new Error('qt_target_length');
        return qtCall('data',encoded).readUtf8String(length);
    } finally {
        if (hasBytes) qtCall('bytes_destroy',encoded);
        if (hasUrl) qtCall('url_destroy',url);
    }
}

function qtAdaptedRequest(original, local) {
    const request=Memory.alloc(64);
    if (local === null) { qtCall('request_empty',request); return request; }
    const string=Memory.alloc(64), url=Memory.alloc(64);
    let hasString=false,hasUrl=false,hasRequest=false;
    try {
        const utf8=Memory.allocUtf8String(local);
        if (!qt.string_from_utf8(string,utf8,-1).equals(string)) throw new Error('qt_string_sret_mismatch');
        hasString=true;
        qtCall('url_from_string',url,string,0); hasUrl=true;
        qtCall('request_copy',request,original); hasRequest=true;
        qtCall('request_set_url',request,url);
        return request;
    } catch (error) {
        if (hasRequest) qtCall('request_destroy',request);
        throw error;
    } finally {
        if (hasUrl) qtCall('url_destroy',url);
        if (hasString) qtCall('string_destroy',string);
    }
}

// SDK NetWorkImpl::post(action,cookies,headers,body,callback) is the same
// verified path used by LoginWidget's password handler (action 302). No UI
// values, button slots, account flags or server results are written.
function postSyntheticIdentity(widget, thread) {
    if (synthetic===undefined || syntheticPostIssued || !sdkLoginIssued || !sdkInitialized) return;
    if (!qtCall('inherits',widget,Memory.allocUtf8String('LoginWidget'))) return;
    if (!ready || failed!==null || Date.now()>=plan.expires_unix_ms) { fail('synthetic_login_not_ready'); return; }
    if (eventSource===null) { fail('sdk_event_source_missing'); return; }
    if (eventSource.thread!==thread) {
        event('sdk_event_thread_mismatch',{observed:eventSource.thread,requested:thread}); fail('sdk_event_thread_changed'); return;
    }
    syntheticPostIssued=true;
    try {
        const request=Memory.alloc(112);
        const pointers=['sdk_dispatch','sdk_event_post','map_create','map_destroy','map_insert','string_from_utf8',
            'string_destroy','bytes_from_utf8','bytes_destroy'].map(key=>qtAddresses[key]);
        pointers.push(eventSource.pointer,Memory.allocUtf8String(synthetic.phone),Memory.allocUtf8String(synthetic.password));
        pointers.forEach((value,index)=>request.add(index*8).writePointer(value));
        request.add(96).writeU32(eventSource.thread); request.add(100).writeU32(1); request.add(104).writeU64(plan.expires_unix_ms);
        const accepted=qtCall('helper_submit',request);
        event('synthetic_auth_queued',{action:302,source_rva:eventSource.rva,thread,dispatch_result:accepted});
        if(accepted!==1) fail('synthetic_auth_dispatch_rejected');
    } catch(error) {
        event('synthetic_auth_api_error',{api:error.api||'helper_submit',private_error:error.private_detail||String(error)});
        fail('synthetic_auth_api_failed');
    }
}

function block(result, code) {
    result.replace(ptr(0));
    fail(code);
    // The covered return boundary never falls through to its original external URL.
    // The controller also stops only its retained launch handle on a fatal event.
    result.replace(makeString(''));
}
function coverageMissing(module, names, evidence) {
    for (const entry of entryStates.values()) {
        if (entry.module.toLowerCase() === module.toLowerCase() && names.includes(entry.name)) entry.coverage = 'missing';
    }
    const gap = { module, entries: names, evidence };
    const row = event('coverage_missing', gap);
    coverageGaps.push(Object.assign({ sequence: row?.sequence }, gap));
    fail('entry_coverage_missing');
}
function installBoundary(moduleName, spec, address) {
    const state = entryStates.get(moduleName.toLowerCase() + '!' + spec.name);
    state.target_verified = true;
    function confirmActive(proof) {
        if (state.installed_sequence !== null) return;
        const row = event('entry_installed', { module: moduleName, name: spec.name, proof });
        if (row === undefined) return;
        state.installed_sequence = row.sequence;
        state.coverage = 'await_first_call';
    }
    hooks.push(Interceptor.attach(address, {
        onEnter(args) {
            // A callback itself proves this verified hook is active, even if a
            // concurrent call arrives before Interceptor.attach returns to JS.
            confirmActive('interceptor_on_enter');
            const covered = state.target_verified && state.installed_sequence !== null;
            // Timing-only callbacks can be frequent (real SDK action callbacks
            // exceeded the whole event budget). Keep exact totals and bounded
            // call samples; configuration/URL return events are never sampled.
            state.call_count++;
            state.last_call_qpc = stamp();
            const index = spec.index_param === undefined ? {} : { index: args[spec.index_param].toInt32() };
            if (spec.index_param !== undefined) state.last_index = index.index;
            if (spec.return_kind !== undefined || state.call_count <= 8) {
                const row = event('call', Object.assign({ module: moduleName, name: spec.name, thread: this.threadId,
                    installed_sequence: state.installed_sequence, covered, sdk_init: state.sdk_init }, index));
                state.call_events_retained = (state.call_events_retained || 0) + (row === undefined ? 0 : 1);
                if (state.first_call_sequence === null) state.first_call_sequence = row?.sequence ?? null;
            } else {
                state.calls_summarized = (state.calls_summarized || 0) + 1;
            }
            state.coverage = covered ? 'covered' : 'missing';
            if (!covered) coverageMissing(moduleName, [spec.name], 'hook_activation_unconfirmed');
            if (spec.argument_kind === 'qt_request') {
                this.qtOwnedRequest=null;
                try {
                    const value=qtRequestUrl(args[2]);
                    if (!/^https?:\/\//.test(value)) return; // SDK local assets are outside this HTTP boundary.
                    event('sdk_request',{module:moduleName,name:spec.name,operation:args[1].toInt32(),
                        target:publicTarget(value),private_target:value});
                    const route=plan.policy.routes.find(item=>item.original===value);
                    const refusal=!ready ? 'target_set_not_ready' : failed !== null ? failed :
                        Date.now()>=plan.expires_unix_ms ? 'expired_configuration' :
                        route===undefined ? 'unknown_sdk_target' : !localRouteAllowed(route) ? 'invalid_loopback_target' : null;
                    this.qtOwnedRequest=qtAdaptedRequest(args[2],refusal===null ? route.local : null);
                    args[2]=this.qtOwnedRequest;
                    if (refusal!==null) fail(refusal);
                    else event('sdk_request_converted',{original:publicTarget(value),local:publicTarget(route.local),candidate:true});
                } catch (error) {
                    // A real decode/API failure never falls through to the caller's
                    // original HTTP request. Use Qt's own empty-request constructor.
                    event('sdk_request_api_error',{api:error.api||'qt_request_url',private_error:error.private_detail||String(error)});
                    fail('qt_request_api_failed');
                    this.qtOwnedRequest=qtAdaptedRequest(args[2],null);
                    args[2]=this.qtOwnedRequest;
                }
            }
            if(['game_login_response','game_sync_response'].includes(spec.argument_kind)) {
                try {observeGameResponse(args[1],spec.argument_kind);}catch(error){fail(error.message);}
            }
            if(spec.name==='Client.InvokeU8Auth' && plan.normal_game_startup===true) gameLoginIssued=true;
            if(spec.name==='Client.PlayerReady') event('game_local_player_ready',{login_accepted:gameLoginAccepted,sync_accepted:gameSyncAccepted,create_role:(args[1].toInt32()&255)!==0});
            if(spec.name==='Client.HomeRequested') event('game_home_requested',{login_accepted:gameLoginAccepted,sync_accepted:gameSyncAccepted});
            if(spec.argument_kind==='prelogin_view' && synthetic!==undefined && preloginView===null) {
                try {
                    const assembly=managed.assembly(managed.domain(),Memory.allocUtf8String('Assembly-CSharp.dll'));
                    const klass=managed.klass(managed.image(assembly),Memory.allocUtf8String('Torappu.UI.HotUpdate'),Memory.allocUtf8String('HotUpdateViewController'));
                    if(klass.isNull() || !managed.object_class(args[0]).equals(klass)) throw new Error('prelogin_view_type_mismatch');
                    const handle=api.retain(args[0],0);if(handle===0) throw new Error('prelogin_retention_failed');pins.push(handle);
                    preloginView=args[0];preloginThread=this.threadId;
                } catch(error) {fail(error.message);}
            }
            if(spec.argument_kind==='u8_auth_result') {
                try { observeU8Result(args[1],{},'normal_PublicAuth_success_continuation'); }
                catch(error) {fail('u8_auth_result_decode_failed');}
            }
            if(spec.name==='SDK.AuthCompleted') {
                u8AuthCompleted=u8AuthAccepted;
                event('u8_auth_completed',{accepted:u8AuthCompleted,thread:this.threadId});
            }
            if(spec.argument_kind==='u8_auth_response') {
                this.u8ResponseObject=args[0];
                try { const text=stringValue(args[spec.string_param]);this.u8ResponseInfo={chars:text.length,sha256:digest(text),structure:shape(JSON.parse(text),0)}; }
                catch(error) {fail('u8_auth_response_decode_failed');}
            }
            if(spec.argument_kind==='game_login_view') {
                try { captureGameLoginView(args[0],this.threadId); } catch(error) {fail(error.message);}
            }
            if(spec.argument_kind==='game_u8_post') {
                // POSTRequest is a fixed four-reference value type. The native
                // body reads URL/body/contentType/headers at unboxed offsets 0/8/16/24.
                const original=args[1],copy=Memory.alloc(32);copy.writeByteArray(new Uint8Array(32));
                this.u8Request=copy;args[1]=copy;
                try {
                    copy.writeByteArray(original.readByteArray(32));
                    const value=stringValue(original.readPointer());
                    const body=original.add(8).readPointer();let parsed=null;
                    const text=body.isNull() ? '' : stringValue(body);try{parsed=JSON.parse(text);}catch(_){}
                    event('game_u8_request',{target:publicTarget(value),private_target:value,body_chars:text.length,body_sha256:digest(text),structure:shape(parsed,0)});
                    const route=plan.policy.routes.find(item=>item.original===value);
                    const refusal=!ready ? 'target_set_not_ready' : failed!==null ? failed : Date.now()>=plan.expires_unix_ms ? 'expired_configuration' : route===undefined ? 'unknown_game_u8_target' : !localRouteAllowed(route) ? 'invalid_loopback_target' : null;
                    copy.writePointer(makeString(refusal===null ? route.local : ''));
                    if(refusal!==null) fail(refusal);
                    else event('game_u8_request_converted',{original:publicTarget(value),local:publicTarget(route.local),candidate:true});
                } catch(error) {copy.writePointer(makeString(''));fail('game_u8_request_decode_failed');}
            }
            if(spec.argument_kind==='managed_login_entry' && synthetic!==undefined) {
                sdkLoginIssued=true; event('normal_sdk_login_observed',{entry:'U8SDKInterface.PublicLogin',thread:this.threadId});
            }
            if(spec.argument_kind==='managed_login_result') {
                const text=args[spec.string_param].isNull() ? '' : stringValue(args[spec.string_param]);
                let parsed=null;try{parsed=JSON.parse(text);}catch(_){}
                const fields={};
                for(const key of ['uid','token','code']) if(typeof parsed?.[key]==='string') fields[key]={chars:parsed[key].length,sha256:digest(parsed[key])};
                const expected=plan.policy.routes.map(r=>/^https:\/\/as\.hypergryph\.com\/user\/info\/v1\/basic\?token=([a-f0-9]{32})$/.exec(r.original)).find(x=>x!==null)?.[1];
                sdkLoginAccepted=parsed?.isSuc===true && typeof parsed?.code==='string' && expected!==undefined && parsed.code===expected;
                event('managed_sdk_login_result',{success:true,accepted:sdkLoginAccepted,isSuc:typeof parsed?.isSuc==='boolean' ? parsed.isSuc : null,login_type:typeof parsed?.type==='number' ? parsed.type : null,code_matches_synthetic:typeof parsed?.code==='string' && expected!==undefined && parsed.code===expected,chars:text.length,sha256:digest(text),structure:shape(parsed,0),fields});
                if(synthetic!==undefined && !sdkLoginAccepted) fail('synthetic_sdk_login_result_rejected');
            }
            if(spec.argument_kind==='managed_login_failure') event('managed_sdk_login_result',{success:false,opaque:true});
            if(spec.argument_kind==='sdk_async_callback') {
                try {
                    const value=args[spec.string_param].isNull() ? '' : stringValue(args[spec.string_param]);
                    let body=null; try { body=JSON.parse(value); } catch(_) {}
                    const status=Object.create(null);
                    for(const key of ['code','result','status']) if(typeof body?.[key]==='number') status[key]=body[key];
                    event('sdk_async_callback',{index:args[spec.index_param].toInt32(),chars:value.length,sha256:digest(value),structure:shape(body,0),status});
                } catch(error) { fail('sdk_async_callback_decode_failed'); }
            }
            if(spec.argument_kind==='sdk_grant_result') {
                try {
                    const info=args[spec.object_param];
                    if(info.isNull()) throw new Error('null_grant_info');
                    // Fixed hgsdk onUserGranInfo: +0x10 is tested as application
                    // status; +0x28 is passed to QString::toStdString/QJsonValue,
                    // +0x30 to the normal QString setter at 0x6d540. No struct pointer is guessed.
                    const fields={application_code:info.add(0x10).readS32()};
                    for(const [name,offset] of [['field_28',0x28],['field_30',0x30]]) {
                        const length=qtCall('grant_string_size',info.add(offset));
                        if(length<0 || length>8192) throw new Error('grant_string_length');
                        const text=length===0 ? '' : qtCall('grant_string_utf16',info.add(offset)).readUtf16String(length);
                        fields[name]={chars:length,sha256:digest(text)};
                    }
                    event('sdk_grant_result',fields);
                } catch(error) { event('managed_sdk_api_error',{code:error.message});fail('sdk_grant_result_decode_failed'); }
            }
            if (spec.scalar_param !== undefined) {
                const scalar=args[spec.scalar_param].toInt32();
                if(spec.name==='SDK.HgGrantResult') this.sdkGrantError=scalar;
                event('sdk_stage',{module:moduleName,name:spec.name,value_kind:spec.scalar_kind,secondary:spec.secondary_scalar_param===undefined ? null : args[spec.secondary_scalar_param].toInt32(),
                    value:spec.scalar_kind==='success_bool' ? (scalar & 255)!==0 : scalar});
            }
            if (['sdk_event_post','sdk_event_source'].includes(spec.argument_kind) && !syntheticPostIssued) {
                const module=Process.getModuleByName(moduleName);
                if (qt.inherits!==undefined && qtCall('inherits',args[0],Memory.allocUtf8String('NetWorkImpl')))
                    {
                        eventSource={pointer:args[0],thread:this.threadId,rva:spec.rva??null};
                        event('sdk_event_source',{name:spec.name,rva:eventSource.rva,thread:eventSource.thread});
                    }
            }
            if (spec.argument_kind === 'sdk_object_destroy' && eventSource!==null && args[0].equals(eventSource.pointer)) {
                eventSource=null;
                if(qt.helper_cancel!==undefined) qtCall('helper_cancel');
                fail('sdk_event_source_destroyed');
            }
            if(spec.name==='SDK.NativePluginLogin') nativePluginVerified=true;
            if(spec.argument_kind==='managed_login_render') this.sdkDialog=args[0];
            if (spec.argument_kind === 'sdk_widget_show') this.sdkWidget=args[0];
            if (spec.scalar_kind==='success_bool') this.sdkInitSuccess=(args[spec.scalar_param].toInt32() & 255)!==0;
            if (spec.argument_kind === 'sdk_message') {
                try {
                    const tag=args[spec.tag_param].isNull() ? '' : stringValue(args[spec.tag_param]);
                    const value=args[spec.payload_param].isNull() ? null : stringValue(args[spec.payload_param]);
                    let body=null;
                    if (value!==null) try { body=JSON.parse(value); } catch (_) { /* SDK permits plain text. */ }
                    const status=Object.create(null);
                    for (const key of ['code','result','status']) if (typeof body?.[key]==='number') status[key]=body[key];
                    event('sdk_message',{module:moduleName,name:spec.name,method:/^[A-Za-z0-9_]{1,64}$/.test(tag) ? tag : {chars:tag.length,sha256:digest(tag)},
                        payload:value===null ? {type:'null'} : {chars:value.length,sha256:digest(value),structure:shape(body,0)},status});
                } catch (error) { fail('sdk_message_decode_failed'); }
            }
            if (spec.argument_kind === 'network_response') {
                try {
                    const value = stringValue(args[spec.string_param]);
                    const body = JSON.parse(value);
                    const targets = Object.create(null), originals = Object.create(null);
                    for (const key of ['gs','as','u8','hv','hu']) if (typeof body?.[key] === 'string') {
                        targets[key]=publicTarget(body[key]); originals[key]=body[key];
                    }
                    this.networkResponse = {module:moduleName,name:spec.name,chars:value.length,sha256:digest(value),
                        structure:shape(body,0),targets,private_network_targets:originals};
                } catch (error) { fail('network_response_decode_failed'); }
            }
            if (spec.argument_kind === 'route_input') {
                try {
                    const value = stringValue(args[spec.string_param]);
                    event('router_input',{module:moduleName,name:spec.name,target:publicTarget(value),private_target:value});
                } catch (error) { fail('router_input_decode_failed'); }
            }
            if (spec.argument_kind === 'version_response') {
                try {
                    const value = stringValue(args[spec.string_param]);
                    let body = null;
                    try { body = JSON.parse(value); } catch (_) { /* actual parse failure is evidence */ }
                    const fields = Object.create(null);
                    for (const key of ['code','action','state','version','updateType']) {
                        if (body !== null && typeof body === 'object' && Object.prototype.hasOwnProperty.call(body,key)) {
                            const part = body[key];
                            fields[key] = typeof part === 'number' ? part :
                                typeof part === 'string' && /^[0-9.]{1,32}$/.test(part) ? part : { type:typeof part };
                        }
                    }
                    event('version_response', {module:moduleName,name:spec.name,chars:value.length,
                        sha256:digest(value),structure:shape(body,0),fields});
                } catch (error) { fail('version_response_decode_failed'); }
            }
            if (spec.argument_kind === 'version_decision') {
                try {
                    // Frozen v29 HGLatestGameInfo class: Int32 +0x10, String
                    // +0x18, Int32 action/updateType +0x20/+0x24, state +0x30.
                    const info = args[spec.object_param];
                    const region = Process.findRangeByAddress(info);
                    if (info.isNull() || region === null || !region.protection.includes('r') ||
                        info.add(0x34).compare(region.base.add(region.size)) > 0) throw new Error('invalid_result');
                    const value = stringValue(info.add(0x18).readPointer());
                    this.versionDecision = {module:moduleName,name:spec.name,code:info.add(0x10).readS32(),
                        action:info.add(0x20).readS32(),updateType:info.add(0x24).readS32(),state:info.add(0x30).readS32(),
                        version:/^[0-9.]{1,32}$/.test(value) ? value : {chars:value.length,sha256:digest(value)}};
                } catch (error) { fail('version_decision_decode_failed'); }
            }

        },
        onLeave(result) {
            if(spec.name==='Client.GameSdkCompleted') gameSdkCompleted=true;
            if(this.sdkInitSuccess===true) sdkInitialized=true;
            if(spec.name==='Client.ReadyToLoginWork') preloginReady=true;
            if(this.u8ResponseObject!==undefined && this.u8ResponseInfo!==undefined) {
                try {
                    observeU8Result(this.u8ResponseObject,this.u8ResponseInfo,'normal_parser_return');
                } catch(error) {fail('u8_auth_result_decode_failed');}
            }
            if(spec.name==='SDK.HgGrantResult' && this.sdkGrantError===0) grantObserved=true;
            if(spec.argument_kind==='sdk_metadata_return') observeSdkMetadata(result,state);
            if(spec.name==='SDK.LoginWithPlugin') pluginLoginPending=true;
            if(spec.name==='SDK.NativePluginReady') nativePluginReady=(result.toInt32()&255)!==0;
            if(spec.argument_kind==='managed_login_render' && this.sdkDialog!==undefined) invokeSdkBusinessLogin(this.sdkDialog,this.threadId);
            if(spec.name==='SDK.TickFrame') {
                invokeManagedSdkLogin(this.threadId);
                observePostGrantMetadata(this.threadId);
                invokeGameLogin(this.threadId);
                invokeSdkAuth(this.threadId);
                requestNormalPreloginTransition(this.threadId);

            }
            if (this.sdkWidget!==undefined) {
                const types=['LoginWidget','LoginAccountWidget','QuickLoginWidget','ExtraLoginWidget','QrencodeLoginWidget',
                    'RealNameAuthDialog','CloseRealNameAuthMessageBox','AcccountBind','VerificantionDialog','EmailVerification',
                    'HGMessageBox','HGMessageBoxWithIcon','HGMessageBoxEx','HGTwoTextBtnMessagebox'];
                const matched=types.filter(name=>qtCall('inherits',this.sdkWidget,Memory.allocUtf8String(name)));
                const key=matched.join(',')||'unclassified';
                if(!widgetTypesSeen.has(key)) {widgetTypesSeen.add(key);event('sdk_widget_shown',{types:matched});}
                postSyntheticIdentity(this.sdkWidget,this.threadId);
            }
            if (this.qtOwnedRequest !== undefined && this.qtOwnedRequest !== null)
                qtCall('request_destroy',this.qtOwnedRequest);
            if (this.networkResponse !== undefined) {
                const origin=plan.policy.extra_config?.router_url?.replace(/\/$/,'');
                const values=this.networkResponse.private_network_targets;
                localNetworkReady=(result.toInt32()&255)!==0 && origin!==undefined &&
                    ['gs','as','u8'].every(key=>values[key]===origin+(key==='u8' ? '/u8' : '') || values[key]===origin+(key==='u8' ? '/u8/' : '/'));
                event('network_response',Object.assign(this.networkResponse,{returned:(result.toInt32() & 255) !== 0,synthetic_game_network_ready:localNetworkReady}));
            }
            if(spec.return_bool===true) {
                state.result_count=(state.result_count||0)+1;
                state.last_result=(result.toInt32()&255)!==0;
                if(state.result_count<=8) { event('native_result',{module:moduleName,name:spec.name,value:state.last_result}); state.result_events_retained=(state.result_events_retained||0)+1; }
            }
            if (spec.return_int32 === true)
                event('native_result', {module:moduleName,name:spec.name,value:result.toInt32()});
            if (this.versionDecision !== undefined)
                event('version_decision', Object.assign(this.versionDecision,{accepted:(result.toInt32() & 255) !== 0}));
            if (spec.return_kind === undefined) return;
            try {
                if (Date.now() >= plan.expires_unix_ms) throw new Error('expired_configuration');
                if (api === null) throw new Error('string_api_unavailable');
                const value = stringValue(result);
                if (spec.return_kind === 'configuration') {
                    if (value.length === 0) throw new Error('empty_configuration');
                    let config;
                    try { config = JSON.parse(value); } catch (_) { throw new Error('invalid_configuration_json'); }
                    if (config === null || Array.isArray(config) || typeof config !== 'object') {
                        throw new Error('invalid_configuration_shape');
                    }
                    if (Object.keys(config).length === 0) throw new Error('empty_configuration_shape');
                    event('configuration', Object.assign({ module: moduleName, name: spec.name, chars: value.length, sha256: digest(value), structure: shape(config, 0) },
                        networkTargets(config)));
                    const patch = plan.policy.extra_config;
                    if (patch !== undefined) {
                        if (digest(value) !== patch.sha256 || config.networkOptions === null ||
                            typeof config.networkOptions !== 'object' || config.networkOptions.routerUrl !== '' ||
                            !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/$/.test(patch.router_url))
                            throw new Error('unregistered_extra_configuration');
                        config.networkOptions.routerUrl = patch.router_url;
                        const local = JSON.stringify(config);
                        result.replace(makeString(local));
                        event('configuration_converted', {module:moduleName,name:spec.name,original_sha256:digest(value),
                            adapted_sha256:digest(local),router:publicTarget(patch.router_url),candidate:true});
                    }
                    if (failed !== null) result.replace(makeString(''));
                } else {
                    // Full original value goes only to the controller's private sink.
                    event(spec.return_kind === 'url' ? 'version_url' : 'request_url', { module: moduleName, name: spec.name, original: publicTarget(value), private_original: value });
                    if (!ready || failed !== null) { block(result, failed || 'target_set_not_ready'); return; }
                    if (Date.now() >= plan.expires_unix_ms) { block(result, 'expired_configuration'); return; }
                    const route = plan.policy.routes.find(item => item.original === value);
                    if (route === undefined) { block(result, 'unknown_original_target'); return; }
                    if (!localRouteAllowed(route)) { block(result, 'invalid_loopback_target'); return; }
                    result.replace(makeString(route.local));
                    event('converted', { original: publicTarget(value), local: publicTarget(route.local), candidate: true });
                }
            } catch (error) {
                // A malformed/null/empty return does not retain an external target.
                try { block(result, error.message); } catch (_) { fail('string_block_failed'); }
            }
        },
    }));
    confirmActive('interceptor_attach_returned');
}
function maybeReady() {
    if (!armed || failed !== null || ready || installed.size !== plan.modules.length) return;
    ready = true;
    event('ready', { policy_sha256: plan.policy_sha256 });
    installationStage = 'ready';
    notify('sdk_route_ready', {});
}
function installModule(module) {
    const spec = plan.modules.find(item => item.name.toLowerCase() === module.name.toLowerCase());
    event('module_seen', { name: module.name, matched: spec !== undefined, initial_presence: !armed });
    if (spec === undefined) return;
    const state = moduleStates.get(spec.name.toLowerCase());
    state.initial_presence = !armed;
    if (installed.has(spec.name)) return;
    if (failed !== null) { state.stage = 'aborted_after_failure'; return; }
    function phase(stage) {
        state.stage = stage;
        installationStage = stage;
        event('module_stage', { name: spec.name, stage });
    }
    try {
        if (Date.now() >= plan.expires_unix_ms) throw new Error('expired_configuration');
        phase('validate_identity');
        if (normalize(module.path) !== normalize(spec.path) || fileHash(module.path) !== spec.sha256) {
            throw new Error('module_identity_mismatch');
        }
        phase('resolve_entries');
        if (spec.string_api !== undefined) {
            const functions = {};
            for (const [name, definition] of Object.entries(spec.string_api)) functions[name] = target(module, definition);
            api = {
                length: new NativeFunction(functions.length, 'int', ['pointer']),
                chars: new NativeFunction(functions.chars, 'pointer', ['pointer']),
                create: new NativeFunction(functions.create, 'pointer', ['pointer', 'int']),
                retain: new NativeFunction(functions.retain, 'uint32', ['pointer', 'bool']),
                release: new NativeFunction(functions.release, 'void', ['uint32']),
            };
        }
        const entries = spec.entries.map(entry => [entry, target(module, entry)]);
        if (new Set(entries.map(item => item[1].toString())).size !== entries.length) {
            throw new Error('shared_entry_rejected');
        }
        for (const [entry] of entries) entryStates.get(spec.name.toLowerCase() + '!' + entry.name).target_verified = true;
        if (!armed && plan.early_modules.some(name => name.toLowerCase() === module.name.toLowerCase())) {
            state.stage = 'coverage_missing';
            coverageMissing(spec.name, spec.entries.map(entry => entry.name), 'initial_module_present');
            return;
        }
        if (plan.fixture_state?.module.toLowerCase() === module.name.toLowerCase()) {
            fixtureState = new NativeFunction(target(module, plan.fixture_state), 'uint32', []);
            const initialCalls = fixtureState();
            event('initial_entry_state', { module: spec.name, calls: initialCalls });
            if (initialCalls !== 0) {
                state.stage = 'coverage_missing';
                coverageMissing(spec.name, spec.entries.filter(entry => entry.sdk_init).map(entry => entry.name),
                    'initial_entry_state_nonzero');
                return;
            }
        }
        phase('install_hooks');
        if (spec.qt_api !== undefined) installQtApi(module,spec.qt_api);
        if (spec.managed_api!==undefined) installManagedApi(module,spec.managed_api);
        for (const [entry, address] of entries) installBoundary(spec.name, entry, address);
        installed.add(spec.name);
        state.stage = 'installed';
        event('module_installed', { name: spec.name, sha256: spec.sha256 });
        event('module_pending', { names: pending() });
        installationStage = pending().length ? 'waiting_modules' : 'await_watcher_armed';
        maybeReady();
    } catch (error) {
        state.error = error.message;
        event('module_validation_failed', { name: spec.name, stage: state.stage, code: error.message });
        fail(error.message);
    }
}
function fileLabel(relative) {
    return plan.public_files.includes(relative) ? { file: relative } :
        { file: 'sha256:' + digest(relative), private_file: relative };
}
function installFileEvents() {
    const kernel = Process.getModuleByName('KernelBase.dll');
    const fullPath = new NativeFunction(kernel.getExportByName('GetFullPathNameW'), 'uint32',
        ['pointer', 'uint32', 'pointer', 'pointer']);
    hooks.push(Interceptor.attach(kernel.getExportByName('CreateFileW'), {
        onEnter(args) {
            this.path = null;
            try {
                const buffer = Memory.alloc(65536);
                const units = fullPath(args[0], 32768, buffer, ptr(0));
                if (units === 0 || units >= 32768) return;
                const path = normalize(buffer.readUtf16String(units));
                const root = normalize(plan.file_root) + '\\';
                if ((args[1].toUInt32() & 0x80000001) !== 0 && path.startsWith(root)) {
                    const relative = path.slice(root.length);
                    if (plan.file_prefixes.some(prefix => relative.startsWith(normalize(prefix)))) this.path = relative;
                }
            } catch (_) { /* Only registered plain paths are observed. */ }
        },
        onLeave(result) {
            if (this.path === null) return;
            const succeeded = !result.equals(ptr('0xffffffffffffffff'));
            if (succeeded) handles.set(result.toString(), this.path);
            event('file_open', Object.assign(fileLabel(this.path), { handle: result.toString(), succeeded,
                win32_error: succeeded ? 0 : this.lastError }));
        },
    }));
    hooks.push(Interceptor.attach(kernel.getExportByName('ReadFile'), {
        onEnter(args) {
            this.handle = args[0].toString(); this.file = handles.get(this.handle);
            this.requested = args[2].toUInt32(); this.actual = args[3]; this.overlapped = !args[4].isNull();
        },
        onLeave(result) {
            if (this.file === undefined) return;
            const succeeded = result.toInt32() !== 0;
            event('file_read', Object.assign(fileLabel(this.file), { handle: this.handle, requested: this.requested,
                bytes: succeeded && !this.actual.isNull() ? this.actual.readU32() : null,
                succeeded, overlapped: this.overlapped, win32_error: succeeded ? 0 : this.lastError }));
        },
    }));
    hooks.push(Interceptor.attach(kernel.getExportByName('CloseHandle'), {
        onEnter(args) { this.handle = args[0].toString(); this.file = handles.get(this.handle); },
        onLeave(result) {
            if (this.file === undefined) return;
            const succeeded = result.toInt32() !== 0;
            if (succeeded) handles.delete(this.handle);
            event('file_close', Object.assign(fileLabel(this.file), { handle: this.handle, succeeded,
                win32_error: succeeded ? 0 : this.lastError }));
        },
    }));
}
const processTimes = new NativeFunction(qpcModule.getExportByName('GetProcessTimes'), 'bool',
    ['pointer', 'pointer', 'pointer', 'pointer', 'pointer']);
const birth = Memory.alloc(32);
if (!processTimes(ptr('0xffffffffffffffff'), birth, birth.add(8), birth.add(16), birth.add(24)) ||
    birth.readU64().toString() !== plan.created) throw new Error('process_birth_mismatch');
if (Process.platform !== 'windows' || Process.arch !== 'x64' || Process.id !== plan.pid ||
    normalize(Process.mainModule.path) !== normalize(plan.image_path) ||
    Date.now() >= plan.expires_unix_ms || digest(JSON.stringify(plan.policy)) !== plan.policy_sha256) {
    throw new Error('process_or_configuration_mismatch');
}
Process.setExceptionHandler(details=>{
    if(details.type==='access-violation' || details.type==='illegal-instruction') {
        const module=Process.findModuleByAddress(details.address);
        event('native_exception',{exception_type:details.type,operation:details.memory?.operation??null,
            module:module?.name??null,rva:module===null ? null : details.address.sub(module.base).toUInt32(),
            helper_stage:qt.helper_stage===undefined ? null : qtCall('helper_stage')});
    }
    return false; // Observe only; preserve normal Windows/application handling.
});
// Initial target presence is a per-module observation gap. Module callbacks
// report it with the affected entries; absence of a future dependency is no gap.
if (failed === null) {
    installationStage = 'install_file_hooks';
    event('installation_stage', { stage: installationStage });
    installFileEvents();
}
installationStage = failed === null ? 'install_module_listener' : 'failed';
const modules = Process.attachModuleObserver({ onAdded: installModule,
    onRemoved(module) { if (plan.modules.some(item => item.name.toLowerCase() === module.name.toLowerCase())) fail('module_unloaded'); } });
if (failed === null) {
    armed = true;
    installationStage = 'waiting_modules';
    event('watcher_armed', { pending: pending() });
    notify('sdk_route_armed', { pending: pending() });
    maybeReady();
}
if(plan.dispatch_helper!==undefined && failed===null) {
    if(fileHash(plan.dispatch_helper.path)!==plan.dispatch_helper.sha256) throw new Error('dispatch_helper_hash_mismatch');
    Module.load(plan.dispatch_helper.path);
}
rpc.exports = {
    receipt() {
        if(synthetic!==undefined && qt.helper_state!==undefined && qtCall('helper_state')<0) fail('synthetic_auth_dispatch_failed');
        return { synthetic_dispatch_state:synthetic===undefined || qt.helper_state===undefined ? null : qtCall('helper_state'), watcher_armed: armed, ready, failed, installation_stage: installationStage,
        modules: Array.from(moduleStates.values()), entries: Array.from(entryStates.values()),
        coverage_gaps: coverageGaps, pending: pending(), pid: Process.id,
        run_id: plan.run_id, policy_sha256: plan.policy_sha256, events }; },
    stop() {
        modules.detach();
        for (const hook of hooks) hook.detach();
        if (api !== null) for (const handle of pins.splice(0)) api.release(handle);
        return { stopped: true };
    },
};
