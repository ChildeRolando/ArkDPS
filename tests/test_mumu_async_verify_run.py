"""Build independent host receipts, with no APK, device or diagnostic files."""
from copy import deepcopy
import json
import subprocess
import sys

import pytest

from mumu_async import verify_run
from test_mumu_async_ledger import scene as hp_scene
from test_mumu_async_score import receipt as arithmetic


@pytest.fixture
def pair(arithmetic, hp_scene):
    arithmetic.update(android='12.0', guest={'ro.build.version.sdk': '32'}, pid=100,
                      temporary_service_file=False, stderr='', hp_restored=True, hp_listeners=2,
                      build={name: str(i) * 64 for i, name in enumerate(verify_run.ARTIFACTS, 1)})
    common = dict(cpu_ns=123, wall_ns=234, consumer=201, js_edges=0, preclose=0)
    arithmetic['missing_checkpoint'] = dict(common, producer=203, error=3, final_hp=73,
        attempted=4, accepted=3, drained=3, depth=2, open=1, plan_reads=6, planned_bytes=144,
        payload_bytes=128, queue_bytes=272, published=0, records=[])
    for name, tid in [('ledger', 202), ('ledger_recovered', 204)]:
        data = dict(deepcopy(hp_scene), **common, producer=tid, error=0, attempted=8, accepted=8,
                    drained=8, depth=0, open=0, plan_reads=13, planned_bytes=296,
                    payload_bytes=392, queue_bytes=776)
        for row in data['records']:
            row[6] = tid
        arithmetic[name] = data
    other = deepcopy(arithmetic)
    other.update(android='15.0', guest={'ro.build.version.sdk': '35'}, pid=300)
    other['identity']['pid'] = 300
    for key in ('ledger', 'ledger_recovered', 'missing_checkpoint'):
        other[key]['producer'] += 200
        for row in other[key]['records']:
            row[6] += 200
    other['cases'][0]['result']['cpu_ns'] += 1
    return arithmetic, other


def test_compare_independent_runs_and_replay_both_healthy_ledgers(pair):
    report = verify_run.verify_run(*pair)
    assert not report['product_performance_measured'] and report['c8'] == 'offline_replay_only'
    assert report['comparison'] == dict(arithmetic_edges=7730, hp_edges=16,
                                        excluded_hp_field='producer_thread_id')
    assert [r['android'] for r in report['runs']] == ['12.0', '15.0']
    for run in report['runs']:
        hp = run['hp']
        assert hp['ledger'] == hp['ledger_recovered']
        assert hp['ledger']['total_hp_debit'] == 27 and hp['ledger']['final_hp'] == 73
        assert hp['missing_checkpoint'] == dict(error=3, attempted=4, drained=3, published=0)


def test_single_receipt_cli(pair, tmp_path):
    path = tmp_path / '单轮 12.json'
    path.write_text(json.dumps(pair[0]), encoding='utf-8-sig')
    completed = subprocess.run([sys.executable, verify_run.__file__, path], cwd=tmp_path, capture_output=True,
                               text=True, encoding='utf-8', check=True, timeout=30)
    report = json.loads(completed.stdout)
    assert 'comparison' not in report and report['runs'][0]['arithmetic']['journal']['acknowledged'] == 7730


def test_duplicate_error_cannot_be_overwritten_in_cli(tmp_path):
    path = tmp_path / 'invalid.json'
    path.write_text('{"error":"failed","error":null}', encoding='utf-8')
    result = subprocess.run([sys.executable, verify_run.__file__, path], cwd=tmp_path, capture_output=True,
                            text=True, encoding='utf-8', timeout=30)
    assert result.returncode and not result.stdout and 'duplicate receipt field' in result.stderr


def test_repeated_guest_is_not_a_pair(pair):
    with pytest.raises(ValueError, match='Android 12 and one Android 15'):
        verify_run.verify_run(pair[0], pair[0])


@pytest.mark.parametrize('path,value', [
    (('released',), False), (('error',), 'collect failed'), (('stderr',), 'failed'),
    (('cleanup_errors',), ['still attached']), (('temporary_service_file',), True),
    (('hp_restored',), 1), (('hp_listeners',), 1), (('identity', 'pid'), 100),
    (('guest', 'ro.build.version.sdk'), '32'), (('android',), '12.0'),
    (('build', 'ark-owned-armprobe.apk'), 'a' * 64), (('build', 'libark_owned_probe.so'), 'b' * 64),
    (('build', 'probe.js'), 'c' * 64), (('build', 'probe.js'), 'invalid'),
    (('missing_checkpoint', 'published'), 3), (('missing_checkpoint', 'records'), [[1]]),
    (('missing_checkpoint', 'error'), 0), (('missing_checkpoint', 'open'), False),
    (('missing_checkpoint', 'plan_reads'), 5), (('missing_checkpoint', 'depth'), 0),
    (('ledger', 'error'), 3), (('ledger', 'planned_bytes'), 288), (('ledger', 'producer'), 999),
    (('ledger', 'consumer'), 402), (('ledger', 'records', 1, 6), 999),
    (('ledger_recovered', 'records', 3, -1), 0), (('ledger_recovered', 'published'), 0),
])
def test_bad_second_receipt_prevents_any_replay(pair, path, value, monkeypatch):
    monkeypatch.setattr(verify_run, 'score', lambda _: pytest.fail('arithmetic replay started'))
    monkeypatch.setattr(verify_run.owned_ledger, 'validate', lambda _: pytest.fail('C8 replay started'))
    owner = pair[1]
    for key in path[:-1]:
        owner = owner[key]
    owner[path[-1]] = value
    with pytest.raises(ValueError):
        verify_run.verify_run(*pair)


@pytest.mark.parametrize('field', ['arithmetic', 'hp'])
def test_cross_check_never_skips_arithmetic_operand_or_hp_frame(pair, monkeypatch, field):
    # Exercise the cross-run comparison independently of the one-run oracles.
    monkeypatch.setattr(verify_run, 'score', lambda _: {})
    if field == 'arithmetic':
        pair[1]['cases'][0]['result']['records'][0][6] += 1
    else:
        for key in ('ledger', 'ledger_recovered'):
            pair[1][key]['records'][0][7] += 1
    with pytest.raises(ValueError, match='cross-version'):
        verify_run.verify_run(*pair)
