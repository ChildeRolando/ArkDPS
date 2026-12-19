import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Avoid importing the repository's tools package ahead of the vendored tools.
spec = importlib.util.spec_from_file_location("study64", ROOT/'tools/native_settlement_study.py')
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)
Q, analyze, identity = study.Q, study.analyze, study.identity


@pytest.fixture(scope='module')
def raw():
    return json.loads(subprocess.check_output(
        ['node.exe', 'tests/native_settlement_study.js', '--json'], cwd=ROOT))


@pytest.fixture
def rows(raw):
    return copy.deepcopy(raw)


def get(rows, role):
    return next(r for r in rows if r['role'] == role)


def select(result, key):
    return next(r for r in result['calls'] if r['frame_id'] == key)


def test_separation_and_no_currency_fallback(rows):
    result = analyze(rows)
    ep, = result['episodes']
    assert ep['counted_actor'] == 11
    assert ep['ep_apply'] == select(result,101)['id']
    assert ep['effects'][0]['source_empty'] and ep['effects'][0]['ability_empty']
    assert len(ep['actions']) == 1 and ep['nested_hp'][0]['observed_action'] == ep['actions'][0]['id']
    hp=select(result,100)
    assert hp['execution_bits'] == hp['log_bits'] == -30*Q
    assert hp['request_bits'] == -65*Q
    assert hp['original_uid'] == 12 and hp['source_state'] == 'empty' and hp['source_uid'] is None
    assert hp['stages'][1]['global_change'] == 'unchanged'
    assert select(result,102)['stages'][1]['global_change']=='matches_R'
    assert select(result,103)['execution_bits'] is None
    assert select(result,103)['log_bits'] is None
    assert select(result,104)['execution_bits']==0
    assert select(result,104)['source_state']=='conflict'
    assert select(result,105)['original_state']=='missing'
    assert len(result['detached_stages'])==1


def test_order_and_absence_of_c8(rows):
    ref=analyze(rows)
    for r in rows:
        r.pop('frame_id',None)
    for r in ref['calls']:
        r['frame_id']=None
    assert analyze(rows[::-1])==ref


@pytest.mark.parametrize('other', ['no_row','missing','wrong_element','two_ticks','cross_actor'])
def test_award_does_not_create_hp(rows,other):
    r=get(rows,'award')
    if other=='no_row': r['same_row']=False
    if other=='missing': r['enter']['count']=None
    if other=='wrong_element': r['element']+=1
    if other=='two_ticks': r['exit']['count']+=1
    if other=='cross_actor': r['exit']['actor'][1]+=1
    out=analyze(rows)
    assert out['episodes'][0]['counted_actor'] is None
    assert select(out,100)['execution_bits']==-30*Q


def test_counterfactual_raw_logs(rows):
    logger=get(rows,'log')
    for k in ('enter','exit'):
        logger[k]['values'][0]=str(99*Q)
        logger[k]['values'][1]='0'
    hp=select(analyze(rows),100)
    assert (hp['execution_bits'],hp['request_bits'],hp['log_bits'])==(-30*Q,-99*Q,0)


def test_source_changed_and_restored(rows):
    e=get(rows,'execute')
    for k in ('enter','exit'):
        e[k]['source']=['ok',21,1,0]
        e[k]['values'][8]=21
    e['same_apply_refs'][0]=False
    result=select(analyze(rows),100)
    assert result['source_state']=='conflict'
    assert result['original_uid']==12
    assert result['execution_bits']==-30*Q


@pytest.mark.parametrize('change', ['retire','object','request','duplicate','bad_balance'])
def test_ownership_or_balance_problem_is_local(rows,change):
    r=get(rows,'execute')
    if change=='retire': r['exit']['target']=['conflict']
    if change=='object': r['same_apply_refs'][1]=False
    if change=='request': r['same_request']=False
    if change=='bad_balance': r['exit']['balances'][1]=str(Q)
    if change=='duplicate':
        # Give the same Apply a second disjoint, complete execute scope.
        for a in rows:
            for k in ('id','end','parent','apply'):
                if a.get(k): a[k]*=10
        other=copy.deepcopy(r)
        other.update(id=r['end']+1,end=r['end']+2)
        rows.append(other)
    hp=select(analyze(rows),100)
    if change=='bad_balance':
        assert hp['stages'][0]['net_matches'] is False
        assert hp['execution_bits']==-30*Q
    else:
        assert hp['execution_bits'] is None
    assert hp['log_bits']==-30*Q


