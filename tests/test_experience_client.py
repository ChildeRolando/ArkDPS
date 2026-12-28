"""Checks for the public experience contract and client performance boundary."""
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RULES = json.loads((ROOT / 'contracts/experience.json').read_bytes())


def test_unambiguous_group_ownership():
    counters = [v for group in RULES['groups'].values() for v in group['counters']]
    labels = [v for group in RULES['groups'].values() for v in group['labels']]
    assert len(set(labels + counters)) == len(labels + counters)


def test_no_experience_dependency_in_game_or_live_poll():
    root = Path(__file__).resolve().parents[1]
    for name in ('desktop_bridge.py', 'desktop_audit.py', 'collector.py', 'collection_session.py',
                 'battle_lifecycle.py', 'event_capture.py', 'game_fps.py', 'battle_history.py'):
        assert 'experience_service' not in (root / name).read_text(encoding='utf-8')
    app = root / 'desktop/ArkDPS.Desktop'
    for name in ('MainWindow.GameFps.cs', 'MainWindow.EventCapture.cs', 'BridgeClient.cs', 'PerformanceTimings.cs'):
        assert 'experience' not in (app / name).read_text(encoding='utf-8').lower()
    code = (app / 'MainWindow.xaml.cs').read_text(encoding='utf-8')
    calls = [line.strip() for line in code.splitlines() if 'experience' in line.lower()]
    assert len(calls) == 3
    assert calls[0] == 'StartExperience();' and 'experience.Finish(' in calls[-1]
    reducer = (app / 'ExperienceReducer.cs').read_text(encoding='utf-8')
    assert all(word not in reducer for word in ('BridgeClient', 'RequestAsync', 'Process.', 'Timer', 'HttpClient'))
