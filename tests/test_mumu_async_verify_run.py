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


@pytest.fixture(scope='module')
def host_replays(hp_scene):
    # Host-generated expectations exercise the verifier without claiming a device run.
    result = {}
    for producer in (202, 204, 402, 404):
        rows = deepcopy(hp_scene['records'])
        for row in rows:
            row[6] = producer
        result[producer] = verify_run.owned_ledger._replay(rows)
    return result


@pytest.fixture
def v4(pair, host_replays):
    for doc in pair:
        doc['build']['owned_bundle.js'] = 'a' * 64
        doc['missing_checkpoint'].update(vm_thread=0, vm_ns=0, device_c8=None)
        for key in ('ledger', 'ledger_recovered'):
            data = doc[key]
            data.update(vm_thread=data['consumer'], vm_ns=12345,
                        device_c8=deepcopy(host_replays[data['producer']]))
    return pair


def test_bundle_requires_complete_device_receipts_by_default(v4):
    result = verify_run.verify_run(*v4)
    assert result['c8'] == 'device_quickjs_and_offline_replay'
    assert result['build']['owned_bundle.js'] == 'a' * 64
    for run in result['runs']:
        for name in ('ledger', 'ledger_recovered'):
            assert run['hp'][name]['device_ack'] == 3 and run['hp'][name]['vm_ns'] == 12345
        assert 'device_ack' not in run['hp']['missing_checkpoint']


def test_require_device_c8_cli_prevents_downgrade(v4, tmp_path):
    source = tmp_path / 'receipt.json'
    cmd = [sys.executable, verify_run.__file__, '--require-device-c8', source]
    source.write_text(json.dumps(v4[0]), encoding='utf-8')
    result = subprocess.run(cmd, cwd=tmp_path, capture_output=True, check=True, timeout=30)
    assert json.loads(result.stdout)['c8'] == 'device_quickjs_and_offline_replay'
    legacy = deepcopy(v4[0])
    del legacy['build']['owned_bundle.js']
    for key in ('ledger', 'ledger_recovered', 'missing_checkpoint'):
        for field in ('device_c8', 'vm_thread', 'vm_ns'):
            del legacy[key][field]
    source.write_text(json.dumps(legacy), encoding='utf-8')
    failed = subprocess.run(cmd, cwd=tmp_path, capture_output=True, timeout=30)
    assert failed.returncode and not failed.stdout and b'owned_bundle.js' in failed.stderr


@pytest.mark.parametrize('field,value', [('device_c8', None), ('vm_thread', 0), ('vm_ns', 0)])
def test_no_device_fields_without_bundle(pair, field, value):
    pair[0]['missing_checkpoint'][field] = value
    with pytest.raises(ValueError, match='owned_bundle.js'):
        verify_run.verify_run(pair[0])


@pytest.mark.parametrize('name', ['ledger', 'missing_checkpoint', 'ledger_recovered'])
@pytest.mark.parametrize('field', ['device_c8', 'vm_thread', 'vm_ns'])
def test_bundle_does_not_permit_omitting_any_worker_field(v4, name, field):
    del v4[0][name][field]
    with pytest.raises(ValueError):
        verify_run.verify_run(v4[0])


@pytest.mark.parametrize('path,value', [
    (('build', 'owned_bundle.js'), 'c' * 64), (('build', 'owned_bundle.js'), None),
    (('ledger', 'vm_thread'), 402), (('ledger', 'vm_ns'), True), (('ledger', 'device_c8'), None),
    (('ledger_recovered', 'vm_ns'), 0), (('ledger_recovered', 'device_c8', 'ack'), 3.0),
    (('ledger', 'device_c8', 'late_live_reads'), False), (('ledger', 'device_c8', 'terminal_sequence'), 2),
    (('missing_checkpoint', 'vm_thread'), 401), (('missing_checkpoint', 'vm_ns'), False),
    (('missing_checkpoint', 'device_c8'), {}),
])
def test_reject_invalid_device_metadata_before_replay(v4, path, value, monkeypatch):
    monkeypatch.setattr(verify_run, 'score', lambda _: pytest.fail('unexpected arithmetic replay'))
    owner = v4[1]
    for key in path[:-1]:
        owner = owner[key]
    owner[path[-1]] = value
    with pytest.raises(ValueError):
        verify_run.verify_run(*v4)


@pytest.mark.parametrize('change', ['integer', 'boolean', 'float', 'extra', 'missing', 'order'])
def test_match_complete_typed_terminal_events(v4, change):
    events = v4[0]['ledger_recovered']['device_c8']['events']
    if change == 'integer':
        events[0]['sequence'] = True
    elif change == 'boolean':
        events[2]['proof']['atomic_hp_commit']['targets'][0]['verified'] = 1
    elif change == 'float':
        events[0]['frame'] = 30.0
    elif change == 'extra':
        events[1]['unexpected'] = 0
    elif change == 'missing':
        del events[0]['kind']
    else:
        events.reverse()
    with pytest.raises(ValueError, match='ledger_recovered device C8 differs'):
        verify_run._settlements(v4[0])
