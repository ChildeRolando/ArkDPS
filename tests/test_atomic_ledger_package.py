"""Shadow atomic-ledger test package: opt-in by manifest, bounded per-hit log.

A test install declares ``atomic_ledger_wire`` in its release manifest so the
probe and the debug-mode per-hit journal both run without any environment
variable. A source checkout with no manifest stays off unless the env opts in.
"""
import json
from pathlib import Path

import pytest

import desktop_bridge
from native_pc import internal_entry


def _install(tmp_path, manifest, name='ArkDPS'):
    install = tmp_path / name
    (install / 'metadata').mkdir(parents=True, exist_ok=True)
    (install / 'collector').mkdir(parents=True, exist_ok=True)
    (install / 'metadata' / 'release.json').write_text(json.dumps(manifest), encoding='utf-8')
    return install / 'collector'


def test_manifest_declaration_enables_without_env(tmp_path, monkeypatch):
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    collector = _install(tmp_path, {'atomic_ledger_wire': True})
    assert internal_entry.atomic_ledger_wire(collector) is True


def test_absent_declaration_stays_off(tmp_path, monkeypatch):
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    collector = _install(tmp_path, {'version': '1.0.0'})
    assert internal_entry.atomic_ledger_wire(collector) is False


def test_manifest_declaration_is_only_literal_true(tmp_path, monkeypatch):
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    for index, value in enumerate((1, 'true', False)):
        collector = _install(tmp_path, {'atomic_ledger_wire': value}, name=f'install{index}')
        assert internal_entry.atomic_ledger_wire(collector) is False


def test_env_still_opts_in_a_source_checkout(tmp_path, monkeypatch):
    root = tmp_path / 'checkout'
    root.mkdir()
    monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', '1')
    assert internal_entry.atomic_ledger_wire(root) is True
    monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', '0')
    assert internal_entry.atomic_ledger_wire(root) is False


def test_probe_source_carries_the_gate_for_a_test_install(tmp_path, monkeypatch):
    from native_pc import native_hook_source
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', '1')
    _, source = native_hook_source._native_source(root, None)
    assert source.startswith('globalThis.arkdpsAtomicLedgerWire = true;\n')
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    _, off = native_hook_source._native_source(root, None)
    assert not off.startswith('globalThis.arkdpsAtomicLedgerWire = true;\n')


def _drain(*events):
    return {'events': list(events)}


def test_per_hit_journal_keeps_flat_facts_and_certificate():
    hit = {'kind': 'damage_settlement', 'sequence': 3, 'frame': 10, 'game_time': 1.0, 'source': 'char_1',
           'amount': 42, 'target': 'enemy_a', 'target_uid': '9', 'damage_type': 1, 'real_delta': -40,
           'hp_before': 100, 'hp_after': 60, 'nominal_amount': 45, 'settlement_complete': True,
           'proof': {'evidence_method': 'Entity.ApplyModifier', 'raw': 'x'},
           'atomic_settlement': {'version': 1, 'frame_id': 2, 'parent_frame_id': 0, 'verified': True,
                                 'effective_hp_loss': 40, 'effective_shield_loss': 0,
                                 'ledger': {'observed_hp_drop': 40, 'accounted_hp_drop': 40,
                                            'overflowed': False, 'pointer': '0xbad'}}}
    out = desktop_bridge._per_hit_journal('drain', _drain(hit, {'kind': 'healing', 'sequence': 4}),
                                          atomic_wire=True)
    assert len(out) == 1
    assert out[0]['amount'] == 42 and out[0]['evidence_method'] == 'Entity.ApplyModifier'
    assert out[0]['atomic_settlement']['verified'] is True
    assert out[0]['atomic_settlement']['ledger'] == {'observed_hp_drop': 40, 'accounted_hp_drop': 40,
                                                     'overflowed': False}


def test_per_hit_journal_hides_certificate_when_gate_is_off():
    hit = {'kind': 'damage_settlement', 'sequence': 1, 'amount': 5,
           'atomic_settlement': {'version': 1, 'verified': True}}
    out = desktop_bridge._per_hit_journal('drain', _drain(hit), atomic_wire=False)
    assert 'atomic_settlement' not in out[0]


def test_per_hit_journal_ignores_other_kinds_and_empty():
    assert desktop_bridge._per_hit_journal('published', _drain(), atomic_wire=True) is None
    assert desktop_bridge._per_hit_journal('drain', {'events': [{'kind': 'healing'}]},
                                           atomic_wire=True) is None
