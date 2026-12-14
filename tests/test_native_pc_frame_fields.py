"""A single ordinary PC sample, synthetic objects only. No game or clock needed."""
import struct

import pytest

import native_pc_collector as native
from native_pc import probe_native_pc_presence as presence
from native_pc import probe_native_pc_roster as roster
from native_pc import probe_native_pc_rows as rows
from native_pc.pc_runtime_layout import LEGACY_PC_LAYOUT, PC_2801_LAYOUT
from test_probe_native_pc_presence import fixture
from test_probe_native_pc_rows import FakeCounters


def build(fixture, monkeypatch, *, shared=True):
    mem, ctx, p = fixture
    monkeypatch.setattr(native, 'capture_character_rows',
                        lambda *_: dict(actor_rows_status='available', actor_rows=[]))
    players = mem.obj(mem.klass('List`1'))
    player = mem.obj(mem.klass('BattlePlayerData'))
    items, tokens = mem.allocate(), mem.allocate()
    mem.put(p['battle'] + roster.PLAYER_DATA_LIST, '<Q', players)
    mem.put(players + rows.LIST_HEADER, '<Qii', items, 1, 1)
    mem.put(items + rows.ARRAY_LENGTH, '<QQ', 1, player)
    mem.put(player + 0x10, '<i4xQQ', 1, 0, tokens)
    data = p['data']
    if not shared:
        # Same data UID, different object and string. Do not join on a UID.
        data = mem.obj(p['classes']['data'])
        name = mem.string('token_other', p['classes']['string'])
        mem.put(data + 0x50, '<Q20xI32xBB', name, 42, 1, 0)
    mem.put(tokens + rows.ARRAY_LENGTH, '<QQ', 1, data)
    return mem, ctx, p, tokens


@pytest.mark.parametrize('shared', [True, False])
@pytest.mark.parametrize('fixture', [LEGACY_PC_LAYOUT, PC_2801_LAYOUT], indirect=True)
def test_guarded_join_preserves_both_tables_and_distinct_instances(fixture, monkeypatch, shared):
    mem, ctx, p, _ = build(fixture, monkeypatch, shared=shared)
    expect = {**roster.capture_roster(mem.read, ctx), **presence.capture_presence(mem.read, ctx)}
    before = len(mem.reads)
    mem.reads.clear()
    result = native._capture_fields(mem.read, ctx)
    assert expect['presence_status'] == expect['roster_status'] == 'available'
    assert {k: result[k] for k in expect} == expect
    assert len(mem.reads) < before and 'compact_presence' not in ctx
    # The membership walk has its own opening and closing reads.
    for key in ('token_key', 'host_key'):
        assert mem.reads.count((p[key], 0x14)) == 2 + int(shared)
    assert mem.reads.count((p['data'], 0xA4)) == 2 + int(shared)
    mem.put(p['data'] + 0x6C, '<I', 83)
    mem.put(p['host_key'] + 0x14, '<H', ord('z'))
    again = native._capture_fields(mem.read, ctx)
    assert all(item['data_uid'] == 83 and item['host_key'].startswith('z')
               for item in again['presence']['entities'])


@pytest.mark.parametrize('shared', [True, False])
@pytest.mark.parametrize('kind,offset', [
    ('unit', 0), ('unit', 0x18), ('unit', 0x26), ('unit', 'data'),
    ('data', 0), ('data', 0x50), ('data', 0x6C), ('data', 0x90), ('data', 0xA0),
    ('host_key', 0), ('host_key', 0x10), ('host_key', 0x14), ('token_key', 0x14),
])
def test_closing_proof_includes_every_consumed_region(fixture, monkeypatch, shared, kind, offset):
    mem, ctx, p, _ = build(fixture, monkeypatch, shared=shared)
    address = p['cameras'][0] if kind == 'unit' else p[kind]
    if offset == 'data':
        offset = ctx['pc_runtime_layout'].character_data_offset
    target = address + offset
    seen = []

    def mutate(a, n):
        if a <= target < a + n:
            seen.append((a, n))
            earlier = int(shared and kind != 'unit') + int(shared and kind == 'data' and offset >= 0x50)
            if len(seen) == 2 + earlier:
                mem.memory[target] ^= 1

    mem.on_read = mutate
    result = native._capture_fields(mem.read, ctx)
    assert result['roster_status'] == 'available'
    assert result['presence'] is None and result['presence_reason'] == 'presence_changed_during_read'


