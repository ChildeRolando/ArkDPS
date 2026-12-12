"""Generate portable release notes from the committed changelog and public history."""

import hashlib
import json
import re
import subprocess
from datetime import datetime

REPOSITORY = 'ChildeRolando/ArkDPS'
NOTES_PATH = 'collector/release-notes.json'
CATALOG_PATH = 'tools/public_releases.json'
TEST_INPUT = 'tests/fixtures/release_notes'
TEST_VERSION = '999.0.0'
VERSION = r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-rc\.([1-9][0-9]*))?'
VERSION_HEADING = re.compile(rf'(?:(私测|草稿) )?({VERSION})')
MAX_NOTES_BYTES = 2 * 1024 * 1024


def version_key(version):
    match = re.fullmatch(VERSION, version) if isinstance(version, str) else None
    if not match or any(len(part) > 10 or int(part) > 2147483647
                        for part in match.groups() if part):
        raise ValueError(f'Invalid release version: {version!r}')
    major, minor, patch, rc = match.groups()
    return int(major), int(minor), int(patch), rc is None, int(rc or 0)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def read_json(data):
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'Duplicate JSON field: {key}')
            result[key] = value
        return result

    return json.loads(data, object_pairs_hook=unique_fields)


def changelog_sections(data):
    sections = {}
    nonpublic = set()
    current = None
    fence = None
    for line in data.decode('utf-8-sig').splitlines(keepends=True):
        line = line.replace('\r\n', '\n')
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if marker:
            run, suffix = marker.groups()
            if fence is None:
                fence = run
            elif run.startswith(fence) and not suffix.strip():
                fence = None
        heading = re.match(r'^ {0,3}##[ \t]+(.+?)\s*$', line) if fence is None else None
        if heading:
            current = None
            version_heading = VERSION_HEADING.fullmatch(heading[1])
            if version_heading:
                access, version = version_heading[1], version_heading[2]
                version_key(version)
                if version in sections or version in nonpublic:
                    raise ValueError(f'Duplicate CHANGELOG version: {version}')
                if access:
                    nonpublic.add(version)
                else:
                    current = sections[version] = []
        elif current is not None:
            current.append(line)
    return {version: ''.join(lines).strip('\n') for version, lines in sections.items()}, nonpublic


def require_head(head):
    if not isinstance(head, str) or not re.fullmatch(r'[0-9a-f]{40}', head):
        raise ValueError(f'Expected a full commit SHA: {head!r}')


def require_publication_time(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value):
        raise ValueError(f'Expected a UTC publication timestamp: {value!r}')
    datetime.fromisoformat(value.replace('Z', '+00:00'))


def require_evidence(value):
    if not isinstance(value, str) or not re.fullmatch(r'https://[^/\s]+/[^\s]+', value):
        raise ValueError(f'Expected an HTTPS evidence URL: {value!r}')


def public_catalog(data):
    catalog = read_json(data)
    if type(catalog.get('schema_version')) is not int or catalog['schema_version'] != 1:
        raise ValueError('Unsupported public release catalog schema')
    history = {}
    release_ids = set()
    for entry in catalog['releases']:
        version = entry['version']
        version_key(version)
        require_head(entry['head'])
        require_publication_time(entry['published_at'])
        require_evidence(entry['evidence'])
        release_id = entry['release_id']
        if (version == TEST_VERSION or entry['tag'] != 'v' + version or
                type(release_id) is not int or release_id <= 0 or version in history or
                release_id in release_ids):
            raise ValueError(f'Duplicate or conflicting public release identity: {version}')
        fields = {'version', 'tag', 'head', 'published_at', 'evidence', 'release_id', 'status'}
        if entry['status'] == 'withdrawn':
            require_evidence(entry.get('withdrawal_evidence'))
            fields.add('withdrawal_evidence')
        elif entry['status'] != 'published':
            raise ValueError(f'Invalid public release status: {version}')
        if set(entry) != fields:
            raise ValueError(f'Unexpected fields for public release: {version}')
        history[version] = entry
        release_ids.add(release_id)
    return history, catalog['unverified']


