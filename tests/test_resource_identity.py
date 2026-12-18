"""C8 input, preflight, roster resolution and terminal replay. Keep real quality flags."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from atomic_hp import _gap_sources, preflight_settlements
from atomic_resources import replay_resources, resource_journal
from desktop_bridge import DesktopState, EventAvailability
from event_probe import StreamGap
from panel_model import PanelConfig, live_damage_rates
from roster import CharacterEntry
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import INTERVAL_CID, ROOT_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary
from test_independent_effective_coverage import view


@pytest.fixture(scope='module')
def samples():
    return node("""
const {run}=require('./tests/ledger_resource_identity_fixture');
const o={type:71,move:0,layers:[25],outer:'same'};
const cases={
  prop:run('trap_map',o),other:run('other_fixture',o),
  actor:run('char_1040_blaze2',o),
  mixed:run('trap_map',{outer:'same',layers:[1]}),
  cross:run('trap_map',{outer:'cross'}),
  short:run('trap_map',{...o,fault:'omit_identity'}),
  change:run('trap_map',{...o,fault:'source'}),
  direct:run('trap_map'),broken:run('trap_map',{fault:'balance'}),
  original:run('char_1040_blaze2',{type:71}),
  paid:require('./tests/event_probe_atomic_shield_copy_fixture').run(
          'partial',{variant:'rebase',hitEvidence:true,owned:true}),
};
console.log(JSON.stringify(cases));
""")


def body(events):
    return events[-1]['proof']['atomic_hp_commit']


def decision(events):
    return preflight_settlements(events, 8, 8).decision(events[-1])


@pytest.mark.parametrize('case,expected', [('prop', 'outside_player'), ('actor', 'owner_scoped'),
                                           ('other', 'unresolved')])
def test_same_physical_journal_separate_scope_and_ownership(samples, case, expected, tmp_path):
    report=samples[case]
    assert not report['batch']['enemy_damage_unknown']
    plain=resource_journal(body(report['events']))
    assert plain == resource_journal(body(samples['prop']['events']))
    replay=replay_resources(plain)
    assert not replay.breaks and sum(replay.absorption.values()) == 25
    saved=terminal_history_roundtrip(report, tmp_path, capability=8)
    account=saved['resource_coverage']
    assert account['commits']==account['allocation_gaps']==account[expected]==1
    assert not account['hp_unreconciled']
    assert not saved['settlement_unassigned']['hits']
    root=saved['rows'][ROOT_CID]['settled_damage']
    actor=saved['rows'][INTERVAL_CID]['settled_damage']
    assert root['effective_damage']==root['known_hp_damage']==10
    assert root['observed_hits']==1 and actor['observed_hits']==0
    assert not root['known_shield_damage'] and not actor['known_shield_damage']
    assert root['effective_evidence']['complete'] is (case!='other')
    assert actor['effective_evidence']['complete'] is (case=='prop')
    row,=view(saved)['entries']
    assert row['owner_id']==ROOT_CID and row['value']==10
    assert row['incomplete'] is (case=='other')


@pytest.mark.parametrize('case', ['prop','other','mixed','cross','short','change'])
def test_live_projection_and_raw_retry_are_idempotent(samples, case):
    _,observer,capture,raw=ordinary(samples[case], 'native_pc', capability=8)
    original=deepcopy(raw)
    result=capture.sample()
    assert observer.acknowledged==len(raw) and raw==original
    observer.records=original
    assert capture.sample()==result
    assert capture.adapter.statistics.resource_coverage['commits']==1
    lane=result['rows'][ROOT_CID]['settled_damage']
    evidence=lane['effective_evidence']
    assert evidence['stream_complete'] is (case in ('prop','mixed'))
    if case=='mixed':
        # Same-target payment remains denied. A scope decision only
        # prevents this shortfall from spreading to uninvolved actors.
        assert not evidence['complete'] and evidence['unverified_hits']==1
        assert not lane['known_hp_damage'] and not result['enemy_damage']['complete']
    if case=='cross':
        assert samples[case]['batch']['enemy_damage_unknown']
        assert not evidence['complete'] and lane['known_hp_damage']==10


def test_no_identity_in_old_commit_remains_unresolved(samples, tmp_path):
    report=deepcopy(samples['prop'])
    for events in (report['events'],report['batch']['events']):
        body(events)['observations'][0].pop('source_identity')
    saved=terminal_history_roundtrip(report,tmp_path,capability=8)
    assert 'resource_coverage' not in saved
    assert all(not row['settled_damage']['effective_evidence']['stream_complete']
               for row in saved['rows'].values())


@pytest.mark.parametrize('case', ['disconnected','short','hidden_owner','bound','wrong_frame_amount','incomplete'])
def test_positive_device_evidence_never_excuses_another_gap(samples,case):
    events=deepcopy(samples['direct']['events'])
    root=body(events)
    d=decision(events)
    assert d.hp_reconciled and d.gap.hp and len(d.sources)==1
    if case=='disconnected':
        root['targets'][0]['hp_after']=70
    elif case=='short':
        root['observations'][0].pop('source_identity')
    elif case=='hidden_owner':
        root['targets'][0]['unattributed_hp_debit']=1
    elif case=='bound':
        root['targets'][0]['event_bound_hp_debit']=5
    elif case=='wrong_frame_amount':
        root['frames'][0]['hp_loss']=13
    else:
        root['complete']=False
    d=decision(events)
    assert d.gap.hp and not d.sources and d.owners is None
    assert d.hp_reconciled is (case not in ('disconnected','incomplete'))


@pytest.mark.parametrize('change', [dict(version=True),dict(version=0),dict(instance_uid=True),
    dict(instance_uid=0),dict(instance_uid=2**32),dict(key=''),dict(key='trap_\n'),
    dict(key='char_fake'),dict(key='trap_'),dict(character_uid=True),dict(character_uid=11),
    dict(owner='foreign'),dict(complete=True)])
def test_producer_cannot_suggest_scope_or_borrow_an_actor(samples,change):
    _,observer,capture,events=ordinary(samples['prop'],'native_pc',capability=8)
    body(events)['observations'][0]['source_identity'].update(change)
    with pytest.raises(StreamGap,match='observation'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert observer.acknowledged==capture.adapter.event_stream.sequence==0


def test_conflicting_roster_claim_blocks_exclusion(samples):
    _,_,capture,raw=ordinary(samples['prop'],'native_pc',capability=8)
    adapter=capture.adapter
    source,=decision(raw).sources
    assert adapter._resource_source(source)[0]=='foreign'
    adapter.mapping_conflicts.add(source.key)
    assert adapter._resource_source(source)[0]=='unknown'
    adapter.mapping_conflicts.clear()
    adapter.owner_map.owners[source.key]=ROOT_CID
    assert adapter._resource_source(source)[0]=='unknown'
    del adapter.owner_map.owners[source.key]
    adapter.settlement_roster[301]={CharacterEntry(ROOT_CID,301,False,False,None,None,0)}
    adapter.settlement_tokens[source.key]={CharacterEntry(source.key,201,True,False,ROOT_CID,301,0)}
    assert adapter._resource_source(source)[0]=='unknown'


def test_recovery_cannot_overwrite_instance_identity_or_expand_exposure(samples):
    events=deepcopy(samples['direct']['events'])
    root=body(events)
    original=decision(events)
    debit,=root['observations']
    identity=debit['source_identity']
    owner=debit['frame_id']
    nodes={owner:root['frames'][0]}
    movement=SimpleNamespace(hp_reconciled=True,observed_debits={owner:25},observed_amount=lambda _:25)
    def resolve(hits=None):
        return _gap_sources(root,nodes,movement,hits or {},original.gap)
    assert resolve()==original.sources
    assert not resolve({1:dict(source_instance_uid=[])})
    other=dict(identity,key=INTERVAL_CID,character_uid=101)
    root['observations'].append(dict(debit,frame_id=owner+1,source_identity=other))
    assert not resolve()
    other['instance_uid']+=1
    assert resolve()==original.sources


@pytest.mark.parametrize('case',['original','direct'])
def test_one_paid_hit_and_independent_unbound_hp_same_batch(samples,case):
    report=deepcopy(samples['paid'])
    extra,=deepcopy(samples[case]['events'])
    assert not samples[case]['batch']['enemy_damage_unknown']
    extra['sequence']=len(report['events'])+1
    # Each independent producer starts numbering frames at one.
    second=body([extra])
    second['root_frame_id']=second['frames'][0]['frame_id']=2
    second['transfers'][0][0]=second['observations'][0]['frame_id']=2
    report['events'].append(extra)
    report['mark']['sequence']=report['batch']['through']=extra['sequence']
    report['batch']['events']=deepcopy(report['events'])
    collector,observer,capture,raw=ordinary(report,'native_pc',capability=8)
    roster=collector.read_roster()
    member=CharacterEntry(INTERVAL_CID,101,False,False,None,None,0)
    collector.read_roster=lambda: replace(roster,entries=roster.entries+(member,))
    result=capture.sample()
    exposed=case=='original'
    assert set(result['rows'])=={ROOT_CID} and result['totals_complete']
    assert result['resource_coverage']['owner_scoped']==int(exposed)
    assert result['resource_coverage']['outside_player']==int(not exposed)
    assert result['resource_coverage']['commits']==2
    assert not result['enemy_damage']['complete'] and observer.acknowledged==len(raw)
    lane=result['rows'][ROOT_CID]['settled_damage']
    assert lane['observed_hits']==1 and lane['effective_evidence']['complete']
    assert not result['settlement_unassigned']['hits']
    effective=view(result)
    assert effective['footer_total_complete'] is (not exposed)
    assert effective['share_scope']==('known' if exposed else 'team')
    assert not effective['entries'][0]['incomplete']
    team,actors=live_damage_rates(result,result['game_time'],effective=True)
    assert (team is None) is exposed and actors[0]['recent_dps'] is not None
    desktop=object.__new__(DesktopState)
    desktop.layout=SimpleNamespace(number_units='western')
    desktop._presentation_revision=0
    native=desktop.view(PanelConfig.from_dict(dict(panel_id='native',category='damage',ranking='total',
                        effective_only=False,rate_basis='engagement')),result,
                        event=EventAvailability('recording',None,live=True))
    assert native['footer_total_complete'] and native['share_scope']=='team'
    assert bool(native['team_coverage_note']) is exposed
    # One hit at the very end has no engagement interval in either case.
    assert native['footer_rate'] is None and not native['footer_rate_complete']
    assert live_damage_rates(result,result['game_time'])[0]==2000
