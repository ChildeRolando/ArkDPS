from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import release_notes as notes
import verify_windows_release as gate

FIXTURE = ROOT / notes.TEST_INPUT
HEAD = 'b' * 40
CHANGELOG = (FIXTURE / 'CHANGELOG.md').read_bytes()
CATALOG = (FIXTURE / 'public_releases.json').read_bytes()


def test_exact_versions_keep_duplicate_entries_and_exclude_private_sections():
    result = notes.generate_notes(CHANGELOG, CATALOG, notes.TEST_VERSION, HEAD, test=True)
    assert result['target'] == dict(version='999.0.0', tag='v999.0.0', head=HEAD, intent='test',
                                   body='- Synthetic package for the Windows hot-update and rollback checks.')
    history = result['history']
    assert [entry['version'] for entry in history] == ['1.2.0-rc.11', '1.2.0-rc.10', '1.2.0-rc.9']
    assert history[0]['body'] is None
    assert history[2]['status'] == 'withdrawn'
    assert all('- Identical fix retained in both versions.' in entry['body'] for entry in history[1:])
    assert '操作要求：更新后重启一次。' in history[1]['body']
    assert {gap['version']: gap['reason'] for gap in result['missing'] if 'version' in gap} == {
        '1.2.0-rc.11': 'missing_changelog', '1.2.0-rc.7': 'public_history_unverified',
        '1.1.0': 'public_history_unverified',
    }
    assert any(gap.get('before_version') == '1.2.0-rc.7' for gap in result['missing'])
    assert result['source'] == {'changelog_sha256': notes.sha256(CHANGELOG),
                                'catalog_sha256': notes.sha256(CATALOG)}
    assert b'2026112613' not in notes.json_bytes(result)


def test_planned_target_is_separate_even_when_rebuilding_a_historical_version():
    changelog = CHANGELOG.replace(b'## 999.0.0', b'## 1.3.0')
    result = notes.generate_notes(changelog, CATALOG, '1.3.0', HEAD)
    assert result['target']['intent'] == 'planned'
    assert 'release_id' not in result['target'] and 'published_at' not in result['target']
    assert all(entry['version'] != '1.3.0' for entry in result['history'])
    earlier = notes.generate_notes(changelog, CATALOG, '1.2.0-rc.10', HEAD)
    assert [entry['version'] for entry in earlier['history']] == ['1.2.0-rc.9']
    with pytest.raises(ValueError, match='withdrawn'):
        notes.generate_notes(changelog, CATALOG, '1.2.0-rc.9', HEAD)
    with pytest.raises(ValueError, match='isolated CHANGELOG'):
        notes.generate_notes(CHANGELOG, CATALOG, '1.3.0', HEAD)
    with pytest.raises(ValueError, match='explicit isolated'):
        notes.generate_notes(CHANGELOG, CATALOG, notes.TEST_VERSION, HEAD)


def test_target_body_missing_and_markdown_body_is_preserved():
    source = ('## 1.3.0\n\n- repeated\n- repeated\n\n### Details\n'
              '```markdown\n## 9.1.0\n```\n').encode()
    result = notes.generate_notes(source, CATALOG, '1.3.0', HEAD)
    assert notes.release_body(result) == source.split(b'\n\n', 1)[1]
    missing = notes.generate_notes(source, CATALOG, '1.4.0', HEAD)
    assert missing['target']['body'] is None
    assert notes.release_body(missing) == b''
    assert {'version': '1.4.0', 'reason': 'missing_changelog'} in missing['missing']


@pytest.mark.parametrize('change', ['repeat-version', 'repeat-release-id', 'wrong-tag', 'draft',
                                    'no-proof', 'withdrawn-without-proof', 'private', 'gap'])
def test_catalog_rejects_conflicting_or_unproved_records(change):
    catalog = notes.read_json(CATALOG)
    first, second, *_ = catalog['releases']
    if change == 'repeat-version':
        catalog['releases'].append(first)
    elif change == 'repeat-release-id':
        second['release_id'] = first['release_id']
    elif change == 'wrong-tag':
        second['tag'] = first['tag']
    elif change == 'draft':
        second['status'] = 'draft'
    elif change == 'no-proof':
        second['published_at'] = None
    elif change == 'withdrawn-without-proof':
        del first['withdrawal_evidence']
    elif change == 'private':
        second.update(version='1.2.0-rc.2026112613', tag='v1.2.0-rc.2026112613')
    else:
        catalog['unverified'].append(dict(version=first['version'], evidence=first['evidence']))
    with pytest.raises(ValueError):
        notes.generate_notes(CHANGELOG, notes.json_bytes(catalog), notes.TEST_VERSION, HEAD, test=True)


def test_duplicate_changelog_version_and_json_keys_fail():
    with pytest.raises(ValueError, match='Duplicate CHANGELOG version'):
        notes.changelog_sections(CHANGELOG + '\n## 私测 1.2.0-rc.10\n'.encode('utf-8'))
    with pytest.raises(ValueError, match='Duplicate JSON field'):
        notes.read_json(b'{"release_id": 5, "release_id": 6}')


