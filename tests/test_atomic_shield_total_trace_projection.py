"""Detached diagnostic traces cannot grant totals or hide valid HP notes."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import pytest
from desktop_bridge import _shadow_diagnostics, _project_shield_total_trace
from test_atomic_ledger_package import _shadow


def trace():
    return dict(version=1, domain='instrumented_edges_only', status='complete', observer_ready=True,
        selection=dict(reason='aggregate_changed',stage='assign',node_class_index=14516,
                       positive_block=True,node_classes=[14516,14150,14273]),
        selected=True, root_dropped=0, bytes=4096, aliases=4,
        edges=[dict(order=1,invocation=1,parent=None,frame_id=3,role='block',edge='entry',capture='complete',
                    observed=dict(modifier=1,snapshot=2,extra_bits='0',value_bits='171798691840',flags=0,
                                  return_al=2,hotfixes={'Modifier.__Hotfix0_set_value':False})),
               dict(order=2,invocation=2,parent=1,frame_id=3,role='block_damage_observer',edge='entry',
                    capture='complete',observed=dict(modifier=3,extra_bits='171798691840',cancel=3))])


def project(value):
    note=_shadow();note['shield_total_trace']=value
    rows=_shadow_diagnostics({'hp_context':[note]},limit=100)
    assert len(rows)==1 and rows[0]['event_sequence']==3 and rows[0]['shield_verified'] is False
    return note, rows[0]


def test_raw_al_and_distinct_native_modifier_aliases_survive_without_becoming_authority():
    raw=trace();before=deepcopy(raw);_,row=project(raw)
    assert row['shield_total_trace']==before and 'shield_total' not in row
    row['shield_total_trace']['edges'][0]['observed']['hotfixes']['Modifier.__Hotfix0_set_value']=True
    row['shield_total_trace']['selection']['node_classes'].append(999)
    assert raw==before


@pytest.mark.parametrize('key,value', [('version',True),('version',2),('domain','native_verified'),
    ('status','verified'),('observer_ready',1),('selected',1),('aliases',True),('aliases',4097),
    ('root_dropped',-1),('root_dropped',2147483648),('bytes',262145),('bytes',True),('pointer','0xdead')])
def test_bad_trace_envelope_drops_only_extra(key,value):
    raw=trace();raw[key]=value;_,row=project(raw);assert 'shield_total_trace' not in row


@pytest.mark.parametrize('key,value', [('reason','new_undocumented_gate'),('stage','unregistered_support'),
    ('node_class_index',True),('node_class_index',65536),('positive_block',1),('node_classes',[1]*65),
    ('node_classes',[True]),('pointer','0xbad')])
def test_selection_is_finite_detached_and_not_a_second_failure_authority(key,value):
    raw=trace();raw['selection'][key]=value;_,row=project(raw);assert 'shield_total_trace' not in row


@pytest.mark.parametrize('key,value', [('order',2),('order',True),('invocation',0),('invocation',2049),
    ('parent',0),('parent',True),('frame_id',0),('frame_id',9007199254740992),('role','arbitrary_native'),
    ('edge','after_retirement'),('capture','guessed'),('pointer','0xdead')])
def test_invalid_edge_never_discards_the_original_shadow(key,value):
    raw=trace();raw['edges'][0][key]=value;_,row=project(raw);assert 'shield_total_trace' not in row


@pytest.mark.parametrize('key,value', [('modifier','0xdead'),('modifier',5),('modifier',True),
    ('extra_bits','9223372036854775808'),('extra_bits','-9223372036854775809'),('extra_bits','00'),
    ('extra_bits','-0'),('extra_bits',0),('flags',True),('flags',-1),('flags',4294967296),
    ('cancel',2147483648),('return_al',256),('predicate_key','x'*201),
    ('ignore_for_sp',256),('ignore_for_sp',True),('apply_way',-1),('apply_way',4294967296),('apply_way',True),
    ('return_u32',4294967296),('return_u32',True),('return_bits','9223372036854775808'),
    ('state_id',2147483648),('state_id',True),('comparer','0x123'),('comparer_class_index',65536),
    ('return_bits','-9223372036854775809'),('return_bits',0),
    ('dynamic_value',float('nan')),('fixed_value',float('inf')),('dynamic_value',10**1000),
    ('predicate_value',float('nan')),('predicate_value',float('inf')),('predicate_value',10**1000),
    ('predicate_value',True),('predicate_value','10'),
    ('node_class_index',65536),('array_count',65),('slot',65536),('node_classes',[False]),
    ('hotfixes',{'Modifier.__Hotfix0_set_value':1}),('hotfixes',{'unknown_pointer':'0xbeef'}),
    ('process_pointer','0xbeef')])
def test_observed_fields_have_explicit_types_and_numeric_bounds(key,value):
    raw=trace();raw['edges'][0]['observed'][key]=value
    _,row=project(raw);assert 'shield_total_trace' not in row


@pytest.mark.parametrize('key,value', [('extra_bits','-9223372036854775808'),('extra_bits','9223372036854775807'),
    ('value_bits',None),('modifier',0),('flags',4294967295),('cancel',-2147483648),('return_al',255),
    ('source_uid',4294967295),('target_uid',0),('ignore_for_sp',255),('apply_way',4294967295),
    ('return_u32',4294967295),('return_bits','-9223372036854775808'),('return_bits','9223372036854775807'),
    ('state_id',-2147483648),('state_id',2147483647),('comparer',None),('comparer_class_index',None),
    ('predicate_value',10.0),('predicate_value',None),
    ('node_classes',[0,65535,None]*21),('predicate_key','盾'*200),
    ('hotfixes',{'Blackboard.__Hotfix2_Assign':None})])
def test_native_raw_boundaries_and_explicit_unavailable_values_are_retained(key,value):
    raw=trace();raw['edges'][0]['observed'][key]=value
    _,row=project(raw);assert row['shield_total_trace']==raw


def test_actual_wire_budget_is_checked_even_when_declared_cost_is_small():
    raw=trace();raw['bytes']=1
    raw['edges']=[dict(order=i,invocation=i,parent=None,frame_id=3,role='block',edge='entry',
                       capture='complete',observed={'predicate_key':'盾'*200}) for i in range(1,513)]
    _,row=project(raw);assert 'shield_total_trace' not in row


def test_edge_count_and_status_cannot_hide_missing_observation():
    for change in ('count','observer','edge'):
        raw=trace()
        if change=='count':raw['edges']*=257
        elif change=='observer':raw['observer_ready']=False
        else:raw['edges'][1]['capture']='unavailable'
        _,row=project(raw);assert 'shield_total_trace' not in row
    raw=trace();raw['status']='unavailable';raw['observer_ready']=False
    raw['edges'][1]['capture']='unavailable'
    _,row=project(raw);assert row['shield_total_trace']==raw


def test_batch_projection_bounds_raw_roots_and_budget_markers_separately():
    notes=[]
    for _ in range(33):
        note=_shadow();note['shield_total_trace']=trace();notes.append(note)
    marker=trace();marker.update(status='truncated',selected=False,root_dropped=1,edges=[],aliases=0)
    for _ in range(2):
        note=_shadow();note['shield_total_trace']=deepcopy(marker);notes.append(note)
    rows=_shadow_diagnostics({'hp_context':notes},limit=100)
    assert len(rows)==35
    kept=[r['shield_total_trace'] for r in rows if 'shield_total_trace' in r]
    assert sum(t['selected'] for t in kept)==32 and sum(not t['selected'] for t in kept)==1
    assert all(r['shield_verified'] is False for r in rows)


def test_current_native_chain_producer_traces_survive_actual_python_projection():
    script="""
