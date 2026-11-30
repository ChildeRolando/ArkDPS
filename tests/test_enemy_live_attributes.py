"""Synthetic computed-cache observations; never attach to a game or call getters."""
from copy import deepcopy
import struct

import pytest

import collector  # Establish the vendored tools package before telemetry imports.
from enemy_telemetry import EnemyTelemetry, native_enemy_view
from native_pc import probe_native_pc_enemies as probe
from native_pc.enemy_attributes import ATTRIBUTE_SLOTS
from test_probe_native_pc_enemies import fixture, dense_fixture
from test_native_enemy_events import no_bootstrap, state
from test_enemy_lifecycle_telemetry import event

VALUES = {'max_hp': 2000., 'atk': 450., 'def': 0., 'res': -15.,
          'move_speed': 1.25, 'attack_speed': 135.}


def put_slot(mem, cache, index, value, *, initialized=1):
    key = 0x123456789abcdef0
    bits = int(value * (1 << 32)) & ((1 << 64) - 1)
    mem.put(cache + 0x20 + index * 0x28, '<QQB', key, key ^ bits, initialized)


def install_attributes(fixture):
    mem, context, p = fixture
    table, = struct.unpack('<Q', mem.read(p['entity_class'] + 0x80, 8))
    # Synthetic FieldInfo indices deliberately differ from ARM64: acquisition
    # resolves the actual field by owner/name/offset, not by a guessed index.
    mem.put(table + 20 * 32, '<QQQiI', mem.text('m_attributes'), 0, p['entity_class'], 0xb0, 0)
    attr_class = mem.klass('Attributes', 30, ((10, 'm_cachedData', 0x68),))
    p['attribute_class'] = attr_class
    p['attribute_objects'], p['caches'] = [], []
    for address in p['objects']:
        attributes, cache = mem.obj(attr_class), mem.allocate()
        mem.put(address + 0xb0, '<Q', attributes)
        mem.put(attributes + 0x68, '<Q', cache)
        mem.put(cache + 0x18, '<Q', 38)
        for name, index in ATTRIBUTE_SLOTS.items():
            put_slot(mem, cache, index, VALUES[name])
        p['attribute_objects'].append(attributes)
        p['caches'].append(cache)
    mem.reads.clear()
    return mem, context, p


def test_pc_snapshot_reads_computed_attributes_and_refreshes_without_new_identity(fixture):
    mem, context, p = install_attributes(fixture)
    first = probe.capture_enemies(mem.read, context)
    frozen = deepcopy(first)
    for row in first['enemies']['entities']:
        assert row['attributes_status'] == 'available' and row['attributes'] == VALUES
        assert row['max_hp'] == 2000 and row['max_hp_status'] == 'available'
    put_slot(mem, p['caches'][0], 7, 80)
    put_slot(mem, p['caches'][0], 1, 700)
    second = probe.capture_enemies(mem.read, context)
    assert second['enemies']['entities'][0]['attributes']['attack_speed'] == 80
    assert second['enemies']['entities'][0]['attributes']['atk'] == 700
    assert second['enemies']['entities'][0]['instance_uid'] == 101
    assert first == frozen


@pytest.mark.parametrize('fault', ['count', 'changed_cache', 'changed_words', 'short_read', 'null_cache'])
def test_attribute_failures_do_not_erase_verified_membership_or_hp(fixture, fault):
    mem, context, p = install_attributes(fixture)
    cache, attributes = p['caches'][0], p['attribute_objects'][0]
    seen = 0
    if fault == 'count':
        mem.put(cache + 0x18, '<Q', 65)
    elif fault == 'null_cache':
        mem.put(attributes + 0x68, '<Q', 0)
    elif fault in ('changed_cache', 'changed_words'):
        address = attributes + 0x68 if fault == 'changed_cache' else cache + 0x20
        def mutate(where, size):
            nonlocal seen
            if where == address:
                seen += 1
                if seen == 2:
                    mem.put(where, '<Q', 0)
        mem.on_read = mutate
    def read(address, size):
        value = mem.read(address, size)
        return value[:-1] if fault == 'short_read' and address == cache + 0x20 else value
    raw = probe.capture_enemies(read, context)
    assert raw['enemies_status'] == 'available'
    rows = raw['enemies']['entities']
    assert len(rows) == 2 and rows[0]['hp'] == 1000.5
    assert 'attributes' not in rows[0]
    assert rows[1]['attributes']['attack_speed'] == 135