@pytest.mark.parametrize('change', ['new_effect','different_target','refresh','missing'])
def test_no_effect_assignment_by_time(rows,change):
    a=get(rows,'action')
    if change=='new_effect': get(rows,'effect')['buff']+=1
    if change=='different_target': a['exit']['target'][1]+=1
    if change=='refresh': a['exit']['buff']+=1
    if change=='missing': a['enter']=None
    r=analyze(rows)
    assert r['counts']['matched_actions']==0
    assert r['counts']['verified_break_increments']==1
    if change=='new_effect':
        ep,=r['episodes']
        assert ep['action_scopes'][0]['same_effect'] is False
        assert ep['nested_hp'][0]['action_scope']==a['id']
        assert ep['nested_hp'][0]['observed_action'] is None
        assert select(r,100)['source_state']=='empty'
    if change in ('different_target','missing'):
        assert r['counts']['direct_action_calls']==0


@pytest.mark.parametrize('problem',['duplicate','generation','wrong_parent','cross_thread','bad_amount'])
def test_reject_bad_records(rows,problem):
    if problem=='duplicate': rows.append(rows[0])
    if problem=='generation': rows[0]['g']=2
    if problem=='wrong_parent': get(rows,'log')['apply']=999
    if problem=='cross_thread': get(rows,'award')['thread']=5
    if problem=='bad_amount': get(rows,'log')['enter']['values'][1]='-00'
    with pytest.raises(ValueError): analyze(rows)


def test_active_instance_and_player():
    a=['ok',5,1,0]
    assert identity([a,['ok',5,1,1]])==['conflict']
    assert identity([a,['missing']])==['missing']
    assert identity([['empty'],['empty']])==['empty']


@pytest.fixture(scope="module")
def recorded():
    return json.loads(subprocess.check_output(
        ['node.exe', 'tests/native_settlement_study.js', '--chain', '--json'], cwd=ROOT))


def test_delayed_receipts_are_independent_of_ep_credit_and_keys(recorded):
    before = analyze(recorded)
    rows = copy.deepcopy(recorded)
    get(rows,'award')['same_row'] = False
    get(rows,'effect')['key']='all_the_same'
    for r in rows:
        for v in (r['enter'], r['exit']):
            if isinstance(v,dict):
                for k in ('effect','parent_buff','child_buff'):
                    if v.get(k):
                        v[k]['key'] = 'all_the_same'
        if r['role'] in ('execute','log','apply'):
            for v in (r['enter'], r['exit']):
                if v:
                    (v if isinstance(v,list) else v['values'])[4] = 731
    result = analyze(rows[::-1])
    assert result['counts']['verified_break_increments']==0
    assert [c['execution_bits'] for c in before['calls']]==[c['execution_bits'] for c in result['calls']]
    first, delayed, independent, again = result['effect_actions']
    assert first['break_id'] == delayed['break_id'] == again['break_id'] == get(rows,'break')['id']
    assert [v['uid'] for v in delayed['path']] == [825,767,700]
    assert independent['break_id'] is None and not independent['links']
    assert delayed['path'] == again['path']
    leaf=delayed['path'][0]
    assert [leaf['owner'][1],leaf['source'][1],leaf['ability']['owner'][1]] == [10,12,13]
    assert leaf['projectile'][1]==85 and leaf['launcher'][1]==12
    assert delayed['snapshot_source'] == ['empty']
    assert delayed['executions'][0]['original'] == ['ok',12]
    assert independent['executions'][0]['original'] == ['empty',None]
    assert [x['id'] for r in (delayed,independent,again) for x in r['executions'] if x['bound']] == [
        select(result,i)['id'] for i in (110,111,112)]


