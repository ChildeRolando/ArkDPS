"""Verify C# experience requests using synthetic journals and an in-memory test transport."""
from pathlib import Path
from datetime import datetime, timezone
import json
import sys
import subprocess
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def fixture(folder):
    # The existing fixture collector contains no access to a device or a game.
    sys.path.append(str(ROOT / 'tests'))
    from test_battle_history import record
    from battle_history import BattleHistory, BattleRecord
    from desktop_audit import DesktopCaptureJournal
    from game_fps import _sample
    from mumu_diagnostics import save_incident

    def fail(reason):
        raise RuntimeError(reason)

    def header(source, **_):
        return dict(kind='log_header', data=dict(schema=1, source=source, desktop_run_id='f' * 32,
            debug_mode=False, system=dict(cpu='private-player', logical_cores=8, memory_mb=16200),
            settings=dict(platform='native_pc', native_pc_event_backend='native')))

    with DesktopCaptureJournal(folder / 'captures', encoder=str, warn=fail, header=header) as journal:
        journal.write('worker_started', dict(platform='native_pc', event_observation=True))
        journal.write('connection_attempt', dict(platform='native_pc', event_observation=True))
        journal.write('environment', dict(provenance='observed', game_client_version='2.8.01'))
        journal.write('connected', dict(pid=42917))
        journal.write('lifecycle_state', dict(state='sample'))
        for phase in ('stale', 'still_stale', 'recovered'):
            journal.write('capture_health', dict(phase=phase, code='callback_busy', lifecycle='playing',
                          generation=1, gap_ms=3000, age_ms=2500))
        archive = record().to_dict()
        archive['event_status'] = 'finished'
        archive['statistics']['rows']['a']['event_coverage_complete'] = False
        history = BattleHistory(folder / 'history')
        saved = history.save(BattleRecord.from_dict(archive))
        journal.write('history_saved', dict(written=saved.written, battle_id=archive['battle_id']))
        journal.write('worker_stopped', dict(pending_history_count=0, cleanup_ok=True))
    with DesktopCaptureJournal(folder / 'performance' / 'fps', encoder=str, warn=fail,
            header=lambda *a, **k: header('game_fps'), debug_mode=True) as fps:
        target = SimpleNamespace(pid=42917, birth=1, serial='private-player', source='dxgi_present')
        for i in range(3600):
            fps.write('game_fps', _sample(i, target, 'ok', fps=20 if i % 10 == 0 else 60, duration_ms=1000))
    save_incident(folder / 'captures', 'f' * 32, datetime.now(timezone.utc).isoformat(), dict(
        mumu_exit='native_crash', mumu_signal='segv', mumu_evidence='both', mumu_stage='playing',
        mumu_observer='ready', mumu_android='12', mumu_module='unity', mumu_since_ready='5_to_30s',
        mumu_thread='observer', mumu_attach='repeat_in_worker', mumu_agent='reuse'))
    (folder / 'layout.json').write_text(json.dumps(dict(
        side_mode=True, multiplayer_enabled=False, huds=[], theme='people', number_units='western')))


def main():
    dll = ROOT / 'desktop/ArkDPS.Desktop.Tests/bin/Release/net10.0-windows/ArkDPS.Desktop.Tests.dll'
    with tempfile.TemporaryDirectory(prefix='ArkDPS-synthetic-') as folder:
        fixture(Path(folder))
        result = subprocess.run(['dotnet', str(dll), '--experience-journals', folder],
                                timeout=60, check=True, stdout=subprocess.PIPE)
        sys.stdout.buffer.write(result.stdout)
        if not any(line.startswith(b'PASS_EXPERIENCE_OFFLINE ') for line in result.stdout.splitlines()):
            raise RuntimeError('Missing experience client verification result. Rebuild the Release tests.')


if __name__ == '__main__':
    main()
