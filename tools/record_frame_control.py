"""Use the desktop FPS observer alone on one already-running game-only control.

Supply the exact process identity from the experiment runner. Do not run a
second observer beside the desktop. No game launch, input or process control.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
from game_fps import GameFpsMonitor


def capture(pid, birth, seconds, output, *, factory=GameFpsMonitor):
    if type(seconds) is not int or not 1 <= seconds <= 14400:
        raise ValueError('invalid observation duration')
    failed = threading.Event()
    usable = 0
    with output.open('xb') as stream:
        def emit(data):
            nonlocal usable
            if failed.is_set():
                return
            try:
                if (data.get('pid'), data.get('process_created_filetime')) != (pid, birth):
                    raise ValueError('target changed')
                row = dict(kind='game_fps', data=data)
                stream.write((json.dumps(row, allow_nan=False, separators=(',', ':')) + '\n').encode('utf8'))
                stream.flush()
                if data['status'] == 'ok' and data.get('present_timeline'):
                    usable += 1
                elif data['status'] in ('lost', 'unavailable', 'error'):
                    failed.set()
            except Exception:
                failed.set()  # The desktop monitor intentionally contains sink failures.

        monitor = factory(emit=emit, frame_timing=lambda: True)
        try:
            monitor.observe_instance(pid, birth)
            failed.wait(seconds)
        finally:
            try:
                monitor.close()
            except Exception:
                monitor.close()  # A failed stop retains its trace owner.
    return dict(status='incomplete' if failed.is_set() or not usable else 'recorded',
                windows_with_timing=usable, pid=pid, birth=birth,
                observer_sha256=sha256((ROOT / 'game_fps.py').read_bytes()).hexdigest(),
                journal_sha256=sha256(output.read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--birth', type=int, required=True, help='Windows creation FILETIME')
    parser.add_argument('--seconds', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = capture(args.pid, args.birth, args.seconds, args.output)
    print(json.dumps(result))
    return 0 if result['status'] == 'recorded' else 2


if __name__ == '__main__':
    raise SystemExit(main())