@pytest.mark.parametrize('failure', ['no_append','cached','changed','side','conflict','cycle','future','cross_thread','root_key'])
def test_registration_failure_local_to_lineage(recorded,failure):
    rows=copy.deepcopy(recorded)
    first, last=sorted((r for r in rows if r['role']=='derive'),key=lambda x:x['id'])
    if failure=='root_key':
        get(rows,'effect')['key']='another'
    elif failure=='no_append':
        last['exit']['length']=[0,0]
    elif failure=='cached':
        last['enter']['cached']+=1
    elif failure=='changed':
        last['exit']['child_buff']['key']='other'
    elif failure=='side':
        for k in ('enter','exit'):
            last[k]['child_buff']['owner'][2]+=1
    elif failure=='cross_thread':
        last['thread']+=1
    elif failure=='cycle':
        for k in ('enter','exit'):
            first[k]['parent_buff']=last[k]['child_buff']
    elif failure=='future':
        last['id']=max(r['end'] for r in rows)+1
        last['end']=last['id']+1
    else:
        extra=copy.deepcopy(last)
        for r in rows:
            for k in ('id','end','parent','apply'):
                if r.get(k) and r[k]>last['end']:
                    r[k]+=2
        extra.update(id=last['end']+1,end=last['end']+2)
        rows.append(extra)
    result=analyze(rows)
    for row in result['effect_actions'][1:]:
        assert row['break_id'] is None
        assert row['executions'][0]['bound']
    assert select(result,110)['execution_bits']==-5*Q


def test_cast_change_does_not_erase_registration_or_override_original(recorded):
    rows=copy.deepcopy(recorded)
    edge=max((r for r in rows if r['role']=='derive'),key=lambda v:v['id'])
    for k in ('enter','exit'):
        edge[k]['child_buff']['source'][1]=13
    delayed=analyze(rows)['effect_actions'][1]
    assert delayed['source_checks'][0]['consistency']=='conflict'
    assert delayed['break_id'] and delayed['executions'][0]['original']==['ok',12]


def test_different_recipient_does_not_inherit_trigger(recorded):
    rows=copy.deepcopy(recorded)
    hit=next(r for r in rows if r.get('frame_id')==110)
    for r in rows:
        if r['id']==hit['parent'] or r.get('apply')==hit['id']:
            for k in ('enter','exit'):
                r[k]['target'][3]=1
    delayed=analyze(rows)['effect_actions'][1]
    assert delayed['lineage']=='different_recipient' and delayed['break_id'] is None
    assert delayed['executions'][0]['bound']


def test_inner_registration_before_outer_and_source_changes(recorded):
    rows=copy.deepcopy(recorded)
    a,b=[r for r in rows if r['role']=='derive']
    for k in ('id','end'):
        a[k], b[k] = b[k], a[k]
    last=max((r for r in rows if r['role']=='action'),key=lambda r:r['id'])
    last['exit']['effect']['source']=['empty']
    delayed=analyze(rows)['effect_actions'][-1]
    assert delayed['break_id']==get(rows,'break')['id']
    assert delayed['path'][0]['source']==['conflict']
    assert delayed['source_checks'][0]['consistency']=='conflict'
    assert delayed['executions'][0]['original']==['ok',12]


def test_earlier_action_cannot_use_later_creation(rows):
    effect, action = get(rows,'effect'),get(rows,'action')
    start,end=effect['id'],effect['end']
    # Move the entire action out of creation, immediately before it.
    for r in rows:
        for k in ('id','end','parent','apply'):
            if r.get(k) and start < r[k] < end:
                r[k]-=1
    action['parent']=effect['parent']
    effect['id']=end-1
    result=analyze(rows)
    assert result['counts']['matched_actions']==0
    assert result['effect_actions'][0]['break_id'] is None
    assert select(result,100)['execution_bits']==-30*Q


def test_side_change_and_failed_execution_not_bound(rows):
    for k in ('enter','exit'):
        get(rows,'action')[k]['target'][2:]=[2,7]
    result=analyze(rows)
    assert result['counts']['matched_actions']==0
    assert not result['effect_actions'][0]['executions'][0]['bound']
    for k in ('enter','exit'):
        get(rows,'action')[k]['target'][2:]=[1,0]
    get(rows,'apply')['completed']=0
    assert not analyze(rows)['effect_actions'][0]['executions'][0]['bound']


