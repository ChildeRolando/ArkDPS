"""同一 PID 的 Frida 与 ArkPie 共用一个原生采集源，双挂已停用。
已有同局日志可离线比较，详见 python -m acceptance.compare_pc_live_probes --help。
"""
import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))

_DISABLED = (
    'Frida 与 ArkPie 共用一个原生采集源，同一 PID 不能双挂。--allow-dual-hooks 已停用。'
    '已有同局日志请离线比对，用 python -m acceptance.compare_pc_live_probes --help 查看参数。'
)


def candidate_identity():
    def git(*arguments):
        return subprocess.check_output(['git', *arguments], cwd=ROOT)
    files = git('ls-files', '-z', '--modified', '--others', '--exclude-standard').decode('utf-8').split('\0')
    return dict(head=git('rev-parse', 'HEAD').decode().strip(),
                branch=git('branch', '--show-current').decode().strip(),
                tracked_diff_sha256=sha256(git('diff', '--binary', 'HEAD')).hexdigest(),
                working_files={name: sha256((ROOT / name).read_bytes()).hexdigest()
                               for name in files if name and (ROOT / name).is_file()})


def capture_arguments(game_root, output, backend, *, seconds, wait_seconds, stop_file, stage):
    from app import parser_for
    args = parser_for().parse_args([
        '--platform', 'native_pc', '--native-game-root', str(game_root),
        '--native-pc-event-backend', backend, '--capture-seconds', str(seconds),
        '--wait-battle-seconds', str(wait_seconds), '--baseline-timeout', str(wait_seconds),
        '--output-dir', str(output), '--stop-file', str(stop_file),
        '--require-events', '--require-progress',
    ] + (['--stage', stage] if stage else []))
    args.collect_native_actions = True
    return args


def validate_pair_options(args):
    if not args.allow_dual_hooks:
        raise ValueError(_DISABLED)
    bootstrap_dir = getattr(args, 'bootstrap_dir', None)
    preload_native = bool(getattr(args, 'preload_native', False))
    if preload_native and bootstrap_dir is not None:
        raise ValueError('--preload-native 不能与 --bootstrap-dir 同时使用。' + _DISABLED)
    if bootstrap_dir is not None:
        bootstrap_dir = Path(bootstrap_dir).resolve()
        if not (bootstrap_dir / 'native-pc-frida/lease.json').is_file():
            raise ValueError('--bootstrap-dir 必须是含 native-pc-frida/lease.json 的旧运行时根目录。' + _DISABLED)
    return bootstrap_dir, preload_native


def run_pair(args, *, runtime_factory=None, capture=None, on_unsafe_wait=None):
    """Reject historical calls, including injected runtimes, before any preparation."""
    validate_pair_options(args)
    raise ValueError(_DISABLED)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game-root', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True, help='new, nonexistent evidence directory')
    parser.add_argument('--seconds', type=float, default=300)
    parser.add_argument('--wait-seconds', type=float, default=300)
    parser.add_argument('--stage')
    parser.add_argument('--bootstrap-dir', type=Path)
    parser.add_argument('--preload-native', action='store_true')
    parser.add_argument('--allow-dual-hooks', action='store_true', help='已停用，保留旧参数的错误说明')
    args = parser.parse_args(argv)
    if args.preload_native and args.bootstrap_dir is not None:
        parser.error('--preload-native and --bootstrap-dir are mutually exclusive')
    if not (0 < args.seconds <= 3600 and 0 < args.wait_seconds <= 600):
        parser.error('seconds must be 0..3600 and wait-seconds 0..600, excluding zero')
    try:
        run_pair(args)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(2, f'{exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
