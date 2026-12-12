import json
from pathlib import Path

import pytest

from acceptance.local_runtime import coexistence as co


def test_hidden_localized_console_filters_listener_by_exact_owner(monkeypatch):
    from types import SimpleNamespace
    from acceptance.local_runtime import serve
    raw = (b'\xbb\xee\xb6\xaf\xc1\xac\xbd\xd3\r\n'
           b'TCP 127.0.0.1:333 0.0.0.0:0 LISTENING 42\r\n'
           b'TCP [::1]:334 [::]:0 LISTENING 42\r\n'
           b'TCP 0.0.0.0:335 0.0.0.0:0 LISTENING 142\r\n'
           b'TCP 127.0.0.1:336 127.0.0.1:333 ESTABLISHED 42\r\n')
    monkeypatch.setattr(serve.subprocess, 'run', lambda *a, **kw: SimpleNamespace(stdout=raw))
    assert serve.listener_addresses(42) == ['127.0.0.1:333', '[::1]:334']


def test_sk5_normal_game_mode():
    spec = Path(co.__file__).parent / 'scenarios/ark39-sk5.json'
    meta = json.loads(spec.read_text(encoding='utf8'))['meta']
    assert meta['stage_code'] == 'SK-5' and meta['game_mode']['mode_type'] == 0


@pytest.mark.parametrize('fault', ['', 'birth', 'pid', 'stats', 'adapter', 'missing', 'empty', 'absent'])
def test_rc58_native_process_and_adapter_battle_have_separate_ids(tmp_path, fault):
    scope = 'a' * 32 + ':2'
    native = '123:456:' + 'b' * 64
    data = dict(session=scope, battle_id=scope, native_session=native, frame=772, observed_at=5.0,
                event_status='recording', event_watermark=dict(frame=772, sequence=24),
                statistics=dict(session=scope, adapter_session=scope,
                                rows=dict(char_1045_svash2=dict(observed_damage=153))))
    if fault == 'birth':
        data['native_session'] = '123:4567:same'
    if fault == 'pid':
        data['native_session'] = '321:456:same'
    if fault == 'stats':
        data['statistics']['session'] = 'other'
    if fault == 'adapter':
        data['statistics']['adapter_session'] = 'other'
    if fault == 'missing':
        data['native_session'] = None
    if fault == 'empty':
        data['native_session'] = '123:456:'
    if fault == 'absent':
        del data['native_session']
    journal = tmp_path / 'capture.jsonl'
    boundary = co.publication_boundary(journal)
    journal.write_text(json.dumps(dict(kind='published', wall=5.1, data=data)) + '\n')
    result = co.positive_publication(journal, boundary, 4_000_000_000, dict(frame=0),
                                     dict(frame=775), dict(pid=123, birth_filetime=456))
    if fault:
        assert result is None
    else:
        assert result['native_session'] == native and result['battle_id'] == scope


def request(path, second):
    return f'[12/Dec/2026:14:00:{second:02d} +0000] 127.0.0.1 POST /{path} 200 123\n'


def test_check_in_requires_new_ordered_business(tmp_path):
    log = tmp_path / 'log'
    paths = ('account/login', 'account/syncData', 'account/syncStatus', 'user/checkIn')
    valid = ''.join(request(path, i + 1) for i, path in enumerate(paths))
    log.write_text(valid)
    chain = co.loopback_receipts(log, 0, paths)
    assert chain and chain[-1] - chain[0] == 3
    assert not co.loopback_receipts(log, chain[0] * 10**9, paths)
    for bad in (valid.replace('200 ', '403 '), valid[:-1], valid.replace('127.0.0.1', '127.0.0.2'),
                valid.replace('account/syncData', 'account/syncStatus'), valid.replace('POST', 'GET')):
        log.write_text(bad)
        assert not co.loopback_receipts(log, 0, paths)


@pytest.mark.parametrize('old,new', [('playing=0', 'playing=1'), ('state=3', 'state=0'),
    ('ended=1', 'ended=0'), ('stage_input=', 'stage_input=wk_armor_5'),
    ('replay active=0', 'replay active=1'), ('ok=1', 'ok=0'), ('返回 home', '返回 lobby'),
    ('phase=ended', 'phase=replay'), ('frame=776', 'frame=770'), ('damage battle=1', 'damage battle=2')])
def test_retained_battle_needs_end_and_fresh_sync(tmp_path, old, new, monkeypatch):
    snapshot = ('ok=1\n已离开本地战斗，返回 home\n'
                'battle=1 playing=0 paused=0 state=3 phase=ended frame=776 stage=SK5\n'
                'replay active=0 file=\nstage_input= stage_code=\ndamage battle=1 started=1 ended=1\n')
    path, log = tmp_path / 'BetterBattle.status', tmp_path / 'log'
    path.write_text(snapshot, encoding='utf8')
    hit = dict(stage='SK5', frame=773, damage={'battle': '1'})
    log.write_text(request('account/syncStatus', 2))
    stamp, = co.loopback_receipts(log, 0, ('account/syncStatus',))
    monkeypatch.setattr(co.time, 'time', lambda: stamp + 5)
    assert not co.sandbox_leave_after(tmp_path, 0)
    assert not co.sandbox_leave_after(tmp_path, stamp * 10**9, log, hit)
    assert co.sandbox_leave_after(tmp_path, 0, log, hit)['home_sync_s'] == stamp
    assert old in snapshot
    path.write_text(snapshot.replace(old, new), encoding='utf8')
    assert not co.sandbox_leave_after(tmp_path, 0, log, hit)
