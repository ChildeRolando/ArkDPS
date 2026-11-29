"""The atomic-ledger wire gate must be opt-in and reach both producer paths."""
from pathlib import Path

from native_pc import native_hook_source as module

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'globalThis.arkdpsAtomicLedgerWire = true;\n'


def test_atomic_ledger_wire_is_off_by_default(monkeypatch):
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    assembled, source = module._native_source(ROOT, None)
    # The runtime reads the flag, but nothing injects the opt-in prefix.
    assert not source.startswith(PREFIX)


def test_atomic_ledger_wire_is_forwarded_into_the_native_source(monkeypatch):
    monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', '1')
    assembled, source = module._native_source(ROOT, None)
    assert source.startswith(PREFIX)
    # Only the exact opt-in value enables it.
    monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', '0')
    _, disabled = module._native_source(ROOT, None)
    assert not disabled.startswith(PREFIX)


def test_atomic_ledger_wire_does_not_change_the_frozen_environment_tuple(monkeypatch):
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE', raising=False)
    before = module._effective_native_environment()
    monkeypatch.setenv('ARKDPS_ATOMIC_LEDGER_WIRE', '1')
    assert module._effective_native_environment() == before
    assert len(before) == 3 and all(type(value) is bool for value in before)
