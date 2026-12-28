"""Locked inputs and display-only extraction for the game asset updater."""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
from urllib.parse import quote
from urllib.request import urlopen

from game_assets import _ID, _json, _png_size


CATEGORIES = ('operator', 'summon', 'enemy', 'device', 'npc', 'stage')
PREFIXES = {'char': 'operator', 'token': 'summon', 'enemy': 'enemy',
            'trap': 'device', 'npc': 'npc'}
PROVIDERS = {'Kengxxiao/ArknightsGameData', 'yuanyan3060/ArknightsGameResource'}
INPUT_TYPES = {'characters', 'operator_names', 'enemies', 'stages', 'roguelike', 'zones', 'portrait', 'units'}
SHA256 = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
_EX_STAGE = re.compile(r'_ex_?(\d+)$')
_MAX_SOURCE_BYTES = 64 * 1024 * 1024


def label(value):
    return value.strip() if isinstance(value, str) else ''


def stage_id(value):
    return (isinstance(value, str) and value == value.strip() and 0 < len(value) <= 512
            and value.isprintable())


def unit_category(native_id):
    return PREFIXES.get(native_id.partition('_')[0])


def validate_source_lock(lock):
    """Validate shared provenance fields without reading or downloading input bytes."""
    for field in ('provider', 'revision', 'path', 'sha256', 'rights'):
        if not label(lock.get(field)):
            raise ValueError(f'missing source lock field: {field}')
    if not SHA256.fullmatch(lock['sha256']):
        raise ValueError('invalid input SHA-256')
    path = PurePosixPath(lock['path'])
    if (not path.parts or path.is_absolute() or '..' in path.parts
            or path.as_posix() != lock['path'] or '\\' in lock['path'] or ':' in lock['path']):
        raise ValueError('invalid source path')


def read_source(lock):
    """Return pinned bytes from a local copy or a known immutable upstream URL."""
    validate_source_lock(lock)
    path = PurePosixPath(lock['path'])
    if lock.get('local_path') is not None:
        with Path(lock['local_path']).open('rb') as source:
            raw = source.read(_MAX_SOURCE_BYTES + 1)
    else:
        if lock['provider'] not in PROVIDERS or not COMMIT.fullmatch(lock['revision']):
            raise ValueError('remote source needs an established provider and full commit')
        url = f"https://raw.githubusercontent.com/{lock['provider']}/{lock['revision']}/{quote(str(path))}"
        with urlopen(url, timeout=30) as response:
            raw = response.read(_MAX_SOURCE_BYTES + 1)
    if len(raw) > _MAX_SOURCE_BYTES:
        raise ValueError('source exceeds 64 MiB')
    if sha256(raw).hexdigest() != lock['sha256']:
        raise ValueError('input SHA-256 mismatch')
    return raw


def decode_source(lock, raw):
    kind = lock['kind']
    if kind == 'portrait':
        from PIL import Image
        if not _ID.fullmatch(lock.get('id', '')) or lock.get('category') not in CATEGORIES[:-1]:
            raise ValueError('portrait source needs an exact native ID and unit category')
        try:
            with Image.open(BytesIO(raw)) as image:
                if image.format != 'PNG' or max(image.size) > 4096:
                    raise ValueError('expected a source PNG up to 4096 pixels per side')
                _png_size(raw)
                return image.convert('RGBA').resize((48, 48), Image.Resampling.LANCZOS)
        except Image.DecompressionBombError as error:
            raise ValueError('source PNG exceeds portrait dimensions') from error
    data = _json(raw)
    if kind == 'operator_names':
        # Alternate professions live in char_patch_table, outside character_table.
        # Do not import unrelated devices, summons or in-game markup as labels.
        rows = table_rows(data.get('patchChars', data))
        return [('operator', native_id, (label(row.get('name')), '', ''))
                for native_id, row in rows.items()
                if _ID.fullmatch(native_id) and unit_category(native_id) == 'operator']
    if kind == 'characters':
        return list(unit_rows(data))
    if kind == 'units':
        category = lock.get('category')
        if category not in CATEGORIES[:-1]:
            raise ValueError('unit source needs a unit category')
        return list(unit_rows(data, category))
    if kind == 'enemies':
        return list(unit_rows(data['enemyData'], 'enemy'))
    if kind == 'stages':
        return table_rows(data['stages'])
    if kind == 'zones':
        return table_rows(data['zones'])
    return {key: (table_rows(detail['stages']), label(data['topics'].get(key, {}).get('name')) or key)
            for key, detail in data['details'].items() if detail.get('stages')}


