"""Maintenance-only API for building an isolated, reader-verified asset snapshot."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile

from game_asset_sources import (
    CATEGORIES, INPUT_TYPES, SHA256, decode_source, label, read_source, stage_claims, stage_id,
    unit_category, validate_source_lock,
)
from game_assets import GameAssets, MANIFESTS, UNIT_TYPES, _ID, _json, _member, _short_code, read_snapshot


_REVIEW_PRIORITY = 2**31
_BAD_INPUT = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)
_DISPLAY_FIELDS = ('name', 'code', 'desc')
_CURRENT_SOURCE_FIELDS = frozenset(('name', 'kind', 'priority', 'availability', 'reviewed_by'))


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                       allow_nan=False) + '\n').encode('utf-8')


def _digest(raw):
    return sha256(raw).hexdigest()


def _asset_identity(header):
    # The display version changes snapshot identity without changing the assets.
    content = dict(header)
    if isinstance(content.get('target'), dict):
        content['target'] = {key: value for key, value in content['target'].items() if key != 'version'}
        if isinstance(content.get('verification'), dict):
            # Normalize the derived target fingerprint only for asset comparison.
            # The installed proof still binds the complete target, including version.
            content['verification'] = dict(content['verification'],
                                           target_sha256=_digest(_bytes(content['target'])))
    return _digest(_bytes(content))


def _valid_id(category, native_id):
    if category == 'stage':
        return stage_id(native_id)
    return category in UNIT_TYPES and isinstance(native_id, str) and bool(_ID.fullmatch(native_id))


def _has_value(key, values):
    value = values.get(key)
    if key[2] == 'display' and value is not None:
        return bool(value[3] if key[0] == 'stage' else value[0])
    return value is not None


def _has_stage_label(key, values):
    value = values.get(key)
    return value is not None and bool(value[2] or value[3])


def _fallback(key, previous):
    category, _, field = key
    if field == 'portrait':
        return 'previous_portrait' if previous else 'placeholder'
    if field == 'alias':
        return 'previous_alias' if previous else 'short_code'
    if category == 'stage':
        return 'previous_stage' if previous else 'short_code'
    return 'previous_name' if previous else 'native_id'


def _warning(code, key, sources, reason, fallback):
    category, native_id, field = key
    return dict(code=code, category=category, id=native_id, sources=sorted(set(sources)),
                field=field or None, reason=reason, fallback=fallback)


def _warn_key(warning):
    return (warning['code'], warning['category'], warning['id'] or '', warning.get('field') or '',
            warning['reason'])


def _merge_warning_reports(reports):
    merged = {}
    for warning in reports:
        key = (*_warn_key(warning), warning['fallback'])
        prior = merged.setdefault(key, dict(warning))
        prior['sources'] = sorted(set(prior['sources']) | set(warning['sources']))
    return [merged[key] for key in sorted(merged)]


def _validate_source_refs(refs, sources, native_id, files):
    if any(ref not in sources for ref in refs):
        raise ValueError(f'unverified asset source: {native_id}')
    for ref in refs:
        record = sources[ref]
        current = bool(_CURRENT_SOURCE_FIELDS & record.keys())
        # Recognize legacy aggregates explicitly; a missing status alone is not legacy.
        if not current and 'paths' in record:
            paths, inputs = record['paths'], record.get('inputs', {})
            if not isinstance(paths, list) or not paths or not isinstance(inputs, dict):
                raise ValueError('invalid aggregate source inputs')
            for name in paths:
                if not label(name):
                    raise ValueError('invalid aggregate source input path')
                # Legacy snapshots bind source paths in their verified file table.
                # Reserialized catalogs must retain those original input digests.
                digest = inputs.get(name, files.get(name))
                validate_source_lock(dict(record, path=name, sha256=digest))
                if name in files and digest != files[name]:
                    raise ValueError(f'source input digest mismatch: {name}')
        else:
            validate_source_lock(record)
        if current and record.get('availability') != 'verified':
            raise ValueError(f'unverified asset source: {native_id}')


class _Previous:
    def __init__(self, root):
        self.root = Path(root).resolve() if root is not None else None
        self.manifest = None
        self.version = ''
        self.asset_identity = None
        self.values = {}
        self.origins = {}
        self.sources = {}
        self.atlases = {}
        self.uncategorized_portraits = set()
        self.warnings = set()
        self.warning_reports = []
        self.invalid = self.root is not None
        self.primary_invalid = False
        if self.root is None:
            return
        for manifest in MANIFESTS:
            try:
                selected = self._load(manifest)
            except _BAD_INPUT:
                if manifest == MANIFESTS[0]:
                    self.primary_invalid = (self.root / manifest).is_file()
                continue
            self.__dict__.update(selected)
            break

    def _load(self, manifest):
        snapshot = read_snapshot(self.root, manifest)
        raw = _member(self.root, manifest).read_bytes()
        if _digest(raw) != snapshot.version:
            raise ValueError('previous asset manifest changed while reading')
        header = _json(raw)
        asset_identity = _asset_identity(header)

        def member(name):
            content = _member(self.root, name).read_bytes()
            if _digest(content) != header['files'][name]:
                raise ValueError(f'previous asset member changed: {name}')
            return content

        values, origins, atlases, unit_groups = {}, {}, {}, {}
        uncategorized = set()
        sources = dict(header.get('sources', {}))
        declared = header.get('provenance', {})

        def remember(key, value, name, source=None):
            category, native_id, field = key
            refs = declared.get(category, {}).get(native_id, {}).get(field)
            if refs is None:
                refs = [source] if source else [
                    ref for ref, record in sources.items() if name in record.get('paths', ())]
            _validate_source_refs(refs, sources, native_id, header['files'])
            values[key], origins[key] = value, tuple(refs)

        for category in UNIT_TYPES:
            filename = header['unit_catalogs'].get(category)
            rows = _json(member(filename)) if filename else {}
            if filename and category == 'device':
                rows = rows['names']
            overrides = header['unit_overrides'].get(category, {})
            for native_id in rows.keys() | overrides.keys():
                unit_groups[native_id] = category
                unit = snapshot.resolve_unit(native_id)
                source = None
                if native_id in overrides:
                    source = f'previous_override:{category}:{native_id}'
                    sources[source] = dict(provider='ArkDPS', path=manifest, revision=snapshot.version,
                                           sha256=snapshot.version, rights='See THIRD_PARTY.md',
                                           basis=overrides[native_id].get('basis', ''))
                remember((category, native_id, 'display'),
                         (unit.name if unit.known else '', unit.code, unit.description),
                         filename, source)
        for atlas in header['atlases']:
            filename = atlas['manifest']
            index = _json(member(filename))
            atlases[filename] = (atlas, index, {name: member(name) for name in atlas.values()})
            for native_id, entry in index['portraits'].items():
                category = next((group for group in UNIT_TYPES
                                 if 'portrait' in declared.get(group, {}).get(native_id, {})), None)
                category = category or unit_groups.get(native_id) or unit_category(native_id)
                if category:
                    digest = entry.get('source_sha256', '')
                    if not isinstance(digest, str) or not SHA256.fullmatch(digest):
                        # Legacy indices can omit the original PNG hash. Preserve the cell
                        # without claiming its atlas-bound identity is a source image hash.
                        cell = [header['files'][atlas['normal']], header['files'][atlas['muted']],
                                index['cell_size'], index['columns'], entry['index']]
                        digest = 'cell:' + _digest(_bytes(cell))
                    remember((category, native_id, 'portrait'), digest, filename)
                else:
                    uncategorized.add(native_id)
        stage_file = header['stage_catalog']
        stage_data = _json(member(stage_file))
        for raw_id, fields in stage_data['stages'].items():
            remember(('stage', raw_id, 'display'), tuple(fields), stage_file)
            if fields[0] and fields[0] != raw_id:
                remember(('stage', fields[0], 'alias'), raw_id, stage_file)
        for alias, raw_id in stage_data.get('aliases', {}).items():
            remember(('stage', alias, 'alias'), raw_id, stage_file)
        for record in sources.values():
            # T01 records aggregate paths with their hashes in the file table.
            # Carry them forward even when the new snapshot serializes different files.
            if 'paths' in record:
                record['inputs'] = {
                    **{name: header['files'][name] for name in record['paths'] if name in header['files']},
                    **record.get('inputs', {}),
                }
        stage_aliases = [native_id for category, native_id, field in values
                        if (category, field) == ('stage', 'alias')]
        reports = _merge_warning_reports([*header.get('warnings', []),
            *_missing(values, origins, {}, {'stage': stage_aliases}, set())])
        warnings = {_warn_key(warning) for warning in reports}
        return dict(manifest=manifest, version=snapshot.version, asset_identity=asset_identity,
                    values=values, origins=origins,
                    sources=sources, atlases=atlases, uncategorized_portraits=uncategorized,
                    warnings=warnings, warning_reports=reports, invalid=False)

    def fallback(self):
        return dict(kind='previous_snapshot' if self.manifest else 'empty_catalog',
                    path=str(self.root / self.manifest) if self.manifest else None,
                    version=self.version or None, manifest_sha256=self.version or None,
                    validation=dict(invalid=self.invalid, primary_invalid=self.primary_invalid))


def _source_records(locks, previous, warnings):
    records, loaded, names = dict(previous.sources), {}, {}
    inputs = {}
    for lock in locks:
        name, kind, priority = lock['name'], lock['kind'], lock.get('priority', 0)
        if not label(name) or name in inputs or kind not in INPUT_TYPES:
            raise ValueError(f'invalid or duplicate source: {name}')
        if type(priority) is not int or not 0 <= priority < _REVIEW_PRIORITY:
            raise ValueError(f'invalid source priority: {name}')
        inputs[name] = lock

    def load(lock):
        try:
            return decode_source(lock, read_source(lock)), None
        except _BAD_INPUT as error:
            return None, str(error) if isinstance(error, ValueError) else type(error).__name__

    with ThreadPoolExecutor(max_workers=8) as pool:
        snapshots = list(pool.map(load, inputs.values()))
    for (name, lock), (data, error) in zip(inputs.items(), snapshots):
        kind = lock['kind']
        record = {field: lock.get(field) for field in
                  ('provider', 'path', 'revision', 'sha256', 'rights', 'category', 'id')}
        record.update(name=name, kind=kind, priority=lock.get('priority', 0),
                      availability='verified' if error is None else 'unverified')
        ref = f'{name}@{_digest(_bytes(record))}'
        if error is not None:
            key = ('catalog', None, '')
            if kind == 'portrait' and _valid_id(lock.get('category'), lock.get('id')):
                key = (lock['category'], lock['id'], 'portrait')
            warnings.append(_warning('source_unverified', key, [ref], error,
                                     _fallback(key, key in previous.values) if key[1] else
                                     'ignore_source_keep_verified_or_previous'))
        else:
            loaded[ref] = (lock, data)
        names[name], records[ref] = ref, record
    return records, loaded, names


def _proposals(loaded):
    claims = defaultdict(list)
    stages = defaultdict(list)
    zones = {}
    for ref, (lock, data) in loaded.items():
        if lock['kind'] == 'zones':
            key = (lock['provider'], lock['revision'])
            if key in zones:
                raise ValueError(f'duplicate zone source for {key}')
            zones[key] = (ref, data)
    for ref, (lock, data) in loaded.items():
        priority = lock.get('priority', 0)
        kind = lock['kind']

        def add(key, value):
            claims[key].append((priority, value, (ref,)))

        if kind == 'portrait':
            add((lock['category'], lock['id'], 'portrait'), lock['sha256'])
        elif kind in ('characters', 'operator_names', 'enemies', 'units'):
            for category, native_id, fields in data:
                add((category, native_id, 'display'), fields if fields[0] else None)
        elif kind in ('stages', 'roguelike'):
            zone_key = (lock['provider'], lock['revision'])
            zone_ref, zone_data = zones.get(zone_key, (None, {}))
            groups = ((data, None),) if kind == 'stages' else data.values()
            stages[priority].extend((ref, rows, zone_ref, zone_data, theme) for rows, theme in groups)
    for priority, inputs in stages.items():
        for key, value, refs in stage_claims(inputs):
            claims[key].append((priority, value, refs))
    return claims


def _apply_revisions(revisions, claims, records, loaded, names, previous):
    if revisions is None:
        return
    version = revisions['version']
    if not label(version):
        raise ValueError('local revisions need a version')
    seen = set()
    for edit in revisions['edits']:
        category, native_id = edit['category'], edit['id']
        if (not _valid_id(category, native_id) or not label(edit.get('basis'))
                or not label(edit.get('reviewed_by'))):
            raise ValueError(f'local revision needs an exact ID, basis and reviewer: {native_id}')
        fields = edit.keys() & {'name', 'portrait', 'alias_of'}
        if not fields or edit.keys() - fields - {'category', 'id', 'basis', 'reviewed_by'}:
            raise ValueError(f'invalid local display revision for {native_id}')
        digest = _digest(_bytes(edit))
        ref = f'local@{_digest(_bytes([version, digest]))}'
        records[ref] = dict(provider='ArkDPS', revision=version, path=f'edits/{category}/{native_id}',
                            sha256=digest, rights='See THIRD_PARTY.md', basis=edit['basis'],
                            reviewed_by=edit['reviewed_by'], availability='verified')
        for field in sorted(fields):
            value = edit[field]
            key = (category, native_id, {'name': 'display', 'alias_of': 'alias'}.get(field, field))
            if key in seen or not label(value):
                raise ValueError(f'duplicate or empty local revision for {native_id}')
            seen.add(key)
            refs = (ref,)
            if field == 'name':
                base, _, _ = _choose(claims[key])
                base = base or previous.get(key)
                if category == 'stage':
                    canonical, stage_type, code, _, zone = base or ('', 'UNKNOWN', '', '', '')
                    value = (canonical, stage_type, code, label(value), zone)
                else:
                    value = (label(value), *(base or ('', '', ''))[1:])
            elif field == 'alias_of':
                if category != 'stage' or not stage_id(value) or value == native_id:
                    raise ValueError(f'invalid reviewed alias: {native_id}')
            else:
                source_ref = names.get(value)
                if source_ref not in records:
                    raise ValueError(f'unknown reviewed portrait source: {value}')
                source = records[source_ref]
                if (source['kind'], source['category'], source['id']) != ('portrait', category, native_id):
                    raise ValueError(f'reviewed portrait source belongs to a different ID: {native_id}')
                refs = (ref, source_ref)
                value = source['sha256'] if source_ref in loaded else None
                # An unavailable reviewed portrait must not promote a competing upstream image.
                claims[key].clear()
            claims[key].append((_REVIEW_PRIORITY, value, refs))


def _choose(claims):
    if not claims:
        return None, (), False
    available = [claim for claim in claims if claim[1] is not None]
    top = max((claim[0] for claim in available), default=None)
    winners = {value for priority, value, _ in available if priority == top}
    refs = tuple(sorted({ref for priority, value, sources in (available or claims)
                         if top is None or priority == top for ref in sources}))
    return (next(iter(winners)) if len(winners) == 1 else None, refs, len(winners) > 1)


def _reviewed(refs, records):
    return any(records[ref].get('basis') for ref in refs)


def _merge(claims, previous, records, warnings):
    values, origins, verified, conflicts = {}, {}, set(), set()
    unit_conflicts = set()
    for key in sorted(claims.keys() | previous.values.keys()):
        proposals = claims.get(key, ())
        value, sources, conflicted = _choose(proposals)
        old_refs = previous.origins.get(key, ())
        if (_reviewed(old_refs, previous.sources)
                and not any(priority == _REVIEW_PRIORITY for priority, _, _ in proposals)):
            values[key], origins[key] = previous.values[key], old_refs
            if value == values[key]:
                # Keep confirming inputs for presentation fields. Alias provenance
                # remains the reviewed mapping; its target is verified separately.
                if key[2] != 'alias':
                    origins[key] = tuple(sorted(set(old_refs) | set(sources)))
                verified.add(key)
            continue
        if conflicted:
            conflicts.add(key)
            if key[0] in UNIT_TYPES:
                unit_conflicts.add((*key, 'conflict'))
            warnings.append(_warning('conflict', key, sources, 'competing entries at the same priority',
                                     _fallback(key, _has_value(key, previous.values))))
        if value is not None:
            verified.add(key)
            values[key], origins[key] = value, sources
        elif key in previous.values:
            values[key], origins[key] = previous.values[key], previous.origins[key]
            if not conflicted and key in claims and key[2] == 'display' and _has_value(key, values):
                warnings.append(_warning('missing_name', key, sources, 'locked input has no display name',
                                         _fallback(key, True)))
    groups = defaultdict(set)
    for category, native_id, _ in values.keys() | claims.keys():
        if category != 'stage':
            groups[native_id].add(category)
    for native_id, categories in groups.items():
        if len(categories) < 2:
            continue
        for category in sorted(categories):
            for field in ('display', 'portrait'):
                key = category, native_id, field
                if key not in values and key not in claims:
                    continue
                verified.discard(key)
                if key in previous.values:
                    values[key], origins[key] = previous.values[key], previous.origins[key]
                else:
                    values.pop(key, None)
                    origins.pop(key, None)
                conflicts.add(key)
                unit_conflicts.add((*key, 'category_conflict'))
                warnings.append(_warning('category_conflict', key, _choose(claims.get(key, ()))[1],
                                         'native ID claimed by more than one unit category',
                                         _fallback(key, _has_value(key, values))))

    displaced_stages = {}
    rejected_overlaps = set()
    overlap_conflicts = []
    for key in tuple(values):
        category, native_id, field = key
        raw_key = category, native_id, 'display'
        if field != 'alias' or raw_key not in values:
            continue
        reviewed = [present for present in (key, raw_key)
                    if any(priority == _REVIEW_PRIORITY for priority, _, _ in claims.get(present, ()))]
        if not reviewed:
            reviewed = [present for present in (key, raw_key) if _reviewed(origins[present], records)]
        if not reviewed and key in verified and ('stage', values[key], 'display') not in verified:
            # A locked alias with no usable target cannot replace a native stage.
            rejected_overlaps.add(key)
            continue
        retained = reviewed[0] if len(reviewed) == 1 else next(
            (present for present in (raw_key, key) if present in previous.values), None)
        if reviewed == [key] and raw_key in previous.values:
            displaced_stages[key] = raw_key
        sources = (*origins[key], *origins[raw_key])
        if len(reviewed) != 1 and retained is not None:
            verified.discard(retained)
            values[retained], origins[retained] = previous.values[retained], previous.origins[retained]
        for present in (key, raw_key):
            if present == retained:
                continue
            verified.discard(present)
            del values[present], origins[present]
            if len(reviewed) != 1:
                conflicts.add(present)
                overlap_conflicts.append((present, sources))

    # Decide target stages first: rejecting their edits can make dependent aliases usable.
    # Cycles retain their own reliable native names; aliases entering a cycle can then use them.
    pending = dict(displaced_stages)
    while pending:
        trail, visited = [], set()
        key = next(iter(pending))
        while key in pending and key not in visited:
            trail.append(key)
            visited.add(key)
            key = ('stage', values[key], 'alias')
        cycle = set(trail[trail.index(key):]) if key in visited else set()
        for alias_key in reversed(trail):
            raw_key = pending.pop(alias_key)
            if alias_key in cycle or not _has_stage_label(('stage', values[alias_key], 'display'), values):
                rejected_overlaps.add(alias_key)
                values[raw_key], origins[raw_key] = previous.values[raw_key], previous.origins[raw_key]

    for key, target in tuple(values.items()):
        category, alias, field = key
        if field != 'alias':
            continue
        target_key = (category, target, 'display')
        reviewed = _reviewed(origins[key], records)
        raw_key = category, alias, 'display'
        if key not in rejected_overlaps and target_key in values and (
                key not in verified or target_key in verified or (reviewed and _has_stage_label(target_key, values))):
            continue
        old = previous.values.get(key)
        if raw_key not in values and old and (category, old, 'display') in values:
            values[key], origins[key] = old, previous.origins[key]
        else:
            del values[key], origins[key]
        verified.discard(key)
        if key not in conflicts and target_key in conflicts:
            conflicts.add(key)
            warnings.append(_warning('conflict', key, _choose(claims.get(key, ()))[1],
                                     'alias targets a conflicting mapping', 'short_code'))
        elif key not in conflicts:
            warnings.append(_warning('missing_name', key, _choose(claims.get(key, ()))[1],
                                     f'alias target has no verified display name: {target}', 'short_code'))
    for key, sources in overlap_conflicts:
        warnings.append(_warning('conflict', key, sources,
                                 'alias and native level claim the same ID', 'short_code'))
    # Every stage receipt follows the final mapping, including later target restorations.
    for warning in warnings:
        if warning['category'] != 'stage':
            continue
        raw_key = 'stage', warning['id'], 'display'
        alias_key = 'stage', warning['id'], 'alias'
        if _has_stage_label(raw_key, values):
            warning['fallback'] = 'verified_stage' if raw_key in verified else 'previous_stage'
        elif alias_key in values and _has_stage_label(('stage', values[alias_key], 'display'), values):
            warning['fallback'] = 'verified_alias' if alias_key in verified else 'previous_alias'
        else:
            warning['fallback'] = 'short_code'
    return values, origins, verified, conflicts, unit_conflicts


def _expected_ids(expected):
    if expected is None:
        return {}
    result = {}
    for category, ids in expected.items():
        if (category not in CATEGORIES or not isinstance(ids, (list, tuple, set, frozenset))
                or any(not _valid_id(category, native_id) for native_id in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError(f'invalid expected ID list for {category}')
        result[category] = set(ids)
    return result


def _coverage(expected, values, verified, conflicts):
    result = {}
    for category in CATEGORIES:
        ids = expected.get(category)
        conflicting = {key[1] for key in conflicts if key[0] == category}
        matched = set()
        for native_id in ids or ():
            display = category, native_id, 'display'
            if category == 'stage':
                alias = category, native_id, 'alias'
                known = (display in verified and _has_value(display, values)) or (
                    alias in verified and ('stage', values[alias], 'display') in verified
                    and _has_value(('stage', values[alias], 'display'), values))
            else:
                known = display in verified and (category, native_id, 'portrait') in verified
            if known and native_id not in conflicting:
                matched.add(native_id)
        missing = None if ids is None else sorted(ids - matched - conflicting)
        status = 'unverified' if ids is None else 'partial' if missing or ids & conflicting else 'verified'
        result[category] = dict(status=status, expected=None if ids is None else sorted(ids),
                                matched=sorted(matched), missing=missing, conflicts=sorted(conflicting))
    statuses = {item['status'] for item in result.values()}
    status = 'unverified' if 'unverified' in statuses else 'partial' if 'partial' in statuses else 'verified'
    return dict(status=status, categories=result)


def _missing(values, origins, claims, expected, conflicts):
    ids = {(category, native_id) for category, native_id, _ in values.keys() | claims.keys()}
    ids.update((category, native_id) for category, items in expected.items() for native_id in items)
    for category, native_id in sorted(ids):
        fields = ('display',) if category == 'stage' else ('display', 'portrait')
        for field in fields:
            key = category, native_id, field
            alias = category, native_id, 'alias'
            if _has_value(key, values):
                continue
            related = {ref for other in fields for ref in origins.get((category, native_id, other), ())}
            if category == 'stage' and alias in values:
                target = category, values[alias], 'display'
                if native_id not in expected.get(category, ()) or _has_value(target, values):
                    continue
                key = alias
                related.update((*origins.get(alias, ()), *origins.get(target, ())))
            elif category == 'stage' and key not in claims and (alias in claims or alias in conflicts):
                continue
            code = 'missing_name' if field == 'display' else 'missing_portrait'
            # Alias gaps describe the selected mapping, not a rejected upstream target.
            proposed = () if key[2] == 'alias' else _choose(claims.get(key, ()))[1]
            yield _warning(code, key, related | set(proposed), f'no usable {code.removeprefix("missing_")}',
                           _fallback(key, False))


def _unverified_fields(expected, values, origins, verified, conflicts):
    for category, ids in expected.items():
        for native_id in ids:
            fields = ('display', 'alias') if category == 'stage' else ('display', 'portrait')
            for field in fields:
                key = category, native_id, field
                if _has_value(key, values) and key not in verified and key not in conflicts:
                    readable = field != 'alias' or _has_stage_label((category, values[key], 'display'), values)
                    yield _warning('unverified_target', key, origins[key],
                                   'target inputs do not independently verify this retained value',
                                   _fallback(key, readable))
                elif field == 'alias' and key in verified:
                    target_key = category, values[key], 'display'
                    if target_key not in verified:
                        yield _warning('unverified_target', key, (*origins[key], *origins[target_key]),
                                       'alias resolves through a retained stage name', 'previous_stage')


def _differences(values, origins, previous, warnings):
    changes = {category: dict(added=[], changed=[], source_changed=[], missing=[]) for category in CATEGORIES}
    ids = {(category, native_id) for category, native_id, _ in values.keys() | previous.values.keys()}
    for category, native_id in sorted(ids):
        keys = [(category, native_id, field) for field in ('display', 'portrait', 'alias')]
        group = changes[category]
        if not any(key in previous.values for key in keys):
            group['added'].append(native_id)
            continue
        fields = {key[2]: dict(before=previous.values.get(key), after=values.get(key))
                  for key in keys if values.get(key) != previous.values.get(key)}
        if fields:
            group['changed'].append(dict(id=native_id, fields=fields))
        if any(origins.get(key) != previous.origins.get(key) for key in keys):
            group['source_changed'].append(native_id)
    for warning in warnings:
        if warning['code'].startswith('missing_'):
            changes[warning['category']]['missing'].append(
                dict(id=warning['id'], code=warning['code'], age=warning['age']))
    return changes


def _portraits(values, previous, loaded, write):
    from io import BytesIO

    assets = {native_id: digest for (_, native_id, field), digest in values.items() if field == 'portrait'}
    locations = {}
    atlases = []
    for atlas, original, content in previous.atlases.values():
        keep = {}
        for native_id, entry in original['portraits'].items():
            digest = assets.get(native_id)
            if (digest is None and native_id in previous.uncategorized_portraits
                    or digest is not None and any(
                        previous.values.get((category, native_id, 'portrait')) == digest
                        for category in UNIT_TYPES)):
                keep[native_id] = entry
        if not keep:
            continue
        index = dict(original, portraits=keep)
        if 'missing' in index:
            index['missing'] = [native_id for native_id in original['missing'] if native_id not in assets]
        selected = atlas
        if index != original:
            # The original path/digest remains source evidence for retained cells.
            # A filtered index is a derived artifact, never that same input file.
            raw_index = _bytes(index)
            selected = dict(atlas, manifest=f'assets/updated_portraits/{_digest(raw_index)}/manifest.json')
        locations.update({native_id: (selected['manifest'], entry['index']) for native_id, entry in keep.items()})
        for name, raw in content.items():
            if name == atlas['manifest'] and index != original:
                name, raw = selected['manifest'], raw_index
            write(name, raw)
        atlases.append(selected)

    new_ids = sorted(assets.keys() - locations.keys())
    if not new_ids:
        return atlases, locations
    from PIL import Image, ImageOps
    images = {lock['sha256']: image for lock, image in loaded.values() if lock['kind'] == 'portrait'}
    cell, columns = 48, 16
    folder = f'assets/updated_portraits/{_digest(_bytes([(key, assets[key]) for key in new_ids]))}'
    atlas = dict(manifest=f'{folder}/manifest.json', normal=f'{folder}/normal.png', muted=f'{folder}/muted.png')
    normal = Image.new('RGBA', (columns * cell, ((len(new_ids) + columns - 1) // columns) * cell), '#26343d')
    muted = normal.copy()
    index = {}
    for position, native_id in enumerate(new_ids):
        digest = assets[native_id]
        image = images[digest]
        xy = (position % columns * cell, position // columns * cell)
        normal.paste(image, xy, image)
        gray = ImageOps.grayscale(image).convert('RGBA')
        gray.putalpha(image.getchannel('A'))
        muted.paste(gray, xy, gray)
        index[native_id] = dict(index=position, source_sha256=digest)
        locations[native_id] = (atlas['manifest'], position)
    for mode, image in (('normal', normal), ('muted', muted)):
        buffer = BytesIO()
        image.save(buffer, format='PNG', optimize=True)
        write(atlas[mode], buffer.getvalue())
    write(atlas['manifest'], _bytes(dict(cell_size=cell, columns=columns, portraits=index)))
    return [*atlases, atlas], locations


def _provenance(origins):
    provenance = {}
    for (category, native_id, field), refs in origins.items():
        provenance.setdefault(category, {}).setdefault(native_id, {})[field] = list(refs)
    return provenance


def _stage_rows(values):
    aliases = {native_id: value for (category, native_id, field), value in values.items() if field == 'alias'}
    stages = {}
    for (category, native_id, field), value in values.items():
        if (category, field) == ('stage', 'display'):
            canonical = value[0]
            stages[native_id] = value if canonical == native_id or aliases.get(canonical) == native_id else (
                '', *value[1:])
    return stages


def _field_verification(target, values, origins, records, verified, unit_conflicts):
    # Bind the merge's field decisions to the values the serialized reader sees.
    serialized = dict(values)
    serialized.update({('stage', native_id, 'display'): row
                       for native_id, row in _stage_rows(values).items()})
    for category, native_id, field in values:
        if category != 'stage':
            serialized.setdefault((category, native_id, 'display'), ('', '', ''))
    fields = {}
    for key, value in sorted(serialized.items()):
        category, native_id, field = key
        fields.setdefault(category, {}).setdefault(native_id, {})[field] = dict(
            verified=key in verified, value_sha256=_digest(_bytes(value)),
            sources={ref: _digest(_bytes(records[ref])) for ref in origins.get(key, ())})
    return dict(target_sha256=_digest(_bytes(target)), fields=fields,
                unit_conflicts=[dict(category=category, id=native_id, field=field, code=code)
                                for category, native_id, field, code in sorted(unit_conflicts)])


def _write_candidate(root, target, values, origins, records, coverage, warnings, previous, loaded,
                     verified, unit_conflicts):
    manifest = MANIFESTS[0]
    files = {}

    def write(name, raw):
        path = _member(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        if name in files:
            raise ValueError(f'duplicate candidate file: {name}')
        path.write_bytes(raw)
        files[name] = _digest(raw)

    unit_catalogs = {}
    for category in UNIT_TYPES:
        filename = f'assets/catalogs/{category}.json'
        unit_catalogs[category] = filename
        rows = {}
        for (group, native_id, field), value in sorted(values.items()):
            if group == category:
                rows.setdefault(native_id, {})
                if field == 'display':
                    rows[native_id] = dict(zip(_DISPLAY_FIELDS, value))
        write(filename, _bytes(dict(schema_version=1, names=rows) if category == 'device' else rows))
    stage_catalog = 'assets/catalogs/stage.json'
    aliases = {native_id: value for (category, native_id, field), value in values.items() if field == 'alias'}
    write(stage_catalog, _bytes(dict(schema_version=1, stages=_stage_rows(values), aliases=aliases)))
    atlases, portrait_locations = _portraits(values, previous, loaded, write)
    write(manifest, _bytes(dict(schema_version=1, target=target, sources=records, provenance=_provenance(origins),
                                unit_catalogs=unit_catalogs, unit_overrides={}, stage_catalog=stage_catalog,
                                atlases=atlases, files=files, coverage=coverage, warnings=warnings,
                                verification=_field_verification(target, values, origins, records,
                                                                 verified, unit_conflicts))))
    return files[manifest], portrait_locations


def _validate_candidate(root, version, values, origins, records, portrait_locations):
    snapshot = read_snapshot(root, MANIFESTS[0])
    raw = _member(root, MANIFESTS[0]).read_bytes()
    if snapshot.version != version or _digest(raw) != version:
        raise ValueError('candidate manifest SHA-256 mismatch')
    header = _json(raw)
    sources, provenance = header['sources'], header['provenance']
    stage_catalog = _json(_member(root, header['stage_catalog']).read_bytes())
    if _bytes(sources) != _bytes(records):
        raise ValueError('candidate source records differ from locked inputs')
    if provenance != _provenance(origins):
        raise ValueError('candidate provenance differs from generated references')
    for native_id, expected_location in portrait_locations.items():
        if snapshot.portrait_location(native_id) != expected_location:
            raise ValueError(f'inconsistent portrait reference: {native_id}')
    expected_stages = GameAssets(version, stages=_stage_rows(values))
    for key, value in values.items():
        category, native_id, field = key
        _validate_source_refs(provenance[category][native_id][field], sources, native_id, header['files'])
        if field == 'alias':
            resolved = snapshot.resolve_stage(native_id)
            target = snapshot.resolve_stage(value)
            expected = replace(target, raw=native_id,
                               label=target.label if target.known else _short_code(native_id))
            if stage_catalog['aliases'].get(native_id) != value or resolved != expected:
                raise ValueError(f'inconsistent stage alias: {native_id}')
        elif category == 'stage':
            if snapshot.resolve_stage(native_id) != expected_stages.resolve_stage(native_id):
                raise ValueError(f'inconsistent stage name or fallback: {native_id}')
        elif field == 'display':
            unit = snapshot.resolve_unit(native_id)
            if (unit.name, unit.code, unit.description) != (value[0] or native_id, value[1], value[2]):
                raise ValueError(f'inconsistent unit presentation: {native_id}')
    return _asset_identity(header)


def inspect_previous_snapshot(previous_root=None):
    """Return the fallback identity selected by the same rules as candidate generation.

    This read-only receipt includes an explicit empty catalog when no previous
    snapshot can be used and the validation state that determines warnings.
    Both come from the same read, as in candidate generation.
    """
    return _Previous(previous_root).fallback()


def update_game_assets(target, sources, candidate_dir, *, expected=None, previous_root=None, revisions=None):
    """Build a new T01 snapshot and return its maintenance receipt.

    The destination must be unused. A failed build returns the selected old
    snapshot or the empty catalog as its fallback and leaves the destination absent.
    """
    previous = _Previous(previous_root)
    warnings = []
    if previous.invalid:
        warnings.append(_warning('invalid_previous', ('catalog', None, ''), [],
                                 'no usable previous manifest', 'empty_catalog'))
    elif previous.primary_invalid:
        warnings.append(_warning('invalid_previous', ('catalog', None, ''), [],
                                 'previous primary manifest failed validation', 'previous_snapshot'))
    candidate = Path(candidate_dir).resolve()
    result = dict(status='failed', asset_status='failed', target=target, version=None, path=None,
                  manifest_sha256=None,
                  fallback=previous.fallback(), sources={}, coverage=_coverage({}, {}, set(), set()),
                  differences={}, warnings=[], fallbacks=[], error=None)
    try:
        if not label(target['version']):
            raise ValueError('target requires a version')
        _bytes(target)
        if candidate.exists():
            raise ValueError('candidate directory already exists')
        expected = _expected_ids(expected)
        records, loaded, names = _source_records(sources, previous, warnings)
        claims = _proposals(loaded)
        _apply_revisions(revisions, claims, records, loaded, names, previous.values)
        values, origins, verified, conflicts, unit_conflicts = _merge(claims, previous, records, warnings)
        warnings.extend(_missing(values, origins, claims, expected, conflicts))
        warnings.extend(_unverified_fields(expected, values, origins, verified, conflicts))
        for warning in warnings:
            key = warning['category'], warning['id'], 'portrait'
            if warning['code'] == 'source_unverified' and key in verified:
                warning['fallback'] = 'other_verified_portrait'
        warned = {}
        for warning in warnings:
            key = (*_warn_key(warning), warning['fallback'])
            prior = warned.setdefault(key, warning)
            prior['sources'] = sorted(set(prior['sources']) | set(warning['sources']))
        warnings = [warned[key] for key in sorted(warned)]
        reports = [dict(warning, age='existing' if _warn_key(warning) in previous.warnings else 'new')
                   for warning in warnings]
        coverage = _coverage(expected, values, verified, conflicts)
        differences = _differences(values, origins, previous, reports)
        result.update(sources=records, coverage=coverage, differences=differences, warnings=reports,
                      fallbacks=[dict(code=w['code'], category=w['category'], id=w['id'],
                                      field=w['field'], action=w['fallback']) for w in reports])
        candidate.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=candidate.parent, prefix='.game-assets-',
                                         ignore_cleanup_errors=True) as temporary:
            staging = Path(temporary) / 'snapshot'
            version, portrait_locations = _write_candidate(
                staging, target, values, origins, records, coverage, warnings, previous, loaded,
                verified, unit_conflicts)
            asset_identity = _validate_candidate(staging, version, values, origins, records, portrait_locations)
            status = 'degraded' if warnings or coverage['status'] != 'verified' else (
                'unchanged' if version == previous.version else 'updated')
            asset_status = status if status == 'degraded' else (
                'unchanged' if asset_identity == previous.asset_identity else 'updated')
            receipt = dict(result, status=status, asset_status=asset_status, version=version, path=MANIFESTS[0],
                           manifest_sha256=version)
            portable = dict(receipt, fallback=dict(receipt['fallback'], path=previous.manifest))
            (staging / 'update-report.json').write_bytes(_bytes(portable))
            os.rename(staging, candidate)
        result = dict(receipt, path=str(candidate / MANIFESTS[0]))
    except _BAD_INPUT as error:
        warning = _warning('candidate_failed', ('catalog', None, ''), [],
                           str(error), result['fallback']['kind'])
        result['warnings'].append(dict(warning, age='new'))
        result['fallbacks'].append(dict(code=warning['code'], category='catalog', id=None,
                                        field=None, action=warning['fallback']))
        result['error'] = str(error)
    return result


def _validate_package_verification(header, snapshot):
    try:
        target, evidence = header['target'], header['verification']
        if not isinstance(target, dict) or not label(target.get('version')):
            raise ValueError('invalid asset verification target')
        verified = set()
        for key in snapshot.values:
            category, native_id, field = key
            status = evidence['fields'][category][native_id][field]['verified']
            if type(status) is not bool:
                raise ValueError('invalid asset field verification status')
            if status:
                verified.add(key)
        unit_conflicts = set()
        for row in evidence['unit_conflicts']:
            category, native_id, field, code = (row[key] for key in ('category', 'id', 'field', 'code'))
            if (not _valid_id(category, native_id) or category not in UNIT_TYPES
                    or field not in ('display', 'portrait') or code not in ('conflict', 'category_conflict')):
                raise ValueError('invalid unit conflict verification')
            unit_conflicts.add((category, native_id, field, code))
        if evidence != _field_verification(target, snapshot.values, snapshot.origins, snapshot.sources,
                                           verified, unit_conflicts):
            raise ValueError('asset field verification differs from target, values or sources')
        return verified
    except (KeyError, TypeError) as error:
        raise ValueError('missing or invalid asset field verification') from error


def _validate_package_stage_conflicts(header, snapshot, conflicts=None, verified=None):
    reports = header.get('warnings', [])
    if not isinstance(reports, list):
        raise ValueError('invalid asset warning report')
    reports = [w for w in reports if (w['code'], w['category']) == ('conflict', 'stage')]
    if reports:
        reader = read_snapshot(snapshot.root, snapshot.manifest)
        if reader.version != snapshot.version:
            raise ValueError('stage conflict snapshot changed during validation')
        native_stages = reader.stages
    reported = set()
    for warning in reports:
        native_id, field, refs = warning['id'], warning['field'], warning['sources']
        if (not stage_id(native_id) or field not in ('display', 'alias')
                or not label(warning['reason']) or not isinstance(refs, list) or not refs
                or any(not isinstance(ref, str) for ref in refs)):
            raise ValueError('invalid stage conflict warning')
        _validate_source_refs(refs, snapshot.sources, native_id, header['files'])
        allowed = {'short_code'}
        if reader.resolve_stage(native_id).known:
            selected_field = 'display' if native_id in native_stages else 'alias'
            kind = 'stage' if selected_field == 'display' else 'alias'
            allowed = {'previous_' + kind}
            if verified is not None:
                selected = ('stage', native_id, selected_field)
                allowed = {('verified_' if selected in verified else 'previous_') + kind}
            elif selected_field != field:
                # Older snapshots have no field decisions to distinguish these states.
                allowed.add('verified_' + kind)
        if warning['fallback'] not in allowed:
            raise ValueError(f'inconsistent stage conflict fallback: {native_id}')
        reported.add(native_id)
    if conflicts is not None and reported != conflicts:
        raise ValueError('stage conflict coverage and warnings disagree')


def _validate_package_unit_conflicts(header, snapshot, conflicts=None, verified=None):
    reported = {category: set() for category in UNIT_TYPES}
    fields = []
    for warning in header.get('warnings', []):
        category, code = warning['category'], warning['code']
        if category not in UNIT_TYPES or code not in ('conflict', 'category_conflict'):
            continue
        native_id, field, refs = warning['id'], warning['field'], warning['sources']
        if (not _valid_id(category, native_id) or field not in ('display', 'portrait')
                or not label(warning['reason']) or not isinstance(refs, list)
                or any(not isinstance(ref, str) for ref in refs)
                or (code == 'conflict' and not refs)):
            raise ValueError('invalid unit conflict warning')
        key = category, native_id, field
        fallback = _fallback(key, _has_value(key, snapshot.values))
        # Classification warnings describe rejected proposals, not selected origins.
        # A failed portrait input needs its own matching receipt; _Previous still
        # strictly validates every source actually used by the installed snapshot.
        for ref in refs:
            source = snapshot.sources.get(ref, {})
            if (code == 'category_conflict' and field == 'portrait'
                    and source.get('availability') == 'unverified'
                    and (source.get('kind'), source.get('category'), source.get('id')) == (
                        'portrait', category, native_id)):
                if not any((w['code'], w['category'], w['id'], w['field'], w['fallback']) == (
                        'source_unverified', category, native_id, field, fallback)
                        and label(w['reason']) and isinstance(w['sources'], list) and ref in w['sources']
                        for w in header['warnings']):
                    raise ValueError('unit conflict has no matching unavailable source receipt')
            else:
                _validate_source_refs([ref], snapshot.sources, native_id, header['files'])
        if ((verified is not None and key in verified)
                or warning['fallback'] != fallback):
            raise ValueError(f'inconsistent unit conflict fallback: {category}/{native_id}/{field}')
        reported[category].add(native_id)
        fields.append(dict(category=category, id=native_id, field=field, code=code))
    if verified is not None and sorted(fields, key=_bytes) != sorted(
            header['verification']['unit_conflicts'], key=_bytes):
        raise ValueError('unit conflict fields and warnings disagree')
    if conflicts is not None and reported != conflicts:
        raise ValueError('unit conflict coverage and warnings disagree')


def _validate_package_evidence(header, snapshot):
    current = 'target' in header or 'verification' in header or any(
        _CURRENT_SOURCE_FIELDS & record.keys() for record in snapshot.sources.values())
    if current:
        # The updater serializes reviewed names into catalogs with their origins.
        # Legacy overrides must pass through that conversion before current packaging.
        if any(header['unit_overrides'].values()):
            raise ValueError('current asset snapshot must serialize unit_overrides with reviewed sources')
        for key, value in snapshot.values.items():
            category, native_id, field = key
            displayed = (any(value[2:] if category == 'stage' else value)
                         if field == 'display' else bool(value))
            if displayed and not snapshot.origins.get(key):
                raise ValueError(f'missing asset source reference: {category}/{native_id}/{field}')
    field_verified = _validate_package_verification(header, snapshot) if current else None
    coverage = header.get('coverage', {'status': 'unverified', 'expected': None})
    # Older snapshots explicitly leave target coverage unknown.
    if not current and coverage == {'status': 'unverified', 'expected': None}:
        _validate_package_stage_conflicts(header, snapshot)
        _validate_package_unit_conflicts(header, snapshot)
        return {}
    if (not isinstance(coverage, dict) or set(coverage) != {'status', 'categories'}
            or not isinstance(coverage['categories'], dict)
            or set(coverage['categories']) != set(CATEGORIES)):
        raise ValueError('invalid asset coverage report: expected all categories')
    expected, verified, conflicts = {}, set(field_verified or ()), set()
    for category, row in coverage['categories'].items():
        if not isinstance(row, dict) or set(row) != {'status', 'expected', 'matched', 'missing', 'conflicts'}:
            raise ValueError(f'invalid asset coverage category: {category}')
        for field in ('expected', 'matched', 'missing', 'conflicts'):
            ids = row[field]
            if ids is None and field in ('expected', 'missing'):
                continue
            if not isinstance(ids, list):
                raise ValueError(f'invalid asset coverage {field}: {category}')
            _expected_ids({category: ids})
        if row['expected'] is not None:
            expected[category] = set(row['expected'])
        conflicts.update((category, native_id, 'display') for native_id in row['conflicts'])
        for native_id in row['matched']:
            display = category, native_id, 'display'
            if category == 'stage':
                alias = category, native_id, 'alias'
                keys = [display] if _has_value(display, snapshot.values) else [
                    alias, ('stage', snapshot.values.get(alias), 'display')]
            else:
                keys = [display, (category, native_id, 'portrait')]
            for key in keys:
                refs = snapshot.origins.get(key, ())
                evidence = [snapshot.sources[ref] for ref in refs
                            if snapshot.sources[ref].get('availability') == 'verified']
                if (not _has_value(key, snapshot.values) or not evidence
                        or (current and key not in field_verified)):
                    raise ValueError(f'asset coverage match has no verified evidence: {category}/{native_id}')
                # Legacy reviewed origins remain traceable, but only complete locks prove coverage.
                for source in evidence:
                    validate_source_lock(source)
                verified.add(key)
    if coverage != _coverage(expected, snapshot.values, verified, conflicts):
        raise ValueError('asset coverage status or ID partitions are inconsistent')
    _validate_package_stage_conflicts(header, snapshot,
                                     set(coverage['categories']['stage']['conflicts']), field_verified)
    _validate_package_unit_conflicts(header, snapshot,
                                    {category: set(coverage['categories'][category]['conflicts'])
                                     for category in UNIT_TYPES}, field_verified)
    return expected


def stage_game_assets(destination, *, previous_root, candidate_root=None):
    """Stage one validated snapshot for a package, without modifying its sources.

    The receipt belongs to the build domain. It describes the selected bytes,
    including a rejected candidate and the actual previous/empty fallback.
    """
    destination = Path(destination)
    rejected = []
    choices = []
    if candidate_root is not None:
        choices.append((Path(candidate_root), MANIFESTS[0], 'candidate'))
    if previous_root is not None:
        choices.extend((Path(previous_root), manifest,
                        'bundled' if candidate_root is None and manifest == MANIFESTS[0]
                        else 'previous_snapshot') for manifest in MANIFESTS)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.package-assets-') as temporary:
        staging = Path(temporary) / 'snapshot'
        selected = None
        for root, manifest, selection in choices:
            try:
                # Reuse the updater's source/provenance validation as well as
                # the complete Python/WPF reader checks, then validate the copy.
                previous = _Previous(None)
                previous.root = root.resolve()
                previous.__dict__.update(previous._load(manifest))
                raw = _member(root, manifest).read_bytes()
                header = _json(raw)
                expected = _validate_package_evidence(header, previous)
                files = header['files']
                legacy = {f'vendor/ark-source/game_data/catalogs/{name}_names.json'
                          for name in ('char', 'enemy', 'trap', 'stage')}
                reserved = {name.casefold() for name in MANIFESTS} | {'assets/arkdps.ico'}
                for name in files:
                    # Win32 paths ignore case and trailing dots/spaces. Product files
                    # and the activated manifests cannot also be snapshot members.
                    windows_name = '/'.join(part.rstrip(' .').casefold() for part in name.split('/'))
                    if (windows_name in reserved
                            or any(windows_name.startswith(path + '/') for path in reserved)
                            or not (name.startswith('assets/') or name in legacy)):
                        raise ValueError(f'non-display file in asset snapshot: {name}')
                if staging.exists():
                    shutil.rmtree(staging)
                for name in [*files, manifest]:
                    target = _member(staging, MANIFESTS[0] if name == manifest else name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(raw if name == manifest else _member(root, name).read_bytes())
                copied = _Previous(staging)
                if copied.invalid or copied.version != _digest(raw):
                    raise ValueError('asset snapshot changed during package staging')
                selected = selection
                break
            except _BAD_INPUT as error:
                rejected.append(dict(selection=selection, manifest=manifest, reason=str(error)))
        if selected is None:
            if staging.exists():
                shutil.rmtree(staging)
            result = update_game_assets({'version': 'minimal-package-fallback'}, [], staging)
            if result['status'] == 'failed':
                raise ValueError('cannot stage minimal game assets: ' + str(result['error']))
            (staging / 'update-report.json').unlink()
            selected = 'empty_catalog'
            header = _json((staging / MANIFESTS[0]).read_bytes())
            expected = {}
        snapshot = _Previous(staging)
        if snapshot.invalid:
            raise ValueError('invalid staged asset snapshot')
        version = snapshot.version
        warnings = [*snapshot.warning_reports,
                    *_missing(snapshot.values, snapshot.origins, {}, expected, set())]
        warnings.extend(_warning('snapshot_rejected', ('catalog', None, ''), [],
                                 item['reason'], selected) for item in rejected)
        coverage = header.get('coverage', {'status': 'unverified', 'expected': None})
        if coverage.get('status') != 'verified':
            warnings.append(_warning('coverage_unverified', ('catalog', None, ''), [],
                                     'target coverage is not proven', selected))
        receipt = dict(version=version, manifest=MANIFESTS[0], manifest_sha256=version,
                       selection=selected, rejected=rejected, coverage=coverage,
                       warnings=_merge_warning_reports(warnings),
                       status='degraded' if rejected or warnings else 'ready')
        # The bundle is still private build staging. Only the canonical selected
        # manifest is installed, so a broken secondary cannot win at restart.
        for manifest in MANIFESTS:
            (destination / manifest).unlink(missing_ok=True)
        for path in staging.rglob('*'):
            if path.is_file():
                target = destination / path.relative_to(staging)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
        return receipt
