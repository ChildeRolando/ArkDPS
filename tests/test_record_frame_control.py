"""Fake monitor only. Never launch an ETW session during these tests."""
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path

import pytest

from game_fps import GameFpsMonitor

capture = run_path(str(Path(__file__).resolve().parents[1] / 'tools/record_frame_control.py'))['capture']


@pytest.mark.parametrize('pid,birth', [(True, 1), (0, 1), (1, None), (2, 0), (2, 2**64), (2**32, 33)])
def test_standalone_monitor_requires_a_process_instance(pid, birth):
    with pytest.raises(ValueError):
        GameFpsMonitor.observe_instance(None, pid, birth)


@pytest.mark.parametrize('failure', ['lost', 'error', 'unavailable', 'switched', 'sink'])
def test_game_only_tool_keeps_evidence_and_closes_its_trace(tmp_path, failure):
    closed = []
    class Fake:
        def __init__(self, *, emit, frame_timing):
            assert frame_timing() is True
            self.emit = emit

        def observe_instance(self, pid, birth):
            sample = dict(status='ok', pid=pid, process_created_filetime=birth, present_timeline={'version': 1})
            self.emit(sample)
            if failure == 'switched':
                self.emit(dict(sample, process_created_filetime=11))
            elif failure == 'sink':
                self.emit(dict(sample, bad=float('nan')))
            else:
                self.emit(dict(sample, status=failure))

        def close(self):
            closed.append(True)
            if len(closed) == 1:
                raise RuntimeError('retry shutdown')

    path = tmp_path / 'fps.jsonl'
    result = capture(4, 8, 10, path, factory=Fake)
    assert len(closed) == 2 and result['status'] == 'incomplete'
    assert result['journal_sha256'] == sha256(path.read_bytes()).hexdigest()
    assert result['windows_with_timing'] == 1
    assert all(json.loads(line)['data']['process_created_filetime'] == 8 for line in path.read_bytes().splitlines())
    with pytest.raises(FileExistsError):
        capture(4, 8, 10, path, factory=Fake)
