"""Actual owned native callbacks exceed the trace budget inside one damage root."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def reports():
    script = """
const {run}=require('./tests/shield_trace_pressure_fixture');
const on=run(1000),off=run(1000,{disableTrace:true}),late=run(1,{preludeCancels:4200});
process.stdout.write(JSON.stringify({on,off,late}));
"""
    result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True,
                            encoding='utf-8', check=True, timeout=60)
    return json.loads(result.stdout)


def trace(report):
    return next(c['shield_total_trace'] for c in report['batch']['hp_context']
                if 'shield_total_trace' in c)


def test_large_native_root_retains_first_failure_selected_close_and_root_tail(reports):
    report=reports['on']; value=trace(report); edges=value['edges']
    assert value['status']=='truncated' and value['retention']=='head_failure_tail'
    assert value['selection']['reason']=='entry_nonzero'
    assert 0<len(edges)<=512 and value['bytes']<=256*1024
    assert value['omitted_edges']==edges[-1]['order']-len(edges)>3000
    assert all(left['order']<right['order']for left,right in zip(edges,edges[1:]))
    assert edges[0]['role']=='apply' and edges[0]['edge']=='entry' and edges[0]['frame_id']==1
    assert edges[-1]['role']=='apply' and edges[-1]['edge']=='leave' and edges[-1]['frame_id']==1
    assert edges[-1]['observed']['extra_bits']==str(40*2**32)
    selected=[edge for edge in edges if edge['frame_id']==2 and edge['role']=='apply']
    assert [edge['edge']for edge in selected]==['entry','leave']
    assert all(edge['observed']['extra_bits']==str(2**32)for edge in selected)
    assert report['replay']['late_live_reads']==0
    assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]


def test_retention_never_changes_any_business_event_or_shield_receipt(reports):
    on,off=reports['on'],reports['off']
    assert on['events']==off['events']
    assert not any('shield_total_trace'in c for c in off['batch']['hp_context'])
    commit=next(event for event in on['events']if event['kind']=='atomic_hp_commit')
    component=commit['proof']['atomic_hp_commit']['components'][0]
    assert component['version']==3 and component['shield_total']['amount']==40
    assert component['shield_total']['return_bits']==str(40*2**32)


def test_native_fanout_reader_stats_skill_ack_and_history_remain_exact(reports,tmp_path):
    from test_shield_native_chain import CID, ordinary, history_roundtrip
    observer,capture,records=ordinary(reports['on'])
    row=capture.sample()['rows'][CID]['settled_damage']
    assert row['known_hp_damage']==0 and row['known_shield_damage']==40
    assert row['observed_damage']==row['observed_skill_damage']==40
    assert row['observed_skill_damage_effective']==40
    assert observer.acknowledged==reports['on']['mark']['sequence']
    saved=history_roundtrip(reports['on'],tmp_path)['rows'][CID]['settled_damage']
    assert saved['known_shield_damage']==saved['observed_skill_damage_effective']==40


def test_late_failure_after_alias_capacity_keeps_raw_and_root_close_with_explicit_unknowns(reports):
    from desktop_bridge import _shadow_diagnostics
    report=reports['late'];value=trace(report);edges=value['edges']
    assert value['status']=='truncated' and value['selection']['reason']=='entry_nonzero'
    assert report['pressure_domain']=='mechanical_readonly_cancel_repetition_not_gameplay_call_graph'
    selected=[edge for edge in edges if edge['frame_id']==2 and edge['role']=='apply']
    assert [edge['edge']for edge in selected]==['entry','leave']
    assert all(edge['invocation']is None and edge['capture']=='unavailable'for edge in selected)
    assert all(edge['observed']['extra_bits']==str(2**32)for edge in selected)
    assert all(edge['observed']['target_uid']==1000 and edge['observed']['target']is None for edge in selected)
    assert edges[-1]['frame_id']==1 and edges[-1]['edge']=='leave'and edges[-1]['invocation']==1
    assert value['aliases']==4096 and value['omitted_edges']==edges[-1]['order']-len(edges)
    assert value['bytes']<=256*1024 and len(edges)<=512
    projected=_shadow_diagnostics(report['batch'],limit=100)
    assert next(row['shield_total_trace']for row in projected if'shield_total_trace'in row)==value
    assert report['replay']['late_live_reads']==0 and report['replay']['owned_read_failures']==[]
