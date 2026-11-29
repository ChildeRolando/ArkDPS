import json
from pathlib import Path
import subprocess
import os
import pytest

@pytest.fixture(scope='module',params=['raw','typed'])
def rows(request):
    root=Path(__file__).resolve().parents[1]
    env=dict(os.environ,ARKDPS_WARM_FINISH_TYPED='1' if request.param=='typed' else '0')
    completed=subprocess.run(['node','tests/native_pc_warm_noncombat_finish_fixture.js'],cwd=root,env=env,
                             capture_output=True,encoding='utf8',timeout=40,check=True)
    result={x['name']:x for x in json.loads(completed.stdout)['rows']}
    if request.param=='typed':
        assert all(x['factory_calls']>0 for x in result.values() if x['name']!='mode_changed')
        assert set(result['full_combat']['factory_statuses'])=={0}
        for name in ('members_prepare','members_ended'):
            assert set(result[name]['factory_statuses'])=={8}
        for name in ('missing_header','missing_member'):
            assert 9 in result[name]['factory_statuses']
    return result

@pytest.mark.parametrize('name',['members_prepare','members_ended'])
def test_closed_noncombat_header_survives_retired_members_without_allocating_sequence(rows,name):
    row=rows[name]
    assert row['allowed'] is True and row['complete'] is True
    assert row['sequence']==0 and row['events']==[]
    assert row['enemy_state_unknown'] is False
    assert row['late_live_reads']==0 and row['scope_fields']==64

def test_true_zero_frame_combat_finish_is_retained(rows):
    row=rows['full_combat']
    assert row['allowed'] is False and row['complete'] is True
    assert row['events']==[dict(kind='enemy_finish',frame=0,game_time=0,scope='available',phase=4)]
    # Frozen e47 ran the same full callback + scope probe at these read counts.
    assert row['owned_reads']==(11 if row['typed_provider'] else 151)

@pytest.mark.parametrize('name',['combat_unknown','phase_crossed','round_crossed','state_crossed',
                               'clock_crossed','topology_changed','missing_header','missing_member','mode_changed','fake_graph'])
def test_bad_or_combat_evidence_never_receives_an_inactive_permission(rows,name):
    row=rows[name]
    assert row['allowed'] is False
    assert row['late_live_reads']==0
    if name in ('missing_header','missing_member'):
        assert row['complete'] is False
    if name=='combat_unknown':
        assert row['sequence']==1 and row['events'][0]['scope']=='unknown'
        assert row['enemy_state_unknown'] is True
