"""Replay real SK-5 journals in a pinned ArkDPS package, without starting a client.

The replay adapter is from this checkout. The interpreter, lifecycle, statistics
and event reducers must all come from the selected staged package.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from acceptance import prepare_ark41 as prep


ADAPTER = Path(__file__).resolve().parents[2] / 'capture_battles.py'
MODULES = ('battle_lifecycle', 'event_capture', 'stats_core', 'snapshot_adapter', 'event_probe')
WORKER = """
import hashlib, json, runpy, sys
from pathlib import Path
root, adapter, journal = map(Path, sys.argv[1:4])
if Path(sys.executable).resolve() != root / 'python/python.exe' or not sys.flags.isolated:
    raise ValueError('wrong interpreter')
if not sys.path or any(not Path(s).resolve().is_relative_to(root) for s in sys.path):
    raise ValueError('foreign import path')
code = runpy.run_path(str(adapter))
modules = {}
for key in sys.argv[4:]:
    source = Path(sys.modules[key].__file__).resolve()
    if source != root / 'collector' / (key + '.py'):
        raise ValueError('wrong reducer')
    modules[key] = hashlib.sha256(source.read_bytes()).hexdigest()
with journal.open(encoding='utf-8') as stream:
    report = code['replay_journal'](stream)
print(json.dumps(dict(modules=modules, samples=report['samples'], archives=report['archives'],
                      recorded_terminal_acks=report.get('recorded_terminal_acks', []))))
"""


def identify(archive, prepared):
    digest = prep.file_sha256(archive)
    for profile, pin, expected in (
            ('rc58', prep.RC58_CANDIDATE, prep.RC58_INVENTORY_SHA256),
            (prep.NEXT_BATTLE_PROFILE, prep.NEXT_BATTLE_CANDIDATE, prep.NEXT_BATTLE_INVENTORY_SHA256)):
        if digest == pin['sha256']:
            break
    else:
        raise ValueError('unknown_candidate')
    raw = (prepared / 'inventory.json').read_bytes()
    prep.require_digest(expected, hashlib.sha256(raw).hexdigest(), 'prepared inventory')
    files = json.loads(raw)['A']['ArkDPS']
    root = prepared / 'A/ArkDPS'
    if root.resolve(strict=True) != root:
        raise ValueError('redirected_package')
    actual = {}
    for path in root.rglob('*'):
        if path.resolve(strict=True) != path:
            raise ValueError('redirected_payload')
        if path.is_file():
            actual[path.relative_to(root).as_posix()] = prep.file_sha256(path)
    if actual != files:
        raise ValueError('prepared_payload_changed')
    prep.package_identity(root, files, pin)
    return profile, pin, files, root


def replay_one(root, files, journal):
    before = prep.file_sha256(journal)
    outcome = dict(journal_sha256=before, status='failed')
    try:
        worker = subprocess.run([str(root / 'python/python.exe'), '-I', '-B', '-S', '-X', 'utf8',
                                 '-c', WORKER, str(root), str(ADAPTER), str(journal), *MODULES],
                                cwd=root, capture_output=True, timeout=120, check=False)
        if worker.returncode:
            # Never copy raw capture data or traceback paths into shareable output.
            return outcome | dict(reason='worker_failed', exit_code=worker.returncode,
                                  stderr_sha256=hashlib.sha256(worker.stderr).hexdigest())
        report = json.loads(worker.stdout)
        if report['modules'] != {name: files['collector/' + name + '.py'] for name in MODULES}:
            raise ValueError('wrong_module_identity')
        if before != prep.file_sha256(journal):
            raise ValueError('journal_changed')
        if not all(type(report[k]) is int and report[k] > 0 for k in ('samples', 'archives')):
            raise ValueError('empty_replay')
        return outcome | dict(status='replayed', result=report)
    except subprocess.TimeoutExpired:
        return outcome | dict(reason='replay_timeout')


def run(archive, prepared, journals, output):
    prepared = prepared.resolve(strict=True)
    journals = [p.resolve(strict=True) for p in journals]
    archive = archive.resolve(strict=True)
    output = output.absolute()
    if (not journals or output.resolve() != output or output.is_relative_to(prepared)
            or output.is_relative_to(prep.LAB_ROOT / 'game')
            or any(output.is_relative_to(p.parent) for p in journals + [archive])):
        raise ValueError('invalid_input_or_output')
    output.mkdir()
    report = dict(scope='offline_package_replay', status='failed', actual_client_executions=0,
                  whole_ticket_acceptance=False, normal_terminal_pass=False,
                  consecutive_three_runs_verified=False, attempts=[])
    try:
        profile, pin, files, root = identify(archive, prepared)
        adapter = prep.file_sha256(ADAPTER)
        report.update(profile=profile, head=pin['head'], archive_sha256=pin['sha256'],
                      interpreter_sha256=files['python/python.exe'], external_replayer_sha256=adapter)
        for journal in journals:
            report['attempts'].append(replay_one(root, files, journal))
        if len({item['journal_sha256'] for item in report['attempts']}) != len(journals):
            raise ValueError('duplicate_journal')
        if adapter != prep.file_sha256(ADAPTER) or identify(archive, prepared) != (profile, pin, files, root):
            raise ValueError('input_changed')
        if all(row['status'] == 'replayed' for row in report['attempts']):
            report['status'] = 'replayed'
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        report['reason'] = type(exc).__name__
        (output / 'failure.txt').write_text(str(exc), encoding='utf-8')
    prep.write_json(output / 'result.json', report)
    return int(report['status'] != 'replayed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('archive', 'prepared', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    parser.add_argument('--journal', type=Path, action='append', required=True)
    args = parser.parse_args()
    return run(args.archive, args.prepared, args.journal, args.output)


if __name__ == '__main__':
    raise SystemExit(main())