def missing_history(sections, nonpublic, history, unverified, target):
    target_key = version_key(target)
    missing = {}
    ranges = []
    unknown_ranges = []
    for gap in unverified:
        require_evidence(gap.get('evidence'))
        if set(gap) == {'version', 'evidence'}:
            version = gap['version']
            key = version_key(version)
            if version in history or version in nonpublic or version in missing or version == TEST_VERSION:
                raise ValueError(f'Duplicate or conflicting history gap: {version}')
            missing[version] = {'reason': 'public_history_unverified', **gap}
        elif set(gap) == {'after_version', 'before_version', 'evidence'}:
            after, before = gap['after_version'], gap['before_version']
            after_key, before_key = version_key(after), version_key(before)
            if (after_key >= before_key or any(start < before_key and after_key < end for start, end in ranges)
                    or any(after_key < version_key(version) < before_key for version in history)):
                raise ValueError(f'Conflicting or invalid history interval: {after} to {before}')
            ranges.append((after_key, before_key))
            if after_key < target_key:
                unknown_ranges.append({'reason': 'public_history_unverified', **gap,
                                       'before_version': min(before, target, key=version_key)})
        else:
            raise ValueError('Invalid public history gap')
    for version in sections.keys() - history.keys():
        if version_key(version) < target_key:
            missing.setdefault(version, {'version': version, 'reason': 'public_history_unverified'})
    return ([gap for version, gap in missing.items() if version_key(version) < target_key],
            unknown_ranges)


def generate_notes(changelog, catalog, version, head, *, test=False):
    key = version_key(version)
    require_head(head)
    if test != (version == TEST_VERSION):
        raise ValueError(f'{TEST_VERSION} requires explicit isolated test release notes')
    sections, nonpublic = changelog_sections(changelog)
    history, unverified = public_catalog(catalog)
    if nonpublic & history.keys():
        raise ValueError('Public catalog conflicts with private or draft CHANGELOG versions')
    if version in nonpublic or (version in history and history[version]['status'] == 'withdrawn'):
        raise ValueError(f'Private, draft or withdrawn release target: {version}')
    if TEST_VERSION in nonpublic or (not test and TEST_VERSION in sections):
        raise ValueError('Test release must use isolated CHANGELOG')
    missing, ranges = missing_history(sections, nonpublic, history, unverified, version)
    entries = []
    for older in sorted(history, key=version_key, reverse=True):
        if version_key(older) >= key:
            continue
        body = sections.get(older)
        entries.append({**history[older], 'body': body if body and body.strip() else None})
        if entries[-1]['body'] is None:
            missing.append({'version': older, 'reason': 'missing_changelog'})
    body = sections.get(version)
    if not body or not body.strip():
        body = None
        missing.append({'version': version, 'reason': 'missing_changelog'})
    return {
        'schema_version': 1,
        'target': {'version': version, 'tag': 'v' + version, 'head': head,
                   'intent': 'test' if test else 'planned', 'body': body},
        'source': {'changelog_sha256': sha256(changelog), 'catalog_sha256': sha256(catalog)},
        'history': entries,
        'missing': sorted(missing + ranges,
                          key=lambda gap: version_key(gap.get('version') or gap['before_version']),
                          reverse=True),
    }


def notes_asset_name(version):
    return f'ArkDPS-{version}-release-notes.json'


def body_file_name(version):
    return f'ArkDPS-{version}-release-body.md'


def release_body(notes):
    body = notes['target']['body']
    return (body + '\n').encode('utf-8') if body is not None else b''


def committed_notes(root, version, head, *, test=False):
    require_head(head)
    inputs = (f'{TEST_INPUT}/CHANGELOG.md', f'{TEST_INPUT}/public_releases.json') if test else (
        'CHANGELOG.md', CATALOG_PATH)
    changelog, catalog = (
        subprocess.check_output(['git', 'show', f'{head}:{path}'], cwd=root)
        for path in inputs
    )
    notes = generate_notes(changelog, catalog, version, head, test=test)
    if len(json_bytes(notes)) > MAX_NOTES_BYTES:
        raise ValueError('Release notes exceed the artifact size limit')
    return notes
