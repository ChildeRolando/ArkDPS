import json
import os
from pathlib import Path
import pytest
from acceptance.local_runtime import coexistence as c

ROOT = dict(pid=101, birth_filetime=999)
SCENE = Path(c.__file__).parent / 'scenarios/ark39-sk5.json'


def log_rows():
    return [
        ('connected', dict(pid=101, process_instance=[101, 999])),
        ('observer_game_init_probe', dict(pid=101, fast_reason='runtime_init_pending')),
        ('observer_waiting_game_init', dict(pid=101)),
        (
            'native_pc_bootstrap',
            dict(provider='arkdps-native-hooks', status='ready', lease=dict(pid=101, created=999)),
        ),
        ('observer_game_init_probe', dict(pid=101, fast_reason='field_table_missing')),
    ]


def journal(out, rows):
    (out / 'capture.jsonl').write_bytes(
        b''.join(json.dumps(dict(kind=k, data=v)).encode() + b'\n' for k, v in rows)
    )


@pytest.mark.parametrize(
    'bad',
    [
        'birth',
        'lease',
        'pid',
        'backend',
        'unready',
        'unknown',
        'stopped',
        'failure',
        'observer_game_init_ready',
        'published',
        'partial',
        'absent',
    ],
)
def test_not_a_cold_scene(tmp_path, bad):
    data = log_rows()
    if bad == 'birth':
        data[0][1]['process_instance'][1] += 1
    elif bad == 'lease':
        data[3][1]['lease']['created'] += 1
    elif bad == 'pid':
        data[-1][1]['pid'] += 1
    elif bad == 'backend':
        data[3][1]['provider'] = 'other'
    elif bad == 'unready':
        data[3][1]['status'] = 'pending'
    elif bad == 'unknown':
        data[-1][1]['fast_reason'] = 'runtime_init_pending'
    else:
        data.append((bad, {}))
    if bad != 'absent':
        journal(tmp_path, data)
    path = tmp_path / 'capture.jsonl'
    if bad == 'partial':
        with path.open('ab') as f:
            f.write(b'{"kind":')
    assert not c.needs_empty_scene(path, ROOT)


@pytest.mark.parametrize(
    'case',
    [
        'cold',
        'already_ready',
        'foreign',
        'changed',
        'busy',
        'wrong_stage',
        'rejected',
        'no_ready',
        'stale_leave',
        'wrong_ready_birth',
        'pending',
    ],
)
def test_sequence(tmp_path, case):
    framework = tmp_path / 'framework'
    framework.mkdir()
    scenario = SCENE.read_bytes()
    (framework / 'scenario.json').write_bytes(scenario + (b' ' if case == 'changed' else b''))
    journal(tmp_path, log_rows())
    result = {'rounds': []}
    issued = []

    def status(message, active, ts):
        stage = 'wrong' if case == 'wrong_stage' else 'wk_armor_5'
        phase = 'playing' if active else 'idle'
        ok = int(not (case == 'rejected' and active))
        p = framework / 'BetterBattle.status'
        p.write_text(
            f'ok={ok}\n{message}\nbattle={int(active)} phase={phase} frame=3 '
            'stage=Obt/Weekly/level_weekly_armor_5\nreplay active=0 frame=0 file=\n'
            f'stage_input={stage} stage_code=SK-5\n',
            encoding='utf-8',
        )
        os.utime(p, ns=(ts, ts))

    def ready(wrong=False):
        (tmp_path / 'READY.json').write_text(
            json.dumps(
                dict(
                    process_instance=[101, 998 if wrong else 999],
                    event_status='pending' if case == 'pending' else 'ready',
                )
            ),
            encoding='utf-8',
        )

    status('idle', case == 'busy', 10**12)
    if case in ('already_ready', 'foreign'):
        ready(case == 'foreign')

    def command(text):
        issued.append(text)
        ts = len(issued) * 10**13
        if text.startswith('start '):
            status('已提交本地战斗：wk_armor_5，干员 1 名，battleId=x', True, ts + 1000)
            if case != 'no_ready':
                ready(case == 'wrong_ready_birth')
        else:
            assert text == 'leave'
            status('已离开本地战斗，返回 HOME', False, ts if case == 'stale_leave' else ts + 1000)
        return ts

    def wait(check, label):
        v = check()
        if not v:
            raise TimeoutError(label)
        return v

    def run():
        return c.await_arkpie(framework, tmp_path, command, wait, result, ROOT)

    if case in ('cold', 'already_ready'):
        assert run()['event_status'] == 'ready'
        if case == 'cold':
            assert issued == ['start wk_armor_5 char_1045_svash2:90:2:5:3:10:::100', 'leave']
            assert not result['warmup']['counts_as_round']
            assert result['warmup']['leave_sha256']
    else:
        with pytest.raises((ValueError, TimeoutError, RuntimeError)):
            run()
    if case in ('already_ready', 'busy', 'foreign', 'changed'):
        assert not issued
    assert not result['rounds']
    assert all('deploy' not in x and 'replay' not in x for x in issued)
