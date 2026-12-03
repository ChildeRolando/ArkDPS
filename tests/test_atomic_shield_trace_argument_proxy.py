"""A caught missing-argument read still poisons real replay; skip it first."""
import json
from pathlib import Path
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]


def test_legacy_trace_skips_uncaptured_native_proxy_slot_before_it_can_poison_replay():
    node=shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for the real Bridge proxy boundary')
    result=subprocess.run([node,str(ROOT/'tests/shield_trace_argument_proxy_fixture.js')],
                          cwd=ROOT,check=True,capture_output=True,text=True,timeout=15)
    cases=json.loads(result.stdout)
    legacy,current,unsafe=(cases[key] for key in ('legacy','current','unsafe_counterfactual'))
    assert legacy['returned']and current['returned']and unsafe['returned']
    assert legacy['gaps']==current['gaps']==[]
    assert legacy['stored_args']==['0x1000','0x2000',None,'0x3000']
    assert current['stored_args']==['0x1000','0x2000','0x3','0x3000']
    assert legacy['edges'][0]['observed']['source_type']is None
    assert current['edges'][0]['observed']['source_type']==3
    # Removing only the guard reaches the real Bridge proxy and then returns
    # through production's catch. A sticky replay gap is still observable.
    assert unsafe['gaps']==['uncaptured native argument 2']
    assert unsafe['stored_args']is None and unsafe['unavailable']is True
