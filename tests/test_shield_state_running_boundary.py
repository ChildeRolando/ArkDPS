"""Actual owned standard-int bool boundary through real money/ACK consumers."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import pytest
from test_atomic_shield_total_integration import ordinary,resolve

ROOT=Path(__file__).resolve().parents[1]
CONTROLS=['one','many','collision','large']
FAULTS=['missing_contains','custom_comparer','default_wrong_equality','default_wrong_hash','default_missing','wrong_key','state_id_changed',
        'derived_comparer','wrong_primitive_owner','wrong_primitive_code','wrong_method_owner','wrong_method_argc','wrong_methodinfo']
CAPTURE_FAULTS=['lazy_rgctx_missing']

@pytest.fixture(scope='module')
def reports():
    script="const f=require('./tests/shield_native_state_boundary_fixture');process.stdout.write(JSON.stringify(Object.fromEntries("+json.dumps(CONTROLS+FAULTS+CAPTURE_FAULTS)+".map(n=>[n,f.report(n)]))));"
    run=subprocess.run(['node','-e',script],cwd=ROOT,capture_output=True,text=True,encoding='utf8',timeout=45)
    assert run.returncode==0,run.stderr[-6000:]
    return json.loads(run.stdout)

def check_transport(report):
    assert report['replay']['late_live_reads']==0
    assert not report['replay']['owned_read_failures']and not report['replay']['projection_failures']

@pytest.mark.parametrize('name,count,buckets',[('one',1,1),('many',257,257),('collision',600,1),('large',2000,2000)])
def test_standard_int_observed_bool_has_no_one_key_or_chain_length_money_limit(reports,name,count,buckets):
    report=reports[name];check_transport(report)
    assert report['nativePreconditions']['runningStateDomain']['stateCount']==count
    assert report['nativePreconditions']['runningStateDomain']['bucketCount']==buckets
    _,_,fact,hp,decision=resolve(report)
    assert fact['version']==3 and hp==30 and decision.shield_total_known is True
    assert decision.shield==10 and decision.shield_total_authority=='modifier_extra_data'
    observer,capture,records=ordinary(report);before=deepcopy(records)
    lane=capture.sample()['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_hp_damage']==30 and lane['known_shield_damage']==10
    assert lane['observed_damage']==lane['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']and records==before

@pytest.mark.parametrize('name',FAULTS)
def test_missing_or_nonstandard_bool_provenance_never_mints_shield_total(reports,name):
    _,_,control,hp,decision=resolve(reports['many'])
    assert control['version']==3 and hp==30 and decision.shield_total_known is True
    report=reports[name];check_transport(report)
    _,_,fact,hp,decision=resolve(report)
    assert hp==30 and (not fact or'shield_total'not in fact)
    assert decision is None or decision.shield_total_authority is None
    observer,capture,records=ordinary(report);before=deepcopy(records)
    lane=capture.sample()['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_hp_damage']==30 and lane['observed_damage']==lane['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']and records==before


def test_uncaptured_lazy_state_metadata_withdraws_total_without_poisoning_known_money(reports):
    _,_,control,hp,decision=resolve(reports['many'])
    assert control['version']==3 and hp==30 and decision.shield_total_known is True
    report=reports['lazy_rgctx_missing']
    assert report['replay']['late_live_reads']==0 and not report['replay']['owned_read_failures']
    # These are intentional missing owned bytes, not a normal complete capture.
    failures=report['replay']['projection_failures']
    assert failures and all(row['name']=='support.state_default'for row in failures)
    _,_,fact,hp,decision=resolve(report)
    assert hp==30 and (not fact or'shield_total'not in fact)
    assert decision is None or decision.shield_total_authority is None
    observer,capture,records=ordinary(report);before=deepcopy(records)
    lane=capture.sample()['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_hp_damage']==30 and lane['observed_damage']==lane['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']and records==before