@pytest.mark.parametrize('initialized', [0, 2])
def test_missing_uninitialized_slots_and_zero_max_hp_stay_unknown(fixture, initialized):
    mem, context, p = install_attributes(fixture)
    put_slot(mem, p['caches'][0], 0, 0)
    put_slot(mem, p['caches'][0], 7, 999, initialized=initialized)
    raw = probe.capture_enemies(mem.read, context)
    row = raw['enemies']['entities'][0]
    assert 'max_hp' not in row['attributes'] and 'attack_speed' not in row['attributes']
    assert row['attributes']['def'] == 0 and row['attributes']['res'] == -15
    view = native_enemy_view(raw, frame=30, game_time=1, catalog={})
    assert view['rows'][0]['hp_known'] is False and view['rows'][0]['hp_ratio'] is None
    assert view['rows'][0].get('attack_speed') is None


def test_rejected_field_metadata_cannot_be_reused_for_next_enemy(fixture):
    mem, context, p = install_attributes(fixture)
    table, = struct.unpack('<Q', mem.read(p['attribute_class'] + 0x80, 8))
    descriptor = table + 10 * 32
    def mutate(where, size):
        if where == descriptor and size == 32:
            mem.put(descriptor + 24, '<i', 0x70)
    mem.on_read = mutate
    raw = probe.capture_enemies(mem.read, context)
    assert raw['enemies_status'] == 'available'
    assert all('attributes' not in row for row in raw['enemies']['entities'])
    assert [row['hp'] for row in raw['enemies']['entities']] == [1000.5, 750.5]


@pytest.mark.parametrize('count', [32, 96])
def test_dense_attribute_work_rotates_without_raising_budgets_or_invalidating_hp(fixture, count):
    mem, context, p = dense_fixture(fixture, count)
    p['objects'] = list(struct.unpack('<' + 'Q' * count, mem.read(p['array'] + 0x20, count * 8)))
    install_attributes((mem, context, p))
    observed = set()
    for _ in range(count if count == 32 else 1):
        mem.reads.clear()
        result = probe.capture_enemies(mem.read, context)
        assert result['enemies_status'] == 'available' and result['enemies']['collection_count'] == count
        rows = result['enemies']['entities']
        assert all(row['hp_status'] == 'available' for row in rows)
        assert len(mem.reads) <= probe.MAX_READ_CALLS == 512
        assert sum(size for _, size in mem.reads) <= probe.MAX_READ_BYTES == 64 * 1024
        observed.update(row['instance_uid'] for row in rows if 'attack_speed' in row.get('attributes', {}))
        context['enemy_attribute_start'] = result['enemies']['attribute_next_start']
        if len(observed) == count:
            break
    if count == 32:
        assert observed == set(range(101, 101 + count))
    # A 96-member HP witness itself uses 498 calls. With no room for even one
    # closed attribute witness, preserving HP and unknown attributes wins;
    # rotating cannot create read budget. Never increase the original limits.


