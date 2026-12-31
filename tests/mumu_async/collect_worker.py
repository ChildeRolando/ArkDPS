"""Collect raw evidence in the pinned self-owned APK. No scoring or builds."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from threading import Timer
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from collector import CERTIFIED_ANDROID_BUILDS
from connection import VersionStatus
from event_observer import FridaEventObserver, ObserverReadRetry
from event_probe import assemble_probe_source
from mumu import capture
from build_apk import PACKAGE

OWNED_APK = '582b6376a84620b575d4c7efd63e9e1837bf59108ded948e2593bea9e5b5272d'
SCENARIO = ROOT / 'runtime/m6/owned-worker'


def progress(stage, **fields):
    print(json.dumps(dict(stage=stage, **fields, tick=round(time.monotonic(), 3)), separators=(',', ':')), file=sys.stderr, flush=True)


class Device:
    def __init__(self, config):
        self.adb_path = config['adb']
        self.serial = config['serial']
        if config['apk_hash'] != OWNED_APK or PACKAGE != 'org.arkdps.owned.armprobe':
            raise ValueError('not the owned fixture')
        installed = self.shell(f'sha256sum $(pm path {PACKAGE} | cut -d: -f2)')
        if installed.split()[0] != OWNED_APK:
            raise ValueError('fixture hash changed')
        self.pid = int(self.shell('pidof ' + PACKAGE))
        self.process_instance = self.identity()

    def adb(self, *args, timeout=5):
        if args and args[0] == 'push':
            progress('stage_file', path=args[-1])
        return subprocess.check_output([self.adb_path, '-s', self.serial, *args],
                                       stdin=subprocess.DEVNULL, timeout=timeout)

    def shell(self, cmd, timeout=5):
        return self.adb('shell', cmd, timeout=timeout).decode('utf8').strip()

    def identity(self):
        if self.pid <= 1 or self.shell(f'cat /proc/{self.pid}/cmdline').strip('\0') != PACKAGE:
            raise ValueError('unexpected app')
        boot, stat = self.shell(f'cat /proc/sys/kernel/random/boot_id /proc/{self.pid}/stat').split('\n', 1)
        return boot.strip(), int(stat.rsplit(')', 1)[1].split()[19])

    def check(self):
        if self.identity() != self.process_instance:
            raise RuntimeError('test process identity changed')


def owned_material(case):
    directory = SCENARIO / case
    binary = directory / capture.BINARY
    receipt = json.loads((directory / 'owned.json').read_bytes())
    bridge = (ROOT / capture.BRIDGE).read_bytes()
    if (receipt['kind'] != 'self-owned-fixture' or receipt['modules'] != assemble_probe_source('mumu').audit()
            or receipt['missing'] is not (case == 'missing')
            or receipt['bridge'] != sha256(bridge).hexdigest()
            or receipt['worker'] != sha256(binary.read_bytes()).hexdigest()
            or (directory / capture.MANIFEST).exists()):
        raise ValueError('unverified self-owned fixture')
    return capture.Material(binary, receipt['worker'], bridge.decode('utf8'),
                            dict(assembled_sha256=receipt['writer']), receipt['bridge'])


class OwnedObserver(FridaEventObserver):
    """Only add a pinned test session, test-only material and a raw wire tap."""

    def __init__(self, mc, device, case, raw):
        super().__init__(SimpleNamespace(core=SimpleNamespace(mc=mc), android_build=CERTIFIED_ANDROID_BUILDS[0],
            _check_process_identity=mc.check, diagnostics=SimpleNamespace(connection_ok=True,
            version_status=VersionStatus.COMPATIBLE, version_actual='2.7.91')), 'self-owned')
        self.device, self.case, self.raw = device, case, raw
        self.set_event_queue_memory_mib(512)

    def _attach_session(self, frida):
        return self.device.attach(self.collector.core.mc.pid, realm='emulated')

    def _probe_source(self):
        if self.case == 'product':
            return super()._probe_source()
        worker = owned_material(self.case)
        self.collector._check_process_identity()
        self._configuration = capture.configuration(self.collector, worker,
                                                     self.configured_event_queue_memory_mib, {})
        self._staged = capture.StagedWorker(self.collector.core.mc)
        self._staged.push(worker)
        self.raw['sha256'] = worker.sha256
        # Delimit only startup operations. Never interact with a callback.
        source = worker.source(self._staged.path, self._configuration)
        for stage, needle in (
            ('script', 'if (Frida.version'), ('verify', 'if (!/^'), ('module', 'const worker = loadWorker'),
            ('exports', 'const symbol = '), ('cmodule', 'const callbacks = new CModule'),
            ('start', 'if (startWorker('), ('poll', 'setImmediate(poll);'),
            ('listeners', 'for (let i=0; i<count; ++i)'), ('installed', 'if (installed(count)'),
            ('hello', 'const hello = JSON.parse(p.readUtf8String())'),
        ):
            if source.count(needle) != 1:
                raise ValueError('startup trace does not match the bridge')
            source = source.replace(needle, "send({owned_stage:'" + stage + "'});\n" + needle)
        return "'use strict';\nsetImmediate(function ownedInit(){\n" + source + """
