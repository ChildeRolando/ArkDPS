"""Replay actual owned native publications with no device, build or Frida import."""
from copy import deepcopy
import gzip
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from atomic_hp import preflight_settlements
from connection import VersionStatus
from event_observer import FridaEventObserver
from event_probe import ObserverStatus, StreamGap, unique_message_fields
from mumu_async.verify_worker import compare, verify_run

FIXTURES = Path(__file__).with_name('fixtures') / 'mumu_async'
# SHA-256 of canonical JSON. Boot IDs are replaced consistently in the
# session and target. No transport token, host paths or device files.
HASHES = {
    '12': '2876a1e7e4d990daec83cae2152a20aed88d2f017fa2d9dc4af1c8d4c0105d46',
    '15': '3f4262a781d2cde598a2ed1f55a38518987fdc02660d28534b1e7de88c2d4187',
    'pc': 'a137c2b84573ca72db6e3d36ab97c08b01593a667236d8ef4c760bdbc29c0f48',
}


def recorded(name):
    data = gzip.decompress((FIXTURES / ('c8-' + name + '.json.gz')).read_bytes())
    assert sha256(data).hexdigest() == HASHES[name]
    return json.loads(data, object_pairs_hook=unique_message_fields)


def test_owned_arm64_c8_matches_both_x64_providers():
    a, b, p = map(recorded, ('12', '15', 'pc'))
    report = compare(a, b, p)
    assert report['commit'] == '8096b7846598fab54aaccfe6b859641900eec8ee'
    assert (report['hits'], report['paid'], report['shield'], report['unassigned']) == (7, 260, 20, 40)
    assert report['final_bytes'] == (101126, 352910)
    assert report['tail_sha256'] == '8905d66e5f9db714445e33181857e1d46a247de9aa4b6e7472615cd5ffb6cb0e'


@pytest.mark.parametrize('path,bad', [
    (('released',), False),
    (('restored_shell_uid',), '0'),
    (('trials', 0, 'callback_code_retired', 1), True),
    (('trials', 0, 'wire', 3, 'result', 'queue_epoch'), 2),
    (('trials', 0, 'wire', 3, 'result', 'atomic_hp_settlement_version'), 7),
    (('trials', 0, 'wire', 3, 'result', 'native_publication', 'token'), '14:2'),
    (('trials', 0, 'wire', 13, 'result'), {'acknowledged': 16, 'queue_epoch': 1}),
    (('trials', 0, 'wire', 17, 'result', 'events', 0, 'amount'), 17),
    (('trials', 0, 'terminal', 'native_session'), 'reused'),
    (('trials', 1, 'script_lost'), False),
    (('trials', 2, 'acknowledged'), True),
    (('trials', 3, 'stop', 'native_quiet'), False),
    (('trials', 4, 'wire'), [{}]),
])
def test_owned_regression_rejects_incomplete_receipts(path, bad):
    run = recorded('15')
    node = run
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = bad
    with pytest.raises((ValueError, StreamGap)):
        verify_run(run)


def play(run, row):
    target = SimpleNamespace(process_instance=tuple(run['process_instance']), pid=run['pid'])
    owner = SimpleNamespace(core=SimpleNamespace(mc=target), _check_process_identity=lambda: None,
        diagnostics=SimpleNamespace(version_status=VersionStatus.COMPATIBLE, version_actual='2.7.91'))
    observer = FridaEventObserver(owner, 'offline')
    wire = iter(row['wire'])

    def post(message):
        receipt = next(wire)
        request_id = message.pop('id')
        assert message == dict(type='arkdps-event-request', operation=receipt['op'], **receipt['arguments'])
        for token in (request_id-1, request_id):
            answer = deepcopy(receipt['result']) if token == request_id else {'queue_epoch': -1}
            observer._message(dict(type='send', payload=dict(kind='arkdps-event-response',
                              id=token, result=answer)), None)

    observer.set_event_queue_memory_mib(512)
    observer._configuration = dict(pid=run['pid'], writer=row['ready']['native_writer_sha256'])
    observer._hello = row['hello']
    observer._admit_worker()
    observer.status = ObserverStatus.READY
    observer.session = SimpleNamespace(is_detached=False)
    observer.script = SimpleNamespace(is_destroyed=False, post=post)
    observer.set_capture_paused(True, 1)
    observer.set_capture_paused(False, 2)
    events = []
    for through in (3, 5, 7):
        mark = observer.mark()
        assert mark['sequence'] == through
        events.extend(observer.read_through(through)['events'])
        assert observer.commit_events(through)
    guard = row['anchor_guard']
    controller, native, logger, stats, level = (int(x, 16) for x in guard['roots'])
    session = ':'.join(map(str, (*target.process_instance, target.pid, controller, stats, level)))
    anchor = dict(battle_metadata=dict(platform='android', source_build='android:2.7.91',
                                       stage_id=guard['stage']),
                  session=session, native_session=session, battle_identity=(controller, native),
                  observer_logger=logger, frame=guard['frame'], game_time=int(guard['fixed']) / (1 << 32),
                  state=guard['state'], guard=dict(complete=True, start=guard['frame'], end=guard['end']))
    assert observer.remember_verified_mark(anchor, mark)
    opening = observer.mark()
    closing = observer.confirm_mark_with_presence(opening)
    observer.contract.validate_binding(anchor, opening, closing)
    assert observer._post_request('ack', sequence=16) == {'native_request_error': {'code': 'request_rejected'}}
    tail = observer.read_through(16)['events']
    assert observer.read_through(16)['events'] == tail
    assert observer._committed_sequence == 7
    final = observer.read_terminal_tail(7)
    assert final['drain']['events'] == tail
    assert final['terminal_boundary'] == row['terminal']
    batch = preflight_settlements(events + tail, 8, 8)
    assert sum(batch.hp.values()) == 260 and set(batch.gaps) == {14}
    assert observer.commit_events(16) and observer._committed_sequence == 16
    assert next(wire, None) is None


@pytest.mark.parametrize('name', ['12', '15'])
def test_live_host_path_accepts_only_owned_generation_and_matching_terminal(name):
    run = recorded(name)
    for index in (0, 3):
        row = run['trials'][index]
        play(run, row)
        row['wire'][17]['result']['queue_epoch'] += 1
        with pytest.raises(StreamGap):
            play(run, row)
