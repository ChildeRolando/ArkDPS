"""The battle-object class mismatch must carry why it failed.

A bare reason string cannot distinguish a torn-down singleton (class word 0),
a slot taken over by a different battle, or a valid class with bad state.
These tests pin the diagnostic values that make the difference observable in
a capture, and pin that they survive the sample() -> SnapshotGap -> gap path.
"""
import json
import pytest

from capture_cli import json_value
from collection_session import CollectionSession
from desktop_audit import DesktopCaptureJournal
from event_capture import CaptureRetry
from native_pc_collector import NativePcCollector
from native_pc import probe_native_pc_battle as battle
from test_native_pc_battle_probe import FakeApi
from test_native_pc_collector import Probe


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    """Minimal bound probe: one valid BattleController in the singleton slot."""
    monkeypatch.setattr(battle.access, 'verify_build', lambda root: (
        {'known_build': True, 'source_build': battle.access.BUILD_ID},
        [('known_code', 0x1000, b'known')]))
    api = FakeApi(tmp_path)
    api.write(api.base + 0x1000, b'known')
    api.put(api.base + battle.RUNTIME_INIT_FLAGS_RVA, '<BB', 1, 0)
    api.put(api.base + battle.RUNTIME_INIT_LOCK_RVA, '<Qi', 0, 0)
    api.put(api.base + battle.RUNTIME_INIT_COUNT_RVA, '<i', 1)
    klass = api.klass('BattleController', 'Torappu.Battle', 515, battle.BATTLE_FIELDS)
    parent = api.klass('SingletonMonoBehaviour`1', 'Torappu')
    logger_class = api.klass('BattleLogger', 'Torappu.Battle', 46, battle.LOGGER_FIELDS)
    stats_class = api.klass('BattleStats', '', 44, battle.STATS_FIELDS)
    level_class = api.klass('LevelData', 'Torappu', 23, battle.LEVEL_FIELDS)
    string_class = api.klass('String', 'System')
    pause_class = api.klass('EnableStateWithKey`1', 'Torappu', 1, battle.PAUSE_FIELDS)
    key_set_class = api.klass('ListSet`1', 'Torappu', 1, battle.KEY_SET_FIELDS)
    key_list_class = api.klass('List`1', 'System.Collections.Generic', 6, battle.KEY_LIST_FIELDS)
    singleton, clock = api.allocate(), api.allocate()
    controller, native, logger, stats, level = [api.allocate() for _ in range(5)]
    api.put(api.base + battle.BATTLE_CLASS_SLOT_RVA, '<Q', klass)
    api.put(klass + battle.CLASS_PARENT, '<Q', parent)
    api.put(klass + battle.CLASS_STATICS, '<Q', clock)
    api.put(parent + battle.CLASS_STATICS, '<Q', singleton)
    api.put(singleton, '<Q', controller)
    api.put(controller, '<Q', klass)
    api.put(controller + 0x10, '<Q', native)
    api.put(controller + battle.BATTLE_LOGGER, '<Q', logger)
    api.put(controller + battle.BATTLE_LEVEL, '<Q', level)
    api.put(controller + battle.BATTLE_STATE, '<i', 2)
    api.put(controller + battle.BATTLE_SPEED, '<i', 1)
    api.put(controller + battle.BATTLE_ORIGIN_TIME_SCALE, '<f', 1)
    api.put(level, '<Q', level_class)
    stage = api.ustring('Obt/Main/level_main_01-07', string_class)
    api.put(level + battle.LEVEL_ID, '<Q', stage)
    pause, key_set, key_list = [api.allocate() for _ in range(3)]
    api.put(controller + battle.BATTLE_PAUSE, '<Q', pause)
    api.put(pause, '<Q', pause_class)
    api.put(pause + 0x10, '<Q', key_set)
    api.put(key_set, '<Q', key_set_class)
    api.put(key_set + 0x10, '<Q', key_list)
    api.put(key_list, '<Q', key_list_class)
    api.put(logger, '<Q', logger_class)
    api.put(logger + battle.LOGGER_CONTROLLER, '<Q', controller)
    api.put(logger + battle.LOGGER_STATS, '<Q', stats)
    api.put(stats, '<Q', stats_class)
    api.put(stats + battle.STATS_TOTAL_HEAL, '<ff', 50.25, -123.5)
    api.put(clock + battle.CLOCK_FRAME, '<Iq', 30, 1 << 32)
    return tmp_path, api, dict(klass=klass, parent=parent, controller=controller,
                               native=native, logger=logger, stats=stats, level=level)


