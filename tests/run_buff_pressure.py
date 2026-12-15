"""Replay a v8 capability 5 or 8 hit in the self-owned actual callback engine.

Build with capture_demand_engine_build.py. Use a new output directory per run.
Example (B is the directory containing mixed-damage.exe and build-receipt.json)

    python tests/run_buff_pressure.py --binary B/mixed-damage.exe --output R/base
    python tests/run_buff_pressure.py --binary B/mixed-damage.exe --output R/control --control
    python tests/run_buff_pressure.py --binary B/mixed-damage.exe --output R/unpaired --disable-buff-leaf --compare R/base
    python tests/run_buff_pressure.py --binary B/mixed-damage.exe --output R/r14 --r14-mix --pub-every 17 --measure-callbacks
    python tests/run_buff_pressure.py --binary B/mixed-damage.exe --output R/peak --dev40-peak --pub-every 30 --deliver --measure-callbacks
    python tests/run_buff_pressure.py --binary B/mixed-damage.exe --output R/uid --source-reference --source-conflict unit-leave --deliver

The control trades each extra Buff pair for one empty root HP pair. Its input
intentionally differs. Compare runs with identical workload, timing and pause
settings. Neither the producer wall time nor the replay time measures game FPS.
"""
import argparse
from bisect import bisect_right
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

from capture_demand_engine_bundle import DISABLE_BUFF_LEAF, ROOT, damage_bundle

# Approximate entries per second from dev.37 R14-heavy. Preserve one Unit
# witness per Apply (342 instead of 331). Same actors, frame and nominal hit
# throughout. The observed order, actor variety and damage mix are unknown.
R14_MIX = dict(apply=342, unit=342, buff=9108, hp=4503, dirty=947, final=1072,
               calculate=761, internal=673, no_event=673, factory=373)


# R15 early has many empty HP callbacks. Retain one Unit and one
# factory per Apply (estimated 213 and 266) to verify each settlement.
R15_MIX = dict(apply=269, unit=269, buff=3648, hp=11428, dirty=444, final=649,
               calculate=429, internal=469, no_event=528, factory=269)


# dev.40 R15, 10:01:06.758984 to 10:01:14.119535 local. Estimate pairs
# from both sampled phases: (entry + leave) * 1195165 / (9174 * 2 * 7.360551).
# For empty HP roots use the producer's span edges plus retained timestamp
# edges (907610 + 14407) / (2 * 7.360551). One nested HP write, Unit and
# factory per verified hit bring HP to 63234/s (sample estimate 62762/s)
# and Unit and factory to 602/s each (estimates 372/s). This omits births,
# recycle, finish and skill callbacks. It cannot infer nesting, bursts,
# identity variety or the fraction of Buff pairs eligible for leaf replay.
DEV40_PEAK = dict(apply=602, unit=602, buff=12664, hp=62632 + 602, dirty=372,
                  final=1363, calculate=699, internal=832, no_event=814, factory=602)

# The 4,696-event page group ending at 10:01:12.764 contains 2,251
# settlements in 5.997 seconds. Keep the peak auxiliary traffic but model
# completed hits separately from sampled ApplyModifier entries. Still one
# independent commit per hit, unlike the 1,354 live grouped commits.
DEV40_SETTLED = dict(DEV40_PEAK, apply=375, unit=375, hp=62632 + 375, factory=375)

# dev.41 G87, 20:12:07.162 through 20:12:12.293. Both callback phases
# weighted by captured records per draw. Count empty HP via span edges plus
# retained timestamp edges. Supply a Unit and factory per Apply (observed
# estimates 280 and 267). Static roster, no skill or lifecycle simulation.
DEV41_R13 = dict(apply=381, unit=381, buff=2683, hp=24580 + 381, dirty=356,
                 final=1005, calculate=496, internal=534, no_event=509, factory=381)

# dev.43 G93 whole (62.363s) and G99 peak (5.664s). Buff entries and
# empty HP use worker progress, so boundary lag can affect the estimated rate.
# Other rates use entry draws weighted by records/draw. Keep one complete
# Unit, one factory and two final attack callbacks per complete synthetic hit.
# The latter raises the field estimates from 481/581 to 538/604.
DEV43_R14 = dict(apply=269, unit=269, buff=3660, hp=30647 + 269, dirty=138,
                 final=538, calculate=287, internal=335, no_event=364, factory=269)
DEV43_R15 = dict(apply=302, unit=302, buff=5338, hp=45687 + 302, dirty=70,
                 final=604, calculate=418, internal=372, no_event=465, factory=302)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def expect(record, **expected):
    for key, value in expected.items():
        actual = record[key]
        require(type(actual) is type(value) and actual == value,
                f'{key} expected {value!r}, got {actual!r}')


def actor_slot(cycle, mix, pool):
    # The complete route list repeats, even when its length is not a multiple of the pool.
    return (cycle - 1) % mix['apply'] % pool if pool else 0