const {run}=require('./tests/event_probe_shield_native_chain_fixture'),out=[];
for(const [name,options]of [['pure',{}],['mixed',{}],['negative',{}],
 ['mixed',{finishBeforeDispose:true}],['mixed',{modifier:{ignore_for_sp:true}}]]){
 const report=run(name,{owned:true,...options});
 const notes=report.batch.hp_context.filter(c=>c.shield_total_trace);
 if(notes.length!==1)throw Error('expected exactly one real trace');
 out.push({name,options,trace:notes[0].shield_total_trace});
}
process.stdout.write(JSON.stringify(out));
"""
    result=subprocess.run(['node','-e',script],cwd=Path(__file__).resolve().parents[1],
                          capture_output=True,encoding='utf-8',check=True,timeout=30)
    reports=json.loads(result.stdout)
    assert len(reports)==5
    for row in reports:
        assert _project_shield_total_trace(row['trace'])==row['trace'],(row['name'],row['options'])


def test_diagnostic_windows_disclose_omissions_and_cannot_claim_complete():
    raw=trace();raw.update(status='truncated',retention='head_failure_tail',omitted_edges=8)
    raw['edges'][1]['order']=10
    assert _project_shield_total_trace(raw)==raw
    for key,value in [('status','complete'),('omitted_edges',7),('omitted_edges',True),
                      ('omitted_edges',0),('retention','all_edges')]:
        invalid=deepcopy(raw);invalid[key]=value
        assert _project_shield_total_trace(invalid)is None,(key,value)
    for key in ('retention','omitted_edges'):
        invalid=deepcopy(raw);del invalid[key]
        assert _project_shield_total_trace(invalid)is None
    raw['edges'][1]['order']=1
    assert _project_shield_total_trace(raw)is None


@pytest.mark.parametrize('count,options',[(1000,{}),(1,{'preludeCancels':4200})],
                         ids=['native_thousand_target_fanout','mechanical_alias_exhaustion'])
def test_actual_owned_trace_windows_survive_python_projection(count,options):
    # Repeated read-only callbacks are explicitly mechanical pressure, not a
    # claim that a stock game Apply makes 4200 consecutive cancellation queries.
    script="""
