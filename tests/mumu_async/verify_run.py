"""Verify one released ARM64 fixture receipt or compare Android 12 and 15 offline."""
import argparse
import json
from pathlib import Path
import re
import subprocess

if __package__:
    from . import owned_ledger
    from .score import _expect, _integer, score
else:
    import owned_ledger
    from score import _expect, _integer, score


ARTIFACTS = ('ark-owned-armprobe.apk', 'libark_owned_probe.so', 'probe.js')
BUNDLE = 'owned_bundle.js'
DEVICE_FIELDS = {'device_c8', 'vm_ns', 'vm_thread'}
SDK = {'12.0': ('31', '32'), '15.0': ('35',)}
SUCCESSES = ('ledger', 'ledger_recovered')


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('duplicate receipt field')
    return data


def _has_device_fields(value):
    if type(value) is dict:
        return not DEVICE_FIELDS.isdisjoint(value) or any(map(_has_device_fields, value.values()))
    return type(value) is list and any(map(_has_device_fields, value))


def _same_json(actual, expected):
    # Python container equality treats True, 1 and 1.0 as interchangeable.
    if type(actual) is not type(expected):
        return False
    if type(expected) is dict:
        return actual.keys() == expected.keys() and all(_same_json(actual[k], v) for k, v in expected.items())
    if type(expected) is list:
        return len(actual) == len(expected) and all(_same_json(a, b) for a, b in zip(actual, expected))
    return actual == expected


def _admit(receipt, require_device_c8):
    _expect(receipt, released=True, error=None, cleanup_errors=[], messages=[], stderr='',
            temporary_service_file=False, hp_restored=True, hp_listeners=2)
    _expect(receipt.get('identity'), pid=_integer(receipt, 'pid', 2))
    android = receipt.get('android')
    guest = receipt.get('guest')
    if (type(android) is not str or android not in SDK or type(guest) is not dict
            or guest.get('ro.build.version.sdk') not in SDK[android]):
        raise ValueError('unsupported or inconsistent guest SDK')
    build = receipt.get('build')
    _expect(build)
    if BUNDLE not in build and (require_device_c8 or _has_device_fields(receipt)):
        raise ValueError('device C8 requires the owned_bundle.js build SHA-256')
    artifacts = ARTIFACTS + (BUNDLE,) if BUNDLE in build else ARTIFACTS
    for artifact in artifacts:
        if type(build.get(artifact)) is not str or not re.fullmatch('[0-9a-f]{64}', build[artifact]):
            raise ValueError(f'missing or invalid build SHA-256 for {artifact}')
    return {key: build[key] for key in artifacts}


def _hp_edges(receipt, name):
    data = receipt.get(name)
    _expect(data, js_edges=0, preclose=0, final_hp=73)
    producer = _integer(data, 'producer')
    if len({receipt['pid'], producer, _integer(data, 'consumer')}) != 3:
        raise ValueError('HP producer and consumer must be separate worker threads')
    for field in ('cpu_ns', 'wall_ns'):
        _integer(data, field, high=2**53 - 1)
    if BUNDLE in receipt['build']:
        if name == 'missing_checkpoint':
            _expect(data, device_c8=None, vm_thread=0, vm_ns=0)
        else:
            _expect(data, vm_thread=data['consumer'])
            _integer(data, 'vm_ns', high=2**53 - 1)
            _expect(data.get('device_c8'), ack=3, terminal_sequence=3, late_live_reads=0)
    if name == 'missing_checkpoint':
        # The failed child entry stops publication. Its three queued edges
        # are never available to a ledger, even if the scene completed.
        _expect(data, error=3, attempted=4, accepted=3, drained=3, depth=2, open=1,
                plan_reads=6, planned_bytes=144, payload_bytes=128, queue_bytes=272,
                published=0, records=[])
        return
    _expect(data, error=0, attempted=8, accepted=8, drained=8, depth=0, open=0,
            plan_reads=13, planned_bytes=296, payload_bytes=392, queue_bytes=776, published=8)
    rows = data.get('records')
    if (type(rows) is not list or len(rows) != 8 or any(type(row) is not list or len(row) <= 6
            or type(row[6]) is not int or row[6] != producer for row in rows)):
        raise ValueError(f'{name} edges do not belong to their recorded producer')
    # Only HP rows contain a thread ID. Column 6 in arithmetic rows is data.
    return [row[:6] + row[7:] for row in rows]