def verify_hit(damage, commit, cycle, sequence, source_uid=301, *, capability=5):
    """Bind the debit and nominal evidence to this specific settlement."""
    target_uid = str(source_uid + 1)
    expect(damage, kind='damage_settlement', sequence=sequence, source='char_shared',
           source_instance_uid=source_uid, source_character_uid=104, target='enemy_mixed_demand',
           target_uid=target_uid, damage_type=1, amount=0 if capability == 8 else 40)
    proof = damage['proof']
    expect(proof['atomic_hp_pending'], version=1, root_frame_id=cycle, frame_id=cycle)
    if capability == 8:
        require(set(proof) == {'method', 'settlement_wire_version', 'atomic_hp_pending'},
                'legacy proof attached to ledger original')
        require(not {'real_delta', 'nominal_amount', 'shield_absorbed', 'settlement_complete', 'killed'} & damage.keys(),
                'legacy amount attached to ledger original')
    else:
        expect(damage, hp_before=50, hp_after=10, real_delta=-40, nominal_amount=40, shield_absorbed=0,
               settlement_complete=True, mitigation_before=80, mitigation_after=40, cancel_reason=0, killed=False)
        expect(proof['native_modifier_observation'], method='Entity.ApplyModifier', amount=40)
        expect(proof['target_callback_checkpoint'], method='Unit.OnTakeDamage', returned=True,
               source=damage['source'], source_character_uid=104, target_uid=target_uid, hp_before=50)
    expect(commit, kind='atomic_hp_commit', sequence=sequence + 1, amount=0)
    ledger = commit['proof']['atomic_hp_commit']
    expect(ledger, version=capability, complete=True, root_frame_id=cycle, component_omitted=0)
    target, = ledger['targets']
    frame, = ledger['frames']
    component, = ledger['components']
    expect(target, target_instance=damage['target_instance'], target_uid=target_uid, verified=True,
           hp_before=50, hp_after=10, total_hp_debit=40, total_hp_heal=0, total_maxhp_rebase=0,
           attributed_hp_debit=40, event_bound_hp_debit=40, unattributed_hp_debit=0, unbound_hp_debit=0)
    expect(frame, frame_id=cycle, parent_frame_id=0, target_index=0, event_sequence=sequence,
           source=damage['source'], source_character_uid=104, target_uid=target_uid, damage_type=1, hp_loss=40)
    expect(component, version=7 if capability == 8 else 2, frame_id=cycle, entry_sequence=sequence - 1, exit_sequence=sequence,
           target_cid=damage['target'], source_instance_uid=source_uid)
    if capability == 8:
        expect(ledger, transfers=[[cycle, 'hp', 50, 10, None]])
        expect(frame, hp_span=[0, 1], hp_endpoints=[50, 10])
        expect(component['terminal'], transfer_index=0)
        expect(component['hit_accumulator'], apply_entry_bits='0', apply_return_bits='0',
               unit_entry_bits='0', unit_return_bits='0', unit_input=40, unit_output=40, blocks=[])
        require(component['mitigation'] == [str(80 << 32), str(40 << 32)], 'wrong C8 formula operands')
    else:
        expect(component['mitigation'], before=80, after=40)
    expect(component['terminal'], state='alive', finish_sequence=None)
    nominal = component['nominal']
    expect(nominal, method='formula_matched_result', amount=40, cancel_reason=0)
    bits = str(40 << 32)
    expect(nominal['match'], formula_bits=bits, entry_bits=bits, return_bits=bits,
           source_instance_uid=source_uid, target_uid=target_uid, damage_type=1)


SKILL_METHODS = {
    'skill_start': ('Character.OnSkillStart', 'skill_start'),
    'skill_success': ('Character.OnSkillCastSucceed', 'skill_start'),
    'skill_finish': ('Character.OnSkillFinish', 'skill_end'),
    'skill_cast': ('BasicSkill.OnCastFinish', 'skill_end'),
}


def skill_order(mix, cycle):
    if not mix or not mix.get('skill_start'):
        return []
    now, previous = round_counts(mix, cycle), round_counts(mix, cycle - 1)
    return [key for key in SKILL_METHODS for _ in range(now[key] - previous[key])]


def skill_tickets(mix, first, count):
    """Exact leave tickets, including cuts inside a hit's skill prelude."""
    if not mix or not mix.get('skill_start'):
        return []
    tickets = []
    before = round_counts(mix, 0)
    for cycle in range(1, count + 1):
        after = round_counts(mix, cycle)
        life = sum(after[k] - before[k] for k in ('born', 'recycle', 'layer'))
        start = first + 2 * (sum(before.values()) + life)
        tickets.extend(start + 2 * (i + 1) for i, _ in enumerate(skill_order(mix, cycle)))
        before = after
    return tickets


def verify_skill(event, method, sequence, cast, source_uid=301):
    name, kind = SKILL_METHODS[method]
    expect(event, kind=kind, sequence=sequence, amount=1, source='char_shared', source_character_uid=104,
           skill_key='owned_skill', skill_id='owned_skill', skill_name='Owned Skill')
    expect(event['proof'], method=name)
    expect(event['native_autochess_scope'], status='available', verified_same_frame=True)
    if method == 'skill_cast':
        expect(event, skill_reason=0, skill_wait_for_end=False, source_instance_uid=source_uid,
               skill_cast_invocation=cast)
    elif method == 'skill_finish':
        expect(event, skill_reason=None)


