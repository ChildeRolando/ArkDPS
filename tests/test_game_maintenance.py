"""Fixed maintenance inputs exercise the real T02 API and check subprocesses."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import pytest

import game_assets
from test_game_assets import PNG, write_snapshot
from test_game_assets_update import lock

SPEC = importlib.util.spec_from_file_location(
    'run_game_maintenance', Path(__file__).resolve().parents[1] / 'tools/run_game_maintenance.py')
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)
PC_LAYOUT = M._layout
HEAD = 'a' * 40
NPC = 'npc_maintenance'


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(M, '_candidate_commit', lambda: HEAD)
    calls = []
    def layout(request):
        calls.append(request['target']['version'])
        return dict(status='known_layout', il2cpp_sha256='b' * 64, metadata_sha256='c' * 64)
    monkeypatch.setattr(M, '_layout', layout)
    source = lock(tmp_path, 'npc.json', 'units', {NPC: {'name': '维护 NPC'}}, category='npc')
    portrait = lock(tmp_path, 'npc.png', 'portrait', PNG, category='npc', id=NPC)
    script = tmp_path / 'check.py'
    count = tmp_path / 'count'
    # The script path is hashed; its counter is an output, not an input.
    script.write_text("from pathlib import Path\np=Path(__file__).with_name('count')\n"
                      "p.write_text(str(int(p.read_text())+1) if p.exists() else '1')\n"
                      "print('offline check executed')\n", encoding='utf-8')
    request = dict(platform='mumu', channel='official', candidate_commit=HEAD,
        target=dict(version='resource-1', resource_revision='res-1'),
        resource_evidence=dict(provider='owned-fixture', revision='res-1'),
        sources=[source, portrait],
        expected=dict(operator=[], summon=[], enemy=[], device=[], npc=[NPC], stage=[]),
        checks=[dict(name='offline', kind='offline', command=[sys.executable, str(script)])],
        live_reason='Display assets only; collection code and runtime behavior unchanged',
        uncovered=['Live battle mechanisms were not exercised'])
    request['resource_evidence']['expected_source'] = dict(
        provider='owned-fixture', revision='res-1', sha256=M._digest(request['expected']))
    return request, tmp_path / 'evidence', count, calls


@pytest.fixture
def pc_setup(setup, tmp_path, monkeypatch):
    from native_pc import probe_native_pc as pc
    request, output, count, _ = setup
    root = tmp_path / 'game'
    files = {
        'Arknights.exe': b'official exe', 'GameAssembly.dll': b'official dll',
        'Arknights_Data/il2cpp_data/Metadata/global-metadata.dat': b'metadata',
    }
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    fingerprints = {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}
    monkeypatch.setattr(pc, 'KNOWN_BUILDS', {pc.PC_2801_BUILD_ID: fingerprints})
    monkeypatch.setattr(pc, 'read_pe', lambda *args, **kwargs: (0x8664, b'header', b'x' * pc.CODE_SIZE))
    monkeypatch.setattr(M, '_layout', PC_LAYOUT)
    request.update(platform='pc', game_root=str(root))
    return request, output, count, root, fingerprints


@pytest.mark.parametrize('timing', ['after_layout', 'during_check'])
def test_pc_file_switch_invalidates_verified_layout_and_recovers(pc_setup, monkeypatch, timing):
    request, output, count, root, fingerprints = pc_setup
    original = PC_LAYOUT if timing == 'after_layout' else M._check
    def switch(*args):
        result = original(*args)
        (root / 'Arknights.exe').write_bytes(b'launcher switched the build')
        return result
    monkeypatch.setattr(M, '_layout' if timing == 'after_layout' else '_check', switch)
    with pytest.raises(ValueError, match='inputs changed'):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    state = M._json(state_path)
    assert state['inputs']['binary_files'] == fingerprints
    assert state['automation_status'] == 'blocked'
    assert state['phase'] == 'inputs_changed'
    assert not (state_path.parent / 'report.json').exists()
    assert not (state_path.parent / 'running.lock').exists()
    if timing == 'after_layout':
        assert not count.exists()
        assert 'assets' not in state
    monkeypatch.setattr(M, '_layout', PC_LAYOUT)
    if timing == 'during_check':
        monkeypatch.setattr(M, '_check', original)
    unknown = M.run(request, output)
    assert unknown['layout_status'] == 'layout_review_needed'
    assert unknown['automation_status'] == 'blocked'
    assert unknown['stop_stage'] == 'layout'
    assert unknown['identity'] != state['identity']
    (root / 'Arknights.exe').write_bytes(b'official exe')
    recovered = M.run(request, output)
    assert recovered['layout_status'] == 'known_layout'
    assert recovered['automation_status'] == 'completed'
    assert recovered['inputs']['binary_files'] == fingerprints


@pytest.mark.parametrize('changed', ['pc_binary', 'check_input', 'missing_check_input'])
def test_restored_inputs_rerun_checks_from_blocked_attempt(pc_setup, tmp_path, monkeypatch, changed):
    request, output, count, root, _ = pc_setup
    target = root / 'Arknights.exe' if changed == 'pc_binary' else tmp_path / 'check-input'
    if changed != 'pc_binary':
        target.write_bytes(b'original input')
        request['check_inputs'] = [str(target)]
    original_bytes = target.read_bytes()
    script = Path(request['checks'][0]['command'][1])
    script.write_text(script.read_text(encoding='utf-8') +
        f"target = Path({str(target)!r})\n"
        "observed = target.read_bytes() if target.exists() else None\n"
        "print(repr(observed))\n"
        "raise SystemExit(0 if observed in (b'changed during check', None) else 7)\n",
        encoding='utf-8')
    original_check = M._check
    def switch_then_check(*args):
        if changed == 'missing_check_input':
            target.unlink()
        else:
            target.write_bytes(b'changed during check')
        return original_check(*args)
    monkeypatch.setattr(M, '_check', switch_then_check)
    error = (pytest.raises(FileNotFoundError) if changed == 'missing_check_input'
             else pytest.raises(ValueError, match='inputs changed'))
    with error:
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    blocked = M._json(state_path)
    receipt = blocked['checks']['offline']
    assert blocked['phase'] == 'inputs_changed'
    assert blocked['automation_status'] == 'blocked'
    assert receipt['exit_code'] == 0
    assert not (state_path.parent / 'report.json').exists()
    logs = {name: (state_path.parent / name).read_bytes() for name in receipt['logs']}
    observed = b'None' if changed == 'missing_check_input' else b'changed during check'
    assert any(observed in content for content in logs.values())
    assert count.read_text() == '1'

    target.write_bytes(original_bytes)
    monkeypatch.setattr(M, '_check', original_check)
    recovered = M.run(request, output)
    assert recovered['identity'] == blocked['identity']
    assert count.read_text() == '2'  # Restoring the identity cannot restore an invalid receipt.
    assert recovered['automation_status'] == 'blocked'
    assert recovered['stop_stage'] == 'validation'
    assert recovered['checks'][0]['exit_code'] == 7
    assert recovered['assets']['path'] == blocked['assets']['path']
    assert receipt['invalidated_by'] == 'inputs_changed'
    assert not M._cached_check(receipt, state_path.parent)
    assert set(recovered['checks'][0]['logs']).isdisjoint(logs)
    assert all((state_path.parent / name).read_bytes() == content for name, content in logs.items())
    assert all(M._file(state_path.parent / name) == digest for name, digest in receipt['logs'].items())
    fresh = M.run(request, output.with_name('fresh-evidence'))
    assert fresh['identity'] == recovered['identity']
    assert fresh['automation_status'] == recovered['automation_status']
    assert fresh['checks'][0]['exit_code'] == recovered['checks'][0]['exit_code'] == 7
    assert count.read_text() == '3'


@pytest.mark.parametrize('changed', ['pc_binary', 'check_input'])
def test_each_check_rejects_input_drift_before_next_check_can_restore_it(
        pc_setup, tmp_path, changed):
    request, output, count, root, _ = pc_setup
    target = root / 'Arknights.exe' if changed == 'pc_binary' else tmp_path / 'check-input'
    if changed == 'check_input':
        target.write_bytes(b'original input')
        request['check_inputs'] = [str(target)]
    original_bytes = target.read_bytes()
    script = Path(request['checks'][0]['command'][1])
    script.write_text(script.read_text(encoding='utf-8') +
        f"target = Path({str(target)!r})\n"
        "if p.read_text() == '1':\n"
        "    target.write_bytes(b'changed during check')\n"
        "observed = target.read_bytes()\n"
        "print(repr(observed))\n"
        "raise SystemExit(0 if observed == b'changed during check' else 7)\n",
        encoding='utf-8')
    restore = tmp_path / 'restore.py'
    restored = tmp_path / 'restored'
    restore.write_text("from pathlib import Path\n"
        f"Path({str(target)!r}).write_bytes({original_bytes!r})\n"
        f"Path({str(restored)!r}).write_text('second check executed')\n",
        encoding='utf-8')
    request['checks'].append(dict(name='restore', kind='offline',
                                 command=[sys.executable, str(restore)]))

    with pytest.raises(ValueError, match='inputs changed'):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    blocked = M._json(state_path)
    receipt = blocked['checks']['offline']
    assert blocked['phase'] == 'inputs_changed'
    assert blocked['automation_status'] == 'blocked'
    assert receipt['exit_code'] == 0
    assert receipt['input_verification'] == 'pending'
    assert receipt['invalidated_by'] == 'inputs_changed'
    assert not M._cached_check(receipt, state_path.parent)
    assert not (state_path.parent / 'report.json').exists()
    assert not (state_path.parent / 'running.lock').exists()
    assert not restored.exists()  # The second subprocess must not hide the first one's drift.
    logs = {name: (state_path.parent / name).read_bytes() for name in receipt['logs']}
    assert any(b'changed during check' in content for content in logs.values())
    assert count.read_text() == '1'

    target.write_bytes(original_bytes)
    recovered = M.run(request, output)
    assert recovered['identity'] == blocked['identity']
    assert recovered['assets']['path'] == blocked['assets']['path']
    assert count.read_text() == '2'
    assert restored.exists()
    assert set(recovered['checks'][0]['logs']).isdisjoint(logs)
    assert all((state_path.parent / name).read_bytes() == content for name, content in logs.items())
    assert all(M._file(state_path.parent / name) == digest for name, digest in receipt['logs'].items())
    fresh = M.run(request, output.with_name('fresh-evidence'))
    assert fresh['identity'] == recovered['identity']
    for report in (recovered, fresh):
        assert report['automation_status'] == 'blocked'
        assert report['stop_stage'] == 'validation'
        assert report['checks'][0]['exit_code'] == 7
        assert report['checks'][1]['exit_code'] == 0
    assert count.read_text() == '3'


@pytest.mark.parametrize('changed', ['pc_binary', 'check_input'])
def test_interrupted_unverified_checks_rerun_after_inputs_are_restored(
        pc_setup, tmp_path, monkeypatch, capsys, changed):
    request, output, count, root, _ = pc_setup
    target = root / 'Arknights.exe' if changed == 'pc_binary' else tmp_path / 'check-input'
    if changed == 'check_input':
        target.write_bytes(b'original input')
        request['check_inputs'] = [str(target)]
    original_bytes = target.read_bytes()
    script = Path(request['checks'][0]['command'][1])
    script.write_text(script.read_text(encoding='utf-8') +
        f"observed = Path({str(target)!r}).read_bytes()\n"
        "print(repr(observed))\n"
        "raise SystemExit(0 if observed == b'changed during check' else 7)\n",
        encoding='utf-8')
    request['checks'].append(dict(name='after-first', kind='offline',
                                 command=[sys.executable, '-c', 'pass']))
    for source in request['sources']:
        source['local_path'] = str(source['local_path'])
    request_path = tmp_path / 'request.json'
    request_path.write_bytes(M._bytes(request))
    original_check = M._check
    def switch_then_check(check, directory, attempt):
        target.write_bytes(b'changed during check')
        return original_check(check, directory, attempt)
    original_save = M._save
    def interrupt_saved_check(path, value):
        original_save(path, value)
        # Stop after the actual receipt is durable, before its immediate input recheck.
        if value.get('phase') == 'validation' and value.get('checks', {}).get('offline'):
            raise KeyboardInterrupt()
    monkeypatch.setattr(M, '_check', switch_then_check)
    monkeypatch.setattr(M, '_save', interrupt_saved_check)
    with pytest.raises(KeyboardInterrupt):
        M.main([str(request_path), str(output)])
    state_path, = output.glob('*/state.json')
    interrupted = M._json(state_path)
    receipt = interrupted['checks']['offline']
    assert interrupted['phase'] == 'validation'
    assert interrupted['automation_status'] == 'running'
    assert receipt['exit_code'] == 0
    assert receipt['status'] == 'passed'
    assert not (state_path.parent / 'report.json').exists()
    assert not (state_path.parent / 'running.lock').exists()
    logs = {name: (state_path.parent / name).read_bytes() for name in receipt['logs']}
    assert any(b'changed during check' in content for content in logs.values())
    assert count.read_text() == '1'

    target.write_bytes(original_bytes)
    monkeypatch.setattr(M, '_check', original_check)
    monkeypatch.setattr(M, '_save', original_save)
    assert M.main([str(request_path), str(output)]) == 1
    recovered = json.loads(capsys.readouterr().out)
    assert recovered['identity'] == interrupted['identity']
    assert recovered['automation_status'] == 'blocked'
    assert recovered['stop_stage'] == 'validation'
    assert recovered['checks'][0]['exit_code'] == 7
    assert count.read_text() == '2'
    assert recovered['assets']['path'] == interrupted['assets']['path']
    assert not M._cached_check(receipt, state_path.parent)
    assert set(recovered['checks'][0]['logs']).isdisjoint(logs)
    assert all((state_path.parent / name).read_bytes() == content for name, content in logs.items())
    assert all(M._file(state_path.parent / name) == digest for name, digest in receipt['logs'].items())
    assert M.main([str(request_path), str(output.with_name('fresh-evidence'))]) == 1
    fresh = json.loads(capsys.readouterr().out)
    assert fresh['identity'] == recovered['identity']
    assert fresh['automation_status'] == recovered['automation_status']
    assert fresh['checks'][0]['exit_code'] == recovered['checks'][0]['exit_code'] == 7
    assert count.read_text() == '3'
    assert receipt['input_verification'] == 'pending'
    assert recovered['checks'][0]['input_verification'] == 'verified'


def test_pytest_addopts_invalidates_default_check_receipt(setup, tmp_path, monkeypatch):
    request, output, _, _ = setup
    request.pop('checks')
    test_file = tmp_path / 'test_filter.py'
    test_file.write_text('def test_selected():\n    assert True\n', encoding='utf-8')
    # CI checkout and temporary fixture can be on different Windows drives.
    # Keep pytest's collection root inside this fixture instead of a drive root.
    monkeypatch.setattr(M, 'DEFAULT_TESTS', ['--rootdir', str(tmp_path), str(test_file)])
    monkeypatch.setenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', '1')
    monkeypatch.setenv('PYTEST_ADDOPTS', '--assert=plain -k test_selected')
    first = M.run(request, output)
    assert first['automation_status'] == 'completed', (first, {
        name: (Path(first['evidence_directory']) / name).read_text(encoding='utf-8', errors='replace')
        for check in first['checks'] for name in check['logs']})
    monkeypatch.setenv('PYTEST_ADDOPTS', '--assert=plain -k no_such_test')
    second = M.run(request, output)
    assert second['identity'] != first['identity']
    assert second['automation_status'] == 'blocked'
    assert second['stop_stage'] == 'validation'
    assert second['checks'][0]['exit_code'] == 5
    assert second['checks'][0]['environment']['PYTEST_ADDOPTS'] == '--assert=plain -k no_such_test'
    assert M._json(Path(first['evidence_directory']) / 'report.json') == first


@pytest.mark.parametrize('name', ['PYTEST_PLUGINS', 'ARKDPS_FIXTURE_MODE'])
def test_declared_check_environment_invalidates_receipt(setup, monkeypatch, name):
    request, output, count, _ = setup
    request['checks'][0]['environment_inputs'] = ['ARKDPS_FIXTURE_MODE']
    monkeypatch.delenv(name, raising=False)
    first = M.run(request, output)
    monkeypatch.setenv(name, 'changed')
    second = M.run(request, output)
    assert second['identity'] != first['identity']
    assert count.read_text() == '2'
    assert second['checks'][0]['environment'][name] == 'changed'


@pytest.mark.parametrize('missing', ['resource_evidence', 'resource_revision', 'expected_source'])
def test_missing_resource_target_evidence_keeps_coverage_unconfirmed(setup, missing):
    request, output, count, _ = setup
    complete_request = deepcopy(request)
    if missing == 'resource_evidence':
        request.pop('resource_evidence')
    elif missing == 'resource_revision':
        request['target'].pop('resource_revision')
    else:
        request['resource_evidence'].pop('expected_source', None)
    report = M.run(request, output)
    assert report['automation_status'] == 'completed_with_warnings'
    assert report['asset_coverage']['status'] == 'unverified'
    assert report['assets']['coverage'] == report['asset_coverage']
    assert all(item['expected'] is None for item in report['asset_coverage']['categories'].values())
    assert report['resource_coverage_evidence']['status'] == 'unverified'
    assert report['maintenance_warnings']
    assert report['warning_audience'] == 'developer_maintainer_only'
    assert count.read_text() == '1'
    recovered = M.run(complete_request, output)
    assert recovered['identity'] != report['identity']
    assert recovered['automation_status'] == 'completed'
    assert recovered['asset_coverage']['status'] == 'verified'
    assert count.read_text() == '2'


@pytest.mark.parametrize('changed', ['revision', 'list_digest'])
def test_resource_provenance_must_match_target_and_expected_list(setup, changed):
    request, output, _, _ = setup
    if changed == 'revision':
        request['resource_evidence']['revision'] = 'different-resource-target'
    else:
        request['resource_evidence']['expected_source']['sha256'] = '0' * 64
    report = M.run(request, output)
    assert report['asset_coverage']['status'] == 'unverified'
    assert report['automation_status'] == 'completed_with_warnings'
    assert report['resource_coverage_evidence']['missing']


def test_check_environment_is_rechecked_before_completion(setup, monkeypatch):
    request, output, _, _ = setup
    monkeypatch.setenv('PYTEST_ADDOPTS', '-k first')
    original = M._check
    def check(*args):
        receipt = original(*args)
        monkeypatch.setenv('PYTEST_ADDOPTS', '-k second')
        return receipt
    monkeypatch.setattr(M, '_check', check)
    with pytest.raises(ValueError, match='inputs changed'):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    state = M._json(state_path)
    assert state['checks']['offline']['environment']['PYTEST_ADDOPTS'] == '-k first'
    assert state['automation_status'] == 'blocked'
    assert not (state_path.parent / 'report.json').exists()


def test_known_layout_resource_only_update_and_same_input_recovery(setup):
    request, output, count, calls = setup
    first = M.run(request, output)
    assert first['automation_status'] == 'completed'
    assert first['layout_status'] == 'known_layout'
    assert first['asset_status'] == 'updated'
    assert first['asset_coverage']['status'] == 'verified'
    assert first['review_status'] == 'pending_review'
    assert first['publication_status'] == 'not_published'
    candidate = Path(first['assets']['path']).parents[1]
    assert game_assets.load_snapshot(candidate).resolve_unit(NPC).name == '维护 NPC'
    again = M.run(request, output)
    assert again['identity'] == first['identity']
    assert count.read_text() == '1'
    assert len(calls) == 2  # Layout is freshly checked, even when assets can be reused.
    assert first['assets']['path'] == again['assets']['path']
    assert M._json(Path(again['evidence_directory']) / 'report.json') == again
    changed = deepcopy(request)
    changed['previous_root'] = str(candidate)
    changed['target']['resource_revision'] = 'res-2'
    changed['resource_evidence']['revision'] = 'res-2'
    changed['resource_evidence']['expected_source']['revision'] = 'res-2'
    changed['sources'][0] = lock(output.parent, 'new-npc.json', 'units',
                                {NPC: '纯资源更新后的名称'}, category='npc')
    second = M.run(changed, output)
    assert second['identity'] != first['identity']
    assert second['automation_status'] == 'completed'
    assert second['asset_status'] == 'updated'
    assert second['asset_coverage']['status'] == 'verified'
    assert second['layout'] == first['layout']
    assert game_assets.load_snapshot(Path(second['assets']['path']).parents[1]).resolve_unit(
        NPC).name == '纯资源更新后的名称'
    assert count.read_text() == '2'


def test_unknown_coverage_and_upstream_lag_are_completed_with_warning(setup, tmp_path):
    request, output, _, _ = setup
    old = tmp_path / 'old'
    write_snapshot(old)
    request.update(previous_root=str(old), sources=[])
    request.pop('expected')
    before = M._tree(old / 'assets')
    report = M.run(request, output)
    assert report['automation_status'] == 'completed_with_warnings'
    assert report['asset_status'] == 'degraded'
    assert report['asset_coverage']['status'] == 'unverified'
    assert all(c['expected'] is None for c in report['asset_coverage']['categories'].values())
    assert report['assets']['fallback']['kind'] == 'previous_snapshot'
    assert report['assets']['fallback']['version']
    assert M._tree(old / 'assets') == before
    assert report['warning_audience'] == 'developer_maintainer_only'


@pytest.mark.parametrize('old', [False, True])
def test_unavailable_upstream_degrades_then_retries_same_lock(setup, tmp_path, old):
    request, output, count, _ = setup
    if old:
        previous = tmp_path / 'old'
        write_snapshot(previous)
        request['previous_root'] = str(previous)
    raw = Path(request['sources'][0]['local_path']).read_bytes()
    Path(request['sources'][0]['local_path']).unlink()
    report = M.run(request, output)
    assert report['automation_status'] == 'completed_with_warnings'
    assert report['asset_status'] == 'degraded'
    assert report['assets']['fallback']['kind'] == ('previous_snapshot' if old else 'empty_catalog')
    assert any(w['code'] == 'source_unverified' for w in report['assets']['warnings'])
    Path(request['sources'][0]['local_path']).write_bytes(raw)
    repaired = M.run(request, output)
    assert repaired['identity'] != report['identity']
    assert repaired['asset_status'] != 'failed'
    assert count.read_text() == '2'


@pytest.mark.parametrize('layout', ['layout_review_needed', 'check_failed', 'unsupported'])
def test_layout_gate_cannot_be_hidden_by_asset_success(setup, monkeypatch, layout):
    request, output, _, _ = setup
    monkeypatch.setattr(M, '_layout', lambda _: dict(status=layout))
    report = M.run(request, output)
    assert report['asset_status'] == 'updated'
    assert report['automation_status'] == 'blocked'
    assert report['stop_stage'] == 'layout'
    assert report['publication_status'] == 'not_published'


def test_required_check_failure_preserves_logs_and_retries(setup):
    request, output, count, _ = setup
    script = Path(request['checks'][0]['command'][1])
    script.write_text(script.read_text() + "raise SystemExit(7 if p.read_text() == '1' else 0)\n")
    first = M.run(request, output)
    assert first['automation_status'] == 'blocked'
    assert first['validation_status'] == 'failed'
    assert first['stop_stage'] == 'validation'
    assert first['checks'][0]['exit_code'] == 7
    assert all((Path(first['evidence_directory']) / file).exists() for file in first['checks'][0]['logs'])
    second = M.run(request, output)
    assert second['identity'] == first['identity']
    assert second['automation_status'] == 'completed'
    assert second['assets']['path'] == first['assets']['path']
    assert count.read_text() == '2'


def test_interrupt_after_assets_recovers_validated_candidate(setup, monkeypatch):
    request, output, count, _ = setup
    original = M._check
    monkeypatch.setattr(M, '_check', lambda *args: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    state = M._json(state_path)
    assert state['phase'] == 'validation'
    assert not (state_path.parent / 'running.lock').exists()
    monkeypatch.setattr(M, '_check', original)
    report = M.run(request, output)
    assert report['assets']['path'] == state['assets']['path']
    assert report['automation_status'] == 'completed'
    assert count.read_text() == '1'


@pytest.mark.parametrize('restore_before_return', [False, True])
def test_drifted_previous_snapshot_is_not_reused_after_restore(
        setup, tmp_path, monkeypatch, restore_before_return):
    request, output, count, _ = setup
    previous = tmp_path / 'previous'
    original_version = write_snapshot(previous, name='Original fallback name')
    original_files = {p: p.read_bytes() for p in previous.rglob('*') if p.is_file()}
    request.update(previous_root=str(previous), sources=[])
    generate = M.update_game_assets

    def restore():
        for path, content in original_files.items():
            path.write_bytes(content)

    def changed_snapshot(*args, **kwargs):
        write_snapshot(previous, name='Changed fallback name')
        result = generate(*args, **kwargs)
        if restore_before_return:
            restore()
        return result

    monkeypatch.setattr(M, 'update_game_assets', changed_snapshot)
    with pytest.raises(ValueError, match='inputs changed'):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    rejected = M._json(state_path)
    rejected_candidate = state_path.parent / rejected['asset_directory']
    assert rejected['automation_status'] == 'blocked'
    assert rejected['assets']['fallback']['manifest_sha256'] != original_version
    assert game_assets.load_snapshot(rejected_candidate).resolve_unit(
        'char_002_amiya').name == 'Changed fallback name'
    assert not (state_path.parent / 'report.json').exists()
    restore()
    monkeypatch.setattr(M, 'update_game_assets', generate)
    recovered = M.run(request, output)
    fresh = M.run(request, tmp_path / 'fresh')
    assert recovered['identity'] == rejected['identity'] == fresh['identity']
    assert recovered['assets']['path'] != rejected['assets']['path']
    assert recovered['assets']['fallback']['manifest_sha256'] == original_version
    assert recovered['assets']['manifest_sha256'] == fresh['assets']['manifest_sha256']
    for report in (recovered, fresh):
        candidate = Path(report['assets']['path']).parents[1]
        assert game_assets.load_snapshot(candidate).resolve_unit(
            'char_002_amiya').name == 'Original fallback name'
        assert report['automation_status'] == 'completed_with_warnings'
    assert M.run(request, output)['assets']['path'] == recovered['assets']['path']
    assert count.read_text() == '2'
    assert M._tree(rejected_candidate) == rejected['asset_files']


@pytest.mark.parametrize('damage', ['missing', 'corrupt'])
@pytest.mark.parametrize('backup', [False, True])
def test_transient_previous_snapshot_selection_is_rejected_before_checks(
        setup, tmp_path, monkeypatch, damage, backup):
    request, output, count, _ = setup
    previous = tmp_path / 'previous'
    original_version = write_snapshot(previous, name='Original fallback name')
    if backup:
        write_snapshot(previous, previous=True, name='Backup fallback name')
    manifest = previous / game_assets.MANIFESTS[0]
    original = manifest.read_bytes()
    request.update(previous_root=str(previous), sources=[])
    generate = M.update_game_assets

    def transient_selection(*args, **kwargs):
        if damage == 'missing':
            manifest.unlink()
        else:
            manifest.write_bytes(b'corrupt manifest')
        try:
            return generate(*args, **kwargs)
        finally:
            manifest.write_bytes(original)

    monkeypatch.setattr(M, 'update_game_assets', transient_selection)
    with pytest.raises(ValueError, match='inputs changed'):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    rejected = M._json(state_path)
    rejected_candidate = state_path.parent / rejected['asset_directory']
    assert rejected['automation_status'] == 'blocked'
    assert rejected['asset_input_verification'] == 'pending'
    assert rejected['checks'] == {}
    assert not count.exists()
    assert not (state_path.parent / 'report.json').exists()
    assert rejected['assets']['fallback']['kind'] == (
        'previous_snapshot' if backup else 'empty_catalog')
    assert rejected['assets']['fallback']['manifest_sha256'] != original_version
    assert game_assets.load_snapshot(rejected_candidate).resolve_unit('char_002_amiya').name == (
        'Backup fallback name' if backup else 'char_002_amiya')

    monkeypatch.setattr(M, 'update_game_assets', generate)
    recovered = M.run(request, output)
    fresh = M.run(request, tmp_path / 'fresh')
    assert recovered['identity'] == rejected['identity'] == fresh['identity']
    assert recovered['assets']['path'] != rejected['assets']['path']
    assert recovered['assets']['manifest_sha256'] == fresh['assets']['manifest_sha256']
    for report in (recovered, fresh):
        assert report['assets']['fallback']['manifest_sha256'] == original_version
        assert game_assets.load_snapshot(Path(report['assets']['path']).parents[1]).resolve_unit(
            'char_002_amiya').name == 'Original fallback name'
        assert report['automation_status'] == 'completed_with_warnings'
    assert M.run(request, output)['assets']['path'] == recovered['assets']['path']
    assert count.read_text() == '2'
    assert M._tree(rejected_candidate) == rejected['asset_files']


@pytest.mark.parametrize('original_state', ['missing', 'corrupt'])
@pytest.mark.parametrize('backup', [False, True])
def test_transient_primary_validation_change_rejects_same_fallback(
        setup, tmp_path, monkeypatch, original_state, backup):
    request, output, count, _ = setup
    previous = tmp_path / 'previous'
    request.update(previous_root=str(previous), sources=[],
                   expected={category: [] for category in request['expected']})
    request['resource_evidence']['expected_source']['sha256'] = M._digest(request['expected'])
    generate = M.update_game_assets
    if backup:
        # A complete empty fixture isolates invalid_previous and completion status.
        result = generate(request['target'], [], previous, expected=request['expected'])
        assert result['status'] == 'updated'
        (previous / game_assets.MANIFESTS[0]).rename(previous / game_assets.MANIFESTS[1])
    manifest = previous / game_assets.MANIFESTS[0]
    manifest.parent.mkdir(parents=True, exist_ok=True)
    corrupt = b'corrupt manifest'

    def set_primary(state):
        if state == 'missing':
            manifest.unlink(missing_ok=True)
        else:
            manifest.write_bytes(corrupt)

    set_primary(original_state)

    def transient_validation(*args, **kwargs):
        set_primary('corrupt' if original_state == 'missing' else 'missing')
        try:
            return generate(*args, **kwargs)
        finally:
            set_primary(original_state)

    monkeypatch.setattr(M, 'update_game_assets', transient_validation)
    with pytest.raises(ValueError, match='inputs changed'):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    rejected = M._json(state_path)
    rejected_candidate = state_path.parent / rejected['asset_directory']
    assert rejected['phase'] == 'inputs_changed'
    assert rejected['automation_status'] == 'blocked'
    assert rejected['asset_input_verification'] == 'pending'
    assert rejected['checks'] == {}
    assert not count.exists()
    assert not (state_path.parent / 'report.json').exists()
    assert not (state_path.parent / 'running.lock').exists()
    # The selected snapshot is identical; its validation context is the changed input.
    for key in ('kind', 'path', 'version', 'manifest_sha256'):
        assert rejected['assets']['fallback'][key] == rejected['inputs']['previous_selection'][key]

    monkeypatch.setattr(M, 'update_game_assets', generate)
    recovered = M.run(request, output)
    fresh = M.run(request, tmp_path / 'fresh')
    assert recovered['identity'] == rejected['identity'] == fresh['identity']
    assert recovered['assets']['path'] != rejected['assets']['path']
    for key in ('manifest_sha256', 'fallback', 'warnings', 'differences'):
        assert recovered['assets'][key] == fresh['assets'][key]
    for report in (recovered, fresh):
        assert report['inputs']['previous_selection'] == report['assets']['fallback']
        assert report['assets']['fallback']['validation'] == dict(
            invalid=not backup, primary_invalid=original_state == 'corrupt')
        assert any(w['code'] == 'invalid_previous' for w in report['assets']['warnings']) == (
            not backup or original_state == 'corrupt')
        assert report['automation_status'] == (
            'completed' if backup and original_state == 'missing' else 'completed_with_warnings')
        assert (report['assets']['manifest_sha256'] != rejected['assets']['manifest_sha256']) == backup
    reused = M.run(request, output)
    assert reused['assets']['path'] == recovered['assets']['path']
    assert reused['checks'] == recovered['checks']
    assert count.read_text() == '2'
    assert M._tree(rejected_candidate) == rejected['asset_files']


@pytest.mark.parametrize('damage', ['missing', 'corrupt'])
@pytest.mark.parametrize('backup', [False, True])
def test_stable_previous_snapshot_degradation_remains_reusable(
        setup, tmp_path, damage, backup):
    request, output, count, _ = setup
    previous = tmp_path / 'previous'
    write_snapshot(previous, name='Unavailable primary')
    if backup:
        write_snapshot(previous, previous=True, name='Stable backup')
    manifest = previous / game_assets.MANIFESTS[0]
    if damage == 'missing':
        manifest.unlink()
    else:
        manifest.write_bytes(b'corrupt manifest')
    request.update(previous_root=str(previous), sources=[])
    first = M.run(request, output)
    second = M.run(request, output)
    assert first['assets']['fallback']['kind'] == (
        'previous_snapshot' if backup else 'empty_catalog')
    assert first['inputs']['previous_selection'] == first['assets']['fallback']
    assert first['assets']['path'] == second['assets']['path']
    assert first['checks'] == second['checks']
    assert first['automation_status'] == second['automation_status'] == 'completed_with_warnings'
    assert game_assets.load_snapshot(Path(first['assets']['path']).parents[1]).resolve_unit(
        'char_002_amiya').name == ('Stable backup' if backup else 'char_002_amiya')
    assert count.read_text() == '1'


def test_interrupted_asset_input_verification_regenerates_candidate(setup, monkeypatch):
    request, output, count, _ = setup
    save = M._save

    def interrupt_after_candidate_save(path, value):
        save(path, value)
        if path.name == 'state.json' and value.get('phase') == 'assets' and value.get('assets'):
            raise KeyboardInterrupt()

    monkeypatch.setattr(M, '_save', interrupt_after_candidate_save)
    with pytest.raises(KeyboardInterrupt):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    interrupted = M._json(state_path)
    assert not count.exists()
    monkeypatch.setattr(M, '_save', save)
    recovered = M.run(request, output)
    assert recovered['assets']['path'] != interrupted['assets']['path']
    assert recovered['assets']['manifest_sha256'] == interrupted['assets']['manifest_sha256']
    assert recovered['automation_status'] == 'completed'
    assert count.read_text() == '1'
    assert M._tree(state_path.parent / interrupted['asset_directory']) == interrupted['asset_files']


def test_legacy_candidate_without_asset_input_verification_is_regenerated(setup):
    request, output, count, _ = setup
    first = M.run(request, output)
    state_path = Path(first['evidence_directory']) / 'state.json'
    state = M._json(state_path)
    state.pop('asset_input_verification', None)
    M._save(state_path, state)
    recovered = M.run(request, output)
    assert recovered['assets']['path'] != first['assets']['path']
    assert recovered['assets']['manifest_sha256'] == first['assets']['manifest_sha256']
    assert recovered['automation_status'] == 'completed'
    assert count.read_text() == '2'


def test_check_reuse_requires_atomic_final_verification_save(setup, monkeypatch):
    request, output, count, _ = setup
    original_save = M._save
    def interrupt_final_save(path, value):
        if path.name == 'state.json' and value.get('phase') == 'complete':
            raise KeyboardInterrupt()
        original_save(path, value)
    monkeypatch.setattr(M, '_save', interrupt_final_save)
    with pytest.raises(KeyboardInterrupt):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    state = M._json(state_path)
    receipt = state['checks']['offline']
    assert receipt['status'] == 'passed'
    assert receipt['input_verification'] == 'pending'
    assert not M._cached_check(receipt, state_path.parent)
    assert count.read_text() == '1'
    monkeypatch.setattr(M, '_save', original_save)
    recovered = M.run(request, output)
    assert recovered['assets']['path'] == state['assets']['path']
    assert recovered['automation_status'] == 'completed'
    assert count.read_text() == '2'
    verified = M._json(state_path)['checks']['offline']
    assert verified['input_verification'] == 'verified'
    assert M._cached_check(verified, state_path.parent)
    assert M.run(request, output)['automation_status'] == 'completed'
    assert count.read_text() == '2'


def test_legacy_receipt_without_input_verification_is_rechecked(setup):
    request, output, count, _ = setup
    first = M.run(request, output)
    state_path = Path(first['evidence_directory']) / 'state.json'
    state = M._json(state_path)
    state['checks']['offline'].pop('input_verification')
    M._save(state_path, state)
    assert M.run(request, output)['automation_status'] == 'completed'
    assert count.read_text() == '2'


@pytest.mark.parametrize('changed', ['candidate', 'source_lock', 'source_bytes', 'previous',
                                    'revisions', 'expected', 'parameters', 'check_input'])
def test_every_bound_input_invalidates_downstream_results(setup, tmp_path, monkeypatch, changed):
    request, output, count, _ = setup
    old = tmp_path / 'old'
    write_snapshot(old)
    request['previous_root'] = str(old)
    extra = tmp_path / 'external-check-input'
    extra.write_text('first')
    request['check_inputs'] = [str(extra)]
    first = M.run(request, output)
    original = deepcopy(request)
    if changed == 'candidate':
        request['candidate_commit'] = 'd' * 40
        monkeypatch.setattr(M, '_candidate_commit', lambda: 'd' * 40)
    elif changed == 'source_lock':
        request['sources'][0]['revision'] = 'new-locked-revision'
    elif changed == 'source_bytes':
        Path(request['sources'][0]['local_path']).write_bytes(b'changed without updating lock')
    elif changed == 'previous':
        # Opaque old snapshot bytes bind identity even if the old manifest is now invalid.
        (old / 'assets' / 'game-assets.json').write_text('{}')
    elif changed == 'revisions':
        request['revisions'] = dict(version='review-2', edits=[])
    elif changed == 'expected':
        request.pop('expected')
    elif changed == 'parameters':
        request['checks'][0]['timeout'] = 301
    else:
        extra.write_text('second')
    second = M.run(request, output)
    assert second['identity'] != first['identity'], changed
    assert count.read_text() == '2'
    assert request != original or changed in ('source_bytes', 'previous', 'check_input')
    assert second['publication_status'] == 'not_published'


@pytest.mark.parametrize('artifact', ['candidate', 'log'])
def test_tampered_cached_artifacts_are_not_reused(setup, artifact):
    request, output, count, _ = setup
    first = M.run(request, output)
    directory = Path(first['evidence_directory'])
    if artifact == 'candidate':
        Path(first['assets']['path']).write_text('{}')
    else:
        (directory / next(iter(first['checks'][0]['logs']))).write_text('tampered')
    second = M.run(request, output)
    assert second['automation_status'] == 'completed'
    assert count.read_text() == '2'
    if artifact == 'candidate':
        assert second['assets']['path'] != first['assets']['path']


def test_transient_remote_source_failure_retries_even_if_identity_unchanged(setup, monkeypatch):
    request, output, _, _ = setup
    import game_assets_update
    original = game_assets_update.read_source
    lock_name = request['sources'][0]['name']
    def unavailable(source):
        if source['name'] == lock_name:
            raise OSError('transient source failure')
        return original(source)
    monkeypatch.setattr(game_assets_update, 'read_source', unavailable)
    first = M.run(request, output)
    assert first['asset_status'] == 'degraded'
    monkeypatch.setattr(game_assets_update, 'read_source', original)
    second = M.run(request, output)
    assert second['identity'] == first['identity']
    assert second['automation_status'] == 'completed'


def test_inputs_changing_during_validation_do_not_get_completion_receipt(setup, monkeypatch):
    request, output, _, _ = setup
    original = M._check
    def check(*args):
        report = original(*args)
        Path(request['sources'][0]['local_path']).write_bytes(b'changed during regression')
        return report
    monkeypatch.setattr(M, '_check', check)
    with pytest.raises(ValueError, match='inputs changed'):
        M.run(request, output)
    state, = output.glob('*/state.json')
    assert M._json(state)['automation_status'] == 'blocked'
    assert not (state.parent / 'report.json').exists()


def test_live_gate_and_scope_are_explicit(setup):
    request, output, _, _ = setup
    request['live_required'] = True
    with pytest.raises(ValueError, match='runtime evidence'):
        M.run(request, output)
    request['checks'].append(dict(name='live', kind='live', command=[sys.executable, '-c', 'pass']))
    with pytest.raises(ValueError, match='isolated'):
        M.run(request, output)
    request['isolated_test_instance'] = True
    report = M.run(request, output)
    assert report['live_validation']['executed'] == ['live']
    request['channel'] = 'bilibili'
    with pytest.raises(ValueError, match='unsupported'):
        M.run(request, output)


@pytest.mark.parametrize('channel,bilibili,known', [
    ('official', False, True), ('bilibili', True, True),
    ('official', True, False), ('bilibili', False, False)])
def test_pc_uses_existing_complete_build_registry(monkeypatch, tmp_path, channel, bilibili, known):
    from native_pc import probe_native_pc as pc
    build = dict(known_build=True, source_build=(
        pc.BILIBILI_2801_BUILD_ID if bilibili else pc.PC_2801_BUILD_ID), files=[])
    monkeypatch.setattr(pc, 'verify_build', lambda root: (build, None))
    result = M._layout(dict(platform='pc', channel=channel, game_root=str(tmp_path)))
    assert result['status'] == ('known_layout' if known else 'layout_review_needed')
    assert result['source_build'] == build['source_build']


def test_cli_resolves_inputs_and_exit_codes(setup, monkeypatch, tmp_path, capsys):
    request, output, _, _ = setup
    for source in request['sources']:
        source['local_path'] = Path(source['local_path']).name
    path = tmp_path / 'request.json'
    path.write_bytes(M._bytes(request))
    assert M.main([str(path), str(output)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['candidate_commit'] == HEAD
    assert report['assets']['manifest_sha256']
    monkeypatch.setattr(M, '_layout', lambda _: dict(status='layout_review_needed'))
    assert M.main([str(path), str(output)]) == 1
    assert json.loads(capsys.readouterr().out)['stop_stage'] == 'layout'


def test_restart_does_not_leave_previous_completion_report_during_interruption(setup, monkeypatch):
    request, output, _, _ = setup
    first = M.run(request, output)
    directory = Path(first['evidence_directory'])
    (directory / next(iter(first['checks'][0]['logs']))).write_text('invalidate the log')
    monkeypatch.setattr(M, '_check', lambda *args: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        M.run(request, output)
    assert not (directory / 'report.json').exists()
    assert not (directory / 'report.md').exists()
    previous, = directory.glob('previous-*-report.json')
    assert M._json(previous)['automation_status'] == 'completed'
    assert M._json(directory / 'state.json')['automation_status'] == 'running'


def test_check_cannot_mutate_candidate_then_claim_success(setup, monkeypatch):
    request, output, _, _ = setup
    original = M._check
    def check(spec, directory, attempt):
        report = original(spec, directory, attempt)
        state = M._json(directory / 'state.json')
        Path(state['assets']['path']).write_text('{}')
        return report
    monkeypatch.setattr(M, '_check', check)
    with pytest.raises(ValueError, match='candidate changed'):
        M.run(request, output)
    state, = output.glob('*/state.json')
    assert M._json(state)['phase'] == 'candidate_changed'
    assert not (state.parent / 'report.json').exists()


def test_restored_candidate_reruns_checks_from_blocked_attempt(setup, monkeypatch):
    request, output, count, _ = setup
    script = Path(request['checks'][0]['command'][1])
    script.write_text(script.read_text(encoding='utf-8') +
        "import json\n"
        f"state_path, = Path({str(output)!r}).glob('*/state.json')\n"
        "state = json.loads(state_path.read_text(encoding='utf-8'))\n"
        "observed = Path(state['assets']['path']).read_bytes()\n"
        "print(repr(observed))\n"
        "raise SystemExit(0 if observed == b'{}' else 7)\n", encoding='utf-8')
    original = M._check
    saved = {}
    def mutate_then_check(spec, directory, attempt):
        manifest = Path(M._json(directory / 'state.json')['assets']['path'])
        saved.update(path=manifest, content=manifest.read_bytes())
        manifest.write_bytes(b'{}')
        return original(spec, directory, attempt)
    monkeypatch.setattr(M, '_check', mutate_then_check)
    with pytest.raises(ValueError, match='candidate changed'):
        M.run(request, output)
    state_path, = output.glob('*/state.json')
    blocked = M._json(state_path)
    receipt = blocked['checks']['offline']
    assert blocked['phase'] == 'candidate_changed'
    assert blocked['automation_status'] == 'blocked'
    assert receipt['exit_code'] == 0
    assert not (state_path.parent / 'report.json').exists()
    saved['path'].write_bytes(saved['content'])
    monkeypatch.setattr(M, '_check', original)
    recovered = M.run(request, output)
    assert count.read_text() == '2'
    assert recovered['identity'] == blocked['identity']
    assert recovered['assets']['path'] == blocked['assets']['path']
    assert recovered['automation_status'] == 'blocked'
    assert recovered['stop_stage'] == 'validation'
    assert recovered['checks'][0]['exit_code'] == 7
    assert receipt['invalidated_by'] == 'candidate_changed'
    assert all(M._file(state_path.parent / name) == digest for name, digest in receipt['logs'].items())


def test_unchanged_assets_still_get_independent_receipt(setup):
    request, output, _, _ = setup
    first = M.run(request, output)
    request['previous_root'] = str(Path(first['assets']['path']).parents[1])
    second = M.run(request, output)
    assert second['asset_status'] == 'unchanged'
    assert second['automation_status'] == 'completed'
    assert second['assets']['manifest_sha256'] == first['assets']['manifest_sha256']


@pytest.mark.parametrize('display_version', ['resource-1', 'resource-2'])
def test_binary_only_update_keeps_assets_unchanged(setup, monkeypatch, display_version):
    request, output, count, _ = setup
    first = M.run(request, output)
    request['previous_root'] = str(Path(first['assets']['path']).parents[1])
    request['target']['version'] = display_version
    monkeypatch.setattr(M, '_layout', lambda _: dict(
        status='known_layout', il2cpp_sha256='d' * 64, metadata_sha256='e' * 64))
    second = M.run(request, output)
    assert second['layout'] != first['layout']
    assert second['layout_status'] == 'known_layout'
    assert second['asset_status'] == 'unchanged'
    assert second['assets']['asset_status'] == 'unchanged'
    assert second['assets']['sources'] == first['assets']['sources']
    assert second['asset_coverage'] == first['asset_coverage']
    assert not second['assets']['warnings']
    assert all(not entries for group in second['assets']['differences'].values()
               for entries in group.values())
    manifest = M._json(second['assets']['path'])
    assert manifest['target'] == second['target']
    assert second['assets']['manifest_sha256'] == M._file(second['assets']['path'])
    assert (second['assets']['manifest_sha256'] == first['assets']['manifest_sha256']) == (
        display_version == first['target']['version'])
    assert second['automation_status'] == 'completed'
    assert second['review_status'] == 'pending_review'
    assert second['publication_status'] == 'not_published'
    assert count.read_text() == '2'
    again = M.run(request, output)
    assert again['asset_status'] == 'unchanged'
    assert again['assets']['path'] == second['assets']['path']
    assert count.read_text() == '2'


def test_asset_generation_failure_cannot_claim_completion(setup):
    request, output, _, _ = setup
    request['revisions'] = {'version': 'bad', 'edits': [{'id': NPC}]}
    report = M.run(request, output)
    assert report['asset_status'] == 'failed'
    assert report['automation_status'] == 'blocked'
    assert report['stop_stage'] == 'assets'
    assert report['assets']['error']


def test_exact_duplicate_run_is_refused_without_overwriting_state(setup):
    request, output, _, _ = setup
    first = M.run(request, output)
    directory = Path(first['evidence_directory'])
    state = (directory / 'state.json').read_bytes()
    (directory / 'running.lock').write_text('another owner')
    with pytest.raises(FileExistsError):
        M.run(request, output)
    assert (directory / 'state.json').read_bytes() == state
    assert (directory / 'running.lock').read_text() == 'another owner'
