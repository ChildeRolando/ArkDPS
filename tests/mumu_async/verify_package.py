"""Verify staged native components only. No client, WPF, ADB, downloads or builds."""
from argparse import ArgumentParser
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT)]
import package_windows as package
import verify_windows_release as gate
from mumu import capture
from mumu.native.build import OUTPUT
from native_pc.native_event_runtime.build import DEFAULT_OUTPUT
from native_pc.native_hook_source import NATIVE_HOOK_REQUIRED_SOURCES, prepare_native_hook_material


def must_reject(check, label):
    try:
        check()
    except (OSError, ValueError, RuntimeError):
        return label
    raise AssertionError('accepted malformed payload: ' + label)


def verify(bundle, pc, android):
    collector = bundle / 'collector'
    notices = bundle / 'licenses'
    notices.mkdir()
    metadata = bundle / 'metadata'
    metadata.mkdir()
    release = metadata / 'release.json'
    sources = set(package.BACKEND) | set(NATIVE_HOOK_REQUIRED_SOURCES)
    sources.update(('native_pc/frida_capture.py', 'native_pc/frida_runtime.py'))
    for name in sorted(sources):
        path = collector / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, path)
    package.stage_native_hook_payload(pc, collector, notices)
    package.stage_android_worker(collector, notices, binary=android)
    files = {path.relative_to(bundle).as_posix(): package.digest(path)
             for path in bundle.rglob('*') if path.is_file()}
    manifest = dict(format=2, protocol=1, head=subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True, timeout=10).strip(),
        files=files, pc_settlement_version=8, native_pc_native_hooks=package.native_hook_component(files, released=True),
        mumu_native_events=capture.component(files))
    release.write_text(json.dumps(manifest), 'utf8')
    gate.verify_ledger_payload(manifest)
    arm = capture.material(collector)
    win = prepare_native_hook_material(collector)
    if (arm.writer['assembled_sha256'] != win.assembled.assembled_sha256
            or arm.writer['assembly_version'] != 6 or win.assembled.assembly_version != 5):
        raise AssertionError('different installed writers')
    denied = []
    for name in ('mumu_thread_guard.py', 'mumu/event_probe_runtime.js',
                 'event_probe_android2791.js', 'mumu/event_probe_autochess.js'):
        changed = deepcopy(manifest)
        changed['files']['collector/' + name] = 'a' * 64
        denied.append(must_reject(lambda: gate.verify_ledger_payload(changed), name))
    for name in (*capture.PAYLOAD, capture.BRIDGE, arm.writer['runtime_file']):
        path = collector / name
        original = path.read_bytes()
        try:
            path.write_bytes(original + b'!')
            denied.append(must_reject(lambda: capture.material(collector), 'changed:' + name))
        finally:
            path.write_bytes(original)
        changed = deepcopy(manifest)
        del changed['files']['collector/' + name]
        denied.append(must_reject(lambda: gate.verify_ledger_payload(changed), 'missing:' + name))
        release.write_text(json.dumps(changed), 'utf8')
        denied.append(must_reject(lambda: capture.material(collector), 'unlisted:' + name))
        release.write_text(json.dumps(manifest), 'utf8')
    denied.append(must_reject(lambda: capture.material(collector, output=android), 'external replacement'))
    if capture.material(collector) != arm:
        raise AssertionError('restored installation no longer resolves')
    return dict(scope='native components only', head=manifest['head'], files=len(files),
                pc=manifest['native_pc_native_hooks']['sha256'], arm64=arm.sha256,
                writer=arm.writer['assembled_sha256'], rejected=denied)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--pc', type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument('--android', type=Path, default=OUTPUT)
    args = parser.parse_args()
    with TemporaryDirectory(prefix='ark-c8-components-') as temp:
        print(json.dumps(verify(Path(temp), args.pc.resolve(), args.android.resolve()), indent=2))
