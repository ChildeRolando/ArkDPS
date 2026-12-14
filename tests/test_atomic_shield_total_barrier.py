"""Auxiliary observation cannot starve a quiet baseline or hide a real parent."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from event_probe import BarrierBusy
from event_stream import baseline_barrier

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def report():
    run=subprocess.run(['node','tests/event_probe_shield_total_barrier_fixture.js'],cwd=ROOT,
                       capture_output=True,encoding='utf-8',check=True,timeout=30)
    return json.loads(run.stdout)


def fence(before,after):
    # Identity admission is exercised by the full owned integration tests.
    # This contract isolates the original, unmodified temporal barrier here.
    contract=SimpleNamespace(validate_binding=lambda *args: None)
    return baseline_barrier(before,dict(frame=after['frame'],game_time=after['game_time']),after,contract=contract)


def test_unowned_auxiliary_callbacks_do_not_change_any_quiet_mark_field(report):
    assert len(report['idle'])>=16
    for row in report['idle']:
        assert row['before']==row['during']==row['after'], (row['key'],row['role'])
        assert fence(row['before'],row['after'])==row['before']['sequence']


def test_a_real_apply_remains_busy_across_foreign_thread_writers(report):
    row=report['parent']
    assert row['openingCapture']['reason'] is None
    assert row['openingCapture']['entry_zero'] is True
    assert row['open']['active']>=1
    assert row['writerOpen']['active']==row['open']['active']==row['afterWriter']['active']
    assert row['capture']['reason']=='writer_observed'
    assert row['capture']['status']=='unverified'
    for key in ('open','writerOpen','afterWriter'):
        with pytest.raises(BarrierBusy,match='callback is in flight'):
            fence(row['before'],row[key])
    assert row['after']['active']==0
    assert row['after']['epoch']>row['before']['epoch']
    with pytest.raises(BarrierBusy,match='baseline crossed'):
        fence(row['before'],row['after'])


@pytest.mark.parametrize('key,value',[('epoch',1),('sequence',1),('frame',1),('game_time',.1),('damage_settlement_scope',1)])
def test_real_mark_changes_still_fail_the_original_barrier(report,key,value):
    before=report['idle'][0]['before'];after=dict(before)
    after[key]+=value
    with pytest.raises(BarrierBusy,match='baseline crossed'):
        fence(before,after)
