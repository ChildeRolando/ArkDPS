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


def _shadow():
    return {'kind': 'atomic_settlement_shadow', 'version': 1, 'event_sequence': 3,
            'root_frame_id': 2, 'frame_id': 2, 'source': 'char_1', 'target_uid': '9',
            'target_instance': '0xbad', 'legacy_complete': False, 'hp_verified': True,
            'effective_hp_loss': 40,
            'ledger': {'hp_before': 100, 'hp_after': 60, 'total_hp_debit': 40,
                       'total_hp_heal': 0, 'total_maxhp_rebase': 0,
                       'observed_hp_drop': 40, 'accounted_hp_drop': 40,
                       'overflowed': False, 'hp_issue': None, 'pointer': '0xbad'}}


def test_shadow_journal_projects_pointer_free_bounded_notes():
    output = desktop_bridge._shadow_diagnostics({'hp_context': [{}, _shadow(), _shadow()]}, limit=1)
    hit, = output
    assert hit['hp_verified'] is True and hit['shield_verified'] is False
    assert hit['effective_hp_loss'] == 40 and hit['event_sequence'] == 3
    assert '0xbad' not in json.dumps(output)


def test_shadow_journal_rechecks_conservation_even_when_flag_is_true():
    hit = _shadow()
    hit['ledger']['hp_after'] = 90
    output, = desktop_bridge._shadow_diagnostics({'hp_context': [hit]}, limit=1)
    assert output['hp_verified'] is False
    assert output['ledger']['hp_issue'] == 'incomplete_diagnostic'


def test_shadow_journal_does_not_take_notes_from_canonical_events():
    assert desktop_bridge._shadow_diagnostics({'events': [_shadow()]}, limit=2) == []
    assert desktop_bridge._shadow_diagnostics({'hp_context': [_shadow()]}, limit=0) == []


def test_shadow_journal_keeps_bounded_terminal_writer_counts_without_trusting_them():
    hit = _shadow()
    hit['ledger'].update(completed_hp_writers=2, terminal_hp_writers=1)
    out, = desktop_bridge._shadow_diagnostics({'hp_context': [hit]}, limit=1)
    assert out['ledger']['completed_hp_writers'] == 2
    assert out['ledger']['terminal_hp_writers'] == 1
    assert out['hp_verified'] is True
    hit['ledger'].update(completed_hp_writers=True, terminal_hp_writers='100')
    out, = desktop_bridge._shadow_diagnostics({'hp_context': [hit]}, limit=1)
    assert 'completed_hp_writers' not in out['ledger']
    assert 'terminal_hp_writers' not in out['ledger']


@pytest.mark.parametrize('value', [True, '1', -1, 9007199254740992, float('inf'), None])
def test_fake_death_writer_count_is_optional_bounded_and_never_numeric_evidence(value):
    hit = _shadow()
    hit['ledger']['fake_death_hp_writers'] = value
    out, = desktop_bridge._shadow_diagnostics({'hp_context': [hit]}, limit=1)
    assert 'fake_death_hp_writers' not in out['ledger']
    assert out['hp_verified'] is True