def table_rows(rows):
    if not isinstance(rows, dict) or not all(isinstance(row, dict) for row in rows.values()):
        raise ValueError('invalid source table rows')
    return rows


def unit_rows(rows, category=None):
    for native_id, row in rows.items():
        group = category or unit_category(native_id)
        if group is None or not _ID.fullmatch(native_id):
            continue
        if isinstance(row, str):
            row = {'name': row}
        yield group, native_id, (label(row.get('name')), label(row.get('enemyIndex', row.get('code'))),
                                 label(row.get('description', row.get('desc'))))


def _complete_stage_names(entries):
    """Fill missing names only when otherwise identical records agree."""
    names = defaultdict(set)
    for stage_type, code, name, area in entries:
        if name:
            names[stage_type, code, area].add(name)
    completed = defaultdict(set)
    for (stage_type, code, name, area), refs in entries.items():
        candidates = names[stage_type, code, area]
        if not name and len(candidates) == 1:
            name = next(iter(candidates))
        completed[stage_type, code, name, area].update(refs)
    return completed


def stage_claims(inputs):
    """Resolve known difficulty variants across locked tables of the same priority."""
    groups = defaultdict(lambda: defaultdict(dict))
    for ref, table, zone_ref, zones, theme in inputs:
        for key, row in table.items():
            raw = row.get('levelId')
            if not stage_id(key) or not stage_id(raw):
                continue
            zone = zones.get(row.get('zoneId'), {})
            area = theme or label(zone.get('zoneNameFirst')) or label(zone.get('zoneNameSecond'))
            fields = ('ROGUELIKE' if theme else label(row.get('stageType')) or 'UNKNOWN',
                      label(row.get('code')), label(row.get('name')), area)
            refs = groups[raw][key].setdefault(fields, set())
            refs.add((ref, zone_ref if theme is None else None))

    for raw, rows in groups.items():
        rows = {key: _complete_stage_names(entries) for key, entries in rows.items()}
        variants = set()
        for key in rows:
            if len(rows[key]) != 1:
                continue
            normal = key.partition('#')[0] if '#' in key else key.replace('_e_', '_n_', 1)
            if normal != key and normal in rows:
                variants.add(key)
                continue
            normal = _EX_STAGE.sub(r'_\1', key)
            if normal != key and len(rows.get(normal, ())) == 1:
                (stage_type, code, name, area), = rows[key]
                (ordinary_type, ordinary_code, ordinary_name, ordinary_area), = rows[normal]
                if (name and (stage_type, name, area) == (ordinary_type, ordinary_name, ordinary_area)
                        and code.replace('-EX-', '-', 1) == ordinary_code and code != ordinary_code):
                    variants.add(key)
        normal_ids = rows.keys() - variants
        canonical = min(normal_ids)
        ordinary = defaultdict(set)
        for key in normal_ids:
            for fields, refs in rows[key].items():
                ordinary[fields].update(refs)
        # Difficulty-only labels must not supply a missing ordinary-stage name.
        for fields, refs in _complete_stage_names(ordinary).items():
            yield ('stage', raw, 'display'), (canonical, *fields) if fields[1] or fields[2] else None, {
                ref for pair in refs for ref in pair if ref is not None}
        for alias in rows.keys() - {raw}:
            yield ('stage', alias, 'alias'), raw, {
                ref for refs in rows[alias].values() for ref, _ in refs}
