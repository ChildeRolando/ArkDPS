"""The archive's optional native comparison has no authority over C8 payments."""
from copy import deepcopy
import json
from pathlib import Path
from runpy import run_path

import pytest

from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import INTERVAL_CID, terminal_history_roundtrip
from test_terminal_counters import bound, packet, row


api = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))


@pytest.fixture(scope='module')
def evidence(tmp_path_factory):
    sample = node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
console.log(JSON.stringify(run({actor:'named'})));
""")
    path = tmp_path_factory.mktemp('native-compare')
    terminal_history_roundtrip(sample, path, capability=8)
    saved = json.loads(next(path.glob('*.json')).read_bytes())
    meta = saved['metadata']
    point = meta['event_source_final_watermark']
    host, stamp, _, _ = bound()
    # A Destroy packet is allowed to be fresher than the cached sample.
    saved['last_sample'].update(host)
    point.update(stamp, sequence=len(sample['events']))
    point['terminal_counter_snapshot'] = packet(point, [row(INTERVAL_CID)])
    meta.update(final_counter_status='verified_at_final_watermark',
                native_counter_watermark=deepcopy(point), terminal_counter_source='BattleController.Destroy.leave')
    ledger = api['LedgerAudit']()
    ledger.add(dict(sample['batch'], after=0, through=point['sequence'], sequence=point['sequence'],
                    **{key: point[key] for key in api['IDENTITY']}))
    return ledger, saved


def test_native_evidence_uses_its_own_domain_and_leaves_ledger_unchanged(evidence):
    ledger, saved = evidence
    original = deepcopy(saved)
    compared = api['compare_history'](ledger, saved)
    assert saved == original
    assert compared['native_counters']['by_source'][INTERVAL_CID] == dict(native_damage=55, ledger_hp=25)
    assert compared['native_counters']['global_total'] == 55
    assert compared['assigned']['hp'] == 25 and not compared['assigned_minus_original']
    assert 'native_counter_issue' not in compared


@pytest.mark.parametrize('defect', [
    'typed', 'duplicate', 'packet_stage', 'packet_pid', 'packet_sequence', 'mirror',
    'source', 'mirror_cid', 'mirror_clock', 'mirror_deleted', 'bad_platform', 'opposite_stage',
    'packet_deleted', 'rows_deleted', 'missing_sample', 'different_global', 'contradictory_error',
])
def test_malformed_terminal_claim_only_withdraws_counter_comparison(evidence, defect):
    ledger, saved = evidence
    baseline = api['compare_history'](ledger, saved)
    altered = deepcopy(saved)
    meta = altered['metadata']
    packet_ = meta['event_source_final_watermark']['terminal_counter_snapshot']
    mirror = meta['native_counter_watermark']
    if defect == 'typed':
        packet_['rows'][0]['damage'] += 7000
    elif defect == 'duplicate':
        packet_['rows'].append(deepcopy(packet_['rows'][0]))
    elif defect == 'packet_stage':
        packet_['native_stage_id'] = 'another-stage'
    elif defect == 'packet_pid':
        packet_['native_process_pid'] += 1
    elif defect == 'packet_sequence':
        packet_['sequence'] -= 1
    elif defect == 'mirror':
        mirror['terminal_counter_snapshot']['global_total'] += 1
    elif defect == 'source':
        meta['terminal_counter_source'] = 'from_statistics'
    elif defect == 'mirror_cid':
        mirror['terminal_counter_snapshot']['rows'][0]['id'] = 'different'
    elif defect == 'mirror_clock':
        mirror['frame'] = float(mirror['frame'])
    elif defect == 'mirror_deleted':
        meta.pop('native_counter_watermark')
    elif defect == 'bad_platform':
        altered['last_sample']['battle_metadata']['platform'] = 'android'
    elif defect == 'opposite_stage':
        altered['last_sample']['battle_metadata']['stage_id'] = 'another-stage'
    elif defect == 'packet_deleted':
        del meta['event_source_final_watermark']['terminal_counter_snapshot']
    elif defect == 'rows_deleted':
        del packet_['rows']
    elif defect == 'missing_sample':
        altered['last_sample'].pop('battle_metadata')
    elif defect == 'different_global':
        packet_['global_total'] = 7000
    elif defect == 'contradictory_error':
        meta['terminal_counter_error'] = 'previously rejected'
    if defect in ('typed', 'duplicate', 'packet_stage', 'packet_pid', 'packet_sequence', 'rows_deleted'):
        mirror['terminal_counter_snapshot'] = deepcopy(packet_)
    compared = api['compare_history'](ledger, altered)
    assert compared['native_counters'] is None and compared['native_counter_issue']
    assert {k:v for k,v in compared.items() if k != 'native_counter_issue'} == dict(baseline, native_counters=None)
    assert compared['assigned']['hp'] == 25 and compared['final_ack']
    result = dict(totals={'hits':1}, diagnostic_totals={'orphan_targets':0}, issues={})
    assert api['totals_reconciled'](dict(result, history=baseline))
    assert not api['totals_reconciled'](dict(result, history=compared))
    # The two counter packets alone provide no product replay.
    assert not api['reconciled'](dict(result, history=baseline))
    assert not api['reconciled'](dict(result, history=compared))


@pytest.mark.parametrize('mode', ['no_claim', 'unknown', 'missing_optional_snapshot'])
def test_no_certificate_does_not_create_counter_authority_or_demand_a_backfill(evidence, mode):
    ledger, saved = evidence
    record = deepcopy(saved)
    meta = record['metadata']
    if mode == 'unknown':
        meta['final_counter_status'] = 'unknown'
    else:
        meta.pop('terminal_counter_source')
        del meta['event_source_final_watermark']['terminal_counter_snapshot']
        del meta['native_counter_watermark']['terminal_counter_snapshot']
        if mode == 'no_claim':
            meta.pop('native_counter_watermark')
            meta.pop('final_counter_status')
    seen = api['compare_history'](ledger, record)
    assert seen['native_counters'] is None and 'native_counter_issue' not in seen
    assert seen['assigned']['hp'] == 25 and seen['final_ack']


@pytest.mark.parametrize('defect', [
    None, 'archive_copies', 'first_mark', 'last_mark', 'raw', 'drain', 'capability',
    'missing_raw', 'no_tail', 'multiple', 'cursor', 'deleted_archive_copies',
])
def test_full_capture_compares_real_publication_including_empty_terminal_tail(evidence, defect):
    ledger, saved = deepcopy(evidence)
    expected = api['compare_history'](ledger, saved)
    fence = saved['metadata']['event_source_final_watermark']
    _, _, raw, drain = bound()
    for source in (raw, drain):
        source.update(atomic_hp_settlement_version=8, terminal_boundary=deepcopy(fence))
    drain.update(events=[], after=ledger.cursor, through=ledger.cursor)
    window = dict(sequence=ledger.cursor, terminal_tail_version=1, before=deepcopy(fence),
                  after=deepcopy(fence), terminal_boundary=deepcopy(fence), terminal_raw_mark=raw, drain=drain)
    if defect == 'archive_copies':
        # The archive is internally consistent. Only the release can expose this substitution.
        for name in ('event_source_final_watermark', 'native_counter_watermark'):
            saved['metadata'][name]['terminal_counter_snapshot']['global_total'] += 1
    elif defect == 'deleted_archive_copies':
        del saved['metadata']['terminal_counter_source']
        for name in ('event_source_final_watermark', 'native_counter_watermark'):
            del saved['metadata'][name]['terminal_counter_snapshot']
    elif defect == 'first_mark':
        window['before']['frame'] += 1
    elif defect == 'last_mark':
        window['after']['native_generation'] += 1
    elif defect == 'raw':
        raw['terminal_boundary']['terminal_counter_snapshot']['rows'][0]['id'] = 'other'
    elif defect == 'drain':
        drain['terminal_boundary']['terminal_counter_snapshot']['global_total'] += 1
    elif defect == 'capability':
        raw['atomic_hp_settlement_version'] = 7
    elif defect == 'missing_raw':
        del window['terminal_raw_mark']
    elif defect == 'cursor':
        drain['through'] -= 1
    ledger.observe_publication({'sequence': ledger.cursor})
    if defect != 'no_tail':
        ledger.observe_publication(window)
    if defect == 'multiple':
        ledger.observe_publication(window)
    assert 'events' not in ledger.counter_publication.get('drain', {})
    report = api['compare_history'](ledger, saved)
    if defect is None:
        assert report == expected
    else:
        assert report.pop('native_counter_issue')
        assert report == dict(expected, native_counters=None)