def test_class_mismatch_records_actual_and_expected_class(runtime):
    root, api, p = runtime
    bogus = api.allocate()
    api.put(p['controller'], '<Q', bogus)  # object header no longer the bound class
    with battle.NativePcBattleProbe(root, api) as probe:
        report = probe.sample()
    assert report['status'] != 'sample_available'
    assert report['reason'] == 'battle_object_class_mismatch'
    diag = report['diagnostic']
    assert diag['actual_class'] == bogus
    assert diag['expected_class'] == p['klass']
    assert diag['battle'] == p['controller']
    assert diag['state'] == 2
    assert diag['native'] == p['native']
    assert diag['logger'] == p['logger']
    assert diag['level'] == p['level']


def test_class_mismatch_zero_class_is_distinguishable(runtime):
    """A zeroed header means torn-down/reused memory, not a different class."""
    root, api, p = runtime
    api.put(p['controller'], '<Q', 0)
    with battle.NativePcBattleProbe(root, api) as probe:
        report = probe.sample()
    assert report['reason'] == 'battle_object_class_mismatch'
    assert report['diagnostic']['actual_class'] == 0
    assert report['diagnostic']['expected_class'] == p['klass']


def test_class_mismatch_survives_the_detailed_desktop_journal(runtime, tmp_path):
    root, api, pointers = runtime
    actual = api.allocate()
    api.put(pointers['controller'], '<Q', actual)
    with battle.NativePcBattleProbe(root, api) as probe:
        report = probe.sample()
    collector = NativePcCollector(root, probe_factory=lambda _: Probe([report]))
    directory = tmp_path / 'captures'
    with DesktopCaptureJournal(directory, encoder=json_value, warn=pytest.fail,
                               debug_mode=True) as journal:
        session = CollectionSession(None, None, collector=collector, frida_remote='', audit=journal.write)
        try:
            session.connect()
            with pytest.raises(CaptureRetry):
                session.read()
        finally:
            session.close()
    rows = [json.loads(line) for part in directory.glob('*.jsonl')
            for line in part.read_text(encoding='utf-8').splitlines()]
    gap, = [row['data'] for row in rows if row['kind'] == 'lifecycle_observation'
            and row['data']['reason'] == 'read_unavailable']
    assert gap['read_error']['diagnostic']['actual_class'] == actual
    assert gap['read_error']['diagnostic']['expected_class'] == pointers['klass']


def test_research_failure_without_diagnostic_keeps_report_shape(runtime):
    """Ordinary failures must not gain a diagnostic key."""
    root, api, p = runtime
    api.put(p['klass'] + battle.CLASS_FIELDS, '<Q', 0)
    with battle.NativePcBattleProbe(root, api) as probe:
        report = probe.sample()
    assert report['status'] != 'sample_available'
    assert 'diagnostic' not in report


def test_require_passes_diagnostic_through():
    with pytest.raises(battle.ResearchFailure) as caught:
        battle._require(False, 'some_reason', diagnostic={'a': 1})
    assert caught.value.diagnostic == {'a': 1}
    with pytest.raises(battle.ResearchFailure) as caught:
        battle._require(False, 'some_reason')
    assert caught.value.diagnostic is None
    battle._require(True, 'ignored', diagnostic={'a': 1})
