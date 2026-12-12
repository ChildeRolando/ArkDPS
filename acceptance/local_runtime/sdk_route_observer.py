"""Narrow SDK observer sessions; no battle observer or process discovery is started here."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import queue
import re
from threading import Event, Timer
import time
from urllib.parse import urlsplit

SCRIPT = Path(__file__).with_name('sdk_route_probe.js')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def policy_digest(policy):
    validate_policy(policy)
    return hashlib.sha256(canonical(policy)).hexdigest()


def windows_version_adapter(original, local):
    # The observed Windows launcher query is adapted to the server's platform
    # selector. Other original fields remain in the exact-match frozen policy.
    source = r'https://launcher\.hypergryph\.com/api/game/get_latest\?appcode=[A-Za-z0-9._%-]+&channel=[A-Za-z0-9._%-]+&version=[A-Za-z0-9._%-]+&platform=Windows&sub_channel=[A-Za-z0-9._%-]+&source=[A-Za-z0-9._%-]+'
    target = r'http://127\.0\.0\.1:[1-9][0-9]{0,4}/api/game/get_latest\?platform=Windows'
    return re.fullmatch(source, original) is not None and re.fullmatch(target, local) is not None


def sdk_app_query_adapter(original,local):
    source = re.fullmatch(r'https://as\.hypergryph\.com/app/v1/config\?(appCode=[A-Za-z0-9_-]{16}&platform=[0-9])',original)
    target = re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}/app/v1/config\?(.+)',local)
    return source is not None and target is not None and source[1] == target[1]


def sdk_basic_query_adapter(original,local):
    source=re.fullmatch(r'https://as\.hypergryph\.com/user/info/v1/basic\?(token=[a-f0-9]{32})',original)
    target=re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}/user/info/v1/basic\?(.+)',local)
    return source is not None and target is not None and source[1]==target[1]


def sdk_agreement_query_adapter(original,local):
    source=re.fullmatch(r'https://as\.hypergryph\.com/u8/user/info/v2/agreement_version\?(token=[a-f0-9]{32})',original)
    target=re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}/u8/user/info/v2/agreement_version\?(.+)',local)
    return source is not None and target is not None and source[1]==target[1]


def validate_policy(policy):
    if (set(policy) not in ({'schema', 'candidate', 'routes'}, {'schema', 'candidate', 'routes', 'extra_config'}) or (type(policy['schema']) is not int or policy['schema'] != 1)
            or policy['candidate'] is not True or not isinstance(policy['routes'], list)
            or len(policy['routes']) > 32):
        raise ValueError('invalid_candidate_policy')
    patch = policy.get('extra_config')
    if 'extra_config' in policy:
        if (not isinstance(patch, dict) or set(patch) != {'sha256','router_url'}
                or not isinstance(patch['sha256'], str) or re.fullmatch('[a-f0-9]{64}',patch['sha256']) is None
                or not isinstance(patch['router_url'], str)
                or re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}/',patch['router_url']) is None
                or not 1 <= urlsplit(patch['router_url']).port <= 65535):
            raise ValueError('invalid_extra_config_router_patch')
    seen = set()
    for route in policy['routes']:
        if set(route) != {'original', 'local'} or any(not isinstance(v, str) for v in route.values()):
            raise ValueError('invalid_route')
        original, local = urlsplit(route['original']), urlsplit(route['local'])
        if (original.scheme not in ('http', 'https') or not original.hostname or original.username
                or original.password or original.fragment or route['original'] in seen):
            raise ValueError('invalid_or_duplicate_original_target')
        if (local.scheme != 'http' or local.hostname != '127.0.0.1' or local.username or local.password
                or not local.port or not 1 <= local.port <= 65535 or local.fragment
                or (local.query and not (windows_version_adapter(route['original'], route['local'])
                                       or sdk_app_query_adapter(route['original'], route['local'])
                                       or sdk_basic_query_adapter(route['original'], route['local'])
                                       or sdk_agreement_query_adapter(route['original'], route['local'])))
                or not local.path.startswith('/')):
            raise ValueError('invalid_loopback_target')
        if (original.hostname == 'as.hypergryph.com' and original.path == '/app/v1/config'
                and local.path == '/app/v1/config' and not sdk_app_query_adapter(route['original'],route['local'])):
            raise ValueError('sdk_app_config_required_query_missing_or_changed')
        if original.hostname=='as.hypergryph.com' and original.path=='/user/info/v1/basic' and not sdk_basic_query_adapter(route['original'],route['local']):
            raise ValueError('sdk_basic_required_token_query_missing_or_changed')
        if original.hostname=='as.hypergryph.com' and original.path=='/u8/user/info/v2/agreement_version' and not sdk_agreement_query_adapter(route['original'],route['local']):
            raise ValueError('sdk_agreement_required_token_query_missing_or_changed')
        seen.add(route['original'])


def validate_synthetic_identity(value):
    if (not isinstance(value,dict) or set(value)!={'phone','password'}
            or not isinstance(value['phone'],str) or re.fullmatch(r'000[0-9]{8}',value['phone']) is None
            or not isinstance(value['password'],str) or not 20<=len(value['password'])<=96
            or re.fullmatch(r'[A-Za-z0-9_-]+',value['password']) is None):
        raise ValueError('only_owned_synthetic_identity_allowed')
    return value


def public_receipt(value):
    # Private fields may be nested in event structures. Never publish their values.
    if isinstance(value, dict):
        return {key: public_receipt(item) for key, item in value.items() if not key.startswith('private_')}
    if isinstance(value, list):
        return [public_receipt(item) for item in value]
    return value


@contextmanager
def bounded_rpc(frida, runtime=None, timing=None):
    # Frida uses only the innermost token. With a runtime, time out the same
    # registered token that runtime.cancel() owns rather than shadowing it.
    scope = frida.Cancellable() if runtime is None else runtime._rpc(frida)
    with scope:
        cancel = frida.Cancellable.get_current()
        started = time.monotonic()
        def expire():
            if timing is not None:
                timing['deadline_fired'] = True
            cancel.cancel()
        timer = Timer(8 if timing is None else timing['limit_s'], expire)
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            timer.join()
            if timing is not None:
                timing['elapsed_ms'] = round(1000 * (time.monotonic() - started))


class SdkRouteScript:
    """The same handler/load/armed/READY path is used by the fixture and owned client."""
    def __init__(self, session, binding, *, runtime=None, frida):
        self.session, self.binding = session, binding
        self.runtime, self.frida = runtime, frida
        self.messages = queue.Queue()
        self.script = None
        self.fatal = Event()
        self.script_error = None
        self.armed = False
        self.ready = False

    def _message(self, message, data):
        if message.get('type') == 'error':
            self.script_error = {key: message.get(key) for key in ('description', 'stack')}
            self.fatal.set()
        elif message.get('payload', {}).get('type') == 'sdk_route_failed':
            self.fatal.set()
        self.messages.put(message)

    def start(self, *, concurrent=False):
        if self.script is not None:
            raise RuntimeError('observer_already_started')
        if policy_digest(self.binding['policy']) != self.binding['policy_sha256']:
            raise ValueError('candidate_policy_hash_mismatch')
        raw_script = SCRIPT.read_bytes()
        if hashlib.sha256(raw_script).hexdigest() != self.binding['script_sha256']:
            raise ValueError('frozen_script_hash_mismatch')
        source = 'const observerPlan = ' + canonical(self.binding).decode('utf-8') + ';\n'
        source += raw_script.decode('utf-8')
        self.start_phase = 'session.create_script'
        self.start_timing = {'limit_s': 20 if concurrent else 8, 'deadline_fired': False}
        with bounded_rpc(self.frida, self.runtime, self.start_timing):
            self.script = self.session.create_script(source, name='ark50-sdk-route')
            self.script.on('message', self._message)
            self.start_phase = 'script.load'
            self.script.load()
        self.start_phase = 'watcher_armed_wait'
        self._wait_for('sdk_route_armed', time.monotonic() + 8, 'sdk_route_armed_timeout')
        return self

    def _wait_for(self, expected, deadline, timeout_code):
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(timeout_code)
            try:
                message = self.messages.get(timeout=remaining)
            except queue.Empty as error:
                raise TimeoutError(timeout_code) from error
            if message.get('type') == 'error':
                raise RuntimeError('sdk_route_script_error: ' + str(message.get('description')))
            if message.get('type') == 'log':
                continue
            payload = message.get('payload', {})
            identity = {'pid': self.binding['pid'], 'run_id': self.binding['run_id'],
                        'policy_sha256': self.binding['policy_sha256']}
            if message.get('type') != 'send' or any(payload.get(k) != v for k, v in identity.items()):
                raise RuntimeError('sdk_route_message_identity_mismatch')
            kind = payload.get('type')
            if kind == 'sdk_route_failed':
                raise RuntimeError('sdk_route_not_ready: ' + str(payload.get('code')))
            if kind == 'sdk_route_progress':
                continue
            if kind == 'sdk_route_armed':
                self.armed = True
            elif kind == 'sdk_route_ready' and self.armed:
                self.ready = True
            else:
                raise RuntimeError('sdk_route_unexpected_message: ' + str(kind))
            if kind == expected:
                return

    def wait_ready(self, deadline):
        if not self.armed:
            raise RuntimeError('sdk_route_watcher_not_armed')
        self._wait_for('sdk_route_ready', deadline, 'sdk_route_module_deadline')
        return self

    def receipt(self):
        if self.script is None:
            return {'ready': False, 'failed': 'script_not_created', 'events': []}
        with bounded_rpc(self.frida, self.runtime):
            return self.script.exports_sync.receipt()

    def close(self):
        if self.script is None:
            return
        if self.session.is_detached:
            self.script = None
            return
        unloaded = False
        try:
            with bounded_rpc(self.frida, self.runtime):
                try:
                    if self.script_error is None:
                        self.script.exports_sync.stop()
                finally:
                    self.script.unload()
                    unloaded = True
        except (self.frida.InvalidOperationError, self.frida.TransportError):
            if not self.session.is_detached:
                raise
        finally:
            # A timeout on a live session still owns its script; do not forget it.
            if unloaded or self.session.is_detached:
                self.script = None


class RuntimeSdkRouteSession:
    """Reuse the runtime's authenticated, reserved lease without its battle script."""
    def __init__(self, runtime, binding):
        self.runtime, self.binding = runtime, binding
        self.session = self.observer = None
        self.reserved = False
        self.last_receipt = None
        self.cancelled = Event()

    def _runtime_cancelled(self):
        self.cancelled.set()
        if self.observer is not None:
            self.observer.fatal.set()

    def start(self, *, concurrent=False):
        import frida
        self.start_phase = 'runtime.wait_ready'
        record = self.runtime.wait_ready(12, self.cancelled.is_set)
        if (record['pid'] != self.binding['pid'] or str(record['created']) != self.binding['created']
                or not self.runtime._alive(record) or not self.runtime._module_present(record)):
            raise RuntimeError('owned_runtime_birth_changed')
        self.runtime._reserve_observer(self, record)
        self.reserved = True
        try:
            self.start_phase = 'runtime._connect_authenticated_endpoint'
            with bounded_rpc(frida, self.runtime):
                _, device, _ = self.runtime._connect(frida, record)
                self.start_phase = 'device.attach_native'
                self.session = device.attach(record['pid'], realm='native')
            self.observer = SdkRouteScript(self.session, self.binding, runtime=self.runtime, frida=frida)
            self.start_phase = 'sdk_script.start'
            self.observer.start(concurrent=concurrent)
            self.start_phase = 'watcher_armed'
            return self.observer
        except BaseException:
            if self.observer is not None:
                try:
                    self.last_receipt = self.observer.receipt()
                except Exception:
                    self.last_receipt = {'ready': False, 'failed': 'script_start_failed', 'events': [],
                                         'script_error': self.observer.script_error}
            # Keep the failed script/session owned until the launch owner has
            # ended its root. A native pending ReadFile may still own onLeave.
            raise

    def close(self):
        error = None
        try:
            if self.observer is not None:
                self.observer.close()
            if self.session is not None and not self.session.is_detached:
                with bounded_rpc(self.observer.frida, self.runtime):
                    self.session.detach()
        except BaseException as caught:
            error = caught
        detached = self.session is None or self.session.is_detached
        if detached:
            self.observer = self.session = None
            if self.reserved:
                self.runtime._release_observer(self)
                self.reserved = False
        if error is not None:
            raise error
        if not detached:
            raise RuntimeError('sdk_session_cleanup_unconfirmed')
