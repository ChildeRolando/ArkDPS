"""Detached diagnostic traces cannot grant totals or hide valid HP notes."""
from copy import deepcopy
import pytest
from desktop_bridge import _shadow_diagnostics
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
    ('root_dropped',-1),('root_dropped',2147483648),('bytes',65537),('bytes',True),('pointer','0xdead')])
def test_bad_trace_envelope_drops_only_extra(key,value):
    raw=trace();raw[key]=value;_,row=project(raw);assert 'shield_total_trace' not in row


@pytest.mark.parametrize('key,value', [('reason','new_undocumented_gate'),('stage','block_damage_observer'),
    ('node_class_index',True),('node_class_index',65536),('positive_block',1),('node_classes',[1]*65),
    ('node_classes',[True]),('pointer','0xbad')])
def test_selection_is_finite_detached_and_not_a_second_failure_authority(key,value):
    raw=trace();raw['selection'][key]=value;_,row=project(raw);assert 'shield_total_trace' not in row


@pytest.mark.parametrize('key,value', [('order',2),('order',True),('invocation',0),('invocation',513),
    ('parent',0),('parent',True),('frame_id',0),('frame_id',9007199254740992),('role','arbitrary_native'),
    ('edge','after_retirement'),('capture','guessed'),('pointer','0xdead')])
def test_invalid_edge_never_discards_the_original_shadow(key,value):
    raw=trace();raw['edges'][0][key]=value;_,row=project(raw);assert 'shield_total_trace' not in row


@pytest.mark.parametrize('key,value', [('modifier','0xdead'),('modifier',5),('modifier',True),
    ('extra_bits','9223372036854775808'),('extra_bits','-9223372036854775809'),('extra_bits','00'),
    ('extra_bits','-0'),('extra_bits',0),('flags',True),('flags',-1),('flags',4294967296),
    ('cancel',2147483648),('return_al',256),('predicate_key','x'*201),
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
    ('source_uid',4294967295),('target_uid',0),
    ('predicate_value',10.0),('predicate_value',None),
    ('node_classes',[0,65535,None]*21),('predicate_key','盾'*200),
    ('hotfixes',{'Blackboard.__Hotfix2_Assign':None})])
def test_native_raw_boundaries_and_explicit_unavailable_values_are_retained(key,value):
    raw=trace();raw['edges'][0]['observed'][key]=value
    _,row=project(raw);assert row['shield_total_trace']==raw


def test_actual_wire_budget_is_checked_even_when_declared_cost_is_small():
    raw=trace();raw['bytes']=1
    raw['edges']=[dict(order=i,invocation=i,parent=None,frame_id=3,role='block',edge='entry',
                       capture='complete',observed={'predicate_key':'盾'*200}) for i in range(1,257)]
    _,row=project(raw);assert 'shield_total_trace' not in row


def test_edge_count_and_status_cannot_hide_missing_observation():
    for change in ('count','observer','edge'):
        raw=trace()
        if change=='count':raw['edges']*=129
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