@pytest.mark.parametrize('shared', [True, False])
@pytest.mark.parametrize('field', ['class', 'data', 'text', 'instance'])
def test_transient_change_cannot_hide_between_roster_and_membership(fixture, monkeypatch, shared, field):
    mem, ctx, p, _ = build(fixture, monkeypatch, shared=shared)
    unit = p['cameras'][0]
    watch = (unit + ctx['pc_runtime_layout'].character_data_offset if field == 'instance'
             else p['battle'] + presence.BATTLE_UNIT_MANAGER)
    target = dict(instance=unit + 0x18, data=p['data'] + 0x6C,
                  text=p['token_key'] + 0x14, **{'class': p['data']})[field]
    def flip(a, n):
        if a == watch:
            mem.memory[target] ^= 1
    mem.on_read = flip
    result = native._capture_fields(mem.read, ctx)
    assert result['roster_status'] == 'available'
    assert result['presence_status'] == 'unavailable' and result['presence'] is None


def test_unrelated_monitor_bytes_are_not_evidence(fixture, monkeypatch):
    mem, ctx, p, _ = build(fixture, monkeypatch)
    def mutate(a, n):
        if a in (p['cameras'][0], p['data'], p['host_key']) and n > 8:
            mem.memory[a + 8] ^= 1
    mem.on_read = mutate
    assert native._capture_fields(mem.read, ctx)['presence_status'] == 'available'


def test_partial_roster_cannot_supply_presence_inputs(fixture, monkeypatch):
    mem, ctx, p, tokens = build(fixture, monkeypatch)
    def change(a, n):
        if (a, n) == (tokens + 0x20, 8) and mem.reads.count((a, n)) == 2:
            mem.put(a, '<Q', 0)
            mem.put(p['data'] + 0x6C, '<I', 119)
    mem.on_read = change
    result = native._capture_fields(mem.read, ctx)
    assert result['roster_reason'] == 'roster_changed_during_read'
    assert result['presence']['entities'][0]['data_uid'] == 119


@pytest.mark.parametrize('failure', ['class', 'namespace', 'short', 'error', 'budget'])
def test_invalid_inputs_never_mean_empty_presence(fixture, monkeypatch, failure):
    mem, ctx, p, _ = build(fixture, monkeypatch)
    if failure == 'class':
        mem.put(p['data'], '<Q', p['classes']['string'])
    if failure == 'namespace':
        mem.put(p['classes']['string'] + 0x18, '<Q', mem.text('Wrong'))
    if failure == 'budget':
        monkeypatch.setattr(presence, 'MAX_READ_BYTES', 300)
    def read(a, n):
        if a == p['cameras'][0]:
            if failure == 'error':
                raise native.ApiFailure('ReadProcessMemory', 299, 0)
            if failure == 'short':
                return mem.read(a, n - 1)
        return mem.read(a, n)
    out = native._capture_fields(read, ctx)
    assert out['presence_status'] == 'unavailable' and out['presence'] is None
    if failure == 'namespace':
        assert out['roster_status'] == 'available' and out['presence_reason'] == 'presence_class_identity'


@pytest.mark.parametrize('kind', ['typed', 'summary', 'list', 'container'])
def test_combining_counter_headers_preserves_all_readbacks(kind):
    mem = FakeCounters()
    address = {'typed': mem.types + 0x10, 'summary': mem.output + 0x38,
               'list': mem.actors + 0x10, 'container': mem.stats + rows.ADVANCED_STATS}[kind]
    original, visits = mem.read, []
    def changed(a, n):
        if a <= address < a + n:
            visits.append(a)
            if len(visits) == 2:
                mem.put(address, '<Q', 0)
        return original(a, n)
    mem.read = changed
    result = mem.sample()
    assert result['actor_rows'] is None and result['actor_rows_reason'] in (
        'counter_type_list_changed', 'character_counter_list_changed')