def prepend_contributor(rows):
    # A different EP decrease in the same target window, before the break.
    ep = next(x for x in rows if x['role']=='apply' and x['frame_id']==101)
    stage = next(x for x in rows if x['role']=='execute' and x['apply']==ep['id'])
    first, decrease=copy.deepcopy([ep,stage])
    for a in rows:
        for k in ('id','end','parent','apply'):
            if a.get(k): a[k]+=4
    first.update(id=1,end=4,frame_id=300)
    decrease.update(id=2,end=3,apply=1,parent=1)
    for k in ('enter','exit'):
        first[k][8]=19
        decrease[k]['values'][8]=19
        decrease[k]['source'][1]=19
    rows.extend([decrease,first])
    return first, decrease


def test_two_observed_contributors_do_not_share_hp(rows):
    first, _ = prepend_contributor(rows)
    result=analyze(rows)
    assert result['episodes'][0]['decreasing_source_uids']==[11,19]
    assert result['episodes'][0]['counted_actor']==11
    assert select(result,100)['source_uid'] is None
    first['enter'][5]=first['exit'][5]=2
    assert analyze(rows)['counts']['multi_source_windows']==0


@pytest.mark.parametrize('case',['unbound','unknown_target','other_target','overlap','mutating','incomplete'])
def test_contributors_require_isolated_execution(rows,case):
    first, decrease = prepend_contributor(rows)
    if case == 'mutating':
        decrease['exit']['values'][5] += 1
    elif case == 'incomplete':
        decrease['completed'] = 0
    elif case == 'overlap':
        first.update(thread=9, end=100)
        decrease.update(thread=9, end=99)
    else:
        fence=copy.deepcopy(get(rows,'break'))
        for a in rows:
            if a in (first,decrease):
                continue
            for k in ('id','end','parent','apply'):
                if a.get(k): a[k]+=2
        fence.update(id=5,end=6,parent=None)
        if case=='unknown_target':
            fence['exit']=['missing']
        if case=='other_target':
            fence['exit'][1]=fence['enter'][1]=20
        rows.append(fence)
    out=analyze(rows)
    assert out['counts']['multi_source_windows']==int(case=='other_target')
    assert out['counts']['verified_break_increments']==1


@pytest.mark.parametrize('depth',[1,4])
def test_repeated_break_notifications_are_not_new_decrements(rows,depth):
    prepend_contributor(rows)
    for r in rows:
        for k in ('id','end','parent','apply'):
            if r.get(k): r[k]*=100
    root = parent = get(rows,'break')
    for i in range(1,depth+1):
        extra=copy.deepcopy(root)
        extra.update(id=root['id']+i,end=root['id']+2*depth+1-i,parent=parent['id'])
        rows.append(extra)
        parent=extra
    out=analyze(rows[::-1])
    assert len(out['episodes'])==depth+1
    assert out['counts']['verified_break_increments']==1
    assert out['counts']['multi_source_windows']==1
    assert out['episodes'][0]['decreasing_source_uids']==[11,19]
    assert sum(len(x.get('observed_ep_calls',[])) for x in out['episodes'])==2


def test_cli_independent_of_old_events(rows,tmp_path):
    data=json.dumps(rows).encode()
    (tmp_path/'summary.json').write_text(json.dumps(
        {'ok':True,'outputs':{'notes.json':hashlib.sha256(data).hexdigest()}}))
    (tmp_path/'notes.json').write_bytes(data)
    output=tmp_path/'native.json'
    subprocess.run([sys.executable,'-I','-B','tools/native_settlement_study.py',tmp_path,output],cwd=ROOT,check=True)
    assert json.loads(output.read_bytes())['notes_sha256']==hashlib.sha256(data).hexdigest()
    (tmp_path/'notes.json').write_bytes(data+b' ')
    other=tmp_path/'other.json'
    result=subprocess.run([sys.executable,'-I','-B','tools/native_settlement_study.py',tmp_path,other],
                          cwd=ROOT,capture_output=True)
    assert result.returncode and b'receipt digest mismatch' in result.stderr and not other.exists()
