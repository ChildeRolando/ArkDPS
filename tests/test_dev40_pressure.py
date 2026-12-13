"""Keep the dev.40 peak workload and its serialized route checks reproducible."""
import json
import sys

import pytest

import run_buff_pressure as pressure


def test_dev40_peak_delivery_and_comparison(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(pressure, 'run', lambda args, options: calls.append((args, options)))
    argv = ['pressure', '--binary', 'example.exe', '--output', str(tmp_path / 'trial'),
            '--dev40-peak', '--pub-every', '30', '--deliver', '--measure-callbacks']
    monkeypatch.setattr(sys, 'argv', argv)
    pressure.main()
    baseline = tmp_path / 'base'
    monkeypatch.setattr(sys, 'argv', [*argv, '--disable-buff-leaf', '--compare', str(baseline)])
    pressure.main()
    (first, options), (second, control) = calls
    assert not first.disable_buff_leaf and second.disable_buff_leaf and second.compare == baseline
    assert options == control
    assert options['deliver'] and options['measure_callbacks'] and options['callbacks']
    assert (options['route'], options['route_count'], options['pub_every']) == (-1, 602, 30)
    assert (options['rate'], options['count']) == (602, 1806)
    counts = pressure.callback_counts(options, options['count'])
    assert counts == dict(apply=1806, unit=1806, buff=37992, hp=189702, dirty=1116,
                          final=4089, calculate=2097, internal=2496, no_event=2442, factory=1806)
    assert 2 * (counts['hp'] - counts['apply']) == 375792
    assert 2 * sum(counts.values()) == 490704


@pytest.mark.parametrize('extra', [
    ['--r14-mix'], ['--r15-mix'], ['--dev40-settled'], ['--control'], ['--buff-pairs', '0'], ['--hp-padding', '0'],
])
def test_dev40_peak_owns_its_schedule(monkeypatch, extra):
    monkeypatch.setattr(sys, 'argv', ['pressure', '--binary', 'example.exe', '--output', 'trial',
                                     '--dev40-peak', *extra])
    with pytest.raises(SystemExit) as exc:
        pressure.main()
    assert exc.value.code == 2


def test_dev40_completed_hits_keep_peak_auxiliary_traffic_and_timing(monkeypatch):
    calls = []
    monkeypatch.setattr(pressure, 'run', lambda args, options: calls.append(options))
    monkeypatch.setattr(sys, 'argv', ['pressure', '--binary', 'example.exe', '--output', 'trial',
                                     '--dev40-settled', '--runtime-timing', '--deliver'])
    pressure.main()
    options, = calls
    assert options['runtime_timing'] and options['deliver']
    assert (options['count'], options['rate']) == (1125, 375)
    counts = pressure.callback_counts(options, 375)
    assert counts['hp'] - counts['apply'] == 62632
    assert counts['buff'] == 12664 and counts['no_event'] == 814 and counts['internal'] == 832


def test_sparse_callback_prefixes(tmp_path):
    # A scaled-down schedule with no dirty callback in its first hit.
    mix = dict(apply=2, dirty=1)
    path = tmp_path / 'owned-input.json'
    apply = [dict(hook=0, edge=edge) for edge in ('entry', 'leave')]
    dirty = [dict(hook=12, edge=edge) for edge in ('entry', 'leave')]
    path.write_text(json.dumps(dict(routes=[apply, dirty + apply])), encoding='utf-8')
    pressure.verify_round_routes(path, mix)
    # Prefix validation must still reject a displaced pair with equal totals.
    path.write_text(json.dumps(dict(routes=[dirty + apply, apply])), encoding='utf-8')
    with pytest.raises(ValueError, match='entry counts at hit 1'):
        pressure.verify_round_routes(path, mix)
