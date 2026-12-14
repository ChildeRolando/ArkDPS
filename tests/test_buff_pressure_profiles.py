"""Independent regression checks for owned round inputs. No game or native runner."""
import json
import sys

import pytest

import run_buff_pressure as pressure


def parse(monkeypatch, args):
    result = []
    monkeypatch.setattr(pressure, 'run', lambda _, opts: result.append(opts))
    monkeypatch.setattr(sys, 'argv', ['pressure', '--binary', 'unused', '--output', 'unused', *args])
    pressure.main()
    return result[0]


def test_burst_preserves_every_hit_and_uses_original_cadence(monkeypatch):
    options = parse(monkeypatch, ['--dev43-r15', '--source-reference', '--scatter', '32',
                                  '--burst-rate', '604', '--burst-ms', '500', '--count', '1208'])
    assert (options['rate'], options['burst_rate'], options['burst_ms'], options['pause_at_ms']) == (302, 604, 500, 1000)
    assert options['scatter'] == 32 and options['route_count'] == 302
    assert pressure.callback_counts(options, 1208) == {k: 4*v for k, v in pressure.DEV43_R15.items()}


@pytest.mark.parametrize('profile, expected', [
    ('--dev43-r14', (61, 86, 10)), ('--dev43-r15', (82, 97, 10)),
])
def test_lifecycle_pressure_adds_edges_only_to_selected_mix(monkeypatch, profile, expected):
    opts = parse(monkeypatch, [profile, '--source-reference', '--scatter', '32', '--lifecycle-pressure'])
    counts = pressure.callback_counts(opts, opts['rate'])
    assert tuple(counts.pop(k) for k in ('born', 'recycle', 'layer')) == expected
    plain = parse(monkeypatch, [profile, '--source-reference'])
    assert plain['round_mix'] == counts


def test_independent_lifecycle_pair_is_checked(tmp_path):
    mix = {'apply': 1, 'born': 1, 'recycle': 1, 'layer': 1}
    path = tmp_path / 'owned-input.json'
    route = [dict(hook=h, edge=edge, args=['0x1000'] if edge == 'entry' else [])
             for h in (13, 14, 15, 0) for edge in ('entry', 'leave')]
    def verify(steps):
        path.write_text(json.dumps(dict(routes=[steps])), encoding='utf8')
        pressure.verify_round_routes(path, mix)
    verify(route)
    with pytest.raises(ValueError, match='nested lifecycle'):
        verify([*route[-2:], *route[:-2]])
    with pytest.raises(ValueError, match='independent pair'):
        verify([dict(route[0], args=['0xdead']), *route[1:]])
    with pytest.raises(ValueError, match='independent pair'):
        verify([route[0], route[2], route[1], *route[3:]])


@pytest.mark.parametrize('extra', [
    ['--lifecycle-pressure'], ['--dev43-r14', '--lifecycle-pressure'],
    ['--dev40-peak', '--source-reference', '--lifecycle-pressure'],
    ['--scatter', '2'], ['--dev43-r14', '--scatter', '32'],
    ['--dev43-r14', '--source-reference', '--scatter', '1'],
    ['--dev43-r14', '--source-reference', '--scatter', '65'],
    ['--dev43-r14', '--source-reference', '--scatter', '8', '--count', '7'],
    ['--burst-rate', '960', '--burst-ms', '500'],
    ['--dev43-r15', '--burst-rate', '604'], ['--dev43-r15', '--burst-ms', '500'],
    ['--dev43-r15', '--burst-rate', '302', '--burst-ms', '500'],
    ['--dev43-r15', '--burst-rate', '604', '--burst-ms', '1000'],
    ['--dev43-r15', '--burst-rate', '604', '--burst-ms', '500', '--pause-at-ms', '0'],
    ['--dev43-r15', '--burst-rate', '604', '--burst-ms', '1'],
])
def test_reject_degenerate_pressure_profiles(monkeypatch, extra):
    with pytest.raises(SystemExit) as error:
        parse(monkeypatch, extra)
    assert error.value.code == 2


def test_route_verification_requires_rotation_and_consistent_modifiers(tmp_path):
    path = tmp_path / 'input.json'
    recipe = []
    for i in (0, 1, 0):
        mod = 0x40000 + i * 4096
        buff = 0x80000 + i * 4096
        attack = 0xC0000 + i * 4096
        route = []
        for hook, args, offset in [(0, [1, mod], 72), (3, [buff, mod], 0), (2, [1, mod], 0),
                                   (8, [attack], 0), (9, [mod], 136)]:
            route.append(dict(hook=hook, edge='entry', args=list(map(hex, args)),
                              writes=[dict(address=hex(mod + offset))] if offset else []))
            route.append(dict(hook=hook, edge='leave'))
        recipe.append(route)

    def check():
        path.write_text(json.dumps(dict(routes=recipe)), encoding='utf8')
        pressure.verify_round_routes(path, dict(apply=3, unit=3, buff=3, final=3, factory=3), 2)

    check()
    for step, key, bad, message in [
        (2, 'args', ['0x81000', '0x40000'], 'out of order'),
        (2, 'args', ['0x80000', '0x41000'], 'borrowed'),
        (4, 'args', ['0x1', '0x41000'], 'borrowed'),
        (8, 'args', ['0x41000'], 'factory'),
        (8, 'writes', [dict(address='0x41088')], 'alias'),
    ]:
        target = recipe[2][step]
        old, target[key] = target[key], bad
        with pytest.raises(ValueError, match=message):
            check()
        target[key] = old
    for row in recipe:
        row[6]['args'][0] = row[2]['args'][0]
    with pytest.raises(ValueError, match='share pages'):
        check()