def _settlements(receipt):
    entries = {}
    for name in SUCCESSES:
        entry = owned_ledger.validate(receipt[name])
        _expect(entry, scope='owned_hp_offline_c8', total_hp_debit=27, final_hp=73,
                terminal_sequence=3, late_live_reads=0,
                hits=[dict(source_uid=10, sequence=2, hp=20), dict(source_uid=11, sequence=1, hp=7)])
        if BUNDLE in receipt['build']:
            data = receipt[name]
            # validate() proves the input and debit, but returns only a summary.
            # Independently match every field of the device's terminal results.
            if not _same_json(data['device_c8'], owned_ledger._replay(data['records'])):
                raise ValueError(f'{name} device C8 differs from offline replay')
            entry.update(device_ack=data['device_c8']['ack'], vm_ns=data['vm_ns'])
        entries[name] = entry
    entries['missing_checkpoint'] = {k: receipt['missing_checkpoint'][k] for k in
                                     ('error', 'attempted', 'drained', 'published')}
    return entries


def verify_run(*receipts, require_device_c8=False):
    """Validate all release receipts before running any publication or C8 replay."""
    if len(receipts) not in (1, 2):
        raise ValueError('expected one receipt or an Android 12/15 pair')
    builds = [_admit(r, require_device_c8) for r in receipts]
    if len(receipts) == 2:
        if {r['android'] for r in receipts} != set(SDK):
            raise ValueError('expected one Android 12 and one Android 15 run')
        if builds[0] != builds[1]:
            raise ValueError('APK, native library or probe build mismatch')
    hp_rows = []
    for receipt in receipts:
        _hp_edges(receipt, 'missing_checkpoint')
        rows = {name: _hp_edges(receipt, name) for name in SUCCESSES}
        if rows['ledger'] != rows['ledger_recovered']:
            raise ValueError('recovered HP edges changed')
        hp_rows.append(rows)
    scores = [score(r) for r in receipts]
    result = dict(scope='owned_arm64_fixture', build=builds[0], product_performance_measured=False,
                  timing=dict(scope='arithmetic_only', js='JS callbacks forwarding to the same native writer',
                              native='native callbacks', plain='equivalent arithmetic without callbacks'),
                  c8='device_quickjs_and_offline_replay' if BUNDLE in builds[0] else 'offline_replay_only')
    if len(receipts) == 2:
        arithmetic = [{(c['name'], c['backend']): c['result']['records'] for c in r['cases']}
                      for r in receipts]
        if arithmetic[0] != arithmetic[1] or hp_rows[0] != hp_rows[1]:
            raise ValueError('cross-version callback edges differ')
        result['comparison'] = dict(arithmetic_edges=sum(map(len, arithmetic[0].values())),
                                    hp_edges=sum(map(len, hp_rows[0].values())),
                                    excluded_hp_field='producer_thread_id')
    result['runs'] = [dict(android=r['android'], sdk=r['guest']['ro.build.version.sdk'],
                           arithmetic=s, hp=_settlements(r)) for r, s in zip(receipts, scores)]
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--require-device-c8', action='store_true', help='Reject offline-only receipts')
    cli.add_argument('receipt', type=Path)
    cli.add_argument('other', type=Path, nargs='?')
    args = cli.parse_args()
    try:
        docs = [json.loads(p.read_text(encoding='utf-8-sig'), object_pairs_hook=_unique_fields)
                for p in (args.receipt, args.other) if p]
        print(json.dumps(verify_run(*docs, require_device_c8=args.require_device_c8), indent=2))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        cli.error(str(error))