const report=require('./tests/shield_trace_pressure_fixture').run(Number(process.argv[1]),JSON.parse(process.argv[2]));
process.stdout.write(JSON.stringify(report.batch.hp_context.find(c=>c.shield_total_trace).shield_total_trace));
"""
    result=subprocess.run(['node','-e',script,str(count),json.dumps(options)],cwd=Path(__file__).resolve().parents[1],
                          capture_output=True,encoding='utf-8',check=True,timeout=60)
    raw=json.loads(result.stdout)
    assert raw['status']=='truncated'and raw['omitted_edges']>3000
    assert _project_shield_total_trace(raw)==raw
    if options:
        failed=[edge for edge in raw['edges']if edge['frame_id']==2 and edge['role']=='apply']
        assert [edge['edge']for edge in failed]==['entry','leave']
        assert all(edge['invocation']is None and edge['capture']=='unavailable'for edge in failed)
        assert all(edge['observed']['extra_bits']==str(2**32)for edge in failed)
        assert all(edge['observed']['target_uid']==1000 and edge['observed']['target']is None for edge in failed)


def test_alias_exhaustion_retains_explicit_unknown_topology_and_raw_values():
    raw=trace();raw['status']='truncated'
    raw['edges'][1].update(invocation=None,parent=None,capture='unavailable')
    assert _project_shield_total_trace(raw)==raw
    for status,capture in [('complete','unavailable'),('truncated','complete')]:
        invalid=deepcopy(raw);invalid['status']=status;invalid['edges'][1]['capture']=capture
        assert _project_shield_total_trace(invalid)is None


def with_failure_witness(layout='modifier'):
    sizes={'modifier':(0x98,4,0x80),'snapshot':(0x100,12,0xe8),'block_node':(0x38,3,0x18)}
    size,count,offset=sizes[layout]
    expected=dict(hex='00'*size,aliases=[0]*count)
    actual=deepcopy(expected)
    actual['hex']=actual['hex'][:offset*2]+'01'+actual['hex'][offset*2+2:]
    raw=trace()
    check={'modifier':'root_closing','snapshot':'action_output','block_node':'block_node_unchanged'}[layout]
    raw['failure_witness']=dict(version=1,check=check,frame_id=3,invocation=1,
        role='apply',point='leave',status='available',
        comparison=dict(layout=layout,expected=expected,actual=actual))
    return raw


@pytest.mark.parametrize('layout',['modifier','snapshot','block_node'])
def test_detached_complete_scalar_copies_survive_without_becoming_authority(layout):
    raw=with_failure_witness(layout)
    _,row=project(raw)
    assert row['shield_total_trace']==raw and row['shield_verified'] is False
    row['shield_total_trace']['failure_witness']['comparison']['actual']['aliases'][0]=1
    assert raw['failure_witness']['comparison']['actual']['aliases'][0]==0


@pytest.mark.parametrize('fault',['version','check','check_type','frame','invocation','role','point','status',
    'layout','layout_type','hex_case','hex_length','pointer_bytes','alias_count','alias_range',
    'alias_bool','alias_unknown','copy_extra','comparison_extra','equal_copies','arbitrary_facts',
    'no_comparison','no_failure','unselected'])
def test_invalid_failure_witness_cannot_authorize_or_hide_the_original_note(fault):
    raw=with_failure_witness();w=raw['failure_witness'];c=w['comparison'];a=c['actual']
    if fault=='version':w['version']=True
    elif fault=='check':w['check']='made_up'
    elif fault=='check_type':w['check']=[]
    elif fault=='frame':w['frame_id']=True
    elif fault=='invocation':w['invocation']=None
    elif fault=='role':w['role']='unknown'
    elif fault=='point':w['point']='later'
    elif fault=='status':w['status']='verified'
    elif fault=='layout':c['layout']='heap'
    elif fault=='layout_type':c['layout']=[]
    elif fault=='hex_case':a['hex']='AF'+a['hex'][2:]
    elif fault=='hex_length':a['hex']+='00'
    elif fault=='pointer_bytes':a['hex']='01'+a['hex'][2:]
    elif fault=='alias_count':a['aliases'].append(0)
    elif fault=='alias_range':a['aliases'][0]=5
    elif fault=='alias_bool':a['aliases'][0]=True
    elif fault=='alias_unknown':a['aliases'][0]=None
    elif fault=='copy_extra':a['address']='0x123'
    elif fault=='comparison_extra':c['address']='0x123'
    elif fault=='equal_copies':c['actual']=deepcopy(c['expected'])
    elif fault=='arbitrary_facts':w['facts']={'address':'0x123'}
    elif fault=='no_comparison':del w['comparison']
    elif fault=='no_failure':raw['selection']['reason']=None
    elif fault=='unselected':raw.update(selected=False,status='truncated',edges=[],root_dropped=1)
    _,row=project(raw)
    assert 'shield_total_trace' not in row


def test_pointer_change_is_an_alias_difference_and_exhaustion_stays_explicit():
    raw=with_failure_witness();w=raw['failure_witness'];c=w['comparison']
    c['actual']['hex']=c['expected']['hex'];c['actual']['aliases'][0]=1
    assert _project_shield_total_trace(raw)==raw
    c['actual']['aliases'][0]=None
    assert _project_shield_total_trace(raw)is None
    w['status']='unavailable'
    assert _project_shield_total_trace(raw)==raw


def scalar_failure_witness(check='state_branch',**facts):
    raw=trace()
    raw['failure_witness']=dict(version=1,check=check,frame_id=3,invocation=1,role='state_running',
        point='entry',status='available',facts=facts)
    return raw


@pytest.mark.parametrize('facts',[
    dict(state_id=-2147483648,state_id_after=2147483647,entry_result=4294967295),
    dict(entry_enabled=2,entry_finished=255,entry_requested=0,return_disposed=1),
    dict(entry_count=-1,return_count=4294967295,expected_length=0,actual_length=-2147483648),
    dict(expected_alias=4,actual_alias=0,expected_code=None,actual_code=4294967295),
    dict(entry_class_alias=4,return_sync_alias=0,entry_bounds_alias=2),
    dict(expected_name='ContainsKey',actual_name=None),
    dict(expected_bits='-9223372036854775808',actual_bits='9223372036854775807'),
    dict(entry_keys=['盾','dynamic'],return_keys=[],entry_items=[0,4],return_items=[]),
])
def test_first_rejection_facts_keep_raw_values_including_invalid_native_bytes(facts):
    raw=scalar_failure_witness(**facts)
    assert _project_shield_total_trace(raw)==raw


@pytest.mark.parametrize('facts',[
    {},dict(entry_enabled=True),dict(return_finished=256),dict(entry_cursor=2147483648),
    dict(entry_count=4294967296),dict(expected_length=-2147483649),dict(actual_uid=-1),
    dict(entry_items=[True]),dict(entry_items=[None]),dict(entry_keys=['a']*129),
    dict(actual_alias=5),dict(actual_name='a'*201),dict(group_count=True),dict(group_status=256),
    dict(checkpoint=-1),dict(status=[]),dict(requested_role='0x!address'),
    dict(data_truncated=True),dict(data_truncated=False),dict(expected_name=float('nan')),
    dict(state_id=1,status='unavailable'),
    dict(expected_bits='9223372036854775808'),dict(actual_bits='-0'),dict(actual_bits=True),
])
def test_rejection_facts_remain_finite_typed_and_honest_about_unavailability(facts):
    raw=scalar_failure_witness(**facts)
    assert _project_shield_total_trace(raw)is None


def test_capture_failure_requires_a_named_group_and_raw_status():
    raw=scalar_failure_witness('capture_missing',requested_role='total.raw_modifier',
        status='unreadable',checkpoint=0,group_count=1,group_status=3)
    assert _project_shield_total_trace(raw)is None
    w=raw['failure_witness'];w['status']='unavailable';w['invocation']=None
    assert _project_shield_total_trace(raw)==raw
    for key in ('requested_role','status'):
        bad=deepcopy(raw);del bad['failure_witness']['facts'][key]
        assert _project_shield_total_trace(bad)is None
    w['facts']=dict(requested_role='support.body',status='unavailable',data_truncated=True)
    assert _project_shield_total_trace(raw)==raw
    w.pop('facts')
    assert _project_shield_total_trace(raw)is None


def test_first_witness_utf8_budget_is_independent_of_its_parent_cost_claim():
    raw=scalar_failure_witness(entry_keys=['x'*200]*14)
    assert _project_shield_total_trace(raw)==raw
    raw['failure_witness']['facts']['entry_keys']=['盾'*200]*14
    assert _project_shield_total_trace(raw)is None


def test_copy_check_and_layout_cannot_claim_an_unrelated_comparison():
    raw=with_failure_witness('block_node');raw['failure_witness']['check']='root_closing'
    assert _project_shield_total_trace(raw)is None


def test_oversize_copy_witness_retains_a_named_unavailable_marker():
    raw=with_failure_witness();w=raw['failure_witness'];del w['comparison']
    w.update(status='unavailable',facts=dict(requested_role='authority.root_closing',
        status='unavailable',data_truncated=True))
    assert _project_shield_total_trace(raw)==raw
    for key in ('requested_role','status'):
        invalid=deepcopy(raw);del invalid['failure_witness']['facts'][key]
        assert _project_shield_total_trace(invalid)is None


def test_reference_node_monitor_is_an_alias_lane_instead_of_raw_address_bytes():
    raw=with_failure_witness('block_node');copy=raw['failure_witness']['comparison']['actual']
    copy['aliases'][1]=2
    assert _project_shield_total_trace(raw)==raw
    copy['hex']=copy['hex'][:16]+'0100000000000000'+copy['hex'][32:]
    assert _project_shield_total_trace(raw)is None
