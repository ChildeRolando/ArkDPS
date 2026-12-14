"""Single raw-lane faults through actual producer, money readers and stop journal."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import pytest
from capture_cli import json_value
from collection_session import CollectionSession
from desktop_audit import DesktopCaptureJournal
from native_pc.native_hook_source import retained_atomic_diagnostic_tail
from test_atomic_diagnostic_tail import probe
from test_atomic_shield_total_integration import ordinary,resolve

ROOT=Path(__file__).resolve().parents[1]
LAYOUT=json.loads((ROOT/'tests/fixtures/atomic/shield-native-copy-witness-layout.json').read_bytes())
FAULTS=[('modifier_origin_value','modifier',0x88,'sp_unchanged'),
        ('snapshot_atk_scale','snapshot',0xe8,'action_seed'),('snapshot_ability','snapshot',0x18,'action_seed'),
        ('block_monitor','block_node',8,'block_node_unchanged')]

@pytest.fixture(scope='module')
def reports():
    names=['control']+[x[0]for x in FAULTS]
    code="const f=require('./tests/shield_native_failure_witness_fixture');process.stdout.write(JSON.stringify(Object.fromEntries("+json.dumps(names)+".map(n=>[n,f.report(n)]))));"
    run=subprocess.run(['node','-e',code],cwd=ROOT,capture_output=True,text=True,encoding='utf8',timeout=30)
    assert run.returncode==0,run.stderr[-6000:]
    return json.loads(run.stdout)

def test_the_same_unmodified_owned_business_control_has_verified_total(reports):
    _,_,fact,hp,decision=resolve(reports['control'])
    assert fact['version']==3 and hp==30 and decision.shield_total_known is True and decision.shield==10
    assert all('failure_witness'not in row['context']['shield_total_trace']for row in reports['control']['stopEvidence']['reply']['atomic_diagnostic_tail']['contexts'])

@pytest.mark.parametrize('name,layout,offset,check',FAULTS)
def test_one_previous_unlogged_lane_is_localizable_in_the_real_stop_journal_without_changing_money(reports,tmp_path,name,layout,offset,check):
    _,_,control,hp,decision=resolve(reports['control'])
    assert control['version']==3 and hp==30 and decision.shield_total_known is True
    report=reports[name];assert report['witnessMutation']['changed']is True
    assert report['replay']['late_live_reads']==0 and not report['replay']['owned_read_failures']and not report['replay']['projection_failures']
    _,_,fact,hp,decision=resolve(report)
    assert hp==30 and (not fact or'shield_total'not in fact)
    assert decision is None or decision.shield_total_authority is None
    observer,capture,records=ordinary(report);before=deepcopy(records)
    lane=capture.sample()['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_hp_damage']==30 and lane['observed_damage']==lane['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']and records==before

    evidence=report['stopEvidence'];tail=evidence['reply']['atomic_diagnostic_tail']
    assert evidence['before']==evidence['after']and retained_atomic_diagnostic_tail(tail)==tail
    contexts=[row['context']for row in tail['contexts']if row['context'].get('shield_total_trace',{}).get('failure_witness')]
    assert len(contexts)==1
    trace=contexts[0]['shield_total_trace'];witness=trace['failure_witness'];comparison=witness['comparison']
    assert witness['status']=='available'and witness['check']==check and comparison['layout']==layout
    assert witness['role']==('sp'if layout=='modifier'else'block'if layout=='block_node'else'action_util')
    assert witness['point']==('entry'if layout=='snapshot'else'leave')
    expected,actual=comparison['expected'],comparison['actual'];a=bytes.fromhex(expected['hex']);b=bytes.fromhex(actual['hex'])
    assert len(a)==len(b)==LAYOUT[layout]['size']
    pointers=LAYOUT[layout]['pointer_lanes'];assert len(expected['aliases'])==len(actual['aliases'])==len(pointers)
    for pointer in pointers:
        at=pointer['offset'];assert a[at:at+8]==b[at:at+8]==bytes(8)
    differences=[i for i,(left,right)in enumerate(zip(a,b))if left!=right]
    alias_differences=[i for i,(left,right)in enumerate(zip(expected['aliases'],actual['aliases']))if left!=right]
    if name in('snapshot_ability','block_monitor'):
        index=next(i for i,pointer in enumerate(pointers)if pointer['offset']==offset)
        assert differences==[]and alias_differences==[index]
        assert expected['aliases'][index]==0 and actual['aliases'][index]>0
    else:
        assert differences==[offset]and a[offset]==0 and b[offset]==1 and alias_differences==[]
    assert len(json.dumps(witness,separators=(',',':')).encode())<=8192 and trace['bytes']<=256*1024

    # The real stop transport and Session close persist the producer payload.
    # native_quiet is the bounded reply stub; no DLL shutdown is simulated.
    owner,events=probe(dict(native_quiet=True,**evidence['reply']));requests=[];request=owner._pipe.request
    def recording_request(operation,**kwargs):requests.append(operation);return request(operation,**kwargs)
    owner._pipe.request=recording_request;warnings=[]
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=warnings.append,debug_mode=True)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:True)
        session=CollectionSession(None,None,collector=SimpleNamespace(close=lambda:events.append('collector_closed')),audit=journal.write)
        session.observer=owner;session.close()
        assert session.closed and not session.cleanup_errors
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf8').splitlines()]
    retained=[row for row in rows if row.get('kind')=='atomic_diagnostic_tail']
    assert len(retained)==1 and retained[0]['data']['tail']==tail
    saved=next(row['context']['shield_total_trace']['failure_witness']for row in retained[0]['data']['tail']['contexts']if row['context'].get('shield_total_trace',{}).get('failure_witness'))
    assert saved==witness and requests==['stop']and not warnings
    assert not any(row.get('kind')in('drain','coverage_closed','published')for row in rows)
