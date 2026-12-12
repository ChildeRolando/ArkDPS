"""PC analyzers and the vendor Android tools must coexist in either import order."""
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('collector_first', [True, False])
def test_sdk_analysis_does_not_capture_vendor_tools_namespace(collector_first):
    pc = '''
from native_pc.inspect_lifecycle_metadata import inspect
from native_pc.inspect_sdk_pe import exports
from native_pc.inspect_sdk_routing_native import DiskPe
from acceptance.local_runtime.sdk_route_inputs import game_descriptor
from acceptance.local_runtime.prepare_sdk_route import local_service_policy
'''
    android = '''
import collector
from tools.enemy_health.battle_lifecycle import locate_lifecycle
from tools.enemy_health.enemy_reader import EnemyReader
from tools.stage_global_state.memory import ReadFailure
'''
    script = android + pc if collector_first else pc + android
    script += '''
import tools
from pathlib import Path
assert Path(tools.__file__).resolve() == Path('vendor/ark-source/tools/__init__.py').resolve()
'''
    result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('name', ['inspect_lifecycle_metadata', 'inspect_sdk_pe', 'inspect_sdk_routing_native'])
def test_documented_disk_analysis_command_still_works(name):
    result = subprocess.run([sys.executable, str(ROOT / 'tools' / (name + '.py')), '--help'],
                            cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert 'usage:' in result.stdout
