"""Scores are offline checks of the owned fixture, never device measurements."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from mumu_async.score import score
from test_mumu_async_oracle import batch


def case(name, backend, first, count, mode, slots, cost):
    rows, _, _, total = batch(first, count)
    error, attempted, accepted, depth, opened = {
        'overflow': (1, 5, 4, 1, 0),
        'reject': (3, 4, 3, 1, 1),
    }.get(name, (0, len(rows), len(rows), 0, 0) if mode else (0, 0, 0, 0, 0))
    drained = rows[:accepted]
    plans = [32 if row[1] == 2 else 16 for row in drained if row[1:3] == [2, 1] or row[1] >= 4]
    result = dict(error=error, producer=101, consumer=102, attempted=attempted, accepted=accepted,
                  drained=len(drained), depth=depth, open=opened, preclose=cost % 2 if mode == 1 else 0,
                  planned_bytes=sum(plans), plan_reads=len(plans),
                  payload_bytes=sum((len(r) - 6) * 8 for r in drained),
                  queue_bytes=sum(len(r) * 8 for r in drained),
                  published=0 if error else len(drained), records=[] if error else drained,
                  js_edges=len(rows) if backend == 'js' else 0, total=total,
                  cpu_ns=cost * 640, wall_ns=cost * 1280)
    return dict(name=name, backend=backend, first=first, count=count, mode=mode, slots=slots,
                listeners=5 if mode else 0, restored=True, result=result)


@pytest.fixture
def receipt():
    cases = [case(f'pair-{i}', backend, 37 + 100 * i, 64, int(backend != 'plain'), 1024, i + bias)
             for i in range(6) for backend, bias in [('js', 10), ('native', 5), ('plain', 1)]]
    cases.extend([case('delayed', 'native', 0xffffffff, 3, 2, 64, 900),
                  case('overflow', 'native', 7, 2, 2, 4, 900),
                  case('reject', 'native', 7, 2, 3, 64, 900),
                  case('recovered', 'native', 7, 2, 1, 64, 900)])
    return dict(released=True, cleanup_errors=[], error=None, messages=[], extra='ignored',
                identity=dict(pid=100, arch='arm64', platform='linux', frida='17.26.1',
                              pointer_size=8, library='libark_owned_probe.so'), cases=cases)


def test_score_replays_only_complete_nonempty_cases_and_excludes_controls_from_medians(receipt):
    report = score(receipt)
    assert report['journal'] == dict(batches=14, acknowledged=7730, terminal_verified=14, retained_bytes=0)
    assert report['pairs'] == 6 and report['cases'] == 22 and report['nominal_edges_per_sample'] == 640
    for backend, median in [('js', 12.5), ('native', 7.5), ('plain', 3.5)]:
        data = report['groups'][backend]
        assert data['samples'] == 6 and data['median_cpu_ns_per_edge'] == median
        assert data['median_wall_ns_per_edge'] == median * 2
        assert data['preclose'] == data['preclose_samples'] == (0 if backend == 'plain' else 3)
        assert data['attempted'] == data['drained'] == (0 if backend == 'plain' else 3840)
        assert data['js_edges'] == (3840 if backend == 'js' else 0)
        assert data['payload_bytes'] == (0 if backend == 'plain' else 101376)
    assert [report['controls'][name]['published'] for name in
            ('delayed', 'overflow', 'reject', 'recovered')] == [30, 0, 0, 20]


@pytest.mark.parametrize('path,value', [
    (('released',), 1), (('messages',), [{}]), (('cleanup_errors',), ['failed']), (('error',), ''),
    (('identity', 'arch'), 'x64'), (('identity', 'pointer_size'), 8.0), (('identity', 'pid'), 101),
    (('cases', 0, 'mode'), True), (('cases', 1, 'listeners'), 0), (('cases', 2, 'restored'), False),
    (('cases', 3, 'first'), 37), (('cases', 3, 'name'), 'pair-0'),
    (('cases', 0, 'result', 'js_edges'), 0), (('cases', 1, 'result', 'producer'), 102),
    (('cases', 1, 'result', 'wall_ns'), 0), (('cases', 1, 'result', 'cpu_ns'), True),
    (('cases', 1, 'result', 'preclose'), 641), (('cases', 1, 'result', 'plan_reads'), 0),
    (('cases', 1, 'result', 'queue_bytes'), 0), (('cases', 1, 'result', 'records', -1, 6), 0),
    (('cases', 2, 'result', 'total'), 0), (('cases', 2, 'result', 'records'), [[1]]),
    (('cases', -4, 'result', 'preclose'), 1), (('cases', -3, 'result', 'published'), 4),
    (('cases', -3, 'result', 'attempted'), 4), (('cases', -3, 'result', 'payload_bytes'), 0),
    (('cases', -2, 'result', 'error'), 1), (('cases', -2, 'result', 'records'), [[1]]),
    (('cases', -2, 'result', 'open'), 0), (('cases', -1, 'result', 'planned_bytes'), 0),
])
def test_refuse_invalid_measurement_or_release(receipt, path, value):
    owner = receipt
    for key in path[:-1]:
        owner = owner[key]
    owner[path[-1]] = value
    with pytest.raises(ValueError):
        score(receipt)


def test_refuse_out_of_order_recovery_and_incomplete_run(receipt):
    cases = receipt['cases']
    cases[-1], cases[-2] = cases[-2], cases[-1]
    with pytest.raises(ValueError, match='recovery'):
        score(receipt)
    cases.pop()
    with pytest.raises(ValueError, match='22 cases'):
        score(receipt)


def test_offline_cli_reads_one_json_from_another_directory(receipt, tmp_path):
    source = tmp_path / '单轮 回执.json'
    source.write_text(json.dumps(receipt), encoding='utf-8-sig')
    script = Path(__file__).resolve().parent / 'mumu_async' / 'score.py'
    result = subprocess.run([sys.executable, str(script), str(source)], cwd=tmp_path, capture_output=True,
                            text=True, encoding='utf-8', timeout=30, check=True)
    assert json.loads(result.stdout)['journal']['acknowledged'] == 7730
