"""Selected physical support registration cannot authorize a missing total."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def cases():
    run=subprocess.run(['node','tests/support_batch_fixture.js'],cwd=ROOT,capture_output=True,
                       text=True,encoding='utf-8',timeout=90)
    assert run.returncode==0,run.stderr[-7000:]
    return json.loads(run.stdout)


@pytest.mark.parametrize('scenario,expected',[
    ('pure','a05d36d2e28b4a2b674d644d6fc1a6cb5ba8d30782dc13a74260786cfd24c5bd'),
    ('mixed','921ddb679561851dfe6faef9e53590a96148415e0b26425ec27e4479af656f14'),
])
def test_absent_selector_preserves_the_whole_pre_batch_producer_report(cases,scenario,expected):
    report=cases['full'][scenario]
    assert report['ok']and report['result_sha256']==expected
    assert len(report['installed'])==99
    assert 'atomic_support_batch'not in report['result']['mark']


@pytest.mark.parametrize('group,count',[('base43',0),('half_a',28),('half_b',28),('capture_all',56)])
def test_real_interceptor_registry_contains_only_base_and_selected_support(cases,group,count):
    full={r['name']:r['address']for r in cases['full']['mixed']['installed']}
    universe={r['name']for r in cases['catalog']}
    base=set(full)-universe
    assert len(base)==43 and len(universe)==56
    for scenario,report in cases['batches'][group].items():
        assert report['ok'],(group,scenario,report)
        audit=report['result']['mark']['atomic_support_batch']
        selected=set(report['selection']['selected_names'])
        assert len(selected)==count
        actual={r['name']:r['address']for r in report['installed']}
        assert len(actual)==43+count
        assert set(actual)==base|selected
        assert actual=={name:full[name]for name in actual}
        assert set(report['selection']['excluded_names'])==universe-selected
        assert audit['installed_count']==count
        assert [r['name']for r in report['installed']if r['name']in universe]==report['selection']['selected_names']
        assert all(not isinstance(value,(list,dict))for value in audit.values())
        assert not any(full[name]in report['attached']for name in universe-selected)


def test_stable_halves_are_disjoint_and_cover_the_exact_frozen_universe(cases):
    left=cases['batches']['half_a']['mixed']['selection']
    right=cases['batches']['half_b']['mixed']['selection']
    assert left['universe_sha256']==right['universe_sha256']==cases['universe']
    assert left['selected_names']==[r['name']for r in cases['catalog'][:28]]
    assert right['selected_names']==[r['name']for r in cases['catalog'][28:]]
    assert set(left['selected_names']).isdisjoint(right['selected_names'])
    assert set(left['selected_names'])|set(right['selected_names'])=={r['name']for r in cases['catalog']}


@pytest.mark.parametrize('group',['base43','half_a','half_b','capture_all'])
@pytest.mark.parametrize('scenario',['pure','mixed','negative','zero_resource','no_block'])
def test_collection_only_cannot_publish_native_total_certificate_including_a_zero_without_blocks(cases,group,scenario):
    report=cases['batches'][group][scenario]
    assert report['ok']
    mark=report['result']['mark']
    assert mark['atomic_shield_total_ready']is mark['atomic_shield_chain_ready']is False
    assert mark['atomic_shield_total_reason']=='readiness_unavailable'
    assert mark['atomic_support_batch']['complete_shield_authority']is False
    assert report['capture']['status']!='verified'
    assert report['capture']['amount']is None
    commits=[e['proof']['atomic_hp_commit']for e in report['result']['events']if e['kind']=='atomic_hp_commit']
    assert commits
    assert all('shield_total'not in component for commit in commits for component in commit['components'])
    assert all(report['result']['replay']['complete'])
    assert report['result']['replay']['late_live_reads']==0
    assert report['result']['replay']['owned_read_failures']==report['result']['replay']['projection_failures']==[]


@pytest.mark.parametrize('group',['base43','half_a','half_b','capture_all'])
@pytest.mark.parametrize('scenario',['pure','mixed'])
def test_independent_hp_and_component_facts_remain_available(cases,group,scenario):
    def commits(report):
        return [e['proof']['atomic_hp_commit']for e in report['result']['events']if e['kind']=='atomic_hp_commit']
    old,new=commits(cases['full'][scenario]),commits(cases['batches'][group][scenario])
    assert len(old)==len(new)==1
    for field in ('targets','frames','intervals'):
        assert old[0][field]==new[0][field],field
    assert len(old[0]['components'])==len(new[0]['components'])
    for before,after in zip(old[0]['components'],new[0]['components']):
        for field in ('nominal','mitigation','shield_layers','terminal'):
            assert before.get(field)==after.get(field),field


def test_full_control_really_certifies_the_zero_that_partial_must_withhold(cases):
    report=cases['full']['no_block']
    assert report['ok']and report['capture']['status']=='verified'and report['capture']['amount']==0
    assert report['capture']['blocks_opened']==report['capture']['blocks_closed']==0


@pytest.mark.parametrize('fault',['nil','bool','array','number','text','undefined','wrong_version','bool_version',
    'unknown_universe','extra','missing','non_array','unknown','duplicate','reverse','sparse','array_extra','getter','symbol','too_many','diagnostics','sync_frida','missing_async'])
def test_bad_or_diagnostic_selector_fails_before_any_hook_registration(cases,fault):
    report=cases['invalid'][fault]
    assert report['ok']is False
    assert 'support batch'in report['error']
    assert report['attached']==[]