def test_one_cold_over_budget_row_does_not_block_a_cheaper_later_row(fixture, monkeypatch):
    mem, context, p = install_attributes(fixture)
    slow = mem.klass('Attributes', 512, ((450, 'm_cachedData', 0x68),))
    mem.put(p['attribute_objects'][0], '<Q', slow)
    # Reduce (never raise) the ceiling: core=122, cold slow=36, cold fast=33.
    # A 34-call optional allowance cannot close the first row but can close the
    # second. Retrying the first index forever would starve valid later work.
    monkeypatch.setattr(probe, 'MAX_READ_CALLS', 156)
    first = probe.capture_enemies(mem.read, context)
    assert first['enemies_status'] == 'available'
    assert first['enemies']['attribute_next_start'] == 1
    assert 'attributes' not in first['enemies']['entities'][0]
    context['enemy_attribute_start'] = 1
    mem.reads.clear()
    second = probe.capture_enemies(mem.read, context)
    assert second['enemies_status'] == 'available'
    assert second['enemies']['entities'][1]['attributes']['attack_speed'] == 135
    assert len(mem.reads) <= 156


def test_collector_cursor_is_part_of_optional_sample_rollback_and_scope_reset():
    from native_pc_collector import NativePcCollector
    collector = NativePcCollector(None)
    collector._enemy_attribute_cursor = 12
    collector._stage_optional(('scope', 1, 1/30))
    collector._enemy_attribute_cursor = 18
    collector._rollback_optional()
    assert collector._enemy_attribute_cursor == 12
    collector._reset_enemy_observation()
    assert collector._enemy_attribute_cursor == 0


def test_native_live_values_flow_through_reducer_preserving_entry_and_lifecycle(fixture):
    mem, context, p = install_attributes(fixture)
    from enemy_telemetry import NativeEnemyObservations
    observations = NativeEnemyObservations()
    telemetry = EnemyTelemetry(None, bootstrap=no_bootstrap)
    birth = dict(event(1, 10, 'enemy_enter', uid='101', hp_after=1000.5),
                 instance_uid='101', eid='enemy_1001_soldier',
                 enemy_entry_attributes=dict(VALUES, atk=12, attack_speed=100))
    def sample(frame):
        seed = observations.observe(probe.capture_enemies(mem.read, context),
                                    frame=frame, game_time=frame/30, catalog={})
        return telemetry.sample_native_snapshot(seed, frame=frame, game_time=frame/30,
            enemy_state=dict(state([birth], start=10), hp_mode='snapshots'))
    first = sample(10)
    saved = deepcopy(first)
    row = next(row for row in first['rows'] if row['instance_uid'] == '101')
    assert (row['atk'], row['attack_speed'], row['max_hp']) == (450, 135, 2000)
    assert row['alive'] is True and row.get('attributes_from_entry') is not True, row
    put_slot(mem, p['caches'][0], 7, 75)
    put_slot(mem, p['caches'][0], 0, 2500)
    second = sample(20)
    row = next(row for row in second['rows'] if row['instance_uid'] == '101')
    assert row['attack_speed'] == 75 and row['max_hp'] == 2500
    assert row['hp_ratio'] == 1000.5 / 2500
    assert row['phase_max_hp'] == 2500 and row['spawn_frame'] == 10
    assert row['phase_initial_max_hp'] == 2000
    put_slot(mem, p['caches'][0], 0, 1500)
    third = sample(30)
    row = next(row for row in third['rows'] if row['instance_uid'] == '101')
    assert row['max_hp'] == 1500 and row['hp_ratio'] == 1000.5 / 1500
    assert row['phase_max_hp'] == 2500 and row['phase_initial_max_hp'] == 2000
    put_slot(mem, p['caches'][0], 0, 1500, initialized=0)
    put_slot(mem, p['caches'][0], 7, 65)
    fourth = sample(40)
    row = next(row for row in fourth['rows'] if row['instance_uid'] == '101')
    assert row['max_hp'] is None and row['hp_known'] is False and row['hp_ratio'] is None
    assert row['max_hp_current_unknown'] is True and row['attack_speed'] == 65
    assert row['phase_max_hp'] == 2500 and row['phase_initial_max_hp'] == 2000
    put_slot(mem, p['caches'][0], 0, 1500)
    fifth = sample(50)
    row = next(row for row in fifth['rows'] if row['instance_uid'] == '101')
    assert row['hp_known'] is True and row['max_hp_current_unknown'] is False
    assert row['max_hp'] == 1500 and row['hp_ratio'] == 1000.5/1500
    assert second['totals']['recovered_hp'] is None
    assert first == saved


