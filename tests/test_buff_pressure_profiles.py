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


def test_wire_receipts_are_explicit_and_still_require_delivery(monkeypatch):
    control = parse(monkeypatch, ['--deliver'])
    wire = parse(monkeypatch, ['--deliver', '--wire-receipts'])
    assert wire == dict(control, wire_receipts=True)
    assert wire['deliver'] is True


def test_recipe_ownership_is_explicit(monkeypatch):
    control = parse(monkeypatch, ['--dev43-r15'])
    assert parse(monkeypatch, ['--dev43-r15', '--release-recipe']) == dict(control, release_recipe=True)


def test_shared_store_keeps_legacy_sizing_as_control(monkeypatch):
    control = parse(monkeypatch, ['--deliver', '--wire-receipts'])
    shared = parse(monkeypatch, ['--deliver', '--wire-receipts', '--shared-store'])
    assert shared == dict(control, shared_store=True)


def tick_options(tmp_path, monkeypatch, schedule, extra=()):
    path = tmp_path / 'hits.json'
    path.write_text(json.dumps(schedule), encoding='utf-8')
    return parse(monkeypatch, ['--dev43-r14', '--count', '269', '--worker-marks', '--pub-every', '33',
                               '--runtime-timing', '--deliver', '--measure-callbacks', '--tick-hits', str(path),
                               *extra])


@pytest.mark.parametrize('bad', [None, [], [269.0], [True, 268], [268], [-1, 270], [0]*4096 + [269]])
def test_tick_input_rejects_malformed_and_wrong_totals(tmp_path, monkeypatch, bad):
    with pytest.raises(SystemExit):
        tick_options(tmp_path, monkeypatch, bad)


def test_tick_workload_keeps_silent_ticks_and_exact_totals(tmp_path, monkeypatch):
    schedule = [0, 110, 0, 159]
    options = tick_options(tmp_path, monkeypatch, schedule)
    assert options['tick_hits'] == schedule
    before = 2 * sum(pressure.round_counts(pressure.DEV43_R14, 110).values())
    total = 2 * sum(pressure.DEV43_R14.values())
    zero = dict(hits=0, edges=0, callback_ticks=0, start_ms=0, finish_ms=0)
    rows = [zero.copy(), dict(hits=110, edges=before, callback_ticks=3000, start_ms=250, finish_ms=254),
            zero.copy(), dict(hits=159, edges=total-before, callback_ticks=4000, start_ms=755, finish_ms=760)]
    report = dict(logical_ticks=rows, edges=total, cycles=269, produce_ms=1000,
                  callback_timing=dict(total_ticks=7000, qpc_frequency=1_000_000))
    pressure.verify_ticks(report, options)
    for index, key, value in [(1, 'edges', before+1), (0, 'callback_ticks', 1), (1, 'start_ms', 244),
                              (3, 'callback_ticks', 3999), (1, 'finish_ms', 251), (2, 'hits', 1)]:
        trial = [r.copy() for r in rows]
        trial[index][key] = value
        with pytest.raises(ValueError):
            pressure.verify_ticks(dict(report, logical_ticks=trial), options)
    with pytest.raises(ValueError):
        pressure.verify_ticks(dict(report, logical_ticks=rows[1:]), options)
    with pytest.raises(ValueError):
        pressure.verify_ticks({}, options)
    with pytest.raises(ValueError):
        pressure.verify_ticks(report, {})


def test_high_cardinality_round_has_an_independent_object_limit(monkeypatch):
    opts = parse(monkeypatch, ['--dev43-r14', '--source-reference', '--scatter', '256'])
    assert opts['scatter'] == 256 and opts['route_count'] == 269