def round_counts(mix, cycles):
    return {name: cycles * rate // mix['apply'] for name, rate in mix.items()}


def callback_counts(options, cycles):
    if options.get('round_mix'):
        return round_counts(options['round_mix'], cycles)
    return dict(apply=cycles, output=cycles, unit=cycles, buff=cycles * options['buff_pairs'],
                hp=cycles * (1 + options['hp_padding']), final=cycles, calculate=cycles, internal=cycles)


def verify_callback_state(data, counts, disable_buff_leaf):
    outcome = data['outcome']
    state, leaf = outcome['callback_state'], outcome['buff_leaf']
    windows = counts['buff']
    require(not disable_buff_leaf or leaf['available'], 'cannot disable a missing Buff leaf callback')
    expect(leaf, enabled=leaf['available'] and not disable_buff_leaf)
    paired = data['report']['buff_leaf_pairs']
    require(type(paired) is int and 0 <= paired <= windows, 'invalid Buff leaf count')
    if not leaf['enabled']:
        require(paired == 0, 'paired callbacks without a Buff leaf')
    # Born advances epoch once. Only the nested HP writer increments it per
    # hit. Empty HP roots, non-MaxHP dirty, Internal and GetFinal do not.
    barriers = ('apply', 'unit', 'output', 'buff', 'calculate', 'no_event', 'factory')
    delta = counts['apply'] + sum(counts.get(name, 0) for name in (*barriers, *SKILL_METHODS))
    for when, epoch, sequence, opened in (
            ('before', 1, data['initial_sequence'], 0),
            ('after', 1 + delta, outcome['sequence'], min(windows, 1_000_000))):
        snapshot = state[when]
        expect(snapshot, sequence=sequence, epoch=epoch, active=0, captureCallbacks=0,
               stacks=0, activeHooks=0, atomicShieldBuffScopes=0,
               atomic_shield_copy_ready=True, atomic_shield_copy_error=None)
        expect(snapshot['atomic_shield_copy_diagnostics'], buff_windows=opened,
               buff_windows_closed=opened, pending_buff_windows=0, execute_windows=0,
               assign_windows=0, positive_layers=0, linked_layers=0, source_unknown=0,
               skipped_unowned=0, rejections=0, reasons={}, samples=[])


def verify_ticks(report, options):
    """Attribute every timed edge once, with silent slots preserved."""
    require(('logical_ticks' in report) == ('tick_hits' in options), 'unexpected tick reporting mode')
    if 'tick_hits' not in options:
        return
    rows = report['logical_ticks']
    schedule = options['tick_hits']
    timing = report['callback_timing']
    require(type(rows) is list and len(rows) == len(schedule), 'missing logical tick')
    through = ticks = edges = 0
    last = 0
    tick_ns = options['count'] * 1_000_000_000 // options['rate'] // len(schedule)
    for index, (row, hits) in enumerate(zip(rows, schedule, strict=True)):
        through += hits
        boundary = 2 * sum(callback_counts(options, through).values())
        expect(row, hits=hits, edges=boundary - edges)
        edges = boundary
        cost = row['callback_ticks']
        require(type(cost) is int and cost >= 0, 'invalid logical tick charge')
        ticks += cost
        start, finish = row['start_ms'], row['finish_ms']
        if not hits:
            require(start == finish == cost == 0, 'work assigned to a silent tick')
            continue
        require(last <= start <= finish <= report['produce_ms'] and start + 0.1 >= index * tick_ns / 1e6,
                'logical tick clock or schedule mismatch')
        require(cost * 1000 / timing['qpc_frequency'] <= finish - start + 0.1, 'charge exceeds tick span')
        last = finish
    expect(timing, total_ticks=ticks)
    expect(report, edges=edges, cycles=through)


def verify_timing(report, counts):
    names = {'Entity.ApplyModifier': 'apply', 'Entity.OnAfterOutputDamage': 'output',
             'Unit.OnTakeDamage': 'unit', 'Buff.OnTakeDamage': 'buff', 'Entity.SetHpInternal': 'hp',
             'Entity.OnAttributeDirty': 'dirty', 'AttackInfo.GetFinalAtk': 'final',
             'BattleFormula.CalculateDamage': 'calculate', 'BattleFormula.CalculateDamageInternal': 'internal',
             'BattleFormula.CalculateDamageNoEvent': 'no_event', 'Modifier.NewDamageModifierAfterCalculate': 'factory',
             'Enemy.Born': 'born', 'BObject.OnRecycle': 'recycle',
             'Enemy._UpdatePlayerSideAndMapLayer': 'layer',
             **{method: name for name, (method, _) in SKILL_METHODS.items()}}
    timing = report['callback_timing']
    require(timing['qpc_frequency'] > 0 and timing['total_ticks'] > 0, 'empty callback timing')
    phases = {'entry': Counter(), 'leave': Counter()}
    ticks = edges = 0
    for row in timing['rows']:
        require(type(row['edges']) is int and row['edges'] > 0 and type(row['ticks']) is int
                and row['ticks'] >= 0, 'invalid timing row')
        # Both factory overloads have the same production method name.
        phases[row['phase']][names[row['hook']]] += row['edges']
        ticks += row['ticks']
        edges += row['edges']
    for phase, observed in phases.items():
        require(observed == Counter(counts), f'callback timing mismatch at {phase}')
    expect(timing, total_ticks=ticks)
    expect(report, edges=edges)


def verify_round_routes(path, mix, scatter=0, buff_pool=0, actor_pool=0):
    """Check the serialized callback recipe independently of the JS generator."""
    names = ('apply', 'output', 'unit', 'buff', 'assign', 'calculate', 'no_event',
             'internal', 'final', 'factory', 'factory', 'hp', 'dirty', 'born', 'recycle', 'layer',
             'skill_start', 'skill_finish', 'skill_success', 'skill_cast')
    routes = json.loads(path.read_bytes())['routes']
    require(len(routes) == mix['apply'], 'incomplete load cycle')
    # Lower-frequency callbacks can have a zero quota in the opening hit.
    totals = {edge: Counter(dict.fromkeys(mix, 0)) for edge in ('entry', 'leave')}
    modifiers, buffs, attacks = [], [], []
    sources, targets, skill_addresses = [], [], {}
    for cycle, route in enumerate(routes, 1):
        for step in route:
            totals[step['edge']][names[step['hook']]] += 1
        for edge, counts in totals.items():
            require(counts == round_counts(mix, cycle), f'unexpected round {edge} counts at hit {cycle}')
        if mix.get('recycle'):
            life = {'born', 'layer', 'recycle'}
            receiver, = [s['args'][0] for s in route if names[s['hook']] == 'apply' and s['edge'] == 'entry']
            i = 0
            while i < len(route) and names[route[i]['hook']] in life:
                step = route[i]
                require(step['edge'] == 'entry' and step['args'] == [receiver] and i + 1 < len(route)
                        and route[i+1]['hook'] == step['hook'] and route[i+1]['edge'] == 'leave',
                        'lifecycle must be an independent pair on the owned target')
                i += 2
            require(not any(names[s['hook']] in life for s in route[i:]), 'nested lifecycle control')
            if mix.get('skill_start'):
                # The final calculation in each route leads to this hit.
                actor = next(s['args'][1] for s in reversed(route)
                             if names[s['hook']] == 'calculate' and s['edge'] == 'entry')
                for method in skill_order(mix, cycle):
                    opening, closing = route[i:i + 2]
                    require(names[opening['hook']] == method and opening['edge'] == 'entry'
                            and opening['hook'] == closing['hook'] and closing['edge'] == 'leave',
                            'invalid skill pair or order')
                    if method == 'skill_cast':
                        slot = actor_slot(cycle, mix, actor_pool)
                        skill_address = skill_addresses.setdefault(slot, opening['args'][0])
                        require(len(set(skill_addresses.values())) == len(skill_addresses), 'shared skill owner')
                        require(skill_address not in ('0x0', actor, receiver)
                                and opening['args'] == [skill_address, '0x0', '0x0'], 'unexpected skill object')
                    else:
                        require(opening['args'] == [actor], 'unexpected skill actor')
                    i += 2
                require(not any(names[s['hook']] in SKILL_METHODS for s in route[i:]), 'nested skill control')
        if scatter:
            entries = [s for s in route if s['edge'] == 'entry']
            modifier, = [s['args'][1] for s in entries if names[s['hook']] == 'apply']
            modifiers.append(modifier)
            if actor_pool:
                target, = [s['args'][0] for s in entries if names[s['hook']] == 'apply']
                source = next(s['args'][1] for s in reversed(entries) if names[s['hook']] == 'calculate')
                sources.append(source)
                targets.append(target)
                for step in entries:
                    name, args = names[step['hook']], step['args']
                    if name in ('unit', 'hp', 'dirty', 'apply'):
                        require(args[0] == target, 'different receiver in one hit')
                    if name == 'factory':
                        require(args[-4:-2] == [source, target], 'different factory pair in one hit')
                hp_writes = [int(w['address'], 16) for s in route for w in s.get('writes', ())
                             if names[s['hook']] == 'hp']
                require(hp_writes == [int(target, 16) + 0x40], 'HP write still targets an alias')
            for hook, offset in ((0, 0x48), (9, 0x88)):
                expected = int(modifier, 16) + offset
                require(any(int(w['address'], 16) == expected for s in entries if s['hook'] == hook
                            for w in s['writes']), 'modifier write still targets an alias')
            for step in entries:
                name, args = names[step['hook']], step['args']
                if name in ('buff', 'unit'):
                    require(args[1] == modifier, 'borrowed modifier changed in one hit')
                elif name == 'factory':
                    require(args[0] == modifier, 'factory stored another modifier')
                if name == 'buff':
                    buffs.append(args[0])
            attacks_in_hit = {s['args'][0] for s in entries if names[s['hook']] == 'final'}
            require(len(attacks_in_hit) == 1, 'inconsistent attack instance')
            attacks.append(next(iter(attacks_in_hit)))
    if scatter:
        all_pages = set()
        rotations = [(modifiers, scatter), (buffs, buff_pool or scatter), (attacks, scatter)]
        if actor_pool:
            rotations.extend([(sources, actor_pool), (targets, actor_pool)])
        for series, period in rotations:
            pages = [int(value, 16) >> 12 for value in series]
            require(len(set(pages[:period])) == period and pages[period:] == pages[:-period],
                    'scattered pages missing or out of order')
            require(all_pages.isdisjoint(pages), 'scattered roles share pages')
            all_pages.update(pages)


def verify_result(data, options, *, disable_buff_leaf=False):
    require(data['options'] == options, 'workload changed during replay')
    report = data['report']
    count, every = options['count'], options['pub_every']
    conflict = options.get('source_conflict')
    if conflict:
        expect(options, source_reference=True, count=3, pub_every=3, route=-1, route_count=3)
        require(not options.get('round_mix') and not options.get('worker_marks'), 'mixed source control')
    emitted = count - int(bool(conflict))
    initial = data['initial_sequence']
    counts = callback_counts(options, count)
    edges = 2 * sum(counts.values())
    last = report['first_ticket'] + edges
    mix = options.get('round_mix')
    skills = skill_tickets(mix, report['first_ticket'], count)
    require(len(skills) == sum(counts.get(key, 0) for key in SKILL_METHODS), 'wrong skill ticket count')
    empty = 2 * (counts['hp'] - count)
    if options.get('worker_marks'):
        # In this mode any eligible root leave can carry the publication.
        # Transferred HP leaves must be present in the normal replay group.
        promoted = empty - report['planned_hp_edges']
        require(0 <= promoted <= 2 * len(report['publications']), 'unexplained HP promotions')
        expect(report['work']['hp'], edges=2 * (count + counts.get('dirty', 0)) + promoted)
        empty -= promoted
        # Each hit commits at the very last edge of its route. Independently
        # check the exact published event prefix even between adjacent hits.
        ends = [report['first_ticket'] + 2 * sum(callback_counts(options, i).values())
                for i in range(1, count + 1)]
    expect(report, actual_callbacks=True, failure=0, fatal='', producer_error='',
           cycles=count, edges=edges, planned_hp_edges=empty,
           raw=last, closed=last, processed=last, published=last, sequence=initial + 2 * emitted + len(skills),
           publication_ticks=(count - 1) // every + 1, consumed_bytes=report['captured_bytes'])
    require(report['captured_bytes'] > 0, 'no queue traffic')
    if options.get('burst_rate'):
        require(report.get('burst_bytes', 0) > 0 and report.get('burst_ms', 0) > 0,
                'missing production burst measurement')
    if options.get('runtime_timing'):
        require(bool(report['draws']), 'no production callback draws')
        if report['work'] is not None:
            work = report['work']
            groups = ('empty_hp', 'hp', 'paired_buff', 'other_buff', 'apply', 'unit', 'other')
            require(work['version'] == 1 and sum(work[k]['edges'] for k in groups) == edges,
                    'dispatch counters failed to partition processed records')
            require(work['paired_buff']['edges'] == report['buff_leaf_pairs'] * 2 and
                    work['empty_hp']['edges'] == report['planned_hp_edges'], 'replay group disagreement')
            require(all(0 <= r['snapshot_ticks'] <= r['ticks'] and 0 <= r['snapshots'] <= r['draws']
                        for r in report['draws']), 'invalid snapshot timing')
    require(('callback_timing' in report) == options['measure_callbacks'], 'timing mode mismatch')
    if options['measure_callbacks']:
        verify_timing(report, counts)
    verify_ticks(report, options)
    verify_callback_state(data, counts, disable_buff_leaf)
    if options['pause_ms']:
        require(report['pause_observed'] and report['catchup_ms'] >= 0, 'pause and recovery not observed')
    marks = report['publications']
    skipped = report['publication_skipped_busy']
    fallback = report['final_sampling_checkpoint']
    require(0 <= skipped < report['publication_ticks'] and (not fallback or skipped > 0),
            'unexpected busy count or fallback')
    require(len(marks) + skipped == report['publication_ticks'] + int(fallback),
            'missing or duplicated publication')
    previous = 0
    observed = 0
    for mark in marks:
        cycle = mark['cycle']
        require(previous < cycle <= count and (cycle == count or cycle % every == 0),
                'publication outside scheduled root')
        if options.get('worker_marks'):
            # cycle is a wall-clock deadline. Validate the actual asynchronous
            # cut, allowing independent sampling between two roots of one hit.
            require(type(mark['independent']) is bool and 0 <= mark['retries'] < 64, 'bad worker receipt')
            require(0 <= mark['cold_attempts'] <= mark['attempts'], 'bad sampling counters')
            require(report['first_ticket'] < mark['ticket'] <= last and initial <= mark['sequence'] <= report['sequence'],
                    'publication outside submitted range')
            expect(mark, sequence=initial + 2 * bisect_right(ends, mark['ticket'])
                   + bisect_right(skills, mark['ticket']))
        else:
            prefix = 2 * sum(callback_counts(options, cycle).values())
            ticket = report['first_ticket'] + prefix
            expect(mark, ticket=ticket, sequence=initial + 2 * (emitted if conflict else cycle)
                   + bisect_right(skills, ticket))
        require(observed <= mark['requested_ms'] <= mark['observed_ms'] <= report['elapsed_ms'],
                'overlapping or unordered publications')
        previous, observed = cycle, mark['observed_ms']
    require(previous == count and marks[0]['cycle'] == every, 'opening or closing publication missing')
    if options.get('worker_marks'):
        expect(marks[-1], ticket=last, sequence=initial + 2 * count + len(skills))
        every_cold = options.get('cold_every', 0)
        require(len(set(m['journal_token'] for m in marks)) == len(marks), 'reused publication token')
        for i, m in enumerate(marks, 1):
            expect(m, forced_cold=bool(every_cold and i % every_cold == 0))
        if every_cold:
            require(any(m['forced_cold'] and m['cold_attempts'] for m in marks), 'no cold attempt')
        require(all(a['ticket'] <= b['ticket'] and a['sequence'] <= b['sequence']
                    for a, b in zip(marks, marks[1:])), 'worker prefix moved backwards')
    if options['deliver']:
        expect(report['delivery'], through=report['sequence'], acks=len(marks))
        watermark = [0] + [m['sequence'] for m in marks]
        expected_pages = sum((b - a + 511) // 512 for a, b in zip(watermark, watermark[1:]))
        if not options.get('worker_marks'):
            require(report['delivery']['pages'] >= len(marks), 'missing publication pages')
        require(report['delivery']['pages'] >= expected_pages, 'delivery pages missing')
        for index, mark in enumerate(marks):
            end = marks[index + 1]['requested_ms'] if index + 1 < len(marks) else report['elapsed_ms']
            require(mark['observed_ms'] <= mark['ack_ms'] <= end, 'out-of-order delivery ACK')
    outcome = data['outcome']
    expect(outcome, sequence=report['sequence'], active=0, fatal=None, shieldUnknown=False)
    if options.get('round_mix'):
        expect(outcome['mitigation'], formula_scopes=2*count, formula_candidates=2*count,
               factory_candidates=count, factory_emitted=0, factory_ambiguous=0,
               apply_missing_candidate=0, apply_ambiguous_candidate=0, unpaired_damage=0)
    events = outcome['events']
    require(len(events) == emitted * 2 + len(skills), 'unexpected settlement, commit or skill count')
    if conflict:
        expect(outcome['damage'], enemy_damage_unknown=True)
        reason = ('atomic HP debit lacks a frame or canonical event' if conflict == 'apply-entry'
                  else 'modifier source changed during settlement')
        expect(outcome['damage']['damage_settlement_first_issue'], sequence=initial + 2, reason=reason)
    offset = casts = 0
    for cycle in ((1, 3) if conflict else range(1, count + 1)):
        try:
            uid = 301 + 1000 * actor_slot(cycle, mix, options.get('actor_pool'))
            for method in skill_order(mix, cycle):
                casts += int(method == 'skill_cast')
                verify_skill(events[offset], method, initial + offset + 1, casts, uid)
                offset += 1
            verify_hit(events[offset], events[offset + 1], cycle, initial + offset + 1, uid,
                       capability=8 if options.get('hit_evidence') else 5)
            offset += 2
        except (IndexError, KeyError, TypeError, ValueError) as error:
            raise ValueError(f'hit {cycle}: {error}') from error
    require(offset == len(events), 'unverified events after final hit')
    return hashlib.sha256(json.dumps(events, sort_keys=True).encode()).hexdigest()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(receipt, directory):
    prior = json.loads((directory / 'receipt.json').read_text(encoding='utf-8'))
    require(prior['status'] == 'PASS', 'comparison run failed')
    require('callback_state' in prior, 'rerun the baseline with callback state checks')
    for key in ('options', 'static_tls', 'observed_pages', 'dependency_sha256',
                'owned_input_sha256', 'event_sha256', 'callback_pairs', 'callback_state'):
        require(prior[key] == receipt[key], f'comparison mismatch in {key}')
    toggle = (prior['buff_leaf']['available'] and receipt['buff_leaf']['available']
              and prior['buff_leaf']['enabled'] != receipt['buff_leaf']['enabled'])
    if toggle:
        for key in ('binary_sha256', 'script_without_toggle_sha256'):
            require(prior[key] == receipt[key], f'Buff toggle changed {key}')
        enabled = prior if prior['buff_leaf']['enabled'] else receipt
        require(enabled['report']['buff_leaf_pairs'] > 0, 'comparison did not exercise Buff pairing')
    return dict(directory=str(directory.resolve()), same_owned_input=True, same_events=True,
                same_callback_state=True, buff_leaf_toggle=toggle,
                same_script=prior['script_sha256'] == receipt['script_sha256'])


def run(args, options):
    binary = args.binary.resolve()
    build_path = binary.parent / 'build-receipt.json'
    build = json.loads(build_path.read_text(encoding='utf-8'))
    require(build['returncode'] == 0 and build['binary_sha256'] == sha(binary), 'unverified build')
    fixture = ROOT / 'tests/capture_demand_engine.cpp'
    require(any(Path(k).name == fixture.name and v == sha(fixture)
                for k, v in build['source_sha256'].items()), 'rebuild with current callback driver')
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    script, owned = out / 'mixed.js', out / 'owned-input.json'
    script.write_text(damage_bundle(args.source_root.resolve(), options,
                                    disable_buff_leaf=args.disable_buff_leaf), encoding='utf-8')
    source = script.read_bytes()
    toggle = DISABLE_BUFF_LEAF.encode()
    require(source.count(toggle) == int(args.disable_buff_leaf), 'ambiguous Buff toggle')
    command = [str(binary), str(script), str(owned)]
    if args.queue_mib:
        command.append(str(args.queue_mib))
    receipt = dict(kind='owned_atomic_buff_pressure', status='FAILED', options=options,
                   command=command, source_root=str(args.source_root.resolve()),
                   binary_sha256=build['binary_sha256'], build_receipt_sha256=sha(build_path),
                   static_tls=build['static_tls'], observed_pages=build['observed_pages'],
                   dependency_sha256=build['dependency_sha256'], script_sha256=sha(script),
                   script_without_toggle_sha256=hashlib.sha256(source.replace(toggle, b'')).hexdigest(),
                   callback_pairs=callback_counts(options, options['count']),
                   tool_sha256={p.name: sha(p) for p in (Path(__file__), fixture,
                               ROOT / 'tests/capture_demand_engine_bundle.py')})
    stdout, stderr = out / 'stdout.log', out / 'stderr.log'
    try:
        with stdout.open('wb') as output, stderr.open('wb') as errors:
            result = subprocess.run(command, cwd=ROOT, timeout=110, stdout=output, stderr=errors)
        receipt['returncode'] = result.returncode
        if owned.exists():
            receipt['owned_input_sha256'] = sha(owned)
        require(result.returncode == 0, stderr.read_text(encoding='utf-8', errors='replace')[-3000:])
        require(owned.is_file() and owned.stat().st_size > 0, 'missing owned input')
        if options.get('round_mix'):
            verify_round_routes(owned, options['round_mix'], options.get('scatter', 0),
                                options.get('buff_pool', 0), options.get('actor_pool', 0))
        data = json.loads(stdout.read_bytes().splitlines()[-1])
        report = receipt['report'] = data['report']
        if options.get('member_changes'):
            changes = report['member_updates']
            require(len(changes) >= 2 and all(a['revision'] < b['revision']
                                             for a, b in zip(changes, changes[1:])),
                    'member changes did not exercise multiple installations')
            if args.require_incremental:
                require(any(c['retained'] > 0 for c in changes), 'no incremental publication observed')
        receipt['buff_leaf'] = data['outcome']['buff_leaf']
        receipt['callback_state'] = data['outcome']['callback_state']
        receipt['event_sha256'] = verify_result(data, options, disable_buff_leaf=args.disable_buff_leaf)
        if args.compare:
            receipt['comparison'] = compare(receipt, args.compare)
        receipt['status'] = 'PASS'
    except Exception as error:
        receipt['error'] = str(error)
        raise
    finally:
        (out / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    summary = {key: value for key, value in report.items() if key not in ('samples', 'publications', 'callback_timing', 'logical_ticks')}
    if args.measure_callbacks:
        timing = report['callback_timing']
        summary['callback_ms'] = 1000 * timing['total_ticks'] / timing['qpc_frequency']
    print(json.dumps(dict(status='PASS', output=str(out), report=summary,
                          publication_count=len(report['publications']),
                          comparison=receipt.get('comparison'))))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--source-root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--compare', type=Path, help='require identical owned input and event digests')
    parser.add_argument('--hit-evidence', action='store_true', help='require PC per-hit evidence capability 8')
    parser.add_argument('--source-reference', action='store_true',
                        help='enable production v8/5 source getter and cached UID verification in the owned world')
    parser.add_argument('--source-conflict', choices=('apply-entry', 'apply-leave', 'unit-entry', 'unit-leave'),
                        help='invalidate only the chosen edge of the middle of three hits, then require recovery')
    parser.add_argument('--callbacks', action='store_true', help='real enter/leave callbacks (always enabled)')
    parser.add_argument('--disable-buff-leaf', action='store_true', help='remove only the prepared Buff leaf callback')
    parser.add_argument('--measure-callbacks', action='store_true', help='time each actual callback with QPC')
    parser.add_argument('--runtime-timing', action='store_true', help='also enable production timing and age sampling')
    parser.add_argument('--count', type=int, help='hits (default three seconds at the profile rate)')
    parser.add_argument('--rate', type=int, help='hits/s (default 738 or profile rate), 0 for unpaced final-only')
    parser.add_argument('--buff-pairs', type=int, help='extra Buff pairs per hit (default 13)')
    parser.add_argument('--hp-padding', type=int, help='empty HP pairs per hit (default 6)')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--control', action='store_true', help='replace all extra Buff pairs with empty HP pairs')
    group.add_argument('--r14-mix', action='store_true', help='approximate dev.37 R14-heavy callback rates')
    group.add_argument('--r15-mix', action='store_true', help='approximate dev.37 R15 early callback rates')
    group.add_argument('--dev40-peak', action='store_true',
                       help='approximate dev.40 R15 peak at 602 hits/s and 62632 empty HP roots/s')
    group.add_argument('--dev40-settled', action='store_true',
                       help='dev.40 R15 at 375 completed hits/s, keeping peak Buff and empty HP rates')
    group.add_argument('--dev41-r13', action='store_true', help='dev.41 R13 during the longest update gap')
    group.add_argument('--dev43-r14', action='store_true', help='dev.43 R14 sustained main engagement')
    group.add_argument('--dev43-r15', action='store_true', help='dev.43 R15 five-second peak')
    parser.add_argument('--pub-every', type=int, help='request publication every N hits (default final only)')
    parser.add_argument('--worker-marks', action='store_true',
                        help='use the production fresh mark loop at paced deadlines and verify delivery')
    parser.add_argument('--cold-every', type=int, default=0,
                        help='require cold recovery on every Nth worker request in the owned world')
    parser.add_argument('--skill-pressure', action='store_true',
                        help='include real owned skill events before damage in the lifecycle workload')
    parser.add_argument('--lifecycle-pressure', action='store_true',
                        help='cost of already-born and idle lifecycle edges at dev.43 R14/15 rates')
    parser.add_argument('--member-changes', action='store_true',
                        help='alternate one unrelated member twice per owned second during worker marks')
    parser.add_argument('--require-incremental', action='store_true',
                        help='fail unless the member workload actually reuses a block')
    parser.add_argument('--pause-ms', type=int, default=0)
    parser.add_argument('--scatter', type=int, default=0, metavar='N',
                        help='rotate N owned Buff, Modifier and attack objects on separate pages')
    parser.add_argument('--buff-pool', type=int, metavar='N',
                        help='rotate more Buff objects independently of the attack pool')
    parser.add_argument('--actor-pool', type=int, metavar='N',
                        help='rotate N owned source/target pairs with distinct instance IDs')
    parser.add_argument('--tick-hits', type=Path,
                        help='JSON array of hits per evenly spaced logical tick, including zeros (owned driver only)')
    parser.add_argument('--burst-rate', type=int, default=0, help='temporarily raise the hit rate at --pause-at-ms')
    parser.add_argument('--burst-ms', type=int, default=0, help='length of the faster producer interval')
    parser.add_argument('--deliver', action='store_true', help='read and ACK each complete publication through the real journal')
    parser.add_argument('--release-recipe', action='store_true',
                        help='release the duplicate JS recipe after copying the native input, before timing')
    parser.add_argument('--shared-store', action='store_true',
                        help='share the production event store identity with the page-sizing journal')
    parser.add_argument('--wire-receipts', action='store_true',
                        help='retain serialized pages for post-run checks instead of decoded consumer objects')
    parser.add_argument('--queue-mib', type=int, default=1024,
                        help='production elastic queue and 256 KiB VM stack, or 0 for legacy test capacity')
    parser.add_argument('--pause-at-ms', type=int, default=1000)
    args = parser.parse_args()
    mix = (R14_MIX if args.r14_mix else R15_MIX if args.r15_mix else
           DEV40_PEAK if args.dev40_peak else DEV40_SETTLED if args.dev40_settled else
           DEV41_R13 if args.dev41_r13 else DEV43_R14 if args.dev43_r14 else
           DEV43_R15 if args.dev43_r15 else None)
    if args.lifecycle_pressure:
        if not args.source_reference or not (args.dev43_r14 or args.dev43_r15):
            parser.error('lifecycle pressure needs dev43-r14/r15 with source references')
        # dev.43 G93 and G99 full segment, mean draws of both phases.
        # This extends the producer recipe, not a model of enemy turnover.
        born, recycle = (61, 86) if args.dev43_r14 else (82, 97)
        mix = dict(mix, born=born, recycle=recycle, layer=10)
    if args.skill_pressure:
        if not args.lifecycle_pressure:
            parser.error('skill pressure also needs --lifecycle-pressure')
        # Rounded means of sampled entries and returns. A synthetic schedule
        # on one owner, not evidence of the actual game order or concurrency.
        rates = (12, 10, 16, 8) if args.dev43_r14 else (7, 4, 8, 10)
        mix = dict(mix, **dict(zip(SKILL_METHODS, rates, strict=True)))
    if mix and (args.buff_pairs is not None or args.hp_padding is not None):
        parser.error('a round profile schedules its own Buff and HP pairs')
    if args.source_conflict:
        if (not args.source_reference or mix or args.count not in (None, 3)
                or args.pub_every not in (None, 3) or args.pause_ms):
            parser.error('source conflict requires --source-reference and three plain hits with one publication')
        args.count = 3
    if args.count is None:
        args.count = 3 * mix['apply'] if mix else 2214
    if args.rate is None:
        args.rate = mix['apply'] if mix else 738
    if args.buff_pairs is None:
        args.buff_pairs = 0 if mix else 13
    if args.hp_padding is None:
        args.hp_padding = 0 if mix else 6
    if args.pub_every is None:
        args.pub_every = args.count
    if not (1 <= args.pub_every <= args.count <= 1_000_000 and 0 <= args.rate <= 30000):
        parser.error('need 1 <= pub-every <= count <= 1000000 and 0 <= rate <= 30000')
    if not args.rate and args.pub_every < args.count:
        parser.error('periodic publication needs paced input')
    if not (0 <= args.pause_ms <= 7000 and args.pause_at_ms >= 0):
        parser.error('pause must start at or after zero and last at most 7000 ms')
    if args.queue_mib and not 512 <= args.queue_mib <= 2048:
        parser.error('queue-mib must be 0 or within 512..2048')
    if not (0 <= args.buff_pairs <= 100 and 0 <= args.hp_padding <= 100):
        parser.error('Buff and HP padding must each be in 0..100')
    if args.control:
        args.hp_padding += args.buff_pairs
        args.buff_pairs = 0
        if args.hp_padding > 100:
            parser.error('control exceeds 100 empty HP pairs')
    options = dict(count=args.count, rate=args.rate, pub_every=args.pub_every, route=0,
                   callbacks=True, measure_callbacks=args.measure_callbacks, queue_mib=args.queue_mib,
                   atomic_pressure=True, buff_pairs=args.buff_pairs, deliver=args.deliver,
                   hp_padding=args.hp_padding, pause_ms=args.pause_ms, pause_at_ms=args.pause_at_ms)
    if args.release_recipe:
        options.update(release_recipe=True)
    if args.shared_store:
        if not args.deliver:
            parser.error('shared store needs --deliver')
        options.update(shared_store=True)
    if args.wire_receipts:
        if not args.deliver:
            parser.error('wire receipts need --deliver')
        options.update(wire_receipts=True)
    if args.source_reference:
        options.update(source_reference=True)
    if args.hit_evidence:
        if not args.source_reference:
            parser.error('hit evidence requires --source-reference')
        options.update(hit_evidence=True)
    if args.source_conflict:
        options.update(source_conflict=args.source_conflict, route=-1, route_count=3)
    if mix:
        options.update(route=-1, route_count=mix['apply'], round_mix=mix)
    if args.scatter:
        if (not mix or not args.source_reference or not 2 <= args.scatter <= min(256, args.count, mix['apply'])
                or mix['buff'] < args.scatter):
            parser.error('scatter needs a source-reference round and 2 to 256 distinct hits and Buffs')
        options.update(scatter=args.scatter)
    if args.buff_pool is not None:
        if not args.scatter or not args.scatter < args.buff_pool <= min(2048, mix['buff']):
            parser.error('buff pool requires scatter and a larger rotation of at most 2048 Buffs per cycle')
        options.update(buff_pool=args.buff_pool)
    if args.actor_pool is not None:
        if not args.scatter or not 2 <= args.actor_pool <= min(args.scatter, 64) or args.scatter % args.actor_pool:
            parser.error('actor pool needs 2 to 64 pairs and must divide the modifier pool')
        options.update(actor_pool=args.actor_pool)
    if args.burst_rate or args.burst_ms:
        first = args.rate * args.pause_at_ms // 1000
        burst = args.burst_rate * args.burst_ms // 1000
        if (not mix or not 0 < args.rate < args.burst_rate <= 30000 or args.burst_ms <= 0
                or not 0 < first < first + burst < args.count):
            parser.error('burst must be a strictly faster, nonempty interval inside a paced round')
        options.update(burst_rate=args.burst_rate, burst_ms=args.burst_ms)
    if args.runtime_timing:
        options.update(runtime_timing=True)
    if args.worker_marks:
        if not args.deliver or not args.runtime_timing or args.pub_every >= args.count or not mix:
            parser.error('worker marks require a round profile, --runtime-timing, --deliver and periodic publication')
        options.update(worker_marks=True)
    if args.tick_hits is not None:
        if (not args.worker_marks or not args.measure_callbacks or args.burst_rate or args.burst_ms
                or args.count > 80 * args.rate):
            parser.error('tick schedule needs timed worker marks, at most 80 seconds and no burst override')
        try:
            hits = json.loads(args.tick_hits.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, RecursionError) as exc:
            parser.error(f'cannot read tick schedule: {exc}')
        if (type(hits) is not list or not 1 <= len(hits) <= 4096
                or any(type(x) is not int or not 0 <= x <= args.count for x in hits)
                or sum(hits) != args.count):
            parser.error('need 1..4096 nonnegative integer tick counts summing to --count')
        options.update(tick_hits=hits)
    if args.cold_every:
        if not args.worker_marks or not 1 <= args.cold_every <= args.count:
            parser.error('cold schedule requires --worker-marks and a positive period within the run')
        options.update(cold_every=args.cold_every)
    if args.require_incremental and not args.member_changes:
        parser.error('incremental verification needs --member-changes')
    if args.member_changes:
        if not args.worker_marks or args.count < 2 * mix['apply'] or args.rate != mix['apply']:
            parser.error('member changes need two or more full paced seconds with worker marks')
        options.update(member_changes=True)
    run(args, options)


if __name__ == '__main__':
    main()
