"""Render real WPF controls using synthetic in-memory snapshots. No game, window or input."""
import argparse
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_wpf import ROOT, seed  # Data fixture only. Never call the interactive driver.
from desktop_bridge import Category, DesktopState


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'runtime' / 'skin-previews')
    parser.add_argument('--skin', choices=['people', 'babel', 'lone-trail', 'lone-trail-modern'])
    parser.add_argument('--no-build', action='store_true')
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        directory = Path(temp)
        sample = json.loads(seed(directory).read_text('utf-8'))
        sample.update(event_status='recording', event_error=None)
        state = DesktopState(directory)
        snapshots = {'waiting': state.snapshot()}
        state.accept('sample', sample)
        state.refresh_history()
        state.selected = state.records['battle:0']
        snapshots['live'] = state.snapshot()
        panel = state.layout.panels[0]
        state.layout = replace(state.layout, panels=(
            replace(panel, effective_only=True, boss_only=True),
            replace(panel, panel_id='preview-healing', category=Category.HEALING),
        ))
        snapshots['filters'] = state.snapshot()
        snapshot = directory / 'snapshot.json'
        snapshot.write_text(json.dumps(snapshots, ensure_ascii=False, allow_nan=False), 'utf-8')
        command = ['dotnet', 'run', '--project', 'desktop/ArkDPS.Desktop.Tests']
        if args.no_build:
            command.append('--no-build')
        subprocess.run([*command, '--', '--render-skins', str(snapshot),
                        str(args.output.resolve()), args.skin or 'all'], cwd=ROOT, check=True)


if __name__ == '__main__':
    main()
