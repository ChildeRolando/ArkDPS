"""Source and packaged PC use the ledger, independent of the retired wire flag."""
from pathlib import Path

import pytest

from native_pc import native_hook_source as module
from test_native_hook_portable import portable

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'globalThis.arkdpsAtomicLedgerWire = true;\n'


@pytest.mark.parametrize('gate', [None, '0', '1'])
def test_source_checkout_always_uses_exactly_the_pc_ledger(monkeypatch, gate):
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    if gate is not None:
        monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', gate)
    assembled, source = module._native_source(ROOT)
    assert assembled.audit()['settlement_writer'] == 'ledger'
    assert PREFIX not in source and 'function settleDamage(' not in source


def test_labelled_pc_has_exactly_one_writer_in_every_wire_flag_state(monkeypatch, portable):
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    monkeypatch.delenv('ARKDPS_STUDY_NATIVE_SETTLEMENT', raising=False)
    assembled, source = module._native_source(portable['root'])
    assert assembled.audit()['settlement_writer'] == 'ledger'
    assert PREFIX not in source
    for gate in ('0', '1'):
        monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', gate)
        candidate, actual = module._native_source(portable['root'])
        assert candidate.audit()['settlement_writer'] == 'ledger'
        assert actual == source


def test_atomic_ledger_wire_does_not_change_the_frozen_environment_tuple(monkeypatch):
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    before = module._effective_native_environment()
    monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', '1')
    assert module._effective_native_environment() == before
    assert len(before) == 5 and all(type(value) is bool for value in before)
    assert module._current_native_environment(before)
    assert not module._current_native_environment(before[:-1])
    assert not module._current_native_environment(before[:-1] + (int(before[-1]),))
