"""Shadow atomic-ledger certificate: JS produces it, Python validates it flat.

The ledger proves each frame by conservation (observed HP drop equals the
accounted debits/heals/rebases). event_probe.validated_atomic_settlement is the
only crossing point; it must accept a real certificate and reject anything that
is not exactly conserved, without ever touching the settlement amount.
"""
import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from event_probe import event_processing_payload, validated_atomic_settlement

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def records():
    result = subprocess.run(['node', 'tests/event_probe_atomic_ledger_fixture.js'], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf8', timeout=60, check=True)
    return json.loads(result.stdout)


def raw_events(report):
    """Rebuild wire-shaped records: the fixture keeps certs after decoration."""
    out = []
    for key, value in report.items():
        if key == 'name' or not isinstance(value, dict):
            continue
        cert = value.get('cert')
        out.append({'kind': 'damage_settlement', 'sequence': len(out) + 1, 'amount': value['amount'],
                    'settlement_complete': value['complete'],
                    'proof': {'atomic_settlement': deepcopy(cert)}})
    return out


@pytest.fixture(scope='module')
def sample(records):
    return raw_events(records['three_level_tree'])


def test_real_certificates_flatten_to_flat_facts(sample):
    payloads = [event_processing_payload(record) for record in sample]
    assert all(isinstance(p.get('atomic_settlement'), dict) for p in payloads)
    cert = payloads[0]['atomic_settlement']
    assert cert['verified'] is True and cert['root'] in (True, False)
    # The amount is untouched by the certificate reader.
    assert all(p['amount'] == record['amount'] for p, record in zip(payloads, sample))


def test_unverified_certificate_is_dropped(sample):
    record = deepcopy(sample[0])
    record['proof']['atomic_settlement']['verified'] = False
    assert validated_atomic_settlement(record, 'damage_settlement') is None
    assert 'atomic_settlement' not in event_processing_payload(record)


def test_broken_conservation_is_dropped(sample):
    record = deepcopy(sample[0])
    record['proof']['atomic_settlement']['ledger']['observed_hp_drop'] += 1
    assert validated_atomic_settlement(record, 'damage_settlement') is None


def test_overflowed_transaction_is_dropped(sample):
    record = deepcopy(sample[0])
    record['proof']['atomic_settlement']['ledger']['overflowed'] = True
    assert validated_atomic_settlement(record, 'damage_settlement') is None


def test_unknown_field_and_bad_types_are_dropped(sample):
    record = deepcopy(sample[0])
    record['proof']['atomic_settlement']['surprise'] = 1
    assert validated_atomic_settlement(record, 'damage_settlement') is None
    record = deepcopy(sample[0])
    record['proof']['atomic_settlement']['effective_hp_loss'] = '3'
    assert validated_atomic_settlement(record, 'damage_settlement') is None


def test_certificate_only_applies_to_settlements(sample):
    record = deepcopy(sample[0])
    assert validated_atomic_settlement(record, 'damage') is None
    assert validated_atomic_settlement(record, 'healing') is None
