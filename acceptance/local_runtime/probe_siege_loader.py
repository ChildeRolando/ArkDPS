"""Offline pinned-JAR loader probe. All sample copies and logs stay in a new private output."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

try:
    from .serve import extract, require_hash, JAR_SHA
except ImportError:
    from serve import extract, require_hash, JAR_SHA


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--jar', type=Path, required=True)
    cli.add_argument('--java', type=Path, required=True, help='JDK 17+ java.exe')
    cli.add_argument('--recording', type=Path, required=True)
    cli.add_argument('--sha256', required=True)
    cli.add_argument('--output', type=Path, required=True, help='Must not already exist')
    args = cli.parse_args()
    require_hash(args.jar, JAR_SHA)
    require_hash(args.recording, args.sha256)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    deps = out / 'private' / 'dependencies'
    extract(args.jar, 'BOOT-INF/', deps, lambda p: p.parts[0] in {'classes', 'lib'})
    work = out / 'private' / 'loader'
    (work / 'replay').mkdir(parents=True)
    shutil.copyfile(args.recording, work / 'replay/act3autochess_battle_replay_4p.bin')
    (work / 'config.json').write_text('{"server":{"enableServer":false}}', encoding='utf-8')
    java = args.java.resolve(strict=True)
    cp = str(deps / 'classes') + os.pathsep + str(deps / 'lib' / '*')
    source = Path(__file__).with_name('SiegeReplayProbe.java')
    commands = [
        ('javac', [str(java.with_name('javac.exe')), '-encoding', 'UTF-8', '-cp', cp,
                   '-d', str(work), str(source)]),
        ('java', [str(java), '-Dfile.encoding=UTF-8', '-cp', str(work) + os.pathsep + cp,
                  'com.hypergryph.arknights.game.autochessBattle.SiegeReplayProbe'])]
    env = os.environ.copy()
    for name in ('JAVA_TOOL_OPTIONS', 'JDK_JAVA_OPTIONS', '_JAVA_OPTIONS'):
        env.pop(name, None)
    report = {'jar_sha256': JAR_SHA, 'recording_sha256': args.sha256.lower(),
              'probe_sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'checks': [],
              'client_replay_executed': False, 'production_hooks_verified': False, 'go_configurations': []}
    for name, command in commands:
        result = subprocess.run(command, cwd=work, capture_output=True, timeout=60, env=env,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        (out / (name + '.stdout')).write_bytes(result.stdout)
        (out / (name + '.stderr')).write_bytes(result.stderr)
        report['checks'].append({'name': name, 'exit_code': result.returncode})
        if result.returncode:
            break
        if name == 'java':
            report['loader'] = json.loads(result.stdout.decode('utf-8').strip().splitlines()[-1])
    (out / 'loader-result.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    raise SystemExit(result.returncode)


if __name__ == '__main__':
    main()
