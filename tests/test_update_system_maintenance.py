"""Joint candidate maintenance evidence, using the existing fixed-input fixture."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys

import pytest

from test_game_maintenance import M, setup
from test_game_assets import write_snapshot

def test_joint_candidate_receipts(setup, tmp_path, monkeypatch):
    """Export a fixed-input maintenance matrix for the same source as CI packages."""
    import subprocess
    request, output, _, _ = setup
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=M.ROOT, text=True).strip()
    request['candidate_commit'] = head
    monkeypatch.setattr(M, '_candidate_commit', lambda: head)
    request['checks'] = [dict(name='display-regression', kind='offline', required=True,
        command=[sys.executable, '-m', 'pytest', 'tests/test_game_assets.py',
                 'tests/test_stage_names.py', '-q', '--assert=plain'], timeout=120)]
    reports, candidates = {}, {}
    def run(name, current):
        report = M.run(current, output / name)
        report_directory = Path(report['evidence_directory'])
        reports[name] = (report_directory / 'report.json').relative_to(tmp_path).as_posix()
        candidates[name] = Path(report['assets']['path']).relative_to(report_directory).as_posix()
        return report
    good = run('resource_only', request)
    assert good['asset_status'] == 'updated' and good['asset_coverage']['status'] == 'verified'
    lag = deepcopy(request)
    previous = tmp_path / 'old'
    write_snapshot(previous)
    lag.update(sources=[], previous_root=str(previous))
    lag.pop('expected')
    old = run('upstream_lag', lag)
    assert old['automation_status'] == 'completed_with_warnings'
    assert old['asset_coverage']['status'] == 'unverified'
    failed = deepcopy(request)
    failed['checks'] = [dict(name='intentional-failure', kind='offline', required=True,
        command=[sys.executable, '-c', "print('intentional required-check failure'); raise SystemExit(7)"])]
    bad = run('failed_check', failed)
    assert bad['stop_stage'] == 'validation' and bad['checks'][0]['exit_code'] == 7
    monkeypatch.setattr(M, '_layout', lambda _: dict(status='layout_review_needed'))
    unknown = run('unknown_layout', request)
    assert unknown['automation_status'] == 'blocked' and unknown['stop_stage'] == 'layout'
    index = tmp_path / 'joint-receipt.json'
    index.write_text(json.dumps(dict(source_head=head, scope='synthetic_layout_offline',
                                    reports=reports, candidates=candidates)), encoding='utf-8')
    spec = importlib.util.spec_from_file_location('joint_acceptance', M.ROOT / 'tools/verify_update_system.py')
    joint = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(joint)
    assert set(joint.maintenance(index, head)['scenarios']) == set(reports)
    # Preserve the original reports, including their now-stale runner paths.
    relocated = tmp_path.with_name(tmp_path.name + '-downloaded')
    tmp_path.rename(relocated)
    try:
        assert set(joint.maintenance(relocated / index.name, head)['scenarios']) == set(reports)
    finally:
        relocated.rename(tmp_path)
    # A PASS label cannot conceal publication, false coverage or a changed log.
    report_path = tmp_path / reports['upstream_lag']
    original = report_path.read_bytes()
    for field, value in [('publication_status', 'published'), ('candidate_commit', 'f' * 40),
                         ('asset_coverage', {'status': 'verified'})]:
        damaged = json.loads(original)
        damaged[field] = value
        report_path.write_text(json.dumps(damaged), encoding='utf-8')
        with pytest.raises(ValueError):
            joint.maintenance(index, head)
        report_path.write_bytes(original)
    log_name = next(iter(old['checks'][0]['logs']))
    log = report_path.parent / log_name
    original_log = log.read_bytes()
    log.write_bytes(b'changed log')
    with pytest.raises(ValueError, match='log changed'):
        joint.maintenance(index, head)
    log.write_bytes(original_log)
