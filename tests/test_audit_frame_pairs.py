"""Generate all game-only and treatment windows locally. No ETW or game."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

import pytest


@pytest.fixture
def tool(monkeypatch):
    folder = Path(__file__).resolve().parents[1] / 'tools'
    monkeypatch.syspath_prepend(str(folder))
    return runpy.run_path(str(folder / 'audit_frame_pairs.py'))


FROZEN = datetime(2026, 1, 3, tzinfo=timezone.utc)


def build(path, tool, *, slow=(), extra=()):
    conditions = {name: str(i) * 64 for i, name in enumerate(tool['CONDITIONS'])}
    design = dict(conditions, scenario='ordinary', phases=['main', 'transition', 'idle'],
                  target_fps=60, head='a' * 40)

    def run(index, config):
        instant = FROZEN + timedelta(minutes=index)
        def stamp(i):
            return (instant + timedelta(seconds=i)).isoformat()
        phases, rows = [], []
        for n, name in enumerate(design['phases']):
            i = n * 4
            phases.append(dict(name=name, start=stamp(i), end=stamp(i + 3 + (.2 if not n and index in slow else 0))))
            # Continuous pre-roll, phase edges and post-roll, including
            # the unclassified seconds between logical phases.
            for sec in range(i if n else -2, i + (5 if n == 2 else 4)):
                offsets = list(range(5, 6000, 100))
                if sec == 1 and index in extra:
                    offsets.pop(15)
                detail = dict(version=1, trace_id=str(index), chain_epoch=1, frequency=6000,
                              start_qpc=6000 * (sec + 2), stop_offsets=offsets, overflow=False, utc_skew_us=4,
                              clock_span_qpc=1)
                row = dict(source='dxgi_present', pid=90, process_created_filetime=2000+index, status='ok',
                           clock_source='windows_qpc', window_start_utc=stamp(sec), window_end_utc=stamp(sec+1),
                           observed_at_utc=stamp(sec+2), fps=len(offsets), frame_count=len(offsets), duration_ms=1000,
                           present_timeline=detail)
                rows.append(json.dumps(dict(kind='game_fps', data=row)))
        file = path / f'{index}.jsonl'
        body = ('\n'.join(rows) + '\n').encode()
        file.write_bytes(body)
        return dict(conditions, config=config, normal_exit=True, reset_verified=True, pid=90, birth=2000+index,
                    head=None if config == 'game' else design['head'], phases=phases,
                    journals=[dict(file=file.name, sha256=sha256(body).hexdigest())])
    spec = dict(design=design, history=[run(-3, 'game')], preflight=[run(-2, 'game'), run(-1, 'game')])
    trials = [run(i, c) for i, c in enumerate(' '.join(tool['ORDER']).split(), 1)]
    return spec, trials


def test_equivalence_requires_five_paired_blocks(tmp_path, tool):
    spec, trials = build(tmp_path, tool)
    plan = tool['freeze'](spec, tmp_path, FROZEN)
    result = tool['compare'](plan, trials, tmp_path)
    assert result['status'] == 'within_frozen_margins' and not result['problems']
    assert result['checks']['v8c5_minus_game']['main']['metrics']['p99_ms']['deltas'] == [0] * 5
    assert plan['independent_noise']['main']['longest_run'] == 0


def test_extra_long_frame_and_slow_progress_are_distinct(tmp_path, tool):
    spec, trials = build(tmp_path, tool, extra=(3, 8), slow=(8,))
    result = tool['compare'](tool['freeze'](spec, tmp_path, FROZEN), trials, tmp_path)
    key = 'v8c5_minus_game'
    assert [key, 'main', 'additional_long_frames', 'repeated'] in result['problems']
    assert [key, 'main', 'duration_pct', 'outside_or_inconclusive'] in result['problems']
    assert result['checks'][key]['main']['extra_blocks'] == [1, 2]
    assert not result['checks'][key]['main']['metrics']['longest_run']['equivalent']  # boundary tie
    assert result['checks'][key]['idle']['metrics']['duration_pct']['equivalent']


@pytest.mark.parametrize('failure', ['noisy', 'no_history', 'no_exit', 'reset', 'mixed_scene'])
def test_preflight_stops_before_candidate_comparison(tmp_path, tool, failure):
    spec, _ = build(tmp_path, tool, extra=(-1,) if failure == 'noisy' else ())
    if failure == 'no_history':
        spec['history'].clear()
    if failure == 'no_exit':
        spec['preflight'][0]['normal_exit'] = False
    if failure == 'reset':
        spec['preflight'][1]['reset_verified'] = None
    if failure == 'mixed_scene':
        spec['design']['scenario'] = 'garrison4'
    with pytest.raises(ValueError):
        tool['freeze'](spec, tmp_path, FROZEN)


@pytest.mark.parametrize('failure', ['reused', 'order', 'missing', 'mutated', 'timing', 'head', 'observer',
                                     'trajectory', 'phase', 'threshold', 'source'])
def test_invalid_or_mixed_trials_fail_closed(tmp_path, tool, failure):
    spec, trials = build(tmp_path, tool)
    plan = tool['freeze'](spec, tmp_path, FROZEN)
    if failure == 'reused':
        trials[-1] = trials[0]
    elif failure == 'order':
        trials.reverse()
    elif failure == 'missing':
        trials.pop()
    elif failure == 'mutated':
        (tmp_path / '1.jsonl').write_bytes(b'{}\n')
    elif failure == 'timing':
        plan['frozen_utc'] = trials[0]['phases'][0]['start']
    elif failure == 'head':
        trials[1]['head'] = 'b' * 40
    elif failure in ('observer', 'trajectory'):
        trials[1][failure + '_sha256'] = 'f' * 64
    elif failure == 'phase':
        trials[0]['phases'].pop()
    elif failure == 'threshold':
        plan['margins']['fps'] *= 5
    elif failure == 'source':
        trials[0]['journals'][0]['file'] = '../outside.jsonl'
    with pytest.raises(ValueError):
        tool['compare'](plan, trials, tmp_path)


def test_cli_pins_before_candidate_trials_and_never_overwrites(tmp_path, tool, monkeypatch):
    spec, trials = build(tmp_path, tool)
    controls, manifest = tmp_path / 'controls.json', tmp_path / 'trials.json'
    plan, result = tmp_path / 'plan.json', tmp_path / 'result.json'
    controls.write_text(json.dumps(spec), encoding='utf8')
    manifest.write_text(json.dumps(dict(runs=trials)), encoding='utf8')
    class Clock:
        @staticmethod
        def now(zone):
            assert zone == timezone.utc
            return FROZEN

    monkeypatch.setitem(tool['main'].__globals__, 'datetime', Clock)
    monkeypatch.setattr(sys, 'argv', ['pairs', 'freeze', str(controls), '--output', str(plan)])
    assert tool['main']() == 0
    pin = sha256(plan.read_bytes()).hexdigest()
    monkeypatch.setattr(sys, 'argv', ['pairs', 'compare', str(manifest), '--pin', pin, '--plan', str(plan),
                                     '--output', str(result)])
    assert tool['main']() == 0
    assert json.loads(result.read_bytes())['plan_sha256'] == pin
    with pytest.raises(FileExistsError):
        tool['main']()


def test_pairing_rejects_unpadded_phases_and_legacy_plans(tmp_path, tool):
    spec, trials = build(tmp_path, tool)
    plan = tool['freeze'](spec, tmp_path, FROZEN)
    with pytest.raises(ValueError, match='unsupported plan'):
        tool['compare'](dict(plan, version=1), trials, tmp_path)
    journal = trials[0]['journals'][0]
    path = tmp_path / journal['file']
    data = b''.join(path.read_bytes().splitlines(keepends=True)[2:])
    path.write_bytes(data)
    journal['sha256'] = sha256(data).hexdigest()
    with pytest.raises(ValueError, match='incomplete main timeline'):
        tool['compare'](plan, trials, tmp_path)


def test_plan_digest_is_checked_before_comparison(tmp_path, tool, monkeypatch):
    manifest = tmp_path / 'trials.json'
    manifest.write_text('{"runs":[]}')
    monkeypatch.setattr(sys, 'argv', ['pairs', 'compare', str(manifest), '--pin', 'f' * 64, '--plan',
                                     str(manifest), '--output', str(tmp_path / 'never.json')])
    with pytest.raises(ValueError, match='digest'):
        tool['main']()
    assert not (tmp_path / 'never.json').exists()
