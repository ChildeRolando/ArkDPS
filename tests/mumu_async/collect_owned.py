"""Child of the local MuMu lease. Collect one fixed APK's raw callbacks only."""
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
import subprocess
import sys

from build_apk import PACKAGE, SOURCE


def collect(api, receipt):
    receipt['identity'] = api.identity()
    if receipt['identity']['pid'] != receipt['pid']:
        raise RuntimeError('fixture changed')

    def case(name, backend, first, count, mode, slots):
        listeners = api.select(backend)
        try:
            api.run(0, 4, int(backend != 'plain'), 64)
            result = api.run(first, count, mode, slots)
        finally:
            restored = api.finish()
        receipt['cases'].append(dict(name=name, backend=backend, first=first, count=count, mode=mode,
                                     slots=slots, listeners=listeners, restored=restored, result=result))

    for i, order in enumerate(permutations(('plain', 'native', 'js'))):
        for backend in order:
            case(f'pair-{i}', backend, 37 + i * 100, 64, int(backend != 'plain'), 1024)
    case('delayed', 'native', 0xffffffff, 3, 2, 64)
    case('overflow', 'native', 7, 2, 2, 4)
    case('reject', 'native', 7, 2, 3, 64)
    case('recovered', 'native', 7, 2, 1, 64)

    receipt['hp_listeners'] = api.select('hp')
    try:
        for key, mode in (('ledger', 4), ('missing_checkpoint', 5), ('ledger_recovered', 4)):
            receipt[key] = api.run(0, 1, mode, 16)
    finally:
        receipt['hp_restored'] = api.finish()


def run(config, receipt):
    import frida
    if frida.__version__ != '17.26.1':
        raise RuntimeError('unexpected host version')

    def shell(command):
        return subprocess.check_output([config['adb'], '-s', config['serial'], 'shell', command],
                                       text=True, timeout=5).strip()

    source = (SOURCE / 'probe.js').read_bytes()
    if sha256(source).hexdigest() != config['script_hash']:
        raise RuntimeError('probe changed after the build')
    installed = shell(f'sha256sum $(pm path {PACKAGE} | cut -d: -f2)')
    if installed.split()[0] != config['apk_hash']:
        raise RuntimeError('not the just-installed fixture')
    pid = int(shell('pidof ' + PACKAGE))
    if pid <= 1 or shell(f'cat /proc/{pid}/cmdline').strip('\0') != PACKAGE:
        raise RuntimeError('not the fixture process')
    receipt['pid'] = pid
    manager = frida.get_device_manager()
    address = '127.0.0.1:' + str(int(config['forward']))
    device = manager.add_remote_device(address, token=config['token'])
    try:
        session = device.attach(pid, realm='emulated')
        try:
            script = session.create_script(source.decode('utf-8'), runtime='qjs')
            script.on('message', lambda message, data: receipt['messages'].append(message))
            script.load()
            try:
                collect(script.exports_sync, receipt)
            finally:
                script.unload()
        finally:
            session.detach()
    finally:
        manager.remove_remote_device(address)


if __name__ == '__main__':
    payload = json.load(sys.stdin)
    raw = dict(cases=[], messages=[], error=None)
    try:
        run(payload, raw)
    except Exception as error:
        raw['error'] = (type(error).__name__ + ' ' + str(error)).replace(payload['token'], '***')[:800]
    print(json.dumps(raw, separators=(',', ':')))
