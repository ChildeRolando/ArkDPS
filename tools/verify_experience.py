"""Verify the existing journal format through C# and the loopback receiver without any live source."""
from pathlib import Path
import json
import sys
import subprocess
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experience_service.store import database
from experience_service.receiver import LocalServer, Receiver


def fixture(folder):
    # The existing fixture collector contains no access to a device or a game.
    sys.path.append(str(ROOT / 'tests'))
    from test_battle_history import record
    from battle_history import BattleHistory, BattleRecord
    from desktop_audit import DesktopCaptureJournal
    from game_fps import _sample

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
    (folder / 'layout.json').write_text(json.dumps(dict(
        side_mode=True, multiplayer_enabled=False, huds=[], theme='people', number_units='western')))


def main():
    dll = ROOT / 'desktop/ArkDPS.Desktop.Tests/bin/Release/net10.0-windows/ArkDPS.Desktop.Tests.dll'
    seen, details = [], False
    with tempfile.TemporaryDirectory(prefix='ArkDPS-synthetic-') as folder:
        fixture(Path(folder))
        with database(Path(folder) / 'test.sqlite') as db, LocalServer(('127.0.0.1', 0), Receiver) as server:
            server.db = db
            server.timeout = 0.3
            with subprocess.Popen(['dotnet', str(dll), '--experience-loopback', str(server.server_port), folder]) as client:
                try:
                    for _ in range(120):
                        if client.poll() is not None:
                            break
                        server.handle_request()
                        size = db.execute('SELECT count(*) FROM reports').fetchone()[0]
                        record = db.execute('SELECT note, trace FROM feedback_details').fetchone()
                        if record and not details:
                            events = json.loads(record[1])
                            if (record[0] != '打开侧栏时帧率下降' or not any(e['event'] == 'stale' for e in events)
                                    or 'private-player' in record[1] or 'utc' in record[1]):
                                raise RuntimeError('Unexpected feedback details')
                            details = True
                        if size and not seen:
                            row = db.execute('SELECT counts_json FROM reports').fetchone()[0]
                            counts = json.loads(row)
                            expected = dict(coverage_incomplete=1, history_reviewed=1, connected=1,
                                            stale=1, recovered=1, pc_fps_high=3240, pc_fps_low=360)
                            if any(counts.get(k) != v for k, v in expected.items()) or 'private-player' in row:
                                raise RuntimeError('Unexpected summary')
                            seen.append(size)
                        if db.execute('SELECT count(*) FROM forgotten').fetchone()[0] == 2:
                            seen.append(size)
                            break
                    if (client.wait(timeout=10) or seen != [1, 0] or not details or record
                            or db.execute('SELECT count(*) FROM feedback').fetchone()[0]):
                        raise RuntimeError(f'Unexpected row counts {seen}')
                finally:
                    if client.poll() is None:
                        client.terminate()
            print('PASS_LOOPBACK report and diagnostic feedback received and independently erased')


if __name__ == '__main__':
    main()
