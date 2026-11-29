"""The enemy ledger uses typed target membership, never friendly instance money."""
import json
from pathlib import Path
import subprocess
import pytest

POSITIVE=('self_positive_multiple','self_zero_multiple','self_nested_zero_multiple',
          'ally_positive','ally_zero','ally_nested_zero_multiple','zero_restore')
NEGATIVE=('nested_potential','nested_unknown','cross_thread','alias','operation_changed',
          'clock_changed','target_changed','class_changed','id_changed')

@pytest.fixture(scope='module')
def cases():
    root=Path(__file__).resolve().parents[1]
    process=subprocess.run(['node','tests/event_probe_non_enemy_uid_fixture.js'],cwd=root,
                           capture_output=True,encoding='utf8',timeout=30,check=True)
    return json.loads(process.stdout)['rows']

@pytest.mark.parametrize('platform',['native_pc','android'])
@pytest.mark.parametrize('name',POSITIVE)
def test_only_friendly_uid_changes_do_not_invalidate_enemy_ledger(cases,platform,name):
    row=next(x for x in cases if x['name']==name and x['platform']==platform)
    assert row['domain_entry']=='unrelated'
    assert row['hp_writer_count']==(2 if 'multiple' in name else 1)
    assert row['batch']['enemy_damage_unknown'] is False
    assert not [e for e in row['batch']['events'] if e['kind']=='damage_settlement']
    # The legacy observation remains descriptive; it never supplies enemy HP.
    assert row['mark']['active']==0

@pytest.mark.parametrize('platform',['native_pc','android'])
def test_enemy_child_of_non_enemy_parent_keeps_its_own_amount_once(cases,platform):
    row=next(x for x in cases if x['name']=='nested_enemy_child' and x['platform']==platform)
    assert row['batch']['enemy_damage_unknown'] is False
    event,=[e for e in row['batch']['events'] if e['kind']=='damage_settlement']
    assert event['amount']==40 and event['settlement_complete'] is True
    assert (event['hp_before'],event['hp_after'],event['real_delta'])==(50,10,-40)

@pytest.mark.parametrize('platform',['native_pc','android'])
@pytest.mark.parametrize('name',NEGATIVE)
def test_incomplete_or_crossing_target_history_cannot_use_friendly_exclusion(cases,platform,name):
    row=next(x for x in cases if x['name']==name and x['platform']==platform)
    assert row['batch']['enemy_damage_unknown'] is True
    assert not any(e.get('settlement_complete') is True for e in row['batch']['events'] if e['kind']=='damage_settlement')
