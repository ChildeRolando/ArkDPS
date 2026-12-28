"""Contract for selecting a staged build and running file-only journal replay."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import subprocess

import pytest

from acceptance.local_runtime import replay_sk5_package as replay


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    store = tmp_path / 'store'
    store.mkdir()
    candidate = store / 'same-tag.zip'
    candidate.write_bytes(b'test package')
    prepared = tmp_path / 'prepared'
    root = prepared / 'A/ArkDPS'
    (root / 'python').mkdir(parents=True)
    (root / 'collector').mkdir()
    files = {}
    for name in ['python/python.exe'] + ['collector/' + key + '.py' for key in replay.MODULES]:
        (root / name).write_text(name, encoding='utf-8')
        files[name] = replay.prep.file_sha256(root / name)
    raw = json.dumps({'A': {'ArkDPS': files}}).encode()
    (prepared / 'inventory.json').write_bytes(raw)
    monkeypatch.setattr(replay.prep, 'NEXT_BATTLE_INVENTORY_SHA256', hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(replay.prep, 'NEXT_BATTLE_CANDIDATE',
                        dict(head='test', sha256=replay.prep.file_sha256(candidate)))
    monkeypatch.setattr(replay.prep, 'package_identity', lambda *args: None)
    journal = store / 'journal.jsonl'
    journal.write_bytes(b'journal')
    return candidate, prepared, [journal], tmp_path / 'receipt'


def stub(monkeypatch, inputs, fault):
    candidate, prepared, journals, _ = inputs
    root = prepared / 'A/ArkDPS'

    def process(cmd, **kwargs):
        assert Path(cmd[0]) == root / 'python/python.exe' and kwargs['cwd'] == root
        assert cmd[1:4] == ['-I', '-B', '-S'] and '-c' in cmd
        assert kwargs['timeout'] > 0 and not kwargs.get('shell')
        if fault == 'timeout':
            raise subprocess.TimeoutExpired('replay', 120)
        if fault == 'failed':
            return SimpleNamespace(returncode=1, stderr=b'private data')
        if fault == 'changed':
            journals[0].write_bytes(b'other')
        if fault == 'package':
            candidate.write_bytes(b'wrong')
        modules = {key: replay.prep.file_sha256(root / ('collector/' + key + '.py'))
                   for key in replay.MODULES}
        if fault == 'module':
            modules.pop('stats_core')
        report = dict(modules=modules, samples=12, archives=0 if fault == 'empty' else 2)
        return SimpleNamespace(returncode=0, stdout=json.dumps(report))
    monkeypatch.setattr(replay.subprocess, 'run', process)


@pytest.mark.parametrize('fault', ['ok', 'module', 'failed', 'changed', 'timeout', 'package', 'empty', 'duplicate'])
def test_offline_report(monkeypatch, inputs, fault):
    stub(monkeypatch, inputs, fault)
    if fault == 'duplicate':
        inputs[2].append(inputs[2][0])
    assert replay.run(*inputs) == (0 if fault == 'ok' else 1)
    receipt = (inputs[3] / 'result.json').read_text(encoding='utf-8')
    assert 'private data' not in receipt
    data = json.loads(receipt)
    assert (data['status'] == 'replayed') == (fault == 'ok')
    assert data['actual_client_executions'] == 0
    assert not any(data[key] for key in ('consecutive_three_runs_verified', 'normal_terminal_pass',
                                         'whole_ticket_acceptance'))
    with pytest.raises(FileExistsError):
        replay.run(*inputs)


@pytest.mark.parametrize('fault', ['extra', 'archive', 'payload', 'manifest'])
def test_no_execution_for_mismatching_input(monkeypatch, inputs, fault):
    archive, prepared, _, _ = inputs
    path = dict(archive=archive, extra=prepared / 'A/ArkDPS/extra.py',
                payload=prepared / 'A/ArkDPS/collector/event_probe.py',
                manifest=prepared / 'inventory.json')[fault]
    path.write_bytes(b'modified')
    monkeypatch.setattr(replay.subprocess, 'run', lambda *args, **kwargs: pytest.fail('must not execute'))
    assert replay.run(*inputs) == 1
    assert json.loads((inputs[3] / 'result.json').read_bytes())['attempts'] == []


def test_no_output_in_evidence(inputs):
    for dest in [inputs[0].parent, inputs[1]]:
        with pytest.raises(ValueError):
            replay.run(*inputs[:3], dest / 'new')
        assert not (dest / 'new').exists()