// Exercise the control script's lifetime without depending on its top-level
// lexical scope. Poll must not be the last owner of the native callbacks.
let codeRetired = false;
Script.bindWeak(callbacks, () => {codeRetired = true;});
rpc.exports.collectGarbage = () => new Promise(resolve => {
    gc();
    setImmediate(() => resolve(codeRetired));
});
// Only the test image exports this fixed scenario. No arbitrary calls or writes.
const runOwned = native('OwnedRun','int',['uint','pointer']);
rpc.exports.exercise = function (index) {
    const measured=Memory.alloc(8);
    const n=runOwned(index, measured);
    if(n<=0) throw Error('fixture method did not finish');
    return {route:index,edges:n,thread_cpu_ns:measured.readU64().toString()};
};
rpc.exports.guard = function () {
    const hello=JSON.parse(readyWorker().readUtf8String()), controller=ptr(hello.owned_controller);
    const clock=controller.readPointer().add(0xb8).readPointer();
    const frame=clock.add(20).readS32(),fixed=clock.add(24).readU64().toString();
    const native=controller.add(16).readPointer(),logger=controller.add(224).readPointer();
    const stats=logger.add(48).readPointer(),level=controller.add(352).readPointer();
    const text=level.add(24).readPointer(),length=text.add(16).readS32();
    if(length<=0 || length>512 || !logger.add(24).readPointer().equals(controller) ||
       !native.add(40).readPointer().equals(controller))throw Error('fixture roots');
    const stage=text.add(20).readUtf16String(length);
    return {frame,fixed,stage,roots:[controller,native,logger,stats,level].map(x=>x.toString()),
            state:controller.add(552).readS32(),end:clock.add(20).readS32()};
};
});
"""

    def _post_request(self, operation, *, timeout=None, **kw):
        reply = super()._post_request(operation, timeout=timeout, **kw)
        progress('control', op=operation)
        self.raw['wire'].append(dict(op=operation, arguments=kw, result=deepcopy(reply)))
        return reply

    def _detached(self, reason, crash=None, *_args):
        self.raw['detached'] = dict(reason=reason, crash=getattr(crash, 'summary', None))
        progress('detached', **self.raw['detached'])
        return super()._detached(reason, crash, *_args)

    def _message(self, message, data):
        payload = message.get('payload')
        if isinstance(payload, dict) and payload.get('owned_stage'):
            progress(payload['owned_stage'])
            self.raw.setdefault('init', []).append(payload['owned_stage'])
        if isinstance(payload, dict) and 'ready' in payload:
            self.raw['hello'] = payload
        if message.get('type') == 'error':
            progress('error', error=message['description'][:250])
            self.raw['script_errors'].append(str(message.get('stack', message.get('description')))[:1600])
        return super()._message(message, data)


def poll(read):
    until = time.monotonic() + 5
    while True:
        try:
            return read()
        except ObserverReadRetry:
            if time.monotonic() >= until:
                raise
            time.sleep(.02)


def sample(mc, guard):
    controller, native, logger, stats, level = (int(x,16) for x in guard['roots'])
    if guard['frame'] != guard['end'] or guard['state'] != 2:
        raise ValueError('unstable fixture')
    session = ':'.join(map(str, (*mc.process_instance, mc.pid, controller, stats, level)))
    return dict(battle_metadata=dict(platform='android', source_build='android:2.7.91', stage_id=guard['stage']),
                session=session, native_session=session, battle_identity=(controller, native), observer_logger=logger,
                frame=guard['frame'], game_time=int(guard['fixed'])/(1 << 32), state=guard['state'],
                guard=dict(complete=True, start=guard['frame'], end=guard['end']))


def collect(observer, raw, scenario):
    observer.start()
    progress('started')
    raw['ready'] = observer._hello
    api = observer.script.exports_sync
    if scenario == 'product':
        raise RuntimeError('product unexpectedly admitted an APK without IL2CPP')
    if scenario == 'missing':
        raw['calls'].append(api.exercise(0))
        raw['unexpected_mark'] = poll(observer.mark)
        return
    if scenario == 'loss':
        raw['calls'].append(api.exercise(2))
        observer.script.unload()
        raw['script_lost'] = observer.script.is_destroyed
        return
    observer.set_capture_paused(True, 1)
    raw['paused_call'] = api.exercise(0)
    observer.set_capture_paused(False, 2)
    raw['prefixes'] = []
    for route in (0, 1, 2):
        raw['calls'].append(api.exercise(route))
        published = poll(observer.mark)
        through = published['sequence']
        observer.read_through(through)
        raw['prefixes'].append(dict(route=route, through=through, acknowledged=observer.commit_events(through)))
    raw['read_after'] = observer._committed_sequence
    # The terminal anchor is the last independently ingested prefix. The
    # later unacknowledged replay must not advance this anchor.
    first_guard = raw['anchor_guard'] = api.guard()
    anchor = sample(observer.collector.core.mc, first_guard)
    raw['remembered'] = observer.remember_verified_mark(anchor, published)
    for route in (0, 1, 2, 3, 0):
        raw['calls'].append(api.exercise(route))
    opening = poll(observer.mark)
    guard = raw['guard'] = api.guard()
    mark = poll(lambda: observer.confirm_mark_with_presence(opening))
    bound = sample(observer.collector.core.mc, guard)
    observer.contract.validate_binding(bound, opening, mark)
    seq = mark['sequence']
    observer._post_request('ack', sequence=seq)
    observer.read_through(seq)
    observer.read_through(seq)
    raw['callback_code_retired'] = [api.collect_garbage(), api.collect_garbage()]
    if any(raw['callback_code_retired']):
        raise RuntimeError('callback code retired prematurely')
    progress('destroy')
    raw['calls'].append(api.exercise(4))
    progress('destroyed')
    tail = poll(lambda: observer.read_terminal_tail(raw['read_after']))
    raw['terminal'] = tail['terminal_boundary']
    raw['acknowledged'] = observer.commit_events(tail['sequence'])
    raw['stop'] = api.stop()


def run(cfg, result):
    import frida
    if frida.__version__ != '17.26.1':
        raise RuntimeError('unexpected host version')
    mc = Device(cfg)
    result.update(process_instance=mc.process_instance, pid=mc.pid)
    manager = frida.get_device_manager()
    address = '127.0.0.1:' + str(int(cfg['forward']))
    device = manager.add_remote_device(address, token=cfg['token'])
    try:
        for case in cfg['cases']:
            if case not in ('product', 'full', 'missing', 'loss'):
                raise ValueError('unknown scenario')
            row = dict(case=case, wire=[], calls=[], script_errors=[], error=None)
            result['trials'].append(row)
            observer = OwnedObserver(mc, device, 'full' if case == 'loss' else case, row)
            progress('begin', case=case)
            timer = Timer(9, lambda: progress('watchdog', step=observer.mumu_attach_step))
            timer.start()
            try:
                collect(observer, row, case)
            except Exception as exc:
                row['error'] = (type(exc).__name__ + ' ' + str(exc)).replace(cfg['token'], '***')[:1200]
            finally:
                timer.cancel()
                progress('done', step=observer.mumu_attach_step, error=row['error'])
                row['step'] = observer.mumu_attach_step
                try:
                    row['app_alive'] = mc.shell('pidof ' + PACKAGE + ' || true') == str(mc.pid)
                    if not row['app_alive']:
                        time.sleep(.4)
                        row['exit_info'] = mc.shell('dumpsys activity exit-info ' + PACKAGE, timeout=2)[:1500]
                        row['crash'] = mc.shell(f'logcat -b crash --pid={mc.pid} -d -v brief', timeout=2)[:2600]
                        progress('own_exit', lines=row['exit_info'][:650])
                except Exception:
                    progress('status_unavailable')
                try:
                    observer.stop()
                finally:
                    row['released'] = observer.session is observer.script is observer._staged is None
            if row['error'] and case not in ('product', 'missing'):
                break
    finally:
        manager.remove_remote_device(address)


if __name__ == '__main__':
    payload = json.load(sys.stdin)
    output = dict(trials=[], error=None)
    try:
        run(payload, output)
    except Exception as exc:
        output['error'] = (type(exc).__name__ + ' ' + str(exc)).replace(payload['token'], '***')[:800]
    print(json.dumps(output,separators=(',',':')))
