"""Independent finite known-callee gates, using the actual owned callback path."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import pytest
from test_atomic_shield_total_integration import ordinary,resolve

ROOT=Path(__file__).resolve().parents[1]
contract=json.loads((ROOT/'tests/fixtures/atomic/shield-native-chain-metadata.json').read_bytes())['finite_closure_contract']
FAULTS=[f'nil:{key}:{row["field"]}'for key,rows in contract['required_ordinary_nil'].items()for row in rows]+[
 'nil:DoubleBufferedList:__Hotfix0_GetEnumerator','nil:DoubleBufferedList:__Hotfix0__ForwardEnumeratorOnDispose',
 'virtual:target_alive','virtual:target_root_tile','virtual:enum_current','virtual:enum_move','virtual:enum_dispose',
 'delegate:code','delegate:target','delegate:methodinfo']+[
 'missing:'+name for name in ['buff_context','container_context','controller_context','buff_owner','container_owner','buff_source','buff_uid',
 'context_begin','container_context_begin','context_set_buff','context_set_source','context_set_target','context_set_tile','target_alive','target_root_tile',
 'core_context_dispose','context_dispose','list_get_enumerator','forward_move_next','list_get_current','forward_dispose','list_forward_dispose']]+[
 'missing_once:'+name+':2'for name in ['buff_owner','buff_source','controller_context','buff_uid','forward_move_next','list_get_current','forward_dispose','list_forward_dispose']]

@pytest.fixture(scope='module')
def reports():
    # Limit each subprocess to a bounded set of independent simulations.
    # Timing out the whole matrix used to discard even the completed controls.
    code = """
    const f = require('./tests/shield_native_closure_fault_fixture');
    const names = ['control', 'control:pure', ...f.names];
    const batch = names.slice(Number(process.argv[1]), Number(process.argv[2]));
    process.stdout.write(JSON.stringify(batch.map(name => [name, f.report(name)])));
    """
    expected = ['control', 'control:pure', *FAULTS]
    batch_size = 16
    reports = {}
    for start in range(0, len(expected), batch_size):
        result = subprocess.run(['node', '-e', code, str(start), str(start + batch_size)],
                                cwd=ROOT, capture_output=True, text=True, encoding='utf8', timeout=90)
        assert result.returncode == 0, result.stderr[-5000:]
        for name, report in json.loads(result.stdout):
            assert name not in reports and report['closureFault'] == name
            reports[name] = report
    assert sorted(reports) == sorted(expected)
    return reports

def test_control_declares_real_active_source_and_target_inputs(reports):
    report=reports['control'];w=report['nativePreconditions']
    assert all((b['enabled'],b['requested'],b['forceFinished'],b['lifetimeLimited'],b['sourceCachedUid'])==(1,1,0,0,10)for b in w['buffers'])
    assert w['sourceCachedPtr']!='0x0'and w['sourceObjectUid']==w['modifierSourceCachedUid']==10
    assert w['currentState']==w['dictionaryKey']==1 and w['stateMachine']!='0x0'
    assert w['projectList']!='0x0'and w['attributes']!='0x0'and w['eventPool']!='0x0'and w['recycleMap']!='0x0'
    for generic in w['genericClasses'].values():
        assert generic['definition']==generic['imageDefinition']!=generic['constructed']
        assert generic['definitionMethods']and set(generic['definitionMethods'])=={'0x0'}
        assert generic['constructedMethods']and'0x0'not in generic['constructedMethods']
    assert w['constructedEnumRoots']['forward']==w['genericClasses']['ForwardEnumerator']['constructed']
    assert w['constructedEnumRoots']['backward']==w['genericClasses']['BackwardEnumerator']['constructed']
    assert [s['event']for s in report['snapshots']]==[10,25,1]
    assert all(w['holderUnchanged']and w['noAlias']and w['ancestorHoldersIndependent']and w['localContainerLease']['disposed']and w['originalCopyback']['completed']for w in report['feedbackWitnesses'])

@pytest.mark.parametrize('name',FAULTS)
def test_known_precopy_alternative_bodies_never_gain_total(reports,name):
    # Denial must be measured against a working, same-domain control.
    pure=name.endswith(':__Hotfix0_OnBlockDamage');expected_hp=0 if pure else 30
    _,_,control,control_hp,decision=resolve(reports['control:pure'if pure else'control'])
    assert control_hp==expected_hp and control['version']==3 and decision.shield_total_known is True
    report=reports[name]
    assert not report['replay']['owned_read_failures']and not report['replay']['projection_failures']
    hit,_,fact,hp,decision=resolve(report)
    assert hp==expected_hp and hit['source']=='char_4082_qiubai'
    assert not fact or 'shield_total'not in fact
    assert decision is None or decision.shield_total_authority is None
    observer,capture,records=ordinary(report);before=deepcopy(records)
    lane=capture.sample()['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_hp_damage']==expected_hp and lane['observed_damage']==lane['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']and records==before
