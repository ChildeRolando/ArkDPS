"""Replay the two complete owned APK captures offline, without starting MuMu."""
from datetime import datetime
import gzip
from hashlib import sha256
import json
from pathlib import Path

from mumu_async.verify_run import _unique_fields, verify_run

FIXTURES = Path(__file__).with_name('fixtures') / 'mumu_async'
RECEIPTS = {
    'a12-worker-01': 'e1bc0250359047eb386568ae857960be34041b2c94e32b604abc321f699ed90f',
    'a15-worker-01': '1d188858da5ff47b9981d10f858f8dc89e04b53a4693f30ef3e41199d73584d0',
}


def test_recorded_arm64_edges_and_worker_receipts_match_current_c8():
    captured = []
    for name, digest in RECEIPTS.items():
        raw = gzip.decompress((FIXTURES / (name + '.json.gz')).read_bytes())
        assert sha256(raw).hexdigest() == digest
        run = json.loads(raw, object_pairs_hook=_unique_fields)
        assert run['commit'] == 'c9cb5408ed68d98e37eec784c8f923e8d2d865e0'
        assert run['guest']['ro.product.cpu.abi'] == 'x86_64'
        assert run['guest']['ro.dalvik.vm.native.bridge'] == 'libnb.so'
        steps = [datetime.fromisoformat(run['steps'][name]) for name in
                 ('launch', 'booted', 'app_ready', 'collect', 'release_begin', 'release_end')]
        assert all(a < b for a, b in zip(steps, steps[1:]))
        captured.append(run)

    result = verify_run(*captured, require_device_c8=True)
    assert result['c8'] == 'device_quickjs_and_offline_replay'
    assert result['comparison'] == dict(arithmetic_edges=7730, hp_edges=16,
                                        excluded_hp_field='producer_thread_id')
    for report in result['runs']:
        assert report['hp']['ledger']['device_ack'] == report['hp']['ledger_recovered']['device_ack'] == 3
        assert report['hp']['missing_checkpoint']['published'] == 0
        groups = report['arithmetic']['groups']
        assert groups['native']['attempted'] == groups['js']['js_edges'] == 3840
        assert groups['native']['js_edges'] == 0