def test_tick_workload_cannot_override_burst(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        tick_options(tmp_path, monkeypatch, [269], ['--burst-rate', '538', '--burst-ms', '100', '--pause-at-ms', '200'])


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


@pytest.mark.parametrize('profile, rates', [
    ('--dev43-r14', (12, 10, 16, 8)), ('--dev43-r15', (7, 4, 8, 10)),
])
def test_owned_skill_load_and_publication_cuts(monkeypatch, profile, rates):
    opts = parse(monkeypatch, [profile, '--source-reference', '--lifecycle-pressure', '--skill-pressure'])
    mix = opts['round_mix']
    assert tuple(mix[k] for k in pressure.SKILL_METHODS) == rates
    cuts = pressure.skill_tickets(mix, 7, 2 * opts['rate'])
    assert len(cuts) == 2 * sum(rates)
    assert cuts == sorted(set(cuts))
    # Two hits. One lifecycle pair and two different skill events precede
    # the final settlement. The opening offset is nonzero.
    example = dict(apply=2, born=1, recycle=0, layer=0, skill_start=1,
                   skill_finish=0, skill_success=0, skill_cast=1)
    assert pressure.skill_order(example, 1) == []
    assert pressure.skill_order(example, 2) == ['skill_start', 'skill_cast']
    assert pressure.skill_tickets(example, 7, 2) == [13, 15]


def test_skill_proof_rejects_different_actor_or_cast():
    event = dict(source='char_shared', source_character_uid=104, sequence=6, amount=1,
                 skill_key='owned_skill', skill_id='owned_skill', skill_name='Owned Skill',
                 kind='skill_end', source_instance_uid=301, skill_cast_invocation=2,
                 skill_reason=0, skill_wait_for_end=False, proof=dict(method='BasicSkill.OnCastFinish'),
                 native_autochess_scope=dict(status='available', verified_same_frame=True))
    pressure.verify_skill(event, 'skill_cast', 6, 2)
    for field, wrong in [('skill_cast_invocation', 1), ('sequence', 7), ('source_instance_uid', 105),
                         ('skill_wait_for_end', 0), ('source_character_uid', 105),
                         ('proof', dict(method='Character.OnSkillFinish'))]:
        with pytest.raises(ValueError):
            pressure.verify_skill(dict(event, **{field: wrong}), 'skill_cast', 6, 2)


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
    ['--shared-store'], ['--lifecycle-pressure'], ['--dev43-r14', '--lifecycle-pressure'],
    ['--dev43-r15', '--source-reference', '--skill-pressure'], ['--wire-receipts'],
    ['--dev40-peak', '--source-reference', '--lifecycle-pressure'],
    ['--scatter', '2'], ['--dev43-r14', '--scatter', '32'],
    ['--dev43-r14', '--source-reference', '--scatter', '1'],
    ['--dev43-r14', '--source-reference', '--scatter', '257'],
    ['--dev43-r14', '--source-reference', '--buff-pool', '500'],
    ['--dev43-r14', '--source-reference', '--scatter', '32', '--buff-pool', '0'],
    ['--dev43-r14', '--source-reference', '--scatter', '32', '--buff-pool', '32'],
    ['--dev43-r14', '--source-reference', '--scatter', '32', '--buff-pool', '2049'],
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


def test_buff_pool_leaves_hit_and_attack_population_intact(monkeypatch):
    args = ['--dev43-r15', '--source-reference', '--scatter', '32']
    expected = parse(monkeypatch, args)
    assert parse(monkeypatch, args + ['--buff-pool', '1024']) == dict(expected, buff_pool=1024)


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

    def check(buff_pool=0):
        path.write_text(json.dumps(dict(routes=recipe)), encoding='utf8')
        pressure.verify_round_routes(path, dict(apply=3, unit=3, buff=3, final=3, factory=3), 2, buff_pool)

    check()
    with pytest.raises(ValueError, match='out of order'):
        check(3)
    recipe[2][2]['args'][0] = '0x82000'
    check(3)
    with pytest.raises(ValueError, match='out of order'):
        check()
    recipe[2][2]['args'][0] = '0x80000'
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


@pytest.mark.parametrize('count', [0, 1, 3, 65, 128])
def test_actors_must_fit_each_modifier_cycle(monkeypatch, count):
    with pytest.raises(SystemExit):
        parse(monkeypatch, ['--dev43-r14', '--source-reference', '--scatter', '128',
                            '--actor-pool', str(count)])


def test_actor_pool_restarts_at_route_boundary(monkeypatch):
    options = parse(monkeypatch, ['--dev43-r14', '--source-reference', '--scatter', '64',
                                 '--buff-pool', '2048', '--actor-pool', '32'])
    assert options['actor_pool'] == 32
    assert [pressure.actor_slot(k, options['round_mix'], 32) for k in (1, 32, 33, 269, 270, 271)] == [0, 31, 0, 12, 0, 1]
    with pytest.raises(SystemExit):
        parse(monkeypatch, ['--dev43-r14', '--source-reference', '--actor-pool', '2'])


def test_distinct_actor_routes_reject_previous_target_and_mixed_identity(tmp_path):
    path = tmp_path / 'actors.json'
    recipe = []
    for slot in (0, 1, 0):
        mod, buff, attack, src, dst = [base + 4096 * slot for base in (0x40000, 0x80000, 0xC0000, 0xD0000, 0xE0000)]
        route = []
        for hook, args, offset in [(5, [dst, src], None), (8, [attack], None), (9, [mod, src, dst, 0, 0], 136),
                                   (0, [dst, mod], 72), (3, [buff, mod], None), (2, [dst, mod], None),
                                   (11, [dst], None)]:
            route.append(dict(hook=hook, edge='entry', args=list(map(hex, args)),
                              writes=[dict(address=hex(mod + offset))] if offset else []))
            route.append(dict(hook=hook, edge='leave',
                              writes=[dict(address=hex(dst + 64))] if hook == 11 else []))
        recipe.append(route)

    def check():
        path.write_text(json.dumps(dict(routes=recipe)), encoding='utf8')
        pressure.verify_round_routes(path, dict(calculate=3, final=3, factory=3, apply=3, buff=3, unit=3, hp=3),
                                     scatter=2, actor_pool=2)

    check()
    for index, key, message in [(13, 'writes', 'HP write'), (4, 'args', 'factory'),
                                (12, 'args', 'receiver'), (0, 'args', 'factory')]:
        step = recipe[1][index]
        old, step[key] = step[key], recipe[0][index][key]
        if index == 4:
            step[key] = [old[0], *step[key][1:]]
        with pytest.raises(ValueError, match=message):
            check()
        step[key] = old


def test_hit_evidence_pressure_requires_pc_source_reference(monkeypatch):
    with pytest.raises(SystemExit):
        parse(monkeypatch, ['--hit-evidence'])
    old = parse(monkeypatch, ['--source-reference'])
    new = parse(monkeypatch, ['--source-reference', '--hit-evidence'])
    assert new == dict(old, hit_evidence=True)
    assert 'hit_evidence' not in old