def test_verified_max_hp_event_recovers_after_failed_snapshot_without_another_snapshot():
    from test_native_enemy_events import snapshot
    telemetry = EnemyTelemetry(None, bootstrap=no_bootstrap)
    seed = snapshot(10, 100)
    seed['rows'][0].update(attributes_snapshot=True, max_hp_current_unknown=True)
    birth = event(1, 10, 'enemy_enter', uid='9', hp_after=100)
    first = telemetry.sample_native_snapshot(seed, frame=10, game_time=10/30,
        enemy_state=dict(state([birth], start=10), hp_mode='snapshots'))
    assert first['rows'][0]['max_hp_current_unknown'] is True
    changed = event(2, 20, 'enemy_hp', uid='9', hp_before=100, hp_after=60, enemy_max_hp=120)
    recovered = telemetry.sample_native_snapshot(None, frame=20, game_time=20/30,
        enemy_state=dict(state([birth, changed], start=10), hp_mode='snapshots'))
    row = recovered['rows'][0]
    assert row['hp'] == 60 and row['max_hp'] == 120 and row['hp_known'] is True, row
    assert row['max_hp_current_unknown'] is False and row['hp_ratio'] == .5


def test_mumu_snapshot_refreshes_all_attributes_with_existing_poll_cadence():
    from test_enemy_lifecycle_telemetry import Battle, enemy
    before, after = enemy('10'), enemy('10', hp=25, max_hp=180)
    before.aspd = 100
    after.atk, after.def_, after.res, after.mspd, after.aspd = 15, 20, -10, .5, 60
    battle = Battle((10, [before]), (20, [after]))
    def sample(frame):
        return battle.telemetry.sample(game_time=frame/30, frame=frame, our_damage=0,
            enemy_state=dict(start_frame=10, complete=True, hp_mode='snapshots',
                events=[event(1, 10, 'enemy_enter', hp_after=75)]))
    first = sample(10)
    assert first['rows'][0]['attack_speed'] == 100
    battle.now = 2
    second = sample(20)
    row = second['rows'][0]
    assert (row['atk'], row['def'], row['res'], row['move_speed'], row['attack_speed']) == (15, 20, -10, .5, 60)
    assert row['max_hp'] == 180 and row['hp_ratio'] == 25/180
    assert row['alive'] is True and row['spawn_frame'] == 10
    assert row['attributes_observed_frame'] == 20 and battle.polls == 2
    assert second['totals']['recovery_available'] is False


def test_native_projection_does_not_coerce_bad_optional_attributes(fixture):
    mem, context, _ = install_attributes(fixture)
    raw = probe.capture_enemies(mem.read, context)
    row = raw['enemies']['entities'][0]
    row['attributes'] = {'max_hp': 0, 'atk': True, 'def': float('inf'),
                         'res': -5, 'move_speed': None, 'attack_speed': '140'}
    projected = native_enemy_view(raw, frame=30, game_time=1, catalog={})['rows'][0]
    assert projected['hp'] == 1000.5 and projected['max_hp'] is None
    assert projected.get('atk') is None and projected.get('def') is None
    assert projected['res'] == -5 and projected.get('attack_speed') is None


def test_older_snapshot_does_not_revert_newer_attributes():
    from enemy_telemetry import EnemyTelemetry
    current = dict(lifecycle='active', alive=True, hp=50, max_hp=100, hp_known=True,
                   atk=200, attack_speed=140, state_id=1, state='移动')
    observed = dict(current, atk=100, attack_speed=70)
    row = EnemyTelemetry._with_snapshot_details(current, observed, keep_live=True, older=True)
    assert row['atk'] == 200 and row['attack_speed'] == 140