def test_github_gate_rejects_wrong_body_tag_digest_or_release_and_records_actual_assets(monkeypatch):
    version = '1.3.0-rc.1'
    tag = 'v' + version
    target = dict(intent='planned', body='- Actual changes', version=version, tag=tag, head=HEAD)
    assets = {'a.zip': dict(size=10, sha256='a' * 64)}
    remote = dict(
        id=123, tag_name=tag, draft=True, prerelease=True, body=target['body'] + '\r\n',
        html_url=f'https://github.com/{notes.REPOSITORY}/releases/tag/{tag}', published_at=None,
        assets=[dict(name='a.zip', id=456, size=10, digest='sha256:' + 'a' * 64, state='uploaded')],
    )
    tag_info = {'sha': HEAD}
    responses = {'': {'visibility': 'public'}, f'commits/tags/{tag}': tag_info, 'releases/123': remote}
    monkeypatch.setattr(gate, 'github', responses.__getitem__)
    monkeypatch.setattr(gate.subprocess, 'check_output', lambda *args, **kwargs: CATALOG)
    draft, timestamp = gate.verify_github(target, assets, 123, draft=True)
    assert timestamp is None and draft['assets']['a.zip']['id'] == 456
    for entity, key, bad in [
        (tag_info, 'sha', '1' * 40), (remote, 'tag_name', 'v1.3.0-rc.2'),
        (remote, 'body', 'Different body'), (remote, 'id', 124),
        (remote, 'prerelease', False), (remote['assets'][0], 'digest', 'sha256:' + 'b' * 64),
        (remote, 'assets', [])]:
        original = entity[key]
        entity[key] = bad
        with pytest.raises(ValueError):
            gate.verify_github(target, assets, 123, draft=True)
        entity[key] = original
    remote.update(draft=False, published_at='2026-01-01T00:00:00Z')
    published, timestamp = gate.verify_github(target, assets, 123, draft=False)
    assert published == draft and timestamp == remote['published_at']
    remote['assets'][0]['id'] = 789
    changed, _ = gate.verify_github(target, assets, 123, draft=False)
    assert changed != draft


@pytest.mark.parametrize('draft', [True, False], ids=['draft', 'publication'])
def test_github_gate_rejects_branch_without_a_matching_tag(monkeypatch, draft):
    version = '1.3.0'
    tag = 'v' + version
    target = dict(intent='planned', body='- Actual changes', version=version, tag=tag, head=HEAD)
    release = dict(
        id=123, tag_name=tag, draft=draft, prerelease=False, body=target['body'], assets=[],
        html_url=f'https://github.com/{notes.REPOSITORY}/releases/tag/{tag}',
        published_at=None if draft else '2026-01-01T00:00:00Z',
    )
    responses = {'': {'visibility': 'public'}, f'commits/{tag}': {'sha': HEAD}, 'releases/123': release}

    def github(endpoint):
        if endpoint == f'commits/tags/{tag}':
            raise subprocess.CalledProcessError(1, ['gh', 'api', f'repos/{notes.REPOSITORY}/{endpoint}'])
        return responses[endpoint]

    monkeypatch.setattr(gate, 'github', github)
    monkeypatch.setattr(gate.subprocess, 'check_output', lambda *args, **kwargs: CATALOG)
    with pytest.raises(subprocess.CalledProcessError):
        gate.verify_github(target, {}, 123, draft=draft)


def test_publication_command_requires_the_same_draft_receipt(tmp_path, monkeypatch):
    target = dict(version='1.3.0', tag='v1.3.0', head=HEAD, intent='planned', body='- A change')
    receipt = dict(repository=notes.REPOSITORY, version=target['version'], tag=target['tag'],
                   head=HEAD, release_id=123, assets={'notes.json': dict(id=456)})
    published_at = '2026-01-01T00:00:00Z'
    draft_path = tmp_path / 'draft.json'
    result_path = tmp_path / 'published.json'
    monkeypatch.setattr(gate, 'verify_candidate', lambda *a, **kw: (target, {}))
    monkeypatch.setattr(gate, 'verify_github', lambda *a, **kw: (receipt, published_at))
    monkeypatch.setattr(sys, 'argv', [
        'verify_windows_release.py', 'record-publication', '--directory', str(tmp_path),
        '--version', '1.3.0', '--head', HEAD, '--release-id', '123',
        '--draft-receipt', str(draft_path), '--receipt', str(result_path),
    ])
    draft_path.write_bytes(notes.json_bytes({**receipt, 'release_id': 124}))
    with pytest.raises(SystemExit) as error:
        gate.main()
    assert error.value.code == 1 and not result_path.exists()
    draft_path.write_bytes(notes.json_bytes(receipt))
    gate.main()
    result = notes.read_json(result_path.read_bytes())
    assert result['publication'] == receipt
    assert result['catalog_entry'] == dict(
        version='1.3.0', tag='v1.3.0', head=HEAD, release_id=123, status='published',
        published_at=published_at, evidence=f'https://github.com/{notes.REPOSITORY}/releases/tag/v1.3.0',
    )
